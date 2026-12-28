"""Offline hotel countdown checks using local HUD anchors and synthetic text."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import cv2
import numpy as np

from actions import DEFAULTS
from hotel import Hotel, T
from hotel_timer import HotelTimer, read_timer


def frame(text='02:59', shift=0):
    g = np.zeros((720, 1280), np.uint8)
    for key in ('clock', 'exit'):
        x, y = map(int, T['xy_'+key])
        h, w = T[key].shape
        g[y:y+h, x+shift:x+shift+w] = T[key]
    cv2.putText(g, text, (622+shift, 126), cv2.FONT_HERSHEY_SIMPLEX, .55, 255, 1, cv2.LINE_AA)
    return g


class TimerChecks(unittest.TestCase):
    def setUp(self):
        self.timer = HotelTimer(T)
        self.g = frame()
        self.ocr = Mock()
        self.v = SimpleNamespace(ocr=SimpleNamespace(ocr=self.ocr))

    def feed(self, now, value, kind='normal', conf=.99):
        self.ocr.return_value = [[(value, conf)]]
        self.timer.observe(self.g, now, self.v, kind=kind)
        return self.timer.protects(now, kind=kind)

    def test_one_line_anchor_and_crop(self):
        self.ocr.return_value = [[('02:59', .98)]]
        for shift in (-3, 0, 3):
            self.assertEqual(read_timer(frame(shift=shift), self.v, T), 179)
            self.assertEqual(self.ocr.call_args.args[0].shape, (30, 78, 3))
            self.assertEqual(self.ocr.call_args.kwargs, dict(det=False, cls=False))

    def test_hidden_anchor_unknown_format_and_ambiguous_ocr_do_not_count(self):
        for y in (25, 109):
            hidden = self.g.copy()
            hidden[y:y+22] = 0
            self.assertIsNone(read_timer(hidden, self.v, T))
        for missing in (None, self.g[:250], frame('')):
            self.assertIsNone(read_timer(missing, self.v, T))
        self.ocr.assert_not_called()
        for result in (None, [], [[]], [[('3:60', .99)]], [[('2:3', .98)]],
                       [[('01:08', .92)]], [[('2/12', .98)]], [[('2:04', .99), ('03', .98)]]):
            self.ocr.return_value = result
            self.assertIsNone(read_timer(self.g, self.v, T))
        self.ocr.side_effect = RuntimeError('recognition not ready')
        self.assertIsNone(read_timer(self.g, self.v, T))

    def test_only_real_decrease_counts_and_hold_is_bounded(self):
        self.assertFalse(self.feed(0, '3:00'))
        self.assertFalse(self.feed(.1, '2:59'))
        self.assertEqual(self.ocr.call_count, 1)
        self.assertTrue(self.feed(.7, '02：59'))
        self.assertFalse(self.timer.protects(1., kind='boss'))
        self.assertTrue(self.feed(1.4, '02:59'))
        self.assertTrue(self.timer.protects(2.1, kind='normal'))
        self.assertFalse(self.timer.protects(2.31, kind='normal'))
        self.assertFalse(self.feed(2.5, '02:59'))
        self.assertEqual(self.ocr.call_count, 4)

    def test_invalid_jumps_expiry_and_reset(self):
        for t, value in ((1.5, '2:58'), (1.5, '2:40'), (1.5, '0:00'), (4., '2:55')):
            self.timer.reset()
            self.assertFalse(self.feed(0., '2:58'))
            self.assertTrue(self.feed(.7, '2:57'))
            self.assertFalse(self.feed(t, value))
        self.timer.reset()
        self.assertFalse(self.feed(4.8, '2:54'))
        self.assertTrue(self.feed(5.8, '2:53'))
        self.timer.reset()
        self.assertFalse(self.timer.protects(5.9, kind='normal'))

    def test_no_cross_scope_or_frozen_frame_proof(self):
        self.assertFalse(self.feed(0, '0:52', kind=''))
        self.ocr.assert_not_called()
        self.assertFalse(self.feed(1, '0:51'))
        self.assertFalse(self.feed(2, '0:50', kind='boss'))
        self.assertTrue(self.feed(3, '0:49', kind='boss'))
        self.assertFalse(self.feed(1, '0:48', kind='boss'))
        self.assertFalse(self.feed(2, '0:48', kind='boss'))


class BackgroundHotelTimer(unittest.TestCase):
    def setUp(self):
        self.hotel = Hotel()
        self.hotel.route.background = True
        self.hotel.verified_until = 8.
        self.cfg = dict(DEFAULTS, hotel=True, hotel_route=True, hotel_start=True,
                        guard=True, dodge=True, background=True)
        self.v = Mock()
        self.v.words.return_value = []
        self.img = cv2.cvtColor(frame(), cv2.COLOR_GRAY2BGR)
        self.verified = self.enterContext(patch('hotel.timed_battle', return_value='normal'))
        self.enterContext(patch('hotel.read_count', return_value=(4, 12)))
        self.enterContext(patch('hotel.room_objective', return_value='doors'))
        self.enterContext(patch('hotel.at_checkout', return_value=False))

    def prime(self):
        self.v.ocr.ocr.side_effect = [[[('03:00', .99)]], [[('02:59', .99)]]]
        for t in (1., 1.4, 2.1):
            self.hotel.observe(self.img, ('战斗中', (), ''), self.v, self.cfg, t)
        self.assertEqual(self.v.ocr.ocr.call_count, 2)

    def test_loss_of_battle_hud_extends_wait_only(self):
        self.prime()
        self.assertFalse(self.hotel.battle_obscured(3.25))  # 1.0 s normal hold over
        seen = self.hotel.observe(self.img, None, self.v, self.cfg, 3.25)
        self.assertIn('遮挡', seen.label)
        self.assertFalse(seen.action)
        self.assertTrue(self.hotel.attack_blocked)
        self.assertEqual(self.hotel.route.steps, 0)
        self.verified.return_value = ''
        qte = self.hotel.observe(self.img, ('化解', (), 'guard'), self.v, self.cfg, 3.3)
        self.assertFalse(qte.action)
        self.assertEqual(self.v.ocr.ocr.call_count, 2)

    def test_verified_guard_precedes_timer_and_interrupt_forgets_it(self):
        self.prime()
        guard = self.hotel.observe(self.img, ('化解', (), 'guard'), self.v, self.cfg, 2.9)
        self.assertEqual(guard.action, 'guard')
        self.assertEqual(self.v.ocr.ocr.call_count, 2)
        self.assertTrue(self.hotel.timer.protects(2.9, kind='normal'))
        self.hotel.interrupt()
        self.assertFalse(self.hotel.timer.protects(2.9, kind='normal'))
