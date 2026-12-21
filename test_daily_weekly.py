"""Weekly quota OCR, safe handoff and shared allowance, without a game."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch

import numpy as np

import daily_vision as dv
from daily import Ledger, Route, clock
from training_goals import TrainingGoals


class WeeklyQuota(TestCase):
    def test_requires_complete_label_and_unambiguous_remaining_count(self):
        reader=Mock()
        for n in range(4):
            reader.words.return_value=[(f'本周可收取奖励次数：{n}/3',100,79)]
            self.assertEqual(dv.weekly_remaining(reader,None),n)
        reader.words.return_value=[('2／3',167,79),('本周可收取奖励次数：',87,79)]
        self.assertEqual(dv.weekly_remaining(reader,None),2)
        for line in ['1/3','本周已领取奖励次数：2/3','本周可收取奖励次数：03',
                     '本周可收取奖励次数：4/3','本周可收取奖励次数：0/5']:
            reader.words.return_value=[(line,100,79)]
            self.assertIsNone(dv.weekly_remaining(reader,None))
        reader.words.return_value=[('本周可收取奖励次数：1/3',100,79),('0/3',167,79)]
        self.assertIsNone(dv.weekly_remaining(reader,None))

    def route(self,plan):
        r=Route.__new__(Route)
        r.plan=plan
        r.book=Ledger(plan)
        r.at_detail=True
        r.reader=Mock()
        r.epoch=0
        r.shape=None
        r.stamp=clock()
        for name in ('frame','valid','wait','click','leave_detail','weekly_party','note'):
            setattr(r,name,Mock())
        self.enterContext(patch('daily.dv.detail',return_value=(plan.name,2,60,180)))
        return r

    def test_count_participates_in_stable_key_and_caps_receipts(self):
        r=self.route(dv.Plan(group='重案回顾',name='永恒与瞬息',budget=180))
        with patch('daily.dv.weekly_remaining',side_effect=[3,2,None,1,1]):
            r.enter()
        self.assertEqual(r.frame.call_count,5)
        r.click.assert_called_once_with(1110,660)
        self.assertEqual(r.book.left,60)
        r.book.reserve(dv.Bill(180,60,1,1))
        self.assertFalse(r.book.settle((60,1)))
        self.assertEqual(r.book.weekly_remaining,0)
        r.book.check_weekly(3)
        self.assertEqual(r.book.left,0)

    def test_unreadable_count_never_sends_entry(self):
        r=self.route(dv.Plan(group='重案回顾',name='告别与焚毁',budget=120))
        with (patch('daily.dv.weekly_remaining',return_value=None),
              patch('daily.clock',side_effect=range(20)),
              self.assertRaisesRegex(RuntimeError,'本周可收取奖励次数')):
            r.enter()
        r.click.assert_not_called()

    def test_explicit_boss_can_attempt_once_without_claim(self):
        r=self.route(dv.Plan(group='重案回顾',name='告别与焚毁',budget=120))
        with patch('daily.dv.weekly_remaining',return_value=0):r.enter()
        r.click.assert_called_once_with(1110,660)
        self.assertTrue(r.book.weekly_trial)
        self.assertEqual(r.book.left,0)

    def batch(self,remaining):
        folder=Path(self.enterContext(TemporaryDirectory()))
        g=TrainingGoals(None,folder)
        g.enabled=True
        g.add_goal('告别与焚毁',target=3,remaining=remaining)
        g.add_goal('永恒与瞬息',target=3)
        g.add_goal('实战锻炼',target=2,remaining=3)
        return g

    def test_zero_skips_both_bosses_and_preserves_regular_training(self):
        g=self.batch(3)
        r=self.route(g.apply(dv.Plan(budget=210)))
        with patch('daily.dv.weekly_remaining',return_value=0):
            self.assertFalse(r.enter())
        r.click.assert_not_called()
        r.leave_detail.assert_called_once()
        self.assertTrue(r.book.advance())
        self.assertEqual((r.book.plan.name,r.book.left),('实战锻炼',60))
        g.finish(0,progress=r.book.training)
        self.assertEqual([goal.remaining for goal in TrainingGoals(None,g.folder).goals],[0,0,3])

    def test_live_count_reduces_only_and_settlement_deducts_once(self):
        g=self.batch(3)
        r=self.route(g.apply(dv.Plan(budget=210)))
        with patch('daily.dv.weekly_remaining',return_value=2):r.enter()
        self.assertEqual(r.book.left,120)
        r.book.reserve(dv.Bill(180,60,1,1))
        r.book.settle((60,1))
        r.book.check_weekly(3)
        g.finish(60,progress=r.book.training)
        self.assertEqual([goal.remaining for goal in g.goals],[1,1,3])


class WeeklyProbe(TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt=QApplication.instance() or QApplication([])

    def test_button_refreshes_zero_after_weekly_reset_without_releasing_review(self):
        worker=SimpleNamespace(preparing=False,live=False,probe=False)
        folder=Path(self.enterContext(TemporaryDirectory()))
        g=TrainingGoals(SimpleNamespace(worker=worker),folder)
        g.add_goal('永恒与瞬息')
        g.add_goal('告别与焚毁')
        g.page
        g.needs_recheck=True
        g._scan_weekly()
        self.assertEqual(worker.probe,'weekly_quota')
        g.preview_weekly(('永恒与瞬息',2,3))
        g.preview_weekly(None)
        g.preview_weekly(('实战锻炼',2,0))
        saved=TrainingGoals(None,folder)
        self.assertTrue(saved.needs_recheck)
        self.assertEqual([goal.remaining for goal in saved.goals],[3,3])
        self.assertFalse(saved.enabled)

    def test_probe_needs_two_matching_frames_and_never_sends_input(self):
        from worker import Worker
        first=('永恒与瞬息',2,0)
        for second,expected in [(first,first),(('告别与焚毁',2,0),None),(('永恒与瞬息',2,1),None)]:
            worker=Worker()
            worker.probe='weekly_quota'
            results=[]
            worker.weekly_quota.connect(results.append)
            waits=iter(range(8))
            with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
                  patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
                  patch('worker.read_only',return_value=True),patch('worker.perform') as send,
                  patch('daily_vision.weekly_snapshot',side_effect=[first,second]),
                  patch.object(worker.exit,'wait',side_effect=lambda _:bool(results) or next(waits,8)>=7)):
                win.IsIconic.return_value=False
                cam.return_value.grab.return_value=np.zeros((720,1280,3),np.uint8)
                worker.loop()
            self.assertEqual(results,[expected])
            send.assert_not_called()
