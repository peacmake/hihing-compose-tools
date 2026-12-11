"""Traffic handoff; the old router and all stored data stay available for rollback."""
import concurrent.futures
import hashlib
import os
from pathlib import Path
import tempfile
import threading
import sys
import json
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gateway import (NET, INGRESS, GW, CRYPTO, FRONT, OLD, WORKERS, PLATFORMS, JAVA, network,
                     run, d, require, info, render, probe, check_platform, drained)

HOME = Path('/home/hihing')
STATE = HOME / '.local/state/identity-retire'
BASE = HOME / 'docker-compose.yml'
NEW = HOME / 'NEW/docker-compose.prod.yml'
INC = HOME / 'nginx/server.conf/new-stack/kr.co.hihing.internal-upstreams.conf'
PIN = {BASE:'20571a4b7e511223b4394ce49c682c1053a177a622211337cf34b97405f1e541',
       NEW:'afbdaf1825d5bea9b7c646221a7499a588098303c35eaf76da48fc09cf76e25a',
       INC:'9738f6215deede9655d9c4b6f8f0bf0f45d4ea257b5c285b6f840a6b41725347'}
TLS = 'hihing-internal-origin-tls-1'
KEEP = [GW,TLS,*PLATFORMS,*WORKERS,'hihing-i-bff-1','hihing-i-bff-2']
ROUTER_ID = '9de5ece39472528b71405f37236b8a8e58cb0cd0daf65a9fd6673250802959a1'
GW_ID = 'b799988ee3cb2a367b8565e7add12f3d475f139dbacc9497d5bb5e703586c46a'
URLS = ['www.hihing.co.kr/health','market1.hihing.co.kr/api/v1/business-info']


def guard():
    require(os.getuid()==1001 and Path.home()==HOME and os.uname().nodename=='mar1387-291790'
            and (HOME/'NEW/.hihing-deploy-profile').read_text().strip()=='prod', 'production only')
    os.chdir(HOME)
    os.umask(0o077)
    require(info(GW)['Id']==GW_ID and info(OLD)['Id']==ROUTER_ID, 'container changed')
    require(network(CRYPTO)['Id']=='7df003fda0d62038973a30badd7ed5b20041c5085b43a6e42e7e0ed9a9f6a092'
            and network(FRONT)['Id']=='52420420f649d52259ddcb63dcec99dfa12a59fff1513b2c57984c1567f80087',
            'network changed')


def snapshot():
    result = {}
    for o in json.loads(d('inspect',*KEEP)):
        require(o['State']['Running'] and o['State'].get('Health',{}).get('Status','healthy')=='healthy',
                'unhealthy '+o['Name'])
        result[o['Name'][1:]] = [o['Id'],o['State']['StartedAt'],o['RestartCount']]
    return result


def atomic(path, before, after):
    require(not path.is_symlink() and path.read_bytes()==before, 'changed '+str(path))
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(after)
        f.flush()
        os.fsync(f.fileno())
        os.fchmod(f.fileno(),path.stat().st_mode & 0o777)
    os.replace(f.name,path)


def compose(path, body):
    args = ['docker','compose','--project-directory',str(path.parent),'-p','hihing' if path==BASE else 'new']
    if path == NEW:
        args += ['-f',str(NEW.parent/'docker-compose.yml')]
    return json.loads(run(*args,'-f','-','config','--format','json',data=body))


def plan(path, original):
    marker = b'    networks:\n      hihing_network:\n' if path==BASE else b'      - identity-front\n'
    if path==BASE:
        marker=b'      hihing_network:\n        aliases:\n'
        added=b'      identity-api:\n        aliases: [identity-ingress-prod, hihing-user-identity]\n      identity-crypto: {}\n'
        network_def=b'  identity-crypto:\n    external: true\n    name: hihing-identity-crypto\n'
    else:
        added=b'      - identity-api\n'
        network_def=b''
    require(original.count(marker)==(1 if path==BASE else 4),'compose layout')
    result=original.replace(marker,added+marker)+b'\n  identity-api:\n    external: true\n    name: hihing-identity-api\n'+network_def
    prev,after=compose(path,original),compose(path,result)
    for key,name in ([('identity-api',NET),('identity-crypto',CRYPTO)] if path==BASE else [('identity-api',NET)]):
        require(after['networks'].pop(key)==dict(name=name,external=True,ipam={}), 'network declaration')
    if path==BASE:
        nets=after['services']['nginx']['networks']
        require(nets.pop('identity-api')=={'aliases':[INGRESS,JAVA]} and nets.pop('identity-crypto') in (None,{}),'gateway alias')
    else:
        for name in PLATFORMS:
            require(after['services'][name]['networks'].pop('identity-api') in (None,{}),'client network')
    require(prev==after,'unrelated compose changes')
    return result


def response(url):
    status=d('exec',GW,'curl','--noproxy','*','-sS','--max-time','3','-o','/dev/null',
             '-w','%{http_code}','--resolve',url.split('/')[0]+':443:127.0.0.1','https://'+url)
    require(status=='200','public '+url)


def monitor(stop, checks):
    while not stop.is_set():
        for url in URLS:
            try:
                response(url)
                checks.append(True)
            except Exception:
                checks.append(False)
        stop.wait(.65)


def reload_nginx():
    d('exec',GW,'nginx','-t')
    d('exec',GW,'nginx','-s','reload')
    time.sleep(1)


def route(name):
    return [r.split()[2] for r in d('exec',name,'cat','/proc/net/route').splitlines() if r.split()[1]=='00000000']


def validate():
    addr=probe(GW,WORKERS,NET,CRYPTO)
    for name in PLATFORMS:
        ips=d('exec',name,'getent','hosts',JAVA).splitlines()
        require(ips and {line.split()[0] for line in ips}=={addr},'Java alias '+name)
        check_platform(name)
    require(set(info(GW)['HostConfig']['PortBindings'])=={'80/tcp','443/tcp'},'unexpected port')
    require(d('exec',GW,'readlink','/proc/1/ns/net')==d('exec',TLS,'readlink','/proc/1/ns/net'),'TLS')
    for url in URLS:
        response(url)
    d('exec',GW,'nginx','-t')


def restore(saved):
    require(info(OLD)['Id']==ROUTER_ID,'router changed')
    if not info(OLD)['State']['Running']:
        d('start',ROUTER_ID)
    for _ in range(25):
        if info(OLD)['State']['Health']['Status']=='healthy':
            break
        time.sleep(1)
    else:
        raise RuntimeError('router restore')
    for name in PLATFORMS:
        if NET in info(name)['NetworkSettings']['Networks']:
            d('network','disconnect',NET,saved[name][0])
        check_platform(name)
    for path in [INC,NEW,BASE]:
        before=(STATE/(path.name+'.before')).read_bytes()
        if path.read_bytes()!=before:
            atomic(path,(STATE/(path.name+'.next')).read_bytes(),before)
    reload_nginx()
    for net in (NET,CRYPTO):
        if net in info(GW)['NetworkSettings']['Networks']:
            d('network','disconnect',net,GW_ID)
    print('PASS previous Java router restored',flush=True)


def apply():
    guard()
    for path,digest in PIN.items():
        require(hashlib.sha256(path.read_bytes()).hexdigest()==digest,'drift '+path.name)
    require(NET not in d('network','ls','--format','{{.Name}}').splitlines(),'existing network')
    require(CRYPTO not in info(GW)['NetworkSettings']['Networks'] and network(CRYPTO)['Internal'],'crypto boundary')
    require(info(OLD)['State']['Health']['Status']=='healthy','old router')
    saved=snapshot()
    for name in PLATFORMS:
        check_platform(name)
    for url in URLS:
        response(url)
    routes={n:route(n) for n in [GW,*PLATFORMS]}
    before={p:p.read_bytes() for p in PIN}
    after={p:plan(p,before[p]) for p in [BASE,NEW]}
    STATE.mkdir(mode=0o700)
    (STATE/'baseline.json').write_text(json.dumps(saved))
    for path,data in before.items():
        (STATE/(path.name+'.before')).write_bytes(data)
    d('network','create','--internal','--label','kr.co.hihing.identity-api=1',NET)
    after[INC]=before[INC]+render(network(NET))
    for path,data in after.items():
        (STATE/(path.name+'.next')).write_bytes(data)
    checks,stop=[],threading.Event()
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        task=pool.submit(monitor,stop,checks)
        try:
            d('network','connect',CRYPTO,GW_ID)
            d('network','connect','--alias',INGRESS,'--alias',JAVA,NET,GW_ID)
            for path in (BASE,NEW,INC):
                atomic(path,before[path],after[path])
            reload_nginx()
            addr=probe(GW,WORKERS,NET,CRYPTO)
            print('PASS isolated private listener, two Java workers, sensitive paths blocked',flush=True)
            for name in PLATFORMS:
                d('network','connect',NET,saved[name][0])
                check_platform(name,addr)
                check_platform(name)
                require(route(name)==routes[name],'egress route')
            require(route(GW)==routes[GW] and checks and all(checks),'gateway checks')
            drained(OLD,8080)
            d('stop','--time','20',ROUTER_ID)
            validate()
            stop.set()
            task.result()
            require(snapshot()==saved and all(checks),'service changed')
            (STATE/'integrated').write_text(str(int(time.time())))
            print('PASS integrated Java 2/2, Platform 4/4, 401/400, unchanged services, HTTPS',len(checks),flush=True)
        except BaseException:
            restore(saved)
            raise
        finally:
            stop.set()


if __name__=='__main__':
    apply()
