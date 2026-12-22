from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import gc
import unittest
from PySide6.QtCore import QCoreApplication,QEvent
from unittest.mock import patch
import app
import update_ui
from task_plan import Journal,command,due,success


class Schedule(unittest.TestCase):
    def test_multiple_weekdays_persist_and_never_repeat_a_slot(self):
        with TemporaryDirectory() as folder:
            at=datetime(2026,12,21,8,30)
            j=Journal(Path(folder))
            j.anchor,j.mode,j.weekdays=at,'每周',(0,2,6)
            self.assertTrue(j.scheduled(at))
            j=Journal(Path(folder))
            self.assertEqual(j.weekdays,(0,2,6))
            for n in range(8):
                self.assertEqual(j.scheduled(at+timedelta(days=n)),n in (2,6,7))

    def test_insertions_survive_restart_without_repeating_completed_items(self):
        with TemporaryDirectory() as root:
            folder=Path(root)
            j=Journal(folder)
            j.order=['coffee','hotel']
            j.begin()
            j.dispatch()
            j.insert_next('daily')
            self.assertEqual(j.pending,['coffee','daily','hotel'])
            j.advance()
            j.dispatch()
            j.advance()
            j=Journal(folder)
            with self.assertRaises(ValueError):j.insert_next('daily')
            with self.assertRaises(ValueError):j.insert_next('coffee')
            self.assertEqual(j.dispatch(),'hotel')
            j.advance()
            self.assertEqual(Journal(folder).extra,[])
            self.assertEqual(j.order,['coffee','hotel'])

    def test_windows_and_restarts(self):
        at=datetime(2026,12,20,18,30)
        with TemporaryDirectory() as folder:
            j=Journal(Path(folder))
            j.mode='每周'
            j.anchor=at
            self.assertFalse(j.scheduled(at-timedelta(minutes=1)))
            self.assertTrue(j.scheduled(at))
            restored=Journal(Path(folder))
            self.assertFalse(restored.scheduled(at+timedelta(seconds=10)))
            self.assertFalse(restored.scheduled(at+timedelta(days=1)))
            self.assertFalse(restored.scheduled(at+timedelta(days=7,minutes=1)))
            self.assertTrue(restored.scheduled(at+timedelta(days=14)))
            self.assertFalse(restored.scheduled(at+timedelta(days=7)))
            self.assertTrue(due('每天',at,at+timedelta(days=2),''))
            self.assertFalse(due('仅一次',at,at+timedelta(days=2),''))

    def test_no_replay_on_relaunch_or_corrupt_file(self):
        with TemporaryDirectory() as folder:
            j=Journal(Path(folder))
            j.order=['daily','vine']
            j.begin()
            self.assertEqual(j.dispatch(),'daily')
            restored=Journal(Path(folder))
            self.assertEqual(restored.active,'daily')
            with self.assertRaises(ValueError):restored.dispatch()
            with self.assertRaises(ValueError):restored.begin()
            restored.advance()
            self.assertEqual(Journal(Path(folder)).dispatch(),'vine')
            j.path.write_text('{',encoding='utf8')
            self.assertTrue(Journal(Path(folder)).blocked)

    def test_commands(self):
        for task in ('daily','coffee','vine','hotel','queue'):
            self.assertEqual(command(['--task',task]).budget,0)
        for args in ('--task=x','--daily --coffee','--task hotel --budget 10','--coffee --coffee-claim',
                     '--task queue --budget 120','--daily --coffee-mode daily','--task vine --budget 7',
                     '--coffee --coffee-rounds=0','--daily --budget=300','--daily --oops'):
            with self.assertRaises(ValueError):command(args.split())
        self.assertEqual(command(['--coffee','--coffee-budget=10','--coffee-claim']).budget,10)
        self.assertFalse(success('vine','竞秘失败 · 已开局 1 次 · 通关 0 次'))
        self.assertFalse(success('daily','已停止'))

    def test_manager_catalog_and_arguments(self):
        for i,key in enumerate(('daily','coffee','hotel','vine','queue'),1):
            args=command(f'-t {i} -e --headless -r 1920x1080'.split())
            self.assertEqual((args.task,args.budget,args.exit,args.headless),(key,0,True,True))
            self.assertEqual(command(['-t',str(i),'-e']).task,key)
        self.assertEqual(command(['--task','DailyTask','--exit']).task,'daily')
        self.assertFalse(command(['--task','coffee']).exit)
        for bad in ('-t 0 -e','-t 6 -e','-t -1 -e','-t 1 -e -r abc','-e','-t 1 --coffee',
                    '-t 1 --close-game','-t 5 -e --close-game','-t 2 -e --dispatch'):
            with self.assertRaises(ValueError):command(bad.split())

    def test_update_channels(self):
        entries=[dict(version=x) for x in ('v0.2.8','v0.2.11','v0.2.12','v0.2.13-beta.1','broken')]
        with patch.object(update_ui.pyappify,'app_version','v0.2.11'):
            self.assertEqual(update_ui.newer_entries(entries),entries[2:3])
            self.assertEqual(update_ui.newer_entries(entries,True),[entries[3],entries[2]])


class Dispatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=app.QApplication.instance() or app.QApplication([])

    def setUp(self):
        folder=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('app.CONFIG',folder))
        self.enterContext(patch('app.Worker.loop'))
        self.enterContext(patch('app.locate',return_value=0))
        self.locate=self.enterContext(patch('automation_ui.locate',return_value=0))
        self.identity=self.enterContext(patch('automation_ui.game_identity',side_effect=lambda h:(h,77,100)))
        # Closing a top-level Qt window only hides it. Dispose it before the
        # next setTheme walks QFluentWidgets' weak widget registry.
        gc.collect()
        self.p=p=app.Panel()
        def dispose():
            p.close()
            p.deleteLater()
            QCoreApplication.sendPostedEvents(p,QEvent.Type.DeferredDelete)
        self.addCleanup(dispose)
        p.timer.stop()
        p.window_monitor.stop()
        self.q=p.suite
        self.daily=self.enterContext(patch.object(p.daily,'begin',return_value=True))
        self.coffee=self.enterContext(patch.object(p.coffee,'start'))

    def test_manager_vine_no_shop(self):
        self.q.command(command(['-t','4','-e','--no-shop']))
        plan=self.coffee.call_args.args[1]
        self.assertFalse(plan.shop or plan.claim or plan.budget)
        self.p.coffee_done('已达到开局次数 · 已开局 1 次 · 通关 1 次')
        self.assertEqual(self.q.command_result,'')

    def test_manual_daily_rotation_and_legacy_plan(self):
        p=self.p
        p.combat_mode.setCurrentIndex(1)
        data=self.q.plans.snapshot()
        self.assertEqual(self.q.plans.check(data)['widgets']['combat_mode'],'rotation')
        del data['widgets']['combat_mode']
        self.assertEqual(self.q.plans.check(data)['widgets']['combat_mode'],'simple')
        p.daily_spend.setChecked(True)
        p.daily_auto_combat.setChecked(True)
        p.start_daily()
        self.assertTrue(self.daily.call_args.args[0].assume_combat)
        self.assertTrue(p.daily.rotation_plan['instances'])
        self.assertTrue(p.daily.rotation_plan['plans']['cinderella']['adaptive'])

    def test_manager_daily_inherits_combat_setting(self):
        self.p.buttons['assume_combat'].setChecked(True)
        self.p.daily_spend.setChecked(True)
        self.p.daily_auto_combat.setChecked(True)
        self.q.command(command('-t 1 -e --headless --budget 60'.split()))
        plan=self.daily.call_args.args[0]
        self.assertTrue(plan.auto_combat and plan.assume_combat)
        self.assertFalse(plan.verify_combat)
        self.assertEqual(plan.budget,60)

    def test_manager_daily_exit_once(self):
        p=self.p
        p.daily_estate.setChecked(False)
        p.daily_rewards.setChecked(True)
        p.daily_spend.setChecked(True)
        p.managed_task=True
        self.q.command(command('-t 1 -e --headless --dispatch --close-game --budget 0'.split()))
        plan=self.daily.call_args.args[0]
        self.assertTrue(plan.exit_after and plan.estate and plan.rewards)
        self.assertFalse(plan.budget or plan.coffee or plan.consumable)
        p.daily.close_assistant=True
        with patch.object(p,'close') as close:
            p.entry_done('日常结束 · 共领奖 0 次')
            close.assert_not_called()
        self.assertEqual(self.q.command_result,'')
        self.assertFalse(p.daily_estate.isChecked())
        self.q.command(command(['-t','1','-e']))
        plan=self.daily.call_args.args[0]
        self.assertFalse(plan.exit_after or plan.estate)

    def test_manager_results(self):
        q,p=self.q,self.p
        q.command(command(['-t','1','-e']))
        self.assertTrue(q.running)
        self.assertIsNone(q.command_result)
        p.entry_done('日常结束 · 共领奖 0 次')
        self.assertEqual(q.command_result,'')
        q.command(command(['-t','2','-e']))
        p.coffee_done('工坊异常')
        self.assertIn('工坊异常',q.command_result)
        q.command(command(['-t','4','-e']))
        self.assertTrue(q.command_result)
        self.assertFalse(q.running)
        self.assertEqual(q.j.pending,['coffee'])

    def test_managed_hotel_requires_unattended_options(self):
        q,p=self.q,self.p
        p.buttons['hotel_route'].setChecked(False)
        q.command(command(['-t','3','-e']))
        self.assertIn('选卡和过门',q.command_result)
        self.assertFalse(q.running or q.j.pending)
        for k in ('hotel_start','hotel_route','auto_combat','hotel_return'):
            p.buttons[k].setChecked(True)
        p.worker.cancel_setup()
        p.managed_task=True
        q.command(command(['-t','3','-e']))
        self.assertTrue(p.worker.cfg['managed_task'])
        p.halt('旅馆已暂停 · 战斗设置未核对')
        self.assertIn('未核对',q.command_result)
        self.assertEqual(q.j.pending,['hotel'])

    def test_manager_preflight_checks_entire_queue_before_dispatch(self):
        q,p=self.q,self.p
        for k in ('hotel_start','hotel_route','auto_combat','hotel_return'):
            p.buttons[k].setChecked(True)
        p.worker.cancel_setup()
        check=command(['-t','5','--check-config'])
        self.assertTrue(check.headless and check.exit)
        q.j.order=['daily','hotel']
        p.hotel_choices['hotel_level'].setCurrentIndex(0)
        self.assertIn('指定关卡',q.command_problem(check))
        q.command(command(['-t','5','--headless']))
        self.assertIn('指定关卡',q.command_result)
        self.daily.assert_not_called()
        self.assertFalse(q.j.pending or q.running)
        p.hotel_choices['hotel_level'].setCurrentIndex(1)
        self.assertEqual(q.command_problem(check),'')
        q.j.pending=['daily']
        self.assertIn('未完成',q.command_problem(check))

    def test_manager_preserves_stall_reason(self):
        q,p=self.q,self.p
        q.command(command(['-t','1','-e']))
        q.last_signal-=301
        q.watchdog(0)
        p.entry_done('已停止')
        self.assertIn('五分钟',q.command_result)
        self.assertEqual(q.j.pending,['daily'])

    def test_queue_order_world_and_zero_budget(self):
        q,p=self.q,self.p
        q.choice.setCurrentIndex(q.choice.findData('coffee'))
        q.change('add')
        q.change(-1)
        q.save()
        self.assertEqual(q.j.order,['coffee','daily'])
        q.change(1)
        q.save()
        p.daily_spend.setChecked(True)
        p.cafe_claim.setChecked(True)
        self.assertTrue(q.start())
        plan=self.daily.call_args.args[0]
        self.assertEqual(plan.budget,0)
        self.assertFalse(plan.coffee or plan.consumable or plan.exit_after)
        p.entry_done('日常结束 · 共领奖 0 次')
        q.world(False)
        self.coffee.assert_not_called()
        q.world(True)
        self.assertEqual(self.coffee.call_args.args[1].budget,0)
        p.coffee_done('已完成 1 局')
        self.assertFalse(q.running or q.j.pending)
        self.assertTrue(p.daily_spend.isChecked())

    def test_only_inserted_task_runs_without_spending_after_world_check(self):
        q,p=self.q,self.p
        q.j.order=['coffee','hotel']
        q.j.paid=True
        p.daily_spend.setChecked(True)
        p.daily_coffee.setChecked(True)
        p.daily_food.setChecked(True)
        q.start()
        q.choice.setCurrentIndex(q.choice.findData('daily'))
        q.insert_next()
        self.assertEqual(p.queue_pill.text(),'排队 2')
        self.assertIn('每日任务 → 希尔伯特旅馆',p.queue_pill.toolTip())
        self.assertEqual(q.j.active,'coffee')
        p.coffee_done('已完成 1 局')
        q.world(False)
        self.daily.assert_not_called()
        q.world(True)
        plan=self.daily.call_args.args[0]
        self.assertFalse(plan.budget or plan.coffee or plan.consumable)
        self.assertEqual(q.limit('hotel',60),60)
        p.entry_done('日常结束 · 共领奖 0 次')
        q.pause()

    def test_no_replay_after_failed_paid_task(self):
        q,p=self.q,self.p
        q.start(cli=command(['--task=daily','--budget=60']))
        self.assertEqual(self.daily.call_args.args[0].budget,60)
        p.entry_done('账单未核对')
        self.assertFalse(q.running)
        self.assertEqual(q.j.active,'daily')
        p.start_daily()
        self.daily.assert_called_once()
        q.resume()
        self.assertEqual(self.daily.call_args.args[0].budget,0)
        p.entry_done('日常结束 · 共领奖 0 次')
        self.assertFalse(q.j.pending)

    def test_hotel_to_vine(self):
        q,p=self.q,self.p
        q.j.order=['hotel','vine']
        p.buttons['hotel_claim'].setChecked(True)
        p.vine_claim.setChecked(True)
        q.start()
        self.assertTrue(p.hotel_active)
        self.assertFalse(p.worker.cfg['hotel_claim'])
        timer=p.worker.room_timer
        timer.observe(7,10,door=True)
        timer.observe(7,11,door=True)
        p.halt('已退房并返回大世界')
        self.assertIsNone(p.worker.room_timer)
        self.assertIn('第 7 间 1 次',q.plans.detail_report.text())
        self.assertTrue(q.running)
        self.assertFalse(p.hotel_active)
        q.world(True)
        self.assertTrue(p.vine_active)
        self.assertFalse(self.coffee.call_args.args[1].claim)
        p.coffee_done('已达到开局次数 · 已开局 1 次 · 通关 1 次')
        self.assertFalse(q.j.pending)

    def test_pause_at_task_boundary(self):
        q,p=self.q,self.p
        q.j.order=['daily','coffee','hotel']
        q.start()
        q.choice.setCurrentIndex(q.choice.findData('hotel'))
        q.prioritize()
        self.assertIn('希尔伯特旅馆 → 咖啡工坊',p.queue_pill.toolTip())
        q.pause()
        p.entry_done('日常结束 · 共领奖 0 次')
        self.assertFalse(q.running)
        self.assertTrue(p.queue_pill.isHidden())
        self.assertTrue(p.elapsed_label.isHidden())
        self.assertEqual(q.j.pending,['hotel','coffee'])
        q.resume()
        self.assertFalse(p.queue_pill.isHidden())
        p.power()
        q.world(True)
        self.assertFalse(p.hotel_active)

    def test_mixed_goals_keep_full_budget_after_manual_weekly_selection(self):
        from daily import Ledger
        from daily_vision import Bill
        q,p=self.q,self.p
        p.daily_spend.setChecked(True)
        p.daily_group.setCurrentIndex(p.daily_group.findText('重案回顾'))
        q.goals.add_goal('告别与焚毁',target=3,remaining=3)
        q.goals.add_goal('实战锻炼',target=1,remaining=3)
        q.goals._set_enabled(True)
        p.daily_budget.setValue(210)
        self.assertIn('实战锻炼',p.daily_fee.text())
        p.start_daily()
        plan=self.daily.call_args.args[0]
        self.assertEqual(plan.total_budget,210)
        p.daily.book=book=Ledger(plan)
        book.check_weekly(3)
        for available in (220,160,100):
            book.reserve(Bill(available,60,1,1))
            book.settle((60,1))
        self.assertTrue(book.advance())
        book.reserve(Bill(40,30,1,2))
        book.settle((30,1))
        p.entry_done('日常结束 · 共领奖 4 次')
        self.assertEqual([g.remaining for g in q.goals.goals],[0,3])
        self.assertEqual(q.goals.last_spent,210)
        self.assertTrue(q.goals.needs_recheck)

    def test_goal_confirmation_and_deduction(self):
        q,p=self.q,self.p
        p.daily_spend.setChecked(True)
        q.goals.enabled=True
        q.goals.add_goal('行装整顿','狼王的狩猎',target=100,actual=60,drop=10,remaining=2)
        p.start_daily()
        self.assertEqual(self.daily.call_args.args[0].budget,120)
        p.daily.book.confirmed=30
        p.entry_done('日常结束 · 共领奖 1 次')
        self.assertTrue(q.goals.needs_recheck)
        self.assertEqual(q.goals.goals[0].remaining,2)
        p.start_daily()
        self.assertEqual(self.daily.call_args.args[0].budget,0)
        p.entry_done('日常结束 · 共领奖 0 次')
