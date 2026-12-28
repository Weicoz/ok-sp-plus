"""Mock-only regressions for BasicAttack foreground/background handoff."""
import unittest
from unittest import mock

import actions


class AttackSwitchTests(unittest.TestCase):
    H = 0x1111
    OTHER = 0x2222
    OWNER = (12,123)

    def setUp(self):
        self.window_open = True
        self.now = [100.0]
        self.patches = [
            mock.patch.object(actions, 'u', mock.MagicMock()),
            mock.patch.object(actions, 'w', mock.MagicMock()),
            mock.patch.object(actions, 'send'),
            mock.patch.object(actions, 'down', return_value=False),
            mock.patch.object(actions, 'is_game', return_value=True),
            mock.patch.object(actions, 'same_target', side_effect=self._same_target),
            mock.patch.object(actions, 'physical_shape', return_value=(720, 1280)),
            mock.patch.object(actions, 'background_combat', return_value=True),
            mock.patch.object(actions.win32process, 'GetWindowThreadProcessId',
                              side_effect=lambda h: self.OWNER if h == self.H else (22,999)),
            mock.patch.object(actions.time, 'monotonic',
                              side_effect=lambda: self.now[0]),
            mock.patch.object(actions.time, 'sleep', return_value=None),
        ]
        for patcher in self.patches:
            self.addCleanup(patcher.stop)
            patcher.start()
        self.w = actions.w
        self.w.GetForegroundWindow.return_value = self.OTHER
        self.w.IsWindow.return_value = True
        self.w.IsIconic.return_value = False
        self.w.GetClientRect.return_value = (0, 0, 1280, 720)
        self.shape = object()
        self.cfg = dict(auto_combat=True, background=True, combat_background=True)
        self.ctx = {}

    def _same_target(self, h, owner):
        return self.window_open and h == self.H and owner == self.OWNER

    def allowed(self):
        return True

    def update(self, attack, bg=True, allowed=None):
        return attack.update(self.H, bg, allowed or self.allowed, self.shape, self.cfg)

    def start_background_hold(self, attack):
        self.assertFalse(self.update(attack))
        self.assertTrue(self.update(attack))
        self.assertIsNotNone(attack.posted)

    def messages(self, msg):
        return [c for c in self.w.PostMessage.call_args_list if c.args[1] == msg]

    def test_retry_reposts_on_same_fresh_frame_without_toggling_lock(self):
        attack=actions.BasicAttack()
        self.start_background_hold(attack)
        self.now[0]+=.1
        self.assertTrue(attack.update(self.H,True,self.allowed,self.shape,self.cfg,retry=True))
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONUP)),1)
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)),2)
        self.assertEqual(len(self.messages(actions.wc.WM_MBUTTONDOWN)),1)
        self.assertFalse(attack.update(self.H,True,lambda:False,self.shape,self.cfg,retry=True))
        self.assertIsNone(attack.posted)
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)),2)
        actions.send.assert_not_called()

    def test_reaction_lifts_and_resumes_only_on_fresh_combat(self):
        attack=actions.BasicAttack()
        self.start_background_hold(attack)
        attack.refreshes=actions.BACKGROUND_REFRESH_LIMIT
        self.assertFalse(attack.update(self.H,True,self.allowed,self.shape,self.cfg,reaction=True))
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONUP)),1)
        self.assertEqual(len(self.messages(actions.wc.WM_ACTIVATEAPP)),1)
        self.assertFalse(self.update(attack))
        self.now[0]+=.15
        self.assertFalse(attack.sustain(self.H,True,self.allowed,self.shape,self.cfg))
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)),1)
        self.assertTrue(self.update(attack))
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)),2)
        self.assertEqual(len(self.messages(actions.wc.WM_MBUTTONDOWN)),1)
        attack.release()
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONUP)),2)
        self.assertEqual(len(self.messages(actions.wc.WM_ACTIVATEAPP)),2)
        actions.send.assert_not_called()

    def test_no_left_down_between_two_defenses_then_one_resume(self):
        attack=actions.BasicAttack()
        self.start_background_hold(attack)
        args=(self.H,True,self.allowed,self.shape)
        self.assertFalse(attack.update(*args,self.cfg,reaction=True))
        self.now[0]+=.125
        self.assertFalse(attack.update(*args,dict(self.cfg,wait_repeat=True)))
        self.now[0]+=.045
        self.assertFalse(attack.update(*args,self.cfg,reaction=True))
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONUP)),1)
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)),1)
        self.now[0]+=.13
        self.assertTrue(self.update(attack))
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)),2)
        actions.send.assert_not_called()

    def test_health_recovery_does_not_restart_the_refresh_burst(self):
        attack=actions.BasicAttack()
        self.start_background_hold(attack)
        self.assertTrue(attack.update(self.H,True,self.allowed,self.shape,
                                     dict(self.cfg,recover_hold=True),retry=True))
        for _ in range(6):
            self.now[0]+=.4
            self.assertTrue(self.update(attack))
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)),2)
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONUP)),1)
        self.assertEqual(len(self.messages(actions.wc.WM_MBUTTONDOWN)),1)
        actions.send.assert_not_called()

    @staticmethod
    def simple_battle():
        from combat import SIMPLE_HUD
        from tests.test_defense import hud
        img=hud()
        height,width=SIMPLE_HUD.shape
        img[332:332+height,1209:1209+width]=SIMPLE_HUD[...,None]
        return img

    def test_worker_rechecks_a_long_stall_and_stops_retrying_on_freeze(self):
        from worker import Worker
        worker=Worker()
        worker.configure(dict(actions.DEFAULTS,auto_combat=True,assume_combat=True,
                              background=True,mouse_guard=False),True)
        img=self.simple_battle()
        def grab(_):
            i=capture.call_count
            self.now[0]=100+i/5
            if i<65:img[120:520,240:400]=80*(i%2)
            return img
        with (mock.patch('worker.Capture') as cam,mock.patch('worker.Vision'),mock.patch('worker.w',self.w),
              mock.patch('worker.is_game',return_value=True),mock.patch('worker.locate',return_value=self.H),
              mock.patch('worker.read_only',return_value=False),mock.patch('worker.CLOCK',side_effect=lambda:self.now[0]),
              mock.patch('worker.perform') as front,mock.patch('worker.background_input') as defense,
              mock.patch.object(worker.exit,'wait',side_effect=lambda _:capture.call_count>=130)):
            capture=cam.return_value.grab
            capture.side_effect=grab
            worker.loop()
        records=[r['reason'] for r in worker.journal.snapshot() if r['kind']=='attack_feedback']
        self.assertEqual(records,['retry_hold','reposted']*2+['scene_still'])
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)),1+actions.BACKGROUND_REFRESH_LIMIT+2)
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONUP)),3)
        self.assertEqual(len(self.messages(actions.wc.WM_MBUTTONDOWN)),1)
        front.assert_not_called()
        defense.assert_not_called()
        actions.send.assert_not_called()

    def test_daily_long_stall_reposts_single_holds_without_relocking(self):
        from daily import Route
        from daily_vision import Plan
        route=mock.Mock(plan=Plan(auto_combat=True,assume_combat=True,background=True,mouse_guard=False),
                        h=self.H,stamp=100.,epoch=0,job=None,attack=actions.BasicAttack())
        img=self.simple_battle()
        releases=[]
        def grab(*_):
            i=route.frame.call_count
            if i>130:raise RuntimeError('end of clip')
            self.now[0]=route.stamp=100+i/5
            img[120:520,240:400]=80*(i%2)
            return img
        def post(h,msg,*args):
            if msg==actions.wc.WM_LBUTTONUP:releases.append(self.now[0])
        self.w.PostMessage.side_effect=post
        route.frame.side_effect=grab
        with (mock.patch('daily.clock',side_effect=lambda:self.now[0]),mock.patch('daily.w',self.w),
              mock.patch('daily.perform') as front,mock.patch('daily.background_input') as defense):
            with self.assertRaisesRegex(RuntimeError,'end of clip'):
                Route.battle(route)
        self.assertEqual(len(releases),3)
        self.assertTrue(all(b-a>=8. for a,b in zip(releases,releases[1:])))
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)),1+actions.BACKGROUND_REFRESH_LIMIT+3)
        self.assertEqual(len(self.messages(actions.wc.WM_MBUTTONDOWN)),1)
        self.assertEqual(sum('已重新投递后台普攻' in c.args[0] for c in route.note.call_args_list),3)
        route.attack.release()
        self.assertEqual(len(releases),4)
        front.assert_not_called()
        defense.assert_not_called()
        actions.send.assert_not_called()
        self.w.SetForegroundWindow.assert_not_called()

    def test_paused_background_attack_cannot_resume_on_focus_loss_or_stop(self):
        for stop in (False,True):
            self.w.reset_mock()
            self.w.GetForegroundWindow.return_value=self.OTHER
            attack=actions.BasicAttack()
            self.start_background_hold(attack)
            for _ in range(2):
                attack.update(self.H,True,self.allowed,self.shape,self.cfg,reaction=True)
            self.now[0]+=.2
            if not stop:self.w.GetForegroundWindow.return_value=self.H
            self.assertFalse(self.update(attack,allowed=lambda:not stop))
            self.assertIsNone(attack.posted)
            self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONUP)),1)
            self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)),1)
            actions.send.assert_not_called()

    def test_replaced_window_during_defense_cannot_receive_resume(self):
        attack=actions.BasicAttack()
        self.start_background_hold(attack)
        attack.update(self.H,True,self.allowed,self.shape,self.cfg,reaction=True)
        self.now[0]+=.2
        self.window_open=False
        before=self.w.PostMessage.call_count
        self.assertFalse(self.update(attack))
        self.assertIsNone(attack.posted)
        self.assertEqual(self.w.PostMessage.call_count,before)

    def test_manual_button_up_requires_new_combat_frames_to_resume(self):
        self.w.GetForegroundWindow.return_value=self.H
        self.w.WindowFromPoint.return_value=self.H
        attack=actions.BasicAttack()
        self.assertFalse(self.update(attack,False))
        self.assertTrue(self.update(attack,False))
        actions.down.side_effect=lambda k:k==1
        attack.watch()
        self.assertTrue(attack.held)
        actions.send.reset_mock()
        actions.down.side_effect=None
        attack.watch()
        self.assertIsNone(attack.held)
        self.assertFalse(self.update(attack,False))
        actions.send.assert_not_called()
        self.assertTrue(self.update(attack,False))
        actions.send.assert_called_once_with('attack',False)

    def test_foreground_defense_releases_only_our_hold(self):
        self.w.GetForegroundWindow.return_value=self.H
        self.w.WindowFromPoint.return_value=self.H
        attack=actions.BasicAttack()
        self.update(attack,False)
        self.assertTrue(self.update(attack,False))
        actions.send.reset_mock()
        attack.update(self.H,False,self.allowed,self.shape,self.cfg,reaction=True)
        self.assertIsNone(attack.held)
        self.now[0]+=.15
        self.assertFalse(self.update(attack,False))
        self.assertTrue(self.update(attack,False))
        self.assertEqual(actions.send.call_args_list,[mock.call('attack',True),mock.call('attack',False)])

    def test_background_switch_uses_window_messages_only(self):
        attack = actions.BasicAttack()
        self.start_background_hold(attack)

        self.assertEqual(len(self.messages(actions.wc.WM_MBUTTONDOWN)), 1)
        self.assertEqual(len(self.messages(actions.wc.WM_MBUTTONUP)), 1)
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)), 1)
        self.assertIsNone(attack.held)
        actions.send.assert_not_called()
        actions.u.SendInput.assert_not_called()
        self.w.SetForegroundWindow.assert_not_called()
        self.w.SetFocus.assert_not_called()

    def test_watchdog_lifts_then_reacquires_only_from_fresh_same_game_frame(self):
        attack=actions.BasicAttack()
        self.start_background_hold(attack)
        self.now[0]+=.40
        attack.watch()
        self.assertIsNone(attack.posted)
        self.assertFalse(attack.sustain(self.H,True,self.allowed,self.shape,self.cfg))
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)),1)
        self.assertTrue(self.update(attack))
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)),2)
        self.assertEqual(len(self.messages(actions.wc.WM_MBUTTONDOWN)),1)
        self.now[0]+=1
        attack.watch()
        self.assertFalse(self.update(attack))
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)),2)
        actions.send.assert_not_called()

    def test_disappearing_alt_tab_popup_never_targets_desktop(self):
        attack=actions.BasicAttack()
        def lookup(h):
            if h==self.H:return self.OWNER
            raise OSError('popup closed')
        actions.win32process.GetWindowThreadProcessId.side_effect=lookup
        self.assertFalse(self.update(attack))
        self.assertFalse(self.update(attack))
        self.w.PostMessage.assert_not_called()
        actions.send.assert_not_called()

    def test_refresh_only_fresh_background_frames_and_is_bounded(self):
        attack = actions.BasicAttack()
        self.start_background_hold(attack)
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)), 1)

        # Same timestamp and HUD-loss sustain frames are not fresh confirmations.
        self.assertTrue(self.update(attack))
        self.now[0] = 100.5
        self.assertTrue(attack.sustain(self.H, True, self.allowed,
                                       self.shape, self.cfg))
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)), 1)

        for _ in range(10):
            self.now[0] += 1.0
            self.assertTrue(self.update(attack))

        downs = self.messages(actions.wc.WM_LBUTTONDOWN)
        self.assertEqual(len(downs), 1 + actions.BACKGROUND_REFRESH_LIMIT)
        self.assertEqual(len(self.messages(actions.wc.WM_MBUTTONDOWN)), 1)
        self.assertEqual(len(self.messages(actions.wc.WM_MBUTTONUP)), 1)

    def test_refresh_never_posts_to_a_suspicious_target(self):
        attack = actions.BasicAttack()
        self.start_background_hold(attack)
        before = self.w.PostMessage.call_count

        self.window_open = False
        self.w.IsWindow.return_value = False
        self.now[0] += 1.0
        self.assertFalse(self.update(attack))

        self.assertEqual(self.w.PostMessage.call_count, before)
        self.assertIsNone(attack.posted)
        self.assertFalse(attack.refreshes)

    def test_state_pair_per_hold_and_cancel_during_settle(self):
        attack = actions.BasicAttack()
        self.start_background_hold(attack)
        self.now[0] += .5
        self.assertTrue(self.update(attack))
        attack.release()
        attack.release()
        msg = actions.wc.WM_ACTIVATEAPP
        self.assertEqual(self.messages(msg), [mock.call(self.H,msg,x,22) for x in (1,0)])
        self.assertEqual(self.w.PostMessage.call_args_list[-2].args[1],actions.wc.WM_LBUTTONUP)
        self.w.PostMessage.reset_mock()
        actions.time.sleep.side_effect=lambda _: setattr(self.w.IsIconic,'return_value',True)
        self.assertFalse(self.update(attack))
        self.assertFalse(self.update(attack))
        self.assertEqual(self.w.PostMessage.call_args_list,[mock.call(self.H,msg,x,22) for x in (1,0)])

    def test_alt_tab_round_trip_reacquires_on_live_frame_without_relocking(self):
        attack=actions.BasicAttack()
        self.w.GetForegroundWindow.return_value=self.w.WindowFromPoint.return_value=self.H
        self.assertFalse(self.update(attack,False))
        self.assertTrue(self.update(attack,False))
        self.w.GetForegroundWindow.return_value=self.OTHER
        attack.watch()
        self.now[0]+=.1
        self.assertFalse(attack.sustain(self.H,True,self.allowed,self.shape,self.cfg))
        self.assertTrue(self.update(attack))
        self.w.GetForegroundWindow.return_value=self.H
        self.now[0]+=.1
        self.assertTrue(self.update(attack,False))
        self.assertEqual([c.args[1:] for c in self.w.PostMessage.call_args_list],
                         [(actions.wc.WM_ACTIVATEAPP,1,22),
                          (actions.wc.WM_LBUTTONDOWN,1,360<<16|640),
                          (actions.wc.WM_LBUTTONUP,0,360<<16|640)])
        self.assertEqual(actions.send.call_args_list,[mock.call('lock_on',False),mock.call('lock_on',True),
                         mock.call('attack',False),mock.call('attack',True),mock.call('attack',False)])
        self.w.SetForegroundWindow.assert_not_called()
        self.w.SetFocus.assert_not_called()

    def test_minimize_releases_background_hold_immediately(self):
        attack = actions.BasicAttack()
        self.start_background_hold(attack)
        self.w.IsIconic.return_value = True

        attack.watch()

        self.assertIsNone(attack.posted)
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONUP)), 1)
        self.assertEqual(len(self.messages(actions.wc.WM_LBUTTONDOWN)), 1)
        actions.u.SendInput.assert_not_called()

    def test_close_releases_state_without_messaging_dead_window(self):
        attack = actions.BasicAttack()
        self.start_background_hold(attack)
        before = self.w.PostMessage.call_count
        self.window_open = False
        self.w.IsWindow.return_value = False

        attack.watch()

        self.assertIsNone(attack.posted)
        self.assertEqual(self.w.PostMessage.call_count, before)
        self.assertFalse(attack.hits)

    def test_foreground_hold_releases_on_background_switch(self):
        attack = actions.BasicAttack()
        attack.held = (self.H, self.OWNER, 1280, 720)
        attack.last = self.now[0]
        self.w.GetForegroundWindow.return_value = self.OTHER

        attack.watch()

        self.assertIsNone(attack.held)
        actions.send.assert_called_once_with('attack', True)


if __name__ == '__main__':
    unittest.main()
