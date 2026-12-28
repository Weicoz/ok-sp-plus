"""Daily cafe recovery boundaries. No game, window input or real payment is used."""
from itertools import count
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import resilience
import daily_roam as roam
import daily_vision as dv
from daily_roam import ReviewRequired
from affairs import (Affairs, Bill, CafeDailyBlocked, LeisureLedgerError, Plan,
                     _SettlementVisible, core)
from daily import Ledger
from queue_ledger import Accounts
from tests.test_coffee_entry import scene
from tests.test_coffee_takeover import reward
from tests.test_vine_entry import canvas


SCORE=scene('complete','score_label','score_orders','score_continue')
FAILED_SCORE=scene('failed','score_label','score_orders','score_continue')
CLAIM=reward()
RECEIPT=scene('complete','exit','obtained','retry')
FAILED=scene('failed','failure_note','obtained','exit','retry')
MENU=scene('cafe','peak','peak_start')
DIALOG=CLAIM//2


def account(cap=10):
    journal=SimpleNamespace(active='daily',blocked=False,save=Mock())
    book=Accounts(journal)
    return book.open('daily',{'leisure':cap}),book,journal


class DailyCafeRecovery(TestCase):
    def task(self,*,ledger=None,plan=None,background=True):
        bridge=Mock()
        bridge.h=42
        bridge.owner=('owner',1)
        bridge.config.baseline=(1280,720)
        bridge.config.aspect_tolerance=0.01
        bridge.check=Mock(return_value=True)
        bridge.stop.wait.return_value=False
        bridge.last_background=background
        bridge.grab.return_value=CLAIM
        bot=Mock()
        bot.analyzer=Mock()
        bot.analyzer.analyze.return_value=SimpleNamespace(step=None)
        reader=Mock()
        reader.words.return_value=[]
        task=Affairs(bridge,bot,Mock(),plan or Plan('peak',1,10,daily_activity=True),reader)
        if ledger is not None:task.ledger=ledger
        return task,bridge,bot

    def run_cafe(self,*,mode,frame,ignore_first_exit=False,brew_error=None):
        ledger,book,journal=account(10)
        state={'frame':frame}
        clicks=[]
        bridge=Mock()
        bridge.h=42
        bridge.owner=('owner',1)
        bridge.config.baseline=(1280,720)
        bridge.config.aspect_tolerance=0.01
        bridge.check=Mock(return_value=True)
        bridge.last_background=True
        bridge.raw.side_effect=lambda:state['frame']
        bridge.grab.side_effect=lambda:state['frame']
        bridge.stop.wait.return_value=False
        counts={'receipt_exit':0}
        def click(point,**kwargs):
            clicks.append(point)
            if point==(640,554):
                state['frame']=CLAIM
            elif point==(864,660):
                state['frame']=RECEIPT
            elif point==(469,660):
                counts['receipt_exit']+=1
                if ignore_first_exit and counts['receipt_exit']==1:
                    return None
                state['frame']=MENU
            elif point==(1230,42):
                state['frame']=MENU
        bridge.click.side_effect=click
        bot=Mock()
        bot.analyzer=Mock()
        bot.analyzer.analyze.return_value=SimpleNamespace(step=None)
        if brew_error is not None:
            bot._run_session.side_effect=brew_error
        elif mode=='settlement':
            bot._run_session.side_effect=_SettlementVisible()
        else:
            bot._run_session.return_value=0
        route=SimpleNamespace(
            h=42,cam=Mock(),stop=Mock(),valid=lambda:True,
            plan=dv.Plan(background=True,cursor_sync=True,mouse_guard=True),
            book=Ledger(dv.Plan()),job=SimpleNamespace(ledger=ledger),
            reader=Mock(),note=Mock())
        route.reader.words.return_value=[]
        with patch('coffee.core.load_config',return_value=Mock()), \
                patch('coffee.Bridge',return_value=bridge), \
                patch('affairs.CafeBot',return_value=bot), \
                patch.object(Affairs,'enter',return_value='peak'), \
                patch('affairs.bill',side_effect=lambda *args:Bill(80,5,8,10,10000,True)), \
                patch('affairs.digits',return_value='10000'), \
                patch('affairs.balance',return_value=70), \
                patch('account_vision.read_uid',return_value='first'), \
                patch('screen.read_only',return_value=False), \
                patch('affairs.time.monotonic',side_effect=count(0,.25)):
            spent=roam.run_coffee(route)
        return spent,ledger,route,clicks,counts

    def test_old_results_are_rejected_before_score_continue_or_extra_start(self):
        cases=(('claim',CLAIM,[]),('receipt',RECEIPT,[]),
               ('score',SCORE,[]),('failed_score',FAILED_SCORE,[]),
               ('failed',FAILED,[]),('skip_pending',DIALOG,
                [('确定要放弃本次奖励吗',630,298),('确认',762,478)]),
              ('playing',canvas(),[]))
        for stage,frame,words in cases:
            with self.subTest(stage=stage), patch('screen.read_only',return_value=False):
                ledger,book,journal=account(10)
                task,bridge,bot=self.task(ledger=ledger)
                bridge.grab.return_value=frame
                task.v.words.return_value=words
                if stage=='playing':
                    bot.analyzer.analyze.return_value=SimpleNamespace(step='step1')
                task.continue_score=Mock(side_effect=AssertionError('old score advanced'))
                task.collect=Mock(side_effect=AssertionError('old result collected'))
                with self.assertRaises(CafeDailyBlocked) as info:
                    task.run()
                self.assertTrue(info.exception.final)
                self.assertFalse(resilience.should_retry(info.exception))
                bridge.click.assert_not_called()
                task.continue_score.assert_not_called()
                task.collect.assert_not_called()
                self.assertIsNone(ledger.pending)
                self.assertEqual(ledger.spent('leisure'),0)

    def test_brew_retryable_error_recaptures_score_and_collects_once(self):
        spent,ledger,route,clicks,counts=self.run_cafe(
            mode='brew',frame=SCORE,
            brew_error=core.StepTimeout('步骤切换超时：当前仍停留在 step2。'))
        self.assertEqual(spent,10)
        self.assertEqual(clicks.count((640,554)),1)
        self.assertEqual(clicks.count((864,660)),1)
        self.assertNotIn((414,659),clicks)
        self.assertEqual((ledger.pending,ledger.spent('leisure')),(None,10))
        self.assertTrue(ledger.completed('coffee'))
        self.assertEqual(route.book.leisure,10)

    def test_brew_retryable_error_without_settlement_refuses(self):
        with self.assertRaises(CafeDailyBlocked) as info:
            self.run_cafe(mode='brew',frame=canvas(),
                          brew_error=core.StepTimeout('启动超时：没有识别到任何步骤。'))
        self.assertTrue(info.exception.final)
        self.assertFalse(resilience.should_retry(info.exception))

    def test_brew_nonretryable_errors_are_not_swallowed(self):
        for error in (core.AbortRequested('已停止咖啡工坊'),
                      core.BotError('工坊按键异常')):
            with self.subTest(error=type(error).__name__):
                ledger,book,journal=account(10)
                task,bridge,bot=self.task(ledger=ledger)
                task.enter=Mock(return_value='peak')
                bot._run_session.side_effect=error
                with patch('screen.read_only',return_value=False):
                    with self.assertRaises(type(error)):
                        task.run()
                bridge.click.assert_not_called()
                self.assertEqual(ledger.spent('leisure'),0)
                self.assertIsNone(ledger.pending)

    def test_payment_failure_is_not_retried_or_counted(self):
        ledger,book,journal=account(10)
        task,bridge,bot=self.task(ledger=ledger)
        task.enter=Mock(return_value='peak')
        task.finish_session=Mock(return_value=('claim',None))
        task.read_bill=Mock(return_value=Bill(80,5,8,10,10000,True))
        task.pay_and_verify=Mock(side_effect=RuntimeError('未确认到账'))
        with patch('screen.read_only',return_value=False):
            with self.assertRaises(LeisureLedgerError) as info:
                task.run()
        self.assertTrue(info.exception.final)
        self.assertFalse(resilience.should_retry(info.exception))
        task.pay_and_verify.assert_called_once()
        self.assertEqual(ledger.pending,('leisure',10))
        self.assertEqual((task.done,task.spent),(0,0))

    def test_receipt_exit_is_retried_once_only_after_verified_payment(self):
        spent,ledger,route,clicks,counts=self.run_cafe(
            mode='settlement',frame=CLAIM,ignore_first_exit=True)
        self.assertEqual(spent,10)
        self.assertEqual(clicks.count((864,660)),1)
        self.assertEqual(clicks.count((469,660)),2)
        self.assertEqual((ledger.pending,ledger.spent('leisure')),(None,10))
        self.assertTrue(ledger.completed('coffee'))

        with self.assertRaises(ReviewRequired) as info:
            self.run_cafe(mode='receipt',frame=RECEIPT)
        self.assertTrue(info.exception.final)

    def test_score_blank_retry_is_limited_to_one_in_both_input_modes(self):
        for background in (True,False):
            with self.subTest(background=background):
                ledger,book,journal=account(10)
                plan=Plan('peak',1,30,daily_activity=True,retry_cursor=True)
                task,bridge,bot=self.task(ledger=ledger,plan=plan,
                                          background=background)
                bridge.grab.return_value=SCORE
                task.result_click('score',(640,554))
                self.assertEqual(bridge.click.call_count,2)
                self.assertEqual([c.args[0] for c in bridge.click.call_args_list],
                                 [(640,554),(640,554)])
                self.assertIn('retry_check',bridge.click.call_args_list[1].kwargs)
