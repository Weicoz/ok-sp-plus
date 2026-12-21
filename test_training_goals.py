"""Training goal planning, persistence and manual inventory confirmation."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from daily_vision import Plan
from training_goals import TrainingGoal, TrainingGoals, FILE


class TrainingGoalsPlan(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name)
        self.goals=TrainingGoals(None,self.folder)

    def test_default_disabled_returns_replace_without_changing_switches(self):
        self.assertFalse(self.goals.enabled)
        self.assertEqual(self.goals.path,self.folder/FILE)
        plan=Plan(launch=True,rewards=True,estate=True,coffee=False,group='日常筹备',
                  name='实战锻炼',tier=3,budget=210,double=False)
        result=self.goals.apply(plan)
        self.assertIsNot(result,plan)
        self.assertEqual(result,plan)
        self.assertFalse((self.folder/FILE).exists())

    def test_gap_selects_dungeon_and_lowers_budget(self):
        self.goals.enabled=True
        self.goals.add_goal('行装整顿','狼王的狩猎',target=50,actual=20,drop=10,remaining=5)
        plan=Plan(launch=True,rewards=True,estate=True,coffee=False,group='日常筹备',
                  name='实战锻炼',tier=3,budget=210,double=False)
        result=self.goals.apply(plan)
        self.assertEqual((result.group,result.name,result.budget),('行装整顿','狼王的狩猎',90))
        self.assertEqual((result.launch,result.rewards,result.estate,result.coffee,
                          result.tier,result.double),
                         (True,True,True,False,3,False))

    def test_budget_and_weekly_attempts_cap_planned_runs(self):
        self.goals.enabled=True
        self.goals.add_goal('日常筹备','实战锻炼',target=100,actual=0,drop=10,remaining=5)
        capped=self.goals.apply(Plan(budget=60))
        self.assertEqual(capped.budget,60)
        self.assertEqual((capped.group,capped.name),('日常筹备','实战锻炼'))
        self.goals.update_goal(0,remaining=2)
        limited=self.goals.apply(Plan(budget=210))
        self.assertEqual(limited.budget,210)
        weekly=TrainingGoals(None,self.folder/"weekly")
        weekly.enabled=True
        weekly.add_goal('重案回顾','永恒与瞬息',target=15,actual=0,drop=5,remaining=3)
        result=weekly.apply(Plan(group='重案回顾',name='告别与焚毁',budget=180))
        self.assertEqual((result.group,result.name,result.budget),
                         ('重案回顾','永恒与瞬息',180))

    def weekly_pair(self):
        self.goals.enabled=True
        self.goals.add_goal('永恒与瞬息',target=5,remaining=3)
        self.goals.add_goal('告别与焚毁',target=8)

    def test_both_bosses_share_claims_including_disabled_goal_on_reload(self):
        self.weekly_pair()
        self.goals.update_goal(1,enabled=False)
        self.goals.add_goal('实战锻炼',target=30,remaining=6)
        self.assertEqual(self.goals.apply(Plan(budget=210)).budget,180)
        self.goals.finish(120)
        saved=TrainingGoals(None,self.folder)
        self.assertEqual([g.remaining for g in saved.goals],[1,1,6])
        self.assertIn('永恒与瞬息',saved.summary())
        saved.update_goal(0,actual=5)
        saved.update_goal(1,enabled=True)
        self.assertEqual(saved.apply(Plan(budget=210)).budget,0)
        saved.confirm_inventory()
        second=saved.apply(Plan(budget=210))
        self.assertEqual((second.name,second.budget),('告别与焚毁',60))
        saved.finish(60)
        saved.confirm_inventory()
        self.assertEqual(saved.apply(Plan(budget=210)).name,'实战锻炼')

    def test_old_weekly_values_take_lower_count_and_never_exceed_three(self):
        self.weekly_pair()
        data=json.loads(self.goals.path.read_text(encoding='utf8'))
        data['goals'][0]['remaining']=7
        data['goals'][1]['remaining']=1
        self.goals.path.write_text(json.dumps(data),encoding='utf8')
        self.goals.load()
        self.assertEqual([g.remaining for g in self.goals.goals],[1,1])
        self.goals.update_goal(1,remaining=99)
        self.assertEqual([g.remaining for g in self.goals.goals],[3,3])
        self.goals.update_goal(0,remaining=0)
        self.goals.add_goal('永恒与瞬息',target=1,remaining=3)
        self.assertEqual(self.goals.apply(Plan(budget=210)).budget,0)

    def test_no_claim_vs_confirmed_weekly_cap(self):
        self.weekly_pair()
        self.goals.apply(Plan(budget=60))
        self.goals.finish(0)
        self.assertFalse(TrainingGoals(None,self.folder).needs_recheck)
        self.assertEqual([g.remaining for g in self.goals.goals],[3,3])
        self.goals.apply(Plan(budget=60))
        self.goals.finish(0,weekly_trial=True)
        saved=TrainingGoals(None,self.folder)
        self.assertEqual([g.remaining for g in saved.goals],[0,0])
        self.assertFalse(saved.needs_recheck)
        self.assertEqual(saved.apply(Plan(budget=210)).budget,0)

    def test_pending_amount_and_interrupted_run_require_review(self):
        self.weekly_pair()
        self.goals.apply(Plan(budget=180))
        interrupted=TrainingGoals(None,self.folder)
        self.assertEqual(interrupted.apply(Plan(budget=180)).budget,0)
        self.assertIn('账单未核实',interrupted.summary())
        self.goals.finish(60,pending=120)
        saved=TrainingGoals(None,self.folder)
        self.assertEqual([g.remaining for g in saved.goals],[2,2])
        saved._set_enabled(False)
        self.assertEqual(saved.apply(Plan(budget=180)).budget,0)
        self.assertIn('120 点待核对',saved.summary())
        self.assertIn('已确认消耗 60 点',saved.summary())
        saved.confirm_inventory()
        self.assertFalse(TrainingGoals(None,self.folder).needs_recheck)
        self.assertEqual(saved.apply(Plan(budget=180)).budget,180)

    def test_bad_bill_blocks_every_goal_until_review(self):
        self.weekly_pair()
        self.goals.apply(Plan(budget=60))
        with self.assertRaises(ValueError):self.goals.finish(120)
        self.assertEqual([g.remaining for g in self.goals.goals],[3,3])
        self.assertEqual(self.goals.apply(Plan(budget=180)).budget,0)
        self.assertTrue(TrainingGoals(None,self.folder).needs_recheck)
        self.goals.confirm_inventory()
        self.assertFalse(self.goals.needs_recheck)

    def test_unwritable_review_marker_prevents_payment_and_unblocking(self):
        self.weekly_pair()
        with patch('training_goals.atomic_write_text',side_effect=OSError):
            with self.assertRaisesRegex(ValueError,'无法保存'):
                self.goals.apply(Plan(budget=60))
        self.goals.apply(Plan(budget=60))
        with patch('training_goals.atomic_write_text',side_effect=OSError):
            with self.assertRaises(OSError):self.goals.finish(60)
            self.goals.confirm_inventory()
        self.assertTrue(self.goals.needs_recheck)
        self.assertTrue(TrainingGoals(None,self.folder).needs_recheck)

    def test_sufficient_materials_or_exhausted_attempts_skip_training(self):
        self.goals.enabled=True
        self.goals.add_goal('日常筹备','实战锻炼',target=50,actual=50,drop=10,remaining=5)
        plan=Plan(launch=True,rewards=False,estate=False,group='潜质探索',
                  name='燃烧实验',budget=210)
        result=self.goals.apply(plan)
        self.assertEqual(result.budget,0)
        self.assertEqual((result.group,result.name),(plan.group,plan.name))
        self.assertTrue((result.launch,result.rewards,result.estate)==(True,False,False))
        self.goals.update_goal(0,actual=0,remaining=0)
        self.assertEqual(self.goals.apply(plan).budget,150)
        self.assertIn('预计 5 份',self.goals.summary())

    def test_advances_to_next_goal_when_first_is_done_or_exhausted(self):
        self.goals.enabled=True
        self.goals.add_goal('日常筹备','实战锻炼',target=10,actual=10,drop=1,remaining=3)
        self.goals.add_goal('日常筹备','动机分析',target=10,actual=0,drop=5,remaining=0)
        self.goals.add_goal('潜质探索','燃烧实验',target=30,actual=0,drop=10,remaining=4)
        result=self.goals.apply(Plan(budget=210))
        self.assertEqual((result.group,result.name,result.budget),
                         ('日常筹备','动机分析',60))
        self.goals.update_goal(2,enabled=False)
        self.assertEqual(self.goals.apply(Plan(budget=210)).budget,60)

    def test_disabled_goal_is_ignored(self):
        self.goals.enabled=True
        self.goals.add_goal('日常筹备','实战锻炼',target=30,actual=0,drop=10,
                            remaining=3,enabled=False)
        self.assertEqual(self.goals.apply(Plan(budget=210)).budget,0)

    def test_finish_only_deducts_confirmed_spend_and_requires_recheck(self):
        self.goals.enabled=True
        self.goals.add_goal('日常筹备','实战锻炼',target=100,actual=0,drop=10,remaining=3)
        first=self.goals.apply(Plan(budget=90))
        self.assertEqual(first.budget,90)
        self.goals.finish(60)
        self.assertEqual(self.goals.goals[0].remaining,3)
        self.assertEqual(self.goals.goals[0].actual,0)
        self.assertEqual(self.goals.last_spent,60)
        self.assertTrue(self.goals.needs_recheck)
        blocked=self.goals.apply(Plan(budget=210))
        self.assertEqual(blocked.budget,0)
        self.assertIn('再次核对',self.goals.summary())
        with self.assertRaises(RuntimeError):
            self.goals.finish(30)
        self.assertEqual(self.goals.goals[0].remaining,3)
        self.goals.confirm_inventory()
        self.assertFalse(self.goals.needs_recheck)
        self.goals.update_goal(0,actual=90)
        resumed=self.goals.apply(Plan(budget=210))
        self.assertEqual(resumed.budget,30)

    def test_zero_or_invalid_spend_changes_nothing(self):
        self.goals.enabled=True
        self.goals.add_goal('日常筹备','实战锻炼',target=30,actual=0,drop=10,remaining=3)
        self.goals.apply(Plan(budget=90))
        self.goals.finish(0)
        self.assertEqual(self.goals.goals[0].remaining,3)
        self.assertFalse(self.goals.needs_recheck)
        for bad in (-30,45,True):
            with self.assertRaises(ValueError):
                self.goals.finish(bad)
        self.assertEqual(self.goals.goals[0].remaining,3)
        self.assertFalse(self.goals.needs_recheck)
        fresh=TrainingGoals(None,self.folder)
        with self.assertRaises(RuntimeError):
            fresh.finish(30)

    def test_validation_rejects_unknown_dungeon_and_bad_values(self):
        for kwargs in (dict(group='未知',name='实战锻炼'),
                       dict(group='日常筹备',name='燃烧实验'),
                       dict(group='日常筹备',name='实战锻炼',target=-1),
                       dict(group='日常筹备',name='实战锻炼',drop=0),
                       dict(group='日常筹备',name='实战锻炼',remaining=-1),
                       dict(group='日常筹备',name='实战锻炼',target=True)):
            with self.assertRaises(ValueError):
                TrainingGoal(**kwargs)

    def test_persists_goals_and_recheck_state_inside_folder(self):
        self.goals.enabled=True
        self.goals.add_goal('日常筹备','资金筹集',target=500,actual=120,drop=25,remaining=4)
        self.goals.finish(self.goals.apply(Plan(budget=120)).budget)
        saved=json.loads((self.folder/FILE).read_text(encoding='utf8'))
        self.assertTrue(saved['enabled'])
        self.assertTrue(saved['needs_recheck'])
        reloaded=TrainingGoals(None,self.folder)
        self.assertTrue(reloaded.enabled)
        self.assertTrue(reloaded.needs_recheck)
        self.assertEqual(reloaded.last_spent,120)
        self.assertEqual(reloaded.goals[0].target,500)
        self.assertEqual(reloaded.goals[0].remaining,4)
        self.assertEqual(reloaded.apply(Plan(budget=210)).budget,0)
        reloaded.confirm_inventory()
        self.assertFalse(TrainingGoals(None,self.folder).needs_recheck)

    def test_corrupt_or_missing_file_falls_back_to_disabled_defaults(self):
        fresh=TrainingGoals(None,self.folder/Path('new'))
        self.assertFalse(fresh.enabled)
        self.assertEqual(fresh.goals,[])
        self.assertFalse(fresh.needs_recheck)
        self.folder.mkdir(parents=True,exist_ok=True)
        (self.folder/FILE).write_text('{broken',encoding='utf8')
        broken=TrainingGoals(None,self.folder)
        self.assertFalse(broken.enabled)
        self.assertEqual(broken.goals,[])
        (self.folder/FILE).write_text(json.dumps({'enabled':True,'goals':[
            {'group':'日常筹备','name':'不存在','target':1},
            {'group':'日常筹备','name':'实战锻炼','target':10,'actual':2,'drop':0,'remaining':1},
            {'group':'日常筹备','name':'实战锻炼','target':10,'actual':2,'drop':4,'remaining':1},
        ]}),encoding='utf8')
        mixed=TrainingGoals(None,self.folder)
        self.assertTrue(mixed.enabled)
        self.assertEqual(len(mixed.goals),1)
        self.assertEqual((mixed.goals[0].drop,mixed.goals[0].remaining),(4,1))


class TrainingGoalsUI(TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt=QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name)

    def test_page_uses_chinese_manual_hint_and_defaults_off(self):
        from PySide6.QtWidgets import QWidget
        goals=TrainingGoals(None,self.folder)
        page=goals.page
        self.assertIsInstance(page,QWidget)
        self.assertFalse(goals.enable.isChecked())
        self.assertFalse(goals.needs_button.isEnabled())
        hint=goals.hint_label.text()
        self.assertIn('手动核对',hint)
        self.assertIn('不补充体力',hint)
        self.assertIn('未启用',goals.summary_label.text())
        goals.enable.setChecked(True)
        self.qt.processEvents()
        self.assertTrue(goals.enabled)
        self.assertTrue((self.folder/FILE).is_file())
        self.assertIn('未设置',goals.summary_label.text())

    def test_add_edit_and_confirm_controls(self):
        goals=TrainingGoals(None,self.folder)
        goals.page
        goals.enable.setChecked(True)
        goals.add_button.click()
        self.assertEqual(len(goals.goals),1)
        self.assertEqual(goals.goals[0].target,0)
        goals._change_value(0,'target',80)
        goals._change_value(0,'actual',20)
        goals._change_value(0,'drop',10)
        goals._change_value(0,'remaining',4)
        self.assertEqual((goals.goals[0].target,goals.goals[0].remaining),(80,4))
        self.assertIn('下一目标',goals.summary_label.text())
        plan=goals.apply(Plan(budget=210))
        self.assertEqual(plan.budget,180)
        goals.finish(60)
        self.assertTrue(goals.needs_button.isEnabled())
        self.assertIn('再次核对',goals.summary_label.text())
        goals.needs_button.click()
        self.qt.processEvents()
        self.assertFalse(goals.needs_recheck)
        self.assertFalse(goals.needs_button.isEnabled())

    def test_weekly_controls_sync_and_rebuild_after_changing_dungeon(self):
        goals=TrainingGoals(None,self.folder)
        goals.page
        goals.add_goal('永恒与瞬息',target=5,remaining=3)
        goals.add_goal('告别与焚毁',target=5)
        goals.weekly_spins[1].setValue(2)
        self.assertEqual([(s.value(),s.maximum()) for s in goals.weekly_spins],[(2,3),(2,3)])
        goals._change_goal(1,group='潜质探索',name='燃烧实验')
        self.assertEqual(goals.goals[1].remaining,0)
        self.assertEqual(len(goals.weekly_spins),1)
        goals._change_goal(1,group='重案回顾',name='告别与焚毁')
        self.assertEqual([s.value() for s in goals.weekly_spins],[2,2])
