"""Child-only game boot. No calls to actual windows, launcher, WTS or input."""
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
from PySide6.QtWidgets import QApplication

import child_game as game
import entry


class ChildGameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.panel=SimpleNamespace(server_profile=entry.DEFAULT_SERVER,mouse_guard=True,
            cursor_sync=True,launcher_path='test-launcher',note=Mock(),status=Mock(),
            buttons={'background':Mock()})
        self.panel.buttons['background'].isChecked.return_value=True
        self.ready=Mock()
        self.failed=Mock()
        self.api=self.enterContext(patch.object(game,'win_api'))
        self.api.in_child_session.return_value=(True,'ok')
        self.api.current_session_id.return_value=2
        self.api.process_session_id.return_value=2
        self.api.session_state.return_value='Active'
        self.screen=self.enterContext(patch.object(game,'screen'))
        self.screen.locate.return_value=123
        self.screen.game_identity.return_value=(123,112,100.)
        self.screen.read_only.return_value=False
        self.screen.binding.return_value=None
        self.screen.game_pids.return_value=set()
        self.channel=self.enterContext(patch.object(entry,'game_channel',return_value=None))
        self.enterContext(patch.object(entry,'multiple_game_windows',return_value=False))
        self.listing=self.enterContext(patch.object(game.win32ts,'WTSEnumerateProcesses',return_value=[]))
        self.login=self.enterContext(patch.object(entry.Entry,'loop',autospec=True,return_value=entry.READY))
        self.job=game._GameEntry(self.panel,self.ready,self.failed)
        self.panel._child_game=self.job

    def run_job(self):
        return self.job.loop(self.panel.launcher_path,None)

    def test_existing_window_stays_on_task_page(self):
        self.assertEqual(self.run_job(),entry.READY)
        self.login.assert_not_called()
        self.listing.assert_not_called()

    def test_no_host_or_disconnected_input(self):
        self.api.in_child_session.return_value=(False,'console')
        self.assertIn('独立桌面',self.run_job())
        self.api.in_child_session.return_value=(True,'child')
        self.api.session_state.return_value='Disconnected'
        self.assertIn('已断开',self.run_job())
        self.screen.locate.assert_not_called()
        self.login.assert_not_called()

    def test_permission_identity_and_server(self):
        self.screen.read_only.return_value=True
        self.assertEqual(self.run_job(),entry.PERMISSION)
        self.screen.read_only.return_value=False
        self.api.process_session_id.return_value=1
        self.assertIn('窗口已变化',self.run_job())
        self.api.process_session_id.return_value=2
        self.channel.return_value=entry.GLOBAL_LAUNCHER
        self.assertIn('区服',self.run_job())
        self.login.assert_not_called()

    def test_other_session_or_stale_binding_does_not_launch(self):
        self.screen.locate.return_value=0
        for name in (entry.GAME,entry.LAUNCHER,entry.GLOBAL_LAUNCHER):
            self.listing.return_value=[(1,213,name.upper(),None)]
            self.assertIn('主桌面',self.run_job())
        self.listing.return_value=[]
        self.screen.binding.return_value=(123,112,100.)
        self.assertIn('绑定窗口',self.run_job())
        self.login.assert_not_called()

    def test_cold_start_uses_entry_without_rewards_and_rechecks_window(self):
        self.listing.return_value=[(1,211,entry.STUB,None),(2,213,entry.LAUNCHER,None)]
        self.screen.locate.side_effect=[0,123]
        with patch.object(game.psutil,'Process'),patch.object(entry,'official',return_value=False):
            self.assertEqual(self.run_job(),entry.READY)
        self.login.assert_called_once_with(self.job,'test-launcher',None)
        self.assertTrue(self.job.plan.launch)
        self.assertFalse(self.job.plan.monthly_prompt)
        self.assertTrue(self.job.plan.background)
        self.assertIs(self.job.server_profile,self.panel.server_profile)
        self.screen.game_identity.assert_called_once_with(123)

    def test_retry_during_login_cannot_skip_to_task(self):
        self.screen.locate.side_effect=[0,123]
        self.login.side_effect=[RuntimeError('read error'),entry.STOP]
        with self.assertRaises(RuntimeError):self.run_job()
        self.assertEqual(self.run_job(),entry.STOP)
        self.assertEqual(self.login.call_count,2)

    def test_monthly_or_reward_has_no_click_point(self):
        for kind in (*entry.CARDS,'reward'):
            with patch.object(entry.Entry,'detect',return_value=entry.Cue(kind,(123,45))):
                cue=self.job.detect(None,False,None)
            self.assertEqual(cue.kind,'auth')
            self.assertFalse(cue.point)
        self.assertIn('手动处理',self.panel.note.call_args.args[0])
        with patch.object(entry.Entry,'detect',return_value=entry.Cue('world')):
            self.assertEqual(self.job.detect(None,False,None).kind,'world')

    def test_cancel_invalidates_late_signals(self):
        game.cancel(self.panel)
        self.assertTrue(self.job.stop.is_set())
        with patch.object(entry.Entry,'start'):
            game.ensure_game(self.panel,self.ready,self.failed)
        replacement=self.panel._child_game
        self.job.progress.emit('stale')
        self.job.finished.emit(entry.READY)
        self.panel.note.assert_not_called()
        self.ready.assert_not_called()
        self.assertIs(self.panel._child_game,replacement)
        replacement.finished.emit(entry.PERMISSION)
        self.failed.assert_called_once_with(entry.PERMISSION)
        self.assertIsNone(self.panel._child_game)

    def test_completion_runs_on_qt_thread_once(self):
        game.cancel(self.panel)
        caller=threading.get_ident()
        seen=[]
        game.ensure_game(self.panel,lambda:seen.append(threading.get_ident()),self.failed)
        self.panel._child_game.thread.join(3)
        self.assertEqual(seen,[])
        self.app.processEvents()
        self.failed.assert_not_called()
        self.assertEqual(seen,[caller])
