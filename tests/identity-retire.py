"""Offline gate tests and an isolated dual-network handover on HS, without host ports."""
import hashlib
import io
import os
from pathlib import Path
import runpy
import secrets
import subprocess as sp
import sys
import tempfile
import time
import zipfile
import json

repo=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(repo/'deploy-gate/identity-retire'))
from gateway import d, network, render, probe, JAVA, INGRESS, info, drained

dp=runpy.run_path(str(repo/'bin/dp-identity-retire'))
digests=set()
for step in dp['STEPS']:
    manifest=json.dumps(dict(bytes=4,revision='a'*40,stageHash='b'*64,sha256='c'*64,
                             config='sha256:'+'d'*64,image='sha256:'+'e'*64)).encode()
    data=dp['bundle'](step,manifest)
    assert data==dp['bundle'](step,manifest)
    digest=hashlib.sha256(data).hexdigest()
    assert digest not in digests
    digests.add(digest)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in z.namelist():
            if name.endswith('.py'):
                compile(z.read(name),name,'exec')
        ns={'__name__':'offline'}
        exec(compile(z.read('register.py'),'registration','exec'),ns)
        assert set(ns['FILES'])==set(z.namelist())-{'register.py'}
        gate=ns['temporary']((repo/'deploy-gate/hihing-deploy-gate').read_bytes(),digest)
        sp.run(['bash','-n'],input=gate,check=True)
        assert b'identity-retire '+digest.encode() in gate
        with tempfile.TemporaryDirectory() as tmp:
            code=gate.replace(b'/run/hihing-identity-retire',os.fsencode(tmp)).replace(b'log() { logger',b'log() { :')
            def request(cmd):
                return sp.run(['bash','-c',code],input=b'test',env=dict(os.environ,SSH_ORIGINAL_COMMAND=cmd,SSH_CLIENT='test'),
                              capture_output=True,timeout=5).returncode
            (Path(tmp)/'result').write_text('PASS test\n')
            assert request('identity-retire '+'0'*64)==126 and request('identity-retire '+digest+' extra')==126
            assert request('identity-retire '+digest)==0 and (Path(tmp)/'request').read_text()==digest
            if step=='release':
                assert (Path(tmp)/'image.tar.gz').read_bytes()==b'test'
print('PASS exact one-shot registration and distinct step digests',flush=True)
if sys.argv[1:]!=['--drill']:
    sys.exit(0)
if os.uname().nodename!='hihing-dev-server' or Path.home()!=Path('/home/hsmaster'):
    raise SystemExit('staging only')
prefix='retire-test-'+secrets.token_hex(5)
nginx=info('hsmaster-nginx-1')['Image']
node=info('hihing-platform-api-1')['Image']
nets=[]
created=[]
def launch(net,img,opts,cmd):
    name=prefix+'-'+str(len(created))
    cid=d('run','-d','--name',name,'--network',net,'--security-opt','no-new-privileges',
          '--cap-drop','ALL','--pids-limit','96','--memory','192m',*opts,img,*cmd)
    created.append(cid)
    assert not info(cid)['HostConfig']['PortBindings']
    return cid

def health(client):
    return d('exec',client,'node','-e',"""fetch('http://hihing-user-identity:8080/health',{signal:AbortSignal.timeout(3000)})
      .then(async r=>{if(r.status!==200)process.exit(1);console.log((await r.json()).service)})""")

with tempfile.TemporaryDirectory() as tmp:
    try:
        for name in ('api','crypto','front'):
            nets.append(d('network','create','--internal',prefix+'-'+name))
        api,crypto,front=[prefix+'-'+s for s in ('api','crypto','front')]
        def mock(net,alias,value):
            return launch(net,node,['--network-alias',alias,'--user','1000','--entrypoint','node'],
                ['-e',"""require('http').createServer((req,res)=>{
                    if(req.url!='/health')res.statusCode=req.headers.authorization==='Bearer fixture'?400:401;
                    res.end(JSON.stringify({service:process.argv[1]}))}).listen(8080)""",value])
        workers=[mock(crypto,JAVA+'-'+str(j),JAVA) for j in [1,2]]
        old=mock(front,JAVA,'old')
        client=launch(front,node,['--user','1000','--entrypoint','sleep'],['600'])
        cfg=Path(tmp)/'test.conf'
        header=b'worker_processes auto;\nevents {}\nhttp {server {listen 80; return 200;}\n'
        cfg.write_bytes(header+b'}\n')
        cfg.chmod(0o644)
        gw=launch(crypto,nginx,['--user','hsmaster','-v',str(cfg)+':/etc/nginx/nginx.conf:ro',
                 '--entrypoint','nginx'],['-g','daemon off;'])
        start=info(gw)['State']['StartedAt']
        assert health(client)=='old'
        d('network','connect','--alias',INGRESS,'--alias',JAVA,api,gw)
        relay=(repo/'deploy-gate/identity-retire/stage.inc').read_bytes()
        assert relay.count(b'211.181.47.202')==2
        fixture=relay.replace(b'211.181.47.202',b'127.0.0.1')
        cfg.write_bytes(header+render(network(api))+b'server {listen 8110;\n'+fixture+b'}\n}\n')
        d('exec',gw,'nginx','-t')
        d('exec',gw,'nginx','-s','reload')
        time.sleep(1)
        addr=probe(gw,workers,api,crypto)
        def relay_check(host,key):
            return d('exec',gw,'curl','--noproxy','*','-sS','--max-time','3','-o','/dev/null',
                     '-w','%{http_code}','-H','X-Forwarded-For: 127.0.0.1','-H','Authorization: Bearer '+key,
                     '-d','{}','http://'+host+':8110/_hs/api/identity-verification/verify')
        assert relay_check('127.0.0.1','fixture')=='400'
        assert relay_check('127.0.0.1','invalid')=='401'
        assert relay_check(addr,'fixture')=='403'
        print('PASS stage-only ingress, spoofed IP 403, invalid credential 401, empty verify 400',flush=True)
        assert health(client)=='old'
        print('PASS both upstreams, old path still serving, private allowlist, 404/405/421',flush=True)
        d('network','connect',api,client)
        assert health(client) in ('old',JAVA)
        drained(old,8080)
        d('stop','--time','2',old)
        assert health(client)==JAVA
        assert d('exec',client,'getent','hosts',JAVA).split()[0]==addr
        # Use retained containers with synthetic identities only. Exercise the actual
        # stop and recovery order while the Java path remains on the new network.
        import bridge
        fake={}
        for name in bridge.PINS:
            net=front if name==bridge.ROUTER else crypto
            alias=bridge.BRIDGE if name==bridge.ROUTER else name
            cid=launch(net,node,['--network-alias',alias,'--user','1000','--restart','unless-stopped',
                '--health-cmd','node -e "process.exit(0)"','--health-interval','1s','--entrypoint','node'],
                ['-e',"""require('http').createServer((req,res)=>res.end(JSON.stringify({service:process.argv[1]}))).listen(8080)""",bridge.BRIDGE])
            if name==bridge.ROUTER:
                d('network','connect',crypto,cid)
            fake[name]=cid
        realpins=bridge.PINS
        bridge.PINS=fake
        bridge.FRONT,bridge.CRYPTO=front,crypto
        bridge.PLATFORMS=[client]
        bridge.STATE=Path(tmp)
        bridge.ROUTE=Path(tmp)/'route'
        bridge.ROUTE.write_text('java-all')
        bridge.guard=lambda:None
        bridge.ready=lambda:probe(gw,workers,api,crypto)
        bridge.snapshot=lambda:info(gw)['State']['StartedAt']
        bridge.monitor=lambda stop,checks:checks.append(health(client)==JAVA)
        def test_info(name):
            data=info(fake[name])
            assert data['Name'].startswith('/'+prefix+'-')
            data['Name']='/'+name
            return data
        bridge.info=test_info
        bridge.drained=lambda name,port:drained(fake[name],port)
        def test_command(*args):
            if args[:3]==('exec',bridge.ROUTER,'nginx'):
                return ''
            return d(*args)
        bridge.d=test_command
        time.sleep(2)
        bridge.stop()
        assert all(info(v)['State']['Status']=='exited' for v in fake.values()) and health(client)==JAVA
        bridge.restore()
        assert all(info(v)['State']['Health']['Status']=='healthy' for v in fake.values())
        assert health(client)==JAVA
        print('PASS synthetic bridge stop, restore, Java continuous',flush=True)
        for key,code in [('invalid','401'),('fixture','400')]:
            assert d('exec',gw,'curl','-sS','-o','/dev/null','-w','%{http_code}','-H','Host: '+JAVA,
                     '-H','Authorization: Bearer '+key,'-d','{}','http://'+INGRESS+':8080/api/identity-verification/verify')==code
        d('start',old)
        time.sleep(1)
        d('network','disconnect',api,client)
        assert health(client)=='old' and info(gw)['State']['StartedAt']==start
        print('PASS DNS handover, 401/400 fixture, old path restored without restarting gateway',flush=True)
    finally:
        for cid in reversed(created):
            if info(cid)['Name'].startswith('/'+prefix+'-'):
                d('rm','-f',cid)
        for net in nets:
            d('network','rm',net)
        print('PASS isolated test cleaned up',flush=True)
