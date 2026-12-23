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

    def test_paid_coffee_keeps_reserve_and_tracks_more_than_15_rounds(self):
        q,p=self.q,self.p
        q.j.order=['coffee']
        q.j.paid=True
        p.cafe_claim.setChecked(True)
        p.cafe_mode.setCurrentIndex(1)
        p.cafe_reserve.setValue(30)
        self.assertTrue(q.start())
        plan=self.coffee.call_args.args[1]
        self.assertEqual((plan.rounds,plan.reserve,plan.budget),(None,30,270))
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
        self.assertEqual((plan.budget,plan.max_starts),(300,60))
        self.assertTrue(self.coffee.call_args.kwargs['mouse_guard'])
        p.coffee_done('空闲行程剩余 2 点，不足 5 点，已停止 · 已开局 1 次 · 通关 1 次 · 消耗 10/300 点空闲行程')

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
        self.assertTrue(args[2] and args[3] and p.hotel_active)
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
        with patch.object(handoff,'exit_step',side_effect=events),patch.object(handoff.hotel_entry,'travel') as travel:
            handoff.navigate(self.route,'coffee',True,'tier')
        self.assertEqual(self.route.click.call_args_list,[call(*point) for _,point in events[:-1]])
        travel.assert_called_once_with(self.route)

    def test_unrelated_confirmation_is_never_accepted(self):
        with patch.object(handoff,'exit_step',return_value=('confirm_skip',(745,432))):
            with self.assertRaises(RuntimeError):handoff.return_world(self.route,'coffee',True)
        self.route.click.assert_not_called()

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
