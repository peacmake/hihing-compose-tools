#!/usr/bin/env python3
"""Rehearse the launcher with synthetic inputs only, even the egress stand-in is internal."""
import json
import os
import re
from pathlib import Path
import runpy
import secrets
import tempfile
import sys
import time

home = Path.home()
if home != Path('/home/hsmaster') or (home / '.hihing-deploy-profile').read_text().strip() != 'hs':
    raise SystemExit('staging only')
assets = Path(__file__).resolve().parents[1] / 'deploy-gate/identity-stage0'
g = runpy.run_path(str(assets / 'hihing-identity-stage0'))['launch'].__globals__
docker, inspect, check = g['docker'], g['inspect'], g['check']
token = 'identity-rehearsal-' + secrets.token_hex(6)
label = 'kr.co.hihing.rehearsal=' + token
networks = []
volume = 'hihing-identity-synthetic-v1'
check(inspect('volume', volume)['Labels']['kr.co.hihing.identity-staging'] == '1', 'synthetic keys')
images = {role: g['healthy'](svc + '-1')['Image'] for role, svc in g['ROLES'].items()}
cfg = {k + '_secret': secrets.token_hex(32) for k in ('crypto', 'route', 'relay', 'bridge')}
cfg.update(key_password='synthetic-test-only', pilot_phone='01000000000', key_gid=65534,
           nginx_image=g['healthy'](g['JAVA'] + '-router')['Image'])
back, front, out = (token + '-' + suffix for suffix in ('crypto', 'front', 'no-egress'))
launch = g['launch']
services = g['ROLES']
tests = Path(__file__).resolve().parent
platform = home / 'hihing-platform-api'
all_test = sys.argv[1:] == ['--all']
direct_test = all_test or sys.argv[1:] == ['--phase3']
relay_test = direct_test or sys.argv[1:] == ['--phase2']
check(relay_test or not sys.argv[1:], 'invalid fixture arguments')


def isolated(name, image, nets, probe, options, cmd, env, pin):
    if env:
        env['MOBILE_OK_KEY_FILE'] = '/synthetic/synthetic.dat'
        if 'MOBILE_OK_CRYPTO_ONLY' in env:
            env.update(MOBILE_OK_PROVIDER_ENV='development', MOBILE_OK_SITE_URL='https://mobile-ok-fixture.invalid')
        else:
            del env['PROD_SITE_URL']
            env.update(HIHING_IDENTITY_BRIDGE_PROFILE='staging', NODE_ENV='development',
                       DEV_SITE_URL='https://mobile-ok-fixture.invalid')
        options = ['--mount', 'type=volume,src=' + volume + ',dst=/synthetic,readonly', *options[4:]]
        if env.get('MOBILE_OK_CRYPTO_ONLY') == '0':
            check(relay_test and image == images['java'], 'relay fixture')
            options.extend(['--entrypoint=java', '-v', str(root / 'classes') + ':/fixture:ro'])
            cmd = ['-cp','build/classes:build/deps/*:/fixture','com.hihing.mobileok.Stage2Fixture']
    else:
        nets = [n.replace('alias=' + token + '-', 'alias=') for n in nets]
    check('market.hihing.co.kr' not in str(env), 'live site')
    check(name.startswith(token + '-'), 'test namespace')
    launch(name, image, nets, probe, ['--label', label, *options], cmd, env, pin)
    obj = g['healthy'](name)
    check(not obj['HostConfig']['PortBindings'] and set(obj['NetworkSettings']['Networks']) <= {back, front, out},
          'isolation')


def verify(role, *_):
    svc = services[role]
    router = token + '-' + svc + '-router'
    for _ in range(4):
        reply = json.loads(docker('exec', router, 'curl', '-fsS', '--max-time', '3', 'http://localhost:8080/health'))
        check(reply['service'] == svc, 'proxy target')
    print('PASS', svc, 'two healthy workers, nginx proxy, no published ports', flush=True)


def isolated_egress(name, _):
    check(set(g['healthy'](name)['NetworkSettings']['Networks']) == {out, back}
          and inspect('network', out)['Internal'], 'fixture egress isolation')


def prepare_fixture():
    revision = docker('image','inspect','-f','{{index .Config.Labels "org.opencontainers.image.revision"}}',images['java'])
    check(re.fullmatch('[0-9a-f]{40}',revision), 'Java revision')
    compiler = 'hihing-user-identity-verify:staging-' + revision[:12]
    check(inspect('image', compiler)['Config']['Labels']['org.opencontainers.image.revision'] == revision, 'compiler')
    classes = root / 'classes'
    classes.mkdir()
    docker('run','--rm','--pull=never','--network','none','--read-only','--tmpfs','/tmp','--cap-drop=ALL',
           '--user',str(os.getuid())+':'+str(os.getgid()),'-v',str(classes)+':/classes',
           '-v',str(tests / 'Stage2Fixture.java')+':/Stage2Fixture.java:ro','--entrypoint','javac',compiler,
           '--release','21','-cp','build/classes:build/deps/*','-d','/classes','/Stage2Fixture.java')
    for path in [classes,*classes.rglob('*')]:
        path.chmod(0o755 if path.is_dir() else 0o644)


def exercise_relay(meta, pin):
    release = (platform / '.nest-release').read_text().strip()
    check(re.fullmatch('[0-9]+-[0-9]+', release), 'Platform release')
    fixture = root / 'checks'
    fixture.mkdir()
    script = (platform / 'services/hihing-user-identity/test/rehearse.cjs').read_text()
    check(script.count(",isAdult:'Y'") == 2, 'optional field fixture')
    if all_test:
        check(script.count("const phone = '01000000000';") == 1 and script.count('pause,counts,person,phone\n') == 1,
              'multiple synthetic identities')
        script = script.replace("const phone = '01000000000';", "let phone = '01000000000';").replace(
            'pause,counts,person,phone\n', 'pause,counts,person,phone,logs,selectPhone:n=>{phone=n;person.phoneNumber=n;}\n')
    (fixture / 'rehearse.cjs').write_text(script.replace(",isAdult:'Y'",''))
    (fixture / 'parallel.cjs').write_bytes((tests / ('identity-all.cjs' if all_test else 'identity-stage1.cjs')).read_bytes())
    (root / 'pilot-secret').write_text(cfg['bridge_secret'])
    (root / 'pilot-secret').chmod(0o600)
    (root / 'stage2.once').write_text(pin)
    mounts = []
    if direct_test:
        g['stage_two'](cfg,meta,pin)
        # Use the real preparation and switch with disposable, unprivileged fixture files.
        (root / 'platform.env').write_text('MOBILE_OK_BRIDGE_SECRET=' + cfg['bridge_secret'] +
                                         '\nMOBILE_OK_PILOT_PHONES=' + cfg['pilot_phone'] + '\n')
        (root / 'stage3.once').write_text(pin)
        publish = g['publish']
        g['publish'] = lambda p, data, group=None: publish(p, data)
        try:
            g['prepare_three'](cfg,pin)
        finally:
            g['publish'] = publish
        (root / 'platform.env').chmod(0o600)
        mounts = ['-e','TEST_DIRECT=1','-v',str(root / 'platform.env')+':/run/platform.env:ro',
                  '-v',str(route.parent)+':/run/routes:ro']
        check(route.read_text() == 'bridge\n', 'prepare must not switch')
    runner = docker('run','-d','--pull=never','--label',label,'--network','name='+front,
                    '--network','name='+out+',alias=mobile-ok-fixture','--read-only','--tmpfs','/tmp:rw,nosuid,nodev,size=64m',
                    '--cap-drop=ALL','--security-opt=no-new-privileges','--user',str(os.getuid())+':'+str(os.getgid()),
                    *mounts,'-e','TEST_JAVA_RELAY=1','-v',str(fixture)+':/checks:ro','-v',str(root / 'pilot-secret')+':/run/pilot-secret:ro',
                    '-v',volume+':/synthetic:ro','-v',str(platform / '.nest-releases' / release)+':/platform/release:ro',
                    '-v',str(platform / 'node_modules')+':/platform/node_modules:ro','--entrypoint','sh',images['bridge'],
                    '-ec','mkdir /tmp/check; cp /synthetic/synthetic.* /tmp/check/; exec node /checks/rehearse.cjs /platform/release /app /tmp/check parallel')
    steps = ('3','all','pilot','again','market') if all_test else ('3','2') if direct_test else ('2','1')
    def runner_ok(ok, label):
        if not ok:
            # Emit source locations only, never include assertion values or payloads.
            logs = docker('logs',runner,stderr=g['sp'].STDOUT)
            print('Fixture stopped', re.findall(r'(?:parallel|rehearse)\.cjs:\d+:\d+',logs)[-6:],flush=True)
            raise SystemExit('STOP ' + label)
    for target in steps:
        for _ in range(120):
            if 'READY stage ' + target in docker('logs',runner):
                break
            runner_ok(inspect('container',runner)['State']['Running'], 'fixture exited before phase '+target)
            time.sleep(.25)
        else:
            raise SystemExit('STOP fixture timeout')
        if all_test and target != '3':
            if target in ('all','again'):
                ticket = root / 'all.once'
                ticket.write_text(pin)
                plan = dict(meta,scope='all')
                if target == 'all':
                    previous = g['platforms']
                    def fail_after_switch(*_):
                        if route.read_text().strip() == 'java-all':
                            raise RuntimeError('injected activation failure')
                    g['platforms'] = fail_after_switch
                    try:
                        g['all_members'](cfg,meta,plan,pin)
                        raise AssertionError('expected activation failure')
                    except RuntimeError as exc:
                        check(str(exc) == 'injected activation failure' and route.read_text() == 'java\n'
                              and not ticket.exists(), 'automatic restore')
                    finally:
                        g['platforms'] = previous
                    print('PASS injected all-member activation failure restored pilot and consumed permission', flush=True)
                    ticket.write_text(pin)
                g['all_members'](cfg,meta,plan,pin)
            elif target == 'pilot':
                g['restore_pilot']()
            else:
                g['rollback_market']()
            expected = {'pilot':'java','market':'market'}.get(target,'java-all')
            check(route.read_text().strip() == expected and not (root / 'all.once').exists(), 'scope transition')
            print('PASS effective scope',target,expected, flush=True)
        elif direct_test:
            if target == '3':
                g['stage_three'](cfg,meta,meta,pin)
            else:
                g['restore_two']()
            check(route.read_text().strip() == ('java' if target == '3' else 'bridge'), 'pilot route')
        elif target == '2':
            g['stage_two'](cfg,meta,pin)
        else:
            g['restore_one']()
        check(g['phase']() == ('0' if target == 'market' else '2' if direct_test else target), 'phase transition')
        for i in ('1','2'):
            n = g['ROLES']['bridge'] + '-' + i
            g['verify_phase'](n,g['healthy'](n))
        docker('exec',runner,'touch','/tmp/stage-'+target)
    runner_ok(docker('wait',runner) == '0' and 'PASS existing and pending' in docker('logs',runner), 'transaction counts')
    logs = '\n'.join(docker('logs', g['ROLES']['bridge']+'-'+i, stderr=g['sp'].STDOUT) for i in ('1','2'))
    check(not re.search('010[0-9]{8}|fixture-ci|fixture-di|합성데이터|19990101|unavailable|mismatch',logs), 'privacy or outage')
    first = 0 if direct_test else 3
    second = 2 if all_test else 3
    for item, count in [('stage1 token-requests ok',first), ('stage1 sms accepted',first), ('stage1 results ok',first),
                        ('stage2 create ok',second), ('stage2 auth accepted',second), ('stage2 resend accepted',second),
                        ('stage2 verify rejected',second), ('stage2 verify ok',second)]:
        check(logs.count('Mobile-OK ' + item) == count, 'incorrect event count ' + item)
    if all_test:
        print('PASS 14 flows across 4 Platform clients: 2 Bridge, 5 market, 7 Java, 14 SMS requests, 14 explicit resends, 28 verifications, no duplicates or fixture identifiers')
    elif direct_test:
        check(not (root / 'stage3.once').exists(), 'stage 3 permission consumed')
        print('PASS 2 -> 3 -> 2, three Bridge and three direct Java, one legacy, in-flight issued and SMS pending, wrong OTP, resend, invalid credential, no duplicates or fixture identifiers')
    else:
        print('PASS 1 -> 2 -> 1, 3 stage 1 and 3 stage 2, one legacy, in-flight issued and SMS pending, no duplicates or fixture identifiers')


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / 'router.conf').write_bytes((assets / 'router.conf').read_bytes())
    # Check the registration fragment against an explicit pre-existing network.
    (root / 'platform.env').write_text('MOBILE_OK_BRIDGE_SECRET=fixture\nMOBILE_OK_PILOT_PHONES=01000000000\n')
    template = (assets / 'platform.overlay.yml').read_text().replace('/etc/hihing/identity-stage0', tmp)
    (root / 'overlay.yml').write_text(template)
    base = dict(services={s: dict(image='fixture', networks=['current']) for s in g['PLATFORMS']},
                networks={'current': {}})
    (root / 'base.json').write_text(json.dumps(base))
    rendered = json.loads(docker('compose', '-f', str(root / 'base.json'), '-f', str(root / 'overlay.yml'),
                                 'config', '--format', 'json'))
    for svc in g['PLATFORMS']:
        service = rendered['services'][svc]
        check(set(service['networks']) == {'current', 'identity-front'}
              and service['environment']['MOBILE_OK_NEW_ROUTE'] == 'market'
              and service['volumes'][0]['read_only'], 'overlay')
    print('PASS Platform x4 overlay fixture preserves network and defaults to market', flush=True)
    g.update(ROLES={role: token + '-' + s for role, s in services.items()}, ROOT=root, BACK=back, FRONT=front, OUT=out, launch=isolated, verify=verify,
             trusted=lambda path: path.read_bytes(), load_image=lambda *args: None)
    try:
        for net in (back, front, out):
            networks.append(docker('network', 'create', '--internal', '--label', label, net))
            check(inspect('network', net)['Internal'], 'non-internal network')
        for role in ('java', 'bridge'):
            g['install'](role, cfg, dict(images=images), token)
        for i in ('1', '2'):
            docker('exec', token + '-' + g['BRIDGE'] + '-' + i, 'node', '-e',
                   """fetch('http://hihing-user-identity:8080/health').then(r=>r.json())
                   .then(j=>process.exit(j.service==='hihing-user-identity'?0:1)).catch(()=>process.exit(1))""")
        docker('run', '--rm', '--pull=never', '--network', front, '--read-only', '--cap-drop=ALL',
               '--entrypoint=node', images['bridge'], '-e',
               """fetch('http://hihing-user-identity-bridge:8080/health').then(r=>r.json())
               .then(j=>process.exit(j.service==='hihing-user-identity-bridge'?0:1)).catch(()=>process.exit(1))""")
        print('PASS isolated front -> Bridge and both Bridge workers -> Java', flush=True)
        route = root / 'routes/route'
        route.parent.mkdir()
        route.write_text('bridge\n')
        phase = root / 'phase/stage'
        phase.parent.mkdir(mode=0o755)
        phase.parent.chmod(0o755)
        phase.write_text('0\n')
        phase.chmod(0o644)
        g.update(phase_path=lambda: phase, trusted=lambda p, *_: p.read_bytes())
        (root / 'approved.json').write_text('previous')
        (root / 'next.json').write_text('candidate')
        g.update(ROUTE=route, legacy_market=lambda *_: None, networks=lambda *_: None, platforms=lambda *_: None)
        def slots():
            return [g['healthy'](g['ROLES']['bridge'] + '-' + i)['Id'] for i in ('1','2','router')]
        original = slots()
        meta = dict(images=images)
        candidate = dict(meta, bridge_phase_file=True)
        def inject(*_):
            raise RuntimeError('synthetic post-stop failure')
        g['networks'] = inject
        try:
            g['rotate'](cfg, meta, token, candidate, token + '-new', route='bridge')
            raise AssertionError('unexpected promotion')
        except RuntimeError as err:
            check(str(err) == 'synthetic post-stop failure', 'unexpected failure')
        check(slots() == original and (root / 'approved.json').read_text() == 'previous', 'restore workers')
        print('PASS previous workers restored after simulated post-stop failure', flush=True)
        g['networks'] = lambda *_: None
        g['rotate'](cfg, meta, token, candidate, token + '-new', route='bridge')
        after = slots()
        check(after[2] == original[2] and not set(after[:2]).intersection(original)
              and (root / 'approved.json').read_text() == 'candidate' and route.read_text() == 'bridge\n',
              'Bridge upgrade')
        print('PASS warm Bridge upgrade, unchanged router and stage 0 pilot', flush=True)
        (root / 'stage1.once').write_text(token + '-new')
        g['stage_one'](cfg, candidate, token + '-new')
        for value in ('1', '0'):
            if value == '0':
                g['publish'](phase, '0\n')
            check(g['phase']() == value, 'phase')
            for i in ('1', '2'):
                name = g['ROLES']['bridge'] + '-' + i
                g['verify_phase'](name, g['healthy'](name))
            check(slots() == after, 'unexpected replacement')
        print('PASS pilot stage 1 and restore 0 on both live replicas, no restarts', flush=True)
        if relay_test:
            prepare_fixture()
            g.update(check_egress=isolated_egress)
            g['publish'](phase, '1\n')
            (root / 'next.json').write_text('relay')
            relay = dict(candidate, java_relay=True)
            java_before = [g['healthy'](g['ROLES']['java']+'-'+i)['Id'] for i in ('1','2','router')]
            g['networks'] = inject
            try:
                g['rotate'](cfg,candidate,token+'-new',relay,token+'-relay',route='bridge')
                raise AssertionError('unexpected relay promotion')
            except RuntimeError as err:
                check(str(err) == 'synthetic post-stop failure', 'wrong failure')
            check(slots()==after and g['phase']()=='1' and java_before==
                  [g['healthy'](g['ROLES']['java']+'-'+i)['Id'] for i in ('1','2','router')], 'phase 1 fleet recovery')
            print('PASS all four prior workers restored at stage 1 following injected post-stop failure', flush=True)
            g['networks'] = lambda *_: None
            g['rotate'](cfg,candidate,token+'-new',relay,token+'-relay',route='bridge')
            check(g['phase']()=='1' and slots()[2]==after[2] and (root/'approved.json').read_text()=='relay', 'relay readiness')
            exercise_relay(relay,token+'-relay')
    finally:
        ids = docker('ps', '-aq', '--no-trunc', '--filter', 'label=' + label).splitlines()
        if ids:
            docker('rm', '-f', *ids)
        for net in reversed(networks):
            docker('network', 'rm', net)
        print('PASS isolated rehearsal resources released')
