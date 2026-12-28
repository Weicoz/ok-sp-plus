"""No live game, OS task registration or user settings."""
import json
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock,patch

from tests import test_task_plan
from task_plan import Journal
from plan_tools import decode
from windows_schedule import definition,token


class Cycles(TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(TemporaryDirectory()))

    def test_durable_wait_and_remaining_budget(self):
        j=Journal(self.folder)
        j.cycles.options=dict(repeat=3,interval=25,cooldown=30)
        j.begin()
        j.dispatch()
        ledger=j.accounts.open('daily',dict(energy=90))
        ledger.reserve('energy',60)
        ledger.commit('energy',60)
        j.cycles.record('daily','完成',12,{'energy':60})
        with patch('queue_cycles.time.time',return_value=1200):j.advance()
        j=Journal(self.folder)
        self.assertFalse(j.blocked)
        self.assertEqual(j.pending,['daily'])
        self.assertEqual(j.exit_from,'daily')
        self.assertEqual(j.cycles.index,2)
        self.assertEqual(j.cycles.wait('daily',1201),29)
        self.assertEqual(j.cycles.wait('coffee',1201),24)
        self.assertEqual(j.cycles.wait('daily',1230),0)
        self.assertEqual(j.cycles.remaining('daily',dict(energy=90)),dict(energy=30))
        self.assertFalse(j.accounts.rows)
        j.dispatch()
        j.advance(skipped=True)
        self.assertFalse(j.pending)
        j.begin('hotel')
        j.dispatch()
        j.advance()
        self.assertFalse(j.pending)

    def test_invalid_cycle_settings_block_run(self):
        j=Journal(self.folder)
        j.save()
        data=decode(j.path)
        data['cycles']['options']['repeat']=True
        j.path.write_text(json.dumps(data),'utf8')
        self.assertTrue(Journal(self.folder).blocked)

    def test_trigger_definitions_never_elevate_or_catch_up(self):
        at=datetime(2099,1,4,10,5)
        task=definition(Mock(),'user',Path('A B'),Path('pythonw.exe'),'每周',at,(0,2,6))
        self.assertEqual(task.Triggers.Create.return_value.DaysOfWeek,11)
        self.assertNotEqual(token('每周',at),token('每周',at,(0,2,6)))
        self.assertIn(token('每周',at,(0,2,6)),task.Actions.Create.return_value.Arguments)
        for mode,kind in [('每天',2),('每周',3),('仅一次',1)]:
            at=datetime(2099,1,4,10,5)
            service=Mock()
            task=definition(service,'user',Path('A B'),Path('pythonw.exe'),mode,at)
            task.Triggers.Create.assert_called_once_with(kind)
            if kind==3:self.assertEqual(task.Triggers.Create.return_value.DaysOfWeek,1<<((at.weekday()+1)%7))
            self.assertFalse(task.Settings.StartWhenAvailable)
            self.assertEqual(task.Principal.RunLevel,0)
            self.assertEqual(task.Principal.LogonType,3)
            self.assertIn('--schedule-wake='+token(mode,at),task.Actions.Create.return_value.Arguments)
            self.assertNotIn('--task',task.Actions.Create.return_value.Arguments)
            service.RegisterTaskDefinition.assert_not_called()


class PlanUI(TestCase):
    setUpClass=classmethod(test_task_plan.Dispatch.setUpClass.__func__)
    setUp=test_task_plan.Dispatch.setUp

    def test_optional_helpers_and_legacy_plans(self):
        tools=self.q.plans
        self.p.cafe_quick_finish.setChecked(True)
        self.p.buttons['hotel_grapple'].setChecked(True)
        plan=tools.snapshot()
        for key in ('hotel_grapple','cafe_quick_finish'):
            self.assertTrue(plan['widgets'].pop(key))
        for key in ('hotel_mode','hotel_free','hotel_runs'):
            plan['widgets'].pop(key)
        checked=tools.check(plan)
        self.assertEqual([checked['widgets'][k] for k in ('hotel_mode','hotel_free','hotel_runs')],
                         ['full','manual',90])
        for key in ('hotel_grapple','cafe_quick_finish'):
            self.assertIs(checked['widgets'][key],False)

    def test_share_and_load_with_explicit_claim_policy(self):
        from patrol import write_route
        p,q=self.p,self.q
        tools=q.plans
        write_route(q.patrol.folder,'北区',[dict(keys=['W'],ms=300)])
        q.patrol._reload_routes(select='北区')
        tools.include.setChecked(True)
        p.daily_spend.setChecked(True)
        p.daily_group.setCurrentIndex(1)
        p.daily_name.setCurrentIndex(1)
        p.daily_budget.setValue(120)
        p.buttons['guard'].setChecked(False)
        p.hotel_choices['hotel_difficulty'].setCurrentIndex(2)
        q.choice.setCurrentIndex(q.choice.findData('hotel'))
        q.change('add')
        tools.spins['repeat'].setValue(4)
        tools.store('采集',tools.snapshot())
        data=decode(tools.path('采集'))
        self.assertEqual(data['route']['name'],'北区')
        self.assertNotIn('landmarks',data['route'])
        self.assertNotIn('launcher_path',data['widgets'])
        q.paid.setChecked(True)
        q.mode.setCurrentIndex(1)
        p.daily_group.setCurrentIndex(0)
        p.buttons['guard'].setChecked(True)
        p.hotel_choices['hotel_difficulty'].setCurrentIndex(0)
        tools.activate(data)
        self.assertEqual(q.j.order,['daily','hotel'])
        self.assertFalse(q.j.paid or p.daily_spend.isChecked() or p.buttons['guard'].isChecked())
        self.assertEqual(q.j.mode,'不启用')
        self.assertEqual(q.j.cycles.options['repeat'],4)
        self.assertEqual(p.daily_name.currentData(),data['daily'])
        self.assertEqual(p.daily_budget.value(),120)
        self.assertEqual(p.hotel_choices['hotel_difficulty'].currentData(),2)
        tools.activate(data,restore=True)
        self.assertTrue(p.daily_spend.isChecked())
        self.daily.assert_not_called()

    def test_untrusted_or_pending_plan_never_applied(self):
        t=self.q.plans
        for key,value in [('launcher_path','unknown'),('hotel_budget',999),('guard',1),('vine_strategy','unknown')]:
            data=t.snapshot()
            data['widgets'][key]=value
            with self.assertRaises(ValueError):t.activate(data)
        with self.assertRaises(ValueError):t.store('../test',t.snapshot())
        data=t.snapshot()
        data['order']=['hotel','hotel']
        with self.assertRaises(ValueError):t.store('重复',data)
        self.q.j.begin()
        with self.assertRaises(ValueError):t.activate(t.snapshot())
        self.assertEqual(self.q.j.pending,['daily'])

    def test_separate_session_and_timed_controls(self):
        q,p=self.q,self.p
        q.plans.store('同名',q.plans.snapshot())
        self.assertTrue(q.plans.path('同名').is_file())
        self.assertEqual(q.plans.folder.parent,q.j.path.parent)
        p.cafe_reserve.setValue(40)
        q.mode.setCurrentIndex(1)
        q.save()
        p.cafe_reserve.setValue(0)
        j=Journal(q.j.path.parent)
        q.plans.restore_temporary(j.timed_options)
        self.assertEqual(p.cafe_reserve.value(),40)
        self.assertFalse(j.blocked)

    def test_timed_trigger_restores_options_once_and_respects_spending_opt_out(self):
        from PySide6.QtCore import QDateTime
        q,p=self.q,self.p
        q.order.clear()
        q.order.addItem('咖啡工坊',userData='coffee')
        q.mode.setCurrentIndex(1)
        at=datetime(2026,12,21,9,27)
        q.when.setDateTime(QDateTime(at))
        p.cafe_reserve.setValue(30)
        p.cafe_claim.setChecked(True)
        q.save()
        p.cafe_reserve.setValue(0)
        q.ready=True
        with patch('automation_ui.datetime') as clock,patch.object(p.updates,'busy',return_value=False):
            clock.now.return_value=at
            q.tick(0)
            self.coffee.assert_called_once()
            self.assertEqual(p.cafe_reserve.value(),30)
            p.save_config()
            self.assertEqual(json.loads(p.cfgpath.read_text(encoding='utf8'))['cafe_reserve'],0)
            self.assertEqual(self.coffee.call_args.args[1].budget,0)
            p.coffee_done('已完成 3 局')
            q.tick(0)
            self.assertEqual(p.cafe_reserve.value(),0)
            self.coffee.assert_called_once()
            self.assertFalse(Journal(q.j.path.parent).scheduled(at))

    def test_second_cycle_respects_shared_caps_and_world(self):
        q,p=self.q,self.p
        q.plans.spins['repeat'].setValue(2)
        q.paid.setChecked(True)
        p.daily_spend.setChecked(True)
        p.daily_budget.setValue(90)
        p.daily_coffee.setChecked(True)
        q.save()
        self.assertTrue(q.start())
        for resource,n in [('energy',60),('leisure',10)]:
            q.ledger.reserve(resource,n)
            q.ledger.commit(resource,n)
        p.entry_done('日常结束 · 测试')
        self.assertTrue(q.awaiting)
        self.daily.assert_called_once()
        q.world(True)
        self.assertEqual(self.daily.call_count,2)
        plan=self.daily.call_args.args[0]
        self.assertEqual(plan.budget,30)
        self.assertFalse(plan.coffee)
        p.entry_done('日常结束 · 测试')
        self.assertFalse(q.running)
        self.assertEqual(len(q.j.cycles.history),2)
        self.assertIn('精力 60',q.plans.report.text())
        path=q.j.path.parent/'run.csv'
        with patch('plan_tools.QFileDialog.getSaveFileName',return_value=(str(path),None)):
            q.plans.csv()
        self.assertEqual(len(path.read_text('utf-8-sig').splitlines()),3)

    def test_legacy_vine_cap_must_not_authorize_full_balance(self):
        t=self.q.plans
        data=t.snapshot()
        data['widgets'].update(vine_budget=5,vine_rounds=2,vine_claim=True)
        t.activate(data,restore=True)
        self.assertFalse(self.p.vine_claim.isChecked())
        self.assertNotIn('vine_budget',t.snapshot()['widgets'])

    def test_legacy_coffee_budget_never_enables_balance_spending(self):
        t=self.q.plans
        data=t.snapshot()
        data['widgets'].pop('cafe_reserve')
        data['widgets'].update(cafe_mode='peak',cafe_claim=True,budget=6,rounds=2)
        data['widgets']=dict(sorted(data['widgets'].items()))
        t.activate(data,restore=True)
        self.assertEqual(self.p.cafe_reserve.value(),0)
        self.assertFalse(self.p.cafe_claim.isChecked())
        self.assertEqual(self.p.cafe_mode.currentData(),'peak')
        data['widgets']['cafe_mode']='daily'
        with self.assertRaises(ValueError):t.activate(data)
        self.assertEqual(self.p.cafe_mode.currentData(),'peak')

    def test_cooldown_can_be_interrupted(self):
        q,p=self.q,self.p
        q.plans.spins['repeat'].setValue(2)
        q.plans.spins['interval'].setValue(60)
        q.save()
        q.start()
        p.entry_done('日常结束 · 第一轮')
        self.assertTrue(q.cooling and q.running)
        self.assertFalse(q.awaiting)
        q.world(True)
        self.daily.assert_called_once()
        p.power()
        self.assertFalse(q.running or q.cooling)
        j=Journal(q.j.path.parent)
        self.assertEqual(j.pending,['daily'])
        self.assertEqual(j.cycles.index,2)
        self.assertTrue(j.cycles.wait('daily')>0)
