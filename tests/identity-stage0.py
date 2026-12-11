#!/usr/bin/env python3
"""Offline gate tests. Do not use SSH, Docker, the real approval directory or a vendor."""
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
from unittest.mock import Mock, patch

repo = Path(__file__).resolve().parents[1]
assets = repo / 'deploy-gate/identity-stage0'
g = runpy.run_path(str(assets / 'hihing-identity-stage0'))['run'].__globals__
pin = 'a' * 64
sample = dict(site=g['SITE'], approved_egress_ipv4='8.8.8.8', egress_network_id=pin,
              nginx_image='sha256:' + pin, key_gid=33333, key_password='test', pilot_phone='01000000001',
              bridge_secret='b' * 64, crypto_secret='c' * 64, relay_secret='d' * 64, route_secret='e' * 64)


def reject(fn, *args):
    try:
        fn(*args)
    except (SystemExit, FileNotFoundError):
        return
    raise AssertionError('expected refusal')


g['validate'](sample)
for changes in (dict(site='https://mobile-ok-fixture.invalid'), dict(key_password='synthetic-test-only'),
                dict(pilot_phone=''), dict(pilot_phone='01000000000'), dict(pilot_phone='01000000001,01000000002'),
                dict(relay_secret='c' * 64), dict(egress_network_id=''), dict(key_gid=0)):
    reject(g['validate'], dict(sample, **changes))
java, bridge = (g['environment'](role, sample) for role in ('java', 'bridge'))
assert java['MOBILE_OK_CRYPTO_ONLY'] == '1' and 'MOBILE_OK_BRIDGE_SECRET' not in java
assert bridge['MOBILE_OK_MARKET_STAGE'] == '0' and 'MOBILE_OK_INTERNAL_RELAY_SECRET' not in bridge
assert bridge['PROD_SITE_URL'] == java['MOBILE_OK_SITE_URL'] == g['SITE']
print('PASS production binding, single pilot, key separation and fixed stage')
meta = dict(files={'java': dict(bytes=3, sha256=hashlib.sha256(b'abc').hexdigest())},
            stage=0, route='market', images={'java': 'sha256:' + pin, 'bridge': 'sha256:' + pin},
            source={'platform': '1' * 40})
meta['files']['java']['config'] = 'sha256:' + 'c' * 64
for driver, expected in [('overlay2', 'c'), ('overlayfs', 'a')]:
    with patch.dict(g, docker=Mock(return_value=driver)):
        assert g['runtime_id'](meta, 'java') == 'sha256:' + expected * 64
with patch.dict(g, docker=Mock(return_value='unknown')):
    reject(g['runtime_id'], meta, 'java')
with patch.dict(g, healthy=Mock(return_value=dict(Id=pin, Config={'Labels': {'com.docker.compose.service': 'market_backend'}}))):
    assert g['legacy_market']({'market_id': pin})['Id'] == pin
    reject(g['legacy_market'], {'market_id': 'b' * 64})
    g['healthy'].assert_called_with('hihing_market_backend_1')
print('PASS pinned legacy service and per-store Docker IDs')
with patch.dict(g, docker=Mock(return_value='')):
    for payload in [b'', b'ab', b'bad', b'abcd']:
        reject(g['load_image'], 'java', meta, io.BytesIO(payload))
    g['docker'].assert_not_called()
    g['docker'].return_value = g['JAVA'] + '-1'
    reject(g['install'], 'java', sample, meta, pin)
    assert g['docker'].call_count == 1
print('PASS truncated, changed, extended archive and existing instance rejected before loading')
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    route = root / 'routes/route'
    route.parent.mkdir(mode=0o755)
    route.write_text('bridge\n')
    approval = root / 'pilot.once'
    approval.write_text(pin)
    script = repo / 'deploy-gate/hihing-deploy-gate'
    for name, body in dict(sudo='printf "%s" "$*"', logger=':', ssh='exit 91').items():
        f = root / name
        f.write_text('#!/bin/sh\n' + body + '\n')
        f.chmod(0o755)
    env = dict(PATH=tmp + ':/usr/bin:/bin', SSH_CLIENT='127.0.0.1 0 22')
    for command in ['status', 'rollback', 'restore-0', 'prepare-1 ' + pin, 'stage-1 ' + pin, 'stage-1', 'stage-2 ' + pin,
                    'prepare-2 ' + pin, 'restore-1', 'restore-1 ' + pin, 'stage-2', 'stage-2 ' + pin + ' extra',
                    'prepare-2', 'stage-3 ' + pin, 'prepare-2 ' + pin + ';id',
                    'prepare-3 ' + pin, 'restore-2', 'stage-3', 'restore-2 ' + pin, 'prepare-3 ' + pin + ';id',
                    'stage-3 ' + pin + ' extra', 'stage-4 ' + pin, 'prepare-3',
                    'stage-3-all ' + pin, 'stage-3-all', 'stage-3-all ' + pin + ';id', 'stage-3-all ' + pin + ' extra',
                    'restore-pilot', 'restore-pilot ' + pin, 'stage-3-all *',
                    'restore-0 ' + pin, 'stage-1 ' + pin + ' extra', 'preflight ' + pin, 'install-java ' + pin, 'install-bridge ' + pin,
                    'upgrade-bridge ' + pin, 'upgrade-bridge', 'upgrade-java ' + pin, 'upgrade-bridge ' + pin + ' extra',
                    'pilot ' + pin, 'pilot', 'install-market ' + pin, 'install-java bad', 'status extra',
                    'install-java ' + pin + ';id', 'rollback\nid', 'pilot ' + pin + ' extra', 'restart platform']:
        result = sp.run(['bash', script], env=dict(env, SSH_ORIGINAL_COMMAND='identity-stage0 ' + command),
                        capture_output=True, text=True)
        if command.split()[0] in ('status', 'rollback', 'restore-0', 'restore-1', 'restore-2', 'restore-pilot') and len(command.split()) == 1 or command in [
                verb + ' ' + pin for verb in ('preflight', 'install-java', 'install-bridge', 'upgrade-bridge', 'pilot',
                                             'prepare-1', 'stage-1', 'prepare-2', 'stage-2', 'prepare-3', 'stage-3', 'stage-3-all')]:
            assert result.stdout.strip() == '-n /usr/local/sbin/hihing-identity-stage0 ' + command
        else:
            assert result.returncode == 126 and not result.stdout
    for arg in [[], ['--plan']]:
        assert 'OFFLINE' in sp.check_output(['bash', repo / 'bin/dp-identity-stage0', *arg], env=env, text=True)
    print('PASS no-SSH plan and exact allowlist including injection rejection')
    with patch.dict(g, ROOT=root, ROUTE=route, docker=Mock(side_effect=AssertionError)):
        # Model root ownership only for the test's temporary policy directories.
        real_lstat = Path.lstat
        def owned(p):
            st = real_lstat(p)
            if p in (root, route.parent, root / 'phase'):
                return Mock(st_uid=0, st_mode=st.st_mode)
            return st
        with patch.object(Path, 'lstat', owned):
            g['run'](['rollback'])
            assert route.read_text() == 'market\n' and not approval.exists()
            reject(g['run'], ['pilot', 'bad'])
            (root / 'approved.json').write_text(json.dumps(meta))
            (root / 'settings.json').write_text(json.dumps(sample))
            (root / 'key.dat').write_bytes(b'test')
            approved = hashlib.sha256((root / 'approved.json').read_bytes()).hexdigest()
            legacy = dict(Id=pin, Config={'Labels': {'com.docker.compose.service': 'market_backend'}},
                          RestartCount=0, State=dict(StartedAt='unchanged'))
            sample['market_id'] = pin
            sample['key_gid'] = (root / 'key.dat').stat().st_gid
            (root / 'settings.json').write_text(json.dumps(sample))
            with patch.dict(g, trusted=lambda p, *args: p.read_bytes(), healthy=Mock(return_value=legacy),
                            networks=Mock(), verify=Mock(), platforms=Mock(), validate=Mock()):
                reject(g['run'], ['pilot', pin])
                reject(g['run'], ['pilot', approved])
                approval.write_text(approved)
                g['platforms'].side_effect = SystemExit('stale platform')
                reject(g['run'], ['pilot', approved])
                assert route.read_text() == 'market\n' and approval.exists()
                g['platforms'].side_effect = None
                g['run'](['pilot', approved])
                assert route.read_text() == 'bridge\n' and not approval.exists()
                g['run'](['rollback'])
                reject(g['run'], ['pilot', approved])
                assert route.read_text() == 'market\n'
                stage = root / 'phase/stage'
                stage.parent.mkdir(mode=0o755)
                stage.parent.chmod(0o775)
                reject(g['phase_path'])
                stage.parent.chmod(0o755)
                stage.write_text('0\n')
                ticket = root / 'stage1.once'
                (root / 'approved.json').write_text(json.dumps(dict(meta, bridge_phase_file=True)))
                active = hashlib.sha256((root / 'approved.json').read_bytes()).hexdigest()
                ticket.write_text(active)
                reject(g['run'], ['stage-1', active])  # not a pilot yet
                route.write_text('bridge\n')
                reject(g['run'], ['stage-1', approved])
                ticket.write_text(approved)
                reject(g['run'], ['stage-1', active])
                ticket.write_text(active)
                g['platforms'].side_effect = [None, SystemExit('after switch')]
                reject(g['run'], ['stage-1', active])
                assert stage.read_text() == '0\n' and not ticket.exists()
                g['platforms'].side_effect = None
                ticket.write_text(active)
                g['run'](['stage-1', active])
                assert stage.read_text() == '1\n' and not ticket.exists()
                reject(g['run'], ['stage-1', active])
                g['run'](['restore-0'])
                assert stage.read_text() == '0\n' and route.read_text() == 'bridge\n'
                reject(g['run'], ['stage-1', active])
                ticket.write_text(active)
                g['run'](['rollback'])
                assert not ticket.exists() and route.read_text() == 'market\n'
                print('PASS stage 1 scoped approval, failed activation rollback and independent restore-0')
                ticket = root / 'stage2.once'
                route.write_text('bridge\n')
                stage.write_text('1\n')
                reject(g['run'], ['stage-2', active])
                (root / 'approved.json').write_text(json.dumps(dict(meta, bridge_phase_file=True, java_relay=True)))
                active = hashlib.sha256((root / 'approved.json').read_bytes()).hexdigest()
                with patch.dict(g, check_egress=Mock(), relay_probe=Mock()):
                    reject(g['run'], ['stage-2', active])
                    ticket.write_text(active)
                    g['check_egress'].side_effect = SystemExit('wrong IP')
                    reject(g['run'], ['stage-2', active])
                    assert stage.read_text() == '1\n' and ticket.exists()
                    g['check_egress'].side_effect = None
                    g['platforms'].side_effect = [None, SystemExit('after stage 2 activation')]
                    reject(g['run'], ['stage-2', active])
                    assert stage.read_text() == '1\n' and not ticket.exists()
                    g['platforms'].side_effect = None
                    ticket.write_text(active)
                    g['run'](['stage-2', active])
                    assert stage.read_text() == '2\n' and not ticket.exists()
                    reject(g['run'], ['stage-2', active])
                    g['run'](['restore-1'])
                    assert stage.read_text() == '1\n' and route.read_text() == 'bridge\n'
                    reject(g['run'], ['stage-2', active])
                    reject(g['run'], ['restore-1'])
                    print('PASS stage 2 requires relay, matching egress and one-shot permission, atomic restore-1')
                    stage.write_text('2\n')
                    ticket = root / 'stage3.once'
                    direct = dict(meta, direct=True, java_relay=True, stage2_pin=active, module_sha256=pin,
                                  source=dict(java='1'*40, platform='2'*40, market='3'*40))
                    prior = dict(meta, java_relay=True, bridge_phase_file=True, source=dict(platform='1'*40, market='3'*40))
                    (root / 'approved.json').write_text(json.dumps(prior))
                    direct['stage2_pin'] = hashlib.sha256((root / 'approved.json').read_bytes()).hexdigest()
                    candidate = root / 'direct.json'
                    candidate.write_text(json.dumps(direct))
                    digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
                    reject(g['run'], ['prepare-3', digest])
                    ticket.write_text(digest)
                    reject(g['run'], ['stage-3', digest])
                    reject(g['run'], ['prepare-3', active])
                    with patch.dict(g, prepare_three=Mock()):
                        g['run'](['prepare-3', digest])
                        g['prepare_three'].assert_called_once_with(sample, digest)
                    assert route.read_text() == 'bridge\n' and ticket.exists()
                    (root / 'direct.ready').write_text(digest)
                    reject(g['run'], ['prepare-3', digest])
                    candidate.write_text(json.dumps(dict(direct,stage2_pin=pin)))
                    reject(g['run'], ['stage-3', digest])
                    candidate.write_text(json.dumps(direct))
                    g['platforms'].side_effect = [None, None, SystemExit('after stage 3')]
                    reject(g['run'], ['stage-3', digest])
                    assert route.read_text() == 'bridge\n' and not ticket.exists()
                    g['platforms'].side_effect = None
                    ticket.write_text(digest)
                    g['run'](['stage-3', digest])
                    assert route.read_text() == 'java\n' and not ticket.exists() and stage.read_text() == '2\n'
                    g['run'](['status'])
                    reject(g['run'], ['stage-3-all', digest])
                    all_file, permission = root / 'all.json', root / 'all.once'
                    full = dict(direct, scope='all', pilot_pin=digest, module_sha256='e'*64,
                                source=dict(direct['source'],platform='4'*40, tools='5'*40))
                    all_file.write_text(json.dumps(full))
                    full_pin = hashlib.sha256(all_file.read_bytes()).hexdigest()
                    reject(g['run'], ['stage-3-all', full_pin])
                    permission.write_text(digest)
                    reject(g['run'], ['stage-3-all', full_pin])
                    permission.write_text(full_pin)
                    reject(g['run'], ['stage-3-all', digest])
                    all_file.write_text(json.dumps(dict(full, pilot_pin=pin)))
                    reject(g['run'], ['stage-3-all', full_pin])
                    all_file.write_text(json.dumps(full))
                    g['platforms'].side_effect = SystemExit('old Platform')
                    reject(g['run'], ['stage-3-all', full_pin])
                    assert permission.exists() and route.read_text() == 'java\n'
                    g['platforms'].side_effect = [None,None,SystemExit('failed post-check')]
                    reject(g['run'], ['stage-3-all', full_pin])
                    assert not permission.exists() and route.read_text() == 'java\n'
                    g['platforms'].side_effect = None
                    permission.write_text(full_pin)
                    g['run'](['stage-3-all', full_pin])
                    assert route.read_text() == 'java-all\n' and not permission.exists()
                    g['run'](['status'])
                    for verb in ('restore-0','restore-1','restore-2'):
                        reject(g['run'],[verb])
                    g['run'](['restore-pilot'])
                    reject(g['run'], ['stage-3-all', full_pin])
                    reject(g['run'], ['restore-pilot'])
                    assert route.read_text() == 'java\n'
                    permission.write_text(full_pin)
                    g['run'](['stage-3-all',full_pin])
                    with patch.dict(g, platforms=Mock(side_effect=AssertionError)):
                        g['run'](['rollback'])
                    assert route.read_text() == 'market\n' and stage.read_text() == '0\n'
                    print('PASS all users: prior pin, one-shot approval, failed activation, pilot and emergency market restores')
                    all_file.unlink()
                    route.write_text('java\n')
                    stage.write_text('2\n')
                    reject(g['run'], ['restore-0'])
                    reject(g['run'], ['restore-1'])
                    g['run'](['restore-2'])
                    assert route.read_text() == 'bridge\n' and stage.read_text() == '2\n'
                    reject(g['run'], ['stage-3', digest])
                    reject(g['run'], ['restore-2'])
                    print('PASS manifest-bound direct pilot, one-shot activation, failed switch and restore-2')
print('PASS missing approval, stale Platform, one-shot pilot, rollback without Git, Docker or SDK')

prior = dict(stage=0, route='market', release='old', module_sha256=pin, source=dict(platform='stable'),
             images=dict(java='same', bridge='old'), files=dict(java=dict(config='same')))
updated = dict(prior, images=dict(java='same', bridge='sha256:' + pin))
g['check_update'](prior, updated)
for bad in [prior, dict(updated, stage=1), dict(updated, route='bridge'), dict(updated, release='other'),
            dict(updated, module_sha256='other'), dict(updated, source=dict(platform='other')),
            dict(updated, files=dict(java=dict(config='other'))), dict(updated, images=dict(java='other', bridge='sha256:' + pin))]:
    reject(g['check_update'], prior, bad)
print('PASS Bridge-only update rejects Java, Platform, stage and route drift')
