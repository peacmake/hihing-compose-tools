import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import tempfile
import time
import unittest

spec = importlib.util.spec_from_file_location('watch', Path(__file__).parents[1]/'bin/hs-nginx-watch.py')
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)


def sample(**values):
    state = dict(Status='running', Paused=False, Restarting=False,
                 StartedAt='2025-01-01T00:00:00Z', Health={'Status': 'unhealthy', 'FailingStreak': 5})
    state.update(values)
    return {'Id': 'one', 'State': state}


class Watch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for key, value in [('STATE', Path(temp.name)), ('invoke', None), ('gateway', None)]:
            ctrl = patch.object(w, key, value) if value else patch.object(w, key)
            ctrl.start()
            self.addCleanup(ctrl.stop)
        pause = patch.object(w.time, 'sleep')
        pause.start()
        self.addCleanup(pause.stop)
        self.down = SimpleNamespace(returncode=28, stdout='000')
        self.ok = SimpleNamespace(returncode=0, stdout='200')

    def test_ignore(self):
        for obj in [sample(Status='exited'), sample(Paused=True), sample(Restarting=True),
                    sample(Health={'Status':'healthy'}), sample(Health={'Status':'unhealthy','FailingStreak':4}),
                    sample(StartedAt='2099-01-01T00:00:00Z')]:
            self.assertEqual(w.decide(obj, []), 'observe')
        for history in [[time.time()-30], [time.time()-1800,time.time()-900]]:
            self.assertEqual(w.decide(sample(), history), 'cooldown')
        (w.STATE / 'maintenance').touch()
        self.assertEqual(w.decide(sample(), []), 'maintenance')
        w.invoke.assert_not_called()

    def test_negative_checks(self):
        for status in ('200','401','404','421'):
            w.invoke.return_value = SimpleNamespace(returncode=0,stdout=status)
            self.assertEqual(w.decide(sample(), []), 'local-probe-not-confirmed')
        w.invoke.side_effect = [self.down,self.ok]
        self.assertEqual(w.decide(sample(), []), 'recovered')
        w.invoke.side_effect = [self.down,self.down,SimpleNamespace(returncode=1)]
        self.assertEqual(w.decide(sample(), []), 'config-invalid')
        w.invoke.side_effect = [self.down,self.down,self.ok]
        w.gateway.return_value = dict(sample(),Id='different')
        self.assertEqual(w.decide(sample(), []), 'state-changed')
        self.assertFalse((w.STATE/'attempts.json').exists())

    def test_restart(self):
        w.invoke.side_effect = [self.down,self.down,self.ok,self.ok]
        w.gateway.side_effect = [sample(),sample(StartedAt='2026-01-01T12:00:00Z', Health={'Status':'healthy'})]
        self.assertEqual(w.decide(sample(), []), 'restart-healthy')
        w.invoke.assert_called_with('restart','--time','10','one', timeout=45)
        self.assertTrue((w.STATE/'attempts.json').is_file())


if __name__ == '__main__':
    unittest.main()
