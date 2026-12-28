"""Offline pause checks. No window, timer or key input leaves the test."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

import patrol
from quest import Objective, Quest
from resilience import PauseBackoff


class PatrolPause(unittest.TestCase):
    def setUp(self):
        self.job=patrol._Job('play')
        self.job.mark_frame(100.)
        self.clock=1.
        self.p=SimpleNamespace(_release_all=Mock(return_value=True),_notify=Mock(),_target_ok=Mock(return_value=True))
        self.pauses=PauseBackoff()
        self.down=self.enterContext(patch('patrol.down',return_value=False))
        self.win=self.enterContext(patch('patrol.w'))
        self.win.GetForegroundWindow.return_value=11
        self.enterContext(patch('patrol.time.monotonic',side_effect=lambda:self.clock))
        self.bg=True

    def wait(self):
        def check():
            patrol.Patrol._play_ok(self.p,self.job,11,41,(1280,720),self.bg)
        patrol.Patrol._pause_playback(self.p,self.job,check,self.pauses,'定位点','复核画面')

    def test_wait_releases_before_delay_and_stays_interruptible(self):
        def tick(delta):
            self.p._release_all.assert_called()
            self.clock+=delta
            return False
        self.job.stop.wait=tick
        for expected in (4,9,17,25,33):
            self.wait()
            self.assertAlmostEqual(self.clock,expected)
        self.assertEqual(self.p._release_all.call_count,5)
        self.assertEqual(self.p._notify.call_count,3)
        self.assertIn('每 8 秒',self.p._notify.call_args.args[0])

    def test_landmark_gap_disarms_movement_but_keeps_read_only_window_checks(self):
        self.job.landmark_play=True
        self.job.frame_gap.set()
        def check(read_only=False):
            patrol.Patrol._play_ok(self.p,self.job,11,41,(1280,720),True,read_only=read_only)
        with self.assertRaises(patrol._FrameGap):check()
        self.p._release_all.assert_called_once()
        self.clock=102.
        check(True)
        self.job.fail('检测到战斗')
        with self.assertRaisesRegex(patrol._Stop,'战斗'):check(True)

    def test_release_failure_never_starts_wait(self):
        self.p._release_all.return_value=False
        with self.assertRaisesRegex(patrol._Stop,'无法松开'):
            self.wait()
        self.p._notify.assert_not_called()

    def test_stop_focus_combat_and_modifiers_survive_pause(self):
        def change(reason):
            def tick(delta):
                self.clock+=delta
                if reason=='F8':self.down.side_effect=lambda key:key==patrol.wc.VK_F8
                if reason=='组合键':self.down.side_effect=lambda key:key==patrol.wc.VK_CONTROL
                if reason=='前台焦点':self.win.GetForegroundWindow.return_value=22
                if reason=='战斗':self.job.fail('检测到战斗')
                if reason=='窗口':self.p._target_ok.return_value=False
                if reason=='超时':self.clock=102.
                if reason=='已停止':self.job.stop.set()
                return self.job.stop.is_set()
            return tick
        for reason in ('F8','组合键','前台焦点','战斗','窗口','超时','已停止'):
            with self.subTest(reason=reason):
                self.clock=1.
                self.down.side_effect=None
                self.win.GetForegroundWindow.return_value=11
                self.p._target_ok.return_value=True
                self.bg=reason not in ('组合键','前台焦点')
                self.job=patrol._Job('play')
                self.job.mark_frame(100.)
                self.job.stop.wait=change(reason)
                with self.assertRaisesRegex(patrol._Stop,reason):
                    self.wait()


class QuestPause(unittest.TestCase):
    def setUp(self):
        self.q=Quest()
        self.img=np.zeros((720,1280,3),np.uint8)
        self.reader=Mock()

    def nav(self,t,distance=25,x=640):
        obj=Objective('采集任务','前往码头',distance)
        return self.q.navigation(obj,(x,280) if x else (),True,t)

    def stall(self,x=640,count=5):
        for i in range(count):
            self.q.record(self.nav(i,x=x),i)
        self.assertIn('3 秒',self.nav(count,x=x).label)
        self.assertTrue(self.q.locked)

    def test_walk_requires_fresh_improvement_not_a_new_timer(self):
        self.stall()
        self.assertFalse(self.nav(7.99,23).action)
        self.assertIn('5 秒',self.nav(8).label)
        self.assertFalse(self.nav(12.99,23).action)
        self.assertIn('8 秒',self.nav(13,31).label)
        self.assertFalse(self.nav(21,23,x=None).action)
        first=self.nav(21.1,23)
        self.assertIsNone(self.q.choose(first,21.1))
        second=self.nav(21.3,23)
        self.assertEqual(self.q.choose(second,21.3),'walk')
        self.q.record(second,21.3)
        self.assertEqual((self.q.stuck,self.q.best,self.q.locked),(1,23,False))

    def test_transient_distance_or_changed_direction_cannot_unlock(self):
        self.stall()
        self.assertIsNone(self.q.choose(self.nav(8,24),8))
        self.assertIsNone(self.q.choose(self.nav(8,24),8))
        self.assertIsNone(self.q.choose(self.nav(8.1,14),8.1))
        self.assertIsNone(self.q.choose(self.nav(8.2,25),8.2))
        self.assertTrue(self.q.locked)
        self.assertFalse(self.nav(13.2,25,1100).action)
        self.assertTrue(self.q.locked)

    def test_turn_only_resumes_with_remaining_walk_budget(self):
        for i in range(4):self.q.record(self.nav(i),i)
        for i in range(4,12):self.q.record(self.nav(i,x=1100),i)
        self.assertFalse(self.nav(12,x=1100).action)
        self.assertIsNone(self.q.choose(self.nav(15),15))
        decision=self.nav(15.2)
        self.assertEqual(self.q.choose(decision,15.2),'walk')
        self.q.record(decision,15.2)
        self.assertEqual(self.q.stuck,5)
        self.assertFalse(self.nav(16).action)

    def test_turn_response_or_new_objective_needs_new_frame_pair(self):
        self.stall(x=1100,count=8)
        self.assertFalse(self.nav(10.9).action)
        self.assertIsNone(self.q.choose(self.nav(11),11))
        self.assertEqual(self.q.choose(self.nav(11.1),11.1),'walk')
        self.q.interrupt()
        self.assertFalse(self.nav(11.3).action)
        new=Objective('新任务','追上离开的马车',32)
        self.assertFalse(self.q.navigation(new,(430,210),True,12).action)
        self.assertIsNone(self.q.choose(self.q.navigation(new,(430,210),True,17),17))
        self.assertEqual(self.q.choose(self.q.navigation(new,(430,210),True,17.2),17.2),'left')

    def test_scan_risk_gate_survives_a_stall(self):
        self.stall()
        with (patch('quest.score',return_value=.9),patch('quest.marker',return_value=(640,300)),
              patch('quest.read_quest',return_value=Objective('购买任务','前往购买',15))):
            seen=self.q.scan(self.img,self.reader,{'navigate':True},8,True)
        self.assertFalse(seen.action)
        self.assertIn('手动处理',seen.label)

    def combat(self,t,count):
        self.reader.words.return_value=[('击败敌人'+count,70,192)]
        with patch('quest.score',return_value=.9):
            return self.q.combat(self.img,self.reader,t)

    def test_combat_waits_for_verified_count_and_live_enemy(self):
        self.assertFalse(self.combat(1,'1/4').action)
        self.assertEqual(self.combat(1.1,'1/4').action,'attack')
        self.assertIn('3 秒',self.combat(17,'1/4').label)
        self.assertFalse(self.combat(19.9,'2/4').action)
        self.assertIn('5 秒',self.combat(20,'0/4').label)
        self.assertIn('8 秒',self.combat(25,'2/5').label)
        self.assertFalse(self.combat(33,'2/4').action)
        self.assertFalse(self.combat(33.1,'2/4').action)
        self.assertFalse(self.combat(33.7,'2/4').action)
        self.assertEqual(self.combat(33.8,'2/4').action,'attack')
        with patch('quest.score',return_value=.1):
            self.assertIsNone(self.q.combat(self.img,self.reader,34))
        self.assertIsNone(self.combat(35,'4/4'))
