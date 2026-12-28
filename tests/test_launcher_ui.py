"""First-run tests use temporary empty launcher files, never a running game."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer,Qt
from PySide6.QtWidgets import QApplication
import app
import launcher_ui as ui


class LauncherPreferences(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.cfg=self.root/'settings-standard.json'
        root=self.root/'示例 游戏'/'SilverPalaceLauncherCN'
        self.exe=root/'Launcher.exe'
        for path in (self.exe,root/'Silver Palace'/'SilverPalaceClient.exe',
                     root/'1.0'/'SilverPalaceLauncherCN.exe'):
            path.parent.mkdir(parents=True,exist_ok=True)
            path.touch()
        self.enterContext(patch.object(app,'CONFIG',self.root))
        self.enterContext(patch.object(app.Worker,'loop'))
        self.enterContext(patch.object(app,'locate',return_value=0))
        self.enterContext(patch.object(app,'read_only',return_value=False))
        self.discover=self.enterContext(patch.object(ui,'discover',return_value=''))
        self.daily=self.enterContext(patch.object(app.Daily,'begin'))

    def panel(self):
        p=app.Panel()
        self.addCleanup(p.close)
        p.window_monitor.stop()
        p.setAttribute(Qt.WA_DontShowOnScreen)
        p.show()
        return p

    def data(self):
        return json.loads(self.cfg.read_text(encoding='utf-8'))

    def respond(self,p,accept=True,settings=False,browse=False):
        real=ui.LauncherDialog
        class AutoDialog(real):
            def exec(self):
                self.setAttribute(Qt.WA_DontShowOnScreen)
                if browse:QTimer.singleShot(0,self.browse.click)
                QTimer.singleShot(0,self.confirm.click if accept else self.later.click)
                QTimer.singleShot(1000,self.reject)
                return super().exec()
        with patch.object(ui,'LauncherDialog',AutoDialog):
            if settings:p.entry_browse.click()
            else:ui.choose_launcher(p,first=True)
        self.assertTrue(p.timer.isActive())
        p.timer.stop()
        self.assertFalse(p.running or p.brewing or p.entering)

    def test_new_user_confirms_detected_path_once(self):
        self.discover.return_value=str(self.exe)
        p=self.panel()
        self.assertFalse(p.launcher_setup_done)
        self.assertFalse(self.data()['launcher_path'])
        self.respond(p)
        self.daily.assert_not_called()
        self.assertEqual(self.data()['launcher_path'],str(self.exe))
        self.assertTrue(self.data()['launcher_setup_done'])
        self.discover.return_value=''
        fresh=self.panel()
        with patch.object(ui,'LauncherDialog') as dialog:
            ui.choose_launcher(fresh,first=True)
            dialog.assert_not_called()
        self.assertTrue(fresh.pages['settings'].isAncestorOf(fresh.entry_browse))
        self.assertTrue(fresh.pages['settings'].isAncestorOf(fresh.entry_record))
        self.assertFalse(fresh.tasks.isAncestorOf(fresh.entry_path))
        self.assertIn('示例 游戏',fresh.entry_path.text())
        fresh.entry_record.setChecked(False)
        fresh.start_daily()
        self.assertEqual(self.daily.call_args.args[1:],(str(self.exe),None))
        self.assertFalse(fresh.entry_browse.isEnabled())
        fresh.entry_done('模拟完成')

    def test_global_launcher_selection_is_saved_without_launching(self):
        binary=self.root/'Global'/'SilverPalaceLauncherGlobal.exe'
        binary.parent.mkdir()
        binary.touch()
        p=self.panel()
        with patch.object(ui.QFileDialog,'getOpenFileName',return_value=(str(binary),'')) as picker:
            self.respond(p,settings=True,browse=True)
        self.assertIn(binary.name,picker.call_args.args[-1])
        self.assertIn('国际服',p.entry_path.text())
        self.assertEqual(self.data()['launcher_path'],str(binary))
        self.discover.return_value=str(self.exe)
        self.assertEqual(self.panel().launcher_candidate,str(binary))
        self.daily.assert_not_called()

    def test_launcher_is_valid_when_game_folder_is_elsewhere(self):
        # A custom game install path leaves only the launcher and its version
        # folder under SilverPalaceLauncherCN.
        (self.root/'示例 游戏'/'SilverPalaceLauncherCN'/'Silver Palace'/'SilverPalaceClient.exe').unlink()
        self.assertTrue(ui.official(str(self.exe)))
        self.discover.return_value=str(self.exe)
        self.assertEqual(ui.current_path(''),str(self.exe))

    def test_launcher_validation_reports_specific_reason(self):
        from entry import official_error
        self.assertEqual(official_error(str(self.exe)),'')
        self.assertIn('文件名不是 Launcher.exe',official_error(str(self.exe.with_name('Other.exe'))))
        badroot=self.root/'OtherFolder'
        badroot.mkdir()
        bad=badroot/'Launcher.exe'
        bad.touch()
        self.assertIn('SilverPalaceLauncherCN',official_error(str(bad)))
        self.exe.unlink()
        self.assertIn('找不到 Launcher.exe',official_error(str(self.exe)))
        self.exe.touch()
        (self.exe.parent/'1.0'/'SilverPalaceLauncherCN.exe').unlink()
        self.assertIn('版本子目录',official_error(str(self.exe)))
        self.assertFalse(ui.official(str(self.exe)))

    def test_dialog_shows_specific_reason(self):
        p=self.panel()
        picker=ui.LauncherDialog(p,'',False)
        wrong=self.exe.with_name('NotLauncher.exe')
        wrong.touch()
        picker.set_candidate(str(wrong),'已选择启动器')
        picker.invalid()
        self.assertIn('文件名不是 Launcher.exe',picker.error.text())

    def test_dialog_translates_known_errors_without_translating_paths_or_other_text(self):
        from entry import PERMISSION,MONTHLY_DISABLED,MONTHLY_RECORDED,STAGE_NAMES
        self.addCleanup(ui.i18n.set_language,ui.i18n.get_language())
        ui.i18n.set_language('en_US')
        picker=ui.LauncherDialog(None,str(self.exe),False)
        self.addCleanup(picker.close)
        self.assertEqual(picker.location.text(),str(self.exe))
        self.assertEqual(picker.location.toolTip(),str(self.exe))
        other=self.root/'另一个安装位置'
        other.mkdir()
        bad=other/'Launcher.exe'
        bad.touch()
        for path in (self.exe.with_name('Other.exe'),other/'SilverPalaceLauncherCN.exe',bad,None):
            picker.set_candidate(str(path) if path else '','已选择启动器')
            picker.invalid()
            self.assertFalse(picker.confirm.isEnabled())
            self.assertIn('Could not verify official launcher',picker.error.text())
            self.assertNotRegex(picker.error.text()+picker.location.text(),r'[\u3400-\u9fff]')
        note=r'D:\我自己的游戏\{任意文本} · 30 米 · 前进'
        with patch.object(ui,'official_error',return_value=note):
            picker.set_candidate(str(bad),'已选择启动器')
            picker.invalid()
            self.assertEqual(picker.location.text(),note)
            self.assertTrue(picker.error.text().endswith(note))
        for text in (PERMISSION,MONTHLY_DISABLED,MONTHLY_RECORDED,*STAGE_NAMES.values()):
            self.assertNotRegex(ui.i18n.translate_event(text),r'[\u3400-\u9fff]')
        ui.i18n.set_language('zh_CN')
        picker.invalid(str(bad))
        self.assertIn('版本子目录',picker.error.text())

    def test_launch_and_server_help_follow_language_without_changing_user_values(self):
        from PySide6.QtWidgets import QLabel
        import server_ui
        from server_profile import ServerProfile
        self.addCleanup(ui.i18n.set_language,ui.i18n.get_language())
        p=self.panel()
        profile=ServerProfile('global','我的区服',uid='1000000001')
        launcher=ui.LauncherDialog(p,str(self.exe),False)
        region=server_ui.ServerDialog(p,profile)
        self.addCleanup(launcher.close)
        self.addCleanup(region.close)
        def labels(parent):
            return '\n'.join(w.text() for w in parent.findChildren(QLabel))
        for language in ('en_US','zh_CN'):
            ui.i18n.set_language(language)
            english=language=='en_US'
            self.assertIn('CN' if english else '国服',p.daily_launch.toolTip())
            self.assertIn('no linked UID' if english else '未绑定 UID',p.daily_launch.toolTip())
            self.assertIn('once' if english else '一次',p.daily_launch.toolTip())
            self.assertIn('Follow Tracked Quest' if english else '跟随追踪任务',labels(p))
            self.assertIn('Skip Story' if english else '跳过剧情',labels(p))
            self.assertIn('English' if english else '英文',labels(launcher))
            self.assertIn('Simplified Chinese' if english else '简体中文',labels(launcher))
            self.assertIn('English' if english else '英文',labels(region))
            self.assertIn('One-Click Login' if english else '一键登录',labels(region))
            self.assertEqual(launcher.location.text(),str(self.exe))
            self.assertEqual(region.server.text(),profile.server)
            self.assertEqual(region.uid.text(),profile.uid)
        self.daily.assert_not_called()

    def test_skip_then_select_from_settings(self):
        p=self.panel()
        self.respond(p,accept=False)
        self.assertTrue(self.data()['launcher_setup_done'])
        self.assertEqual(self.data()['launcher_path'],'')
        fresh=self.panel()
        self.assertTrue(fresh.launcher_setup_done)
        fresh.timer.stop()
        picker=ui.LauncherDialog(fresh,'',False)
        self.assertFalse(picker.confirm.isEnabled())
        with patch.object(ui.QFileDialog,'getOpenFileName',
                          side_effect=[(str(self.root/'Launcher.exe'),''),('',''),(str(self.exe),'')]):
            picker.choose()
            self.assertFalse(picker.confirm.isEnabled())
            self.assertFalse(picker.error.isHidden())
            picker.choose()
            self.assertFalse(picker.confirm.isEnabled())
            picker.choose()
            self.assertTrue(picker.confirm.isEnabled())
        self.exe.unlink()
        picker.save()
        self.assertFalse(picker.confirm.isEnabled())
        self.assertIn('找不到 Launcher.exe',picker.error.text())
        self.assertNotEqual(picker.result(),ui.QDialog.Accepted)
        self.exe.touch()
        fresh.timer.start()
        with patch.object(ui.QFileDialog,'getOpenFileName',return_value=(str(self.exe),'')):
            self.respond(fresh,settings=True,browse=True)
        self.assertEqual(self.data()['launcher_path'],str(self.exe))
        fresh.timer.start()
        self.respond(fresh,accept=False,settings=True)
        self.assertEqual(self.data()['launcher_path'],str(self.exe))
        self.daily.assert_not_called()

    def test_server_settings_reload_isolates_queue_and_goals(self):
        import server_ui
        from server_profile import ServerProfile
        profile=ServerProfile('global','EU',60,265,2,'1000000001')
        old=self.panel()
        previous=old.suite.j.path
        old.suite.j.save()
        before=previous.read_bytes()
        class SaveDialog(server_ui.ServerDialog):
            def exec(self):
                self.channel.setCurrentIndex(1)
                self.server.setText('EU')
                self.uid.setText(profile.uid)
                self.zone.setCurrentIndex(self.offsets.index(60))
                self.reset.setTime(server_ui.QTime(4,25))
                self.weekday.setCurrentIndex(2)
                self.save()
                return self.result()
        with patch.object(server_ui,'ServerDialog',SaveDialog), \
             patch.object(server_ui.QMessageBox,'information',side_effect=AssertionError('settings blocked')):
            server_ui.edit_profile(old)
        self.assertTrue(old.reload_profile)
        self.assertIsNotNone(old.next_session)
        fresh=self.panel()
        self.assertEqual(fresh.server_profile,profile)
        self.assertEqual(fresh.daily.server_profile,profile)
        self.assertEqual(fresh.suite.goals.server,profile)
        self.assertEqual(fresh.suite.j.path.parent,profile.workspace(previous.parent))
        self.assertEqual(fresh.suite.goals.folder,fresh.suite.j.path.parent)
        self.assertFalse(fresh.suite.rotate_at_time.isEnabled())
        self.assertFalse(fresh.suite.start(rotation=[]))
        self.assertEqual(previous.read_bytes(),before)
        self.assertNotIn(profile.uid,server_ui.summary(profile))
        self.daily.assert_not_called()

    def test_bad_profile_cannot_be_saved_or_change_active_task(self):
        import server_ui
        p=self.panel()
        dialog=server_ui.ServerDialog(p,p.server_profile)
        dialog.server.setText('../bad')
        dialog.save()
        self.assertFalse(dialog.error.isHidden())
        self.assertNotEqual(dialog.result(),ui.QDialog.Accepted)
        with patch.object(p.suite,'busy',return_value=True), \
             patch.object(server_ui.QMessageBox,'information') as warn, \
             patch.object(server_ui,'ServerDialog') as editor:
            server_ui.edit_profile(p)
            warn.assert_called_once()
            editor.assert_not_called()
        self.assertIsNone(p.next_session)

    def test_legacy_auto_path_does_not_interrupt_upgrade(self):
        self.cfg.write_text('{"launcher_path":"","entry_record":false}',encoding='utf-8')
        self.discover.return_value=str(self.exe)
        p=self.panel()
        self.assertTrue(p.launcher_setup_done)
        self.assertFalse(p.entry_record.isChecked())
        self.assertEqual(p.launcher_path,'')
        self.assertIn(str(self.exe),p.entry_path.text())

    def test_stale_legacy_path_prompts_without_running(self):
        self.cfg.write_text('{"launcher_path":"missing.exe"}',encoding='utf-8')
        p=self.panel()
        self.assertFalse(p.launcher_setup_done)
        self.respond(p,accept=False)
        self.daily.assert_not_called()
