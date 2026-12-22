"""Offline Red Vine and coffee entry focus transitions. Never capture, move or click a real window."""
from itertools import count
from unittest import TestCase
from unittest.mock import Mock, call, patch

import win32con as wc

from coffee import Bridge, core
from vine import ResumablePageChange
from tests.test_vine_takeover import screen


class WindowFixture(TestCase):
    point=(192,76)

    def setUp(self):
        def mock(name,**kwargs):
            return self.enterContext(patch(name,**kwargs))
        self.win=win=Mock()
        for module in ('coffee','actions'):
            self.enterContext(patch(module+'.w',win))
            mock(module+'.is_game',return_value=True)
            mock(module+'.down',return_value=False)
            mock(module+'.time').monotonic.side_effect=count(0,.01)
        mock('coffee.Capture')
        self.owner=mock('coffee.win32process.GetWindowThreadProcessId',return_value=(22,33))
        self.send=mock('actions.send')
        self.move=mock('actions.win32api.SetCursorPos')
        self.move.side_effect=lambda xy:setattr(win.GetCursorPos,'return_value',xy)
        win.GetCursorPos.return_value=(5,7)
        win.ClientToScreen.side_effect=lambda h,p:p
        win.GetClientRect.return_value=(0,0,1280,720)
        win.WindowFromPoint.return_value=1
        win.IsIconic.return_value=False
        win.IsWindow.return_value=True
        self.focus(2)
        stop=Mock()
        stop.is_set.return_value=False
        stop.wait.return_value=False
        self.b=b=Bridge(1,Mock(baseline=(2560,1440)),stop,True,Mock())
        b.vine_report=Mock()
        b.cursor_sync=True
        b.next_preview=float('inf')
        b.cam.grab.return_value=screen('board','rules')

    def focus(self,h):
        self.win.GetForegroundWindow.return_value=h

    def buttons(self):
        return [c.args[1] for c in self.win.PostMessage.call_args_list
                if c.args[1] in (wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP)]


class MouseProtection(WindowFixture):
    def test_moving_pointer_after_drag_does_not_delay_protected_retry(self):
        self.b.raw()
        self.win.GetCursorPos.side_effect=lambda:(next(steps),7)
        steps=count()
        verify=Mock(return_value=True)
        held=iter((True,False,False))
        with patch('coffee.down',side_effect=lambda k:k==1 and next(held)):
            self.assertTrue(self.b._entry_ready(self.point,verify,1,protected=True))
        self.assertEqual(verify.call_count,2)
        self.assertFalse(self.buttons())

    def test_background_protection_starts_after_recheck(self):
        for coffee in (False,True):
            self.b.coffee_click=coffee
            self.b.vine_report=None if coffee else Mock()
            self.b.mouse_guard=True
            self.b.raw()
            with patch('mouse_guard.protect') as guard,patch('actions._attack_app_state',return_value=True):
                guard.return_value.__enter__.return_value=lambda:True
                def verify():
                    guard.assert_not_called()
                    return True
                self.b.click(self.point,entry_check=verify)
                guard.assert_called_once()
                guard.return_value.__exit__.assert_called_once()
            self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
            self.assertEqual(self.win.GetCursorPos(),(5,7))
            self.win.reset_mock()

    def test_late_page_change_or_message_only_does_not_touch_mouse(self):
        self.b.mouse_guard=True
        self.b.raw()
        with patch('mouse_guard.protect') as guard,patch('actions._attack_app_state',return_value=True):
            self.b.click(self.point,entry_check=lambda:False)
            self.assertFalse(self.buttons())
            guard.assert_not_called()
            self.b.cursor_sync=False
            self.b.click(self.point,entry_check=lambda:True)
            guard.assert_called_once_with(self.b.h)
            self.move.assert_not_called()

    def test_unavailable_guard_falls_back_once(self):
        self.b.mouse_guard=True
        self.b.raw()
        with patch('mouse_guard.protect') as guard,patch('actions._attack_app_state',return_value=True) as active:
            guard.return_value.__enter__.return_value=lambda:False
            self.b.click(self.point)
            self.assertEqual(active.call_args_list,[call(1,(22,33),True),call(1,(22,33),False)])
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])

    def test_interrupted_press_releases_and_restores(self):
        import actions
        def stop(delay):
            if delay==.040:raise RuntimeError('stop')
        with patch('mouse_guard.protect') as guard,patch('actions.time.sleep',side_effect=stop):
            guard.return_value.__enter__.return_value=lambda:True
            with self.assertRaisesRegex(RuntimeError,'stop'):
                actions.protected_click(1,10,20,0,lambda:True,lambda:True,lambda:True,None)
            guard.return_value.__exit__.assert_called_once()
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        self.assertEqual(self.win.GetCursorPos(),(5,7))

    def test_mouse_guard_immediately_yields_when_game_gains_focus(self):
        import ctypes
        import mouse_guard as mg
        g=mg._Guard(1)
        event=mg._Mouse()
        with patch('mouse_guard._next',return_value=0),patch('mouse_guard.time.monotonic',return_value=1), \
                patch('mouse_guard.win32gui.GetForegroundWindow',side_effect=[2,1,2]):
            g.end=1.1
            self.assertTrue(g.active())
            for msg in (wc.WM_LBUTTONDOWN,wc.WM_MOUSEMOVE,wc.WM_LBUTTONUP):
                self.assertEqual(g.filter(0,msg,ctypes.addressof(event)),0)
            self.assertTrue(g.stop.is_set())

    def test_filter_times_out_and_preserves_prior_drag_and_injected_motion(self):
        import ctypes
        import mouse_guard as mg
        g=mg._Guard()
        event=mg._Mouse()
        send=lambda msg:g.filter(0,msg,ctypes.addressof(event))
        with patch('mouse_guard._next',return_value=0),patch('mouse_guard.time.monotonic',return_value=1):
            g.end=1.1
            self.assertEqual(send(wc.WM_LBUTTONUP),0)
            for msg in (wc.WM_MOUSEMOVE,wc.WM_MOUSEWHEEL,wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP):
                self.assertEqual(send(msg),1)
            event.flags=1
            self.assertEqual(send(wc.WM_MOUSEMOVE),0)
            event.flags=0
            g.end=1
            self.assertEqual(send(wc.WM_MOUSEMOVE),0)


class VineButton(WindowFixture):
    def test_verified_toggle_is_scoped_to_one_game_press(self):
        self.b.raw()
        with patch('actions._attack_app_state',return_value=True) as active:
            self.b.click((1508,1114),entry_check=lambda:True)
            self.assertEqual(active.call_args_list,[call(1,(22,33),True),call(1,(22,33),False)])
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        self.assertEqual(self.win.GetCursorPos(),(5,7))
        self.send.assert_not_called()

    def test_already_changed_no_press(self):
        self.b.raw()
        with patch('actions._attack_app_state',return_value=True):
            self.assertIs(self.b.click((1604,1292),entry_check=lambda:False),False)
        self.assertFalse(self.buttons())
        self.move.assert_not_called()
        self.send.assert_not_called()


class CoffeeEntrySwitch(WindowFixture):
    point=(2156,1320)

    def test_message_only_coffee_keeps_frame_for_focus_recheck(self):
        self.assertIsNotNone(self.b.last_frame)
        self.assertIs(self.b.last_background,False)
        self.focus(2)
        self.b.click(self.point,entry_check=self.guard)
        self.move.assert_not_called()
        self.send.assert_not_called()
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])

    def setUp(self):
        super().setUp()
        self.b.vine_report=None
        self.b.cursor_sync=False
        self.b.coffee_click=True
        self.focus(1)
        self.b.raw()
        self.guard=Mock(return_value=True)

    def test_covered_cafe_entry_with_sync_targets_game_only(self):
        self.b.cursor_sync=True
        self.win.WindowFromPoint.return_value=2
        self.b.click(self.point,entry_check=self.guard)
        self.send.assert_not_called()
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        self.assertTrue(all(c.args[0]==1 for c in self.win.PostMessage.call_args_list))

    def test_temporary_overlay_before_press_rechecks_button(self):
        self.win.WindowFromPoint.side_effect=[2]+[1]*8
        self.b.click(self.point,entry_check=self.guard)
        self.assertEqual(self.guard.call_count,2)
        self.assertEqual(self.send.call_args_list,[call('click',False),call('click',True)])
        self.assertFalse(self.buttons())

    def test_change_to_background_before_press_resumes_with_messages(self):
        self.move.side_effect=lambda xy:self.focus(2)
        self.b.click(self.point,entry_check=self.guard)
        self.assertEqual(self.guard.call_count,2)
        self.move.assert_called_once()
        self.send.assert_not_called()
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])

    def test_change_to_foreground_while_activating(self):
        self.focus(2)
        self.win.PostMessage.side_effect=lambda *args:self.focus(1)
        self.b.click(self.point,entry_check=self.guard)
        self.assertEqual(self.guard.call_count,2)
        self.assertEqual(self.send.call_args_list,[call('click',False),call('click',True)])
        self.assertFalse(self.buttons())

    def test_after_down_no_second_click_even_on_source_screen(self):
        from vine_entry import activate_entry
        self.send.side_effect=lambda key,up:self.focus(2)
        read=Mock(return_value=self.point)
        activate_entry('快速移动',self.point,read,
                       lambda p:self.b.click(p,entry_check=self.guard),Mock(),Mock())
        self.assertEqual(self.send.call_args_list,[call('click',False),call('click',True)])
        self.assertFalse(self.buttons())
        self.guard.assert_not_called()
        read.assert_called_once()

    def test_target_disappears_while_waiting(self):
        self.win.WindowFromPoint.side_effect=[2,1,1]
        self.guard.side_effect=[True,False]
        self.assertIs(self.b.click(self.point,entry_check=self.guard),False)
        self.send.assert_not_called()
        self.move.assert_not_called()

    def test_busy_then_stopped(self):
        self.win.WindowFromPoint.return_value=2
        self.b.stop.wait.side_effect=[False,True]
        with self.assertRaises(core.AbortRequested):
            self.b.click(self.point,entry_check=self.guard)
        self.guard.assert_not_called()
        self.send.assert_not_called()

    def test_non_entry_click_and_persistent_obstruction_never_force_input(self):
        self.win.WindowFromPoint.return_value=2
        with self.assertRaises(core.AbortRequested):
            self.b.click(self.point)
        with self.assertRaisesRegex(core.AbortRequested,'遮挡'):
            self.b.click(self.point,entry_check=self.guard)
        self.guard.assert_called()  # Read-only progress checks while the target is covered.
        self.send.assert_not_called()
        self.move.assert_not_called()
        self.assertFalse(self.buttons())


class CoffeeCursorRetry(WindowFixture):
    point=(524,766)
    user_position=(820,460)

    def setUp(self):
        super().setUp()
        self.b.vine_report=None
        self.b.cursor_sync=False
        self.b.coffee_click=True
        self.b.dims=(1440,2560)
        self.win.GetClientRect.return_value=(0,0,2560,1440)
        self.guard=Mock(return_value=True)
        self.refresh=Mock(return_value=True)

    def retry(self):
        return self.b.click(self.point,entry_check=self.guard,retry_check=self.refresh)

    def interrupt_first_move(self,point):
        self.win.GetCursorPos.return_value=self.user_position if self.move.call_count==1 else point

    def test_interrupted_before_down_restores_new_cursor_after_one_press(self):
        self.move.side_effect=self.interrupt_first_move
        with self.assertLogs(core.log,level='INFO') as logs:
            self.retry()
        self.assertIn('等待空闲',logs.output[0])
        self.assertEqual(self.guard.call_count,2)
        self.assertEqual(self.refresh.call_count,2)
        self.assertEqual(self.move.call_args_list,[call(self.point),call(self.point),call(self.user_position)])
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        self.send.assert_not_called()

    def test_page_changes_before_resume_leaves_user_cursor_alone(self):
        self.move.side_effect=self.interrupt_first_move
        self.guard.side_effect=[True,False]
        self.assertIs(self.retry(),False)
        self.move.assert_called_once_with(self.point)
        self.assertEqual(self.win.GetCursorPos(),self.user_position)
        self.assertFalse(self.buttons())

    def test_mouse_moves_during_recheck_waits_before_repositioning(self):
        def refresh():
            if self.refresh.call_count==1:
                self.win.GetCursorPos.return_value=self.user_position
            return True
        self.refresh.side_effect=refresh
        self.retry()
        self.assertEqual(self.guard.call_count,2)
        self.assertEqual(self.move.call_args_list,[call(self.point),call(self.user_position)])
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])

    def disturb_before_move(self,limit):
        # Brief pauses let the two checks pass, then the user moves again
        # before the actual cursor positioning. No click has been attempted.
        def refresh():
            if self.refresh.call_count<=limit:
                self.win.GetCursorPos.return_value=(820+self.refresh.call_count,460)
            return True
        self.refresh.side_effect=refresh

    def test_repeated_busy_checks_do_not_consume_click_or_move_budget(self):
        self.disturb_before_move(5)
        with self.assertLogs(core.log,level='INFO') as logs:
            self.retry()
        self.assertIn('定位前鼠标移动',logs.output[0])
        self.assertEqual(self.guard.call_count,10)
        self.assertEqual(self.refresh.call_count,6)
        self.assertEqual(self.move.call_args_list,[call(self.point),call((825,460))])
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        self.send.assert_not_called()

    def test_repeated_busy_checks_cancel_if_order_changes(self):
        self.disturb_before_move(6)
        self.guard.side_effect=[True]*7+[False]
        self.assertIs(self.retry(),False)
        self.assertEqual(self.refresh.call_count,4)
        self.move.assert_not_called()
        self.assertFalse(self.buttons())

    def test_short_idle_gaps_never_extend_the_original_30s_deadline(self):
        self.disturb_before_move(1000)
        clock=[0.]
        def wait(delay):
            clock[0]+=delay
            return False
        self.b.stop.wait.side_effect=wait
        with patch('coffee.time.monotonic',side_effect=lambda:clock[0]):
            with self.assertRaisesRegex(core.AbortRequested,'输入忙'):
                self.retry()
        self.assertGreaterEqual(clock[0],30.)
        self.assertLess(clock[0],30.2)
        self.move.assert_not_called()
        self.assertFalse(self.buttons())

    def test_f8_after_repeated_busy_checks_cancels_without_input(self):
        self.disturb_before_move(8)
        self.b.stop.wait.side_effect=lambda delay:self.refresh.call_count>=4
        with self.assertRaisesRegex(core.AbortRequested,'已停止'):
            self.retry()
        self.move.assert_not_called()
        self.assertFalse(self.buttons())

    def test_mouse_busy_before_move_is_bounded_and_cancellable(self):
        self.win.GetCursorPos.side_effect=((i,7) for i in count())
        with patch('coffee.time.monotonic',side_effect=count(0,1)):
            with self.assertRaisesRegex(core.AbortRequested,'输入忙'):
                self.retry()
        self.b.stop.wait.return_value=True
        with self.assertRaisesRegex(core.AbortRequested,'已停止'):
            self.retry()
        self.move.assert_not_called()
        self.guard.assert_called()
        self.refresh.assert_not_called()
        self.assertFalse(self.buttons())

    def test_late_start_while_moving_cancels_the_pending_click(self):
        self.win.GetCursorPos.side_effect=((i,7) for i in count())
        self.guard.side_effect=[True,False]
        self.assertIs(self.retry(),False)
        self.assertEqual(self.guard.call_count,2)
        self.move.assert_not_called()
        self.send.assert_not_called()
        self.assertFalse(self.buttons())

    def test_mouse_quiet_after_old_six_second_limit_still_verifies_before_press(self):
        clock=[0.]
        def wait(seconds):
            clock[0]+=seconds
            return False
        self.b.stop.wait.side_effect=wait
        def moving():
            if clock[0]<8:return self.win.GetCursorPos.call_count,7
            return self.user_position if not self.move.call_count else self.move.call_args.args[0]
        self.win.GetCursorPos.side_effect=moving
        with patch('coffee.time.monotonic',side_effect=lambda:clock[0]):
            self.retry()
        self.assertGreater(clock[0],8)
        self.assertGreater(self.guard.call_count,2)
        self.refresh.assert_called_once()
        self.assertEqual(self.move.call_args_list,[call(self.point),call(self.user_position)])
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        self.send.assert_not_called()

    def test_persistent_takeover_has_reason_and_never_presses(self):
        self.move.side_effect=lambda xy:setattr(self.win.GetCursorPos,'return_value',self.user_position)
        with self.assertRaisesRegex(core.AbortRequested,'后台点击暂停 · 鼠标或按键持续被占用'):
            self.retry()
        self.assertEqual(self.move.call_count,3)
        self.assertEqual(self.b.stop.wait.call_args_list,[call(.30),call(.30),call(.50),call(.50)])
        self.assertFalse(self.buttons())

    def test_after_down_never_retries_or_restores_over_user(self):
        def post(hwnd,msg,*args):
            if msg==wc.WM_LBUTTONDOWN:
                self.focus(1)
                self.win.GetCursorPos.return_value=self.user_position
        self.win.PostMessage.side_effect=post
        self.assertIs(self.retry(),False)
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        self.move.assert_called_once_with(self.point)
        self.guard.assert_not_called()
        self.send.assert_not_called()

    def test_unknown_refusal_has_reason_and_does_not_reposition(self):
        with patch('coffee.background_input',return_value=False):
            with self.assertRaisesRegex(core.AbortRequested,'后台点击暂停 · 补点时窗口或输入状态变化'):
                self.retry()
        self.guard.assert_not_called()
        self.move.assert_not_called()


class FocusSwitch(WindowFixture):
    def test_switch_from_background_during_cursor_wait(self):
        self.b.raw()
        self.win.PostMessage.side_effect=lambda *args:self.focus(1)
        self.b.click(self.point)
        self.assertEqual(self.buttons(),[])
        self.assertEqual(self.send.call_args_list,[call('click',False),call('click',True)])
        self.assertEqual(self.b.cam.grab.call_count,3)

    def test_switch_to_background_before_mouse_down(self):
        self.focus(1)
        self.b.cursor_sync=False
        self.b.raw()
        self.move.side_effect=lambda xy:self.focus(2)
        self.b.click(self.point)
        self.send.assert_not_called()
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        self.assertEqual(self.b.cam.grab.call_count,3)

    def test_switch_after_background_down_releases_once(self):
        self.b.raw()
        def switch(h,msg,*args):
            if msg==wc.WM_LBUTTONDOWN:self.focus(1)
        self.win.PostMessage.side_effect=switch
        self.b.click(self.point)
        self.send.assert_not_called()
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        # After activation the game owns the cursor, not the old desktop app.
        self.move.assert_called_once_with((96,38))

    def test_guarded_press_yields_cursor_on_switch(self):
        self.b.mouse_guard=True
        self.b.raw()
        def switch(h,msg,*args):
            if msg==wc.WM_LBUTTONDOWN:self.focus(1)
        self.win.PostMessage.side_effect=switch
        with patch('mouse_guard.protect') as guard:
            guard.return_value.__enter__.return_value=lambda:True
            self.b.click(self.point,entry_check=lambda:True)
            guard.assert_called_once_with(1)
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        self.move.assert_called_once_with((96,38))

    def test_switch_after_foreground_down_releases_once(self):
        self.focus(1)
        self.b.raw()
        self.send.side_effect=lambda *args:self.focus(2)
        self.b.click(self.point)
        self.assertEqual(self.send.call_args_list,[call('click',False),call('click',True)])
        self.win.PostMessage.assert_not_called()

    def test_switch_again_during_recheck(self):
        self.b.raw()
        self.focus(1)
        def switch(delay):
            if delay==.12:self.focus(2)
            return False
        self.b.stop.wait.side_effect=switch
        self.b.click(self.point)
        self.send.assert_not_called()
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        self.assertEqual(self.b.cam.grab.call_count,4)

    def test_alt_tab_before_focus_changes(self):
        self.focus(1)
        self.b.raw()
        def switch(delay):
            if delay==.15:self.focus(2)
            return False
        self.b.stop.wait.side_effect=switch
        self.b.cursor_sync=False
        with patch('actions.down',side_effect=lambda k:k==wc.VK_MENU):
            self.b.click(self.point)
        self.send.assert_not_called()
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])

    def test_foreground_only_waits_then_checks_original(self):
        self.b.background=False
        self.focus(1)
        self.b.raw()
        self.focus(2)
        self.b.stop.wait.side_effect=lambda delay:self.focus(1)
        self.b.click(self.point)
        self.b.stop.wait.assert_any_call(.12)
        self.win.PostMessage.assert_not_called()
        self.assertEqual(self.send.call_args_list,[call('click',False),call('click',True)])
        self.assertEqual(self.b.cam.grab.call_count,3)

    def test_changed_page_blocks_send_and_hands_back_to_vine_loop(self):
        self.b.raw()
        self.focus(1)
        self.b.cam.grab.return_value=screen('begin','foe')
        with self.assertRaisesRegex(ResumablePageChange,'页面变化'):
            self.b.click(self.point)
        self.move.assert_not_called()
        self.send.assert_not_called()

    def test_changed_payment_blocks_send_after_switch(self):
        self.b.cam.grab.return_value=screen('success','chest','claim','skip')
        self.b.raw()
        self.focus(1)
        self.b.payment_check=Mock(side_effect=[True,False])
        with self.assertRaisesRegex(core.AbortRequested,'领奖账单'):
            self.b.click((1616,1318))
        self.send.assert_not_called()
        self.move.assert_not_called()

    def test_f8_during_wait_aborts(self):
        self.b.background=False
        self.focus(1)
        self.b.raw()
        self.focus(2)
        self.b.stop.wait.side_effect=lambda delay:setattr(self.b.stop.is_set,'return_value',True)
        with self.assertRaisesRegex(core.AbortRequested,'事务已停止'):
            self.b.click(self.point)
        self.send.assert_not_called()
        self.win.PostMessage.assert_not_called()

    def test_minimized_or_new_window_still_aborts(self):
        self.b.raw()
        self.focus(1)
        self.win.IsIconic.return_value=True
        with self.assertRaisesRegex(core.AbortRequested,'最小化'):
            self.b.click(self.point)
        self.win.IsIconic.return_value=False
        self.owner.return_value=(22,44)
        with self.assertRaisesRegex(core.AbortRequested,'更换'):
            self.b.click(self.point)
        self.send.assert_not_called()
        self.win.PostMessage.assert_not_called()

    def test_entry_key_only_if_table_still_close(self):
        self.b.raw()
        self.focus(1)
        with patch('coffee.marker',return_value='close') as marker:
            self.b.interact('F')
        self.assertEqual(marker.call_count,2)
        self.assertEqual(self.send.call_args_list,[call('F',False),call('F',True)])
        self.focus(2)
        with patch('coffee.marker',return_value='near'),self.assertRaisesRegex(core.AbortRequested,'入口状态变化'):
            self.b.interact('F')
        self.win.PostMessage.assert_not_called()

    def test_late_card_toggle_during_switch_never_toggles_back(self):
        self.b.raw()
        self.focus(1)
        self.b.card_retry=Mock(return_value=True)
        self.b.click(self.point)
        self.b.card_retry.assert_called_once()
        self.move.assert_not_called()
        self.send.assert_not_called()
        self.win.PostMessage.assert_not_called()

    def test_resize_during_press_still_releases_and_stops(self):
        self.focus(1)
        self.b.raw()
        def resize(*args):
            self.focus(2)
            self.win.GetClientRect.return_value=(0,0,1920,1080)
        self.send.side_effect=resize
        with self.assertRaisesRegex(core.AbortRequested,'游戏窗口尺寸变化'):
            self.b.click(self.point)
        self.assertEqual(self.send.call_args_list,[call('click',False),call('click',True)])
        self.win.PostMessage.assert_not_called()

    def test_obstructed_window_is_not_a_focus_switch(self):
        self.focus(1)
        self.b.raw()
        self.win.WindowFromPoint.return_value=2
        with self.assertRaisesRegex(core.AbortRequested,'窗口或输入状态变化'):
            self.b.click(self.point)
        self.move.assert_not_called()
        self.send.assert_not_called()
        self.win.PostMessage.assert_not_called()

    def test_unpaid_vine_with_overlay_never_sends_desktop_click(self):
        self.focus(1)
        self.b.raw()
        self.b.unpaid_vine=True
        self.win.WindowFromPoint.return_value=2
        self.b.click(self.point)
        self.send.assert_not_called()
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])

    def test_other_foreground_only_tasks_keep_their_stop_policy(self):
        self.b.vine_report=None
        self.b.background=False
        with self.assertRaisesRegex(core.AbortRequested,'游戏已切出'):
            self.b.click(self.point)
        self.b.stop.wait.assert_not_called()


class CoffeeFocusSwitch(WindowFixture):
    def setUp(self):
        super().setUp()
        self.b.vine_report=None
        self.b.coffee_click=True

    def test_foreground_switch_during_coffee_cursor_wait_resumes(self):
        self.b.raw()
        self.win.PostMessage.side_effect=lambda *args:self.focus(1)
        with patch('coffee.core.log.info') as info:
            self.b.click(self.point)
        self.assertEqual(self.send.call_args_list,[call('click',False),call('click',True)])
        self.assertEqual(self.buttons(),[])
        self.assertTrue(any('前后台切换' in c.args[0] for c in info.call_args_list))
