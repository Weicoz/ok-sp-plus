"""Only selected, new processes in the verified child are eligible."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock,patch
import child_startup as startup


class StartupTests(unittest.TestCase):
    def setUp(self):
        self.api=Mock()
        self.api.current_session_id.return_value=1
        self.api.child_session_id.return_value=2
        self.api.in_child_session.return_value=(False,'console')
        self.api.process_session_id.side_effect=lambda pid:1 if pid==10 else 2
        self.job=startup.Cleanup(self.api,['QQ','explorer.exe'])
        self.procs=[]
        self.enum=self.enterContext(patch.object(startup.psutil,'process_iter',return_value=self.procs))

    def proc(self,pid,name='QQ.exe'):
        p=Mock(pid=pid,info={'name':name})
        p.name.return_value=name
        p.create_time.return_value=self.job.created+1
        self.procs.append(p)
        return p

    def test_only_selected_new_child_processes(self):
        host=self.proc(10)
        other=self.proc(11,'explorer.exe')
        old=self.proc(12)
        old.create_time.return_value=self.job.created-1
        reused=self.proc(13)
        reused.is_running.return_value=False
        child=self.proc(14,'qQ.EXE')
        self.assertTrue(self.job.begin())
        self.assertTrue(self.job.scan())
        for p in (host,other,old,reused):p.terminate.assert_not_called()
        child.terminate.assert_called_once()
        self.assertEqual(self.job.stopped,1)

    def test_no_child_or_wrong_session(self):
        for sid in (None,0,1):
            self.api.child_session_id.return_value=sid
            self.assertFalse(self.job.begin())
            self.assertFalse(self.job.scan())
        self.enum.assert_not_called()

    def test_expiry_and_session_change_stop_scanning(self):
        self.assertTrue(self.job.begin())
        with patch.object(startup.time,'monotonic',return_value=self.job.end):
            self.assertFalse(self.job.scan())
        self.api.child_session_id.return_value=3
        self.assertFalse(self.job.scan())
        self.enum.assert_not_called()

    def test_process_session_rechecked_before_action(self):
        p=self.proc(11)
        self.api.process_session_id.side_effect=[2,1]
        self.assertTrue(self.job.begin())
        self.job.scan()
        p.terminate.assert_not_called()

    def test_settings_are_restricted_to_supported_choices(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'choice.json'
            self.assertEqual(startup.load_selection(path),[])
            startup.save_selection(path,['QQ','Telegram','explorer.exe'])
            self.assertEqual(startup.load_selection(path),['QQ','Telegram'])
            path.write_text('["invalid.exe","Steam"]')
            self.assertEqual(startup.load_selection(path),['Steam'])
            path.write_text('invalid')
            self.assertEqual(startup.load_selection(path),[])
