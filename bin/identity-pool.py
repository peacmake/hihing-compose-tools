"""Staging only. Keep the shared gateway up while replacing Java workers."""
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

SERVICE = 'hihing-user-identity'
NET = SERVICE + '-staging'
GATEWAY = 'hsmaster-nginx-1'
LISTENER = 'identity-ingress-hs'
SLOTS = [SERVICE + '-1', SERVICE + '-2']


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True, timeout=30).strip()


def inspect(name):
    return json.loads(docker('inspect', name))[0]


def stage():
    home = Path.home()
    require(home == Path('/home/hsmaster') and os.uname().nodename == 'hihing-dev-server'
            and (home / '.hihing-deploy-profile').read_text().strip() == 'hs', 'staging only')
    network = json.loads(docker('network', 'inspect', NET))[0]
    require(network['Internal'] and network['Labels'].get('kr.co.hihing.identity-staging') == '1',
            'wrong identity network')
    return network


def render(subnet, gateway):
    network = ipaddress.IPv4Network(subnet)
    require(network.is_private and ipaddress.IPv4Address(gateway) in network, 'private network required')
    return """# Staging only. Keep this listener off the public and application interfaces.
upstream identity_java_hs {
    zone identity_java_hs 64k;
    resolver 127.0.0.11 valid=1s ipv6=off;
    resolver_timeout 2s;
    server hihing-user-identity-1:8080 resolve max_fails=1 fail_timeout=2s;
    server hihing-user-identity-2:8080 resolve max_fails=1 fail_timeout=2s;
}

server {
    listen identity-ingress-hs:8080 bind;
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
        proxy_pass http://identity_java_hs;
    }
    location ~ ^/api/v1/mobile-ok/(token-requests|auth-requests|verification-requests|results)$ {
        proxy_pass http://identity_java_hs;
    }
    location / { return 404; }
}
""".replace('@SUBNET@', str(network)).replace('@GATEWAY@', str(gateway))


def check_gateway():
    network = stage()
    gateway = inspect(GATEWAY)
    endpoint = gateway['NetworkSettings']['Networks'][NET]
    require({LISTENER, SERVICE}.issubset(endpoint['Aliases'])
            and gateway['Config']['Labels'].get('com.docker.compose.service') == 'nginx'
            and not gateway['HostConfig']['PortBindings'].get('8080/tcp'), 'wrong shared gateway')
    ipam, = network['IPAM']['Config']
    expected = render(ipam['Subnet'], ipam['Gateway'])
    require(expected.strip() in docker('exec', GATEWAY, 'nginx', '-T'), 'identity include not installed')


def worker(name):
    obj = inspect(name)
    labels = obj['Config']['Labels']
    networks = obj['NetworkSettings']['Networks']
    require(labels.get('kr.co.hihing.identity-staging') == '1'
            and labels.get('kr.co.hihing.identity-service') == SERVICE
            and obj['State']['Health']['Status'] == 'healthy'
            and set(networks) == {NET} and not obj['HostConfig']['PortBindings'], 'wrong Java worker')
    return obj['Id'], networks[NET]['IPAddress']


def samples():
    # The private alias is unique even during the one-time router handoff.
    reply = docker('exec', GATEWAY, 'curl', '--noproxy', '*', '-fsSi', '--max-time', '2',
                   '-H', 'Host: ' + SERVICE, *(['http://' + LISTENER + ':8080/health'] * 6))
    hits = re.findall(r'(?im)^X-Identity-Upstream: ([0-9.]+):8080\s*$', reply)
    require(len(hits) == 6 and reply.count('"service":"' + SERVICE + '"') == 6, 'wrong upstream')
    return set(hits)


def wait_for(addresses, seconds=20):
    deadline = time.monotonic() + seconds
    consecutive = 0
    while time.monotonic() < deadline:
        try:
            consecutive = consecutive + 1 if samples() == addresses else 0
        except (RuntimeError, subprocess.CalledProcessError):
            consecutive = 0
        if consecutive >= 3:
            return
        time.sleep(.6)
    raise RuntimeError('DNS targets did not converge')


def drain(container):
    # Wait only for the retiring JVM, not unrelated long-lived nginx WebSockets.
    for _ in range(60):
        table = docker('exec', container, 'cat', '/proc/net/tcp', '/proc/net/tcp6')
        if not any(row[1].endswith(':1F90') and row[3] in ('01', '03', '08')
                   for row in map(str.split, table.splitlines()) if len(row) >= 4):
            return
        time.sleep(.4)
    raise RuntimeError('Java requests still active')


def promote(slot, old, candidate):
    require(slot in SLOTS, 'invalid slot')
    peer = next(name for name in SLOTS if name != slot)
    old_id, old_ip = worker(slot)
    new_id, new_ip = worker(candidate)
    peer_id, peer_ip = worker(peer)
    require(old == old_id and candidate == new_id and len({old, candidate, peer_id}) == 3,
            'slot changed during deployment')
    warm = inspect(candidate)['Name'].lstrip('/')
    require(re.fullmatch(re.escape(slot) + r'-warm-[0-9]+', warm), 'unexpected candidate')
    wait_for({old_ip, peer_ip})
    docker('rename', old, slot + '-drain-' + old[:12])
    try:
        docker('rename', candidate, slot)
        wait_for({new_ip, peer_ip})
        drain(old)
        require(worker(slot) == (candidate, new_ip) and worker(peer) == (peer_id, peer_ip),
                'unhealthy replacement or peer')
    except BaseException:
        if inspect(candidate)['Name'] == '/' + slot:
            docker('rename', candidate, warm)
        docker('rename', old, slot)
        wait_for({old_ip, peer_ip})
        drain(candidate)
        docker('stop', '--time', '25', candidate)
        docker('rm', candidate)
        print('Restored previous Java slot and verified both backends', file=sys.stderr)
        raise
    print(slot, 'DNS switched, old requests drained')


if __name__ == '__main__':
    check_gateway()
    if sys.argv[1:] == ['check']:
        wait_for({worker(slot)[1] for slot in SLOTS})
        print('PASS private nginx listener and both Java workers')
    elif len(sys.argv) == 5 and sys.argv[1] == 'promote':
        promote(*sys.argv[2:])
    else:
        sys.exit('expected check or promote SLOT OLD_ID NEW_ID')
