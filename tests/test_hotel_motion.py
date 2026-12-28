"""Synthetic scenery and delivered input only. No window or game needed."""
import unittest
from unittest.mock import patch
import numpy as np
import cv2

from hotel_motion import DoorMotion, Feedback
from hotel_route import Route
from replay import Journal


def landscape(seed=7):
    rng = np.random.default_rng(seed)
    # Texture at several scales, with a featureless area around the hero.
    small = rng.integers(0, 256, size=(180, 320), dtype=np.uint8)
    return cv2.resize(small, (1280, 720), interpolation=cv2.INTER_LINEAR)


def moved(g, dx, dy=0):
    return np.roll(g, (dy, dx), axis=(0, 1))


class MotionTests(unittest.TestCase):
    def setUp(self):
        self.g = landscape()
        self.m = DoorMotion()

    def watch(self, img, t, point=(720, 190), kind='normal', background=True, room=1, size=None):
        return self.m.observe(img, t, background=background, room=room,
                              kind=kind, point=point, size=size)

    def yaw(self, dx=-136, start=720, command=720, **kw):
        self.watch(self.g, 0., (start, 190), **kw)
        self.m.record('turn_right' if command > 640 else 'turn_left', .04, (command, 190), 'normal')
        return self.watch(moved(self.g, dx), .3, (start+dx, 190), **kw)

    def test_turn_is_scaled_in_both_directions_and_preserves_y(self):
        for sign in (-1, 1):
            with self.subTest(sign=sign):
                self.m.reset()
                x = 640+sign*80
                result = self.yaw(-136*sign, x, x)
                self.assertEqual(result.dx, -136*sign)
                self.assertGreater(result.confidence, 0.)
                self.assertFalse(result.still)
                tx, ty = self.m.turn_point((x, 160))
                self.assertEqual(ty, 160)
                self.assertTrue(30 <= (tx-640)*sign < 80)

    def test_undershoot_is_bounded(self):
        self.yaw(-20)
        self.assertEqual(self.m.turn_point((720, 190)), (748, 190))

    def test_relative_follows_measured_background_shift_for_one_leg_only(self):
        for direction in (-1, 1):
            with self.subTest(direction=direction):
                self.m.reset()
                x = 640+direction*80
                self.yaw(-direction*40, x, x)
                hint = self.m.relative(.3)
                self.assertEqual((hint.x, hint.y), (640+direction*40, 190))
                self.assertGreaterEqual(hint.confidence, .7)
                self.assertEqual(self.m.relative(.5), hint)
                self.m.record('walk', .55)
                self.assertIsNone(self.m.relative(.55))
                # Swallowed walk after a successful yaw must not extend it.
                self.watch(moved(self.g, -direction*40), .9, (hint.x, hint.y))
                self.assertIsNone(self.m.relative(.9))
        self.m.reset()
        self.yaw(-40, background=False)
        self.assertIsNone(self.m.relative(.3))

    def test_relative_hidden_marker_needs_both_nearby_textures(self):
        for blocked in (False, True):
            self.m.reset()
            self.watch(self.g, 0.)
            self.m.record('left', .04)
            shifted = moved(self.g, 26)
            if blocked:
                # Obscure only the left jamb, preserve peripheral camera flow.
                shifted[180:260, 630:695] = 0
            feedback = self.watch(shifted, .4, point=None, kind='')
            self.assertEqual(feedback.dx, 26)
            hint = self.m.relative(.4)
            if blocked:
                self.assertIsNone(hint)
            else:
                self.assertEqual((hint.x, hint.y), (746, 190))
            self.m.record('left', .5)
            self.watch(moved(shifted, 26), .8, point=None, kind='')
            self.assertIsNone(self.m.relative(.8))

    def test_relative_drops_unconfirmed_changes_and_stale_frames(self):
        for change in (dict(background=False), dict(room=(1, 4, 2)), dict(kind='hard'),
                       dict(size=(1920, 1200)), dict(point=(920, 190)), dict(img=None),
                       dict(img=landscape(18)), dict(t=.3), dict(t=2.0)):
            with self.subTest(change=tuple(change)):
                self.m.reset()
                self.yaw(-40, size=(1920, 1080), room=(1, 4, 1))
                self.assertIsNotNone(self.m.relative(.3))
                args = dict(img=moved(self.g, -40), t=.6, size=(1920, 1080),
                            point=(680, 190), room=(1, 4, 1)) | change
                self.watch(**args)
                self.assertIsNone(self.m.relative(args['t']))
        self.yaw(-40)
        self.assertIsNone(self.m.relative(1.2))

    def test_one_missing_frame_reacquires_only_a_matching_verified_marker(self):
        shifted = moved(self.g, -80)
        damaged = shifted.copy()
        damaged[190:270, 530:600] = 0
        for img, point, kind, match in ((shifted, (640, 190), 'normal', True),
                                         (damaged, (640, 190), 'normal', False),
                                         (shifted, (640, 190), 'hard', False),
                                         (shifted, (700, 190), 'normal', False),
                                         (shifted, None, '', False)):
            with self.subTest(point=point, kind=kind, match=match):
                self.m.reset()
                self.watch(self.g, 0.)
                self.m.record('right', .05, name='bypass')
                self.watch(shifted, .5, point=None, kind='')
                measured = self.m.relative(.5)
                self.assertIsNotNone(measured)
                self.watch(img, .7, point=point, kind=kind)
                self.assertEqual(self.m.relative(.7), measured if match else None)
                self.assertIsNone(self.m.relative(1.4))

    def test_relative_rejects_unsent_unrelated_and_late_motion(self):
        for sent, t, kind, point in ((False, .4, 'normal', (680, 190)),
                                     (True, .4, 'normal', (904, 190)),
                                     (True, .4, 'normal', (720, 190)),
                                     (True, .4, 'hard', (680, 190)),
                                     (True, 1.9, 'normal', (680, 190))):
            self.m.reset()
            self.watch(self.g, 0.)
            if sent:
                self.m.record('right', .05)
            self.watch(moved(self.g, -40), t, point=point, kind=kind)
            self.assertIsNone(self.m.relative(t))

    def test_restore_failures_never_restores_a_track_or_gain(self):
        selected = (3, 6, 1)
        self.yaw(-40, room=selected)
        self.m.block('left')
        previous = self.m.failures()
        self.assertIsInstance(previous, tuple)
        self.m.block('right')
        self.assertEqual(previous, ((-1, 1),))
        self.m.restore_failures(selected, previous)
        self.assertIsNone(self.m.relative(.4))
        self.assertEqual(self.m.turn_point((720, 190)), (720, 190))
        self.watch(self.g, .5, room=selected)
        self.assertEqual(self.m.bypass(preferred='left'), 'right')
        self.watch(self.g, .8, room=(3, 6, 2))
        self.assertEqual(self.m.failures(), ())
        self.assertEqual(self.m.bypass(preferred='left'), 'left')

    def test_idle_frames_do_not_extend_measurement_or_mix_sent_commands(self):
        self.yaw(-20)
        for now in (2., 4., 5.):
            self.watch(moved(self.g, -20), now, (700, 190))
        self.assertEqual(self.m.turn_point((720, 190)), (720, 190))
        for move, name in (('turn_left', 'normal'), ('turn_right', 'supply'),
                           ('turn_right', 'search')):
            self.m.reset()
            self.watch(self.g, 0.)
            self.m.record(move, .1, (720, 190), name=name)
            self.watch(moved(self.g, -40), .3, (680, 190))
            self.assertEqual(self.m.turn_point((720, 190)), (720, 190))

    def test_size_room_mode_and_kind_do_not_share_calibration(self):
        for change in (dict(background=False), dict(room=2), dict(kind='supply'),
                       dict(size=(1920, 1200)), dict(point=None), dict(point=(980, 190))):
            with self.subTest(change=change):
                self.m.reset()
                self.yaw(size=(1920, 1080))
                p = (720, 190)
                self.assertNotEqual(self.m.turn_point(p), p)
                self.watch(self.g, .6, **(dict(size=(1920, 1080), point=(584, 190)) | change))
                self.assertEqual(self.m.turn_point(p), p)

    def test_no_action_no_learning_late_or_duplicate_frames_no_learning(self):
        p = (720, 190)
        for at in (None, .01, 10.):
            self.m.reset()
            self.watch(self.g, 0.)
            if at is not None:
                self.m.record('turn_right', .005, p)
            self.assertEqual(self.watch(moved(self.g, -136), at or .2, (584, 190)),
                             Feedback(invalidated=True))
            self.assertEqual(self.m.turn_point(p), p)
        self.yaw()
        self.assertEqual(self.watch(moved(self.g, -136), .45, (584, 190)), Feedback())

    def test_same_kind_but_wrong_scenery_does_not_calibrate(self):
        for shift in (120, -22):
            self.watch(self.g, 0.)
            self.m.record('turn_right', .05, (720, 190), 'normal')
            self.watch(moved(self.g, shift), .35, (600, 190))
            self.assertEqual(self.m.turn_point((720, 190)), (720, 190))

    def test_hud_and_avatar_motion_do_not_hide_unresponsive_yaw(self):
        self.watch(self.g, 0.)
        self.m.record('turn_left', .05, (460, 190), 'search')
        updated = self.g.copy()
        updated[:220] ^= 255
        updated[540:] ^= 255
        updated[:, 400:880] ^= 255
        fb = self.watch(updated, .4)
        self.assertTrue(fb.stale_turn)
        self.assertTrue(fb.still)
        self.assertFalse(fb.progress)

    def test_static_one_sided_and_repeating_texture_are_inconclusive(self):
        one = self.g.copy()
        one[:, 640:] = 0
        for img in (np.zeros_like(one), one, np.tile(self.g[:, :32], (1, 40))):
            self.m.reset()
            self.watch(img, 0.)
            self.m.record('turn_right', .05, (720, 190))
            result = self.watch(img, .3)
            self.assertEqual(result.move, 'turn_right')
            self.assertEqual(result.confidence, 0.)
            self.assertFalse(result.still or result.progress or result.optical)
            self.assertEqual(self.m.bypass(350, preferred='right'), 'right')

    def test_background_ignored_input_never_becomes_progress(self):
        self.watch(self.g, 0.)
        for i, move in enumerate(('turn_right', 'right', 'left', 'walk', 'walk')):
            self.m.record(move, i+.08, (720, 190), name='normal')
            # Even low amplitude drift and a badly read marker must not turn
            # a dropped PostMessage into a successful walk or a learned turn.
            p = (720, 190 if move != 'walk' else 125)
            fb = self.watch(moved(self.g, 4 if i % 2 else 0), i+1., p)
            self.assertTrue(fb.still)
            self.assertFalse(fb.progress)
            self.assertEqual(fb.stale_turn, move.startswith('turn'))
            self.assertEqual(fb.stale_side, move in ('left', 'right'))
            self.assertEqual(fb.stale_walk, move == 'walk')
            self.assertEqual(self.m.turn_point((720, 190)), (720, 190))

    def test_repeated_blocked_attempts_avoid_latest_side(self):
        self.watch(self.g, 0.)
        for i, move in enumerate(('right', 'left', 'right', 'left')):
            self.m.record(move, i+.1, name='bypass')
            failed = self.watch(self.g, i+1.)
            self.assertTrue(failed.stale_side)
            for x in (360, 525, 680):
                self.assertNotEqual(self.m.bypass(x, preferred=move, near=True), move)

    def test_walk_progress_needs_expansion_and_approach(self):
        wider = self.g.copy()
        wider[:, :640] = moved(self.g, -18)[:, :640]
        wider[:, 640:] = moved(self.g, 18)[:, 640:]
        for img, p, expected in ((wider, (721, 177), True),
                                 (wider, (720, 189), False),
                                 (self.g, (721, 177), False),
                                 (moved(self.g, 18), (721, 177), False)):
            self.m.reset()
            self.watch(self.g, 0.)
            self.m.record('walk', .1, (720, 190))
            self.assertEqual(self.watch(img, .8, p).progress, expected)

    def test_open_leaf_detour_mirrors_and_clears_after_change(self):
        for x, result, opposite in ((421, 'left', 'right'), (629, 'right', 'left')):
            self.m.reset()
            self.watch(self.g, 0.)
            self.m.record('back', .1)
            self.watch(self.g, .65)
            for _ in range(2):
                self.assertEqual(self.m.bypass(x, preferred=opposite, near=True), result)
            self.m.record(result, .8, name='bypass')
            self.assertEqual(self.m.bypass(x, preferred=opposite, near=True, repeat=True), result)
            self.assertEqual(self.m.bypass(x, preferred=result, near=True), opposite)
            self.m.reset(keep_failures=True)
            self.watch(self.g, 2.)
            self.assertEqual(self.m.bypass(preferred=result), opposite)
            self.watch(self.g, 2.4, room=2)
            self.assertEqual(self.m.bypass(preferred=result), result)

    def test_only_real_bypass_or_obstacle_step_is_penalized(self):
        self.watch(self.g, 0.)
        for name in ('normal', 'sidestep_table_normal', 'reframe', 'threshold'):
            self.m.record('right', .2, name=name)
            self.assertEqual(self.m.bypass(preferred='right'), 'right')
        self.m.record('right', .25, name='sidestep_normal')
        self.assertEqual(self.m.bypass(preferred='right'), 'left')
        self.m.reset()
        self.assertEqual(self.m.bypass(preferred='right'), 'right')


class MotionDiagnostics(unittest.TestCase):
    def setUp(self):
        self.log = self.enterContext(patch('ui_guard.UI_TRACE', Journal(limit=100)))
        self.r = Route()
        self.r.background = True
        self.r.client_size = (1920, 1200)
        self.r.floor = 6
        self.g = landscape()
        self.r.feedback(self.g, 0., ('normal', 720, 190))

    def sent(self, move, t, name='normal'):
        self.r.propose(name, 'ignored', (720, 190), move)
        self.r.propose(name, 'ignored', (720, 190), move)
        self.assertTrue(self.r.record(move, t))

    def test_only_tracked_sent_actions_make_one_sanitized_entry(self):
        self.r.propose('bypass', 'raw text 123456', (720, 190), 'left')
        self.r.feedback(self.g, .1)
        self.sent('left', .2, 'bypass')
        self.assertEqual(self.log.snapshot(), [])
        self.r.feedback(self.g, .7)
        self.r.feedback(self.g, .8)
        self.sent('left', .9, 'bypass')
        self.r.feedback(self.g, 1.3)  # same result under one second
        self.sent('right', 1.45, 'sidestep_normal')
        self.r.feedback(moved(self.g, -20), 2.)
        self.sent('right', 2.15, 'bypass')
        self.r.feedback(np.zeros_like(self.g), 2.8)
        rows = self.log.snapshot()
        self.assertEqual([(e['step'], e['result']) for e in rows],
                         [('door_bypass_left', 'still'), ('door_bypass_right', 'scene_changed')])
        self.assertEqual(rows[0]['elapsed_ms'], 500)
        for row in rows:
            self.assertEqual(set(row), {'seq', 'time', 'kind', 'task', 'step', 'result', 'score', 'elapsed_ms'})
            self.assertEqual(row['task'], 'hotel')
            self.assertTrue(0 < row['score'] <= 1)

    def test_approach_and_measured_turn_are_distinct(self):
        self.sent('turn_right', .05)
        rotated = moved(self.g, -40)
        self.r.feedback(rotated, .4, ('normal', 680, 190))
        self.sent('walk', .55)
        closer = moved(rotated, 16)
        closer[:, :640] = moved(rotated, -16)[:, :640]
        self.r.feedback(closer, 1., ('normal', 680, 170))
        self.assertEqual([(e['step'], e['result']) for e in self.log.snapshot()],
                         [('door_turn_right', 'calibrated'), ('door_walk', 'approaching')])

    def test_interruption_or_client_change_forgets_scale_and_pending_feedback(self):
        p = (720, 190)
        for change in ('focus', 'resize', 'mode'):
            with self.subTest(change=change):
                self.r.interrupt()
                self.log.clear()
                self.r.feedback(self.g, 0., ('normal', *p))
                self.sent('turn_right', .1)
                self.r.feedback(moved(self.g, -40), .3, ('normal', 680, 190))
                self.assertNotEqual(self.r.motion.turn_point(p), p)
                self.sent('turn_right', .5)
                if change == 'focus':
                    self.r.interrupt()
                elif change == 'resize':
                    self.r.client_size = (2560, 1440)
                else:
                    self.r.background = False
                self.r.feedback(moved(self.g, -80), .8, ('normal', 640, 190))
                self.assertEqual(self.r.motion.turn_point(p), p)
                self.assertEqual(len(self.log.snapshot()), 1)
