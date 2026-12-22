"""Offline checks for sticky RenderFull fallback capture behavior."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from screen import Capture, CaptureHealth, StaleFrame


class Clock:
    def __init__(self, value=1000.):
        self.now = value

    def __call__(self):
        return self.now


def frame(value):
    return np.full((80, 120, 3), value, np.uint8)


def changing_frames(start=10, step=1):
    state = [start - step]

    def make(timeout):
        state[0] += step
        return frame(state[0] % 240 + 5)

    return make


class StickyRenderFullFallback(unittest.TestCase):
    def make_camera(self, sticky):
        cam = Capture(validator=lambda _: True, health=CaptureHealth(),
                      sticky_fallback=sticky)
        wgc, hdr, render = Mock(), Mock(), Mock()
        cam.backends = (('WGC', lambda _: wgc),
                        ('WGC HDR', lambda _: hdr),
                        ('窗口 RenderFull', lambda _: render))
        wgc.get_frame_for_probe.return_value = None
        hdr.get_frame_for_probe.return_value = None
        return cam, wgc, hdr, render

    def patches(self, clock, rect=(0, 0, 120, 80), pid=(1, 123)):
        return (
            patch('screen.time.monotonic', side_effect=clock),
            patch('screen.w.GetClientRect', return_value=rect),
            patch('screen.win32process.GetWindowThreadProcessId', return_value=pid),
        )

    def test_default_is_disabled_and_normal_fallback_retries_preferred(self):
        clock = Clock()
        cam, wgc, hdr, render = self.make_camera(False)
        self.assertFalse(cam.sticky_fallback)
        # An initial WGC/HDR session retries empty frames twice before retiring.
        wgc.get_frame_for_probe.side_effect = [None, None, None, frame(50)]
        render.get_frame_for_probe.side_effect = changing_frames()
        p1, p2, p3 = self.patches(clock)
        with p1, p2, p3:
            cam.grab(12)
            self.assertEqual(cam.method, '窗口 RenderFull')
            clock.now += 10000
            out = cam.grab(12)
        self.assertEqual(cam.method, 'WGC')
        render.close.assert_called_once()
        np.testing.assert_array_equal(out, frame(50))

    def test_sticky_keeps_healthy_renderfull_past_retry_deadline(self):
        clock = Clock()
        cam, wgc, hdr, render = self.make_camera(True)
        render.get_frame_for_probe.side_effect = changing_frames()
        p1, p2, p3 = self.patches(clock)
        with p1, p2, p3:
            first = cam.grab(12)
            self.assertEqual(cam.method, '窗口 RenderFull')
            opens = cam.health.snapshot()['opens']
            wgc_calls = wgc.get_frame_for_probe.call_count
            hdr_calls = hdr.get_frame_for_probe.call_count
            clock.now += 10000
            second = cam.grab(12)
            self.assertEqual(cam.method, '窗口 RenderFull')
            self.assertIs(cam.cam, render)
            self.assertEqual(cam.health.snapshot()['opens'], opens)
        self.assertEqual(wgc_calls, 3)
        self.assertEqual(hdr_calls, 3)
        self.assertEqual(wgc.get_frame_for_probe.call_count, wgc_calls)
        self.assertEqual(hdr.get_frame_for_probe.call_count, hdr_calls)
        self.assertEqual(render.get_frame_for_probe.call_count, 2)
        render.close.assert_not_called()
        self.assertFalse(np.array_equal(first, second))

    def test_renderfull_failure_allows_other_backend(self):
        clock = Clock()
        cam, wgc, hdr, render = self.make_camera(True)
        wgc.get_frame_for_probe.side_effect = [None, None, None, frame(60)]
        render.get_frame_for_probe.side_effect = [frame(10), None]
        p1, p2, p3 = self.patches(clock)
        with p1, p2, p3:
            cam.grab(12)
            clock.now += 10000
            out = cam.grab(12)
        self.assertEqual(cam.method, 'WGC')
        render.close.assert_called_once()
        np.testing.assert_array_equal(out, frame(60))

    def test_window_change_reselects(self):
        clock = Clock()
        cam, wgc, hdr, render = self.make_camera(True)
        wgc.get_frame_for_probe.side_effect = [None, None, None, frame(70)]
        render.get_frame_for_probe.side_effect = changing_frames()
        p1, p2, p3 = self.patches(clock)
        with p1, p2, p3 as owner:
            cam.grab(12)
            owner.return_value = (1, 124)
            out = cam.grab(12)
        self.assertEqual(cam.method, 'WGC')
        render.close.assert_called_once()
        np.testing.assert_array_equal(out, frame(70))

    def test_preferred_change_reselects(self):
        clock = Clock()
        cam, wgc, hdr, render = self.make_camera(True)
        cam.validator = None
        wgc.get_frame_for_probe.return_value = None
        hdr.get_frame_for_probe.side_effect = [None, None, None, frame(80)]
        render.get_frame_for_probe.side_effect = changing_frames()
        p1, p2, p3 = self.patches(clock)
        with p1, p2, p3, patch('screen.is_game', return_value=True):
            cam.grab(12)
            cam.preferred = 'WGC HDR'
            out = cam.grab(12)
        self.assertEqual(cam.method, 'WGC HDR')
        render.close.assert_called_once()
        np.testing.assert_array_equal(out, frame(80))

    def test_stale_guard_still_applies_to_sticky_renderfull(self):
        clock = Clock()
        cam, wgc, hdr, render = self.make_camera(True)
        render.get_frame_for_probe.return_value = frame(40)
        p1, p2, p3 = self.patches(clock)
        with p1, p2, p3:
            cam.grab(12)
            clock.now += 2.
            with self.assertRaises(StaleFrame):
                cam.grab(12)
            self.assertEqual(cam.method, '窗口 RenderFull')
            render.close.assert_not_called()
            clock.now += .1
            render.get_frame_for_probe.return_value = frame(41)
            out = cam.grab(12)
        np.testing.assert_array_equal(out, frame(41))


if __name__ == '__main__':
    unittest.main()
