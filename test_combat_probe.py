import json
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

import numpy as np
from combat_probe import CombatProbe


class TestProbe(unittest.TestCase):
    def test_real_key_caption_required_and_flushes_on_stop(self):
        signal = threading.Event()
        def capture(pid, stop, feed):
            self.assertEqual(pid, 42)
            feed(np.zeros(3840), 48000)
            signal.wait(2)
            feed(np.sin(np.arange(3840)), 48000)
            stop.wait(2)
        with TemporaryDirectory() as folder, patch('game_loopback.capture', capture):
            p = CombatProbe(folder, lambda msg: None)
            worker=SimpleNamespace()
            p.start(42,worker=worker)
            try:
                self.assertIs(worker.assists,p)
                with patch('combat.defense_prompt',return_value=('guard',())):
                    self.assertTrue(worker.assists.allow(None,'dodge',False,True))
                    self.assertFalse(worker.assists.allow(None,'guard',False,True))
                    self.assertTrue(worker.assists.allow(None,'guard',True,True,repeat=True))
            finally:
                signal.set()
                p.close()
            data=json.loads((Path(folder)/'combat_audio.json').read_text())
            self.assertEqual([len(xs) for xs in data['train']], [1,0])
            self.assertFalse(p.thread.is_alive())
            self.assertIsNone(worker.assists)

    def test_preserves_existing_profile(self):
        with TemporaryDirectory() as folder, patch('game_loopback.capture') as capture:
            worker=SimpleNamespace(assists='profile')
            with self.assertRaisesRegex(RuntimeError,'已有战斗辅助'):
                CombatProbe(folder).start(42,worker=worker)
            capture.assert_not_called()
            self.assertEqual(worker.assists,'profile')

    def test_no_capture_no_test(self):
        with TemporaryDirectory() as folder, patch('game_loopback.capture',side_effect=RuntimeError('不可用')):
            with self.assertRaisesRegex(RuntimeError,'不可用'):
                CombatProbe(folder, lambda msg: None).start(42)
            self.assertFalse(list(Path(folder).iterdir()))
