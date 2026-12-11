#!/usr/bin/env python3
"""Rehearse the launcher with synthetic inputs only, even the egress stand-in is internal."""
import json
from pathlib import Path
import runpy
import secrets
import tempfile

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
        route = root / 'route'
        route.write_text('bridge\n')
        phase = root / 'phase/stage'
        phase.parent.mkdir(mode=0o755)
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
        def inject(_):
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
    finally:
        ids = docker('ps', '-aq', '--no-trunc', '--filter', 'label=' + label).splitlines()
        if ids:
            docker('rm', '-f', *ids)
        for net in reversed(networks):
            docker('network', 'rm', net)
        print('PASS isolated rehearsal resources released')
