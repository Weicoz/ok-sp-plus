"""Only synthetic 720p, grayscale captures. Never sends input."""
import unittest

import cv2
import numpy as np

from hotel_gate import GateEvidence


def scene(seed, centre=636, *, jambs=True, mist=True):
    rng = np.random.default_rng(671)
    layer = rng.integers(10, 75, (90, 160), np.uint8)
    g = cv2.resize(layer, (1280, 720), interpolation=cv2.INTER_NEAREST)
    if jambs:
        for x in (centre-80, centre+80):
            g[138:571, x:x+8] = 100
    if mist:
        fog = np.random.default_rng(seed).integers(140, 235, (16, 37), np.uint8)
        g[480:544, centre-72:centre+76] = cv2.resize(fog, (148, 64))
    return g


class GateTests(unittest.TestCase):
    def setUp(self):
        self.gate = GateEvidence()
        self.frames = [scene(i) for i in range(5)]
        self.cfg = dict(room=(2, 12, 'front'), background=True, size=(1920, 1200), expected=636)

    def sample(self, img, t, label=None, **changes):
        return self.gate.observe(img, t, target=label, **(self.cfg | changes))

    def prime(self):
        self.assertIsNone(self.sample(self.frames[0], 0., ('normal', 636, 72)))
        self.assertIsNone(self.sample(self.frames[1], .2))

    def test_requires_recent_mark_and_stable_frame_not_just_animation(self):
        for i, img in enumerate(self.frames):
            self.assertIsNone(self.sample(img, i*.2))
        self.prime()
        hint = self.sample(self.frames[2], .4)
        self.assertAlmostEqual(hint.x, 636, delta=6)
        self.assertLessEqual(abs(hint.y-544), 8)
        self.assertGreater(hint.width, 120)
        self.assertTrue(.75 <= hint.confidence <= 1.)
        self.assertIsNone(self.sample(self.frames[2], .6))  # frozen immediately after success

    def test_frozen_or_blinking_or_no_jambs_do_not_pass(self):
        a, b, c = self.frames[:3]
        cases = ((a, a, a), (a, a, b), (a, b, a), (a, b, b), (a, b, scene(3, jambs=False)),
                 (scene(1, jambs=False), scene(2, jambs=False), c),
                 tuple(scene(i, centre=870) for i in range(3)))
        for sequence in cases:
            self.gate.reset()
            for j, img in enumerate(sequence):
                self.assertIsNone(self.sample(img, j*.2, ('hard', 636, 72)))

    def test_moving_avatar_and_hud_alone_are_not_door_evidence(self):
        for i in range(4):
            img = scene(0, mist=False)
            img[210:654, 260:505] = self.frames[i][400:401, 540]
            img[490:550, 330:474] = self.frames[i][480:540, 564:708]
            img[650:690] = 200-i*30
            img[75:160] = 10+i*30
            self.assertIsNone(self.sample(img, i*.25, ('normal', 636, 60)))

    def test_camera_motion_reset_then_stationary_reacquisition(self):
        self.prime()
        for i in (2, 3):
            self.assertIsNone(self.sample(np.roll(self.frames[i], 15*i, axis=1), i*.2))
        self.assertIsNone(self.sample(self.frames[0], 1.))
        self.assertIsNone(self.sample(self.frames[1], 1.2))
        self.assertIsNotNone(self.sample(self.frames[2], 1.4))

    def test_wrong_door_unknown_clock_and_interruption_cancel_history(self):
        for change in (dict(background=False), dict(room=(2, 12, 'rear')),
                       dict(size=(1280, 720)), dict(expected=855),
                       dict(label=('event', 636, 68)), dict(label=('hard', 636, 60)),
                       dict(expected=None), dict(room=None)):
            self.gate.reset()
            self.prime()
            with self.subTest(change=change):
                self.assertIsNone(self.sample(self.frames[2], .4, **change))
        for t in (.2, .1, 1.15, 3.4):
            self.gate.reset()
            self.prime()
            self.assertIsNone(self.sample(self.frames[2], t))

    def test_a_stale_mark_is_not_renewed_by_more_mist(self):
        self.prime()
        for i in range(2, 15):
            self.assertIsNotNone(self.sample(self.frames[i % 5], i*.2))
        self.assertIsNone(self.sample(self.frames[0], 3.1))
