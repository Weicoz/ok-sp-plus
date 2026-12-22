"""No real scheduler registration, desktop connection or game input."""
from pathlib import Path
import subprocess
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import child_launch as start


class ChildLaunchTests(unittest.TestCase):
    def setUp(self):
        self.user=r'PC\Alice'
        self.key='0a'*16
        self.service=Mock()
        self.folder=self.service.GetFolder.return_value
        self.register=self.folder.RegisterTaskDefinition
        self.run=self.register.return_value.RunEx
        self.api=Mock()
        self.api.current_session_id.return_value=1
        self.api.in_child_session.return_value=(False,'console')
        self.api.child_session_id.return_value=2
        self.api.session_state.return_value='Active'
        self.api.is_elevated.return_value=False
        self.account=self.enterContext(patch('win32ts.WTSQuerySessionInformation'))
        self.account.side_effect=['alice','pc']*3
        self.root=Path(self.enterContext(TemporaryDirectory()))/'安装 文件'
        self.root.mkdir()
        self.python=self.root/'python.exe'
        self.pyw=self.root/'pythonw.exe'
        self.app=self.root/'app.py'
        for path in (self.python,self.pyw,self.app):path.touch()
        self.enterContext(patch.object(start,'ROOT',self.root))
        self.enterContext(patch.object(start.sys,'executable',str(self.python)))
        self.process=Mock(pid=42,info={'name':'pythonw.exe'})
        self.process.exe.return_value=str(self.pyw)
        self.args=[str(self.app),'--child-executor',self.key]
        self.process.cmdline.return_value=[str(self.pyw),*self.args]
        self.api.process_session_id.return_value=2
        self.enterContext(patch.object(start.psutil,'process_iter',return_value=[self.process]))

    def dispatch(self):
        return start._dispatch(self.service,self.api,2,self.user,self.key)

    def test_restrict_registration_and_session_and_clean_after_start(self):
        self.run.side_effect=lambda *_:self.folder.DeleteTask.assert_not_called()
        self.assertEqual(self.dispatch(),42)
        task=self.service.NewTask.return_value
        self.assertEqual(task.Principal.UserId,self.user)
        self.assertEqual(task.Principal.RunLevel,0)
        self.assertEqual(task.Principal.LogonType,3)
        task.Triggers.Create.assert_not_called()
        action=task.Actions.Create.return_value
        self.assertEqual(action.Path,str(self.pyw))
        self.assertEqual(action.WorkingDirectory,str(self.root))
        self.assertEqual(action.Arguments,subprocess.list2cmdline(self.args))
        name=self.register.call_args.args[0]
        self.register.assert_called_once_with(name,task,2,self.user,None,3)
        self.run.assert_called_once_with(None,4,2,self.user)
        self.folder.DeleteTask.assert_called_once_with(name,0)

    def test_only_already_elevated_host_requests_highest(self):
        self.api.is_elevated.return_value=True
        self.dispatch()
        self.assertEqual(self.service.NewTask.return_value.Principal.RunLevel,1)

    def test_invalid_identity_and_arguments(self):
        for sid,key in [(0,self.key),(True,self.key),(2,'--other'),(2,self.key+'\n'),(2,None)]:
            with self.assertRaises(RuntimeError):start.launch(sid,key)
        self.account.side_effect=['Bob','PC']
        with self.assertRaisesRegex(RuntimeError,'相同'):self.dispatch()
        self.register.assert_not_called()

    def test_disconnected_or_nested(self):
        self.api.session_state.return_value='Disconnected'
        with self.assertRaises(RuntimeError):self.dispatch()
        self.api.session_state.return_value='Active'
        self.api.in_child_session.return_value=(True,'remote')
        with self.assertRaises(RuntimeError):self.dispatch()
        self.register.assert_not_called()

    def test_session_change_after_registration(self):
        self.api.child_session_id.side_effect=[2,3]
        with self.assertRaisesRegex(RuntimeError,'连接已变化'):self.dispatch()
        self.run.assert_not_called()
        self.folder.DeleteTask.assert_called_once()

    def test_do_not_delete_on_registration_error(self):
        self.register.side_effect=OSError()
        with self.assertRaises(OSError):self.dispatch()
        self.folder.DeleteTask.assert_not_called()

    def test_cleanup_even_when_runex_raises(self):
        self.run.side_effect=OSError()
        with self.assertRaises(OSError):self.dispatch()
        self.folder.DeleteTask.assert_called_once()

    def test_do_not_use_scheduler_engine_or_wrong_process(self):
        self.api.process_session_id.return_value=1
        self.assertIsNone(start._executor_pid(self.api,2,self.pyw,self.args))
        self.api.process_session_id.return_value=2
        self.process.cmdline.return_value[-1]='another'
        with patch.object(start.time,'monotonic',side_effect=[0,0,10]),patch.object(start.time,'sleep'):
            with self.assertRaisesRegex(RuntimeError,'未检测到'):self.dispatch()
        self.folder.DeleteTask.assert_called_once()
