"""One-time provisioning from an independently verified admin bundle on the API host.

No production app, Compose, public ingress, SSH key or legacy container changes.
The operator authenticates with sudo and enters a single pilot privately on the TTY.
"""
import fcntl
import getpass
import grp
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import subprocess as sp
import sys
import tempfile
import urllib.request

from dotenv import dotenv_values

ROOT = Path('/etc/hihing/identity-stage0')
GATE = Path('/usr/local/sbin/hihing-deploy-gate')
HELPER = GATE.with_name('hihing-identity-stage0')
POLICY = Path('/etc/sudoers.d/hihing-identity-stage0')
GATE_BEFORE = '5675c75a3d67836d19b5246cdce04cf74a900d6d9d71297d13d6b3c18bc997d9'
LEGACY = Path('/home/hihing/market_backend')
NETWORKS = ('hihing-identity-crypto', 'hihing-identity-front', 'hihing-identity-egress')
SITE = 'https://market.hihing.co.kr'
GROUP = 'hihing-identity-key'


def require(ok, message):
    if not ok:
        raise SystemExit('STOP ' + message)


def docker(*args):
    return sp.check_output(['/usr/bin/docker', *args], timeout=45, stderr=sp.DEVNULL).decode().strip()


def inspect(name):
    return json.loads(docker('container', 'inspect', name))[0]


def baseline(name):
    obj = inspect(name)
    require(obj['State']['Health']['Status'] == 'healthy', name)
    return obj['Id'], obj['State']['StartedAt'], obj['RestartCount']


def egress():
    sites = set(socket.gethostbyname_ex('market.hihing.co.kr')[2])
    require(len(sites) == 1 and ipaddress.IPv4Address(next(iter(sites))).is_global, 'registered DNS')
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            'https://checkip.amazonaws.com/', timeout=8) as response:
        ip = response.read(64).decode().strip()
    require(ip in sites, 'host egress and registration differ')
    return ip


def put(path, data, mode, gid=0):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        f.flush()
        os.fchown(f.fileno(), 0, gid)
        os.fchmod(f.fileno(), mode)
        os.fsync(f.fileno())
    os.replace(f.name, path)


def pilot():
    require(sys.stdin.isatty() and sys.stderr.isatty(), 'interactive administrator terminal required')
    for _ in range(3):
        value = getpass.getpass('실인증에 사용할 지정 번호 11자리 (입력 숨김, 발송 없음) > ').strip()
        if re.fullmatch('010[0-9]{8}', value) and value != '01000000000':
            if value == getpass.getpass('같은 지정 번호를 다시 입력하세요 > ').strip():
                return value
        print('번호 형식 또는 재입력 값이 다릅니다.')
    raise SystemExit('STOP invalid pilot, no changes')


def provision(files, market_id, router_id, digest):
    require(os.geteuid() == 0 and Path('/home/hihing/NEW/.hihing-deploy-profile').read_text().strip() == 'prod',
            'production administrator only')
    require(GATE.lstat().st_uid == 0 and stat.S_ISREG(GATE.lstat().st_mode)
            and hashlib.sha256(GATE.read_bytes()).hexdigest() == GATE_BEFORE, 'unexpected existing gate')
    require(not any(os.path.lexists(p) for p in (ROOT, HELPER, POLICY)), 'existing installation')
    require(not os.path.lexists(ROOT.parent) or (stat.S_ISDIR(ROOT.parent.lstat().st_mode)
            and ROOT.parent.stat().st_uid == 0 and not ROOT.parent.stat().st_mode & 0o022), 'parent')
    require(hashlib.sha256(files['manifest.json']).hexdigest() == digest, 'manifest')
    manifest = json.loads(files['manifest.json'])
    require(manifest['route'] == 'market' and manifest['stage'] == 0 and not manifest.get('java_relay'), 'initial stage')
    for role in ('java', 'bridge'):
        require(re.fullmatch('sha256:[a-f0-9]{64}', manifest['files'][role]['config']), 'unverified image')
    sp.run(['/usr/bin/bash', '-n'], input=files['hihing-deploy-gate'], check=True)
    sp.run(['/usr/sbin/visudo', '-cf', '-'], input=files['sudoers'], check=True, stdout=sp.DEVNULL)
    compile(files[HELPER.name], str(HELPER), 'exec')
    market = 'hihing_market_backend_1'
    prior = baseline(market)
    require(prior[0] == market_id and inspect(market)['Config']['Labels']['com.docker.compose.service']
            == 'market_backend', 'legacy baseline')
    require(inspect('hihing-nginx-1')['Image'] == router_id, 'router image drift')
    for i in range(1, 5):
        baseline('hihing-platform-api-' + str(i))
    require(not set(NETWORKS) & set(docker('network', 'ls', '--format', '{{.Name}}').splitlines()), 'network collision')
    require(not any(n.startswith('hihing-user-identity') for n in docker('ps','-a','--format','{{.Names}}').splitlines()),
            'container collision')
    values = dotenv_values(LEGACY / '.env', interpolate=False)
    key = LEGACY / 'config/mok_keyInfo_prod.dat'
    require(values.get('PROD_SITE_URL') == SITE and values.get('MOBILE_OK_PREFIX_ID') == 'HIHING'
            and values.get('MOBILE_OK_KEY_PASSWORD') and stat.S_ISREG(key.lstat().st_mode), 'registered key source')
    key_bytes = key.read_bytes()
    require(0 < len(key_bytes) < 65536, 'key size')
    ip = egress()
    try:
        grp.getgrnam(GROUP)
    except KeyError:
        pass
    else:
        raise SystemExit('STOP existing key group')
    number = pilot()
    require(prior == baseline(market) and egress() == ip, 'environment changed')
    # All files and network IDs below are exclusive to this installation.
    os.umask(0o077)
    made = []
    dirs = []
    paths = []
    group_added = False
    changed = False
    def create(path, data, mode, gid=0):
        require(not os.path.lexists(path), 'occupied destination')
        put(path, data, mode, gid)
        paths.append(path)
    try:
        for folder in (ROOT.parent, ROOT, ROOT / 'routes', ROOT / 'phase'):
            if not folder.exists():
                folder.mkdir()
                dirs.append(folder)
                folder.chmod(0o755)
        create(ROOT / 'phase/stage', b'0\n', 0o644)
        sp.run(['/usr/sbin/groupadd', '--system', GROUP], check=True)
        group_added = True
        gid = grp.getgrnam(GROUP).gr_gid
        for net in NETWORKS:
            extra = ['--internal'] if net != NETWORKS[-1] else []
            made.append(docker('network', 'create', '--driver', 'bridge', *extra,
                               '--label', 'kr.co.hihing.identity-stage0=' + digest, net))
        cfg = dict(site=SITE, approved_egress_ipv4=ip, egress_network_id=made[-1], market_id=market_id,
                   nginx_image=router_id, key_gid=gid, key_password=values['MOBILE_OK_KEY_PASSWORD'], pilot_phone=number)
        for k in ('bridge', 'route', 'crypto', 'relay'):
            cfg[k + '_secret'] = secrets.token_hex(32)
        create(ROOT / 'gate.before', GATE.read_bytes(), 0o600)
        create(ROOT / 'approved.json', files['manifest.json'], 0o600)
        create(ROOT / 'settings.json', json.dumps(cfg).encode(), 0o600)
        create(ROOT / 'key.dat', key_bytes, 0o640, gid)
        create(ROOT / 'router.conf', files['router.conf'], 0o644)
        create(ROOT / 'routes/route', b'market\n', 0o644)
        create(HELPER, files[HELPER.name], 0o700)
        sp.run([str(HELPER), 'preflight', digest], check=True, timeout=90)
        require(prior == baseline(market) and hashlib.sha256(GATE.read_bytes()).hexdigest() == GATE_BEFORE, 'drift')
        create(POLICY, files['sudoers'], 0o440)
        sp.run(['/usr/sbin/visudo', '-c'], check=True, stdout=sp.DEVNULL)
        put(GATE, files[GATE.name], 0o755)
        changed = True
        sp.run(['/usr/sbin/runuser', '-u', 'hihing-deploy', '--', '/usr/bin/env',
                'SSH_CLIENT=127.0.0.1 0 22', 'SSH_ORIGINAL_COMMAND=identity-stage0 preflight ' + digest,
                str(GATE)], check=True, timeout=90)
        require(prior == baseline(market), 'legacy changed')
    except BaseException:
        if changed:
            put(GATE, (ROOT / 'gate.before').read_bytes(), 0o755)
        for path in reversed(paths):
            path.unlink(missing_ok=True)
        for net in reversed(made):
            sp.run(['/usr/bin/docker', 'network', 'rm', net], check=False)
        if group_added:
            sp.run(['/usr/sbin/groupdel', GROUP], check=False)
        for folder in reversed(dirs):
            folder.rmdir()
        raise
    print('PASS 관리자 등록 완료. 신규 거래 market 유지. 실인증 전환 없음.')


def main(files, market_id, router_id, digest):
    os.environ.clear()
    os.environ['PATH'] = '/usr/sbin:/usr/bin:/sbin:/bin'
    try:
        with open('/run/hihing-register-identity-stage0.lock', 'a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            provision(files, market_id, router_id, digest)
    except Exception as exc:
        raise SystemExit('STOP registration ' + type(exc).__name__)
