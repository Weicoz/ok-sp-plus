"""The combo axis must always make progress.

A real fight exposed two ways it could stall: a plain key step whose icon read
dark sat there forever, so the switch behind it never ran, and a switch
animation washes the icons out, which made an "if lit" branch skip itself.
Both looked like "this role never switches and never casts".
"""
import unittest
from unittest.mock import Mock,patch
from contextlib import ExitStack
import threading
import time

import numpy as np
import win32con as wc

from actions import (background_input,perform,InputAttempt,ComboHolds,
                     COMBO_KEYS,DEFAULTS,SCANS,VIRTUAL)
from combo_engine import compile_combo,SCRIPT_KEYS,SLOT_NAMES
from combat_resources import SLOT_NAMES as READERS
from replay import Journal
from role_policy import Policies
from rotation_driver import Director
from vision import Seen

from combo_axis import ComboAxis, KEY_WAIT, SWITCH_SETTLE

ROSTER = ('1505', '1509', '1502', '1501')


def axis_for(rid, script):
    axis = ComboAxis(ROSTER, {rid: script})
    assert not axis.errors, axis.errors
    return axis


def settle(axis, slot, now, e=True, q=True):
    """Two frames are needed before the slot is adopted and the script runs."""
    axis.observe(now, slot, e, q)
    return axis.observe(now + .1, slot, e, q)


class KeyStepTests(unittest.TestCase):
    def test_dark_key_does_not_stall_the_switch_behind_it(self):
        # 库拉蒂's real script: E sits in front of the switch to slot 2.
        axis = axis_for('1502', 'E, switch(2)')
        settle(axis, 3, 0., False, False)
        now, seen = .1, []
        for tick in range(40):
            now += .1
            key = axis.observe(now, 3, False, False)
            if key and key != 'idle':
                seen.append(key)
                break
        self.assertEqual(seen, ['2'], 'the switch must still happen when E never lights')
        self.assertLessEqual(now, SWITCH_SETTLE + KEY_WAIT + .5, 'the wait must be bounded')

    def test_a_key_that_lights_in_time_is_pressed(self):
        axis = axis_for('1502', 'E, switch(2)')
        settle(axis, 3, 0., True, False)
        self.assertEqual(axis.observe(.2, 3, True, False), 'E')

    def test_plain_skill_advances_only_after_dispatch_in_entry_and_nested_branch(self):
        for key in ('E','Q'):
            with self.subTest(key=key):
                axis=ComboAxis(ROSTER,{'1502':f'if_({key}, {key}, switch(2)), switch(1)'},entry=key)
                settle(axis,3,0.)
                self.assertEqual(axis.observe(.2,3,True,True),key)
                axis.rejected()
                self.assertFalse(axis.entry_done)
                self.assertEqual(axis.observe(.3,3,True,True),key)
                axis.sent(.3,key)
                self.assertTrue(axis.entry_done)
                self.assertEqual(axis.observe(.9,3,True,True),'idle')
                # The same skill may not repeat during the same visit.
                self.assertEqual(axis.observe(1.,3,True,True),'2')
                axis=axis_for('1502',f'if_({key}, {key}, switch(2)), switch(1)')
                settle(axis,3,0.)
                self.assertEqual(axis.observe(.2,3,True,True),'idle')
                self.assertEqual(axis.observe(.3,3,True,True),key)
                axis.rejected()
                self.assertEqual(axis.observe(.4,3,True,True),key)
                axis.sent(.4,key)
                self.assertEqual(axis.observe(.5,3,True,True),'2')


class SwitchAnimationTests(unittest.TestCase):
    SCRIPT = 'if_(Q, Q, switch(2)), switch(4)'

    def test_a_wash_out_right_after_a_switch_does_not_skip_the_branch(self):
        # On arrival the icons read dark, which is the animation, not a "no".
        axis = axis_for('1502', self.SCRIPT)
        settle(axis, 1, 0., True, True)
        # Land on slot 3; Q reads dark through the settle window, then returns.
        axis.observe(.2, 3, False, False)
        axis.observe(.3, 3, False, False)
        self.assertEqual(axis.observe(.4, 3, False, False), 'idle',
                         'the wash-out must hold, not skip')
        lit = None
        for tick in range(8):
            now = .5 + tick * .1
            key = axis.observe(now, 3, False, True)
            if key and key != 'idle':
                lit = key
                break
        self.assertEqual(lit, 'Q', 'the branch must survive the wash-out')

    def test_dark_icons_after_the_window_are_a_real_no(self):
        axis = axis_for('1502', self.SCRIPT)
        settle(axis, 1, 0., True, True)
        axis.observe(.2, 3, False, False)
        axis.observe(.3, 3, False, False)
        seen, now = [], .3
        for tick in range(40):
            now += .1
            key = axis.observe(now, 3, False, False)
            if key and key != 'idle':
                seen.append(key)
                break
        # Q is genuinely dark, so the if_ branch is skipped and the step after
        # it runs. Skipping too early would have thrown the Q branch away.
        self.assertEqual(seen, ['4'], 'the fallthrough step runs once the window ends')
        self.assertGreater(now, SWITCH_SETTLE)


class ValidationTests(unittest.TestCase):
    def test_key_and_meter_whitelists(self):
        self.assertEqual(set(COMBO_KEYS),set(SCRIPT_KEYS))
        self.assertEqual(set(SLOT_NAMES),set(READERS))
        for name in SCRIPT_KEYS:
            self.assertIsNone(compile_combo(f'keydown({name}), keyup({name})')[1])
        for bad in ('keydown(F8)','keyup(5)','keydown(ALT)','walk(Shift,2)','E(1,2)',
                    'attack(1,2)','holdE(.1,2)','if_(E,full)','until(E,Q,Q)',
                    'if_(spend(0),switch(1))','if_(slot(10,unknown),E)',
                    'wait('+('9'*350)+')','jump(1)','switch(True)','E\x00','__import__("os")'):
            self.assertTrue(compile_combo(bad)[1],bad)

    def test_named_slot_must_belong_to_current_role_even_when_nested(self):
        p=Policies(None)
        for rid,name in (('1509','ammo'),('1501','lance'),('1505','charge')):
            command=f'if_(Q, if_(slot(30,{name}), switch(2)))'
            self.assertIsNotNone(p.set_script(rid,command))
            self.assertIn(rid,ComboAxis(ROSTER,{rid:command}).errors)
            self.assertIsNotNone(p.set_script(rid,f'until(spend(1,5,{name}), E)'))
        for rid,name in (('1001','ammo'),('1001','charge'),('1509','lance'),('1502','gauge')):
            self.assertIsNone(p.set_script(rid,f'if_(slot(30,{name}), switch(2))'))

    def test_spend_uses_pre_cast_reading_including_unnamed_primary_and_forgets_on_switch(self):
        for condition in ('spend(2)','spend(2,15,gauge)'):
            a=axis_for('1502',f'E, if_({condition},switch(2)), attack')
            settle(a,3,0.)
            a.slot_meter=85
            a.slots={'gauge':85}
            self.assertEqual(a.observe(.2,3,True,True),'E')
            a.sent(.2,'E')
            a.slot_meter=20
            a.slots={'gauge':20}
            self.assertEqual(a.observe(.3,3,False,True),'idle')
            self.assertEqual(a.observe(.4,3,False,True),'2')
            settle(a,2,.5)
            self.assertIsNone(a.pre_cast)

    def test_until_spend_is_bounded_and_observes_drop(self):
        a=axis_for('1502','until(spend(1), E), switch(4)')
        settle(a,3,0.)
        a.slot_meter=70
        self.assertEqual(a.observe(.2,3,True,True),'E')
        a.sent(.2,'E')
        a.slot_meter=45
        self.assertEqual(a.observe(.3,3,False,True),'4')

    def test_manual_holds_never_arm_on_rejection_or_leak_across_script_boundary(self):
        for script,press,release in (('keydown(A)','trial_down:A','trial_up:A'),
                                     ('mousedown','trial_mdown','trial_mup')):
            a=axis_for('1502',script)
            settle(a,3,0.)
            self.assertEqual(a.observe(.2,3,True,True),press)
            a.rejected()
            self.assertFalse(a.held or a.pending_release)
            self.assertEqual(a.observe(.3,3,True,True),press)
            a.sent(.3,press)
            self.assertEqual(a.pending_release,(release,))
            self.assertFalse(a.held)

    def test_missing_meter_cannot_drive_until_loop(self):
        for condition in ('slot(30)','spend(2,15,gauge)','empty'):
            a=axis_for('1502',f'until({condition}, E), switch(4)')
            settle(a,3,0.)
            self.assertEqual(a.observe(.2,3,True,True),'idle')
            self.assertEqual(a.observe(.3,3,True,True),'4')

    def test_timed_holds_advance_only_on_delivery_in_nonfirst_slot(self):
        for script,start,end in (('walk(A,.2)','trial_down:A','trial_up:A'),
                                ('holdE(.2)','trial_down:E','trial_up:E'),
                                ('Q(.2)','trial_down:Q','trial_up:Q'),
                                ('r_click(.2)','trial_rdown','trial_rup'),
                                ('l_hold(.2)','trial_mdown','trial_mup')):
            a=axis_for('1502',script+', switch(4)')
            settle(a,3,0.)
            self.assertEqual(a.observe(.2,3,True,True),start)
            a.rejected()
            self.assertFalse(a.held)
            self.assertEqual(a.observe(.3,3,True,True),start)
            a.sent(.3,start)
            self.assertEqual(a.observe(.4,3,True,True),'idle')
            self.assertEqual(a.observe(.55,3,True,True),end)
            self.assertFalse(a.held)
            self.assertEqual(a.observe(.6,3,True,True),'4')


class BackgroundEdgeTests(unittest.TestCase):
    """No desktop access: all window, physical input and recipient probes are mocks."""
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.win=stack.enter_context(patch('actions.w'))
        self.win.GetClientRect.return_value=(0,0,1280,720)
        self.win.IsWindow.return_value=True
        self.win.IsIconic.return_value=False
        self.win.GetForegroundWindow.return_value=999
        self.owner=stack.enter_context(patch('actions.win32process.GetWindowThreadProcessId',return_value=(2,3)))
        stack.enter_context(patch('actions.is_game',return_value=True))
        stack.enter_context(patch('actions.down',return_value=False))
        stack.enter_context(patch('rotation_driver.down',return_value=False))
        self.send=stack.enter_context(patch('actions.send',side_effect=AssertionError('desktop input')))
        self.holds=ComboHolds()
        self.addCleanup(self.holds.release)
        self.cfg=dict(DEFAULTS,verified_battle=True,auto_combat=True,team_rotation={'roster':True},
                      combo_holds=self.holds,attempt=InputAttempt())
        self.shape=(720,1280,3)

    def dispatch(self,move,fn=background_input,**changes):
        return fn(42,move,Seen('test',move),dict(self.cfg,**changes),lambda:True,self.shape)

    def test_rebound_key_released_only_once_and_only_by_owner(self):
        with patch.dict(VIRTUAL,walk=ord('I')),patch.dict(SCANS,walk=23):
            self.assertTrue(self.dispatch('trial_down:W'))
        self.assertTrue(self.cfg['attempt'].pressed)
        self.assertFalse(self.dispatch('trial_down:W'))
        self.assertTrue(self.dispatch('trial_up:D'))
        self.assertTrue(self.dispatch('trial_up:W'))
        self.holds.release()
        calls=[p.args[:3] for p in self.win.PostMessage.call_args_list]
        self.assertEqual(calls,[(42,wc.WM_KEYDOWN,ord('I')),(42,wc.WM_KEYUP,ord('I'))])
        self.send.assert_not_called()

    def test_guarded_inputs_never_reach_daily_hotel_or_unverified_target(self):
        for cfg in (dict(hotel=True),dict(background=False),dict(combat_background=False),
                    dict(managed_task=True),dict(verified_battle=False),dict(daily_nav=True),
                    dict(team_rotation={'roster':False}),dict(auto_combat=False)):
            self.assertFalse(self.dispatch('trial_down:W',**cfg))
        for bad in ('trial_down:F8','trial_down:X','trial_mdown:X','trial_down','trial_down:'):
            self.assertFalse(self.dispatch(bad))
        self.assertFalse(self.dispatch('trial_down:W',fn=perform))
        self.win.PostMessage.assert_not_called()

    def test_focus_change_releases_without_a_new_frame(self):
        lifted=threading.Event()
        self.win.PostMessage.side_effect=lambda h,msg,*_:lifted.set() if msg==wc.WM_LBUTTONUP else None
        self.assertTrue(self.dispatch('trial_mdown'))
        self.win.GetForegroundWindow.return_value=42
        self.assertTrue(lifted.wait(.6))
        self.assertEqual(self.win.PostMessage.call_count,2)
        self.assertEqual(self.win.PostMessage.call_args_list[0].args[2],wc.MK_LBUTTON)

    def test_short_timer_releases_even_when_capture_freezes(self):
        lifted=threading.Event()
        self.win.PostMessage.side_effect=lambda h,msg,*_:lifted.set() if msg==wc.WM_RBUTTONUP else None
        self.assertTrue(self.dispatch('trial_rdown',combo_seconds=.05))
        self.assertTrue(lifted.wait(.6))
        self.holds.release()
        self.assertEqual(self.win.PostMessage.call_count,2)

    def test_reused_window_number_never_receives_release(self):
        self.assertTrue(self.dispatch('trial_down:W'))
        self.owner.return_value=(2,4)
        self.holds.release()
        self.assertEqual(self.win.PostMessage.call_count,1)

    def test_director_needs_two_identical_four_person_rosters_and_releases_for_defense(self):
        p=Policies(None)
        self.assertIsNone(p.set_script('1502','walk(A,2),switch(1)'))
        cfg=dict(self.cfg,team_rotation=p.plan())
        d=Director(cfg['team_rotation'],Journal(),Mock())
        self.addCleanup(d.reset)
        img=np.zeros(self.shape,np.uint8)
        with patch('rotation_driver.read_team',side_effect=[ROSTER[:3],ROSTER,ROSTER,ROSTER]), \
             patch('rotation_driver.active_slot',return_value=3), \
             patch('rotation_driver.lit_skill',return_value=True):
            self.assertFalse(d.match(img,0.))
            self.assertFalse(d.match(img,.7))
            self.assertTrue(d.match(img,1.))
            now=time.monotonic()
            d.last_seen=now
            d.check_at=now+3
            attack=Mock()
            for _ in range(3):
                d.tick(img,time.monotonic(),None,attack,background_input,42,cfg,lambda:True,self.shape)
            self.assertEqual(self.win.PostMessage.call_count,1)
            self.assertEqual(self.win.PostMessage.call_args.args[1],wc.WM_KEYDOWN)
            d.interrupt(time.monotonic(),defense='guard')
            self.assertEqual(self.win.PostMessage.call_args.args[1],wc.WM_KEYUP)
            self.assertFalse(d.rotation.held)
            d.reset()
            self.assertEqual(self.win.PostMessage.call_count,2)


if __name__ == '__main__':
    unittest.main()
