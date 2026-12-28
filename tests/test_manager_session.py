"""Offline checks for the runtime-only managed child-session switch."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import managed_session as ms


def request(**kwargs):
    values=dict(task='daily',exit=True,headless=False,check_config=False)
    values.update(kwargs)
    return SimpleNamespace(**values)


class FakePanel:
    def __init__(self,child_mode=True):
        self.child_mode=child_mode
        self.child_control=Mock()
        self.saved_config=None

    def save_config(self):
        self.saved_config=ms.persisted_child_mode(self)
        return self.saved_config


class ExitTests(unittest.TestCase):
    def test_manager_parent_and_eligible_tasks_are_both_required(self):
        from task_plan import command
        with patch.object(ms.psutil,'Process') as process,patch.object(ms.Path,'is_file',return_value=True) as exists:
            runner=process.return_value.parent.return_value
            for name in ('ScriptManager.App.exe','ScriptManager.Agent.exe','ScriptManager.Agent.Compat.exe'):
                runner.name.return_value=name
                runner.exe.return_value='X:/OK-Manager/'+name
                for n,want in enumerate(('daily','','hotel','',''),1):
                    for extra in ('',' --headless'):
                        self.assertEqual(ms.auto_close_task(command(f'-t {n} -e{extra}'.split())),want)
            for args in ('-t 1','-t 3','-t 1 --check-config','-t 3 --check-config','-t 1 -e --close-game'):
                self.assertFalse(ms.auto_close_task(command(args.split())))
            task=command('-t 1 -e --headless'.split())
            exists.return_value=False
            self.assertFalse(ms.auto_close_task(task))
            exists.return_value=True
            runner.name.return_value='python.exe'
            self.assertFalse(ms.auto_close_task(task))
            runner.name.return_value='ok-sp.exe'
            runner.parent.return_value.name.return_value='ScriptManager.App.exe'
            runner.parent.return_value.exe.return_value='X:/OK-Manager/ScriptManager.App.exe'
            self.assertEqual(ms.auto_close_task(task),'daily')
            runner.parent.side_effect=ms.psutil.AccessDenied()
            self.assertFalse(ms.auto_close_task(task))

    def panel(self,task='daily'):
        identity=(100,200,300.)
        j=SimpleNamespace(active='',pending=[],blocked=False,accounts=SimpleNamespace(pending=None))
        q=SimpleNamespace(running=False,command_result='',j=j,cli=request(task=task),run_identity=identity)
        daily=SimpleNamespace(completed_identity=identity,game_launcher_path='launcher',close_assistant=False)
        return SimpleNamespace(manager_close_task=task,child_mode=False,daily=daily,suite=q)

    def test_success_waits_for_shutdown_on_own_desktop_once(self):
        for task in ('daily','hotel'):
            p=self.panel(task)
            with self.subTest(task=task),patch('game_exit.ManagedExit') as job:
                log=Mock()
                job.return_value.result=''
                job.return_value.is_alive.side_effect=[True,False]
                self.assertTrue(ms.closing(p,log))
                self.assertTrue(ms.closing(p,log))
                self.assertFalse(p.daily.close_assistant)
                self.assertFalse(ms.closing(p,log))
                job.assert_called_once_with(p.suite.run_identity,'launcher' if task=='daily' else None)
                job.return_value.start.assert_called_once()
                self.assertTrue(p.daily.close_assistant)

    def test_pending_interrupted_replaced_or_foreign_clients_never_close(self):
        with patch('game_exit.ManagedExit') as job:
            for change in (lambda p:setattr(p,'child_mode',True),
                           lambda p:setattr(p.suite,'running',True),
                           lambda p:setattr(p.suite,'command_result','未完成'),
                           lambda p:setattr(p.suite.j,'active','daily'),
                           lambda p:setattr(p.suite.j,'pending',['daily']),
                           lambda p:setattr(p.suite.j,'blocked',True),
                           lambda p:setattr(p.suite.j.accounts,'pending',{'energy':30}),
                           lambda p:setattr(p.suite.cli,'task','queue'),
                           lambda p:setattr(p.daily,'completed_identity',(100,200,999.))):
                p=self.panel()
                change(p)
                self.assertFalse(ms.closing(p,Mock()))
            p=self.panel('hotel')
            p.suite.run_identity=None
            self.assertFalse(ms.closing(p,Mock()))
            job.assert_not_called()

    def test_cancellation_is_not_a_successful_shutdown(self):
        p=self.panel()
        with patch('game_exit.ManagedExit') as job:
            job.return_value.is_alive.return_value=False
            job.return_value.result='已取消退出'
            self.assertTrue(ms.closing(p,Mock()))
            self.assertTrue(ms.cancel_exit(p))
            job.return_value.stop.set.assert_called_once()
            self.assertFalse(ms.closing(p,Mock()))
            self.assertFalse(p.daily.close_assistant)


class DetectionTests(unittest.TestCase):
    def api(self,**values):
        api=Mock()
        api.in_child_session.return_value=values.get('detected',(True,'child'))
        api.current_session_id.return_value=values.get('session',2)
        api.session_state.return_value=values.get('state','Active')
        if 'error' in values:api.in_child_session.side_effect=values['error']
        if 'state_error' in values:api.session_state.side_effect=values['state_error']
        return api

    def test_only_active_child_session_is_confirmed(self):
        self.assertTrue(ms.active_child_session(self.api()))
        self.assertTrue(ms.active_child_session(self.api(detected=True)))
        for values in (
            dict(detected=(False,'console')),
            dict(detected=(False,'remote')),
            dict(detected=(False,'rdp')),
            dict(detected=(None,'unknown')),
            dict(detected=('yes','child')),
            dict(detected=()),
            dict(detected=1),
            dict(error=PermissionError('denied')),
            dict(session=0),
            dict(session=True),
            dict(session=None),
            dict(state='Disconnected'),
            dict(state=None),
            dict(state_error=PermissionError('denied')),
        ):
            with self.subTest(values=values):
                self.assertFalse(ms.active_child_session(self.api(**values)))

    def test_default_api_lookup_is_guarded(self):
        api=self.api()
        with patch('child_desktop.windows',return_value=api):
            self.assertTrue(ms.active_child_session())
        with patch('child_desktop.windows',side_effect=ImportError('missing')):
            self.assertFalse(ms.active_child_session())


class SwitchTests(unittest.TestCase):
    def test_explicit_manager_cli_in_active_child_switches_runtime_only(self):
        for args in (
            request(),
            request(headless=True),
            request(exit=False,headless=False,task='coffee'),
        ):
            with self.subTest(args=args):
                panel=FakePanel(True)
                api=Mock()
                api.in_child_session.return_value=(True,'child')
                api.current_session_id.return_value=2
                api.session_state.return_value='Active'
                self.assertTrue(ms.run_managed(panel,args,api=api))
                self.assertFalse(panel.child_mode)
                self.assertIs(panel.saved_child_mode,True)
                self.assertTrue(ms.persisted_child_mode(panel))
                self.assertTrue(panel.save_config())
                self.assertIs(panel.saved_config,True)
                panel.child_control.start.assert_not_called()
                self.assertTrue(ms.restore(panel))
                self.assertTrue(panel.child_mode)
                self.assertFalse(hasattr(panel,'saved_child_mode'))
                self.assertTrue(ms.persisted_child_mode(panel))
                self.assertFalse(ms.restore(panel))

    def test_non_child_unknown_and_check_config_never_switch_or_fallback(self):
        cases=(
            ('check_config',request(check_config=True),dict(detected=(True,'child'))),
            ('missing_request',None,dict(detected=(True,'child'))),
            ('missing_task',SimpleNamespace(check_config=False),dict(detected=(True,'child'))),
            ('main_desktop',request(),dict(detected=(False,'console'))),
            ('rdp',request(),dict(detected=(False,'remote'))),
            ('unknown',request(),dict(detected=(None,'unknown'))),
            ('permission',request(),dict(error=PermissionError('denied'))),
            ('inactive',request(),dict(detected=(True,'child'),state='Disconnected')),
            ('bad_session',request(),dict(detected=(True,'child'),session=0)),
        )
        for name,args,values in cases:
            with self.subTest(name=name):
                panel=FakePanel(True)
                api=Mock()
                api.in_child_session.return_value=values.get('detected',(True,'child'))
                api.current_session_id.return_value=values.get('session',2)
                api.session_state.return_value=values.get('state','Active')
                if 'error' in values:api.in_child_session.side_effect=values['error']
                self.assertFalse(ms.run_managed(panel,args,api=api))
                self.assertTrue(panel.child_mode)
                self.assertFalse(hasattr(panel,'saved_child_mode'))
                self.assertTrue(panel.save_config())
                self.assertIs(panel.saved_config,True)
                panel.child_control.start.assert_not_called()

    def test_disabled_child_mode_is_not_enabled_or_changed(self):
        panel=FakePanel(False)
        api=Mock()
        api.in_child_session.return_value=(True,'child')
        api.current_session_id.return_value=2
        api.session_state.return_value='Active'
        self.assertFalse(ms.run_managed(panel,request(),api=api))
        self.assertFalse(panel.child_mode)
        self.assertFalse(hasattr(panel,'saved_child_mode'))
        self.assertFalse(panel.save_config())


if __name__=='__main__':
    unittest.main()
