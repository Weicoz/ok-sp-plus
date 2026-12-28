"""Offline integration tests for handoffs and durable queue recovery."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,call,patch

import numpy as np
from PySide6.QtWidgets import QMessageBox
import queue_handoff as handoff
from task_plan import Journal,command,TASKS
from queue_ledger import BY_BALANCE
from tests import test_task_plan


class Durable(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.j=Journal(self.root)
        self.j.order=['coffee','daily']
        self.j.begin()
        self.j.dispatch()
        self.ledger=self.j.accounts.open('coffee',{'leisure':10})

    def test_partial_receipt_cannot_be_replayed(self):
        ledger=self.ledger
        ledger.reserve('leisure',10)
        j=Journal(self.root)
        self.assertEqual(j.accounts.pending,('coffee','leisure',10))
        with self.assertRaises(ValueError):j.advance(skipped=True)
        with self.assertRaises(ValueError):j.accounts.open('coffee',{'leisure':10})
        j.accounts.settle(True)
        j=Journal(self.root)
        current=j.accounts.open('coffee',{'leisure':0})
        self.assertEqual((current.rounds,current.spent('leisure')),(1,10))
        with self.assertRaises(RuntimeError):current.reserve('leisure',2)
        j.advance()
        with self.assertRaises(RuntimeError):current.checkpoint('不应出现')
        self.assertEqual(Journal(self.root).exit_from,'coffee')

    def test_no_debit_on_failed_write_or_invalid_amount(self):
        for args in [('item',1),('leisure',0),('leisure',True),('leisure',11)]:
            with self.assertRaises(RuntimeError):self.ledger.reserve(*args)
        self.ledger.reserve('leisure',2)
        with patch('task_plan.atomic_write_text',side_effect=OSError('full')):
            with self.assertRaises(RuntimeError):self.ledger.commit('leisure',2)
        self.assertTrue(self.j.blocked)
        self.assertEqual(self.ledger.rounds,0)
        self.assertEqual(self.ledger.spent('leisure'),0)
        self.assertEqual(Journal(self.root).accounts.pending,('coffee','leisure',2))

    def test_malformed_bill_is_blocked(self):
        data=json.loads(self.j.path.read_text('utf8'))
        data['accounts']['pending']=['coffee','energy',1]
        self.j.path.write_text(json.dumps(data),'utf8')
        self.assertTrue(Journal(self.root).blocked)

    def test_reopened_ledger_cannot_reuse_unused_authorization(self):
        self.ledger.reserve('leisure',2)
        self.ledger.commit('leisure',2)
        j=Journal(self.root)
        current=j.accounts.open('coffee',{'leisure':10})
        self.assertEqual((current.spent('leisure'),current.rounds),(2,1))
        with self.assertRaises(RuntimeError):current.reserve('leisure',2)
        self.assertIsNone(Journal(self.root).accounts.pending)

    def test_round_limit_blocks_a_second_payment_even_with_budget(self):
        for key,mode in [('vine','repeat'),('coffee','daily')]:
            with self.subTest(key=key),TemporaryDirectory() as folder:
                j=Journal(Path(folder))
                j.begin(key)
                j.dispatch()
                ledger=j.accounts.open(key,{'leisure':10},dict(mode=mode,rounds=1))
                ledger.reserve('leisure',5)
                ledger.commit('leisure',5)
                with self.assertRaises(RuntimeError):ledger.reserve('leisure',5)
                self.assertEqual(ledger.rounds,1)
                self.assertIsNone(ledger.pending)

    def test_resumed_vine_loss_adds_a_hold_even_if_the_round_was_counted(self):
        from queue_ledger import VINE_LOSS_STEP
        j=Journal(self.root/'vine-resume')
        j.begin('vine',managed_free=True)
        j.dispatch()
        ledger=j.accounts.open('vine',{'leisure':0},dict(mode='repeat',rounds=1))
        step='完成第1局'
        ledger.checkpoint(step)
        with patch.object(j,'save',wraps=j.save) as save:
            ledger.checkpoint(step,vine_loss=True)
            ledger.checkpoint(step,vine_loss=True)
            save.assert_called_once_with()
        restored=Journal(j.path.parent)
        self.assertTrue(restored.accounts.vine_loss_pending)
        steps=restored.accounts.rows['vine']['steps']
        self.assertEqual((steps.count(step),steps.count(VINE_LOSS_STEP)),(1,1))
        self.assertEqual(ledger.rounds,1)
        self.assertFalse(ledger.can_exit_vine_loss('竞秘失败'))
        self.assertFalse(restored.can_resume_managed(command('-t 4 -e --budget 0'.split())))

    def test_completed_task_cannot_reappear_as_pending_on_restart(self):
        self.j.advance()
        data=json.loads(self.j.path.read_text('utf8'))
        data['pending'].insert(0,'coffee')
        self.j.path.write_text(json.dumps(data),'utf8')
        self.assertTrue(Journal(self.root).blocked)

    def test_report_does_not_mix_limits(self):
        self.ledger.reserve('leisure',4)
        self.ledger.commit('leisure',4)
        self.j.advance()
        self.j.dispatch()
        other=self.j.accounts.open('daily',dict(leisure=10,energy=60,item=1))
        for res,n in [('leisure',10),('energy',30),('item',1)]:
            other.reserve(res,n)
            other.commit(res,n)
        with self.assertRaises(RuntimeError):other.reserve('leisure',2)
        self.assertEqual(other.rounds,0)
        line=Journal(self.root).accounts.report(TASKS).splitlines()[0]
        for value in ('精力 30','空闲行程 14','绿色消耗品 1'):self.assertIn(value,line)


class Flow(unittest.TestCase):
    setUpClass=classmethod(test_task_plan.Dispatch.setUpClass.__func__)
    setUp=test_task_plan.Dispatch.setUp

    def test_manual_daily_explains_queue_block_without_leaving_tasks(self):
        q,p=self.q,self.p
        q.j.order=['daily']
        q.j.begin()
        q.j.dispatch()
        p.daily_spend.setChecked(True)
        with patch.object(p,'switchTo') as switch:
            p.start_daily()
            self.assertIn('运行与恢复',p.daily_status.text())
            q.j.accounts.open('daily',{'energy':60}).reserve('energy',30)
            p.start_daily()
            self.assertIn('资源与账单',p.daily_status.text())
            self.assertEqual(q.j.accounts.pending,('daily','energy',30))
            q.j.blocked=True
            p.start_daily()
            self.assertIn('queue.json',p.daily_status.text())
            switch.assert_not_called()
        self.daily.assert_not_called()
        self.assertEqual(q.j.active,'daily')

    def test_manual_vine_stays_on_task_until_queue_reviewed(self):
        q,p=self.q,self.p
        q.j.order=['vine']
        q.j.begin()
        q.j.dispatch()
        with patch.object(p,'switchTo') as switch:
            p.vine_go.click()
            switch.assert_not_called()
            self.assertIn('运行与恢复',p.vine_status.text())
            self.assertIn('红藤秘弈',p.events.item(0).text())
            self.assertIn('红藤秘弈未启动',p.status.text())
            self.assertIn('红藤秘弈未启动',p.summary.text())
            q.j.accounts.open('vine',{'leisure':5}).reserve('leisure',5)
            p.vine_go.click()
            self.assertIn('资源与账单',p.vine_status.text())
            self.assertEqual(q.j.accounts.pending,('vine','leisure',5))
            q.j.blocked=True
            p.vine_go.click()
            self.assertIn('queue.json',p.vine_status.text())
            switch.assert_not_called()
        self.assertEqual(q.j.active,'vine')
        self.coffee.assert_not_called()
        self.assertFalse(p.brewing)
        self.assertFalse(p.vine_active)

    def test_manual_vine_starts_without_pending_queue(self):
        self.p.vine_go.click()
        self.coffee.assert_called_once()
        self.assertTrue(self.p.vine_active)
        self.p.coffee_done('测试结束')

    def test_vine_advice_also_stays_on_task_until_queue_reviewed(self):
        q,p=self.q,self.p
        q.j.order=['vine']
        q.j.begin()
        q.j.dispatch()
        with patch.object(p,'switchTo') as switch:
            p.vine_tip.click()
            switch.assert_not_called()
            self.assertIn('运行与恢复',p.vine_status.text())
        self.coffee.assert_not_called()
        self.assertFalse(p.vine_active)
        self.assertEqual(q.j.active,'vine')

    def test_manual_coffee_stays_on_task_until_queue_reviewed(self):
        q,p=self.q,self.p
        q.j.order=['coffee']
        q.j.begin()
        q.j.dispatch()
        with patch.object(p,'switchTo') as switch:
            p.brew.click()
            switch.assert_not_called()
            self.assertIn('运行与恢复',p.fee_hint.text())
            self.assertIn('咖啡工坊未启动',p.status.text())
            self.assertIn('咖啡工坊未启动',p.summary.text())
            self.assertIn('咖啡工坊',p.events.item(0).text())
            q.j.accounts.open('coffee',{'leisure':5}).reserve('leisure',5)
            p.brew.click()
            self.assertIn('资源与账单',p.fee_hint.text())
            self.assertEqual(q.j.accounts.pending,('coffee','leisure',5))
            q.j.blocked=True
            p.brew.click()
            self.assertIn('queue.json',p.fee_hint.text())
            switch.assert_not_called()
        self.coffee.assert_not_called()
        self.assertFalse(p.brewing)
        self.assertEqual(q.j.active,'coffee')

    def test_manual_hotel_stays_on_task_until_queue_reviewed(self):
        q,p=self.q,self.p
        q.j.order=['hotel']
        q.j.begin()
        q.j.dispatch()
        with patch.object(p,'switchTo') as switch:
            p.hotel_go.click()
            switch.assert_not_called()
            self.assertIn('运行与恢复',p.hotel_status.text())
            self.assertIn('希尔伯特旅馆未启动',p.status.text())
            self.assertIn('希尔伯特旅馆未启动',p.summary.text())
            self.assertIn('希尔伯特旅馆',p.events.item(0).text())
            q.j.accounts.open('hotel',{'energy':60}).reserve('energy',30)
            p.hotel_go.click()
            self.assertIn('资源与账单',p.hotel_status.text())
            self.assertEqual(q.j.accounts.pending,('hotel','energy',30))
            q.j.blocked=True
            p.hotel_go.click()
            self.assertIn('queue.json',p.hotel_status.text())
            switch.assert_not_called()
        self.assertFalse(p.hotel_active)
        self.assertEqual(q.j.active,'hotel')

    def transfer(self,previous):
        q=self.q
        self.locate.return_value=42
        with patch('automation_ui.Handoff') as new:
            job=new.return_value
            job.h=42
            job.thread.is_alive.return_value=False
            job.stop.is_set.return_value=False
            job.error=''
            job.verified=True
            q.transfer(42)
            job.thread.start.assert_called_once()
            self.assertEqual(new.call_args.args[1],previous)
            q.transfer(42)
            self.assertIsNone(q.handoff)
            return new.call_args.args

    def unpaid_game(self,*,enabled=True,following=True,already_lost=False):
        from tests.test_vine_takeover import Run,screen
        q,p=self.q,self.p
        p.vine_enter.setChecked(True)
        p.vine_claim.setChecked(False)
        p.vine_rounds.setValue(1)
        q.j.order=['vine','coffee'] if following else ['vine']
        q.j.skip_vine_loss=enabled
        self.assertTrue(q.start())
        self.assertTrue(p.vine_active)
        frames=[] if already_lost else [screen('begin','foe')]
        game=Run(*frames,screen('loss','loss_continue'),rounds=1)
        game.ledger=q.ledger
        game.v.words.return_value=[('回合6/14',600,260)]
        message=game.run()
        self.assertIn('保留结算页',message)
        return message

    def test_only_current_unpaid_defeat_can_reach_permitted_handoff(self):
        q,p=self.q,self.p
        text=self.unpaid_game()
        self.assertTrue(q.ledger.can_exit_vine_loss(text))
        p.coffee_done(text)
        self.assertEqual((q.j.active,q.j.exit_from,q.j.pending),('','vine',['coffee']))
        self.assertEqual(q.j.cycles.history[-1][4],'跳过')
        self.assertEqual(Journal(q.j.path.parent).pending,['coffee'])
        self.locate.return_value=42
        with patch('automation_ui.Handoff') as new:
            q.transfer(42)
            new.return_value.thread.start.assert_called_once()
            self.assertIs(new.return_value.skip_vine_loss,True)
            self.assertFalse(p.brewing)
            q.interrupt()
            self.assertFalse(q.vine_loss_exit)

    def test_without_consent_vine_loss_pauses_before_handoff(self):
        self.p.coffee_done(self.unpaid_game(enabled=False))
        self.assertFalse(self.q.running)
        self.assertEqual(self.q.j.active,'vine')
        self.assertEqual(self.q.j.pending,['vine','coffee'])

    def test_lone_vine_task_never_discards_results(self):
        self.p.coffee_done(self.unpaid_game(following=False))
        self.assertFalse(self.q.running or self.q.vine_loss_exit)
        self.assertEqual(self.q.j.pending,['vine'])

    def test_prior_defeat_or_error_cannot_authorize_handoff(self):
        text=self.unpaid_game(already_lost=True)
        self.assertFalse(self.q.ledger.can_exit_vine_loss(text))
        self.p.coffee_done(text)
        self.assertEqual(self.q.j.active,'vine')
        self.assertFalse(self.q.running)

    def test_unpaid_loss_never_overrides_stop_or_a_changed_message(self):
        text=self.unpaid_game()
        self.assertFalse(self.q.ledger.can_exit_vine_loss('事务停止 · '+text))
        self.p.coffee.stop.set()
        self.p.coffee_done(text)
        self.assertEqual(self.q.j.active,'vine')
        self.assertFalse(self.q.running or self.q.vine_loss_exit)

    def test_manager_cannot_count_the_same_defeat_twice_or_claim_success(self):
        from tests.test_vine_takeover import Run,screen
        q,p=self.q,self.p
        p.vine_claim.setChecked(False)
        p.vine_retry.setChecked(False)
        p.vine_rounds.setValue(3)
        args=command('-t 4 -e --budget 0 --no-shop'.split())
        q.command(args)
        game=Run(screen('begin','foe'),screen('loss','loss_continue'),retry_loss=False,rounds=3)
        game.ledger=q.ledger
        p.coffee_done(game.run())
        self.assertFalse(q.running)
        self.assertEqual(game.ledger.rounds,1)
        saved=Journal(q.j.path.parent)
        self.assertTrue(saved.accounts.vine_loss_pending)
        self.assertFalse(saved.can_resume_managed(args))
        with self.assertRaisesRegex(ValueError,'失败奖励已保留'):
            saved.accounts.open('vine',{'leisure':0})
        q.command(args)
        self.assertIn('核对后跳过',q.command_result)
        q.resume()
        self.assertEqual(self.coffee.call_count,1)
        self.assertFalse(q.running)
        q.skip()
        self.assertFalse(q.j.active or q.j.pending or q.j.accounts.vine_loss_pending)

    def test_single_round_defeat_survives_manager_relaunch(self):
        j=self.q.j
        j.begin('vine',managed_free=True)
        j.dispatch()
        ledger=j.accounts.open('vine',{'leisure':0},dict(mode='repeat',rounds=1))
        with patch.object(j,'save',wraps=j.save) as save:
            ledger.checkpoint('完成第1局',vine_loss=True)
            save.assert_called_once_with()
        restored=Journal(j.path.parent)
        self.assertTrue(restored.accounts.vine_loss_pending)
        self.assertFalse(restored.can_resume_managed(command('-t 4 -e --budget 0'.split())))
        self.assertFalse(restored.blocked)

    def test_approved_retry_releases_hold_only_on_next_game(self):
        from tests.test_vine_takeover import Run,screen
        j=self.q.j
        j.begin('vine')
        j.dispatch()
        ledger=j.accounts.open('vine',{'leisure':0},dict(mode='repeat',rounds=2))
        options=screen('loss','loss_again','loss_reward','chest')
        game=Run(screen('begin','foe'),options,screen('begin','foe'),options,rounds=2)
        game.ledger=ledger
        seen=[]
        click=game.click
        def record(*args,**kw):
            seen.append(Journal(j.path.parent).accounts.vine_loss_pending)
            click(*args,**kw)
        game.click=record
        msg=game.run()
        self.assertEqual(seen,[False,True,False])
        self.assertTrue(ledger.can_exit_vine_loss(msg))
        self.assertTrue(Journal(j.path.parent).accounts.vine_loss_pending)
        self.assertEqual(ledger.rounds,2)

    def test_paid_coffee_keeps_reserve_and_tracks_more_than_15_rounds(self):
        q,p=self.q,self.p
        q.j.order=['coffee']
        q.j.paid=True
        p.cafe_claim.setChecked(True)
        p.cafe_mode.setCurrentIndex(1)
        p.cafe_reserve.setValue(30)
        self.assertTrue(q.start())
        plan=self.coffee.call_args.args[1]
        self.assertEqual((plan.rounds,plan.reserve,plan.budget),(None,30,BY_BALANCE))
        q.ledger.checkpoint('完成第101局')
        self.assertEqual(q.ledger.rounds,101)
        self.assertEqual(Journal(q.j.path.parent).accounts.rows['coffee']['options']['reserve'],30)
        p.coffee_done('已核对 101 局')

    def test_paid_vine_uses_available_leisure_and_guard_by_default(self):
        q,p=self.q,self.p
        q.j.order=['vine']
        q.j.paid=True
        p.vine_claim.setChecked(True)
        p.vine_rounds.setValue(0)
        self.assertTrue(q.start())
        plan=self.coffee.call_args.args[1]
        self.assertTrue(plan.auto_shares)
        self.assertTrue(plan.until_empty)
        self.assertIsNone(plan.max_starts)
        self.assertEqual(q.ledger.caps['leisure'],BY_BALANCE)
        self.assertTrue(self.coffee.call_args.kwargs['mouse_guard'])
        p.coffee_done('空闲行程剩余 2 点，不足 5 点，已停止 · 已开局 1 次 · 通关 1 次 · 消耗 10 点空闲行程')

    def test_paid_cli_vine_keeps_an_explicit_budget_above_old_bound(self):
        q,p=self.q,self.p
        self.assertTrue(q.start(cli=command(['--task=vine','--budget=550'])))
        plan=self.coffee.call_args.args[1]
        self.assertEqual((plan.budget,plan.max_starts),(550,110))
        self.assertFalse(plan.until_empty)
        self.assertEqual(q.ledger.caps['leisure'],550)
        p.coffee_done('已用完体力预算')

    def test_toolbar_counts_only_waiting_tasks_and_excludes_handoff_time(self):
        p,q=self.p,self.q
        p.vine_enter.setChecked(True)
        q.j.order=['daily','coffee','vine']
        self.assertTrue(q.start())
        self.assertEqual(p.queue_pill.text(),'排队 2')
        self.assertIn('咖啡工坊 → 红藤秘弈',p.queue_pill.toolTip())
        self.assertNotIn('每日任务',p.queue_pill.toolTip())
        last=q.last_signal
        with patch('app.time.monotonic',return_value=q.attempt[1]+65):
            p.refresh_power()
        self.assertEqual(p.elapsed_label.text(),'01:05')
        # A fresh Windows runner may have an uptime near the next binary
        # boundary. Keep real partial seconds floored, including right below it.
        with patch.object(q,'attempt',('daily',63.2,q.attempt[2])):
            for elapsed,label in ((64.999,'01:04'),(65,'01:05'),(3600,'01:00:00')):
                with patch('app.time.monotonic',return_value=63.2+elapsed):
                    p.refresh_elapsed()
                    self.assertEqual(p.elapsed_label.text(),label)
        self.assertEqual(q.last_signal,last)
        p.entry_done('日常结束 · 共领奖 0 次')
        self.assertTrue(p.elapsed_label.isHidden())
        self.assertEqual(p.queue_pill.text(),'排队 2')
        self.transfer('daily')
        self.assertEqual(p.elapsed_label.text(),'00:00')
        self.assertEqual(p.queue_pill.text(),'排队 1')
        self.assertIn('红藤秘弈',p.queue_pill.toolTip())
        p.coffee_done('已完成 1 局')
        self.transfer('coffee')
        self.assertTrue(p.queue_pill.isHidden())
        self.assertIn('红藤秘弈',p.elapsed_label.toolTip())
        p.coffee_done('已达到开局次数 · 已开局 1 次 · 通关 1 次')
        self.assertTrue(p.elapsed_label.isHidden())

    def test_four_tasks_use_exit_pages_and_hotel_navigation(self):
        p,q=self.p,self.q
        for name in ('hotel_start','hotel_route','hotel_return'):p.buttons[name].setChecked(True)
        p.hotel_choices['hotel_level'].setCurrentIndex(1)
        p.vine_enter.setChecked(True)
        q.j.order=['daily','coffee','hotel','vine']
        q.j.skip_coffee=True
        self.assertTrue(q.start())
        p.entry_done('日常结束 · 共领奖 0 次')
        self.transfer('daily')
        self.assertTrue(p.brewing)
        p.coffee_done('已完成 1 局')
        args=self.transfer('coffee')
        self.assertFalse(args[2])  # A completion string cannot authorize discarding a reward.
        self.assertTrue(args[3] and p.hotel_active)
        p.halt('已退房并返回大世界')
        self.transfer('hotel')
        self.assertTrue(p.vine_active)
        p.coffee_done('已达到开局次数 · 已开局 1 次 · 通关 1 次')
        j=Journal(q.j.path.parent)
        self.assertEqual(list(j.accounts.rows),j.order)
        self.assertFalse(j.active or j.pending or q.running)

    def test_unconfigured_hotel_does_not_abandon_coffee_claim(self):
        q,p=self.q,self.p
        q.j.order=['coffee','hotel']
        q.j.skip_coffee=True
        q.start()
        p.coffee_done('已完成 1 局')
        with patch('automation_ui.Handoff') as new:
            q.transfer(42)
            new.assert_not_called()
        self.assertFalse(q.running)
        self.assertEqual(q.j.exit_from,'coffee')
        self.assertIn('指定关卡',q.state.text())

    def test_four_tasks_restart_with_a_pending_charge_and_resume_unpaid(self):
        p,q=self.p,self.q
        q.j.order=['daily','coffee','hotel','vine']
        q.j.paid=True
        p.daily_spend.setChecked(True)
        p.daily_budget.setValue(60)
        p.cafe_claim.setChecked(True)
        p.vine_claim.setChecked(True)
        p.vine_enter.setChecked(True)
        for name in ('hotel_start','hotel_route','hotel_return','hotel_claim'):
            p.buttons[name].setChecked(True)
        p.hotel_choices['hotel_level'].setCurrentIndex(1)
        q.start()
        q.ledger.checkpoint('estate')
        q.ledger.reserve('energy',30)
        p.entry_done('游戏断线')
        q.j=Journal(q.j.path.parent)
        q.resume()
        self.daily.assert_called_once()
        with patch('automation_ui.QMessageBox.question',return_value=QMessageBox.Yes):
            q.reconcile(True)
        q.j=Journal(q.j.path.parent)
        q.resume()
        self.assertEqual(self.daily.call_args.args[0].budget,0)
        self.assertTrue(q.ledger.completed('estate'))
        self.assertEqual(q.ledger.spent('energy'),30)
        p.entry_done('日常结束 · 共领奖 0 次')
        self.transfer('daily')
        self.assertEqual(self.coffee.call_args.args[1].budget,0)
        p.coffee_done('已完成 1 局')
        q.pause()
        q.j=Journal(q.j.path.parent)
        q.resume()
        self.assertTrue(q.resume_transfer)
        self.transfer('coffee')
        self.assertFalse(p.worker.cfg['hotel_claim'])
        p.halt('已退房并返回大世界')
        self.transfer('hotel')
        self.assertFalse(self.coffee.call_args.args[1].claim)
        p.coffee_done('已达到开局次数 · 已开局 1 次 · 通关 1 次')
        j=Journal(q.j.path.parent)
        self.assertFalse(j.pending or j.active or j.blocked)
        self.assertEqual([row['spent'] for row in j.accounts.rows.values()],[{'energy':30},{},{},{}])

    def test_unconfirmed_charge_blocks_all_queue_shortcuts(self):
        q,p=self.q,self.p
        q.start(cli=command(['--coffee','--coffee-mode=peak','--coffee-rounds=3','--budget=20']))
        q.ledger.reserve('leisure',10)
        p.coffee_done('已完成 1 局')
        q.j=Journal(q.j.path.parent)
        q.resume()
        q.skip()
        q.clear()
        self.assertFalse(q.running)
        self.assertEqual(q.j.active,'coffee')
        with patch('automation_ui.QMessageBox.question',return_value=QMessageBox.Yes):
            q.reconcile(True)
        q.resume()
        plan=self.coffee.call_args.args[1]
        self.assertEqual((plan.mode,plan.rounds,plan.budget,q.ledger.rounds),('peak',3,0,1))
        p.coffee_done('已完成 3 局')

    def test_hotel_disconnect_reopens_only_an_existing_stay(self):
        q,p=self.q,self.p
        q.j.order=['hotel']
        q.start()
        q.ledger.checkpoint('已发起旅馆入住')
        q.watchdog(0)
        q.missing_since-=31
        q.watchdog(0)
        self.assertFalse(q.running or p.hotel_active)
        p.hotel_choices['hotel_level'].setCurrentIndex(1)
        q.j=Journal(q.j.path.parent)
        q.resume()
        self.assertTrue(self.transfer('')[4])
        self.assertTrue(p.worker.cfg['queue_resume_stay'])
        self.assertFalse(p.worker.cfg['hotel_claim'])
        p.power()

    def test_stuck_task_preserves_progress(self):
        p,q=self.p,self.q
        q.start()
        q.ledger.checkpoint('estate')
        q.progress('等待游戏画面')
        q.last_signal-=301
        q.progress('等待游戏画面')
        q.watchdog(42)
        self.assertTrue(p.daily.stop.is_set())
        p.entry_done('已停止')
        self.assertEqual(Journal(q.j.path.parent).accounts.rows['daily']['steps'],['estate'])
        self.assertFalse(q.running)

    def test_only_verified_hotel_rechecks_renew_the_watchdog(self):
        from time import monotonic
        from hotel import Hotel
        p,q=self.p,self.q
        self.locate.return_value=42
        q.j.order=['hotel']
        q.start()
        w=p.worker
        h=w.run_hotel=Hotel(w.hotel_chest,w.hotel_checkout)
        w.run_target=(42,(42,77,100))
        q.ledger.checkpoint('已发起旅馆入住')
        q.last_signal-=295
        old=q.last_signal
        with (patch('automation_ui.read_only',return_value=False),
              patch.object(w.thread,'is_alive',return_value=True) as alive,
              patch.object(w,'same_target',return_value=True),patch.object(w,'retry_pause')):
            w.pause_hotel(w.version,'route','核对同一房间',h,q.ledger,42)
            self.assertGreater(q.last_signal,old)
            self.assertFalse(q.recent)
            q.watchdog(42)
            self.assertTrue(q.running and p.hotel_active)
            q.last_signal-=1
            last=q.last_signal
            def beat(version=w.version,ledger=q.ledger,age=0):
                w.hotel_retry.emit((version,ledger,w.run_target,monotonic()-age))
                self.assertEqual(q.last_signal,last)
            beat(version=w.version-1)
            beat(ledger=object())
            beat(age=301)
            with patch.object(q.j.accounts,'pending',('hotel','energy',60)):
                beat()
            h.bill=(q.ledger,60)
            beat()
            h.bill=None
            self.locate.return_value=0
            beat()
            self.locate.return_value=42
            self.identity.side_effect=lambda hwnd:(hwnd,77,101)
            beat()
            self.identity.side_effect=lambda hwnd:(hwnd,77,100)
            alive.return_value=False
            beat()
        q.last_signal-=301
        q.watchdog(42)
        self.assertFalse(q.running or p.hotel_active)
        self.assertTrue(Journal(q.j.path.parent).accounts.rows['hotel']['steps'])

    def test_changed_window_cannot_start_next_task(self):
        q,p=self.q,self.p
        q.j.order=['daily','coffee']
        q.start()
        p.entry_done('日常结束 · 共领奖 0 次')
        with patch('automation_ui.Handoff') as new:
            q.transfer(10)
            new.return_value.thread.is_alive.return_value=True
            new.return_value.h=10
            q.transfer(11)
            new.return_value.stop.set.assert_called_once()
        self.coffee.assert_not_called()
        self.assertFalse(q.running)
        self.assertEqual(q.j.pending,['coffee'])

    def test_skip_survives_restart_without_bypassing_world_check(self):
        q,p=self.q,self.p
        q.j.order=['coffee','daily']
        q.j.skip_coffee=True
        q.start()
        p.coffee_done('未核实领取结果')
        q.skip()
        q.j=Journal(q.j.path.parent)
        q.resume()
        self.assertTrue(q.awaiting)
        self.daily.assert_not_called()
        self.transfer('manual')
        self.assertEqual(self.daily.call_args.args[0].budget,0)
        p.entry_done('日常结束 · 共领奖 0 次')

    def test_reused_handle_between_tasks_requires_explicit_resume(self):
        q,p=self.q,self.p
        self.locate.return_value=42
        q.j.order=['daily','coffee']
        q.j.paid=True
        p.cafe_claim.setChecked(True)
        q.start()
        p.entry_done('日常结束 · 共领奖 0 次')
        self.identity.side_effect=lambda h:(h,77,200)
        with patch('automation_ui.Handoff') as new:
            q.transfer(42)
            new.assert_not_called()
        self.assertFalse(q.running)
        self.assertEqual(Journal(q.j.path.parent).exit_from,'daily')
        self.coffee.assert_not_called()
        q.resume()
        self.transfer('daily')
        self.assertEqual(self.coffee.call_args.args[1].budget,0)
        p.coffee_done('已完成 1 局')

    def test_replaced_process_stops_active_hotel_without_waiting_for_timeout(self):
        q,p=self.q,self.p
        self.locate.return_value=42
        q.j.order=['hotel']
        q.start()
        q.ledger.checkpoint('已发起旅馆入住')
        self.identity.side_effect=lambda h:(h,88,200)
        q.watchdog(42)
        self.assertFalse(q.running or p.hotel_active)
        self.assertEqual(Journal(q.j.path.parent).active,'hotel')


class ExitPages(unittest.TestCase):
    def setUp(self):
        self.route=Mock()
        self.route.stable.side_effect=lambda read,*args,**kw:read(None)

    def test_real_page_templates(self):
        from tests.test_coffee_takeover import reward,dialog
        from tests.test_vine_entry import world_frame
        from tests.test_vine_takeover import screen
        reader=Mock()
        reader.words.return_value=[('是否放弃奖励',635,324),('确定',745,443)]
        for frame,source,expected in [
                (reward(),'coffee',('skip',(414,659))),
                (dialog(),'coffee',('confirm_skip',(745,443))),
                (world_frame(),'coffee',('world',())),
                (screen('success','received','retry','leave'),'vine',('receipt',(467,659))),
                (screen('loss','received','retry','leave'),'vine',('receipt',(467,659))),
                (screen('game_title','difficulty','start'),'vine',('selection',())),
                (screen('success','chest','claim','skip'),'vine',None)]:
            if frame.ndim==2:frame=np.repeat(frame[:,:,None],3,axis=2)
            self.assertEqual(handoff.exit_step(frame,reader,source,True),expected)

    def test_failed_capture_initialization_cannot_approve_handoff(self):
        job=handoff.Handoff(11,'coffee',False,'',False,True,False)
        with patch.object(handoff.pythoncom,'CoInitializeEx',side_effect=RuntimeError('failed')):
            job.run()
        self.assertFalse(job.verified)
        self.assertEqual(job.error,'failed')

    def test_tall_coffee_handoff_reads_reward_without_authorizing_skip(self):
        import cv2
        import daily
        from affairs import T,gray720,service_screen
        from tests.test_coffee_takeover import reward
        from tests.test_vine_entry import paste
        from viewport import Viewport,task_frame

        def sample(w,h,*,fee=True):
            source=reward()
            if fee:paste(source,T['fee'],*T['xy_fee'])
            base=round(w*9/16)
            scaled=cv2.resize(source,(w,base))
            raw=np.full((h,w),31,np.uint8)
            a,b=round(245*base/720),round(553*base/720)
            # A small native offset inside the normal template search area
            # puts the top of the chest in the compressed HUD band.
            for start,end,offset in ((0,a,0),(a,b,(h-base)//2-3),(b,base,h-base)):
                raw[start+offset:end+offset]=scaled[start:end]
            return cv2.cvtColor(raw,cv2.COLOR_GRAY2BGR)

        reader=Mock()
        reader.words.return_value=[]
        def capture(native,previous):
            job=handoff.Handoff(11,previous,False,'',False,True,False)
            frames=[]
            def observe(route,*args,**kwargs):
                route.valid=lambda *_:True
                route.cam.grab.return_value=native
                frames.append(route.frame())
                self.assertEqual(route.shape,Viewport.detect(native))
            with (patch.object(handoff,'locate',return_value=11),
                  patch.object(handoff,'read_only',return_value=False),
                  patch.object(handoff,'game_identity',return_value=(21,22)),
                  patch.object(handoff,'navigate',side_effect=observe),
                  patch.object(daily,'owner',return_value=21),patch.object(daily,'Capture'),
                  patch.object(daily,'Vision',return_value=reader),
                  patch.object(daily.w,'GetForegroundWindow',return_value=45)):
                job.run()
            self.assertTrue(job.verified,job.error)
            return frames[0]
        for w,h in ((1500,937),(1920,1200),(2560,1600)):
            with self.subTest(size=(w,h)):
                raw=sample(w,h)
                original=task_frame(Viewport.detect(raw).frame(raw))
                self.assertEqual(service_screen(gray720(original)),'settling')
                self.assertTrue(np.array_equal(capture(raw,'daily'),original))
                candidate=capture(raw,'coffee')
                self.assertTrue(np.array_equal(candidate[580:],original[580:]))
                self.assertEqual(service_screen(gray720(candidate)),'claim')
                self.assertEqual(handoff.exit_step(candidate,reader,'coffee',False),('manual',()))
                self.assertEqual(handoff.exit_step(candidate,reader,'coffee',True),('skip',(414,659)))
                dimmed=raw//2
                self.assertIsNone(handoff.exit_step(capture(dimmed,'coffee'),reader,'coffee',True))
                missing=sample(w,h,fee=False)
                self.assertTrue(np.array_equal(capture(missing,'coffee'),
                                               task_frame(Viewport.detect(missing).frame(missing))))

    def test_only_coffee_claim_allows_skipping(self):
        frame=np.zeros((720,1280,3),dtype=np.uint8)
        with patch.object(handoff.dv,'navigation',return_value=''),patch.object(handoff,'active',return_value=False) as fight, \
                patch.object(handoff.affairs,'service_screen',return_value='claim'),patch.object(handoff.affairs,'can_skip_exit',return_value=True):
            self.assertEqual(handoff.exit_step(frame,None,'coffee',False)[0],'manual')
            self.assertEqual(handoff.exit_step(frame,None,'coffee',True),('skip',(414,659)))
            self.assertIsNone(handoff.exit_step(frame,None,'daily',True))
            fight.return_value=True
            self.assertIsNone(handoff.exit_step(frame,None,'coffee',True))

    def test_hotel_verifies_settings_before_travel_but_never_in_room(self):
        self.route.stable.side_effect=['world','inside','world','world']
        events=[]
        self.route.setup.side_effect=lambda name:events.append(name)
        with patch.object(handoff.hotel_entry,'travel',side_effect=lambda route:events.append('传送')):
            handoff.navigate(self.route,'',False,'tier',True,verify_combat=True)
            self.assertEqual(events,['旅馆','传送'])
            handoff.navigate(self.route,'',False,'tier',True,verify_combat=True)
            self.assertEqual(events,['旅馆','传送'])
            handoff.navigate(self.route,'',False,'tier',True,verify_combat=False)
            self.route.setup.side_effect=RuntimeError('核对失败')
            with self.assertRaises(RuntimeError):
                handoff.navigate(self.route,'',False,'tier',True,verify_combat=True)
            self.assertEqual(events,['旅馆','传送','传送'])

    def test_skip_then_leave_then_hotel(self):
        events=[('skip',(414,659)),('confirm_skip',(745,432)),('cafe',(1230,42)),('leave_cafe',(754,427)),('world',())]
        def click(point,check):
            self.assertEqual(check(None),point)
        self.route.coffee_click.side_effect=click
        reads=[item for item in events[:-1] for _ in range(2)]+events[-1:]
        with patch.object(handoff,'exit_step',side_effect=reads),patch.object(handoff.hotel_entry,'travel') as travel:
            handoff.navigate(self.route,'coffee',True,'tier')
        self.assertEqual([c.args[0] for c in self.route.coffee_click.call_args_list],
                         [point for _,point in events[:-1]])
        self.route.click.assert_not_called()
        travel.assert_called_once_with(self.route)

    def test_unrelated_confirmation_is_never_accepted(self):
        with patch.object(handoff,'exit_step',return_value=('confirm_skip',(745,432))):
            with self.assertRaises(RuntimeError):handoff.return_world(self.route,'coffee',True)
        self.route.click.assert_not_called()
        self.route.coffee_click.assert_not_called()

    def test_coffee_cannot_reuse_skip_permission_after_pause_or_transfer_recovery(self):
        from tests.test_coffee_takeover import reward
        image=np.repeat(reward()[:,:,None],3,axis=2)
        self.route.stable.side_effect=lambda read,*a,**kw:read(image)
        for skip,resume,paused in ((True,True,False),(True,False,True),('False',False,False)):
            with self.subTest(skip=skip,resume=resume,paused=paused):
                self.route.job.paused=paused
                with self.assertRaisesRegex(RuntimeError,'保留咖啡奖励'):
                    handoff.navigate(self.route,'coffee',skip,False,resume_transfer=resume)
        self.route.coffee_click.assert_not_called()
        self.route.click.assert_not_called()

    def test_coffee_pause_between_skip_and_confirmation_revokes_exit(self):
        from tests.test_coffee_takeover import reward,dialog
        self.route.job.paused=False
        self.route.reader.words.return_value=[('是否放弃奖励',635,324),('确定',745,443)]
        def observe(read,*a,**kw):
            if self.route.coffee_click.called:
                self.route.job.paused=True
                return read(np.repeat(dialog()[:,:,None],3,axis=2))
            return read(np.repeat(reward()[:,:,None],3,axis=2))
        self.route.stable.side_effect=observe
        with self.assertRaisesRegex(RuntimeError,'保留咖啡奖励'):
            handoff.return_world(self.route,'coffee',True)
        self.assertEqual(self.route.coffee_click.call_count,1)
        self.assertEqual(self.route.coffee_click.call_args.args[0],(414,659))

    def test_exit_checks_the_current_screen_even_when_the_frame_is_fresh(self):
        import daily
        from viewport import Viewport
        from types import SimpleNamespace
        dialog=[('结束经营',640,276),('是否退出咖啡工坊？',636,352),('返回',526,427),('退出',754,427)]
        other=[('提示',640,276),('是否返回登录界面？',636,352),('取消',526,427),('确认',754,427)]
        image=np.full((720,1280,3),32,np.uint8)
        for background in (True,False):
            for before,after in ((other,None),(dialog,other),(dialog,dialog)):
                with self.subTest(background=background,before=before,after=after):
                    route=object.__new__(daily.Route)
                    route.h=20
                    route.shape=Viewport(720,1280)
                    route.plan=daily.dv.Plan(background=True,cursor_sync=True,mouse_guard=True)
                    route.epoch=0
                    route.reader=Mock()
                    route.reader.words.side_effect=[before,after,after]
                    route.valid=lambda:True
                    route.wait=Mock()
                    route.frame=Mock(return_value=image)
                    route.last_background=background
                    pressed=[]
                    def send(h,move,seen,cfg,*args):
                        if not cfg['refresh']():return False
                        pressed.append(seen.point)
                        return True
                    win=SimpleNamespace(GetForegroundWindow=lambda:0 if background else route.h)
                    with patch.object(daily,'w',win),patch.object(daily,'perform',send), \
                         patch.object(daily,'background_input',send):
                        route.stamp=daily.clock()
                        if after==dialog:
                            route.leave_cafe()
                            self.assertEqual(pressed,[(1508,854)])
                        else:
                            with self.assertRaises(RuntimeError):route.leave_cafe()
                            self.assertFalse(pressed)

    def test_tall_cafe_exit_matches_a_single_layout_and_clicks_observed_label(self):
        from viewport import Viewport
        # Independent observations from centre-anchored markers through the
        # viewport warp, including the odd number of spare rows at 1500x937.
        reader=Mock()
        for w,h,heading,buttons in ((1280,800,300,422),(1500,937,300,422),
                                    (1920,1200,300,421),(2560,1600,300,422),(1600,1200,314,417)):
            with self.subTest(size=(w,h)):
                raw=np.full((h,w,3),30,np.uint8)
                layout=Viewport.detect(raw)
                frame=raw[:720,:1280]
                rows=[('结束经营',640,heading),('是否退出咖啡工坊？',636,352),
                      ('返回',526,buttons),('退出',751,buttons)]
                reader.words.return_value=rows
                self.assertIsNone(handoff.dv.cafe_exit_dialog(reader,frame))
                result=handoff.exit_step(frame,reader,'coffee',False,layout=layout)
                self.assertEqual(result,('leave_cafe',(751,buttons)))
                x,y=layout.point(*(c*2 for c in result[1]))
                base=round(w*9/16)
                self.assertAlmostEqual(x,751*w/1280,delta=1)
                self.assertAlmostEqual(y,427*base/720+(h-base)//2,delta=3)
                for wrong in (rows[:-1],rows+[('确认',754,427)],rows[:3]+[('支付',751,buttons)],
                              rows[:3]+[('退出',751,buttons+12)],rows[:2]+[('退出',526,buttons),rows[3]]):
                    reader.words.return_value=wrong
                    self.assertIsNone(handoff.dv.cafe_exit_dialog(reader,frame,layout))

    def test_manual_skip_never_discards_pending_reward(self):
        from tests.test_coffee_takeover import reward
        frame=np.repeat(reward()[:,:,None],3,axis=2)
        self.assertIsNone(handoff.exit_step(frame,None,'manual',True))

    def test_arrival_before_dispatch_does_not_repeat_travel(self):
        with patch.object(handoff,'exit_step',return_value=None), \
                patch.object(handoff,'active',return_value=False), \
                patch.object(handoff.hotel_entry,'at_desk',return_value=True), \
                patch.object(handoff.hotel_entry,'travel') as travel:
            handoff.navigate(self.route,'coffee',False,'tier',resume_transfer=True)
        travel.assert_not_called()
        self.route.click.assert_not_called()
        self.route.send.assert_not_called()

    def test_vine_waits_for_persistent_selector_before_using_close(self):
        for page in ('hero','selection'):
            with self.subTest(page=page):
                self.route.reset_mock()
                def stable(read,*args,**kwargs):
                    for _ in range(4):
                        result=read(None)
                        if result:return result
                    raise RuntimeError('timeout')
                self.route.stable.side_effect=stable
                frames=[(page,())]*3+[('world',())]
                with patch.object(handoff,'exit_step',side_effect=frames), \
                     patch.object(handoff,'monotonic',side_effect=[0,.2,1.6]), \
                     patch.object(handoff.return_navigation,'observe',return_value=('close',(1230,42))) as observe:
                    self.assertEqual(handoff.return_world(self.route,'vine',False),'world')
                self.route.send.assert_called_once_with('menu')
                observe.assert_called_once()
                self.route.home.assert_not_called()
                self.route.click.assert_called_once()
                self.assertEqual(self.route.click.call_args.args,(1230,42))
                verify=self.route.click.call_args.kwargs['nav_check']
                with patch.object(handoff,'exit_step',return_value=('world',())):
                    self.assertIsNone(verify(None))

    def test_vine_does_not_repeat_escape_or_guess_close(self):
        with patch.object(handoff,'exit_step',return_value=('hero',())), \
             patch.object(handoff,'monotonic',side_effect=[0,2]), \
             patch.object(handoff.return_navigation,'observe',return_value=('esc',())):
            def stable(read,*a,**kw):
                result=read(None)
                if result:return result
                raise RuntimeError('timeout')
            self.route.stable.side_effect=stable
            with self.assertRaisesRegex(RuntimeError,'timeout'):
                handoff.return_world(self.route,'vine',False)
        self.route.send.assert_called_once_with('menu')
        self.route.home.assert_not_called()

    def test_vine_back_to_world(self):
        events=[('receipt',(467,659)),('selection',()),('hero',()),('world',())]
        with patch.object(handoff,'exit_step',side_effect=events):
            handoff.navigate(self.route,'vine',False,'')
        self.route.click.assert_called_once_with(467,659)
        self.assertEqual(self.route.send.call_args_list,[call('menu'),call('menu')])
