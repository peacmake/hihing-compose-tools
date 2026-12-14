"""Dry-run the suspension planner. Stage checks use synthetic files and no published ports."""
from pathlib import Path
import json
import os
import subprocess as sp
import sys
import tempfile
from unittest.mock import patch

root=Path(__file__).resolve().parents[1]/'deploy-gate/identity-retire'
sys.path.insert(0,str(root))
import retire as r
from gateway import d,info
cron=b'* * * * * /home/hihing/NEW/cutover/daily-sync/sync-store-tables.sh >> log\n* * * * * /home/hihing/NEW/cutover/daily-sync/sync-chat-redis.sh >> log\n* * * * * /home/hihing/NEW/cutover/daily-sync/sync-market-files.sh >> log\n* * * * * /usr/bin/python3 -IB /home/hihing/.local/state/nginx-watch/watch.py\n'
out=r.crontab_change(cron)
assert out.count(b'# retained')==2 and out.replace(b'# retained legacy suspension ',b'')==cron
try:
    r.crontab_change(out)
    raise AssertionError('duplicate edits')
except RuntimeError:
    pass
with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp)
    r.STATE=base
    site=b'server {listen 8010;\n'+(root/'stage.inc').read_bytes()+b'        location /api/video/ {\n proxy_pass http://market_backend:3000; }}'
    (base/'market.with-relay').write_bytes(site)
    admin=b'server {listen 8011; location / { return 404; }\n        location /api/ {\n proxy_pass http://market_backend:3000; }}'
    rules=b"""groups:
  - name: test
    rules:
      - alert: MarketApiMissing
        expr: (sum(up{job="cadvisor"} == bool 1) * (count(container_last_seen{name="hihing_market_backend_1"}) or vector(0)) + (sum(up{job="cadvisor"} == bool 0) or vector(0))) < 1
        for: 1m
        labels:
          severity: warning
          name: hihing_market_backend_1
      - alert: OnBffBothMissing
        expr: up == 0
"""
    compose=b'services:\n'+b''.join(('  '+s+':\n    image: fixture\n').encode() for s in ('nginx','www','postgres','market_backend','market-redis-egress','redis'))
    original={r.SITE:site,r.ADMIN:admin,r.BASE:compose,r.RULES:rules}
    def model(path,data):
        if sys.argv[1:]==['--stage']:
            assert os.uname().nodename=='hihing-dev-server'
            return json.loads(sp.run(['docker','compose','-p','suspend-proof','-f','-','config','--format','json'],
                                      check=True,input=data,capture_output=True).stdout)
        names=['nginx','www','redis']
        if b'profiles:' not in data:
            names+=['postgres','market_backend','market-redis-egress']
        return dict(services=dict.fromkeys(names))
    with patch.object(r,'compose',model):
        candidate=r.plans(original)
    assert candidate[r.BASE].count(b'profiles:')==3
    assert b'/_hs/' in candidate[r.SITE] and b'identity-verification/callback' in candidate[r.SITE]
    assert candidate[r.RULES].count(b'alert: IdentityJava')==2 and b'MarketApiMissing' not in candidate[r.RULES]
    assert r.identity_alert_rules(candidate[r.RULES])==candidate[r.RULES]
    assert b'market_backend' not in candidate[r.SITE]+candidate[r.ADMIN]
    for path in r.FILES:
        f=base/path.name
        f.write_bytes(original[path])
        r.atomic(f,original[path],candidate[path])
        r.atomic(f,candidate[path],original[path])
        assert f.read_bytes()==original[path]
    print('PASS retained profiles, two disabled tasks, Java alerts, callback, no legacy upstream, file restore')
    if sys.argv[1:]==['--stage']:
        assert os.uname().nodename=='hihing-dev-server' and Path.home()==Path('/home/hsmaster')
        def check(service,entry,src,args):
            f=base/'fixture'
            f.write_bytes(src)
            f.chmod(0o644)
            user=['--user','hsmaster'] if entry=='nginx' else []
            sp.run(['docker','run','--rm','--network','none','--cap-drop','ALL','--security-opt','no-new-privileges',
                    *user,'-v',str(f)+':/tmp/fixture:ro','--entrypoint',entry,info(service)['Image'],*args],check=True)
        check('hihing-monitor-prometheus-1','/bin/promtool',candidate[r.RULES],['check','rules','/tmp/fixture'])
        rule_file=base/'identity-rules.yml'
        rule_file.write_bytes(candidate[r.RULES])
        one,two=r.WORKERS
        cases=[
            (1,[one,two],[]),
            (1,[one+'-warm-b33e85c137',two+'-warm-2986154'],[]),
            (1,[one+'-prior-32f0c65ff314',two],[(1,one)]),
            (1,[one,two+'-warm-unrelated'],[(2,two)]),
            (0,[],[]),
        ]
        tests=[]
        for up,names,missing in cases:
            series=[{'series':'up{job="cadvisor"}','values':f'{up}+0x4'}]
            series.extend({'series':f'container_last_seen{{job="cadvisor",name="{name}"}}',
                           'values':'1+0x4'} for name in names)
            alerts=[]
            for i,name in enumerate(r.WORKERS,1):
                expected=[{'exp_labels':{'severity':'warning','name':name}}] if (i,name) in missing else []
                alerts.append({'eval_time':'1m','alertname':f'IdentityJava{i}Missing','exp_alerts':expected})
            tests.append({'interval':'15s','input_series':series,'alert_rule_test':alerts})
        test_file=base/'identity-rules-test.yml'
        test_file.write_text(json.dumps(dict(rule_files=['identity-rules.yml'],evaluation_interval='15s',tests=tests)))
        base.chmod(0o755)
        sp.run(['docker','run','--rm','--network','none','--cap-drop','ALL','--security-opt','no-new-privileges',
                '-v',str(base)+':/fixture:ro','--entrypoint','/bin/promtool',info('hihing-monitor-prometheus-1')['Image'],
                'test','rules','/fixture/identity-rules-test.yml'],check=True)
        ng=b'events {} http { upstream hihing-platform-api {server 127.0.0.1:3311;} upstream identity_java_prod {server 127.0.0.1:3312;}\n'
        check('hsmaster-nginx-1','nginx',ng+candidate[r.SITE]+candidate[r.ADMIN]+b'}\n',['-t','-c','/tmp/fixture'])
        print('PASS stage isolated nginx -t and promtool check rules')
