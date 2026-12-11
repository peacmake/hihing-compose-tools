"""Private listener only. Java verification and issuance never retry a POST."""
import ipaddress
import json
import subprocess as sp
import time

JAVA = 'hihing-user-identity'
INGRESS = 'identity-ingress-prod'
NET = 'hihing-identity-api'
CRYPTO = 'hihing-identity-crypto'
FRONT = 'hihing-identity-front'
GW = 'hihing-nginx-1'
OLD = JAVA + '-router'
PLATFORMS = ['hihing-platform-api-' + str(i) for i in range(1,5)]
WORKERS = [JAVA + '-1', JAVA + '-2']


def require(value, why):
    if not value:
        raise RuntimeError(why)


def run(*cmd, data=None, timeout=30):
    return sp.run(cmd, input=data, timeout=timeout, check=True, capture_output=True).stdout


def d(*args):
    return run('docker', *args).decode().strip()


def info(name):
    return json.loads(d('inspect', '--type', 'container', name))[0]


def network(name):
    return json.loads(d('network', 'inspect', name))[0]


def render(net):
    cfg, = net['IPAM']['Config']
    addr = ipaddress.ip_network(cfg['Subnet'])
    gateway = ipaddress.ip_address(cfg['Gateway'])
    require(net['Internal'] and addr.version == 4 and addr.is_private and gateway in addr, 'invalid network')
    return ("""
# Private, named interface. No published ports and no cryptographic utility routes.
upstream identity_java_prod {
    zone identity_java_prod 64k;
    resolver 127.0.0.11 valid=1s ipv6=off;
    resolver_timeout 2s;
    server hihing-user-identity-1:8080 resolve max_fails=1 fail_timeout=2s;
    server hihing-user-identity-2:8080 resolve max_fails=1 fail_timeout=2s;
}
server {
    listen identity-ingress-prod:8080 bind;
    server_name hihing-user-identity;
    if ($host != hihing-user-identity) { return 421; }
    deny @GATEWAY@;
    allow @SUBNET@;
    deny all;
    access_log off;
    error_log /dev/stderr crit;
    client_max_body_size 16k;
    client_body_timeout 5s;
    client_header_timeout 5s;
    keepalive_timeout 0;
    proxy_http_version 1.1;
    proxy_set_header Connection close;
    proxy_next_upstream off;
    proxy_connect_timeout 1s;
    proxy_read_timeout 16s;
    location = /health {
        add_header X-Identity-Upstream $upstream_addr;
        proxy_pass http://identity_java_prod;
    }
    location ~ ^/api/identity-verification/(create|auth|resend|verify)$ {
        if ($request_method != POST) { return 405; }
        proxy_pass http://identity_java_prod;
    }
    location / { return 404; }
}
""".replace('@GATEWAY@', str(gateway)).replace('@SUBNET@', str(addr))).encode()


def probe(gw, workers, net, crypto):
    import re
    addr = info(gw)['NetworkSettings']['Networks'][net]['IPAddress']
    expected = {info(w)['NetworkSettings']['Networks'][crypto]['IPAddress'] for w in workers}
    require(len(expected) == 2, 'worker addresses')
    def curl(*args):
        return d('exec',gw,'curl','--noproxy','*','--max-time','3','-sS',*args)
    url = 'http://' + INGRESS + ':8080'
    for _ in range(12):
        data = curl('-i','-H','Host: '+JAVA,*([url+'/health']*8))
        hits = re.findall(r'(?im)^X-Identity-Upstream: ([0-9.]+):8080\s*$',data)
        if set(hits) == expected and len(hits)==8 and data.count('"service":"'+JAVA+'"')==8:
            break
        time.sleep(0.5)
    else:
        raise RuntimeError('incomplete Java health responses')
    for host,path,code in [(INGRESS,'/health','421'),(JAVA,'/api/v1/mobile-ok/results','404'),
                           (JAVA,'/api/identity-verification/create','405'),(JAVA,'/unknown','404')]:
        require(curl('-o','/dev/null','-w','%{http_code}','-H','Host: '+host,url+path)==code,'route guard')
    return addr


def check_platform(name, addr=None):
    # Empty verify fails before invoking the provider. Secrets stay inside the running process.
    d('exec',name,'node','-e',"""
    const e=process.env,base=e.MOBILE_OK_INTERNAL_RELAY_URL;
    const assert=require('node:assert/strict');
    (async()=>{
        assert.equal(base,'http://hihing-user-identity:8080');
        assert.equal(require('fs').readFileSync(e.MOBILE_OK_ROUTE_FILE,'utf8').trim(),'java-all');
        const ip=process.argv[1];
        const req=(path,options={})=>fetch((ip?'http://'+ip+':8080':base)+path,{
            ...options,redirect:'error',signal:AbortSignal.timeout(3500),
            headers:{'content-type':'application/json',...options.headers}});
        if(ip){
            const http=require('http');
            await new Promise((resolve,reject)=>{
                const r=http.get({host:ip,port:8080,path:'/health',headers:{host:'hihing-user-identity'},timeout:3000},res=>{
                    res.resume(); if(res.statusCode===200&&res.headers['x-identity-upstream'])resolve();else reject(Error())
                });r.on('error',reject);r.on('timeout',()=>r.destroy(Error()))
            });return;
        }
        const health=await req('/health');
        assert.equal((await health.json()).service,'hihing-user-identity');
        for(const [token,status] of [[e.MOBILE_OK_BRIDGE_SECRET,401],[e.MOBILE_OK_INTERNAL_RELAY_SECRET,400]]){
            const r=await req('/api/identity-verification/verify',{method:'POST',body:'{}',headers:{authorization:'Bearer '+token}});
            assert.equal(r.status,status);
        }
    })().catch(()=>process.exit(1))
    """,addr or '')


def drained(name, port):
    for _ in range(40):
        rows=d('exec',name,'cat','/proc/net/tcp','/proc/net/tcp6').splitlines()
        if not any(v[1].endswith(':%04X'%port) and v[3] in ('01','03','08')
                   for v in map(str.split,rows) if len(v)>3):
            return
        time.sleep(.4)
    raise RuntimeError('active requests on '+name)
