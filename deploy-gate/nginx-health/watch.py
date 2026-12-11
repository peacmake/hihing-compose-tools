"""Production entry point. Share the staging failure policy and repair a detached TLS namespace."""
from pathlib import Path
import json
import os
import re
import importlib.util
import time

ROOT = Path('/home/hihing')
STATE = ROOT / '.local/state/nginx-watch'
NAME = 'hihing-nginx-1'
TLS = 'hihing-internal-origin-tls-1'
PROJECT = 'hihing'
HOST = 'mar1387-291790'
spec = importlib.util.spec_from_file_location('gateway_watch', Path(__file__).with_name('hs-nginx-watch.py'))
core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(core)
invoke = core.invoke


def namespace(cid):
    result = invoke('exec', cid, 'readlink', '/proc/1/ns/net')
    value = result.stdout.strip()
    if result.returncode or not re.fullmatch(r'net:\[\d+\]', value):
        raise RuntimeError('network inspect failed')
    return value


def sidecar(cid):
    result = invoke('inspect', '--type', 'container', TLS)
    if result.returncode:
        raise RuntimeError('missing TLS container')
    obj, = json.loads(result.stdout)
    labels = obj['Config']['Labels']
    if (obj['Name'] != '/' + TLS or labels.get('com.docker.compose.project') != PROJECT
            or labels.get('com.docker.compose.service') != 'internal-origin-tls'
            or obj['HostConfig']['NetworkMode'] != 'container:' + cid
            or obj['HostConfig']['RestartPolicy']['Name'] != 'unless-stopped'
            or obj['State']['Status'] != 'running' or obj['State']['Paused']):
        raise RuntimeError('TLS identity or state mismatch')
    return obj


def repair(gateway):
    obj = gateway()
    if obj['State'].get('Health', {}).get('Status') != 'healthy' or obj['State']['Status'] != 'running':
        return 'deferred'
    cid = obj['Id']
    peer = sidecar(cid)
    tid = peer['Id']
    if namespace(cid) == namespace(tid):
        return 'joined'
    file = STATE / 'tls-attempts.json'
    stamps = json.loads(file.read_text()) if file.exists() else []
    recent = [t for t in stamps if time.time() - t < 3600]
    if len(recent) >= 2 or (recent and time.time() - recent[-1] < 600):
        return 'cooldown'
    time.sleep(2)
    current = gateway()
    other = sidecar(cid)
    if (current['Id'] != cid or current['State']['StartedAt'] != obj['State']['StartedAt']
            or current['State']['Health']['Status'] != 'healthy' or other['Id'] != tid
            or other['State']['StartedAt'] != peer['State']['StartedAt']
            or namespace(cid) == namespace(tid) or (STATE / 'maintenance').exists()):
        return 'state-changed'
    core.save(file, recent + [time.time()])
    if invoke('restart', '--time', '10', tid, timeout=45).returncode:
        return 'restart-failed'
    for _ in range(10):
        time.sleep(1)
        if sidecar(cid)['Id'] == tid and namespace(tid) == namespace(cid):
            return 'rejoined'
    return 'restart-unverified'


def main():
    if os.uname().nodename != HOST or Path.home() != ROOT or os.getuid() != 1001:
        raise SystemExit('unexpected gateway host')
    core.NAME, core.PROJECT, core.STATE = NAME, PROJECT, STATE
    core.monitor(repair)


if __name__ == '__main__':
    main()
