"""Offline checks for game-window resizing. All Win32 calls are spec-set mocks."""
import unittest
from unittest.mock import Mock, patch

import game_window
import screen


class ResizeGameTests(unittest.TestCase):
    def setUp(self):
        self.h = 123
        self.identity = (self.h, 456, 789.0)
        self.base_style = screen.win32con.WS_CAPTION | screen.win32con.WS_THICKFRAME
        self.win = Mock(spec_set=screen.w)
        self.win.GetWindowLong.return_value = self.base_style
        self.win.SetWindowPos.return_value = None
        self.api = Mock(spec_set=screen.win32api)
        self.api.MonitorFromWindow.return_value = 77
        self.api.GetMonitorInfo.return_value = {
            'Monitor': (0, 0, 1920, 1080), 'Work': (0, 0, 1920, 1040)}
        self.is_game = Mock(return_value=self.identity)
        self.read_only = Mock(return_value=False)
        self.valid = Mock(return_value=True)
        self.enterContext(patch.object(screen, 'w', self.win))
        self.enterContext(patch.object(screen, 'win32api', self.api))
        self.enterContext(patch.object(screen, 'is_game', self.is_game))
        self.enterContext(patch.object(screen, 'read_only', self.read_only))
        self.window(1280, 800)

    def window(self, width, height, left=100, top=100, border_width=16, border_height=40):
        self.win.GetClientRect.return_value = (0, 0, width, height)
        self.win.GetWindowRect.return_value = (
            left, top, left + width + border_width, top + height + border_height)

    def monitor(self, work, monitor=None):
        self.api.GetMonitorInfo.return_value = {
            'Monitor': monitor or work, 'Work': work}

    def resize(self, requested='', valid=None):
        return game_window.resize_game(
            self.h, requested=requested, valid=self.valid if valid is None else valid)

    def assert_resize_call(self, x, y, width, height):
        self.win.SetWindowPos.assert_called_once()
        args = self.win.SetWindowPos.call_args.args
        self.assertEqual(args[:6], (self.h, 0, x, y, width, height))
        flags = args[6]
        wc = screen.win32con
        self.assertTrue(flags & wc.SWP_NOACTIVATE)
        self.assertTrue(flags & wc.SWP_NOZORDER)
        self.assertTrue(flags & wc.SWP_NOOWNERZORDER)
        self.assertTrue(flags & wc.SWP_ASYNCWINDOWPOS)
        self.assertFalse(flags & wc.SWP_SHOWWINDOW)

    def test_compliant_window_is_unchanged_without_touching_win32_resize(self):
        self.window(1920, 1080)
        self.assertEqual(self.resize(), 'unchanged')
        self.win.SetWindowPos.assert_not_called()
        self.win.GetWindowRect.assert_not_called()
        self.api.MonitorFromWindow.assert_not_called()

    def test_16_9_tolerance_and_minimum_size(self):
        self.window(1366, 768)
        self.assertEqual(self.resize(), 'unchanged')
        self.window(1280, 720)
        self.assertEqual(self.resize(), 'unchanged')
        self.win.SetWindowPos.assert_not_called()
        self.window(1367, 768)
        self.assertEqual(self.resize(), 'resized')
        self.assert_resize_call(100, 100, 1296, 760)

    def test_small_16_9_window_is_enlarged_to_the_minimum_tier(self):
        self.window(1024, 576)
        self.assertEqual(self.resize(), 'resized')
        self.assert_resize_call(100, 100, 1296, 760)

    def test_16_10_window_keeps_its_width_at_the_matching_tier(self):
        self.assertEqual(self.resize(), 'resized')
        self.assert_resize_call(100, 100, 1296, 760)
        self.win.SetWindowPos.reset_mock()
        self.window(1920, 1200)
        self.monitor((0, 0, 2560, 1400), (0, 0, 2560, 1440))
        self.assertEqual(self.resize(), 'resized')
        self.assert_resize_call(100, 100, 1936, 1120)

    def test_largest_fitting_tier_not_larger_than_the_window(self):
        self.window(1680, 1050)
        self.assertEqual(self.resize(), 'resized')
        self.assert_resize_call(100, 100, 1616, 940)
        self.win.SetWindowPos.reset_mock()
        self.window(3840, 2400)
        self.monitor((0, 0, 4000, 2300), (0, 0, 4000, 2300))
        self.assertEqual(self.resize(), 'resized')
        self.assert_resize_call(100, 100, 3856, 2200)

    def test_smallest_tier_must_fit_work_area_with_borders(self):
        self.monitor((0, 0, 1200, 700))
        self.assertEqual(self.resize(), 'unavailable')
        self.win.SetWindowPos.assert_not_called()

    def test_requested_exact_size_is_preferred_when_work_area_fits(self):
        self.monitor((0, 0, 2560, 1400), (0, 0, 2560, 1440))
        self.assertEqual(self.resize(requested='1920x1080'), 'resized')
        self.assert_resize_call(100, 100, 1936, 1120)

    def test_requested_size_must_fit_including_borders(self):
        self.window(1280, 720)
        self.monitor((0, 0, 1920, 1080))
        self.assertEqual(self.resize(requested='1920x1080'), 'unchanged')
        self.win.SetWindowPos.assert_not_called()
        self.win.GetClientRect.return_value = (0, 0, 1280, 800)
        self.win.GetWindowRect.return_value = (100, 100, 1396, 940)
        self.assertEqual(self.resize(requested='1920x1080'), 'resized')
        self.assert_resize_call(100, 100, 1296, 760)

    def test_invalid_or_too_large_requested_uses_normal_tiers(self):
        for requested in ('1920x1200', '1280X720', '640x360', 'bad', '3840x2160'):
            with self.subTest(requested=requested):
                self.win.SetWindowPos.reset_mock()
                self.assertEqual(self.resize(requested=requested), 'resized')
                self.assert_resize_call(100, 100, 1296, 760)

    def test_compliant_window_can_shrink_to_requested_exact_size(self):
        self.window(1920, 1080)
        self.assertEqual(self.resize(requested='1280x720'), 'resized')
        self.assert_resize_call(100, 100, 1296, 760)

    def test_secondary_monitor_negative_coordinates_are_preserved(self):
        self.window(1280, 800, left=-1800, top=50)
        self.monitor((-1920, 0, 0, 1040), (-1920, 0, 0, 1080))
        self.assertEqual(self.resize(), 'resized')
        self.assert_resize_call(-1800, 50, 1296, 760)
        self.win.SetWindowPos.reset_mock()
        self.window(1280, 800, left=-200, top=900)
        self.assertEqual(self.resize(), 'resized')
        self.assert_resize_call(-1296, 280, 1296, 760)

    def test_style_minimize_maximize_and_fullscreen_are_unsafe(self):
        for style in (self.base_style | screen.win32con.WS_MINIMIZE,
                      self.base_style | screen.win32con.WS_MAXIMIZE,
                      screen.win32con.WS_POPUP | screen.win32con.WS_VISIBLE):
            with self.subTest(style=style):
                self.win.GetWindowLong.return_value = style
                self.assertEqual(self.resize(), 'unavailable')
        self.win.GetWindowLong.return_value = self.base_style
        self.win.GetWindowRect.return_value = (0, 0, 1920, 1080)
        self.assertEqual(self.resize(), 'unavailable')
        self.win.SetWindowPos.assert_not_called()

    def test_read_failures_never_allow_resize(self):
        self.win.GetWindowLong.side_effect = OSError('style denied')
        self.assertEqual(self.resize(), 'unavailable')
        self.win.GetWindowLong.side_effect = None
        self.win.GetWindowLong.return_value = self.base_style
        self.is_game.side_effect = OSError('identity denied')
        self.assertEqual(self.resize(), 'unavailable')
        self.is_game.side_effect = None
        self.read_only.side_effect = OSError('token denied')
        self.assertEqual(self.resize(), 'unavailable')
        self.read_only.side_effect = None
        self.win.GetClientRect.side_effect = OSError('client denied')
        self.assertEqual(self.resize(), 'unavailable')
        self.win.SetWindowPos.assert_not_called()

    def test_permission_and_non_game_window_are_unavailable(self):
        self.read_only.return_value = True
        self.assertEqual(self.resize(), 'unavailable')
        self.read_only.return_value = False
        self.is_game.return_value = None
        self.assertEqual(self.resize(), 'unavailable')
        self.win.SetWindowPos.assert_not_called()

    def test_delivery_requires_unchanged_identity_client_and_valid(self):
        self.is_game.side_effect = [self.identity, (self.h, 999, 1.0)]
        self.assertEqual(self.resize(), 'cancelled')
        self.win.SetWindowPos.assert_not_called()
        self.is_game.side_effect = None
        self.is_game.return_value = self.identity
        self.assertEqual(
            self.resize(valid=Mock(side_effect=[True, False])), 'cancelled')
        self.win.SetWindowPos.assert_not_called()
        self.win.GetClientRect.reset_mock()
        self.win.GetClientRect.side_effect = [(0, 0, 1280, 800), (0, 0, 1281, 800)]
        self.assertEqual(self.resize(), 'cancelled')
        self.win.SetWindowPos.assert_not_called()
        self.win.GetClientRect.side_effect = None
        self.win.GetClientRect.return_value = (0, 0, 1280, 800)
        self.is_game.reset_mock()
        self.is_game.side_effect = [self.identity, OSError('identity lost')]
        self.assertEqual(self.resize(), 'unavailable')
        self.win.SetWindowPos.assert_not_called()

    def test_valid_false_initially_cancels_before_window_access(self):
        self.assertEqual(self.resize(valid=Mock(return_value=False)), 'cancelled')
        self.is_game.assert_not_called()
        self.win.GetWindowLong.assert_not_called()
        self.win.SetWindowPos.assert_not_called()

    def test_setwindowpos_failure_is_unavailable(self):
        base = (0, 0, 1280, 800)
        self.win.GetClientRect.side_effect = None
        self.win.GetClientRect.return_value = base
        self.win.GetWindowRect.return_value = (100, 100, 1396, 940)
        self.win.SetWindowPos.return_value = False
        self.assertEqual(self.resize(), 'unavailable')
        self.win.SetWindowPos.reset_mock()
        self.win.SetWindowPos.side_effect = OSError('access denied')
        self.assertEqual(self.resize(), 'unavailable')
        self.assertEqual(self.win.SetWindowPos.call_count, 1)

    def test_delivery_rechecks_is_game_and_client_rect(self):
        self.assertEqual(self.resize(), 'resized')
        self.assertEqual(self.win.SetWindowPos.call_count, 1)
        self.assertEqual(self.is_game.call_count, 2)
        self.assertEqual(self.is_game.call_args.kwargs, {'return_identity': True})
        self.assertEqual(self.win.GetClientRect.call_count, 2)


if __name__ == '__main__':
    unittest.main()
