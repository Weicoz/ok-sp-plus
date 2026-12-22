"""Offline account switcher replays. No credentials, window input or screenshots."""
import unittest
from unittest.mock import patch,Mock,call
from pathlib import Path
from tempfile import TemporaryDirectory

import account_switch as flow
from account_vision import LoginView
from task_plan import Journal,validate_accounts
from tests import test_task_plan

A='123****4567'
B='134****5678'
U='1000000001'
V='1000000002'


def target(plan,phone=A,uid=U):
    return dict(name='方案',phone=phone,uid=uid,plan=plan)


class Replay(unittest.TestCase):
    def run_frames(self,*views,**options):
        route=self.route=Mock()
        frames=iter(views)
        def stable(read,reason,timeout):
            for frame in frames:
                view=read(frame)
                if view:return view
            raise RuntimeError(reason)
        route.stable.side_effect=stable
        with patch.object(flow,'observe',side_effect=lambda img,*_:img):
            flow.switch(route,B,V,allow_switch=True,**options)

    def test_menu_title_keep_scroll_select_and_enter(self):
        self.run_frames(LoginView('world',account=U),LoginView('menu',(1092,217)),
            LoginView('return',(754,427)),LoginView('title',(640,509)),
            LoginView('logout_unselected',(459,433)),LoginView('logout_ready',(734,504)),
            LoginView('login',(640,452),A,expand=(810,325)),
            LoginView('list',rows=((A,(510,389)),),scroll=(600,414)),
            LoginView('list',rows=((B,(510,450)),),at_bottom=True),
            LoginView('login',(640,452),B),LoginView('title',(640,509)),LoginView('world',account=V))
        self.assertEqual(self.route.send.call_args_list,[call('menu'),call('scroll_down',(600,414))])
        self.assertEqual(self.route.click.call_args_list,[call(*p) for p in
            [(1092,217),(754,427),(1237,285),(459,433),(734,504),(810,325),(510,450),(640,452),(640,509)]])

    def test_interrupted_switch_can_resume_at_login_after_previous_task(self):
        import queue_handoff as handoff
        route=Mock()
        route.stable.side_effect=lambda read,*args,**kw:read(None) or ('manual',())
        with patch.object(handoff,'exit_step',return_value=None), \
                patch.object(flow,'observe',return_value=LoginView('login',account=A)) as observe:
            with self.assertRaises(RuntimeError):handoff.return_world(route,'coffee',False)
            observe.assert_not_called()
            handoff.return_world(route,'coffee',False,allow_login=True)
            observe.assert_called_once()
        route.send.assert_not_called()
        route.click.assert_not_called()

    def test_switch_monthly_requires_target_and_world(self):
        card=LoginView('monthly',(640,565),V)
        close=LoginView('monthly_close',(640,566),V)
        world=LoginView('world',account=V)
        ledger=flow.monthly_ledger
        with TemporaryDirectory() as d,patch.object(ledger,'ACCOUNTS',Path(d)):
            for view in (card,close):
                with self.assertRaisesRegex(RuntimeError,'已关闭'):
                    self.run_frames(view,monthly=False)
                self.route.click.assert_not_called()
            with self.assertRaisesRegex(RuntimeError,'UID'):
                self.run_frames(LoginView('monthly',(640,565),U),monthly=True)
            self.route.click.assert_not_called()
            with self.assertRaisesRegex(RuntimeError,'UID'):
                self.run_frames(card,LoginView('world',account=U),monthly=True)
            self.assertTrue(ledger.needs_check(V))
            self.run_frames(card,close,world,monthly=True)
            self.assertEqual(self.route.click.call_args_list,[call(*card.point),call(*close.point)])
            self.assertFalse(ledger.needs_check(V))
            self.assertTrue(ledger.needs_check(U))
            with self.assertRaisesRegex(RuntimeError,'已有领取记录'):
                self.run_frames(card,monthly=True)
            self.route.click.assert_not_called()

    def test_handoff_resumes_on_monthly_without_clicking_it(self):
        import queue_handoff as handoff
        route=Mock()
        route.stable.side_effect=lambda read,*args,**kw:read(None)
        with patch.object(handoff,'exit_step',return_value=None), \
                patch.object(flow,'observe',return_value=LoginView('monthly',(640,565),V)):
            self.assertEqual(handoff.return_world(route,'daily',False,allow_login=True),'account')
            route.click.assert_not_called()

    def test_default_keep_is_not_toggled(self):
        self.run_frames(LoginView('logout_ready',(734,504)),LoginView('login',(640,452),B),
                        LoginView('world',account=V))
        self.assertEqual(self.route.click.call_args_list,[call(734,504),call(640,452)])

    def test_wrong_uid_after_login_never_retries_exit(self):
        with self.assertRaisesRegex(RuntimeError,'UID'):
            self.run_frames(LoginView('login',(640,452),B),LoginView('world',account=U))
        self.route.send.assert_not_called()

    def test_ambiguous_or_blocked_stops_without_click(self):
        for view in (LoginView('blocked'),LoginView('list',rows=((B,(1,1)),(B,(1,2)))),
                     LoginView('list',rows=((A,(1,2)),),at_bottom=True),
                     LoginView('list',rows=((B,(1,2)),),incomplete=True)):
            with self.assertRaises(RuntimeError):self.run_frames(view)
            self.route.click.assert_not_called()
            self.route.send.assert_not_called()
        self.run_frames(LoginView('world',account=V))
        self.route.click.assert_not_called()
        self.route.send.assert_not_called()

    def test_return_dialog_never_accepts_purchase_or_quit(self):
        rows=[('提示',640,277),('取消',525,427),('确认',754,427)]
        self.assertEqual(flow.return_dialog(rows+[('是否返回登录界面',640,353)]),(754,427))
        for text in ('是否退出游戏','是否放弃奖励','是否消耗体力','退出并清除登录记录'):
            self.assertIsNone(flow.return_dialog(rows+[(text,640,353)]))

    def test_resume_mismatch_or_wrong_next_task_cannot_logout(self):
        for resume in (False,True):
            route=Mock()
            route.stable.return_value=U if resume else LoginView('world',account=U)
            with self.assertRaises(RuntimeError):flow.switch(route,B,V,allow_switch=False,resume=resume)
            route.click.assert_not_called()
            route.send.assert_not_called()


class Rotation(unittest.TestCase):
    def test_isolation_restart_and_finish(self):
        folder=Path(self.enterContext(TemporaryDirectory()))
        a=target(dict(order=['daily'],cycles=dict(repeat=2,interval=0,cooldown=0)))
        b=target(dict(order=['coffee'],cycles=dict(repeat=1,interval=0,cooldown=0)),B,V)
        j=Journal(folder)
        j.order=['hotel']
        j.begin_rotation([a,b])
        for _ in range(2):
            j.dispatch()
            j.accounts.open('daily',{'energy':60})
            j.advance()
            j=Journal(folder)
            self.assertFalse(j.blocked)
        self.assertEqual((j.pending,j.exit_from,j.rotation['first']),(['coffee'],'daily',True))
        self.assertFalse(j.accounts.rows)
        self.assertFalse(j.cycles.completed)
        j.dispatch()
        j.advance()
        j=Journal(folder)
        self.assertEqual((j.order,j.rotation,j.pending),(['hotel'],None,[]))

    def test_reject_duplicate_uid_or_mask_and_full_number(self):
        a=target({})
        del a['plan']
        for extra in (dict(a,phone=B),dict(a,uid=V),dict(a,phone='12345678901',uid=V)):
            with self.assertRaises(ValueError):validate_accounts([a,extra])


class Panel(unittest.TestCase):
    setUpClass=classmethod(test_task_plan.Dispatch.setUpClass.__func__)
    setUp=test_task_plan.Dispatch.setUp

    def test_each_uid_has_independent_goals_and_inventory(self):
        q=self.q
        ui=q.rotation_ui
        for uid,count in [(U,12),(V,4)]:
            goals=ui.account_goals(uid)
            goals.enabled=True
            goals.add_goal('行装整顿','狼王的狩猎',target=30,actual=count)
        self.assertEqual([ui.account_goals(i).goals[0].actual for i in (U,V)],[12,4])
        self.assertFalse(q.goals.goals)
        ui.entries=[dict(phone=A,uid=U,name='方案')]
        ui.rebuild(0)
        with patch('account_queue.QDialog.exec') as show:
            ui.edit_goals()
            show.assert_called_once()
        with self.assertRaises(ValueError):ui.account_goals('../bad')

    def test_stop_scan_does_not_start_assistant(self):
        self.p.worker.inventory_scanning=True
        version=self.p.worker.version
        self.p.power()
        self.assertGreater(self.p.worker.version,version)
        self.assertFalse(self.p.running)

    def test_daily_receipt_is_recorded_only_once(self):
        self.p.daily.book.dungeons['实战锻炼']=1
        self.p.start_daily()
        self.p.entry_done('日常结束')
        self.p.entry_done('重复信号')
        self.daily.return_value=False
        self.p.start_daily()
        self.assertEqual(len(self.q.plans.details.rows),1)

    def test_scheduled_rotation_freezes_plan_and_rechecks_before_dispatch(self):
        from PySide6.QtWidgets import QMessageBox
        q=self.q
        ui=q.rotation_ui
        plan=q.plans.snapshot()
        q.plans.store('方案',plan)
        ui.entries=[dict(phone=A,uid=U,name='方案')]
        q.mode.setCurrentIndex(1)
        q.rotate_at_time.setChecked(True)
        with patch('account_queue.QMessageBox.question',return_value=QMessageBox.No):
            q.save()
        self.assertIsNone(q.j.timed_rotation)
        with patch('account_queue.QMessageBox.question',return_value=QMessageBox.Yes):
            q.save()
        self.assertEqual(Journal(q.j.path.parent).timed_rotation,ui.snapshot()[0])
        with patch('automation_ui.datetime') as clock,patch.object(ui,'scheduled_start') as dispatch:
            clock.now.return_value=q.j.anchor
            q.ready=True
            q.tick(0)
            q.tick(0)
            dispatch.assert_called_once_with()
            self.assertFalse(Journal(q.j.path.parent).scheduled(q.j.anchor))
        with patch('screen.locate',return_value=42),patch('screen.game_identity',return_value=(42,77,10)), \
                patch.object(q,'start',return_value=True) as start:
            self.assertTrue(ui.scheduled_start())
            start.assert_called_once_with(rotation=q.j.timed_rotation,spend=False)
            plan['budget']=30 if plan['budget']!=30 else 60
            q.plans.store('方案',plan,overwrite=True)
            self.assertFalse(ui.scheduled_start())
            self.assertIn('变更',ui.state.text())
            self.assertEqual(start.call_count,1)

    def transfer(self,phone,uid,verified=True):
        q=self.q
        with patch('automation_ui.Handoff') as new,patch('automation_ui.locate',return_value=42), \
                patch('automation_ui.game_identity',return_value=(42,77,10)):
            job=new.return_value
            job.h=42
            job.thread.is_alive.return_value=False
            job.stop.is_set.return_value=False
            job.verified=verified
            job.error=''
            q.transfer(42)
            self.assertEqual((job.account['phone'],job.account['uid']),(phone,uid))
            q.transfer(42)

    def test_two_plans_restore_ui_and_no_unverified_dispatch(self):
        q,p=self.q,self.p
        p.daily_rewards.setChecked(True)
        p.daily_spend.setChecked(False)
        plan=q.plans.snapshot()
        second=q.plans.snapshot()
        second['widgets']['daily_spend']=True
        second['budget']=60
        entries=[target(plan),target(second,B,V)]
        original=p.cfgpath.read_bytes()
        self.assertTrue(q.start(rotation=entries,spend=True))
        self.daily.assert_not_called()
        self.transfer(A,U)
        self.assertEqual(self.p.daily_goals.account_uid,U)
        self.assertEqual(self.daily.call_args.args[0].budget,0)
        p.entry_done('日常结束 · 共领奖 0 次')
        self.assertEqual(self.daily.call_count,1)
        self.transfer(B,V)
        self.assertEqual(self.p.daily_goals.account_uid,V)
        self.assertEqual(self.daily.call_args.args[0].budget,60)
        self.assertEqual(p.cfgpath.read_bytes(),original)
        p.entry_done('日常结束 · 共领奖 0 次')
        self.assertFalse(q.running)
        self.assertFalse(p.daily_spend.isChecked())
        self.assertTrue(p.pages['tasks'].isEnabled())

    def test_all_tasks_reverify_and_only_switch_at_account_boundary(self):
        p,q=self.p,self.q
        for key in ('hotel_start','hotel_route','hotel_return'):p.buttons[key].setChecked(True)
        p.hotel_choices['hotel_level'].setCurrentIndex(1)
        p.vine_enter.setChecked(True)
        plan=q.plans.snapshot()
        plan['order']=['daily','coffee','vine','hotel']
        self.assertTrue(q.start(rotation=[target(plan),target(q.plans.snapshot(),B,V)]))
        for i,key in enumerate(plan['order']):
            self.assertEqual(q.j.rotation['first'],i==0)
            self.transfer(A,U)
            self.assertEqual(q.j.active,key)
            if key=='daily':p.entry_done('日常结束 · 共领奖 0 次')
            if key=='coffee':p.coffee_done('已完成 1 局')
            if key=='vine':p.coffee_done('已达到开局次数 · 已开局 1 次 · 通关 1 次')
            if key=='hotel':p.halt('已退房并返回大世界')
        self.assertTrue(q.j.rotation['first'])
        self.assertFalse(p.hotel_active)
        self.transfer(B,V)
        self.assertEqual(q.j.active,'daily')
        p.entry_done('日常结束 · 共领奖 0 次')
        self.assertFalse(q.running)

    def test_replaced_client_cannot_receive_second_plan(self):
        import screen
        q=self.q
        binding=screen.binding()
        self.assertTrue(q.start(rotation=[target(q.plans.snapshot()),target(q.plans.snapshot(),B,V)]))
        self.transfer(A,U)
        self.assertEqual(screen.binding(),(42,77,10))
        self.p.entry_done('日常结束 · 共领奖 0 次')
        with patch('automation_ui.Handoff') as new,patch('automation_ui.game_identity',return_value=(42,78,15)):
            q.transfer(42)
            new.return_value.thread.start.assert_not_called()
        self.assertFalse(q.running)
        self.assertEqual(screen.binding(),binding)
        self.daily.assert_called_once()

    def test_pause_and_recheck(self):
        q=self.q
        self.assertTrue(q.start(rotation=[target(q.plans.snapshot())]))
        self.transfer(A,U,False)
        self.daily.assert_not_called()
        self.assertFalse(q.running)
        self.assertTrue(q.j.rotation)
        q.resume()
        self.transfer(A,U)
        self.daily.assert_called_once()
        self.assertFalse(q.spending)

    def test_editor_checks_same_game_after_confirmation_and_defaults_to_no_spend(self):
        import screen
        from PySide6.QtWidgets import QMessageBox
        q=self.q
        ui=q.rotation_ui
        q.plans.store('方案',q.plans.snapshot())
        ui.entries=[dict(phone=A,uid=U,name='方案')]
        previous=screen.binding()
        with patch('account_queue.QMessageBox.question',return_value=QMessageBox.Yes), \
                patch('screen.locate',return_value=42),patch('screen.game_identity') as identity:
            identity.side_effect=[(42,77,10),(42,78,15)]
            ui.start()
            self.assertFalse(q.running)
            self.assertFalse(q.j.pending)
            identity.side_effect=None
            identity.return_value=(42,77,10)
            ui.start()
            self.assertTrue(q.running)
            self.assertFalse(q.spending)
            self.assertEqual(screen.binding(),identity.return_value)
            self.p.power()
            self.assertFalse(q.running)
            self.assertEqual(screen.binding(),previous)

    def test_editor_persists_only_mask_and_plan_reference(self):
        q=self.q
        q.plans.store('方案',q.plans.snapshot())
        ui=q.rotation_ui
        ui.reload()
        ui.phone.setText('1234567')
        ui.uid.setText(U)
        ui.edit('add')
        self.assertEqual(ui.entries,[dict(phone=A,uid=U,name='方案')])
        self.assertNotIn(A,str(q.plans.snapshot()))
        ui.edit('remove')
        self.assertEqual(ui.entries,[])
