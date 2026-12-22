"""Offline tests for handoff, viewer controls and reconnect. No WTS or RDP calls."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

import child_desktop as desktop


class FakeView(QWidget):
    connected=Signal()
    disconnected=Signal(int)
    login_complete=Signal()
    logon_error=Signal(int)

    def __init__(self,parent):
        super().__init__(parent)
        self.start=Mock()
        self.set_view_only=Mock()
        self.dispose=Mock()


class ViewerDependencies(unittest.TestCase):
    def test_missing_comtypes_explains_which_environment_needs_repair(self):
        with patch.dict('sys.modules',{'comtypes':None,'comtypes.client':None}):
            with self.assertRaisesRegex(RuntimeError,'comtypes.*requirements.txt'):
                desktop.prepare_viewer()


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.panel=SimpleNamespace(
            child_control=SimpleNamespace(active=False,stop=Mock()),cfgpath=self.root/'settings-standard.json',
            suite=SimpleNamespace(running=False,busy=lambda:False),
            worker=SimpleNamespace(probe=False),next_session=None,close=Mock(return_value=True),
            updates=SimpleNamespace(installing=False,job=None,stage=None,check_job=None))
        self.api=self.enterContext(patch.object(desktop,'windows')).return_value
        self.api.in_child_session.return_value=(False,'console')
        self.api.is_enabled.return_value=True
        self.prepare=self.enterContext(patch.object(desktop,'prepare_viewer',return_value=FakeView))
        self.messages=self.enterContext(patch.object(desktop,'QMessageBox',wraps=QMessageBox))
        self.messages.Yes,self.messages.No=QMessageBox.Yes,QMessageBox.No
        self.messages.question.return_value=QMessageBox.Yes
        self.messages.warning.return_value=QMessageBox.Ok
        self.messages.information.return_value=QMessageBox.Ok
        self.addCleanup(desktop.dispose_desktop,self.panel)

    def begin(self,sid=None):
        self.panel.child_mode=True
        self.panel.child_control.active=True
        self.api.current_session_id.return_value=1
        self.api.child_session_id.return_value=sid
        self.api.session_state.return_value='Active'
        self.ready,self.failed=Mock(),Mock()
        desktop.ensure_connected(self.panel,self.ready,self.failed)
        host=self.panel._desktop_host
        self.ready.assert_not_called()
        host.poll()
        return host

    def test_auto_connect_login_and_reuse(self):
        host=self.begin()
        view=host.dialog.view
        self.panel.close.assert_not_called()
        view.start.assert_called_once_with((1920,1080))
        self.api.child_session_id.return_value=2
        view.connected.emit()
        host.poll()
        self.ready.assert_not_called()
        view.login_complete.emit()
        host.poll()
        host.poll()
        self.ready.assert_called_once_with(2)
        self.failed.assert_not_called()
        self.assertTrue(host.dialog.observe.isChecked())
        desktop.ensure_connected(self.panel,self.ready,self.failed)
        host.poll()
        self.assertEqual(self.ready.call_count,2)
        view.start.assert_called_once()
        view.disconnected.emit(12)
        self.panel.child_control.stop.assert_called_once()
        self.assertFalse(host.timer.isActive())

    def test_manual_preview_can_connect_before_child_task(self):
        self.panel.child_mode=True
        self.api.child_session_id.return_value=None
        desktop.request_desktop(self.panel)
        host=self.panel._desktop_host
        self.assertFalse(host.dialog.isModal())
        host.dialog.resolution.setCurrentIndex(1)
        host.dialog.connect_button.click()
        host.dialog.view.start.assert_called_once_with((1280,720))
        host.dialog.view.login_complete.emit()
        self.begin(4)
        self.ready.assert_called_once_with(4)
        host.dialog.view.start.assert_called_once()

    def test_no_duplicate_dispatch_or_late_login_after_cancel(self):
        host=self.begin()
        duplicate=Mock()
        desktop.ensure_connected(self.panel,self.ready,duplicate)
        duplicate.assert_called_once()
        desktop.cancel_connect(self.panel)
        self.api.child_session_id.return_value=3
        host.dialog.view.login_complete.emit()
        host.poll()
        self.ready.assert_not_called()
        self.failed.assert_not_called()
        self.assertFalse(host.timer.isActive())

    def test_active_external_preview_needs_no_new_connection(self):
        host=self.begin(7)
        self.ready.assert_called_once_with(7)
        self.prepare.assert_not_called()
        self.assertIsNone(host.dialog)
        self.api.child_session_id.return_value=8
        host.poll()
        self.panel.child_control.stop.assert_called_once()
        self.assertFalse(host.timer.isActive())

    def test_auto_connect_disconnected_guest_requires_login(self):
        self.api.session_state.side_effect=lambda _:'Disconnected'
        host=self.begin(5)
        host.dialog.view.start.assert_called_once()
        self.ready.assert_not_called()
        host.dialog.view.disconnected.emit(72)
        self.failed.assert_called_once()
        self.assertIsNone(host.pending)

    def test_automatic_connection_does_not_kill_startup_apps(self):
        (self.root/'settings-child-desktop.json').write_text('["Steam"]')
        host=self.begin()
        self.assertTrue(host.dialog.choices['Steam'].isChecked())
        self.messages.question.assert_not_called()
        self.assertIsNone(host.dialog.cleanup)
        host.deadline=0
        host.poll()
        self.failed.assert_called_once()
        self.ready.assert_not_called()

    def test_auto_connect_close_disposes_preview_and_cancels_start(self):
        host=self.begin()
        window=host.dialog
        self.assertTrue(window.close())
        self.failed.assert_called_once()
        self.ready.assert_not_called()
        window.view.dispose.assert_called_once()
        self.assertIsNone(host.dialog)
        self.assertFalse(host.timer.isActive())

    def test_auto_connect_never_enables_windows_without_consent(self):
        self.api.is_enabled.return_value=False
        self.messages.question.return_value=QMessageBox.No
        host=self.begin()
        self.api.enable.assert_not_called()
        self.ready.assert_not_called()
        self.failed.assert_called_once()
        self.assertIsNone(host.dialog)

    def test_auto_connect_refuses_nested_session(self):
        self.api.in_child_session.return_value=(True,'child')
        self.begin(1)
        self.prepare.assert_not_called()
        self.ready.assert_not_called()
        self.failed.assert_called_once()

    def test_busy_runner_cannot_switch_or_enable(self):
        self.panel.suite.running=True
        desktop.request_desktop(self.panel)
        self.prepare.assert_not_called()
        self.panel.close.assert_not_called()
        self.api.enable.assert_not_called()

    def test_no_nested_desktop(self):
        self.api.in_child_session.return_value=(True,'child')
        desktop.request_desktop(self.panel)
        self.prepare.assert_not_called()
        self.panel.close.assert_not_called()

    def test_enable_needs_admin_and_consent(self):
        self.api.is_enabled.return_value=False
        self.api.is_elevated.return_value=False
        desktop.request_desktop(self.panel)
        self.messages.question.assert_not_called()
        self.api.is_elevated.return_value=True
        self.messages.question.return_value=QMessageBox.No
        desktop.request_desktop(self.panel)
        self.messages.question.assert_called_once()
        self.api.enable.assert_not_called()
        self.panel.close.assert_not_called()

    def test_failed_activation_keeps_original_panel(self):
        self.api.is_enabled.return_value=False
        self.api.is_elevated.return_value=True
        self.api.enable.return_value=True
        desktop.request_desktop(self.panel)
        self.api.enable.assert_called_once_with(True)
        self.panel.close.assert_not_called()
        self.messages.warning.assert_called_once()

    def test_busy_during_confirmation(self):
        def confirm(*args):
            self.panel.pending_command=True
            return QMessageBox.Yes
        self.messages.question.side_effect=confirm
        desktop.request_desktop(self.panel)
        self.panel.close.assert_not_called()

    def test_handoff_only_on_accept(self):
        self.messages.question.return_value=QMessageBox.No
        desktop.request_desktop(self.panel)
        self.panel.close.assert_not_called()
        self.messages.question.return_value=QMessageBox.Yes
        self.panel.close.return_value=False
        desktop.request_desktop(self.panel)
        self.assertFalse(self.panel.open_child_desktop)
        self.panel.close.return_value=True
        desktop.request_desktop(self.panel)
        self.assertTrue(self.panel.open_child_desktop)
        self.api.enable.assert_not_called()

    def test_viewer_reconnect_and_view_only(self):
        dialog=desktop.Desktop(FakeView)
        self.addCleanup(dialog.deleteLater)
        dialog.resolution.setCurrentIndex(1)
        dialog.observe.setChecked(True)
        dialog.view.set_view_only.assert_called_once_with(True)
        dialog.start()
        dialog.start()
        dialog.view.start.assert_called_once_with((1280,720))
        self.assertFalse(dialog.connect_button.isEnabled())
        dialog.view.connected.emit()
        dialog.view.login_complete.emit()
        self.assertIn('已登录',dialog.state.text())
        self.messages.question.return_value=QMessageBox.No
        self.assertFalse(dialog.close())
        dialog.view.disconnected.emit(1)
        self.assertTrue(dialog.connect_button.isEnabled())
        self.assertTrue(dialog.resolution.isEnabled())
        self.assertTrue(dialog.view.isHidden())
        dialog.view.start.side_effect=OSError('test')
        dialog.start()
        self.assertFalse(dialog.active)
        self.messages.warning.assert_called_once()

    def test_cleanup_needs_consent_and_skips_reconnect(self):
        dialog=desktop.Desktop(FakeView)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(any(box.isChecked() for box in dialog.choices.values()))
        dialog.choices['QQ'].setChecked(True)
        self.api.child_session_id.return_value=None
        self.messages.question.return_value=QMessageBox.No
        dialog.start()
        dialog.view.start.assert_not_called()
        self.assertFalse(dialog.active)
        self.api.child_session_id.return_value=2
        dialog.start()
        dialog.view.login_complete.emit()
        self.assertIsNone(dialog.cleanup)
        self.assertFalse(dialog.cleanup_timer.isActive())

    def test_cleanup_stops_after_disconnect(self):
        dialog=desktop.Desktop(FakeView)
        self.addCleanup(dialog.deleteLater)
        dialog.choices['Steam'].setChecked(True)
        self.api.child_session_id.return_value=None
        self.api.current_session_id.return_value=1
        dialog.start()
        self.api.child_session_id.return_value=2
        with patch('child_startup.psutil.process_iter',return_value=[]):
            dialog.view.login_complete.emit()
            self.assertTrue(dialog.cleanup_timer.isActive())
            dialog.view.disconnected.emit(4)
        self.assertFalse(dialog.cleanup_timer.isActive())
        self.assertIsNone(dialog.cleanup)

    def test_disabled_feature_refuses_connect(self):
        self.api.is_enabled.return_value=False
        dialog=desktop.Desktop(FakeView)
        self.addCleanup(dialog.deleteLater)
        dialog.start()
        dialog.view.start.assert_not_called()
        self.api.enable.assert_not_called()
        self.assertTrue(dialog.connect_button.isEnabled())

    def test_lock_is_per_windows_session(self):
        with TemporaryDirectory() as root,patch('win32ts.ProcessIdToSessionId',return_value=11) as sid:
            lock=desktop.view_lock(root)
            self.assertTrue(lock.tryLock(0))
            try:
                self.assertTrue(desktop.viewer_running(root))
                sid.return_value=12
                self.assertFalse(desktop.viewer_running(root))
            finally:
                lock.unlock()
            sid.return_value=11
            self.assertFalse(desktop.viewer_running(root))

    def test_reconnect_only_for_child_owner(self):
        lock=Mock()
        lock.getLockInfo.return_value=(123,'host','app')
        self.api.child_session_id.return_value=11
        with patch.object(desktop,'show_desktop') as show:
            self.api.process_session_id.return_value=9
            self.assertFalse(desktop.offer_reconnect('runtime',lock))
            self.messages.question.assert_not_called()
            self.api.process_session_id.return_value=11
            self.assertTrue(desktop.offer_reconnect('runtime',lock))
            show.assert_called_once_with('runtime')
