import sys,os,json,subprocess as sp,time,tempfile,runpy,secrets,signal
from pathlib import Path
assert os.uname().nodename=='hihing-dev-server' and Path.home()==Path('/home/hsmaster')
assert (Path.home()/'.hihing-deploy-profile').read_text().strip()=='hs'
os.umask(0o077)
repo=Path.home()/'hihing-compose-tools'
def d(*args):
    return sp.check_output(['docker',*args],text=True,timeout=35).strip()
def ins(cid):return json.loads(d('inspect',cid))[0]
def now(msg):print(time.strftime('%H:%M:%S'),msg,flush=True)
def until(fn,seconds):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        if fn():return
        time.sleep(1)
    raise RuntimeError('timeout '+str(seconds))
def sig(*_):raise RuntimeError('interrupted')
signal.signal(signal.SIGHUP,sig);signal.signal(signal.SIGTERM,sig)
import importlib.util,shutil
source=repo/'deploy-gate/nginx-health'
image=ins('hsmaster-nginx-1')['Image']
assert image=='sha256:0f1273dff545fbdadd0091e58b12f0a0e62a5daac5549ce37d9727f9f4665ec1'
name='hs-nginx-check-'+secrets.token_hex(5)
net=name+'-net'
cid=tls=None
n=d('network','create','--internal',net)
try:
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp);cfg=base/'nginx.conf'
        shutil.copyfile(source/'watch.py',base/'watch.py')
        shutil.copyfile(repo/'bin/hs-nginx-watch.py',base/'hs-nginx-watch.py')
        spec=importlib.util.spec_from_file_location('watch',base/'watch.py')
        watch=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(watch)
        watch.NAME=watch.core.NAME=name
        watch.PROJECT=watch.core.PROJECT=name
        watch.TLS=name+'-tls'
        watch.STATE=watch.core.STATE=base/'status'
        old='worker_processes auto;\nevents { worker_connections 1024; }\nhttp { server { listen 80 default_server; return 301 https://example.invalid; }\n'
        cfg.write_text(old+'}\n')
        cfg.chmod(0o644)
        cid=d('run','-d','--name',name,'--network',net,'--network-alias','hihing-platform-api',
              '--restart','always','--label','com.docker.compose.project='+name,'--label','com.docker.compose.service=nginx',
              '--cap-drop','ALL','--security-opt','no-new-privileges','--user','hsmaster','--memory','256m','--pids-limit','95',
              '--health-cmd','curl -f http://localhost/',
              '--health-interval','5s','--health-timeout','5s','--health-retries','5',
              '-v',str(cfg)+':/etc/nginx/nginx.conf:ro','--entrypoint','nginx',image,'-g','daemon off;')
        assert ins(cid)['Name']=='/'+name and not ins(cid)['HostConfig']['PortBindings']
        def health():return ins(cid)['State']['Health']['Status']
        def check():return health()=='healthy'
        until(check,18)
        def workers():return d('exec',cid,'cat','/proc/1/task/1/children').split()
        def status(url):return d('exec',cid,'curl','--noproxy','*','-so','/dev/null','-w','%{http_code}',url)
        assert status('http://localhost/')=='301'
        tls=d('run','-d','--name',watch.TLS,'--network','container:'+cid,'--restart','unless-stopped',
              '--label','com.docker.compose.project='+name,'--label','com.docker.compose.service=internal-origin-tls',
              '--cap-drop','ALL','--security-opt','no-new-privileges','--user','hsmaster','--entrypoint','sleep',image,'900')
        start=ins(cid)['State']['StartedAt']
        cfg.write_text(old+(source/'health.inc').read_text()+'\n}\n')
        d('exec',cid,'nginx','-t')
        d('exec',cid,'nginx','-s','reload')
        until(lambda:status('http://localhost/')=='200',10)
        assert start==ins(cid)['State']['StartedAt']
        assert status('http://localhost/other')=='421'
        assert d('exec',cid,'curl','-H','Host: localhost','-so','/dev/null','-w','%{http_code}','http://hihing-platform-api/')=='421'
        assert status('http://127.0.0.1:18082/health')=='200'
        def tick():
            watch.core.monitor(watch.repair)
            record=json.loads((base/'status/last.json').read_text())
            now(str(record))
            return record
        assert tick()['tls']=='joined'
        until(lambda:len(workers())==12,10)
        initial=workers();assert len(initial)==12 and all(p.isdigit() and int(p)>1 for p in initial)
        now('PASS isolated same image, 12 workers, reload 301->200, external Host spoof 421, loopback 200')
        d('exec',cid,'sh','-c','kill -TERM '+initial[0])
        until(lambda: len(workers())==12 and initial[0] not in workers(),10)
        now('PASS one terminated worker replaced, master unchanged')
        time.sleep(6)
        start=ins(cid)['State']['StartedAt']
        sp.run(['docker','exec',cid,'sh','-c','kill -TERM 1'],capture_output=True,timeout=8)
        until(lambda: check() and ins(cid)['State']['StartedAt']!=start and ins(cid)['RestartCount']>=1,35)
        now('PASS master exit -> Docker restart always -> healthy, RestartCount='+str(ins(cid)['RestartCount']))
        assert tick()['tls'] in ('joined','rejoined')
        assert watch.namespace(cid)==watch.namespace(tls)
        watch.core.save(watch.STATE/'tls-attempts.json',[]) # Independent second drill.
        time.sleep(28)
        victims=workers();assert len(victims)==12 and all(p.isdigit() and int(p)>1 for p in victims)
        d('exec',cid,'sh','-c','kill -STOP '+' '.join(victims))
        now('Paused isolated workers only')
        until(lambda: health()=='unhealthy',52)
        now('PASS Docker unhealthy after streak='+str(ins(cid)['State']['Health']['FailingStreak']))
        assert watch.core.gateway()['Id']==cid
        until(lambda:watch.core.failed(watch.core.gateway()),25)
        record=tick()
        assert record['tls'] in ('joined','rejoined') and watch.namespace(cid)==watch.namespace(tls)
        assert record['action']=='restart-healthy' and check()
        assert len(workers())==12 and status('http://127.0.0.1:18082/health')=='200'
        now('PASS watchdog restarted stuck container, workers=12, local HTTP 200')
finally:
    if tls and ins(tls)['Name']=='/'+name+'-tls':d('rm','-f',tls)
    if cid and ins(cid)['Name']=='/'+name:
        d('rm','-f',cid)
    d('network','rm',n)
    now('isolated test removed')
