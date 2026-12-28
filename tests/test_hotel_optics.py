"""Offline camera, calibration and window tests. No capture or real inputs."""
import json
import math
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from hotel_motion import DoorMotion, _view
from hotel_optics import Optics, Reading, TurnProfile
from tests.test_hotel_motion import landscape, moved


def rotate(g, yaw, fov=90):
    """Warp by inverse pinhole projection. This is not a horizontal roll."""
    y, x = np.indices(g.shape, dtype=np.float32)
    f = 640/math.tan(math.radians(fov)/2)
    r = math.radians(yaw)
    u = (x-640)/f
    depth = math.cos(r)-u*math.sin(r)
    x = 640+f*(u*math.cos(r)+math.sin(r))/depth
    y = 360+(y-360)/depth
    return cv2.remap(g, x.astype('f'), y.astype('f'), cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_REFLECT)


class OpticalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g = landscape()
        cls.a = _view(cls.g)

    def test_unseeded_lk_measures_both_directions_without_using_a_label(self):
        camera = Optics()
        for i, dx in enumerate((-28, 8, 32)):
            fb = camera.measure(self.a, _view(moved(self.g, dx, -4)), i, turn=False)
            self.assertEqual(fb.source, 'lk')
            self.assertGreaterEqual(fb.confidence, .65)
            self.assertAlmostEqual(fb.dx, dx, delta=.8)
            self.assertAlmostEqual(fb.dy, -4, delta=.8)
            self.assertIsNone(fb.yaw_deg)

    def test_two_walls_report_expansion_separately_from_pan(self):
        g = moved(self.g, 16)
        g[:, :640] = moved(self.g, -16)[:, :640]
        fb = Optics().measure(self.a, _view(g), 1., turn=False)
        self.assertEqual(fb.source, 'lk')
        self.assertAlmostEqual(fb.dx, 0., delta=.8)
        self.assertAlmostEqual(fb.spread, 32., delta=1.5)

    def test_sift_pinhole_yaw_reverses_with_camera_and_respects_fov(self):
        for fov in (75, 90, 105):
            for yaw in (-5, 5):
                with self.subTest(fov=fov, yaw=yaw):
                    turn = _view(rotate(self.g, yaw, fov))
                    fb = Optics(fov).measure(self.a, turn, .4, turn=True)
                    self.assertEqual(fb.source, 'sift')
                    self.assertGreaterEqual(fb.confidence, .65)
                    self.assertLess(yaw*fb.dx, 0)
                    self.assertAlmostEqual(fb.yaw_deg, yaw, delta=.15)

    def test_plain_slide_is_not_angular_calibration(self):
        for dx in (-50, -20, 20, 50):
            fb = Optics().measure(self.a, _view(moved(self.g, dx)), .4, turn=True)
            self.assertIsNone(fb.yaw_deg)

    def test_periodic_wallpaper_cannot_choose_the_wrong_copy(self):
        for width in (8, 16, 32):
            a = np.tile(self.a[:, :width], (1, 640//width))
            for turn in (False, True):
                self.assertEqual(Optics().measure(a, moved(a, 10), .4, turn=turn), Reading())

    def test_wide_step_follows_balcony_when_local_flow_fails(self):
        for dx in (-100, 100):
            b = _view(moved(self.g, dx))
            result = Optics().measure(self.a, b, .9, turn=False, wide=True)
            self.assertEqual(result.source, 'sift')
            self.assertAlmostEqual(result.dx, dx, delta=2)
            self.assertIsNone(result.yaw_deg)
        for scale in (1.2, .82):
            matrix = cv2.getRotationMatrix2D((640., 360.), 0., scale)
            b = _view(cv2.warpAffine(self.g, matrix, (1280, 720)))
            result = Optics().measure(self.a, b, .9, turn=False, wide=True)
            self.assertEqual(result.source, 'sift')
            self.assertAlmostEqual(result.spread, (scale-1)*840, delta=4)
            self.assertIsNone(result.yaw_deg)

    def test_unrelated_or_one_sided_walls_cannot_become_a_wide_step(self):
        one = self.a.copy()
        one[:, :320] = 0
        for a, b in ((one, moved(one, 54)), (self.a, _view(landscape(39)))):
            self.assertEqual(Optics().measure(a, b, .9, turn=False, wide=True), Reading())

    def test_moving_floor_alone_cannot_establish_a_lateral_step(self):
        floor = self.a.copy()
        floor[:200] = 35
        # The floor band begins at y=400 in the 1280x720 game view.
        moved_floor = moved(floor, -42)
        self.assertEqual(Optics().measure(floor, moved_floor, 1.1, turn=False, wide=True), Reading())

    def test_wall_features_win_over_moving_floor(self):
        b = _view(moved(self.g, -82))
        b[200:] = moved(self.a, 55)[200:]
        result = Optics().measure(self.a, b, .9, turn=False, wide=True)
        self.assertEqual(result.source, 'sift')
        self.assertAlmostEqual(result.dx, -82, delta=3)
        self.assertIsNone(result.yaw_deg)

    def test_missing_frozen_unrelated_and_one_sided_views_are_not_angles(self):
        flat = np.zeros_like(self.a)
        one = self.a.copy()
        one[:, :320] = 0
        for before, after in ((None, self.a), (self.a, self.a), (self.a, flat),
                              (one, moved(one, 10)), (self.a, _view(landscape(900)))):
            self.assertEqual(Optics().measure(before, after, 1., turn=True), Reading())

    def test_rate_limits_and_unavailable_opencv_do_not_disable_normal_tracking(self):
        cam = Optics()
        shifted = _view(moved(self.g, -24))
        with patch('hotel_optics._sift', return_value=None) as detector:
            self.assertEqual(cam.measure(self.a, shifted, 1., turn=False).source, 'lk')
            detector.assert_not_called()
            self.assertEqual(cam.measure(self.a, shifted, 1.02, turn=True), Reading())
            self.assertEqual(cam.measure(self.a, shifted, 1.2, turn=True).source, 'lk')
            self.assertEqual(cam.measure(self.a, shifted, 1.5, turn=True).source, 'lk')
            self.assertEqual(detector.call_count, 1)
            cam.measure(self.a, shifted, 2., turn=True)
            self.assertEqual(detector.call_count, 2)
        with patch('cv2.SIFT_create', side_effect=AttributeError):
            self.assertEqual(Optics().measure(self.a, shifted, .5, turn=True).source, 'lk')
        with patch('cv2.calcOpticalFlowPyrLK', side_effect=cv2.error):
            self.assertEqual(Optics().measure(self.a, shifted, .5, turn=False), Reading())


class MotionIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g = landscape()
        cls.turn = rotate(cls.g, 5)

    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.m = DoorMotion()
        self.kw = dict(background=True, room=(2, 7, 1), kind='normal', size=(1920, 1200), window=739253)
        self.configure()

    def configure(self, **updates):
        opts = dict(window=self.kw['window'], profile='WGC-PostMessage') | updates
        self.m.configure(self.directory, **opts)

    def pair(self, t, *, mark=(664, 190), end=None, send=True, change=None):
        self.m.observe(self.g, t, point=(720, 190), **self.kw)
        if send:
            self.m.record('turn_right', t+.1, (720, 190), name='normal')
        return self.m.observe(self.turn if end is None else end, t+.4,
                              point=mark, **(self.kw | (change or {})))

    def test_visual_feedback_only_and_distinct_background_and_foreground(self):
        for bg in (True, False):
            self.kw['background'] = bg
            self.configure(profile='WGC-PostMessage' if bg else 'WGC-SendInput')
            for t in range(3):
                fb = self.pair(t)
                self.assertEqual(fb.optical, 'sift')
                self.assertGreaterEqual(fb.flow_confidence, .8)
                self.assertAlmostEqual(fb.yaw_deg, 5, delta=.15)
                self.assertTrue(fb.calibrated)
            self.assertEqual(self.m.fov_deg, 90)
        files = sorted(self.directory.glob('*.json'))
        self.assertEqual(len(files), 2)
        self.assertTrue(any('_bg_' in p.name for p in files))
        self.assertTrue(any('_fg_' in p.name for p in files))
        for p in files:
            self.assertNotIn('739253', p.name)
            data = json.loads(p.read_text())
            self.assertEqual(set(data), {'version', 'updated', 'samples', 'gain'})
            self.assertAlmostEqual(data['gain'], .7, delta=.02)
            self.assertEqual(data['samples'], 3)

    def test_window_mode_resolution_room_and_unsolicited_motion_invalidate(self):
        for change in (dict(window=55252), dict(size=(2560, 1440)), dict(room=(2, 7, 2)),
                       dict(background=False)):
            fb = self.pair(0., change=change)
            self.assertTrue(fb.invalidated)
            self.assertFalse(fb.calibrated)
            self.assertFalse(fb.optical)
        self.assertTrue(self.pair(3., send=False).invalidated)
        self.assertTrue(self.m.observe(None, 3.7, **self.kw).invalidated)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_missing_optical_backend_keeps_old_block_matcher(self):
        with patch('hotel_optics._lk', return_value=None), patch('hotel_optics._sift', return_value=None):
            fb = self.pair(0., mark=(680, 190), end=moved(self.g, -40))
        self.assertTrue(fb.calibrated)
        self.assertFalse(fb.optical)
        self.assertEqual(fb.dx, -40)
        self.assertIsNone(fb.yaw_deg)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_walk_expansion_needs_a_verified_marker_to_be_progress(self):
        matrix = cv2.getRotationMatrix2D((640., 360.), 0., 1.2)
        closer = cv2.warpAffine(self.g, matrix, (1280, 720))
        for t, point in enumerate(((736, 156), None)):
            self.m.observe(self.g, t, point=(720, 190), **self.kw)
            self.m.record('walk', t+.65, name='normal')
            fb = self.m.observe(closer, t+.95, point=point, **self.kw)
            self.assertEqual(fb.optical, 'sift')
            self.assertTrue(fb.flow_spread > 120)
            self.assertEqual(fb.progress, bool(point))
            self.assertFalse(fb.calibrated)

    def test_quiet_walls_need_live_character_region_for_independent_confirmation(self):
        idle = self.g.copy()
        idle[270:470, 445:520] ^= 255
        for t, img in enumerate((self.g, idle)):
            self.m.observe(self.g, t, point=(720, 190), **self.kw)
            self.m.record('left', t+.2, name='bypass')
            fb = self.m.observe(img, t+.8, point=(720, 190), **self.kw)
            self.assertTrue(fb.still and fb.stale_side)
            self.assertFalse(fb.progress)
            if t:
                self.assertEqual(fb.optical, 'lk')
                self.assertGreaterEqual(fb.flow_confidence, .8)
                self.assertLess(max(abs(fb.flow_dx), abs(fb.flow_dy), abs(fb.flow_spread)), 2)
            else:
                self.assertFalse(fb.optical)

    def test_unknown_feedback_keeps_receipt_without_claiming_movement(self):
        self.m.observe(self.g, 0., point=(720, 190), **self.kw)
        self.m.record('walk', .8, name='normal')
        fb = self.m.observe(landscape(33), 1.2, point=(721, 128), **self.kw)
        self.assertEqual(fb.move, 'walk')
        self.assertAlmostEqual(fb.elapsed_ms, 400)
        self.assertFalse(fb.still or fb.progress or fb.optical or fb.confidence)
        self.assertTrue(fb.invalidated)

    def test_wrong_marker_and_swallowed_input_do_not_learn(self):
        for t in range(3):
            wrong = self.pair(t, mark=(872, 190))
            self.assertFalse(wrong.calibrated)
            stationary = self.pair(t+.5, end=self.g, mark=(720, 190))
            self.assertTrue(stationary.stale_turn)
            self.assertFalse(stationary.optical)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_same_configuration_is_free_and_first_binding_preserves_restored_sides(self):
        self.m = DoorMotion()
        self.m.restore_failures((2, 7, 1), ((1, 1),))
        self.configure()
        self.assertEqual(self.m.failures(), ((1, 1),))
        self.pair(1.)
        p = (720, 190)
        self.assertNotEqual(self.m.turn_point(p), p)
        with patch('pathlib.Path.open', side_effect=AssertionError('unexpected config read')):
            self.configure()
            self.assertNotEqual(self.m.turn_point(p), p)
        self.configure(window=95221)
        self.assertEqual(self.m.failures(), ())
        self.assertEqual(self.m.turn_point(p), p)


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def make(self, profile='WGC-PostMessage', width=1920, fov=None):
        prior = TurnProfile(self.directory, profile, fov)
        prior.select(True, (width, 1200), 532751)
        return prior

    def test_only_consistent_samples_are_persisted_and_warm_start_needs_agreement(self):
        p = self.make()
        for i, value in enumerate((2., .9, 1.)):
            p.confirm(value, i)
        self.assertFalse(p.path.exists())
        p.confirm(1.1, 3.)
        self.assertTrue(p.path.exists())
        self.assertAlmostEqual(self.make().confirm(.95, .5), .96)
        self.assertAlmostEqual(self.make().confirm(1.9, .5), 1.9)
        for other in (self.make(width=2560), self.make('WGC HDR-PostMessage'), self.make(fov=90)):
            self.assertEqual(other.confirm(.95, .5), .95)
            self.assertNotEqual(other.path, p.path)

    def test_bad_file_stale_prior_and_nonstandard_profile_are_ignored(self):
        p = self.make()
        for bad in ('{', 'null', '[]', '{"version":1}', '{"version":1,"samples":true}',
                    json.dumps(dict(version=1, samples=3, gain=1.1, updated=time.time()-20*86400))):
            p.path.write_text(bad)
            self.assertEqual(self.make().confirm(1., .5), 1.)
        for profile in ('../uid123-PostMessage', 'WGC-SendInput', 'unknown'):
            self.assertIsNone(self.make(profile).path)

    def test_replace_failure_preserves_old_file_and_cleans_up_temp(self):
        p = self.make()
        p.path.write_text('previous')
        with patch('hotel_optics.os.replace', side_effect=PermissionError):
            for t in range(3):
                p.confirm(1., t)
        self.assertEqual(list(self.directory.iterdir()), [p.path])
        self.assertEqual(p.path.read_text(), 'previous')
