"""Only called by the approved staging request, under the hsmaster account."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import threading
import time

HOME = Path('/home/hihing')
SRC = Path(__file__).resolve().parent
NGINX = 'hihing-nginx-1'
TLS = 'hihing-internal-origin-tls-1'
INC = HOME / 'nginx/server.conf/new-stack/kr.co.hihing.internal-upstreams.conf'
YML = HOME / 'docker-compose.yml'
STATE = HOME / '.local/state/nginx-watch'
JOB = b'* * * * * /usr/bin/python3 -IB /home/hihing/.local/state/nginx-watch/watch.py\n'
OLD = b'["CMD", "curl", "-f", "http://localhost/"]'
NEW = b'["CMD", "curl", "--noproxy", "*", "-fsS", "--max-time", "2", "http://127.0.0.1:18082/health"]'
URLS = [('www.hihing.co.kr', '/health'), ('market1.hihing.co.kr', '/api/v1/business-info')]


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def run(*cmd, data=None):
    return sp.run(cmd, input=data, capture_output=True, check=True, timeout=20, cwd=HOME).stdout


def snapshot():
    objs = json.loads(run('docker', 'inspect', NGINX, TLS))
    return [(o['Id'], o['State']['StartedAt'], o['RestartCount']) for o in objs]


def docker(*args):
    return run('docker', 'exec', NGINX, *args)


def probe(host, path):
    result = docker('curl', '--noproxy', '*', '-sS', '--max-time', '3', '-o', '/dev/null',
                    '-w', '%{http_code}', '--resolve', host + ':443:127.0.0.1', 'https://' + host + path)
    require(result == b'200', 'HTTPS check failed')


def install(path, before, after):
    require(path.is_file() and not path.is_symlink() and path.read_bytes() == before, 'concurrent edit')
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(after)
        os.fchmod(tmp.fileno(), path.stat().st_mode & 0o777)
    os.replace(tmp.name, path)


def compose(data):
    return json.loads(run('docker', 'compose', '--project-directory', str(HOME), '-p', 'hihing',
                          '-f', '-', 'config', '--format', 'json', data=data))


def jobs():
    return run('crontab', '-l')


def watch_responses(stop, results):
    while not stop.is_set():
        for host, path in URLS:
            try:
                probe(host, path)
                results.append(True)
            except Exception:
                results.append(False)
        stop.wait(0.4)


def verify():
    for url in ('http://localhost/', 'http://127.0.0.1:18082/health'):
        response = docker('curl', '--noproxy', '*', '-fsS', '--max-time', '2', '-w', '%{http_code}', url)
        require(response.startswith(b'Active connections:') and response.endswith(b'200'), 'status failed')
    for target in URLS:
        probe(*target)
    require(json.loads(run('docker', 'inspect', NGINX))[0]['State']['Health']['Status'] == 'healthy',
            'Docker health failed')


def apply():
    require(os.getuid() == 1001 and os.uname().nodename == 'mar1387-291790' and Path.home() == HOME, 'host')
    os.umask(0o077)
    original = snapshot()
    require(original[0][0] == 'b799988ee3cb2a367b8565e7add12f3d475f139dbacc9497d5bb5e703586c46a'
            and original[1][0] == 'a7054d71afe095e700fc1db43e3ab508358abcc9715cea3ae1b59a25104391ce', 'IDs')
    for path, digest in [(HOME / 'nginx/nginx.conf', '617baecacca0eaa70106d2f70b39210d05af8640c7c283719a9fc8d991a03fef'),
                         (INC, '2b32289589e5f12b029fbde05c7cea76048c3b6e73d765c227077a5118cf0153'),
                         (YML, 'df7114b9425f96cd2a8571e7ed9e69a30cfb4f5c6434f9644cf84560fb946737')]:
        require(hashlib.sha256(path.read_bytes()).hexdigest() == digest, 'configuration drift')
    require(b'worker_processes auto;' in docker('cat', '/etc/nginx/nginx.conf').splitlines()
            or b'worker_processes auto;' in b' '.join(docker('cat', '/etc/nginx/nginx.conf').split()), 'workers')
    require(len(docker('cat', '/proc/1/task/1/children').split()) >= 8, 'workers missing')
    require(run('systemctl', 'is-active', 'cron').strip() == b'active', 'cron')
    docker('nginx', '-t')
    for target in URLS:
        probe(*target)
    old = jobs()
    require(old.endswith(b'\n') and b'nginx-watch' not in old and not STATE.exists(), 'watch already present')
    inc, yml = INC.read_bytes(), YML.read_bytes()
    new_inc = inc + b'\n' + (SRC / 'health.inc').read_bytes()
    require(yml.count(OLD) == 1, 'healthcheck changed')
    new_yml = yml.replace(OLD, NEW)
    expected = compose(yml)
    expected['services']['nginx']['healthcheck']['test'] = json.loads(NEW)
    require(compose(new_yml) == expected, 'unexpected compose changes')
    STATE.mkdir(mode=0o700)
    for key, value in [('include', inc), ('compose', yml), ('cron', old)]:
        (STATE / (key + '.before')).write_bytes(value)
    for file in ['watch.py', 'hs-nginx-watch.py']:
        shutil.copyfile(SRC / file, STATE / file)
    stop, checks = threading.Event(), []
    marker = STATE / 'maintenance'
    marker.touch()
    reload_sent = False
    changed = []
    try:
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            task = pool.submit(watch_responses, stop, checks)
            try:
                require(snapshot() == original, 'changed container')
                install(INC, inc, new_inc)
                changed.append((INC, new_inc, inc))
                docker('nginx', '-t')
                reload_sent = True
                docker('nginx', '-s', 'reload')
                time.sleep(2)
                verify()
                install(YML, yml, new_yml)
                changed.append((YML, new_yml, yml))
                require(jobs() == old, 'cron changed')
                run('crontab', '-', data=old + JOB)
                require(jobs() == old + JOB, 'cron mismatch')
                time.sleep(5)
                verify()
                require(snapshot() == original, 'unexpected restart')
            finally:
                stop.set()
                task.result()
        require(len(checks) >= 4 and all(checks), 'HTTPS interruption')
        # A dry observation cannot restart either service during installation.
        run('/usr/bin/python3', '-IB', STATE / 'watch.py')
        record = json.loads((STATE / 'last.json').read_text())
        require(record['health'] == 'healthy' and record['action'] == 'observe', 'watch failed')
        require(docker('readlink', '/proc/1/ns/net') == run('docker', 'exec', TLS, 'readlink',
                                                         '/proc/1/ns/net'), 'namespace')
        marker.unlink()
        print('PASS reload, unchanged nginx and TLS, HTTPS 200 samples', len(checks), flush=True)
    except BaseException:
        marker.touch()
        if jobs() == old + JOB:
            run('crontab', '-', data=old)
        for path, after, before in reversed(changed):
            install(path, after, before)
        if reload_sent:
            docker('nginx', '-t')
            docker('nginx', '-s', 'reload')
        print('Rolled back, inspection required', flush=True)
        raise


if __name__ == '__main__':
    apply()
