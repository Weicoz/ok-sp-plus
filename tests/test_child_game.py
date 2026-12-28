"""Child-only game boot. No calls to actual windows, launcher, WTS or input."""
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
from PySide6.QtWidgets import QApplication

import child_game as game
import entry
import i18n
from app import Panel


class ChildPanel(SimpleNamespace):
    """Use the real translation and raw event forwarding without starting a panel."""
    set_status=Panel.set_status
    _note_prefixed=Panel._note_prefixed
    note=Panel.note


class ChildGameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.panel=ChildPanel(server_profile=entry.DEFAULT_SERVER,mouse_guard=True,
            cursor_sync=True,launcher_path='test-launcher',forward_note=Mock(),status=Mock(),
            summary=Mock(),events=Mock(),
            buttons={'background':Mock()})
        self.panel.events.count.return_value=0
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
        self.assertIn('手动处理',self.panel.forward_note.call_args.args[0])
        with patch.object(entry.Entry,'detect',return_value=entry.Cue('world')):
            self.assertEqual(self.job.detect(None,False,None).kind,'world')

    def test_child_status_translates_only_display_and_forwards_the_original_event(self):
        self.addCleanup(i18n.set_language,i18n.get_language())
        i18n.set_language('en_US')
        for text in (entry.AUTH,entry.CHARACTER,entry.PERMISSION,entry.TITLE_WAIT,
                     '国际服 · 请手动完成登录和验证，随后自动继续',
                     'Global · Europe · '+entry.LOGIN_HINTS['server']):
            self.job.progress.emit(text)
            shown=self.panel.status.setText.call_args.args[0]
            self.assertTrue(shown.startswith('Isolated Desktop · '))
            self.assertNotRegex(shown,r'[\u3400-\u9fff]')
            self.assertEqual(self.panel.summary.setText.call_args.args[0],shown)
            self.assertTrue(self.panel.events.insertItem.call_args.args[1].endswith(shown))
            self.assertEqual(self.panel.forward_note.call_args.args,('独立桌面 · '+text,))
            self.assertEqual(self.panel._status_raw,text)
        path=r'D:\中文 游戏\白银之城\Launcher.exe'
        self.job.progress.emit(path)
        self.assertEqual(self.panel.status.setText.call_args.args[0],'Isolated Desktop · '+path)
        self.assertEqual(self.panel.forward_note.call_args.args,('独立桌面 · '+path,))
        i18n.set_language('zh_CN')
        self.job.progress.emit(entry.AUTH)
        self.assertEqual(self.panel.status.setText.call_args.args[0],'独立桌面 · '+entry.AUTH)

    def test_translated_child_reward_wait_keeps_login_filter_and_completion_raw(self):
        self.addCleanup(i18n.set_language,i18n.get_language())
        i18n.set_language('en_US')
        with patch.object(entry.Entry,'detect',return_value=entry.Cue('monthly',(640,560))):
            self.assertEqual(self.job.detect(None,False,None),entry.Cue('auth'))
        for text in (entry.AUTH,'国际服 · 请手动完成登录和验证，随后自动继续'):
            self.job.progress.emit(text)
        self.panel.status.setText.assert_called_once()
        self.assertNotRegex(self.panel.status.setText.call_args.args[0],r'[\u3400-\u9fff]')
        self.panel.forward_note.assert_called_once_with('独立桌面 · 请在独立桌面手动处理月卡或奖励提示，随后自动继续')
        self.job.finished.emit(entry.PERMISSION)
        self.failed.assert_called_once_with(entry.PERMISSION)
        self.ready.assert_not_called()

    def test_cancel_invalidates_late_signals(self):
        game.cancel(self.panel)
        self.assertTrue(self.job.stop.is_set())
        with patch.object(entry.Entry,'start'):
            game.ensure_game(self.panel,self.ready,self.failed)
        replacement=self.panel._child_game
        self.job.progress.emit('stale')
        self.job.finished.emit(entry.READY)
        self.panel.forward_note.assert_not_called()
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
