"""Coffee-only mouse timing. All game and cursor I/O is simulated."""
from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import Mock, patch

import actions
import coffee
from vision import Seen


class CoffeeTiming(TestCase):
    def gesture(self,bg,coffee_click=True,stop_at=99,protected=False):
        elapsed=0.
        trace=[]
        def tick(t):
            nonlocal elapsed
            elapsed+=t
        def event(key):trace.append((key,round(elapsed,3)))
        def post(h,msg,*args):
            for code,key in ((512,'move'),(513,'down'),(514,'up')):
                if msg==code:event(key)
        with ExitStack() as stack:
            def mock(key,**kw):return stack.enter_context(patch('actions.'+key,**kw))
            win=mock('w')
            win.GetForegroundWindow.return_value=2 if bg else 1
            win.GetClientRect.return_value=(0,0,1280,720)
            win.IsIconic.return_value=False
            win.WindowFromPoint.return_value=1
            win.ClientToScreen.return_value=win.GetCursorPos.return_value=(400,400)
            win.PostMessage.side_effect=post
            mock('win32process.GetWindowThreadProcessId',return_value=(1,2))
            mock('down',return_value=False)
            mock('is_game',return_value=True)
            mock('time',sleep=tick,monotonic=lambda:elapsed)
            move=mock('win32api.SetCursorPos',side_effect=lambda p:event('move'))
            send=mock('send',side_effect=lambda k,up:event('up' if up else 'down'))
            guard=stack.enter_context(patch('mouse_guard.protect'))
            guard.return_value.__enter__.return_value=lambda:True
            method=actions.background_input if bg else actions.perform
            result=method(1,'click',Seen('事务','click',(800,800)),
                          dict(background=True,coffee_click=coffee_click,cursor_sync=False,mouse_guard=protected),
                          lambda:elapsed<stop_at,(720,1280))
            if bg:
                move.assert_not_called()
                send.assert_not_called()
        return result,trace

    def test_foreground_and_window_message(self):
        for bg in (False,True):
            ok,events=self.gesture(bg)
            self.assertTrue(ok)
            self.assertEqual(events[:2],[('move',0.),('down',.100)])
            self.assertEqual(events[2][0],'up')
            self.assertGreaterEqual(events[2][1],.196)
            self.assertEqual(len(events),3)

    def test_protected_click_leaves_time_for_mouse_up(self):
        for bg in (False,True):
            ok,trace=self.gesture(bg,protected=True)
            self.assertTrue(ok)
            self.assertEqual([key for key,_ in trace],['move','down','up'])
            self.assertLess(trace[-1][1],.18)
            self.assertGreaterEqual(round(trace[-1][1]-trace[1][1],3),actions.COFFEE_PRESS)

    def test_cancel_before_and_during_press(self):
        for bg in (False,True):
            ok,trace=self.gesture(bg,stop_at=.08)
            self.assertFalse(ok)
            self.assertEqual(trace,[('move',0.)])
            ok,trace=self.gesture(bg,stop_at=.125)
            self.assertFalse(ok)
            self.assertEqual([k for k,t in trace],['move','down','up'])

    def test_other_tasks_and_keys_keep_original_timing(self):
        for bg,delay in ((False,.034),(True,.035)):
            ok,events=self.gesture(bg,False)
            self.assertTrue(ok)
            self.assertEqual(events[1],('down',delay))
        self.assertEqual(actions.duration('Space',{'coffee_click':True},.058),.058)

    def test_only_coffee_retry_moves_and_restores_after_idle(self):
        old,goal=(82,97),(524,766)
        with patch('coffee.Capture'),patch('actions.w') as win, \
             patch('actions.win32process.GetWindowThreadProcessId',return_value=(1,2)), \
             patch('actions.is_game',return_value=True),patch('actions.down',return_value=False), \
             patch('actions.win32api.SetCursorPos') as move,patch('actions.time.sleep') as sleep:
            b=coffee.Bridge(1,Mock(baseline=(2560,1440)),Mock(),True,Mock(),cursor_sync=False)
            b.check=b.valid=Mock(return_value=True)
            b.dims=(1440,2560)
            b.coffee_click=True
            win.GetForegroundWindow.return_value=2
            win.GetClientRect.return_value=(0,0,2560,1440)
            win.IsIconic.return_value=False
            win.ClientToScreen.return_value=goal
            # Initial mouse movement postpones even the final check.
            win.GetCursorPos.side_effect=[(0,1),old,old,old,old,old,goal,goal]
            guard=Mock(return_value=True)
            b.click(goal,retry_check=guard)
            guard.assert_called_once_with()
            self.assertEqual([c.args[0] for c in move.call_args_list],[goal,old])
            # An activation message can bring the game to the foreground.
            self.assertEqual([c.args[1] for c in win.PostMessage.call_args_list],
                             [actions.wc.WM_MOUSEMOVE,actions.wc.WM_LBUTTONDOWN,actions.wc.WM_LBUTTONUP])
            self.assertEqual([c.args[0] for c in sleep.call_args_list[-3:]],
                             [actions.COFFEE_SETTLE,actions.COFFEE_PRESS,actions.COFFEE_SETTLE])
            self.assertFalse(b.cursor_sync)
            move.reset_mock()
            win.PostMessage.reset_mock()
            win.GetCursorPos.side_effect=[old,old]
            # The first click landed late or the new frame is unavailable.
            b.click(goal,retry_check=lambda:False)
            move.assert_not_called()
            self.assertNotIn(513,[c.args[1] for c in win.PostMessage.call_args_list])
            with patch('coffee.background_input',return_value=True) as post:
                b.click((600,800))
                self.assertFalse(post.call_args.args[3]['cursor_sync'])
                self.assertFalse(post.call_args.args[3]['coffee_retry'])

    def test_cursor_does_not_fight_user_or_click_when_interrupted(self):
        initial,goal=(60,120),(525,767)
        with patch('actions.w') as win,patch('actions.win32api.SetCursorPos') as move, \
             patch('actions.down',return_value=False),patch('actions.time.sleep'):
            win.ClientToScreen.return_value=goal
            win.GetCursorPos.side_effect=[initial,initial,initial,(999,999),(999,999)]
            ok=actions.cursor_message(1,525,767,123,lambda:True,lambda:True,None,coffee_retry=True)
            self.assertFalse(ok)
            move.assert_called_once_with(goal)
            self.assertNotIn(513,[c.args[1] for c in win.PostMessage.call_args_list])

    def test_bridge_pause_is_scoped(self):
        for slow,delay in ((True,.100),(False,.05)):
            with patch('coffee.Capture'),patch('coffee.win32process.GetWindowThreadProcessId'):
                b=coffee.Bridge(1,Mock(baseline=(2560,1440)),Mock(),True,Mock())
            b.check=Mock(return_value=False)
            b.dims=(720,1280)
            b.coffee_click=slow
            with patch('coffee.perform',return_value=True) as send:
                b.click((100,200))
            self.assertEqual(send.call_args.args[3]['coffee_click'],slow)
            b.stop.wait.assert_called_once_with(delay)
