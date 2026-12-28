"""No desktop input. Measure complete, single-axis hotel PostMessage holds only."""
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from actions import DEFAULTS, VIRTUAL, InputAttempt, background_input
from screen import win32con as wc
from vision import Seen


class Clock:
    def __init__(self):
        self.ns=0

    def perf_counter_ns(self):return self.ns
    def monotonic(self):return self.ns/1e9
    def sleep(self,seconds):self.ns+=round(seconds*1e9)


class HotelBackgroundControls(unittest.TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.clock=Clock()
        self.win=stack.enter_context(patch('actions.w'))
        self.desktop=stack.enter_context(patch('actions.u'))
        self.cursor=stack.enter_context(patch('actions.win32api.SetCursorPos'))
        stack.enter_context(patch('actions.time',self.clock))
        stack.enter_context(patch('actions.down',return_value=False))
        stack.enter_context(patch('actions.is_game',return_value=True))
        stack.enter_context(patch('actions.win32process.GetWindowThreadProcessId',return_value=(123,456)))
        self.win.GetForegroundWindow.return_value=20
        self.win.IsIconic.return_value=False
        self.win.IsWindow.return_value=True
        self.win.GetClientRect.return_value=(0,0,1280,720)

    def tearDown(self):
        self.cursor.assert_not_called()
        self.win.SetForegroundWindow.assert_not_called()
        self.desktop.SendInput.assert_not_called()
        self.assertNotIn(wc.WM_ACTIVATE,self.events())
        self.assertTrue(all(c.args[0]==10 for c in self.win.PostMessage.call_args_list))

    def events(self):return [c.args[1] for c in self.win.PostMessage.call_args_list]

    def issue(self,move,label,point=(1280,720),allowed=lambda:True,**extras):
        self.win.PostMessage.reset_mock()
        self.attempt=InputAttempt(move_ms=888.)
        cfg=dict(DEFAULTS,background=True,hotel=True,hotel_start=True,hotel_route=True,attempt=self.attempt)
        cfg.update(extras)
        seen=Seen('希尔伯特旅馆 · '+label,move,point)
        return background_input(10,move,seen,cfg,allowed,(720,1280))

    def test_search_uses_the_requested_key_and_balances_middle_click(self):
        for key in ('left','right','back'):
            with self.subTest(key=key):
                label='后撤重置视角寻找门标' if key=='back' else '侧移寻找门标'
                self.assertTrue(self.issue(key,label,hotel_reframe=True))
                self.assertEqual(self.events(),[wc.WM_ACTIVATEAPP,wc.WM_KEYDOWN,wc.WM_MBUTTONDOWN,
                                                wc.WM_MBUTTONUP,wc.WM_KEYUP,wc.WM_ACTIVATEAPP])
                self.assertEqual([c.args[2] for c in self.win.PostMessage.call_args_list[1:5:3]],
                                 [VIRTUAL[key]]*2)
                self.assertAlmostEqual(self.attempt.move_ms,260)
                self.assertTrue(self.attempt.pressed)

    def test_reframe_refuses_unrelated_or_mismatched_pulses(self):
        for move,label in (('back','退出门框重新对准'),('back','侧移寻找门标'),
                           ('left','后撤重置视角寻找门标'),('walk','侧移寻找门标')):
            with self.subTest(move=move,label=label):
                self.assertFalse(self.issue(move,label,hotel_reframe=True))
                self.assertFalse(self.events())
                self.assertFalse(self.attempt.pressed)
                self.assertEqual(self.attempt.move_ms,0)

    def test_cancelled_reframe_releases_keys_and_carries_no_timing(self):
        for kind in (wc.WM_KEYDOWN,wc.WM_MBUTTONDOWN):
            self.assertFalse(self.issue('back','后撤重置视角寻找门标',hotel_reframe=True,
                                        allowed=lambda:kind not in self.events()))
            self.assertIn(wc.WM_KEYUP,self.events())
            self.assertEqual(self.events().count(wc.WM_MBUTTONDOWN),self.events().count(wc.WM_MBUTTONUP))
            self.assertTrue(self.attempt.pressed)
            self.assertEqual(self.attempt.move_ms,0)

    def test_regular_retreat_and_short_step_are_single_axis(self):
        for key,label in (('back','退出门框重新对准'),('walk','短步绕过立柱复核门标'),
                          ('left','侧移对准普通战斗门')):
            before=self.clock.monotonic()
            self.assertTrue(self.issue(key,label))
            self.assertEqual(self.events(),[wc.WM_KEYDOWN,wc.WM_KEYUP])
            self.assertAlmostEqual(self.attempt.move_ms,(self.clock.monotonic()-before)*1000)
            if key=='walk':self.assertTrue(270<=self.attempt.move_ms<283)

    def test_diagonal_entry_does_not_teach_a_forward_stride(self):
        for label,x in (('斜穿金色门槛',580),('向右斜穿金色门槛',1240)):
            self.assertTrue(self.issue('walk',label,(x,160),hotel_diagonal=True))
            self.assertEqual(self.events(),[wc.WM_KEYDOWN]*2+[wc.WM_KEYUP]*2)
            self.assertEqual(self.attempt.move_ms,0)

    def test_yaw_is_not_a_key_hold(self):
        self.assertTrue(self.issue('turn_right','尝试转动视角寻找门标',(1860,400),hotel_search=True))
        self.assertEqual(self.events().count(wc.WM_MOUSEMOVE),2)
        self.assertEqual(self.attempt.move_ms,0)

    def test_lost_focus_only_releases_the_key_already_down(self):
        def allowed():
            if self.clock.monotonic()>.025:self.win.GetForegroundWindow.return_value=10
            return True
        self.assertFalse(self.issue('walk','走向普通战斗门',allowed=allowed))
        self.assertEqual(self.events(),[wc.WM_KEYDOWN,wc.WM_KEYUP])
        self.assertTrue(self.attempt.switched)
        self.assertEqual(self.attempt.move_ms,0)

    def test_delayed_or_truncated_pulse_is_not_movement_evidence(self):
        self.clock.sleep=lambda _:setattr(self.clock,'ns',self.clock.ns+2_000_000_000)
        self.assertTrue(self.issue('walk','走向普通战斗门'))
        self.assertEqual(self.attempt.move_ms,0)
        self.assertFalse(self.issue('right','侧移对准普通战斗门',allowed=lambda:wc.WM_KEYDOWN not in self.events()))
        self.assertEqual(self.attempt.move_ms,0)
        self.assertEqual(self.events(),[wc.WM_KEYDOWN,wc.WM_KEYUP])
