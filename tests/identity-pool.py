"""No Docker socket or credentials required."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('pool', Path(__file__).resolve().parents[1] / 'bin/identity-pool.py')
pool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pool)


class Pool(unittest.TestCase):
    def test_listener(self):
        cfg = pool.render('172.27.0.0/16', '172.27.0.1')
        self.assertEqual(cfg.count('listen '), 1)
        for line in ['listen identity-ingress-hs:8080 bind;', 'deny 172.27.0.1;',
                     'allow 172.27.0.0/16;', 'deny all;', 'access_log off;',
                     'proxy_next_upstream off;', 'location / { return 404; }']:
            self.assertIn(line, cfg)
        self.assertEqual(cfg.count(':8080 resolve '), 2)
        with self.assertRaises(RuntimeError):
            pool.render('8.8.8.0/24', '8.8.8.1')

    def rotate(self, fault):
        slot, peer = pool.SLOTS
        names = {'old': slot, 'new': slot + '-warm-21', 'peer': peer}
        history = []

        def worker(name):
            ident = name if name in names else next(i for i, n in names.items() if n == name)
            return ident, ident + '-ip'

        def call(op, *args):
            history.append((op, *args))
            if op == 'rename':
                key, name = args
                if fault == 'rename' and key == 'new' and name == slot:
                    raise RuntimeError('injected')
                self.assertNotIn(name, names.values())
                names[key] = name
            elif op == 'rm':
                del names[args[0]]
            elif op != 'stop':
                self.fail(op)

        def wait(addresses):
            self.assertEqual(addresses, {worker(n)[1] for n in pool.SLOTS})
            if fault == 'dns' and names['new'] == slot:
                raise RuntimeError('injected')

        def drain(old):
            if fault == 'drain' and old == 'old':
                raise RuntimeError('injected')
            history.append(('drained', old))

        with patch.object(pool, 'worker', worker), patch.object(pool, 'docker', call), \
                patch.object(pool, 'inspect', lambda k: {'Name': '/' + names[k]}), \
                patch.object(pool, 'wait_for', wait), patch.object(pool, 'drain', drain):
            if fault:
                with self.assertRaisesRegex(RuntimeError, 'injected'):
                    pool.promote(slot, 'old', 'new')
                self.assertEqual(names, {'old': slot, 'peer': peer})
                self.assertLess(history.index(('drained', 'new')), history.index(('rm', 'new')))
            else:
                pool.promote(slot, 'old', 'new')
                self.assertEqual(names['new'], slot)
                self.assertEqual(history[-1], ('drained', 'old'))
            self.assertNotIn(('rm', 'old'), history)

    def test_switch(self):
        self.rotate(None)

    def test_rollback(self):
        for fault in ('rename', 'dns', 'drain'):
            with self.subTest(fault=fault):
                self.rotate(fault)

    def test_drain(self):
        with patch.object(pool, 'docker', side_effect=['0: 111:1F90 xxx 01 z', '0: 111:1F90 xxx 06 z']), \
                patch.object(pool.time, 'sleep') as wait:
            pool.drain('old')
            wait.assert_called_once()


if __name__ == '__main__':
    unittest.main()
