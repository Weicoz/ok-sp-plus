"""Offline checks for the launcher, settings, game prompt and exit boundaries."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch,Mock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel
import app
import daily
from entry import Cue
from screen import Capture
import update_ui as ui


class ManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def setUp(self):
        base=tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.root=Path(base.name)

    def test_close_only_this_installations_launcher(self):
        exe=self.root/'ok-sp.exe'
        root=self.root/'data/apps/ok-sp/working'
        with (patch.object(app,'PACKAGED',True),patch.object(app,'ROOT',root),
              patch.object(ui.pyappify,'pid',42),patch.object(ui.pyappify,'pyappify_executable',str(exe)),
              patch.object(ui.pyappify,'is_package_install',return_value=False) as package,
              patch.object(app.psutil,'Process') as process,patch.object(app,'w') as windows,
              patch.object(app.win32process,'GetWindowThreadProcessId') as owner):
            windows.error=OSError
            parent=process.return_value.parent.return_value
            parent.pid=42
            parent.exe.return_value=str(exe)
            owner.side_effect=lambda h:(1,99 if h==1 else 42)
            windows.EnumWindows.side_effect=lambda f,arg:[f(h,arg) for h in (1,2,3,4)]
            windows.GetWindow.side_effect=lambda h,_:2 if h==3 else 0
            windows.GetWindowText.side_effect=lambda h:'' if h==4 else 'ok-sp 启动器'
            package.return_value=True
            app.close_startup_launcher()
            package.return_value=False
            parent.pid=99
            app.close_startup_launcher()
            parent.pid=42
            parent.exe.return_value=str(self.root/'other/ok-sp.exe')
            app.close_startup_launcher()
            windows.EnumWindows.assert_not_called()
            parent.exe.return_value=str(exe)
            windows.IsWindowEnabled.return_value=False
            app.close_startup_launcher()
            windows.PostMessage.assert_not_called()
            windows.IsWindowEnabled.return_value=True
            app.close_startup_launcher()
            app.close_startup_launcher()
            windows.PostMessage.assert_called_once_with(2,app.win32con.WM_CLOSE,0,0)

    def test_close_launcher_preference(self):
        with (patch('app.CONFIG',self.root),patch('app.Worker.loop'),
              patch('app.locate',return_value=0),patch('app.read_only',return_value=False)):
            for managed,package,expected in ((True,False,True),(False,False,False),(False,True,False)):
                with (patch('pyappify.updates.uses_launcher',return_value=managed),
                      patch.object(ui.pyappify,'is_package_install',return_value=package)):
                    p=app.Panel()
                    try:
                        option=p.close_launcher_after_start
                        self.assertEqual(option.parent() is not None,managed or (package and p.packaged))
                        self.assertEqual(option.isChecked(),expected)
                        option.setChecked(False)
                        self.assertFalse(json.loads(p.cfgpath.read_text(encoding='utf8'))['close_launcher_after_start'])
                    finally:
                        p.close()

    def test_native_version_controls(self):
        with (patch('app.CONFIG',self.root),patch('app.Worker.loop'),
              patch('app.locate',return_value=0),patch('app.read_only',return_value=False),
              patch.object(ui.pyappify,'open_updater') as updater,
              patch.object(ui,'PackageSettings') as settings,
              patch.object(ui.pyappify,'show_pyappify',return_value=123) as launcher,
              patch.object(ui.pyappify,'can_show_updater',return_value=True),
              patch.object(ui.pyappify,'is_package_install',return_value=True)):
            for managed in (False,True):
                with self.subTest(managed=managed),patch('pyappify.updates.uses_launcher',return_value=managed):
                    p=app.Panel()
                    try:
                        p.updates.job=object()
                        p.manage_version.click()
                        updater.assert_not_called()
                        settings.assert_not_called()
                        launcher.assert_not_called()
                        p.updates.job=None
                        p.manage_version.click()
                        updater.assert_not_called()
                        if managed:
                            launcher.assert_called_once_with()
                            settings.assert_not_called()
                        else:
                            launcher.assert_not_called()
                            settings.assert_called_once_with(p)
                            settings.return_value.exec.assert_called_once_with()
                    finally:
                        p.updates.job=None
                        p.close()
                        launcher.reset_mock()
                        settings.reset_mock()
                        updater.reset_mock()

    def test_foreground_only_saved_profile_can_resume_from_toolbar(self):
        cfg=self.root/'settings-standard.json'
        cfg.write_text('{"background":false,"auto_combat":true,"combat_background":true}',encoding='utf8')
        with (patch('app.CONFIG',self.root),patch('app.Worker.loop'),
              patch('app.locate',return_value=10),patch('app.read_only',return_value=False),
              patch('app.w') as win):
            win.GetForegroundWindow.return_value=20
            win.IsIconic.return_value=False
            p=app.Panel()
            try:
                p.timer.stop()
                p.window_monitor.stop()
                self.assertEqual(p.connection.text(),'游戏后台')
                self.assertIn('仅前台',p.input_mode.text())
                self.assertTrue(p.enable_background.isHidden())
                p.toggle()
                self.assertFalse(p.worker.cfg['combat_background'])
                self.assertFalse(p.enable_background.isHidden())
                win.IsIconic.return_value=True
                p.refresh_window()
                self.assertTrue(p.enable_background.isHidden())
                win.IsIconic.return_value=False
                p.refresh_window()
                p.enable_background.click()
                self.assertTrue(p.enable_background.isHidden())
                self.assertTrue(p.worker.live and p.worker.cfg['auto_combat'])
                self.assertTrue(p.worker.cfg['combat_background'])
                self.assertEqual(p.input_mode.text(),'PostMessage')
                self.assertTrue(json.loads(cfg.read_text(encoding='utf8'))['background'])
                win.SetForegroundWindow.assert_not_called()
                p.window_panel.refresh()
                self.assertTrue(p.window_panel.interact[True].isChecked())
                p.window_panel.interact[False].click()
                self.assertFalse(p.worker.cfg['background'])
                self.assertFalse(p.enable_background.isHidden())
            finally:p.close()

    def test_preferences_and_tasks(self):
        with (patch('app.CONFIG',self.root),patch('app.Worker.loop'),
              patch('app.locate',return_value=0),patch('app.read_only',return_value=False),
              patch.object(Capture,'preferred','WGC')):
            p=app.Panel()
            try:
                p.timer.stop()
                p.window_monitor.stop()
                p.setAttribute(Qt.WA_DontShowOnScreen)
                p.show()
                p.switchTo(p.pages['settings'])
                self.qt.processEvents()
                self.assertTrue(p.monthly_prompt.isChecked())
                self.assertFalse(p.daily_exit.isChecked())
                p.theme_selector.group.button(1).click()
                p.auto_update.setChecked(False)

                p.monthly_prompt.setChecked(False)
                p.window_panel.cursor.setChecked(False)
                self.assertFalse(p.cursor_sync)
                self.assertFalse(p.worker.cfg['cursor_sync'])
                p.window_panel.cursor.setChecked(True)
                self.assertTrue(p.worker.cfg['cursor_sync'])
                p.window_panel.cursor.setChecked(False)
                p.window_panel.refresh()
                p.window_panel.capture['WGC HDR'].click()
                self.assertEqual(Capture.preferred,'WGC HDR')
                self.assertEqual(p.method.text(),'WGC_HDR')
                self.assertTrue(p.buttons['background'].isChecked())
                self.assertTrue(p.worker.cfg['combat_background'])
                self.assertFalse(p.worker.cfg['auto_combat'])
                p.window_panel.interact[False].click()
                self.assertFalse(p.buttons['background'].isChecked())
                self.assertFalse(p.worker.cfg['combat_background'])
                p.daily_exit.setChecked(True)
                cfg=json.loads(p.cfgpath.read_text(encoding='utf-8'))
                self.assertEqual(cfg['theme'],'light')
                self.assertFalse(cfg['cursor_sync'] or cfg['monthly_prompt'] or cfg['check_updates'])
                self.assertNotIn('vine_restore',cfg)
                self.assertNotIn('skip_manager',cfg)
                self.assertNotIn('daily_exit',cfg)
                with patch.object(p.daily,'begin') as begin:
                    p.start_daily()
                    plan=begin.call_args.args[0]
                    self.assertFalse(plan.monthly_prompt or p.monthly_prompt.isEnabled())
                    self.assertTrue(plan.exit_after)
                    self.assertFalse(plan.background)
                    p.entry_done('模拟结束')
                    self.assertFalse(p.daily_exit.isChecked())
                    self.assertTrue(p.monthly_prompt.isEnabled())
                self.assertFalse(p.running or p.entering or p.brewing)
            finally:
                p.close()

    def test_diagnostic_export_from_window_panel(self):
        logs=self.root/'logs'
        logs.mkdir()
        (logs/'assistant.log').write_text('2026-12-18 export sample\n',encoding='utf8')
        dest=self.root/'OK-SP-diagnostics.zip'
        with (patch('app.CONFIG',self.root),patch('app.LOGS',logs),patch('app.Worker.loop'),
              patch('app.locate',return_value=0),patch('app.read_only',return_value=False),
              patch('window_panel.QFileDialog.getSaveFileName',return_value=(str(dest),'')),
              patch('window_panel.QMessageBox.information') as info):
            p=app.Panel()
            try:
                p.timer.stop()
                p.window_monitor.stop()
                p.window_panel.export()
                info.assert_called_once()
                with zipfile.ZipFile(dest) as archive:
                    names=set(archive.namelist())
                    self.assertIn('manifest.json',names)
                    self.assertIn('assistant.log',names)
                    self.assertIn('operation-events.jsonl',names)
                    self.assertIn('capture-health.json',names)
                    manifest=json.loads(archive.read('manifest.json'))
                    self.assertGreaterEqual(manifest['replay']['records'],1)
            finally:
                p.close()

    def test_daily_targets_and_budget_opt_in(self):
        names=('实战锻炼','动机分析','资金筹集')
        labels=('角色经验 · 实战锻炼','武器经验 · 动机分析','盎司 · 资金筹集')
        (self.root/'settings-standard.json').write_text(json.dumps({'daily_name':names[1]}),encoding='utf8')
        with (patch('app.CONFIG',self.root),patch('app.Worker.loop'),patch('app.locate',return_value=0),
              patch('app.read_only',return_value=False)):
            p=app.Panel()
            try:
                p.timer.stop()
                p.window_monitor.stop()
                p.tasks.select('daily')
                self.assertTrue(p.daily_name.isVisibleTo(p.tasks.pages['daily']))
                page=p.tasks.pages['daily']
                reminders=[w for w in page.findChildren(QLabel) if '解锁传送点' in w.text()]
                self.assertEqual(len(reminders),1)
                warning=reminders[0]
                self.assertTrue(warning.isVisibleTo(page) and warning.wordWrap())
                self.assertEqual(warning.property('ink'),'danger')
                self.assertIn('手动跑到副本入口',warning.text())
                self.assertEqual(p.daily_estate.text(),'一键派遣')
                p.daily_estate.setChecked(True)
                self.assertTrue(json.loads(p.cfgpath.read_text(encoding='utf8'))['daily_estate'])
                self.assertFalse(p.daily_spend.isChecked())
                self.assertEqual(p.daily_group.currentText(),'日常筹备')
                self.assertEqual(p.daily_name.currentIndex(),1)
                self.assertEqual(tuple(p.daily_name.itemText(i) for i in range(p.daily_name.count())),labels)
                with patch.object(p.daily,'begin') as begin:
                    p.start_daily()
                    self.assertEqual(begin.call_args.args[0].budget,0)
                    self.assertTrue(begin.call_args.args[0].estate)
                    self.assertFalse(p.daily_name.isEnabled())
                    p.entry_done('模拟结束')
                    for i,name in enumerate(names):
                        p.daily_name.setCurrentIndex(i)
                        self.assertEqual(json.loads(p.cfgpath.read_text(encoding='utf8'))['daily_name'],name)
                        p.daily_spend.setChecked(True)
                        self.assertIn(labels[i],p.daily_fee.text())
                        p.daily_go.click()
                        plan=begin.call_args.args[0]
                        self.assertEqual((plan.group,plan.name,plan.unit,plan.budget),('日常筹备',name,30,210))
                        p.entry_done('模拟结束')
                        self.assertTrue(p.daily_spend.isChecked())
                        self.assertTrue(json.loads(p.cfgpath.read_text(encoding='utf8'))['daily_spend'])
                    p.daily_group.setCurrentIndex(4)
                    self.assertEqual(p.daily_limit(),180)
                    self.assertEqual(json.loads(p.cfgpath.read_text(encoding='utf8'))['daily_budget'],210)
                    p.daily_group.setCurrentIndex(0)
                    self.assertEqual(p.daily_limit(),210)
                    p.daily_group.setCurrentIndex(4)
                    p.daily_budget.setValue(60)
                    self.assertEqual(p.daily_limit(),60)
                p.daily_group.setCurrentIndex(1)
                self.assertEqual(p.daily_limit(),60)
                self.assertEqual(p.daily_name.currentData(),'燃烧实验')
                self.assertEqual(p.daily_name.currentText(),'燃烧实验')
                p.daily_budget.setValue(150)
                self.assertEqual(json.loads(p.cfgpath.read_text(encoding='utf8'))['daily_budget'],150)
                p.tasks.reset['daily'].click()
                self.assertEqual(p.daily_budget.value(),210)
                self.assertEqual(p.daily_name.currentText(),labels[0])
                self.assertFalse(p.daily_spend.isChecked())
            finally:
                p.close()

    def test_daily_resume_preferences_and_preview_do_not_start_a_run(self):
        with (patch('app.CONFIG',self.root),patch('app.Worker.loop'),patch('app.locate',return_value=0),
              patch('app.read_only',return_value=False)):
            for cfg,expected in (({},210),({'daily_budget':90,'background':False},90)):
                (self.root/'settings-standard.json').write_text(json.dumps(cfg),encoding='utf8')
                for restart in (False,True):
                    p=app.Panel()
                    try:
                        p.timer.stop()
                        p.window_monitor.stop()
                        self.assertEqual(p.daily_spend.isChecked(),restart)
                        p.daily_spend.setChecked(True)
                        with patch.object(p.daily,'begin') as begin:
                            p.tasks.quick['daily'].click()
                            self.assertIn('运行任务',p.daily_status.text())
                            begin.assert_not_called()
                            p.daily_go.click()
                            begin.assert_called_once()
                            self.assertEqual(begin.call_args.args[0].budget,expected)
                            self.assertEqual(begin.call_args.args[0].background,cfg.get('background',True))
                            p.entry_done('模拟结束')
                    finally:
                        p.close()

    def test_login_prompt(self):
        flow=daily.Daily()
        with patch('daily.Entry.detect',return_value=Cue('reward',(100,200))) as detect:
            self.assertEqual(flow.detect(None,True,None).kind,'reward')
            flow.plan=app.DailyPlan(monthly_prompt=False)
            self.assertEqual(flow.detect(None,True,None).kind,'reward')
            detect.return_value=Cue('monthly',(640,565))
            self.assertEqual(flow.detect(None,True,None).kind,'monthly')
            detect.return_value=Cue('monthly_close',(640,566),'28')
            self.assertEqual(flow.detect(None,True,None).kind,'monthly_close')
            detect.return_value=Cue('auth')
            self.assertEqual(flow.detect(None,True,None).kind,'auth')

    def test_exit_once_only_when_safe(self):
        flow=daily.Daily()
        flow.stop=Mock()
        flow.stop.wait.return_value=False
        identity=(20,7)
        with (patch('game_exit.w') as windows,patch('game_exit.owner',return_value=identity),
              patch('daily.game_exit.snapshot',return_value=(Mock(),1,[])) as snapshot,
              patch('daily.game_exit.cleanup',return_value='') as cleanup,
              patch('daily.down',return_value=False) as down,patch('game_exit.is_game',return_value=True),
              patch('game_exit.read_only',return_value=False)):
            flow.finish(20,identity,'结束')
            flow.plan=app.DailyPlan(exit_after=True)
            flow.finish(20,(20,8),'结束')
            down.return_value=True
            flow.finish(20,identity,'结束')
            windows.PostMessage.assert_not_called()
            snapshot.assert_not_called()
            self.assertFalse(flow.close_assistant)
            down.return_value=False
            windows.IsWindow.return_value=True
            self.assertIn('手动确认',flow.finish(20,identity,'结束'))
            cleanup.assert_not_called()
            windows.PostMessage.reset_mock()
            windows.IsWindow.return_value=False
            flow.finish(20,identity,'结束')
            windows.PostMessage.assert_called_once_with(20,0x0010,0,0)
            cleanup.assert_called_once()
            self.assertTrue(flow.close_assistant)
            flow.close_assistant=False
            cleanup.side_effect=OSError('无法退出')
            self.assertIn('已保留助手',flow.finish(20,identity,'结束'))
            self.assertFalse(flow.close_assistant)
