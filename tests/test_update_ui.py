"""Qt tests for the PyAppify update flow, with PyAppify's network calls replaced."""
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

import update_ui as ui


def spin(until, seconds=5):
    loop = QEventLoop()
    end = time.monotonic() + seconds
    while not until() and time.monotonic() < end:
        loop.processEvents(QEventLoop.AllEvents, 20)
        time.sleep(0.01)
    return until()


class UpdatesTest(unittest.TestCase):
    def test_manual_github_proxy_survives_reopening_without_changing_source_or_key(self):
        from pyappify import package_update as pu
        info=dict(sources=['github','mirrorchyan'],chosen=True,selected='github',has_mirrorchyan_cdk=True)
        with TemporaryDirectory() as folder, patch.object(pu,'get_update_sources',return_value=info), \
             patch.object(pu,'find_app_dir',return_value=folder), \
             patch.object(pu,'set_update_source') as source, patch.object(pu,'set_mirrorchyan_cdk') as key, \
             patch.object(ui.QMessageBox,'warning') as warning:
            dlg=ui.PackageSettings(self.panel)
            self.assertTrue(dlg.proxy_address.isHidden())
            dlg.proxy_mode.setCurrentIndex(dlg.proxy_mode.findData('manual'))
            self.assertFalse(dlg.proxy_address.isHidden())
            dlg.proxy_address.setText('http://test:pass@127.0.0.1:7890')
            dlg.accept()
            warning.assert_called_once()
            self.assertNotIn('pass@',str(warning.call_args))
            self.assertFalse((Path(folder)/ui.update_proxy.FILE).exists())
            dlg.proxy_address.setText('http://127.0.0.1:7890')
            dlg.accept()
            self.assertEqual(dlg.result(),ui.QDialog.DialogCode.Accepted.value)
            reopened=ui.PackageSettings(self.panel)
            self.assertEqual(reopened.proxy_mode.currentData(),'manual')
            self.assertEqual(reopened.proxy_address.text(),'http://127.0.0.1:7890')
            self.assertEqual(reopened.source.currentData(),'github')
            self.assertEqual(reopened.key.text(),'')
            source.assert_not_called()
            key.assert_not_called()

    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.enterContext(patch.object(ui.pyappify, "app_version", "v0.1.3"))
        self.panel = p = QWidget()
        p.setAttribute(Qt.WA_DontShowOnScreen)
        p.update_button = QPushButton(p)
        p.update_status = QLabel(p)
        p.auto_update = SimpleNamespace(isChecked=lambda: True)
        p.worker = SimpleNamespace(preparing=False)
        p.running = p.entering = p.brewing = False
        p.notes = []
        p.note = p.notes.append
        self.closed = self.enterContext(patch.object(p, "close"))
        self.u = ui.Updates(p, True)
        self.u.dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(self.u.shutdown)

    def test_history_only_allows_compatible_explicit_rollback(self):
        ui.pyappify.app_version='v0.2.21'
        for tag in ('v0.2.21','v0.2.14','v0.2.19-beta','v0.2.22','../v0.2.17',None):
            self.assertFalse(self.u.can_select(tag))
        self.assertTrue(self.u.can_select('v0.2.19'))
        self.panel.history=SimpleNamespace(currentData=lambda:'v0.2.19')
        with (patch.object(ui.pyappify,'is_package_install',return_value=True),
              patch.object(self.u,'download') as download,patch.object(ui,'QMessageBox') as box,
              patch.object(ui,'QCheckBox')):
            self.panel.running=True
            self.u.select_version()
            box.assert_not_called()
            self.panel.running=False
            box.return_value.clickedButton.return_value=None
            self.u.select_version()
            download.assert_not_called()
            box.return_value.clickedButton.return_value=box.return_value.addButton.return_value
            self.u.select_version()
            download.assert_called_once_with('v0.2.19',source='github')
        self.u.packaged=False
        self.assertFalse(self.u.can_select('v0.2.19'))

    def test_rollback_backups_before_install_and_stops_on_failure(self):
        ui.pyappify.app_version='v0.2.21'
        root=self.panel.session_root=Path(self.enterContext(TemporaryDirectory()))
        self.panel.cfgpath=root/'settings-standard.json'
        extra=root/'runtime/sessions/secondary/settings-standard.json'
        extra.parent.mkdir(parents=True)
        extra.write_text('secondary')
        with (patch.object(self.u,'ready',return_value=True),patch.object(ui,'start_install') as start,
              patch.object(ui.QMessageBox,'warning')):
            self.u.stage=('v0.2.19','job')
            self.u.install()
            start.assert_not_called()
            self.panel.cfgpath.write_text('main')
            self.u.stage=('v0.2.19','job')
            self.u.install()
            start.assert_called_once_with('job')
            saved=next((root/'runtime/rollback-backups').glob('*/settings-standard.json'))
            self.assertEqual(saved.read_text(),'main')
            self.assertEqual((saved.parent/extra.relative_to(root)).read_text(),'secondary')

    def test_package_preferences_preserve_blank_and_only_clear_explicitly(self):
        info=dict(sources=['mirrorchyan','github'],selected='github',chosen=True,has_mirrorchyan_cdk=True)
        with (patch('pyappify.package_update.get_update_sources',return_value=info),
              patch('pyappify.package_update.set_update_source') as source,
              patch('pyappify.package_update.set_mirrorchyan_cdk') as key):
            dialog=ui.PackageSettings(self.panel)
            self.assertEqual(dialog.source.currentData(),'github')
            self.assertEqual(dialog.key.echoMode(),ui.QLineEdit.Password)
            dialog.accept()
            key.assert_not_called()
            source.assert_not_called()
            dialog=ui.PackageSettings(self.panel)
            dialog.source.setCurrentIndex(1)
            dialog.key.setText(" example ")
            dialog.accept()
            key.assert_called_once_with('example')
            source.assert_called_once_with('mirrorchyan')
            self.assertFalse(dialog.key.text())
            dialog=ui.PackageSettings(self.panel)
            dialog.clear_key.setChecked(True)
            dialog.accept()
            key.assert_called_with('')

    def test_package_offer_routes_to_local_manager(self):
        self.u.offered={'version':'v0.3.0'}
        with (patch.object(self.u,'ready',return_value=True),
              patch.object(ui.pyappify,'is_package_install',return_value=True),
              patch('pyappify.updates.uses_launcher',return_value=False),
              patch.object(ui.pyappify,'open_updater') as git,
              patch.object(ui,'PackageSettings') as settings,
              patch.object(ui,'QMessageBox') as box):
            install,manager,later=object(),object(),object()
            box.return_value.addButton.side_effect=[install,manager,later]
            box.return_value.clickedButton.return_value=manager
            self.u.offer()
            settings.assert_called_once_with(self.panel)
            git.assert_not_called()
            self.assertIsNone(self.u.job)

    def test_mirror_failure_only_uses_github_if_selected(self):
        for choice in ('cancel','edit','github'):
            with (self.subTest(choice=choice),patch.object(ui,'QMessageBox') as box,
                  patch.object(self.u,'manage_versions',return_value=False) as edit,
                  patch.object(self.u,'download') as download):
                box.return_value.addButton.side_effect=['edit','github','cancel']
                box.return_value.clickedButton.return_value=choice
                self.u.mirror_problem('CD-KEY 无效（7002）','v0.2.11')
                self.assertIn('7002',self.panel.update_status.text())
                self.assertEqual(edit.called,choice=='edit')
                if choice=='github':
                    download.assert_called_once_with('v0.2.11',source='github')
                else:
                    download.assert_not_called()

    def test_launcher_does_not_start_a_download_for_missing_or_unusable_tags(self):
        ui.pyappify.app_version='v0.2.28'
        self.panel.history=SimpleNamespace(currentData=lambda:'v0.2.28')
        with (patch.object(ui.pyappify,'is_package_install',return_value=True),
              patch.object(self.u,'download') as download, patch.object(self.u,'check') as check,
              patch.object(self.u,'select_version') as select):
            for tag in ('v0.2.14','v0.2.25','../v0.2.29','v0.2.28','',None,'v2.0.0 --flag'):
                self.u.launcher_version(tag)
            select.assert_not_called()
            check.assert_not_called()
            download.assert_not_called()

    def test_launcher_history_uses_the_existing_confirmation_and_respects_busy_state(self):
        ui.pyappify.app_version='v0.2.28'
        self.panel.history=SimpleNamespace(currentData=lambda:'v0.2.27')
        with (patch.object(ui.pyappify,'is_package_install',return_value=True),
              patch.object(self.u,'download') as download, patch.object(ui,'QMessageBox') as box,
              patch.object(ui,'QCheckBox')):
            self.panel.running=True
            self.u.launcher_version('v0.2.27')
            box.assert_not_called()
            self.panel.running=False
            box.return_value.clickedButton.return_value=None
            self.u.launcher_version('v0.2.27')
            box.return_value.exec.assert_called_once()
            download.assert_not_called()

    def test_launcher_update_only_offers_the_selected_release(self):
        ui.pyappify.app_version='v0.2.28'
        self.panel.preview_updates=ui.QCheckBox(self.panel)
        entries=[dict(version=tag) for tag in ('v0.2.31','v0.2.29','v0.2.30.dev2')]
        with (patch.object(ui.pyappify,'is_package_install',return_value=True),
              patch.object(ui.update_sources,'versions',return_value=entries) as versions,
              patch.object(self.u,'offer') as offer):
            for tag in ('v0.2.29','v0.2.30.dev2'):
                self.u.launcher_version(tag)
                self.assertTrue(spin(lambda:self.u.check_job is None))
                self.assertEqual(versions.call_args.args[0],'.dev' in tag)
                self.assertEqual(self.u.offered['version'],tag)
                self.assertEqual(list(self.u.available),[tag])
            offer.reset_mock()
            self.u.launcher_version('v0.2.33')
            self.assertTrue(spin(lambda:self.u.check_job is None))
            self.assertIsNone(self.u.offered)
            self.assertIn('不可用',self.panel.update_status.text())
            offer.assert_not_called()

    def test_launcher_check_preferences_do_not_override_disabled_session(self):
        self.panel.preview_updates=ui.QCheckBox(self.panel)
        with patch.object(self.u,'check') as check:
            self.u.startup('MANUAL_UPDATE')
            check.assert_not_called()
            self.assertFalse(self.panel.preview_updates.isChecked())
            self.u.startup('AUTO_UPDATE_PRE_RELEASE')
            self.assertTrue(self.panel.preview_updates.isChecked())
            check.assert_called_once_with(quiet=True,include_preview=True)
            check.reset_mock()
            self.u.startup('AUTO_UPDATE')
            check.assert_called_once_with(quiet=True)
            check.reset_mock()
            self.panel.auto_update=SimpleNamespace(isChecked=lambda:False)
            self.u.startup('AUTO_UPDATE_PRE_RELEASE')
            check.assert_not_called()

    def test_background_check_does_not_popup(self):
        with (patch.object(ui.update_sources,'versions',side_effect=ui.update_sources.MirrorUnavailable('超时')),
              patch.object(ui,'QMessageBox') as box):
            self.u.startup()
            self.assertTrue(spin(lambda:self.u.check_job is None))
            box.assert_not_called()
            self.assertIn('超时',self.panel.update_status.text())

    def test_download_reaches_mirror_error_dialog_and_resets_job(self):
        with (patch.object(ui.update_sources,'download',side_effect=ui.update_sources.MirrorUnavailable('7002')),
              patch.object(self.u,'mirror_problem') as problem):
            self.u.download('v0.2.11')
            self.assertTrue(spin(lambda:self.u.job is None))
            self.assertEqual(str(problem.call_args.args[0]),'7002')
            self.assertEqual(problem.call_args.args[1],'v0.2.11')
            self.assertTrue(self.panel.update_button.isEnabled())
            self.assertIsNone(self.u.stage)

    def test_newest_ignores_current_and_older(self):
        entries = [{"version": "v0.1.9"}, {"version": "v0.2.0"}, {"version": "v0.1.3"}, {"version": "v0.1.0"}]
        self.assertEqual(ui.newest(entries), {"version": "v0.2.0"})
        self.assertIsNone(ui.newest([{"version": "v0.1.3"}]))

    def test_update_text_is_only_changelog_notes(self):
        entry = {"version": "v0.2.4", "update_note": ["- 新增功能", "- 修复问题"]}
        self.assertEqual(ui.notes_text(entry), "- 新增功能\n- 修复问题")
        self.assertEqual(ui.notes_text({"version": "v0.2.4"}), "")

    def test_update_text_strips_markdown_and_caps_long_notes(self):
        entry = {"version": "v0.2.6", "update_note": [
            "## 标题",
            "- **重要** 更新 `resilience.py`",
            "---",
            "**GitHub 下载困难？** 前往 [Mirror酱下载页](https://mirrorchyan.com/zh/projects?rid=ok-sp)。",
        ]}
        text = ui.notes_text(entry)
        self.assertNotIn('**', text)
        self.assertNotIn('`', text)
        self.assertNotIn('](', text)
        self.assertIn('重要 更新 resilience.py', text)
        self.assertIn('Mirror酱下载页（https://mirrorchyan.com/zh/projects?rid=ok-sp）', text)
        self.assertNotIn('---', text)
        long = {"update_note": ["- 第%d条 "%i+("内容"*80) for i in range(60)]}
        capped = ui.notes_text(long)
        self.assertLessEqual(len(capped), ui.NOTES_LIMIT+100)
        self.assertIn('完整更新记录请前往发布页或关于页查看', capped)

    def test_stalled_startup_check_is_skipped(self):
        cancelled = threading.Event()

        def stalled(**kw):
            kw["exit_event"].wait(10)
            cancelled.set()
            raise InterruptedError

        with patch.object(ui, "CHECK_MS", 100), patch.object(ui.pyappify, "get_versions", stalled):
            self.u.startup()
            self.assertTrue(spin(lambda: self.u.check_job is None))
        self.assertTrue(cancelled.wait(2))
        self.assertTrue(self.panel.update_button.isEnabled())
        self.assertIn("超时", self.panel.update_status.text())

    def test_check_reports_latest(self):
        with patch.object(ui.pyappify, "get_versions", return_value=[{"version": "v0.1.3"}]):
            self.u.check()
            self.assertTrue(spin(lambda: self.u.check_job is None))
        self.assertIn("最新", self.panel.update_status.text())
        self.assertIsNone(self.u.offered)

    def test_progress_dialog_tracks_bytes_speed_verification_and_cancel(self):
        started = threading.Event()
        finished = threading.Event()
        def download(version, timeout, cancel, source, *, progress):
            progress.begin(20_000_000)
            progress.received(7_500_000)
            started.set()
            cancel.wait(5)
            finished.set()
            raise InterruptedError
        with patch.object(ui.update_sources, 'download', download):
            self.u.download('v0.2.29', source='github')
            self.assertTrue(started.wait(2))
            self.assertTrue(spin(lambda: self.u.speed.text().endswith('/s')))
            self.assertEqual(self.u.percent.text(), '37%')
            self.assertEqual(self.u.bar.value(), 37)
            self.assertEqual(self.u.amount.text(), '7.50 MB / 20.00 MB')
            self.u.meter.verifying()
            self.u.refresh_progress()
            self.assertIn('校验', self.u.label.text())
            self.assertEqual(self.u.speed.text(), '')
            self.u.cancel_button.click()
            self.assertTrue(finished.wait(2))
        self.assertFalse(self.u.progress_timer.isActive())
        self.assertIsNone(self.u.meter)
        self.assertIsNone(self.u.stage)
        self.closed.assert_not_called()

    def test_unknown_length_and_late_cancelled_update_cannot_affect_next_job(self):
        def hold(version, timeout, cancel, source, *, progress):
            cancel.wait(5)
            raise InterruptedError
        with patch.object(ui.update_sources, 'download', hold):
            self.u.download('v0.2.28')
            previous, old = self.u.job, self.u.meter
            old.begin(60)
            old.received(30)
            self.u.refresh_progress()
            self.assertEqual(self.u.percent.text(), '50%')
            self.u.dialog.reject()
            self.u.download('v0.2.29')
            old.received(60)
            self.u.on_downloaded(previous, ('v0.2.28', 'obsolete'), '')
            self.assertIn('连接', self.u.amount.text())
            self.assertEqual(self.u.speed.text(), '')
            self.u.meter.begin()
            self.u.meter.received(123_000)
            self.u.refresh_progress()
            self.assertEqual(self.u.percent.text(), '')
            self.assertEqual(self.u.bar.maximum(), 0)
            self.assertEqual(self.u.amount.text(), '已下载 123.00 KB')
            self.assertIsNone(self.u.stage)
            self.u.shutdown()
        self.assertFalse(self.u.progress_timer.isActive())
        self.assertFalse(self.u.dialog.isVisible())

    def test_cancelled_download_keeps_current_version(self):
        started = threading.Event()

        def download(version, timeout, exit_event, start):
            started.set()
            exit_event.wait(10)
            raise InterruptedError

        with patch("pyappify.package_update.update_to_version", download):
            self.u.download("v0.2.0")
            self.assertTrue(started.wait(2))
            self.u.dialog.reject()
        self.assertIsNone(self.u.job)
        self.assertIsNone(self.u.stage)
        self.assertIn("取消", self.panel.update_status.text())
        self.closed.assert_not_called()

    def test_download_installs_only_when_idle_and_in_front(self):
        self.panel.running = True
        result = {"job_path": "C:/app/.update/package-job.json"}
        with patch("pyappify.package_update.update_to_version", return_value=result), \
                patch.object(ui, "start_install") as start, \
                patch.object(self.panel, "isActiveWindow", return_value=True):
            self.u.download("v0.2.0")
            self.assertTrue(spin(lambda: self.u.stage is not None))
            self.assertFalse(self.u.progress_timer.isActive())
            start.assert_not_called()
            self.panel.running = False
            self.assertTrue(spin(lambda: start.called))
        start.assert_called_once_with(result["job_path"])
        self.closed.assert_called_once()
        self.assertFalse(self.u.installing)

    def test_failed_download_reports_error(self):
        with patch("pyappify.package_update.update_to_version", side_effect=OSError("timed out")), \
                patch.object(ui.QMessageBox, "warning") as warning:
            self.u.download("v0.2.0")
            self.assertTrue(spin(lambda: self.u.job is None))
        warning.assert_called_once()
        self.assertIn("timed out", self.panel.update_status.text())
        self.assertFalse(self.u.progress_timer.isActive())


if __name__ == "__main__":
    unittest.main()
