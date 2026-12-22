"""Slow door OCR requires fresh confirmation of the door or grapple prompt."""
import unittest
from unittest.mock import patch

import numpy as np

from actions import DEFAULTS
from vision import Seen
from worker import Worker


class HotelDoorLatency(unittest.TestCase):
    def run_door(self, latency, same_view, action='turn_left', held=None):
        worker = Worker()
        worker.configure(dict(DEFAULTS, hotel=True, hotel_start=True, hotel_route=True,
                              hotel_claim=False, hotel_grapple=True,
                              assume_combat=True, background=True), True)
        checks = []

        def observe(hotel, *args):
            hotel.stage = 'doors'
            hotel.route.floor = 9
            if action == 'F':
                hotel.route.pending = 'grapple'
                hotel.route.door_hint = ('supply', 469, 300)
            checks.append(latency)
            clock.return_value += latency
            return Seen('希尔伯特旅馆 · 对准普通战斗门', action, (938, 600))

        with (patch('worker.Capture') as cam, patch('worker.Vision'),
              patch('worker.w') as win, patch('worker.is_game', return_value=True),
              patch('worker.locate', return_value=1),
              patch('worker.read_only', return_value=False),
              patch('worker.CLOCK', return_value=1.) as clock,
              patch('worker.Guard.observe', return_value=None),
              patch('worker.Hotel.observe', observe), patch('worker.Hotel.record'),
              patch('worker.same_door_view', return_value=same_view) as same,
              patch('worker.same_grapple_view', return_value=same_view) as hook,
              patch('worker.down', side_effect=lambda key: key == held),
              patch('worker.perform') as front,
              patch('worker.background_input', return_value=True) as back,
              patch.object(worker.exit, 'wait',
                           side_effect=lambda _: back.called or len(checks) >= 2)):
            win.GetForegroundWindow.return_value = 2
            win.IsWindow.return_value = True
            win.IsIconic.return_value = False
            cam.return_value.grab.return_value = np.zeros((720, 1280, 3), np.uint8)
            worker.loop()
        return worker, front, back, hook if action == 'F' else same

    def test_diagnostic_delays_need_fresh_same_door_view(self):
        for action, delay in (('turn_left', .828), ('turn_left', .89), ('turn_left', 1.094),
                              ('walk', .812), ('F', .1), ('F', .578), ('walk', 1.922), ('F', 1.922)):
            with self.subTest(action=action, delay=delay, same_view=True):
                worker, front, back, same = self.run_door(delay, True, action)
                self.assertTrue(same.called)
                back.assert_called_once()
                front.assert_not_called()
                self.assertEqual(back.call_args.args[1], action)
            with self.subTest(action=action, delay=delay, same_view=False):
                worker, front, back, same = self.run_door(delay, False, action)
                self.assertTrue(same.called)
                front.assert_not_called()
                back.assert_not_called()
                self.assertFalse([r for r in worker.journal.snapshot()
                                  if r['kind'] == 'input'])

    def test_grapple_defers_to_manual_input_even_after_matching(self):
        for key in (1, ord('F')):
            with self.subTest(key=key):
                _, front, back, hook = self.run_door(.578, True, 'F', held=key)
                self.assertTrue(hook.called)
                front.assert_not_called()
                back.assert_not_called()

    def test_clearly_stale_door_move_is_never_sent(self):
        for action in ('turn_left', 'walk', 'F'):
            for delay in (2., 3.):
                with self.subTest(action=action, delay=delay):
                    worker, front, back, same = self.run_door(delay, True, action)
                    same.assert_not_called()
                    front.assert_not_called()
                    back.assert_not_called()
                    self.assertFalse([r for r in worker.journal.snapshot()
                                      if r['kind'] == 'input'])


if __name__ == '__main__':
    unittest.main()
