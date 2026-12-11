"""Drain and stop only the retired bridge. No docker rm, database or data changes."""
import concurrent.futures
import json
import threading
import time
from pathlib import Path
from gateway import info, d, require, drained, JAVA, PLATFORMS, FRONT, CRYPTO
from transition import guard, validate, STATE, OLD, snapshot, monitor

BRIDGE = JAVA+'-bridge'
ROUTER = BRIDGE+'-router'
PINS = {
    ROUTER:'34b0179d5767cbfd24546b1d0b55565f7d7f5e27728db12fcbac24eafc74211a',
    BRIDGE+'-1':'5a847bd7858ec018b5086f6b913d5ec95022c471bf1e1694cc912beb885d371e',
    BRIDGE+'-2':'5199808004ee97124a9f6cdbc270ed7f5f6c7842b9aca9fe51a36c717f9f0708',
}
ROUTE = Path('/etc/hihing/identity-stage0/routes/route')


def check(name, expected):
    obj=info(name)
    require(obj['Id']==PINS[name] and obj['Name']=='/'+name and
            obj['HostConfig']['RestartPolicy']['Name']=='unless-stopped' and
            obj['State']['Status']==expected, 'bridge state '+name)
    if expected=='running':
        require(obj['State']['Health']['Status']=='healthy','bridge health')
        nets=obj['NetworkSettings']['Networks']
        require(CRYPTO in nets and (name!=ROUTER or BRIDGE in nets[FRONT]['Aliases']), 'bridge network')


def ready():
    require(ROUTE.read_text().strip()=='java-all' and time.time()-ROUTE.stat().st_mtime>=660,
            'legacy issuance has not drained')
    require(info(OLD)['State']['Status']=='exited' and (STATE/'integrated').exists(),'integration')
    validate()


def restore():
    guard()
    for name in reversed(PINS):
        item=info(name)
        require(item['Id']==PINS[name],'replacement')
        if item['State']['Status']=='exited':
            d('start',PINS[name])
        for _ in range(35):
            if info(name)['State'].get('Health',{}).get('Status')=='healthy':
                break
            time.sleep(1)
        check(name,'running')
    # The bridge router resolves worker addresses at startup.
    d('exec',ROUTER,'nginx','-c','/routes/nginx.conf','-s','reload')
    time.sleep(1)
    for name in PLATFORMS:
        data=d('exec',name,'curl','--max-time','3','-fsS','http://'+BRIDGE+':8080/health')
        require(json.loads(data)['service']==BRIDGE,'restored bridge DNS')
    (STATE/'bridge-restored').write_text(str(int(time.time())))
    print('PASS bridge restored, issuance unchanged',flush=True)


def stop():
    guard()
    ready()
    before=snapshot()
    for name in PINS:
        check(name,'running')
        drained(name,8080)
    for name in PLATFORMS:
        log=__import__('subprocess').run(['docker','logs','--since','15m',name],
             capture_output=True,check=True,timeout=25)
        require(b'destination=bridge' not in log.stdout+log.stderr,'recent bridge failure')
    stop_event=threading.Event()
    checks=[]
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        future=pool.submit(monitor,stop_event,checks)
        try:
            for name,cid in PINS.items():
                require(ROUTE.read_text().strip()=='java-all','route drift')
                drained(name,8080)
                d('stop','--time','15',cid)
                check(name,'exited')
            ready()
            stop_event.set()
            future.result()
            require(checks and all(checks) and snapshot()==before,'continuity check')
            (STATE/'bridge-stopped').write_text(str(int(time.time())))
            print('PASS bridge router and two workers stopped, retained, Platform 4/4, Java 2/2, HTTPS',len(checks))
        except BaseException:
            restore()
            raise
        finally:
            stop_event.set()
