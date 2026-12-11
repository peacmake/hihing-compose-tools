"""Install a verified HS image with existing production-only settings; never export a live container."""
import hashlib
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import time
import concurrent.futures
import threading
from gateway import (GW, CRYPTO, WORKERS, PLATFORMS, d, info, require, network, drained, check_platform)
from transition import (HOME, STATE, guard, validate, atomic, reload_nginx, snapshot, monitor)

SRC=Path(__file__).resolve().parent
SITE=HOME/'nginx/server.conf/kr.co.hihing.market.conf'
OUT='hihing-identity-egress'
OLD_IMAGE='sha256:a87abfcf28493bcf5ab721a0e15ca7cee11c85b1bf4cb3a33fba38d73c092b5d'


def start(spec, cfg, name):
    env=cfg['env']
    require(env['MOBILE_OK_PROVIDER_ENV']=='production' and env['MOBILE_OK_CRYPTO_ONLY']=='0'
            and env['MOBILE_OK_SITE_URL']=='https://market.hihing.co.kr','production environment')
    env['MOBILE_OK_HS_BEARER_SHA256']=spec['stageHash']
    check=info(WORKERS[1])['Config']['Healthcheck']['Test']
    require(check[0]=='CMD-SHELL' and '/health' in check[1],'probe')
    args=['docker','run','-d','--name',name,'--pull=never','--init','--read-only','--cap-drop=ALL',
          '--security-opt=no-new-privileges','--tmpfs=/tmp:rw,nosuid,nodev,size=64m','--memory=512m',
          '--cpus=1','--pids-limit=256','--stop-timeout=25','--restart=unless-stopped',
          '--label=kr.co.hihing.identity-release='+spec['revision'],'--health-cmd',check[1],
          '--health-interval=5s','--health-retries=4','--health-timeout=3s','--network',CRYPTO,
          '--network',OUT,'--group-add',str(cfg['gid']),'--mount',
          'type=bind,src=/etc/hihing/identity-stage0/key.dat,dst=/run/identity/key.dat,readonly']
    for key in env:
        args.extend(['--env',key])
    cid=sp.check_output([*args,spec['config']],env={**os.environ,**env},text=True,timeout=40).strip()
    return cid


def healthy(cid):
    for _ in range(35):
        obj=info(cid)
        if obj['State']['Health']['Status']=='healthy':
            require(set(obj['NetworkSettings']['Networks'])=={CRYPTO,OUT} and not obj['HostConfig']['PortBindings']
                    and obj['HostConfig']['ReadonlyRootfs'],'runtime boundary')
            return
        time.sleep(1)
    raise RuntimeError('candidate health')


def switch(slot,old,candidate):
    peer=next(n for n in WORKERS if n!=slot)
    require(info(slot)['Id']==old and info(peer)['State']['Health']['Status']=='healthy','slot drift')
    warm=info(candidate)['Name'][1:]
    d('rename',old,slot+'-prior-'+old[:12])
    try:
        d('rename',candidate,slot)
        time.sleep(2)
        validate()
        drained(old,8080)
    except BaseException:
        if info(candidate)['Name']=='/'+slot:
            d('rename',candidate,warm)
        d('rename',old,slot)
        time.sleep(2)
        validate()
        raise


def load_image(spec):
    archive=SRC/'image.tar.gz'
    require(archive.stat().st_size==spec['bytes'],'archive size')
    with archive.open('rb') as f:
        require(hashlib.file_digest(f,'sha256').hexdigest()==spec['sha256'],'image SHA')
        f.seek(0)
        sp.run(['docker','image','load'],stdin=f,capture_output=True,check=True,timeout=120)
    image=json.loads(d('image','inspect',spec['config']))[0]
    labels=image['Config']['Labels']
    require(image['Id']==spec['config'] and image['Architecture']=='amd64' and
            labels['org.opencontainers.image.revision']==spec['revision'] and
            labels['org.opencontainers.image.title']=='hihing-user-identity','approved image')


def apply():
    guard()
    spec=json.loads((SRC/'manifest.json').read_bytes())
    cfg=json.load(sys.stdin)
    require(network(OUT)['Id']==cfg['egress'] and network(CRYPTO)['Internal'],'egress')
    validate()
    saved=snapshot()
    for slot in WORKERS:
        require(info(slot)['Image']==OLD_IMAGE,'old image')
    before=SITE.read_bytes()
    require(hashlib.sha256(before).hexdigest()=='04421eda2053a933b56333d87d58d7bf5a7c47de6009af225d1b46513c5c1e83','site drift')
    marker=b'        location /api/video/ {'
    require(before.count(marker)==1,'market layout')
    after=before.replace(marker,(SRC/'stage.inc').read_bytes()+b'\n'+marker)
    load_image(spec)
    (STATE/'market.before-relay').write_bytes(before)
    (STATE/'market.with-relay').write_bytes(after)
    candidates={}
    moved=[]
    stop=threading.Event()
    checks=[]
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        task=pool.submit(monitor,stop,checks)
        try:
            for slot in WORKERS:
                old=saved[slot][0]
                cid=start(spec,cfg,slot+'-warm-'+spec['revision'][:10])
                candidates[slot]=cid
                healthy(cid)
                switch(slot,old,cid)
                moved.append(slot)
                require(checks and all(checks),'public check')
                print('PASS warm swap and drain',slot,flush=True)
            atomic(SITE,before,after)
            reload_nginx()
            for extra in [[],['-H','X-Forwarded-For: 211.181.47.202','-H','X-Real-IP: 211.181.47.202']]:
                status=d('exec',GW,'curl','--noproxy','*','--resolve','market.hihing.co.kr:443:127.0.0.1',
                         '-sS','--max-time','3','-o','/dev/null','-w','%{http_code}',*extra,
                         '-d','{}','https://market.hihing.co.kr/_hs/api/identity-verification/verify')
                require(status=='403','non-stage address not denied')
            validate()
            current=snapshot()
            require(all(saved[k]==current[k] for k in saved if k not in WORKERS),'service changed')
            stop.set()
            task.result()
            require(all(checks),'HTTPS failed')
            for slot in WORKERS:
                d('stop','--time','25',saved[slot][0])
            (STATE/'java-release.json').write_text(json.dumps(dict(previous=saved,current=current,spec=spec)))
            print('PASS staging IP guard, spoof rejection, zero failed HTTPS checks',len(checks))
        except BaseException:
            if SITE.read_bytes()==after:
                atomic(SITE,after,before)
                reload_nginx()
            for slot in reversed(moved):
                old=saved[slot][0]
                if not info(old)['State']['Running']:
                    d('start',old)
                    healthy(old)
                switch(slot,candidates[slot],old)
            for cid in candidates.values():
                if info(cid)['Name'][1:] not in WORKERS:
                    d('stop','--time','25',cid)
            raise
        finally:
            stop.set()
