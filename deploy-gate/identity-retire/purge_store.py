"""One approved, stopped legacy cluster. Never accept a target from the caller."""
import json
import os
from pathlib import Path
import shutil
import subprocess

DATA = Path('/home/hihing/postgres_data')
NAME = 'hihing-postgres-1'
CID = '04eefc06d552fa74b7e84124392316b09dc6554f1aab8826b9fb574536f2405b'
IMAGE = 'sha256:4c6b84596b025a66eb693e66fc93c62559df3afe144b3ddd46b217251f31020b'
TAG = 'hihing-postgres:latest'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def docker(*args):
    return subprocess.check_output(['/usr/bin/docker', *args], text=True, timeout=60).strip()


def validate_tree(root):
    cluster = root / '18/docker'
    require(root.resolve() == root and not any(p.is_symlink() for p in (root, root/'18', cluster)),
            'unexpected link')
    require(list(root.iterdir()) == [root/'18'] and list((root/'18').iterdir()) == [cluster],
            'unexpected cluster layout')
    require((cluster/'PG_VERSION').read_text().strip() == '18' and
            not os.path.lexists(cluster/'postmaster.pid') and
            not any((cluster/'pg_tblspc').iterdir()), 'cluster state changed')
    require(not any(p.is_symlink() for p in cluster.rglob('*')), 'external link')


def check_path():
    for path, inode in [(DATA, 2885214), (DATA/'18', 2885244), (DATA/'18/docker', 2885250)]:
        stat = path.lstat()
        require((stat.st_dev, stat.st_ino) == (64769, inode), 'directory changed')
    mounts = [line.split()[4] for line in Path('/proc/self/mountinfo').read_text().splitlines()]
    require(not any(m == str(DATA) or m.startswith(str(DATA) + '/') for m in mounts), 'nested mount')
    validate_tree(DATA)


def check_references():
    ids = docker('ps', '-aq', '--no-trunc').split()
    for obj in json.loads(docker('inspect', *ids)):
        if obj['Id'] == CID:
            continue
        require(obj['Image'] != IMAGE, 'shared image')
        for mount in obj['Mounts']:
            path = Path(mount['Source']).resolve()
            if path == Path('/') and not mount['RW']:
                continue
            require(path != DATA and DATA not in path.parents and path not in DATA.parents,
                    'shared storage')


def apply():
    require(os.getuid() == 0 and os.uname().nodename == 'mar1387-291790' and
            (DATA.parent/'NEW/.hihing-deploy-profile').read_text().strip() == 'prod', 'wrong host')
    obj = json.loads(docker('inspect', NAME))[0]
    state = obj['State']
    require(obj['Id'] == CID and obj['Image'] == IMAGE and state['Status'] == 'exited'
            and state['ExitCode'] == 0 and state['FinishedAt'] == '2026-12-11T16:08:11.984081034Z'
            and obj['HostConfig']['RestartPolicy']['Name'] == 'no'
            and 'POSTGRES_DB=horse-store' in obj['Config']['Env'], 'target changed')
    require([(m['Source'], m['Destination']) for m in obj['Mounts']] ==
            [(str(DATA), '/var/lib/postgresql')], 'unexpected storage')
    require(json.loads(docker('image', 'inspect', IMAGE))[0]['RepoTags'] == [TAG], 'tags changed')
    check_path()
    check_references()
    docker('container', 'rm', CID)
    check_references()
    check_path()
    shutil.rmtree(DATA)
    docker('image', 'rm', '--no-prune', IMAGE)
    require(not os.path.lexists(DATA) and CID not in docker('ps','-aq','--no-trunc').split()
            and IMAGE not in docker('image','ls','-aq','--no-trunc').split(), 'incomplete cleanup')
    print('PASS removed stopped horse-store cluster, container and dedicated image')
