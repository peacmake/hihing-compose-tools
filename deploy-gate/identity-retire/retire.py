"""Reversible suspension. Never remove data, credentials, networks or containers."""
import concurrent.futures
import hashlib
import json
import os
import subprocess as sp
import threading
import time
from pathlib import Path
import bridge
from transition import HOME, STATE, BASE, GW, OLD, guard, validate, snapshot, atomic, reload_nginx, compose, monitor
from gateway import d, info, run, require, drained, WORKERS

MARKET='hihing_market_backend_1'
EGRESS='hihing_market-redis-egress_1'
PG='hihing-postgres-1'
PINS={
    MARKET:'31d6e46f8988df681e512f0c21837839b3a4e4943cab2f46dd88f939f755ccbb',
    EGRESS:'8718bfbcedf08418dcc19d2468c7a69db455fee6d67b4d7e8bd870451139239a',
    PG:'04eefc06d552fa74b7e84124392316b09dc6554f1aab8826b9fb574536f2405b',
}
PROM='hihing-monitor-prometheus-1'
SITE=HOME/'nginx/server.conf/kr.co.hihing.market.conf'
ADMIN=SITE.with_name('kr.co.hihing.admin.conf')
RULES=HOME/'monitor/prometheus/rules.yml'
FILES=[BASE,SITE,ADMIN,RULES]
BACKUP=STATE/'suspension'
CALLBACK=b'''        location = /api/identity-verification/callback {
            if ($request_method != POST) { return 405; }
            access_log off;
            error_log /dev/stderr crit;
            client_max_body_size 16k;
            proxy_next_upstream off;
            proxy_set_header Host $host;
            proxy_set_header X-Forwarded-Proto https;
            proxy_pass http://hihing-platform-api/api/v1/identity-verification/callback;
        }
'''
END=b'''        location /api/ { return 410; }
        location /chat/ { return 410; }
        location /api-docs/ { return 410; }
    }
'''
CHECKS=[('market.hihing.co.kr','/api/public/auth-keys','GET','410'),
        ('market.hihing.co.kr','/api/identity-verification/callback','POST','200'),
        ('market.hihing.co.kr','/_hs/api/identity-verification/verify','POST','403'),
        ('admin.hihing.co.kr','/api/public/auth-keys','GET','410'),
        ('admin.hihing.co.kr','/pgadmin/','GET','404'),
        ('market1.hihing.co.kr','/api/v1/public/auth-keys','GET','200'),
        ('market1.hihing.co.kr','/api/v1/products','GET','401'),
        ('market1.hihing.co.kr','/api/v1/categories','GET','401')]


def probe():
    for host,path,method,code in CHECKS:
        params=['-H','Content-Type: application/json','-d','{}'] if method=='POST' else []
        result=d('exec',GW,'curl','--noproxy','*','-sS','--max-time','5','-o','/dev/null','-w','%{http_code}',
                 '--resolve',host+':443:127.0.0.1',*params,'https://'+host+path)
        require(result==code,host+path+' '+result)
    validate()


def inventory():
    for name,cid in PINS.items():
        require(info(name)['Id']==cid,'replacement '+name)
    require(info(EGRESS)['HostConfig']['NetworkMode']=='container:'+PINS[MARKET],'egress')
    require(any(m['Source']=='/home/hihing/postgres_data' and m['Destination']=='/var/lib/postgresql'
                for m in info(PG)['Mounts']),'database storage')
    require(info(PROM)['Id']=='c41555c9d65fed49c33fcd5e806568ad01b1e1cc408055b44737eaf7261965e1','monitor')


def dbcheck(stopped):
    address=None if stopped else info(MARKET)['NetworkSettings']['Networks']['hihing_hihing_network']['IPAddress']
    sql="""begin read only;
    select string_agg(datname,',' order by datname) from pg_database where not datistemplate;
    select count(*) from pg_stat_user_tables;
    select count(*) from pg_replication_slots;
    select count(*) from pg_subscription;
    select count(*) from pg_stat_replication;
    select concat_ws('/',tup_inserted,tup_updated,tup_deleted) from pg_stat_database where datname='horse-store';
    select count(*) from pg_stat_activity where backend_type='client backend' and pid<>pg_backend_pid() """
    if not stopped:
        require(address=='172.18.0.5','unexpected market address')
        sql+="and (client_addr is distinct from '172.18.0.5'::inet or datname<>'horse-store') "
    sql+="; rollback;"
    args=['docker','exec','-i',PG,'sh','-c','exec psql -XqtA -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d horse-store']
    rows=run(*args,data=sql.encode()).decode().strip().splitlines()
    require(rows==['horse-store,postgres','58','0','0','0','346663/104550/89139','0'],'DB clients or writes changed')


def identity_alert_rules(original):
    rules=original.decode()
    for name in WORKERS:
        # cAdvisor keeps the Docker name it saw before the warm worker was promoted.
        previous='container_last_seen{name="'+name+'"}'
        selector=(f'container_last_seen{{job="cadvisor",'
                  f'name=~"{name}(-warm-([0-9]+|[0-9a-f]{{10}}))?"}}')
        if rules.count(selector)==1 and previous not in rules:
            continue
        require(rules.count(previous)==1 and selector not in rules,'unexpected selector for '+name)
        rules=rules.replace(previous,selector)
    return rules.encode()


def plans(original):
    raw=original[BASE]
    for service in ['market-redis-egress','market_backend','postgres']:
        marker=('\n  '+service+':\n').encode()
        require(raw.count(marker)==1,'service '+service)
        raw=raw.replace(marker,marker+b'    profiles: ["retained-market"]\n')
    prev,after=compose(BASE,original[BASE]),compose(BASE,raw)
    for name in ('market-redis-egress','market_backend','postgres'):
        prev['services'].pop(name)
    require(prev==after,'other compose service changed')
    site=original[SITE]
    require(site==(STATE/'market.with-relay').read_bytes() and b'location /_hs/' in site,'stage-only relay')
    site=site.split(b'        location /api/video/ {')[0]+CALLBACK+END
    admin=original[ADMIN].split(b'        location /api/ {')[0]+b'        location /pgadmin/ { return 404; }\n'+END
    require(b'market_backend' not in admin+site and b'location / { return 404; }' in admin,'legacy references')
    rules=original[RULES].decode()
    block=rules[rules.index('      - alert: MarketApiMissing'):rules.index('      - alert: OnBffBothMissing')]
    require(block.count('      - alert:')==1,'unexpected alerts')
    replacement=''.join(block.replace('MarketApiMissing','IdentityJava'+str(i)+'Missing')
                        .replace('hihing_market_backend_1',name).replace('마켓 API','본인인증 Java '+str(i))
                        for i,name in enumerate(WORKERS,1))
    identity_rules=identity_alert_rules(rules.replace(block,replacement).encode())
    return {BASE:raw,SITE:site,ADMIN:admin,RULES:identity_rules}


def crontab_change(before):
    lines=before.splitlines(keepends=True)
    for task in [b'sync-store-tables.sh',b'sync-chat-redis.sh']:
        found=[i for i,line in enumerate(lines) if line.startswith(b'* * * * * /home/hihing/NEW/cutover/daily-sync/'+task+b' ')]
        require(len(found)==1,'unexpected migration task')
        lines[found[0]]=b'# retained legacy suspension '+lines[found[0]]
    return b''.join(lines)


def rules(before,after):
    # A single-file bind mount must retain its inode.
    require(not RULES.is_symlink() and RULES.read_bytes()==before,'monitor changed')
    with RULES.open('r+b') as out:
        out.write(after)
        out.truncate()
        out.flush()
        os.fsync(out.fileno())
    d('exec',PROM,'promtool','check','config','/etc/prometheus/prometheus.yml')
    d('kill','--signal=HUP',PROM)
    time.sleep(2)
    require(info(PROM)['State']['Running'],'prometheus')


def fix_monitoring():
    guard()
    before=(BACKUP/'rules.yml.next').read_bytes()
    after=identity_alert_rules(before)
    current=RULES.read_bytes()
    if current!=after:
        try:
            rules(before,after)
        except BaseException:
            if RULES.read_bytes()==after:
                rules(after,before)
            raise
    print('PASS identity alerts accept cAdvisor names recorded before worker promotion')


def restore():
    guard()
    inventory()
    for name in [PG,MARKET,EGRESS]:
        if name in (PG,MARKET):
            d('update','--restart=always',PINS[name])
        if not info(name)['State']['Running']:
            d('start',PINS[name])
        if name==PG:
            for _ in range(45):
                if info(name)['State']['Health']['Status']=='healthy':
                    break
                time.sleep(1)
            else:
                raise RuntimeError('database recovery')
    for _ in range(60):
        if info(MARKET)['State']['Health']['Status']=='healthy':
            break
        time.sleep(1)
    else:
        raise RuntimeError('market recovery')
    for path in FILES:
        old=(BACKUP/(path.name+'.before')).read_bytes()
        new=(BACKUP/(path.name+'.next')).read_bytes()
        if path.read_bytes()!=old:
            if path==RULES:
                current=path.read_bytes()
                if current!=new:
                    require(current==identity_alert_rules(new),'monitor changed')
                rules(current,old)
            else:
                atomic(path,new,old)
    reload_nginx()
    if run('crontab','-l')==(BACKUP/'cron.next').read_bytes():
        run('crontab','-',data=(BACKUP/'cron.before').read_bytes())
    if any(not info(n)['State']['Running'] for n in bridge.PINS):
        bridge.restore()
    (BACKUP/'restored').write_text(str(int(time.time())))
    validate()
    print('PASS restored legacy containers and baseline routes, issuance remains Java')


def suspend():
    guard()
    inventory()
    bridge.ready()
    require((STATE/'java-release.json').exists(),'missing validated release')
    require(info(OLD)['State']['Status']=='exited','old proxy')
    dbcheck(False)
    before=snapshot()
    original={path:path.read_bytes() for path in FILES}
    for path,digest in [(BASE,'d803a53cdf50910e0dd9fa0c9c3747694a87beab4d419691a317a47a0898805f'),
                        (ADMIN,'4891fcbe1e45c9357b1963c220355de2c6a91657ed3b3ed50063c04869a96ec8'),
                        (RULES,'799f631ccce1ceb0b2c48fc67f7484e7d1caf1df34169c1d6ba9c8252712fcb9')]:
        require(hashlib.sha256(original[path]).hexdigest()==digest,'drift '+path.name)
    new=plans(original)
    oldcron=run('crontab','-l')
    nextcron=crontab_change(oldcron)
    BACKUP.mkdir(mode=0o700)
    for path in FILES:
        (BACKUP/(path.name+'.before')).write_bytes(original[path])
        (BACKUP/(path.name+'.next')).write_bytes(new[path])
    (BACKUP/'cron.before').write_bytes(oldcron)
    (BACKUP/'cron.next').write_bytes(nextcron)
    stop=threading.Event()
    checks=[]
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        task=pool.submit(monitor,stop,checks)
        try:
            for path in [BASE,SITE,ADMIN]:
                atomic(path,original[path],new[path])
            reload_nginx()
            probe()
            require('market_backend:3000' not in d('exec',GW,'nginx','-T'),'proxy remains')
            rules(original[RULES],new[RULES])
            require(run('crontab','-l')==oldcron,'cron drift')
            run('crontab','-',data=nextcron)
            require(run('crontab','-l')==nextcron,'cron mismatch')
            bridge.stop()
            drained(MARKET,3000)
            dbcheck(False)
            for name in [MARKET,PG]:
                d('update','--restart=no',PINS[name])
            d('stop','--time','15',PINS[EGRESS])
            d('stop','--time','20',PINS[MARKET])
            time.sleep(2)
            dbcheck(True)
            d('stop','--time','25',PINS[PG])
            for name in [*PINS,*bridge.PINS,OLD]:
                require(info(name)['State']['Status']=='exited','not stopped '+name)
            require(info(PG)['State']['ExitCode']==0,'database did not stop cleanly')
            probe()
            stop.set()
            task.result()
            require(snapshot()==before and checks and all(checks),'continuity')
            now=int(time.time())
            (BACKUP/'stopped.json').write_text(json.dumps(dict(stopped=now,earliest=now+604800,retained={**PINS,**bridge.PINS},baseline=before)))
            print('PASS retained all containers and data, DB clean exit, HTTPS',len(checks),'stop timestamp',now)
        except BaseException:
            restore()
            raise
        finally:
            stop.set()
