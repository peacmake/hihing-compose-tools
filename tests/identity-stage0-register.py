"""Local-only first install and failure cleanup, without root, network, Docker or a real phone."""
import hashlib
import json
from pathlib import Path
import runpy
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

assets = Path(__file__).resolve().parents[1] / 'deploy-gate/identity-stage0'
with patch.dict(sys.modules, dotenv=SimpleNamespace(dotenv_values=Mock())):
    g = runpy.run_path(str(assets / 'register.py'))['provision'].__globals__
pin = 'e' * 64
meta = dict(stage=0,route='market',files={k:dict(config='sha256:' + pin) for k in ('bridge','java')})
files = {p.name:p.read_bytes() for p in [assets.parent / 'hihing-deploy-gate', assets / 'hihing-identity-stage0',
                                       assets / 'router.conf', assets / 'sudoers']}
files['manifest.json'] = json.dumps(meta).encode()
digest = hashlib.sha256(files['manifest.json']).hexdigest()
for fail in (True, False):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        gate = root / 'hihing-deploy-gate'
        gate.write_bytes(b'original')
        helper = root / 'hihing-identity-stage0'
        policy = root / 'policy'
        cfg = root / 'config/identity-stage0'
        legacy = root / 'legacy'
        (legacy / 'config').mkdir(parents=True)
        (legacy / 'config/mok_keyInfo_prod.dat').write_bytes(b'synthetic')
        def save(path, data, mode, gid=0):
            path.write_bytes(data)
            path.chmod(mode)
        def run(argv, **kw):
            if fail and argv[0].endswith('runuser'):
                raise RuntimeError('failed gate preflight')
        def show(*a):
            if a[:2] == ('network','create'):
                return a[-1]
            return ''
        realstat = Path.lstat
        def owner(p):
            if p==gate:
                return SimpleNamespace(st_uid=0,st_mode=realstat(p).st_mode)
            return realstat(p)
        def inspect(name):
            return dict(Config={'Labels':{'com.docker.compose.service':'market_backend'}}, Image=pin)
        old = g['os'].umask(0o077)
        try:
            with patch.dict(g, ROOT=cfg, GATE=gate, POLICY=policy, LEGACY=legacy, HELPER=helper, put=save,
                            GATE_BEFORE=hashlib.sha256(gate.read_bytes()).hexdigest(), pilot=lambda:'01000000001',
                            egress=lambda:'ok', docker=show, inspect=inspect, baseline=lambda n:(pin,'up',0),
                            sp=SimpleNamespace(run=run,DEVNULL=None),
                            dotenv_values=lambda *a,**kw:dict(MOBILE_OK_KEY_PASSWORD='stub',MOBILE_OK_PREFIX_ID='HIHING',
                                                            PROD_SITE_URL=g['SITE'])), \
                 patch.object(g['os'],'geteuid',return_value=0), patch.object(Path,'lstat',owner), \
                 patch.object(Path,'read_text',return_value='prod'), \
                 patch.object(g['grp'],'getgrnam',side_effect=[KeyError(),SimpleNamespace(gr_gid=550)]):
                try:
                    g['provision'](files,pin,pin,digest)
                    assert not fail
                except RuntimeError:
                    assert fail
        finally:
            g['os'].umask(old)
        assert (legacy/'config/mok_keyInfo_prod.dat').read_bytes()==b'synthetic'
        if fail:
            assert gate.read_bytes()==b'original' and not cfg.exists() and not policy.exists() and not helper.exists()
        else:
            assert gate.read_bytes()==files[gate.name] and helper.exists() and policy.exists()
            assert (cfg/'routes/route').read_text().strip()=='market' and not (cfg/'pilot.once').exists()
            assert (cfg/'gate.before').read_bytes()==b'original'
print('PASS isolated admin registration, no pilot, unchanged legacy, restore on gate failure')
