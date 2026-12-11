"""Temporarily admit one digest through the existing staging-only SSH gate."""
import hashlib
import os
from pathlib import Path
import pwd
import shutil
import signal
import subprocess as sp
import tempfile
import time

GATE = Path('/usr/local/sbin/hihing-deploy-gate')
BASE = '577f876f8973cce9ecd9df4590704d5e5b4cc45a918cab1163a5b9c83eae195b'
DIR = Path('/run/hihing-nginx-health')
FILES = ('apply.py', 'health.inc', 'hs-nginx-watch.py', 'watch.py')


def replace(before, after):
    if GATE.read_bytes() != before or GATE.is_symlink() or GATE.stat().st_uid != 0:
        raise RuntimeError('gate changed')
    with tempfile.NamedTemporaryFile(dir=GATE.parent, delete=False) as f:
        f.write(after)
        os.fchmod(f.fileno(), 0o755)
    sp.run(['/bin/bash', '-n', f.name], check=True)
    os.replace(f.name, GATE)


def temporary(gate, digest):
    if hashlib.sha256(gate).hexdigest() != BASE:
        raise RuntimeError('gate version mismatch')
    marker = b'case "${verb}" in\n'
    if gate.count(marker) != 1:
        raise RuntimeError('gate layout')
    branch = b'''  nginx-health)
    [[ "$CMD" == "nginx-health DIGEST" ]] || deny "nginx-health digest"
    log "$CMD"
    dir=/run/hihing-nginx-health
    printf '%s' 'DIGEST' > "$dir/request"
    for ((i=0; i<120; i++)); do
      if [[ -f "$dir/result" ]]; then
        cat "$dir/result"
        [[ "$(<"$dir/result")" == PASS* ]]
        exit
      fi
      sleep 1
    done
    exit 124
    ;;
'''
    return gate.replace(marker, marker + branch.replace(b'DIGEST', digest.encode()))


def install(files, digest):
    if os.getuid() or os.uname().nodename != 'mar1387-291790' or os.getenv('SUDO_USER') != 'hsmaster':
        raise SystemExit('unexpected administrator')
    os.umask(0o077)
    original = GATE.read_bytes()
    candidate = temporary(original, digest)
    owner = pwd.getpwnam('hihing-deploy')
    DIR.mkdir()
    try:
        for name in FILES:
            path = DIR / name
            path.write_bytes(files[name])
            path.chmod(0o444)
        request = DIR / 'request'
        request.touch(mode=0o200)
        os.chown(request, owner.pw_uid, owner.pw_gid)
        DIR.chmod(0o755)
        def cancel(*_):
            raise SystemExit('registration cancelled')
        for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, cancel)
        replace(original, candidate)
        print('READY for staging dp-nginx-health for 10 minutes', flush=True)
        for _ in range(600):
            with request.open('rb') as stream:
                if stream.read(65) == digest.encode():
                    break
            time.sleep(1)
        else:
            raise SystemExit('registration expired')
        # Close admission before any change. Only the fixed, approved files run as hsmaster.
        replace(candidate, original)
        for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, signal.SIG_IGN)
        result = sp.run(['/usr/sbin/runuser', '-u', 'hsmaster', '--', '/usr/bin/env', '-i',
                         'HOME=/home/hihing', 'PATH=/usr/bin:/bin:/usr/sbin:/sbin',
                         '/usr/bin/python3', '-IB', DIR / 'apply.py'],
                        cwd='/home/hihing', stdin=sp.DEVNULL, capture_output=True, text=True)
        print(result.stdout, result.stderr, flush=True)
        report = DIR / 'summary'
        report.write_text(result.stdout if result.returncode == 0 else 'FAIL check administrator log\n')
        report.chmod(0o444)
        report.rename(DIR / 'result')
        time.sleep(5)
        raise SystemExit(result.returncode)
    finally:
        if GATE.read_bytes() == candidate:
            replace(candidate, original)
        shutil.rmtree(DIR)
