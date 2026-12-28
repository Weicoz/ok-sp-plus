"""Offline queue debit and interruption tests for coffee and Red Vine."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from affairs import Affairs,Bill,LeisureLedgerError,Plan
from coffee import Coffee
from queue_ledger import Accounts
from resilience import should_retry
from tests.test_vine_takeover import Run,screen
from vine import VinePlan


class TestAffairsLedger(unittest.TestCase):
    def ledger(self,key,cap=0):
        self.journal=SimpleNamespace(active=key,blocked=False,save=Mock())
        self.book=Accounts(self.journal)
        return self.book.open(key,{'leisure':cap})

    def cafe(self,plan,cap=0):
        task=Affairs(Mock(),Mock(),Mock(),plan,Mock())
        task.bridge.stop.wait.return_value=False
        task.ledger=self.ledger('daily' if plan.daily_activity else 'coffee',cap)
        task.read_bill=Mock(return_value=Bill(42,5,5,10,10000,True))
        return task

    def test_unconfirmed_vine_receipt_is_final_without_queue(self):
        t=Run(screen('success','chest','claim','skip'),screen(),claim=True)
        with patch('vine.bill',return_value=(2,2,10)),self.assertRaises(LeisureLedgerError) as err:
            t.settlement()
        self.assertFalse(should_retry(err.exception))
        self.assertEqual(t.clicks,[(808,659)])

    def test_peak_stops_on_two_consecutive_failed_sessions(self):
        t=self.cafe(Plan('peak',None,300),300)
        t.enter=Mock(return_value='peak')
        t.finish_session=Mock(return_value=('failed',None))
        t.run()
        self.assertEqual(t.enter.call_count,2)
        t.read_bill.assert_not_called()

    def test_peak_reserve_estimate_is_not_the_actual_debit(self):
        for balance,amount in ((52,22),(50,20),(50,2)):
            t=self.cafe(Plan('peak',None,300,reserve=30),270)
            self.assertEqual(t.start_cost,20)
            t.read_bill.return_value=Bill(balance,amount//2,11,amount,amount*1000,True)
            t.pay_and_verify=Mock(return_value=balance-amount)
            with patch('affairs.click720'):
                self.assertEqual(t.collect(),balance-amount)
            self.assertEqual(t.ledger.spent('leisure'),amount)

    def test_peak_reserve_trims_to_confirmed_ten_shares(self):
        t=self.cafe(Plan('peak',None,300,reserve=30),270)
        t.read_bill.side_effect=[Bill(50,11,11,22,22000,True),Bill(50,10,11,20,20000,True)]
        t.pay_and_verify=Mock(return_value=30)
        with patch('affairs.click720') as clicked:self.assertEqual(t.collect(),30)
        self.assertEqual(clicked.call_args_list[0].args[1:],(530,350))
        self.assertEqual(t.ledger.spent('leisure'),20)
        t.read_bill.side_effect=[Bill(31,1,1,2,2000,False)]
        with self.assertRaises(LeisureLedgerError):t.collect()
        t.pay_and_verify.assert_called_once()

    def test_reserve_stops_before_start_and_after_receipt_without_round_limit(self):
        t=self.cafe(Plan('peak',None,300,reserve=30),270)
        with patch('affairs.balance',return_value=49),patch('affairs.color720'):
            self.assertEqual(t.start_menu('peak',None),'insufficient')
        t.enter=Mock(return_value='claim')
        t.wait=Mock()
        t.read_bill.side_effect=[Bill(b,1,1,2,2000,False) for b in range(80,49,-2)]
        t.pay_and_verify=Mock(side_effect=lambda b:b.balance-b.cost)
        with patch('affairs.click720'):t.run()
        self.assertEqual((t.done,t.spent,t.enter.call_count),(16,32,16))

    def test_small_remaining_queue_cap_never_starts_an_unpaid_run(self):
        from task_plan import success
        for n in (0,1,19):
            t=self.cafe(Plan('peak',None,n,reserve=300-n),n)
            t.enter=Mock()
            self.assertTrue(success('coffee',t.run()))
            t.enter.assert_not_called()

    def test_unclear_manual_receipt_never_retries(self):
        t=self.cafe(Plan('peak',None,300))
        t.ledger=None
        t.pay_and_verify=Mock(side_effect=RuntimeError('未确认到账'))
        with self.assertRaises(LeisureLedgerError) as error:t.collect()
        self.assertFalse(should_retry(error.exception))

    def test_coffee_receipt_precedes_commit_and_exit(self):
        for exact in (True,False):
            with self.subTest(exact=exact):
                t=self.cafe(Plan('peak',1,10,daily_activity=exact),10)
                t.bridge.grab.return_value=screen()
                events=[]
                def click(_,x,y,**kwargs):
                    events.append((x,t.ledger.pending,t.ledger.spent('leisure'),t.ledger.rounds))
                with patch('affairs.click720',click),patch('affairs.screen_name',return_value='receipt'), \
                     patch('affairs.balance',return_value=32),patch('affairs.digits',return_value='10000'):
                    self.assertEqual(t.collect(),32)
                self.assertEqual(events,[(864,('leisure',10),0,0),(469,None,10,0 if exact else 1)])

    def test_overflow_can_drop_to_the_cap_on_a_verified_receipt(self):
        from tests.test_leisure_hud import frame
        task=self.cafe(Plan('peak',1,20),20)
        task.read_bill.return_value=Bill(320,10,10,20,20000,True)
        task.hud_frame=Mock(return_value=frame((1084,28),(1126,24),(1227,32)))
        task.v.words.return_value=[('300/300',1187,41)]
        with (patch('affairs.click720') as click, patch('affairs.screen_name',return_value='receipt'),
              patch('affairs.digits',return_value='20000')):
            self.assertEqual(task.collect(),300)
        self.assertEqual(task.ledger.spent('leisure'),20)
        self.assertIsNone(task.ledger.pending)
        self.assertEqual(sum(c.args[1]==864 for c in click.call_args_list),1)

    def test_old_coffee_claim_is_neither_paid_nor_discarded_on_queue_entry(self):
        for budget in (0,20):
            for stage in ('score','claim','skip_pending'):
                t=self.cafe(Plan('daily',2,budget),budget)
                t.wait=Mock(return_value=(stage,None))
                t.open_service=Mock()
                with self.assertRaises(LeisureLedgerError):t.run()
                t.open_service.assert_not_called()
                t.read_bill.assert_not_called()
                self.assertIsNone(t.ledger.pending)

    def test_no_click_when_queue_disallows_payment(self):
        t=self.cafe(Plan('peak',1,10))
        with patch('affairs.click720') as click,self.assertRaises(RuntimeError) as exc:
            t.collect()
        click.assert_not_called()
        self.assertFalse(should_retry(exc.exception))
        self.assertIsNone(t.ledger.pending)

    def test_daily_without_queue_does_not_repeat_unverified_daily_activity(self):
        t=self.cafe(Plan('peak',1,10,daily_activity=True))
        t.ledger=None
        t.pay_and_verify=Mock(side_effect=TimeoutError('receipt'))
        with self.assertRaises(RuntimeError) as exc:t.collect()
        self.assertFalse(should_retry(exc.exception))
        t.pay_and_verify.assert_called_once()

    def test_worker_passes_ledger_and_stops_immediately_on_uncertain_charge(self):
        for key,engine,plan in (('coffee','Affairs',Plan('daily',1,20)),
                                ('vine','Vine',VinePlan(rounds=1,claim=True,budget=5))):
            with self.subTest(key=key):
                job=Coffee()
                ledger=job.ledger=self.ledger(key,20)
                with patch('coffee.pythoncom'),patch('coffee.locate',return_value=123), \
                     patch('coffee.read_only',return_value=False),patch('coffee.Bridge'), \
                     patch('coffee.core.load_config'),patch('coffee.CafeBot'),patch('coffee.Vision'), \
                     patch('coffee.'+engine) as ctor,patch('coffee.resilience.wait_for_retry') as retry:
                    ctor.return_value.run.side_effect=LeisureLedgerError('receipt')
                    job.run(True,plan)
                    self.assertIs(ctor.return_value.ledger,ledger)
                    self.assertIsNone(job.ledger)
                    retry.assert_not_called()
                    ctor.return_value.run.assert_called_once()

    def test_coffee_receipt_unknown_or_commit_failed_keeps_pending(self):
        for failed_commit in (True,False):
            with self.subTest(commit=failed_commit):
                t=self.cafe(Plan('peak',1,10),10)
                if failed_commit:
                    self.journal.save.side_effect=[None,OSError('disk')]
                    t.pay_and_verify=Mock(return_value=32)
                else:t.pay_and_verify=Mock(side_effect=TimeoutError('receipt'))
                for _ in range(2):
                    with self.assertRaises(RuntimeError) as exc:t.collect()
                    self.assertFalse(should_retry(exc.exception))
                    self.assertEqual(t.ledger.pending,('leisure',10))
                    self.assertEqual((t.ledger.rounds,t.ledger.spent('leisure')),(0,0))
                t.pay_and_verify.assert_called_once()

    def test_unpaid_coffee_resumes_remaining_round_only(self):
        t=self.cafe(Plan('daily',3,0))
        t.ledger.checkpoint('完成第2局')
        t.enter=Mock(return_value='daily')
        t.finish_session=Mock(return_value=('claim',None))
        t.run()
        self.assertEqual((t.done,t.ledger.rounds,t.ledger.spent('leisure')),(3,3,0))
        t.run()
        t.enter.assert_called_once()
        t.finish_session.assert_called_once()
        t.read_bill.assert_not_called()

    def test_reopened_coffee_account_keeps_paid_rounds_but_adds_no_charge(self):
        t=self.cafe(Plan('peak',2,0),10)
        t.ledger.reserve('leisure',10)
        t.ledger.commit('leisure',10)
        t.ledger.checkpoint('完成第1局')
        t.ledger=self.book.open('coffee',{'leisure':0})
        t.enter=Mock(return_value='peak')
        t.finish_session=Mock(return_value=('claim',None))
        self.assertIn('累计消耗 10 点',t.run())
        self.assertEqual((t.ledger.rounds,t.ledger.spent('leisure')),(2,10))
        t.read_bill.assert_not_called()

    def test_coffee_failures_count_toward_limit(self):
        t=self.cafe(Plan('daily',1,0))
        t.enter=Mock(return_value='daily')
        t.wait=Mock(return_value=('failed',None))
        t.run()
        self.assertEqual((t.ledger.rounds,t.failures,t.ledger.pending),(1,1,None))

    def test_coffee_checkpoint_failure_does_not_begin_next_round(self):
        t=self.cafe(Plan('daily',2,0))
        t.enter=Mock(return_value='daily')
        t.finish_session=Mock(return_value=('claim',None))
        t.replay=Mock()
        self.journal.save.side_effect=OSError('disk')
        with self.assertRaises(RuntimeError) as exc:t.run()
        self.assertFalse(should_retry(exc.exception))
        t.replay.assert_not_called()

    def test_vine_wins_and_losses_reserve_actual_shares(self):
        for failed in (True,False):
            with self.subTest(failed=failed):
                page=(screen('loss','loss_again','loss_reward','chest') if failed else
                      screen('success','chest','claim','skip'))
                paid=screen('loss' if failed else 'success','received','retry','leave')
                t=Run(page,paid,screen(),claim=True,budget=10)
                t.ledger=self.ledger('vine',10)
                t.v.words.return_value=[('10000',0,0)]
                before=[]
                click=t.click
                def record(*args,**kwargs):
                    before.append(t.ledger.pending)
                    click(*args,**kwargs)
                t.click=record
                with patch('vine.bill',return_value=(2,6,30)),patch('vine.balance',return_value=20):
                    t.run()
                self.assertEqual(before[0],('leisure',10))
                self.assertEqual((t.ledger.pending,t.ledger.spent('leisure'),t.ledger.rounds),(None,10,1))

    def test_wrong_vine_balance_keeps_pending(self):
        t=Run(screen('success','chest','claim','skip'),screen('success','received','retry','leave'),
              claim=True,budget=5)
        t.ledger=self.ledger('vine',5)
        t.v.words.return_value=[('5000',0,0)]
        with patch('vine.bill',return_value=(1,6,30)),patch('vine.balance',return_value=30), \
             self.assertRaises(RuntimeError) as exc:t.run()
        self.assertFalse(should_retry(exc.exception))
        self.assertEqual((t.ledger.pending,t.ledger.rounds,t.ledger.spent('leisure')),(('leisure',5),0,0))
        self.assertEqual(t.clicks,[(808,659)])
        self.assertIsNone(t.b.payment_check)

    def test_vine_resumes_by_attempts_including_losses(self):
        t=Run(screen('loss','loss_info','loss_continue'),rounds=3)
        t.ledger=self.ledger('vine')
        t.ledger.checkpoint('完成第2局')
        t.run()
        self.assertEqual((t.ledger.rounds,t.started,t.done,t.spent),(3,3,0,0))
        t.wait=Mock()
        t.run()
        t.wait.assert_not_called()
        self.assertFalse(t.clicks)

    def test_vine_no_second_click_after_budget_spent(self):
        t=Run(screen('success','chest','claim','skip'),claim=True,budget=10)
        t.ledger=self.ledger('vine',10)
        t.ledger.reserve('leisure',10)
        t.ledger.commit('leisure',10)
        t.ledger.checkpoint('完成第1局')
        self.assertIn('已用完体力预算',t.run())
        self.assertEqual((t.started,t.spent,t.clicks),(1,10,[]))
