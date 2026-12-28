"""Exercise saved roster plans through the Director without any game or desktop input."""
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

from combo_axis import ComboAxis
from replay import Journal
from role_policy import Policies
from rotation_driver import Director


ROSTER=('1505','1509','1502','1501')


class RosterDirectorTests(unittest.TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.clock=stack.enter_context(patch('rotation_driver.time')).monotonic
        self.down=stack.enter_context(patch('rotation_driver.down',return_value=False))
        self.team=stack.enter_context(patch('rotation_driver.read_team',return_value=ROSTER))
        self.active=stack.enter_context(patch('rotation_driver.active_slot',return_value=1))
        self.icons=stack.enter_context(patch('rotation_driver.lit_skill',return_value=True))
        stack.enter_context(patch('rotation_driver.gauge',return_value=None))
        stack.enter_context(patch.object(ComboAxis,'sample_resource'))
        self.frame=np.zeros((720,1280,3),np.uint8)
        self.attack=Mock()
        self.send=Mock(return_value=True)
        self.valid=Mock(return_value=True)

    def start(self,script='Q, switch(2)',plan=None):
        if plan is None:
            p=Policies(None)
            self.assertIsNone(p.set_script(ROSTER[0],script))
            plan=p.plan()
        self.d=Director(plan,Journal(),Mock())
        self.d.background=True
        self.addCleanup(self.d.reset)
        for t in (10.,10.25,10.35):self.tick(t)
        self.assertEqual(self.d.rotation.slot,1)
        self.send.assert_not_called()

    def tick(self,t,age=0.,move=''):
        self.clock.return_value=t+age
        return self.d.control(self.frame,t,None,self.attack,self.send,42,
                              dict(guard=True,dodge=True,auto_combat=True,team_rotation=self.d.plan),
                              self.valid,self.frame.shape,Mock(pending=False),move)

    def keys(self):
        return [c.args[1] for c in self.send.call_args_list]

    def test_saved_axis_drives_all_four_slots_in_background(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Policies(Path(folder))
            self.assertIsNone(p.create('四人循环'))
            p.set_opener(3)
            for i,rid in enumerate(ROSTER):
                self.assertIsNone(p.set_script(rid,f'{"EQ"[i%2]}, switch({(i+1)%4+1})'))
            self.assertTrue(p.save())
            self.assertIsNone(p.create('另一套'))
            p.set_opener(4)
            self.assertTrue(p.save())
            self.assertIsNone(p.select('四人循环'))
            self.start(plan=Policies(Path(folder)).plan())
            self.assertEqual(self.d.plan['axis'],'四人循环')
            self.assertIsNone(p.select('另一套'))
            self.assertEqual(Policies(Path(folder)).plan()['opener'],4)
            for i in range(70):
                self.tick(10.45+i*.1)
                if self.keys() and self.keys()[-1][-1].isdigit():
                    self.active.return_value=int(self.keys()[-1][-1])
                if self.d.rotation.switches==5:break
            self.assertEqual(self.keys(),['trial_'+key for key in '3E4Q1E2Q3'])
            self.assertEqual(self.d.rotation.switches,5)
            self.assertTrue(self.d.rotation.entry_done)

    def test_worker_starts_saved_axis_after_guard_and_uses_only_background_dispatch(self):
        from actions import DEFAULTS
        from tests.test_defense import hud
        from worker import Worker
        with tempfile.TemporaryDirectory() as folder:
            p=Policies(Path(folder))
            self.assertIsNone(p.create('先手技能'))
            self.assertIsNone(p.set_script(ROSTER[0],'E, switch(2)'))
            self.assertTrue(p.save())
            self.assertIsNone(p.create('先手切人'))
            p.set_opener(4)
            self.assertTrue(p.save())
            self.assertIsNone(p.select('先手技能'))
            plan=Policies(Path(folder)).plan()
        worker=Worker()
        worker.configure(dict(DEFAULTS,auto_combat=True,assume_combat=True,team_rotation=plan,
                              background=True,combat_background=True),True)
        def wait(_):
            self.clock.return_value=clock.return_value=10.+capture.call_count*.1
            return capture.call_count>=16
        with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=42),
              patch('worker.read_only',return_value=False),patch('worker.CLOCK') as clock,
              patch('worker.perform',side_effect=AssertionError('foreground input')) as fg,
              patch('worker.background_input',self.send),patch.object(worker.attack,'update'),
              patch.object(worker.attack,'release'),patch.object(worker.exit,'wait',side_effect=wait)):
            win.GetForegroundWindow.return_value=999
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            capture=cam.return_value.grab
            capture.side_effect=[hud()]*4+[hud('guard','guard')]+[hud()]*11
            worker.loop()
        fg.assert_not_called()
        self.assertEqual(self.keys(),['guard','trial_E','trial_2'])

    def test_rejected_before_down_rechecks_same_skill_then_switches(self):
        self.start()
        self.send.return_value=False
        self.tick(10.45)
        self.assertIsNone(self.d.feedback)
        self.assertEqual(self.d.rotation.step,0)
        self.send.return_value=True
        self.tick(10.5)
        self.tick(10.75)
        self.tick(10.85)
        self.assertEqual(self.keys(),['trial_Q','trial_Q','trial_2'])

    def test_uncertain_after_down_does_not_replay_skill(self):
        self.start()
        def uncertain(h,key,seen,cfg,valid,shape):
            cfg['attempt'].pressed=True
            return False
        self.send.side_effect=uncertain
        self.tick(10.45)
        self.send.side_effect=None
        self.tick(10.75)
        self.assertEqual(self.keys(),['trial_Q','trial_2'])

    def test_uncertain_single_skill_needs_two_dark_frames_even_after_feedback_timeout(self):
        self.start(script='Q')
        def uncertain(h,key,seen,cfg,valid,shape):
            cfg['attempt'].pressed=True
            return False
        self.send.side_effect=uncertain
        self.tick(10.45)
        self.send.side_effect=None
        for t in (11.2,11.9,12.6):self.tick(t)
        self.icons.return_value=False
        self.tick(12.7)
        self.active.return_value=None
        self.tick(12.8)
        self.active.return_value=1
        self.tick(12.9)
        self.tick(13.)
        self.icons.return_value=True
        self.tick(13.1)
        self.assertEqual(self.keys(),['trial_Q'])
        self.icons.return_value=False
        self.tick(13.2)
        self.tick(13.3)
        self.icons.return_value=True
        self.tick(13.4)
        self.assertEqual(self.keys(),['trial_Q','trial_Q'])

    def test_exception_after_press_does_not_repeat_a_skill(self):
        self.start()
        def changed(h,key,seen,cfg,valid,shape):
            cfg['attempt'].pressed=True
            raise RuntimeError('focus changed during key-up')
        self.send.side_effect=changed
        with self.assertRaisesRegex(RuntimeError,'focus changed'):self.tick(10.45)
        self.send.side_effect=None
        self.tick(10.75)
        self.assertEqual(self.keys(),['trial_Q','trial_2'])

    def test_switch_never_exceeds_two_retries_and_late_handoff_recovers(self):
        self.start(script='switch(2)')
        for t in (10.45,11.,12.2,13.,14.,15.,16.,17.,18.):
            self.tick(t)
        self.assertEqual(self.keys(),['trial_2']*3)
        self.assertTrue(self.d.rotation.fallback)
        self.active.return_value=2
        for t in (18.1,18.2,18.3,18.7):self.tick(t)
        self.assertEqual(self.d.rotation.slot,2)
        self.assertFalse(self.d.rotation.fallback)
        self.assertEqual(self.keys(),['trial_2']*3)

    def test_manual_key_does_not_consume_script_step(self):
        self.start()
        self.down.return_value=True
        self.tick(10.45)
        self.send.assert_not_called()
        self.down.return_value=False
        self.tick(10.55)
        self.tick(10.95)
        self.assertEqual(self.keys(),['trial_Q'])

    def test_stale_frame_must_not_arm_a_switch_or_skip_a_step(self):
        self.start(script='switch(2)')
        self.tick(10.45,age=.2)
        self.send.assert_not_called()
        self.assertIsNone(self.d.rotation.target)
        self.tick(10.9)
        self.tick(11.1)
        self.assertEqual(self.keys(),['trial_2'])

    def test_cached_roster_cannot_authorize_cast_after_reordering(self):
        self.start()
        self.team.return_value=ROSTER[::-1]
        self.tick(10.45)
        self.send.assert_not_called()
        self.assertIsNone(self.d.rotation)
        self.tick(10.8)
        self.tick(10.9)
        self.tick(11.)
        self.assertEqual(self.d.roster,ROSTER[::-1])
        self.send.assert_not_called()

    def test_a_single_old_roster_cannot_complete_the_initial_pair(self):
        d=Director(Policies(None).plan(),Journal(),Mock())
        self.addCleanup(d.reset)
        self.assertFalse(d.match(self.frame,1.))
        self.assertFalse(d.match(self.frame,8.))
        self.assertIsNone(d.rotation)
        self.assertTrue(d.match(self.frame,8.25))

    def test_brief_portrait_loss_after_entry_keeps_the_step_and_never_replays_q(self):
        p=Policies(None)
        self.assertIsNone(p.set_entry('Q'))
        self.assertIsNone(p.set_script(ROSTER[0],'switch(2)'))
        self.start(plan=p.plan())
        before=self.d.rotation
        self.tick(10.45)
        self.team.return_value=None
        for stamp in (10.55,11.,12.,13.,14.,15.):self.tick(stamp)
        self.assertEqual(self.keys(),['trial_Q'])
        self.team.return_value=ROSTER
        self.tick(15.3)
        self.tick(15.4)
        self.assertIs(self.d.rotation,before)
        self.assertEqual(self.keys(),['trial_Q','trial_2'])

    def test_prolonged_portrait_loss_expires_the_step_and_requires_a_new_pair(self):
        self.start()
        self.team.return_value=None
        for stamp in (10.45,11.,12.,13.,14.,15.,15.6):self.tick(stamp)
        self.assertIsNone(self.d.rotation)
        self.send.assert_not_called()
        self.team.return_value=ROSTER
        self.tick(16.)
        self.assertIsNone(self.d.rotation)
        self.tick(16.25)
        self.assertEqual(self.d.roster,ROSTER)
        self.send.assert_not_called()

    def test_unreadable_portrait_cannot_authorize_switch_or_hold(self):
        for script,expected in [('switch(2)','trial_2'),('holdE(.2)','trial_down:E')]:
            with self.subTest(script=script):
                self.send.reset_mock()
                self.team.return_value=ROSTER
                self.start(script=script)
                self.team.return_value=None
                self.tick(10.45)
                self.send.assert_not_called()
                self.team.return_value=ROSTER
                for i in range(10):
                    self.tick(10.55+i*.1)
                    if self.keys():break
                self.assertEqual(self.keys(),[expected])

    def test_guard_and_dodge_preempt_the_next_step(self):
        self.start()
        self.assertFalse(self.tick(10.45,move='guard'))
        self.assertFalse(self.tick(10.55,move='dodge'))
        self.send.assert_not_called()
        self.tick(10.7)
        self.tick(11.05)
        self.assertEqual(self.keys(),['trial_Q'])
