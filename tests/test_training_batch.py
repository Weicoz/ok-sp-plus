"""Exercise the real route, debit and settlement paths with synthetic game pages."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,call,patch

from daily import Ledger,Route
import daily_vision as dv
from daily_roam import ReviewRequired
from training_goals import TrainingGoals


class Materials(TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(TemporaryDirectory()))
        self.goals=TrainingGoals(None,self.folder)
        self.goals.enabled=True
        self.add=self.goals.add_goal
        self.sequence=[]
        self.claims=[]

    def route(self,budget=210,balance=240,fallback=None,quota=3,**options):
        r=Route.__new__(Route)
        r.plan=self.goals.apply(dv.Plan(budget=budget,**options),fallback=fallback)
        r.book=Ledger(r.plan)
        r.job=SimpleNamespace(ledger=None,plan=r.plan)
        r.free=0
        r.at_detail=False
        r.follow_pin=False
        for name in ('note','page','send','click','home','battle','enter','estate','gifts','battle_pass',
                     'stages','setup','attack','cam','reader','leave_weekly_trial'):
            setattr(r,name,Mock())
        r.page.return_value='world'
        # Successful retry leaves the result screen immediately.
        import numpy as np
        r.frame=Mock(return_value=np.zeros((720,1280,3),np.uint8))
        def select():
            if self.sequence:
                self.assertFalse(r.at_detail)
                self.assertFalse(r.follow_pin)
                self.assertTrue(r.switching)
            self.sequence.append(r.plan.name)
            if fallback and r.plan.unit==60:r.book.check_weekly(quota)
            r.book.cap_to_balance(balance-r.book.confirmed)
            r.at_detail=True
            return r.book.left>0
        r.select=Mock(side_effect=select)
        def stable(read,message,*args,**kwargs):
            if '奖励档位' in message:
                self.assertIs(kwargs.get('still'),dv.claim_balance)
                unit=r.plan.unit
                available=balance-r.book.confirmed
                mult=1 if unit==60 else 2
                bill=dv.Bill(available,unit,1,mult)
                n=r.book.choice(bill)
                self.claims.append((r.plan.name,n))
                return dv.Bill(available,unit,n,mult)
            if '周本结算页' in message:return (640,580)
            if '周本结算返回' in message:return 'world'
            if '未见历练结算' in message:return (30,r.book.pending//30)
            raise AssertionError(message)
        r.stable=Mock(side_effect=stable)
        return r

    def save(self,r):
        book=r.book
        self.goals.finish(book.confirmed,pending=book.pending,weekly_trial=book.weekly_trial,progress=book.training)
        return TrainingGoals(None,self.folder)

    def test_weekly_first_then_fill_and_regular(self):
        self.add('实战锻炼',target=1)
        self.add('告别与焚毁',target=1)
        self.add('永恒与瞬息',target=1)
        fixed=('日常筹备','资金筹集')
        self.assertIn('告别与焚毁 × 1 → 永恒与瞬息 × 1 → 告别与焚毁 × 1 → 实战锻炼 × 1',self.goals.preview(210,fixed))
        r=self.route(fallback=fixed)
        r.execute()
        self.assertEqual(self.claims,[('告别与焚毁',1),('永恒与瞬息',1),('告别与焚毁',1),('实战锻炼',1)])
        self.assertEqual([g.remaining for g in self.save(r).goals],[0,0,0])

    def test_second_gap_before_fill_then_fixed(self):
        self.add('告别与焚毁')
        self.add('永恒与瞬息',target=1)
        r=self.route(fallback=('日常筹备','资金筹集'))
        r.execute()
        self.assertEqual(self.claims,[('永恒与瞬息',1),('告别与焚毁',1),('告别与焚毁',1),('资金筹集',1)])
        self.assertEqual(self.save(r).goals[0].remaining,0)

    def test_live_weekly_cap_regular_zero_and_fixed_fallback(self):
        self.add('告别与焚毁',target=8)
        self.add('实战锻炼',target=2,remaining=0)
        r=self.route(budget=150,quota=1,fallback=('日常筹备','资金筹集'))
        r.execute()
        self.assertEqual(self.claims,[('告别与焚毁',1),('实战锻炼',2),('资金筹集',1)])
        self.assertEqual(self.save(r).goals[0].remaining,0)

    def test_zero_gap_fixed(self):
        self.add('实战锻炼',target=0)
        r=self.route(budget=60,fallback=('日常筹备','资金筹集'))
        r.execute()
        self.assertEqual(self.claims,[('资金筹集',2)])

    def test_normal_weekly_normal_one_setup_and_one_dispatch(self):
        self.add('燃烧实验',target=16,actual=6,drop=5,remaining=5)
        self.add('告别与焚毁',target=1,remaining=2)
        self.add('动机分析',target=12,drop=2,remaining=8)
        r=self.route(210,estate=True)
        self.assertEqual((r.plan.budget,r.plan.total_budget),(60,210))
        self.assertIn('燃烧实验 × 2 → 告别与焚毁 × 1 → 动机分析 × 3',self.goals.preview(210))
        summary=r.execute()
        self.assertEqual(self.claims,[('燃烧实验',2),('告别与焚毁',1),('动机分析',2),('动机分析',1)])
        self.assertEqual(self.sequence,['燃烧实验','告别与焚毁','动机分析'])
        self.assertIn('210/210',summary)
        self.assertEqual(r.setup.call_count,1)
        self.assertEqual(r.estate.call_count,1)
        self.assertEqual(r.gifts.call_count,1)
        self.assertEqual(r.page.call_args_list.count(call('world',timeout=60)),3)
        self.assertEqual(sum(c.args==(810,660) for c in r.click.call_args_list),1)
        saved=self.save(r)
        self.assertEqual([g.remaining for g in saved.goals],[5, 1, 8])
        self.assertEqual(saved.goals[0].actual,6)
        self.assertTrue(saved.needs_recheck)
        self.assertIn('动机分析 3 份',saved.summary())
        self.assertEqual(saved.apply(dv.Plan(budget=210)).budget,0)

    def test_shared_weekly_pool_and_budget_remainder(self):
        self.add('告别与焚毁',target=1,remaining=2)
        self.add('永恒与瞬息',target=3)
        self.add('实战锻炼',target=3,remaining=3)
        r=self.route(balance=95)
        r.execute()
        self.assertEqual(self.claims,[('告别与焚毁',1),('实战锻炼',1)])
        self.assertEqual(r.book.confirmed,90)
        self.assertEqual([g.remaining for g in self.save(r).goals],[1, 1, 3])

    def test_low_balance_skips_weekly_before_any_claim(self):
        self.add('告别与焚毁',target=3,remaining=2)
        self.add('实战锻炼',target=3,remaining=3)
        r=self.route(balance=47)
        r.execute()
        self.assertEqual(self.claims,[('实战锻炼',1)])
        self.assertEqual([g.remaining for g in self.save(r).goals],[2, 3])

    def test_only_spending_selected_with_no_gap(self):
        self.add('实战锻炼',target=1,actual=1)
        with self.assertRaisesRegex(ValueError,'没有可刷副本'):
            self.route(launch=False,rewards=False,estate=False)

    def test_shared_weekly_pool_not_reset_by_second_boss(self):
        self.add('告别与焚毁',target=1,remaining=2)
        self.add('永恒与瞬息',target=3)
        self.add('实战锻炼',target=1,remaining=3)
        r=self.route()
        r.execute()
        self.assertEqual(self.claims,[('告别与焚毁',1),('永恒与瞬息',1),('实战锻炼',1)])
        self.assertEqual(r.book.confirmed,150)
        self.assertEqual([g.remaining for g in self.save(r).goals],[0, 0, 3])

    def test_no_weekly_rewards_still_runs_normal_target(self):
        self.add('告别与焚毁',target=1,remaining=3)
        self.add('永恒与瞬息',target=1)
        self.add('实战锻炼',target=2,remaining=3)
        r=self.route(90)
        def enter():
            if r.plan.unit==60:r.book.weekly_trial=True
        r.enter.side_effect=enter
        r.execute()
        r.leave_weekly_trial.assert_called_once()
        self.assertEqual(self.claims,[('实战锻炼',2)])
        self.assertEqual([g.remaining for g in self.save(r).goals],[0, 0, 3])

    def test_second_boss_reports_zero_after_first_receipt(self):
        self.add('告别与焚毁',target=1,remaining=3)
        self.add('永恒与瞬息',target=2)
        self.add('实战锻炼',target=2,remaining=3)
        r=self.route()
        r.enter=Route.enter.__get__(r)
        r.weekly_party=Mock()
        r.leave_detail=Mock()
        stable=r.stable.side_effect
        def read_twice(read,message,*args,**kwargs):
            if message=='无法确认历练和难度':
                first=read(None)
                self.assertEqual(first,read(None))
                return first
            return stable(read,message,*args,**kwargs)
        r.stable.side_effect=read_twice
        def detail(*_):
            return r.plan.name,2,r.plan.unit,240-r.book.confirmed
        with (patch('daily.dv.detail',side_effect=detail),
              patch('daily.dv.weekly_remaining',side_effect=[3,3,0,0])):
            r.execute()
        self.assertEqual(self.sequence,['告别与焚毁','永恒与瞬息','实战锻炼'])
        self.assertEqual(self.claims,[('告别与焚毁',1),('实战锻炼',2)])
        r.leave_detail.assert_called_once()
        r.weekly_party.assert_called_once()
        self.assertEqual(r.battle.call_count,2)
        self.assertEqual([g.remaining for g in self.save(r).goals],[0, 0, 3])

    def test_same_dungeon_two_tiers_are_not_added_together(self):
        self.add('燃烧实验',target=2,remaining=6,item='11720001')
        self.add('燃烧实验',target=6,remaining=6,drop=2,item='11730001')
        self.add('资金筹集',target=1,remaining=5)
        r=self.route()
        r.execute()
        self.assertEqual(self.sequence,['燃烧实验','资金筹集'])
        self.assertEqual(r.book.confirmed,120)
        self.assertEqual([g.remaining for g in self.save(r).goals],[6, 6, 5])

    def test_actual_drop_advances_before_estimated_limit(self):
        self.add('燃烧实验',target=5,drop=1,remaining=6,item='11720001')
        self.add('资金筹集',target=2,remaining=3)
        r=self.route(90)
        regular=r.stable.side_effect
        def stable(read,message,*args,**kwargs):
            if '未见历练结算' in message and r.plan.name=='燃烧实验':
                with patch('daily.dv.receipt',return_value=(30,2)):
                    read(None)
                    return read(None)
            return regular(read,message,*args,**kwargs)
        r.reader.words.return_value=[('初始高温原液 × 5',384,313),('×2',334,236)]
        r.stable.side_effect=stable
        r.execute()
        self.assertEqual(self.claims,[('燃烧实验',2),('资金筹集',1)])
        self.assertEqual(r.book.training.gains[0],5)
        self.assertEqual(r.book.confirmed,90)

    def test_ambiguous_drop_counts_are_not_read_as_inventory(self):
        reader=Mock()
        reader.words.return_value=[('初始高温原液×5',360,315),('初始高温原液×2',640,315),
                                   ('深滤高温原液×9',810,315),('消耗30',800,615)]
        self.assertEqual(dv.reward_amounts(reader,None,{'11720001'}),{})

    def test_unknown_takeover_only_charges_shared_budget(self):
        self.add('燃烧实验',target=1,remaining=3)
        self.add('资金筹集',target=2,remaining=3)
        r=self.route(90)
        r.page.side_effect=['claim','world','world','world']
        r.execute()
        self.assertEqual(r.book.training.unknown,30)
        self.assertEqual(r.book.training.claims,{'燃烧实验':1,'资金筹集':1})
        self.assertEqual([g.remaining for g in self.save(r).goals],[3, 3])

    def test_uncertain_second_receipt_never_continues_or_recharges(self):
        self.add('燃烧实验',target=1,remaining=3)
        self.add('资金筹集',target=1,remaining=3)
        self.add('动机分析',target=1,remaining=3)
        r=self.route()
        regular=r.stable.side_effect
        def fail(read,message,*args,**kwargs):
            if '未见历练结算' in message and r.plan.name=='资金筹集':raise RuntimeError('结算中断')
            return regular(read,message,*args,**kwargs)
        r.stable.side_effect=fail
        with self.assertRaises(ReviewRequired):r.execute()
        with self.assertRaises(ReviewRequired):r.execute()
        self.assertEqual(self.sequence,['燃烧实验','资金筹集'])
        self.assertEqual((r.book.confirmed,r.book.pending),(30,30))
        saved=self.save(r)
        self.assertEqual([g.remaining for g in saved.goals],[3, 3, 3])
        self.assertTrue(saved.needs_recheck)

    def test_world_verification_required_before_switch(self):
        self.add('燃烧实验',target=1,remaining=3)
        self.add('资金筹集',target=1,remaining=3)
        r=self.route()
        r.page.side_effect=['world',RuntimeError('未确认返回')]
        with self.assertRaisesRegex(RuntimeError,'未确认返回'):r.execute()
        self.assertEqual(self.sequence,['燃烧实验'])
        r.page.side_effect=None
        r.execute()
        self.assertEqual(self.sequence,['燃烧实验','资金筹集'])
        self.assertEqual(r.book.confirmed,60)
