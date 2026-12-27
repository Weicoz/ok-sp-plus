"""Offline checks for static RenderFull frames and fail-closed permission checks."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import screen

from screen import Capture, CaptureHealth, WindowGDI, read_only, StaleFrame


class Clock:
    def __init__(self,value=1000.):
        self.now=value

    def __call__(self):
        return self.now


class StaticRenderFull(unittest.TestCase):
    def gdi(self):
        g=WindowGDI.__new__(WindowGDI)
        g.window=SimpleNamespace(height=80,width=120)
        g.validated=False
        return g

    def test_static_non_black_frame_is_accepted(self):
        frame=np.full((80,120,4),40,np.uint8)
        g=self.gdi()
        g.frame=Mock(return_value=frame)
        with patch('screen.time.sleep'):
            out=g.get_frame_for_probe(1.5)
        self.assertIs(out,frame)
        self.assertTrue(g.validated)
        self.assertEqual(g.frame.call_count,4)

    def test_static_black_frame_is_still_rejected(self):
        g=self.gdi()
        g.frame=Mock(return_value=np.zeros((80,120,4),np.uint8))
        with patch('screen.time.sleep'):
            self.assertIsNone(g.get_frame_for_probe(1.5))
        self.assertFalse(g.validated)


class PermissionFailClosed(unittest.TestCase):
    def test_permission_lookup_error_treats_game_as_read_only(self):
        with patch('screen.elevated',side_effect=OSError('denied')):
            self.assertTrue(read_only(123))
            self.assertFalse(read_only(0))

    def test_confirmed_non_elevated_game_is_not_read_only(self):
        with patch('screen.elevated',return_value=False):
            self.assertFalse(read_only(123))


class CaptureHealthStats(unittest.TestCase):
    def test_wgc_is_skipped_before_windows_10_1903(self):
        for build,expected in ((17134,False),(17763,False),(18362,True),(19045,True),(22631,True)):
            with self.subTest(build=build), \
                 patch('screen.sys.getwindowsversion',return_value=SimpleNamespace(build=build)):
                self.assertIs(screen.wgc_supported(),expected)

    def test_old_windows_build_skips_wgc_and_uses_renderfull(self):
        cam=Capture(validator=lambda _:True,health=CaptureHealth())
        live,fallback=Mock(),Mock()
        cam.backends=(('WGC',lambda _:live),('WGC HDR',lambda _:live),('窗口 RenderFull',lambda _:fallback))
        frame=np.full((80,120,3),20,np.uint8)
        fallback.get_frame_for_probe.return_value=frame
        with patch('screen.wgc_supported',return_value=False), \
             patch('screen.w.GetClientRect',return_value=(0,0,120,80)), \
             patch('screen.win32process.GetWindowThreadProcessId',return_value=(1,123)), \
             self.assertLogs(level='WARNING') as logs:
            np.testing.assert_array_equal(cam.grab(12),frame)
        self.assertEqual(cam.method,'窗口 RenderFull')
        live.get_frame_for_probe.assert_not_called()
        fallback.get_frame_for_probe.assert_called_once_with(1.5)
        self.assertFalse(cam.failures)
        self.assertTrue(any('不支持 WGC' in line for line in logs.output))
        cam.close()

    def test_wgc_one_missed_frame_keeps_session_second_miss_falls_back(self):
        cam=Capture(validator=lambda _:True,health=CaptureHealth())
        live,fallback=Mock(),Mock()
        cam.backends=(('WGC',lambda _:live),('窗口 RenderFull',lambda _:fallback))
        frame=np.full((80,120,3),20,np.uint8)
        live.get_frame_for_probe.side_effect=[frame,None,frame+1,None,None]
        fallback.get_frame_for_probe.return_value=frame+2
        with patch('screen.w.GetClientRect',return_value=(0,0,120,80)), \
             patch('screen.win32process.GetWindowThreadProcessId',return_value=(1,123)):
            cam.grab(12)
            with self.assertRaises(StaleFrame):cam.grab(12)
            live.close.assert_not_called()
            np.testing.assert_array_equal(cam.grab(12),frame+1)
            with self.assertRaises(StaleFrame):cam.grab(12)
            np.testing.assert_array_equal(cam.grab(12),frame+2)
            live.close.assert_called_once()
            self.assertEqual(cam.method,'窗口 RenderFull')
            cam.close()

    def test_session_frames_rejections_and_events(self):
        h=CaptureHealth()
        with patch('screen.u.GetDpiForWindow',return_value=120):
            h.target(12,1280,720,'WGC')
        h.opened('WGC')
        h.note_frame(10.,True)
        h.note_frame(10.1,False)
        h.reject('black')
        h.note_stale('连续静帧')
        h.failed('WGC','窗口未返回有效尺寸')
        snap=h.snapshot(now=11.)
        self.assertEqual((snap['session'],snap['opens'],snap['reconnects']),(1,1,0))
        self.assertEqual(snap['backend'],'WGC')
        self.assertEqual(snap['window'],{'hwnd':12,'width':1280,'height':720,'dpi':120})
        self.assertEqual((snap['frames'],snap['changed_frames'],snap['static_frames']),(2,1,1))
        self.assertEqual(snap['last_success_age_s'],.9)
        self.assertEqual(snap['last_change_age_s'],1.)
        self.assertEqual(snap['frame_interval_ms'],{'p50':100.,'p95':100.,'max':100.})
        self.assertEqual(snap['failures'],{'WGC':1})
        self.assertEqual(snap['rejected'],{'black':1,'stale':1})
        self.assertIn('backend_fail',[e['kind'] for e in snap['events']])
        h.opened('WGC HDR')
        snap=h.snapshot(now=11.)
        self.assertEqual((snap['session'],snap['opens'],snap['reconnects']),(2,2,1))
        self.assertEqual(snap['backend'],'WGC HDR')

    def test_backend_failure_backoff_grows_and_is_capped(self):
        cam=Capture()
        with patch('screen.time.monotonic',return_value=100.):
            for n in range(8):
                cam._fail_backend('WGC')
                self.assertEqual(cam.failures['WGC'],n+1)
                self.assertAlmostEqual(cam.backoff['WGC'],100.+min(60.,2.**n))
        self.assertEqual(cam.backoff['WGC'],160.)

    def test_loading_screen_fallback_retries_wgc_early_then_backs_off(self):
        cam=Capture(health=CaptureHealth())
        cam.requested='WGC'
        with patch('screen.time.monotonic',return_value=100.):
            for wait in (4,8,16,32,45,45):
                cam._fail_backend('WGC')
                cam._open(1,1280,720,(1,1280,720,123),'WGC HDR',Mock())
                self.assertEqual(cam.retry_after,100+wait)
                cam.close()

    def test_close_records_session_duration(self):
        h=CaptureHealth()
        h.opened('WGC')
        h.closed()
        snap=h.snapshot()
        self.assertIn('close',[e['kind'] for e in snap['events']])
        self.assertGreaterEqual(snap['last_session_ms'],0.)

    def test_persistent_failure_records_backend_attempts_and_reasons(self):
        clock=Clock()
        cam=Capture(validator=lambda _:True,health=CaptureHealth())
        live,render=Mock(),Mock()
        cam.backends=(('WGC',lambda _:live),('WGC HDR',lambda _:live),
                      ('窗口 RenderFull',lambda _:render))
        live.get_frame_for_probe.return_value=None
        render.get_frame_for_probe.return_value=None
        with patch('screen.time.monotonic',side_effect=clock), \
             patch('screen.w.GetClientRect',return_value=(0,0,120,80)), \
             patch('screen.win32process.GetWindowThreadProcessId',return_value=(1,123)), \
             patch('screen.time.sleep'):
            with self.assertRaises(screen.CaptureUnavailable):
                cam.grab(12)
            self.assertEqual(cam.attempts,{'WGC':1,'WGC HDR':1,'窗口 RenderFull':1})
            clock.now+=10
            with self.assertRaises(screen.CaptureUnavailable):
                cam.grab(12)
        self.assertEqual(cam.attempts,{'WGC':2,'WGC HDR':2,'窗口 RenderFull':2})
        self.assertEqual(cam.last_errors,{'WGC':'未返回有效帧','WGC HDR':'未返回有效帧',
                                         '窗口 RenderFull':'未返回有效帧'})
        self.assertEqual(cam.health.snapshot()['attempts'],
                         {'WGC':2,'WGC HDR':2,'窗口 RenderFull':2})

    def test_new_window_discards_old_client_backoff_and_retries_preferred(self):
        clock=Clock()
        cam=Capture(validator=lambda _:True,health=CaptureHealth())
        live,render=Mock(),Mock()
        cam.backends=(('WGC',lambda _:live),('WGC HDR',lambda _:live),
                      ('窗口 RenderFull',lambda _:render))
        live.get_frame_for_probe.return_value=None
        render.get_frame_for_probe.side_effect=[np.full((80,120,3),10,np.uint8),
                                                np.full((80,120,3),11,np.uint8)]
        owners=iter([(1,123),(1,123),(1,124),(1,124)])
        with patch('screen.time.monotonic',side_effect=clock), \
             patch('screen.time.sleep'), \
             patch('screen.w.GetClientRect',return_value=(0,0,120,80)), \
             patch('screen.win32process.GetWindowThreadProcessId',
                   side_effect=lambda h:next(owners)):
            np.testing.assert_array_equal(cam.grab(12),np.full((80,120,3),10,np.uint8))
            self.assertEqual(cam.method,'窗口 RenderFull')
            self.assertEqual(set(cam.failures),{'WGC','WGC HDR'})
            self.assertTrue(cam.backoff)
            live.get_frame_for_probe.return_value=np.full((80,120,3),50,np.uint8)
            np.testing.assert_array_equal(cam.grab(12),np.full((80,120,3),50,np.uint8))
        self.assertEqual(cam.method,'WGC')
        self.assertFalse(cam.failures)
        self.assertFalse(cam.backoff)
        render.close.assert_called_once()


if __name__=='__main__':
    unittest.main()
