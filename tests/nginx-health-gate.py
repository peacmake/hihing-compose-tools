"""Offline checks. Never connect to an SSH host."""
import hashlib
import io
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'deploy-gate/nginx-health'
reg = runpy.run_path(str(SRC / 'register.py'))
apply = runpy.run_path(str(SRC / 'apply.py'))
dp = runpy.run_path(str(ROOT / 'bin/dp-nginx-health'))


class Gate(unittest.TestCase):
    def test_only_approved_request(self):
        data = dp['bundle']()
        self.assertEqual(data, dp['bundle']())
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(set(z.namelist()), set(reg['FILES']) | {'register.py'})
            for key in z.namelist():
                if key.endswith('.py'):
                    compile(z.read(key), key, 'exec')
        digest = hashlib.sha256(data).hexdigest()
        raw = (ROOT / 'deploy-gate/hihing-deploy-gate').read_bytes()
        with self.assertRaises(RuntimeError):
            reg['temporary'](raw + b' ', digest)
        gate = reg['temporary'](raw, digest)
        sp.run(['bash', '-n'], input=gate, check=True)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / 'result').write_text('PASS test\n')
            program = gate.replace(b'/run/hihing-nginx-health', os.fsencode(path))
            program = program.replace(b'log() { logger', b'log() { :')
            def call(cmd):
                return sp.run(['bash'], input=program, capture_output=True,
                              env=dict(os.environ, SSH_ORIGINAL_COMMAND=cmd, SSH_CLIENT='127.0.0.1'))
            for bad in ('nginx-health', 'nginx-health ' + '0'*64, 'nginx-health '+digest+' extra',
                        'nginx-health '+digest+';id'):
                self.assertEqual(call(bad).returncode, 126)
                self.assertFalse((path / 'request').exists())
            self.assertEqual(call('ping').returncode, 0)
            self.assertEqual(call('nginx-health '+digest).returncode, 0)
            self.assertEqual((path / 'request').read_text(), digest)

    def test_backup_restore_preserves_intervening_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp)/'include'
            file.write_bytes(b'before')
            apply['install'](file, b'before', b'candidate')
            apply['install'](file, b'candidate', b'before')
            self.assertEqual(file.read_bytes(), b'before')
            file.write_bytes(b'edited')
            with self.assertRaises(RuntimeError):
                apply['install'](file, b'before', b'candidate')
            self.assertEqual(file.read_bytes(), b'edited')


if __name__ == '__main__':
    unittest.main()
