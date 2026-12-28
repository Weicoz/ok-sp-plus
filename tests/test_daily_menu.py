"""Daily menu navigation with simulated windows and no desktop input."""
from contextlib import ExitStack
from threading import Event
import unittest
from unittest.mock import Mock, patch

import actions
import daily
from daily_vision import Plan
from replay import Journal
from resilience import run_with_retry, should_retry
from viewport import Viewport


class DailyMenu(unittest.TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        def mock(name,**kwargs):
            return stack.enter_context(patch(name,**kwargs))
        r=self.route=daily.Route.__new__(daily.Route)
        r.h=123450
        r.run_identity=(r.h,654320,31764.)
        r.plan=Plan(budget=90,rewards=False)
        r.cam=Mock(method='WGC')
        r.shape=Viewport(1080,1920)
        r.stop=Event()
        r.wait=Mock()
        r.stamp=1.
        r.last_background=True
        self.clock=mock('daily.clock',return_value=1.2)
        self.permission=mock('daily.read_only',return_value=False)
        self.identity=mock('daily.game_identity',return_value=r.run_identity)
        self.binding=mock('daily.binding',return_value=None)
        mock('daily.down',return_value=False)
        self.win=mock('daily.w')
        self.win.error=OSError
        self.win.GetForegroundWindow.return_value=876540
        self.win.IsIconic.return_value=False
        self.win.IsWindow.return_value=True
        self.win.GetClientRect.return_value=(0,0,1920,1080)
        self.win.ClientToScreen.side_effect=lambda h,pos:pos
        self.win.WindowFromPoint.return_value=876540
        self.bg=mock('daily.background_input',return_value=True)
        self.fg=mock('daily.perform',return_value=True)
        self.log=mock('ui_guard.UI_TRACE',new=Journal())

    def results(self):
        return [row['result'] for row in self.log.snapshot()]

    def test_partial_post_releases_once_and_never_replays_menu(self):
        def post(h,message,key,flags):
            if message==actions.wc.WM_KEYDOWN:
                self.win.GetForegroundWindow.return_value=h
        def attempt():
            self.win.GetForegroundWindow.return_value=876540
            self.route.send('menu')
        self.win.PostMessage.side_effect=post
        self.bg.side_effect=actions.background_input
        with (patch('actions.w',self.win),patch('actions.down',return_value=False),
              patch('actions.win32process.GetWindowThreadProcessId',return_value=(7,654320)),
              patch('actions.win32api.MapVirtualKey',return_value=1),
              patch('actions.is_game',return_value=True),patch('actions.send') as physical,
              self.assertRaises(daily.roam.ReviewRequired)):
            run_with_retry(attempt,delay=0,max_attempts=2)
        self.assertEqual([(c.args[1],c.args[2]) for c in self.win.PostMessage.call_args_list],
                         [(actions.wc.WM_KEYDOWN,27),(actions.wc.WM_KEYUP,27)])
        self.assertEqual(self.results(),['switched_after_down','game_foreground'])
        self.fg.assert_not_called()
        physical.assert_not_called()
        self.win.SetForegroundWindow.assert_not_called()
        self.win.SetCursorPos.assert_not_called()

    def test_other_window_change_is_diagnostic_only_and_anonymous(self):
        self.win.GetForegroundWindow.side_effect=[876540,876540,982310]
        self.route.send('menu')
        self.bg.assert_called_once()
        self.assertEqual(self.results(),['sent','other_foreground'])
        self.win.WindowFromPoint.assert_called_once_with((960,540))
        for row in self.log.snapshot():
            self.assertEqual(row['step'],'menu_wgc_bg_center_covered_sync')
            self.assertTrue(set(row)<={'task','kind','time','seq','step','result','elapsed_ms'})
        self.win.GetWindowText.assert_not_called()
        self.win.SetCursorPos.assert_not_called()
        self.fg.assert_not_called()

    def test_secondary_window_switch_before_dispatch_and_back_is_visible(self):
        self.win.GetForegroundWindow.side_effect=[876540,982310,876540]
        self.route.send('menu')
        self.assertEqual(self.results(),['sent','other_foreground'])
        self.bg.assert_called_once()
        self.fg.assert_not_called()

    def test_foreground_only_route_never_promotes_the_game(self):
        self.route.plan=Plan(background=False)
        with self.assertRaises(RuntimeError):
            self.route.send('menu')
        self.assertEqual(self.results(),['background_disabled'])
        self.bg.assert_not_called()
        self.fg.assert_not_called()
        self.win.SetForegroundWindow.assert_not_called()

    def test_handoff_shares_the_same_attempt_without_a_run_identity(self):
        self.route.run_identity=None
        def partial(h,move,seen,cfg,allowed,shape):
            cfg['attempt'].pressed=True
            return False
        self.bg.side_effect=partial
        with patch('daily.hotel_handoff') as handoff,self.assertRaises(daily.roam.ReviewRequired):
            self.route.send('menu')
        handoff.return_value.delivered.assert_called_once_with(False,self.bg.call_args.args[3]['attempt'])
        self.assertEqual(self.results(),['unconfirmed'])
        self.assertTrue(handoff.return_value.background)
        self.bg.assert_called_once()

    def test_stale_or_expired_during_coverage_never_presses(self):
        for stale in (True,False):
            with self.subTest(stale=stale):
                self.log.clear()
                self.clock.return_value=2.3 if stale else 1.2
                def delayed(pos):
                    self.clock.return_value=2.3
                    return self.route.h
                self.win.WindowFromPoint.side_effect=delayed
                with self.assertRaises(daily.StaleFrame):
                    self.route.send('menu')
                self.assertEqual(self.results(),['stale_frame'])
                self.assertEqual(self.log.snapshot()[0]['elapsed_ms'],1300)
                self.bg.assert_not_called()
                self.fg.assert_not_called()

    def test_game_activation_before_keydown_cancels_both_modes(self):
        self.win.GetForegroundWindow.side_effect=[876540,self.route.h]
        with self.assertRaises(daily.StaleFrame):
            self.route.send('menu')
        self.assertEqual(self.results(),['switched_before_down','game_foreground'])
        self.bg.assert_not_called()
        self.fg.assert_not_called()

    def test_foreground_alt_tab_guard_stops_before_desktop_input(self):
        self.route.last_background=False
        self.win.GetForegroundWindow.return_value=self.route.h
        self.win.WindowFromPoint.return_value=self.route.h
        self.fg.side_effect=actions.perform
        with (patch('actions.w',self.win),patch('actions.down',side_effect=lambda key:key==9),
              patch('actions.is_game',return_value=True),patch('actions.send') as physical,
              self.assertRaises(daily.StaleFrame)):
            self.route.send('menu')
        self.assertEqual(self.results(),['switched_before_down'])
        physical.assert_not_called()
        self.bg.assert_not_called()

    def test_foreground_switch_during_press_has_no_background_fallback(self):
        self.route.last_background=False
        self.route.plan=Plan(cursor_sync=False)
        self.route.cam.method='WGC HDR'
        self.win.GetForegroundWindow.return_value=self.route.h
        self.win.WindowFromPoint.side_effect=OSError('secret')
        self.fg.side_effect=actions.perform
        def switch(move,release):
            self.win.GetForegroundWindow.return_value=876540
        with (patch('actions.w',self.win),patch('actions.down',return_value=False),
              patch('actions.is_game',return_value=True),patch('actions.send',side_effect=switch) as physical,
              self.assertRaises(daily.roam.ReviewRequired)):
            self.route.send('menu')
        self.assertEqual([c.args for c in physical.call_args_list],[('menu',False),('menu',True)])
        self.assertEqual(self.log.snapshot()[0]['step'],'menu_hdr_fg_center_unknown_direct')
        self.assertEqual(self.results(),['switched_after_down','game_background'])
        self.bg.assert_not_called()

    def test_rejection_before_press_retains_task_recheck_without_local_retry(self):
        self.bg.return_value=False
        with self.assertRaises(RuntimeError) as failure:
            self.route.send('menu')
        self.assertTrue(should_retry(failure.exception))
        self.assertEqual(self.results(),['not_sent'])
        self.bg.assert_called_once()
        self.fg.assert_not_called()

    def test_exception_after_keydown_is_final_and_redacted(self):
        def fail(h,move,seen,cfg,allowed,shape):
            cfg['attempt'].pressed=True
            raise OSError('secret caption 123450')
        self.bg.side_effect=fail
        with self.assertRaises(daily.roam.ReviewRequired) as failure:
            self.route.send('menu')
        self.assertEqual(self.results(),['error_after_down'])
        self.assertFalse(should_retry(failure.exception))
        self.assertNotIn('secret',str(failure.exception)+str(self.log.snapshot()))
        self.bg.assert_called_once()

    def test_window_identity_or_access_lost_during_refusal_fails_closed(self):
        self.bg.return_value=False
        for changed in ('window_changed','read_only'):
            with self.subTest(changed=changed):
                self.log.clear()
                self.identity.return_value=((self.route.h,654320,31765.) if changed=='window_changed'
                                            else self.route.run_identity)
                self.permission.side_effect=[False,changed=='read_only']
                with self.assertRaises(daily.roam.ReviewRequired):
                    self.route.send('menu')
                self.assertIn(changed,self.results())
        self.fg.assert_not_called()

    def test_permission_error_before_press_never_leaks_target(self):
        self.bg.side_effect=PermissionError('secret caption 123450')
        with self.assertRaises(daily.roam.ReviewRequired) as failure:
            self.route.send('menu')
        self.assertEqual(self.results(),['error_before_down','access_denied'])
        self.assertNotIn('secret',str(failure.exception)+str(self.log.snapshot()))
        self.bg.assert_called_once()

    def test_resized_or_minimized_window_requires_new_observation(self):
        self.bg.return_value=False
        self.win.GetClientRect.return_value=(0,0,1280,720)
        for iconic,reason in ((False,'resized'),(True,'minimized')):
            with self.subTest(iconic=iconic):
                self.log.clear()
                self.win.IsIconic.return_value=iconic
                with self.assertRaises(daily.StaleFrame):
                    self.route.send('menu')
                self.assertEqual(self.results(),['not_sent',reason])

    def test_read_only_and_changed_capture_mode_never_dispatch(self):
        self.permission.return_value=True
        with self.assertRaises(daily.roam.ReviewRequired):
            self.route.send('menu')
        self.permission.return_value=False
        self.win.GetForegroundWindow.return_value=self.route.h
        with self.assertRaises(daily.StaleFrame):
            self.route.send('menu')
        self.assertEqual([(row['step'],row['result']) for row in self.log.snapshot()],
                         [('menu','read_only'),('menu','focus_changed'),('menu','game_foreground')])
        self.fg.assert_not_called()
        self.bg.assert_not_called()

    def map_route(self):
        r=self.route
        r.book=daily.Ledger(r.plan)
        r.reader=Mock()
        r.epoch=0
        r.frame=Mock(side_effect=['map_a','map_b',daily.ObservationTimeout('unconfirmed')])
        r.note=Mock()
        r.attack=Mock()
        r.page=Mock(side_effect=['map','training'])
        r.select=Mock(return_value=False)
        r.click=Mock()
        return r

    def test_map_uses_two_matching_frames_then_observes_returned_page(self):
        r=self.map_route()
        with patch('daily.dv.travel',return_value=(1087,658)) as travel:
            r.execute()
        self.assertEqual([c.args[1] for c in travel.call_args_list],['map_a','map_b'])
        self.assertEqual(self.results(),['verified','sent','list'])
        self.assertEqual(self.log.snapshot()[-1]['step'],'map_return')
        self.assertEqual(r.page.call_args.args,('world','menu',*daily.F2))
        self.bg.assert_called_once()
        self.assertEqual(self.bg.call_args.args[1],'menu')
        r.click.assert_not_called()
        self.assertEqual((r.book.confirmed,r.book.pending),(0,0))

    def test_mismatched_map_does_not_send_even_a_return_key(self):
        r=self.map_route()
        with (patch('daily.dv.travel',side_effect=[(1087,658),None]),
              self.assertRaises(daily.ObservationTimeout)):
            r.execute()
        self.assertEqual(self.results(),[])
        self.bg.assert_not_called()
        self.fg.assert_not_called()
        r.select.assert_not_called()

    def test_unconfirmed_return_does_not_advance_or_repeat_action(self):
        r=self.map_route()
        r.page.side_effect=['map',daily.roam.ReviewRequired('window changed')]
        with (patch('daily.dv.travel',return_value=(1087,658)),
              self.assertRaises(daily.roam.ReviewRequired)):
            r.execute()
        self.assertEqual(self.results(),['verified','sent','unconfirmed'])
        self.bg.assert_called_once()
        r.select.assert_not_called()
        r.click.assert_not_called()
        self.assertEqual((r.book.confirmed,r.book.pending),(0,0))
