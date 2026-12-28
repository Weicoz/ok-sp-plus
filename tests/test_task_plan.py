from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import gc
import json
import unittest
from PySide6.QtCore import QCoreApplication,QEvent
from unittest.mock import patch
import app
import update_ui
from task_plan import Journal,command,due,success


class Schedule(unittest.TestCase):
    def test_no_shop_covers_insertions_and_repeats_but_not_new_runs(self):
        folder=Path(self.enterContext(TemporaryDirectory()))
        j=Journal(folder)
        j.order=['vine']
        j.cycles.options['repeat']=2
        j.begin(no_shop=True)
        self.assertTrue(Journal(folder).no_shop)
        j.insert_next('coffee')
        for task in ('coffee','vine','vine'):
            j=Journal(folder)
            self.assertTrue(j.no_shop)
            self.assertEqual(j.dispatch(),task)
            j.advance()
        self.assertFalse(j.no_shop or Journal(folder).no_shop)
        j.begin('vine')
        self.assertFalse(Journal(folder).no_shop)

    def test_old_queue_skips_shop_but_rotation_does_not_inherit_a_command(self):
        folder=Path(self.enterContext(TemporaryDirectory()))
        j=Journal(folder)
        j.begin('vine')
        data=json.loads(j.path.read_text(encoding='utf8'))
        del data['no_shop']
        j.path.write_text(json.dumps(data),encoding='utf8')
        j=Journal(folder)
        self.assertFalse(j.blocked)
        self.assertTrue(j.no_shop)
        j.dispatch()
        j.advance(skipped=True)
        plan=dict(order=['vine'],cycles=dict(repeat=1,interval=0,cooldown=0))
        j.begin_rotation([dict(name='方案',phone='123****4567',uid='1000000001',plan=plan)])
        self.assertFalse(Journal(folder).no_shop)
        data=json.loads(j.path.read_text(encoding='utf8'))
        del data['no_shop']
        j.path.write_text(json.dumps(data),encoding='utf8')
        restored=Journal(folder)
        self.assertFalse(restored.blocked or restored.no_shop)
        for invalid in (0,None,'false'):
            j.path.write_text(json.dumps(dict(data,no_shop=invalid)),encoding='utf8')
            self.assertTrue(Journal(folder).blocked)

    def test_free_dispatch_recovery_requires_same_manager_and_unmodified_queue(self):
        request=command('-t 1 -e'.split())
        with TemporaryDirectory() as root:
            folder=Path(root)
            j=Journal(folder)
            j.begin('daily')
            self.assertFalse(Journal(folder).can_resume_managed(request))
            j=Journal(folder/'managed')
            j.begin('daily',managed_free=True)
            self.assertTrue(Journal(j.path.parent).can_resume_managed(request))
            j.dispatch()
            self.assertTrue(Journal(j.path.parent).can_resume_managed(request))
            for args in ('-t 1','-t 2 -e','-t 5 -e','-t 1 -e --budget 30'):
                self.assertFalse(j.can_resume_managed(command(args.split())))
            j.insert_next('coffee')
            self.assertFalse(Journal(j.path.parent).can_resume_managed(request))

    def test_free_marker_never_overrides_a_spending_ledger(self):
        with TemporaryDirectory() as root:
            j=Journal(Path(root))
            request=command('-t 1 -e'.split())
            j.begin('daily',managed_free=True)
            j.dispatch()
            ledger=j.accounts.open('daily',{'energy':60})
            self.assertFalse(Journal(j.path.parent).can_resume_managed(request))
            ledger.reserve('energy',30)
            self.assertFalse(Journal(j.path.parent).can_resume_managed(request))
            ledger.commit('energy',30)
            self.assertFalse(Journal(j.path.parent).can_resume_managed(request))

    def test_free_marker_requires_a_complete_journal_and_a_stopped_worker(self):
        with TemporaryDirectory() as root:
            j=Journal(Path(root))
            request=command('-t 1 -e --headless'.split())
            j.begin('daily',managed_free=True)
            j.dispatch()
            j.accounts.open('daily',{'energy':0}).checkpoint('estate')
            self.assertFalse(j.can_resume_managed(request))
            self.assertTrue(Journal(j.path.parent).can_resume_managed(request))
            snapshot=json.loads(j.path.read_text(encoding='utf8'))
            for field in ('accounts','cycles'):
                with self.subTest(field=field):
                    broken=snapshot.copy()
                    del broken[field]
                    j.path.write_text(json.dumps(broken),encoding='utf8')
                    restored=Journal(j.path.parent)
                    self.assertTrue(restored.blocked)
                    self.assertFalse(restored.can_resume_managed(request))
                    with self.assertRaises(OSError):restored.save()
                    self.assertEqual(json.loads(j.path.read_text(encoding='utf8')),broken)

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
                     '-t 1 -e --budget 0 --budget=30','-t 2 -e --coffee-budget=0 --coffee-budget 20',
                     '-t 2 -e --budget 0 --coffee-budget 20',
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

    def test_no_shop_survives_manager_and_manual_recovery_until_completion(self):
        q,p=self.q,self.p
        folder=q.j.path.parent
        q.command(command('-t 4 -e --no-shop --budget 0'.split()))
        p.coffee_done('用户中断')
        q.j=Journal(folder)
        q.show_plan()
        self.assertIn('跳过桌边购买和刷新',q.state.text())
        q.command(command('-t 4 -e'.split()))
        self.assertEqual(self.coffee.call_count,2)
        self.assertFalse(self.coffee.call_args.args[1].shop)
        p.coffee_done('用户中断')
        q.j=Journal(folder)
        q.resume()
        self.assertEqual(self.coffee.call_count,3)
        self.assertFalse(self.coffee.call_args.args[1].shop)
        p.coffee_done('已达到开局次数 · 已开局 1 次 · 通关 1 次')
        q.command(command('-t 4 -e'.split()))
        self.assertEqual(self.coffee.call_count,4)
        self.assertTrue(self.coffee.call_args.args[1].shop)
        p.coffee_done('用户中断')

    def test_no_shop_tightened_only_on_actual_dispatch_and_clear_resets_it(self):
        q,p=self.q,self.p
        folder=q.j.path.parent
        q.command(command('-t 4 -e'.split()))
        p.coffee_done('用户中断')
        q.j=Journal(folder)
        original=q.j.path.read_bytes()
        with patch.object(p,'close'),patch('app.command_log'):
            self.assertEqual(app.run_managed(self.qt,p,command('-t 4 --no-shop --check-config'.split())),0)
        self.assertEqual(q.j.path.read_bytes(),original)
        self.assertFalse(q.j.no_shop)
        q.command(command('-t 4 -e --no-shop'.split()))
        self.assertFalse(self.coffee.call_args.args[1].shop)
        self.assertTrue(Journal(folder).no_shop)
        p.coffee_done('用户中断')
        q.j=Journal(folder)
        q.clear()
        self.assertFalse(q.j.no_shop or Journal(folder).no_shop)

    def test_no_shop_save_error_prevents_dispatch(self):
        q=self.q
        q.j.begin('vine',managed_free=True)
        with patch('task_plan.atomic_write_text',side_effect=OSError('模拟写入失败')):
            q.command(command('-t 4 -e --no-shop'.split()))
        self.assertTrue(q.j.blocked and q.command_result)
        self.coffee.assert_not_called()

    def test_no_shop_reaches_later_queue_item_after_restart(self):
        q,p=self.q,self.p
        p.vine_enter.setChecked(True)
        q.j.order=['coffee','vine']
        q.command(command('-t 5 -e --no-shop'.split()))
        self.assertEqual(q.j.active,'coffee')
        p.coffee_done('已完成 1 局')
        q.interrupt()
        q.j=Journal(q.j.path.parent)
        q.resume()
        q.world(True)
        self.assertEqual(q.j.active,'vine')
        plan=self.coffee.call_args.args[1]
        self.assertFalse(plan.shop or plan.claim or plan.budget)
        p.coffee_done('用户中断')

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

    def test_daily_budget_opt_in_and_explicit_override(self):
        from daily import Ledger
        p,q=self.p,self.q
        p.daily_spend.setChecked(True)
        p.daily_budget.setValue(210)
        p.daily_rewards.setChecked(True)
        p.daily_coffee.setChecked(True)
        p.daily_food.setChecked(True)
        self.assertFalse(p.manager_daily_budget.isChecked())
        for inherit,line,want,source in (
                (False,'-t 1 -e --headless',0,'管家默认'),
                (True,'-t 1 -e --headless -r 1920x1080',210,'沿用助手'),
                (True,'-t 1 -e',210,'沿用助手'),
                (True,'-t 1 -e --budget 0',0,'--budget'),
                (True,'-t 1 -e --budget=60',60,'--budget'),
                (True,'--task daily',0,'命令行默认'),
                (True,'-t 5 -e',0,'命令行队列')):
            with self.subTest(line=line):
                p.manager_daily_budget.setChecked(inherit)
                args=command(line.split())
                q.command(args)
                plan=self.daily.call_args.args[0]
                self.assertEqual((plan.budget,q.ledger.caps['energy']),(want,want))
                self.assertFalse(plan.coffee or plan.consumable)
                self.assertEqual(args.budget_explicit,'--budget' in line)
                message=Ledger(plan).summary()
                self.assertIn(source,message)
                self.assertIn(f'预算 {want} 点',message)
                self.assertNotIn('未勾选清体力',message)
                p.entry_done('日常结束 · 共领奖 0 次')
        p.daily_spend.setChecked(False)
        self.assertEqual(q.resolve_command(command('-t 1 -e'.split())).budget,0)
        self.assertEqual(q.resolve_command(command('-t 1 -e --budget 90'.split())).budget,90)

    def test_free_manager_interruption_resumes_checkpoints_without_payment(self):
        q,p=self.q,self.p
        p.daily_spend.setChecked(True)
        p.daily_budget.setValue(210)
        args=command('-t 1 -e --headless'.split())
        q.command(args)
        q.ledger.checkpoint('estate')
        folder=q.j.path.parent
        # Capture the on-disk state before finish() as on abrupt termination.
        interrupted=Journal(folder)
        p.entry_done('日常已停止')
        q.j=interrupted
        original=q.j.path.read_bytes()
        self.assertFalse(q.command_problem(command('-t 1 --check-config'.split())))
        self.assertEqual(q.j.path.read_bytes(),original)
        p.manager_daily_budget.setChecked(True)
        self.assertIn('--budget 0',q.command_problem(args))
        q.show_plan()
        self.assertIn('--budget 0',q.state.text())
        self.assertEqual(q.j.path.read_bytes(),original)
        q.command(command('-t 1 -e --budget 0'.split()))
        self.assertEqual(self.daily.call_count,2)
        self.assertTrue(q.ledger.completed('estate'))
        self.assertFalse(self.daily.call_args.args[0].budget)
        with self.assertRaises(RuntimeError):q.ledger.reserve('energy',30)
        p.entry_done('日常结束 · 共领奖 1 次')
        saved=Journal(folder)
        self.assertFalse(saved.pending or saved.active or saved.managed_free)

    def test_manager_rejects_missing_invalid_or_zero_saved_budget_before_spinbox_defaults(self):
        path=self.p.cfgpath
        for saved in (None,0,'90',-1,1,2**32):
            with self.subTest(saved=saved):
                data=dict(daily_spend=True,manager_daily_budget=True)
                if saved is not None:data['daily_budget']=saved
                original=json.dumps(data).encode()
                path.write_bytes(original)
                with patch('sys.argv',['app.py','-t','1','-e','--check-config']):
                    p=app.Panel()
                try:
                    p.timer.stop()
                    p.window_monitor.stop()
                    self.assertTrue(p.daily_spend.isChecked())
                    self.assertFalse(p.manager_daily_budget.isChecked())
                    self.assertIn('管家预算缺失或无效',p.daily_fee.text())
                    resolve=p.suite.resolve_command
                    request=resolve(command('-t 1 -e --headless'.split()))
                    self.assertEqual(request.budget,0)
                    self.assertIn('请在「每日任务」核对',request.budget_source)
                    self.assertFalse(p.suite.command_problem(request))
                    self.assertEqual(resolve(command('-t 1 -e --budget 60'.split())).budget,60)
                    self.assertEqual(path.read_bytes(),original)
                    p.daily_budget.setValue(90)
                    p.manager_daily_budget.setChecked(True)
                    self.assertEqual(resolve(command('-t 1 -e'.split())).budget,90)
                    self.assertEqual(resolve(command('-t 1 -e --budget=0'.split())).budget,0)
                finally:
                    p.close()
                    p.deleteLater()
                    QCoreApplication.sendPostedEvents(p,QEvent.Type.DeferredDelete)

    def test_manager_never_raises_a_saved_cap_to_the_weekly_minimum(self):
        p,q=self.p,self.q
        p.daily_spend.setChecked(True)
        p.manager_daily_budget.setChecked(True)
        p.daily_budget.setValue(30)
        p.daily_group.setCurrentIndex(4)
        self.assertEqual((p.daily_budget_preference,p.daily_limit()),(30,60))
        self.assertIn('管家预算不足一份',p.daily_fee.text())
        q.command(command('-t 1 -e'.split()))
        plan=self.daily.call_args.args[0]
        self.assertEqual((plan.budget,q.ledger.caps['energy']),(0,0))
        self.assertIn('不足一份',plan.budget_source)
        self.assertFalse(plan.coffee or plan.consumable)
        p.entry_done('日常结束 · 共领奖 0 次')
        self.assertEqual(q.resolve_command(command('-t 1 -e --budget 60'.split())).budget,60)
        p.daily_group.setCurrentIndex(0)
        self.assertEqual(q.resolve_command(command('-t 1 -e'.split())).budget,30)
        p.daily_budget.setValue(210)
        p.daily_group.setCurrentIndex(4)
        self.assertEqual(q.resolve_command(command('-t 1 -e'.split())).budget,180)

    def test_manager_pending_charge_and_paid_runs_stay_manual(self):
        q,p=self.q,self.p
        p.daily_spend.setChecked(True)
        p.manager_daily_budget.setChecked(True)
        args=command('-t 1 -e'.split())
        q.command(args)
        q.ledger.reserve('energy',30)
        p.entry_done('账单未核对')
        q.j=Journal(q.j.path.parent)
        q.command(args)
        self.assertIn('资源与账单',q.command_result)
        self.assertNotIn('--budget 0',q.command_result)
        self.assertEqual(q.j.accounts.pending,('daily','energy',30))
        q.j.accounts.settle(False)
        q.command(command('-t 1 -e --budget=0'.split()))
        self.assertIn('预算授权',q.command_result)
        self.daily.assert_called_once()

    def test_manager_daily_preflight_never_leaves_an_unstartable_dispatch(self):
        p,q=self.p,self.q
        p.daily_spend.setChecked(True)
        for option in (p.daily_launch,p.daily_estate,p.daily_rewards):option.setChecked(False)
        for line in ('-t 1 -e','-t 1 -e --headless','-t 5 -e','-t 1 --check-config'):
            self.assertIn('至少开启',q.command_problem(command(line.split())))
        self.assertFalse(q.command_problem(command('-t 1 -e --dispatch'.split())))
        p.manager_daily_budget.setChecked(True)
        self.assertFalse(q.command_problem(command('-t 1 --check-config'.split())))
        q.command(command('-t 1 -e --budget=0'.split()))
        self.assertIn('至少开启',q.command_result)
        p.daily_group.setCurrentIndex(4)
        q.command(command('-t 1 -e --headless --budget 30'.split()))
        self.assertIn('60 的倍数',q.command_result)
        self.assertFalse(q.j.pending or q.j.active or q.j.path.exists())
        self.daily.assert_not_called()
        self.assertFalse(q.command_problem(command('-t 1 -e --budget 60'.split())))
        q.goals.enabled=True
        check=command('-t 1 --check-config --budget 30'.split())
        self.assertIn('没有可刷副本',q.command_problem(check))
        q.goals.add_goal('日常筹备','实战锻炼',target=60,actual=0,drop=2)
        original=q.goals.path.read_bytes()
        with patch.object(q.goals,'apply') as apply:
            self.assertFalse(q.command_problem(check))
            q.goals.needs_recheck=True
            self.assertIn('上次消耗待核对',q.command_problem(check))
            apply.assert_not_called()
        self.assertEqual(q.goals.path.read_bytes(),original)
        self.assertFalse(q.j.path.exists())

    def test_disabled_timer_does_not_clear_legacy_daily_or_hide_recovery(self):
        q=self.q
        self.assertTrue(q.recovery_bar.isHidden())
        q.j.begin('daily')
        q.j=Journal(q.j.path.parent)
        q.show_plan()
        self.assertEqual(q.j.mode,'不启用')
        self.assertFalse(q.recovery_bar.isHidden())
        self.assertIn('每日任务',q.recovery_text.text())
        self.assertIn('只关闭定时启动',q.recovery_text.text())
        self.assertFalse(q.skip_button.isEnabled())
        self.assertTrue(q.clear_button.isEnabled())
        request=command('-t 1 -e --headless'.split())
        original=q.j.path.read_bytes()
        q.command(request)
        self.assertIn('只关闭定时启动',q.command_result)
        self.assertIn('运行与恢复',q.command_result)
        self.assertNotIn('跳过当前项',q.command_result)
        with patch.object(q.schedule_area,'ensureWidgetVisible') as jump:
            q.recovery_jump.click()
            self.assertIs(jump.call_args.args[0],q.state)
        self.assertEqual(q.j.path.read_bytes(),original)
        self.daily.assert_not_called()
        q.j.dispatch()
        q.show_plan()
        self.assertTrue(q.skip_button.isEnabled())
        self.assertIn('核对后跳过当前项',q.command_problem(request))
        q.skip()
        self.assertTrue(q.recovery_bar.isHidden())
        self.assertFalse(q.j.pending)

    def test_pending_charge_routes_to_receipts_without_confirming_or_clearing(self):
        q=self.q
        q.j.begin('daily')
        q.j.dispatch()
        q.j.accounts.open('daily',{'energy':30}).reserve('energy',30)
        q.show_plan()
        original=q.j.path.read_bytes()
        self.assertFalse(q.recovery_bar.isHidden())
        self.assertIn('账单',q.recovery_jump.text())
        self.assertFalse(q.skip_button.isEnabled() or q.clear_button.isEnabled())
        with patch.object(q.schedule_area,'ensureWidgetVisible') as jump:
            q.recovery_jump.click()
            self.assertIs(jump.call_args.args[0],q.receipts)
        self.assertEqual(q.j.path.read_bytes(),original)
        self.assertEqual(q.j.accounts.pending,('daily','energy',30))
        self.daily.assert_not_called()

    def test_manager_refuses_old_queues_and_never_replays_a_settled_charge(self):
        q,p=self.q,self.p
        args=command('-t 1 -e --budget 0'.split())
        q.j.begin('daily')
        original=q.j.path.read_bytes()
        q.command(args)
        self.assertIn('运行与恢复',q.command_result)
        self.assertNotIn('--budget 0',q.command_result)
        self.assertEqual(q.j.path.read_bytes(),original)
        self.daily.assert_not_called()
        q.j.dispatch()
        ledger=q.j.accounts.open('daily',{'energy':30})
        ledger.reserve('energy',30)
        ledger.commit('energy',30)
        p.manager_daily_budget.setChecked(True)
        q.j=Journal(q.j.path.parent)
        original=q.j.path.read_bytes()
        q.command(args)
        self.assertIn('资源与账单',q.command_result)
        self.assertEqual(q.j.path.read_bytes(),original)
        self.daily.assert_not_called()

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
        p.manager_close_task='hotel'
        with patch('game_exit.ManagedExit') as close:
            self.assertFalse(app.managed_session.closing(p,self.fail))
            close.assert_not_called()

    def test_manager_hotel_exit_waits_for_committed_checkout(self):
        q,p=self.q,self.p
        for k in ('hotel_start','hotel_route','auto_combat','hotel_return'):
            p.buttons[k].setChecked(True)
        p.worker.cancel_setup()
        p.managed_task=True
        p.manager_close_task='hotel'
        self.locate.return_value=125
        log=[]
        with patch('game_exit.ManagedExit') as close:
            close.return_value.is_alive.return_value=False
            close.return_value.result=''
            q.command(command(['-t','3','-e','--headless']))
            self.assertTrue(p.hotel_active)
            self.assertFalse(app.managed_session.closing(p,log.append))
            close.assert_not_called()
            p.halt('希尔伯特旅馆 · 已退房并返回大世界')
            self.assertEqual(q.command_result,'')
            self.assertFalse(q.j.pending or q.j.active or q.j.accounts.pending)
            self.assertTrue(app.managed_session.closing(p,log.append))
            close.assert_called_once_with((125,77,100),None)
            close.return_value.start.assert_called_once()
            self.assertFalse(app.managed_session.closing(p,log.append))
            self.assertTrue(p.daily.close_assistant)
            self.assertIn('希尔伯特旅馆',log[0])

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

    def test_background_hotel_receipt_reaches_report_and_csv(self):
        import csv
        from hotel_stats import Receipt,TIERS
        r=Receipt(1798300000,'weekly','background',TIERS[0],4,1,100,150,3000,60000,45000,1)
        self.p.worker.hotel_receipt.emit(r)
        plans=self.q.plans
        self.assertEqual(plans.details.sprints.rows,[r])
        self.assertIn('首房周常 · 后台',plans.detail_report.text())
        target=plans.details.sprints.path.with_suffix('.csv')
        with patch('plan_tools.QFileDialog.getSaveFileName',return_value=(str(target),'')):
            plans.sprints_csv()
        with target.open(encoding='utf-8-sig',newline='') as stream:
            header,row=csv.reader(stream)
        self.assertEqual(row[header.index('运行窗口')],'后台')
        self.assertEqual(row[header.index('增加功绩')],'50')
        self.assertEqual(row[header.index('精力净变化')],'')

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
