#!/usr/bin/env python3
"""Check the staging gateway once per minute. Docker handles process exits."""
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import subprocess
import time

NAME = 'hsmaster-nginx-1'
PROJECT = 'hsmaster'
ROOT = Path('/home/hsmaster')
STATE = ROOT / '.local/state/hs-nginx-watch'
PROBE = 'http://127.0.0.1:18082/health'
DOCKER = '/usr/bin/docker'


def invoke(*args, timeout=8):
    return subprocess.run([DOCKER, *args], capture_output=True, text=True, timeout=timeout)


def gateway():
    res = invoke('inspect', '--type', 'container', NAME)
    if res.returncode:
        raise RuntimeError('inspect failed')
    obj, = json.loads(res.stdout)
    labels = obj['Config']['Labels']
    if (obj['Name'] != '/' + NAME or labels.get('com.docker.compose.project') != PROJECT
            or labels.get('com.docker.compose.service') != 'nginx'
            or obj['HostConfig']['RestartPolicy']['Name'] != 'always'):
        raise RuntimeError('gateway identity mismatch')
    return obj


def failed(obj):
    state = obj['State']
    health = state.get('Health', {})
    start = dt.datetime.fromisoformat(state['StartedAt'][:19] + '+00:00').timestamp()
    return (state['Status'] == 'running' and not state['Paused'] and not state['Restarting']
            and health.get('Status') == 'unhealthy' and health.get('FailingStreak', 0) >= 5
            and time.time() - start >= 60)


def unresponsive(cid):
    result = invoke('exec', cid, 'curl', '--noproxy', '*', '-sS', '--max-time', '2',
                    '-o', '/dev/null', '-w', '%{http_code}', PROBE)
    # No restarts for a missing curl binary, denied probe or bad route.
    return ((result.returncode in (7, 28) and result.stdout == '000') or
            (result.returncode == 0 and result.stdout in ('500', '502', '503', '504')))


def save(file, data):
    tmp = file.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, sort_keys=True) + '\n')
    os.replace(tmp, file)


def decide(obj, history):
    cid, start = obj['Id'], obj['State']['StartedAt']
    if not failed(obj):
        return 'observe'
    if (STATE / 'maintenance').exists():
        return 'maintenance'
    if len(history) >= 2 or (history and time.time() - history[-1] < 600):
        return 'cooldown'
    if not unresponsive(cid):
        return 'local-probe-not-confirmed'
    time.sleep(3)
    if not unresponsive(cid):
        return 'recovered'
    if invoke('exec', cid, 'nginx', '-t').returncode:
        return 'config-invalid'
    current = gateway()
    if (current['Id'] != cid or current['State']['StartedAt'] != start or not failed(current)
            or (STATE / 'maintenance').exists()):
        return 'state-changed'
    save(STATE / 'attempts.json', history + [time.time()])
    if invoke('restart', '--time', '10', cid, timeout=45).returncode:
        return 'restart-failed'
    for _ in range(22):
        time.sleep(1)
        check = gateway()
        if check['Id'] != cid:
            return 'replaced'
        if (check['State']['StartedAt'] != start and
                check['State'].get('Health', {}).get('Status') == 'healthy'):
            return 'restart-healthy'
    return 'restart-unverified'


def monitor(after_check=None):
    os.umask(0o077)
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE / 'watch.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        record = {'at': dt.datetime.now(dt.timezone.utc).isoformat()}
        try:
            obj = gateway()
            record.update(id=obj['Id'][:12], health=obj['State'].get('Health', {}).get('Status'),
                          status=obj['State']['Status'])
            file = STATE / 'attempts.json'
            history = json.loads(file.read_text()) if file.exists() else []
            record['action'] = decide(obj, [t for t in history if time.time() - t < 3600])
            if after_check and not (STATE / 'maintenance').exists():
                try:
                    record['tls'] = after_check(gateway)
                except Exception as exc:
                    record['tls'] = 'error-' + type(exc).__name__
        except Exception as exc:
            record['action'] = 'error-' + type(exc).__name__
        save(STATE / 'last.json', record)
        if record['action'] != 'observe' or record.get('tls', 'joined') != 'joined':
            with (STATE / 'events.jsonl').open('a') as events:
                print(json.dumps(record, sort_keys=True), file=events)


def main():
    if (Path.home() != ROOT or os.uname().nodename != 'hihing-dev-server'
            or (ROOT / '.hihing-deploy-profile').read_text().strip() != 'hs'):
        raise SystemExit('staging only')
    monitor()


if __name__ == '__main__':
    main()
