"""Offline daily receipts, interrupted claims and world-only recovery."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, call, patch

import daily_roam as roam
import resilience
from daily import Ledger, Route
from daily_vision import Bill, Plan
from task_plan import Journal


class DailyAccounts(TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(TemporaryDirectory()))
        self.journal=Journal(self.folder)
        self.journal.begin('daily')
        self.journal.dispatch()
        self.ledger=self.journal.accounts.open('daily',dict(energy=60,leisure=10,item=1))

    def route(self,**options):
        r=Route.__new__(Route)
        r.job=SimpleNamespace(ledger=self.ledger)
        r.plan=Plan(**options)
        r.book=Ledger(r.plan)
        r.free=0
        r.reader=None
        r.h=42
        r.stop=Mock()
        for name in ('page','stable','note','click','home','estate','gifts','battle_pass',
                     'stages','cam','attack','setup','select','leave_weekly_trial'):
            setattr(r,name,Mock())
        r.page.return_value='world'
        r.select.return_value=False
        return r

    def test_double_debit_written_before_click_and_committed_before_exit(self):
        r=self.route(budget=60)
        r.stable.side_effect=[Bill(200,30,2,2),(30,2)]
        seen=[]
        r.click.side_effect=lambda *pt:seen.append((pt,Journal(self.folder).accounts.pending))
        self.assertFalse(r.payout())
        self.assertEqual(seen,[((754,510),('daily','energy',60)),((470,660),None)])
        self.assertEqual(self.ledger.spent('energy'),60)

    def test_weekly_trial_is_free_and_paid_receipt_is_counted_once(self):
        r=self.route(group='重案回顾',name='告别与焚毁',budget=60)
        r.book.weekly_trial=True
        self.assertFalse(r.payout())
        self.assertFalse(self.ledger.pending)
        self.assertEqual(self.ledger.spent('energy'),0)
        r.book.weekly_trial=False
        r.stable.side_effect=[Bill(120,60,1,1),(644,650),'world']
        self.assertFalse(r.payout())
        self.assertEqual(self.ledger.spent('energy'),60)
        self.assertIsNone(self.ledger.pending)

    def test_inconsistent_receipt_never_retries_or_starts_another_stage(self):
        r=self.route(budget=60)
        r.stable.side_effect=[Bill(200,30,2,2),(30,1)]
        with self.assertRaises(roam.ReviewRequired):
            resilience.run_with_retry(r.payout,delay=0)
        r.click.assert_called_once_with(754,510)
        self.assertEqual(Journal(self.folder).accounts.pending,('daily','energy',60))
        with self.assertRaises(roam.ReviewRequired):r.execute()
        r.page.assert_not_called()
        r.estate.assert_not_called()

    def test_budget_refusal_stops_before_claim_click(self):
        r=self.route(budget=60)
        r.job.ledger=self.journal.accounts.open('daily',dict(energy=0))
        r.stable.return_value=Bill(200,30,2,2)
        with self.assertRaises(roam.ReviewRequired):r.payout()
        r.click.assert_not_called()
        self.assertEqual(r.book.pending,0)
        self.assertIsNone(self.ledger.pending)

    def test_interrupted_commit_preserves_pending_and_stops_before_replay(self):
        r=self.route(budget=60)
        r.stable.side_effect=[Bill(200,30,2,2),(30,2)]
        r.click.side_effect=lambda *pt:setattr(self.journal,'save',Mock(side_effect=OSError))
        with self.assertRaises(roam.ReviewRequired):r.payout()
        r.click.assert_called_once_with(754,510)
        self.assertEqual(Journal(self.folder).accounts.pending,('daily','energy',60))

    def test_immediate_item_charge_and_interruption_after_inventory_change(self):
        r=self.route()
        r.stable.side_effect=[(364,245,9,True,6),'燕麦棒',(),True,RuntimeError('未返回')]
        with self.assertRaisesRegex(RuntimeError,'未返回'):roam.use_food(r)
        self.assertTrue(r.book.item_used)
        self.assertEqual(self.ledger.spent('item'),1)
        self.assertTrue(self.ledger.completed('item'))
        self.assertIsNone(self.ledger.pending)
        r.todo=Mock()
        r.collect_tiers=Mock(return_value=False)
        with patch('daily_roam.next_task',return_value='') as next_task:
            Route.gifts(r)
            next_task.assert_called_once_with(r,True,False)

    def test_item_confirmation_without_inventory_proof_stays_pending(self):
        r=self.route()
        r.stable.side_effect=[(364,245,9,True,6),'燕麦棒',((524,480),(752,480)),(),RuntimeError('未核对')]
        with self.assertRaises(roam.ReviewRequired):roam.use_food(r)
        self.assertEqual(r.click.call_args_list,[call(1108,659),call(752,480)])
        self.assertEqual(self.ledger.pending,('item',1))
        self.assertFalse(self.ledger.completed('item'))

    def test_peak_activity_uses_shared_ledger_exactly_once(self):
        from affairs import Bill as CoffeeBill
        r=self.route()
        def settle(task):
            self.assertIs(task.ledger,self.ledger)
            task.read_bill=Mock(return_value=CoffeeBill(80,5,8,10,10000,True))
            task.pay_and_verify=Mock(return_value=70)
            task.wait=Mock(return_value=('world',None))
            task.collect()
            return '已核实'
        with (patch('coffee.core.load_config'),patch('coffee.Bridge'),patch('affairs.CafeBot'),
              patch('affairs.click720'),patch('affairs.Affairs.run',settle)):
            self.assertEqual(roam.run_coffee(r),10)
        self.assertEqual((r.book.leisure,self.ledger.spent('leisure')),(10,10))
        self.assertTrue(self.ledger.completed('coffee'))
        self.assertEqual(self.ledger.rounds,0)

    def test_uncertain_peak_receipt_never_restarts_daily(self):
        from affairs import Bill as CoffeeBill
        r=self.route()
        def settle(task):
            task.read_bill=Mock(return_value=CoffeeBill(80,5,8,10,10000,True))
            task.pay_and_verify=Mock(side_effect=RuntimeError('未核对到账'))
            task.collect()
        with (patch('coffee.core.load_config'),patch('coffee.Bridge'),patch('affairs.CafeBot'),
              patch('affairs.Affairs.run',settle),self.assertRaises(RuntimeError) as info):
            roam.run_coffee(r)
        self.assertFalse(resilience.should_retry(info.exception))
        self.assertEqual(self.ledger.pending,('leisure',10))
        self.assertFalse(self.ledger.completed('coffee'))

    def test_same_run_from_roam_does_not_repeat_dispatch_after_cafe_error(self):
        r=self.route(estate=True,coffee=True,consumable=True)
        r.job.ledger=None
        r.gifts.side_effect=[RuntimeError('万能事务入口无响应'),True]
        with self.assertRaises(RuntimeError):r.execute()
        r.page.return_value='roam'
        r.execute()
        r.estate.assert_called_once()
        self.assertEqual(r.gifts.call_count,2)
        r.stages.assert_called_once()

    def test_world_resume_skips_only_confirmed_free_stages(self):
        r=self.route(estate=True,coffee=False,consumable=False)
        r.battle_pass.side_effect=RuntimeError('未核实')
        with self.assertRaisesRegex(RuntimeError,'未核实'):r.execute()
        loaded=Journal(self.folder)
        self.ledger=loaded.accounts.open('daily',{})
        self.assertTrue(self.ledger.completed('estate'))
        self.assertTrue(self.ledger.completed('gifts'))
        self.assertFalse(self.ledger.completed('pass'))
        resumed=self.route(estate=True,coffee=False,consumable=False)
        resumed.execute()
        resumed.estate.assert_not_called()
        resumed.gifts.assert_not_called()
        resumed.battle_pass.assert_called_once_with()
        resumed.stages.assert_called_once_with()
        self.assertTrue(self.ledger.completed('stages'))
        self.assertEqual(resumed.book.rewards['城中漫游'],
                         {'status':'skipped','detail':'跨运行检查点已完成'})
        self.assertIn('城中漫游=跳过(跨运行检查点已完成)',resumed.book.summary())

    def test_no_stage_skip_if_spending_enabled_or_initial_page_not_world(self):
        self.ledger.checkpoint('estate')
        for initial,budget in [('menu',0),('world',30)]:
            r=self.route(estate=True,budget=budget,coffee=False,consumable=False)
            r.page.return_value=initial
            r.execute()
            r.estate.assert_called_once()
        self.assertTrue(self.ledger.completed('training'))

    def test_unwritable_checkpoint_blocks_the_next_action(self):
        r=self.route(estate=True,coffee=False,consumable=False)
        self.journal.save=Mock(side_effect=OSError)
        with self.assertRaises(roam.ReviewRequired) as info:r.execute()
        self.assertFalse(resilience.should_retry(info.exception))
        r.gifts.assert_not_called()
