"""The interaction selector changes a preference, never launches a task."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import app


class ChildWindowPanel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=app.QApplication.instance() or app.QApplication([])

    def setUp(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('app.CONFIG',root))
        self.enterContext(patch('app.LOGS',root))
        self.enterContext(patch('app.RUNTIME',root))
        self.enterContext(patch('app.Worker.loop'))
        self.enterContext(patch('app.locate',return_value=0))
        self.enterContext(patch('app.read_only',return_value=False))
        self.ask=self.enterContext(patch('child_desktop.ensure_connected'))
        self.enterContext(patch('window_panel.Capture.preferred','WGC'))

    def panel(self):
        p=app.Panel()
        p.timer.stop()
        p.window_monitor.stop()
        self.addCleanup(p.close)
        p.window_panel.refresh()
        return p

    def test_select_save_reload_and_opt_out_without_connecting(self):
        p=self.panel()
        self.assertFalse(p.child_mode)
        original=p.buttons['background'].isChecked()
        p.window_panel.interact['child'].click()
        self.assertTrue(p.child_mode)
        p.window_panel.capture['WGC HDR'].click()
        self.assertTrue(json.loads(p.cfgpath.read_text(encoding='utf8'))['child_mode'])
        self.assertEqual(p.buttons['background'].isChecked(),original)
        p.close()
        p=self.panel()
        self.assertTrue(p.window_panel.interact['child'].isChecked())
        self.assertIn('鼠标隔离',p.input_mode.text())
        p.window_panel.interact[original].click()
        self.assertFalse(p.child_mode)
        self.assertFalse(json.loads(p.cfgpath.read_text(encoding='utf8'))['child_mode'])
        self.ask.assert_not_called()

    def test_game_start_checks_only_after_cancelling_old_combat_setup(self):
        p=self.panel()
        with patch('app.game_start.defer') as defer:
            def check(panel,*args):
                self.assertFalse(panel.worker.preparing)
                return True
            defer.side_effect=check
            for start in (p.toggle,p.toggle_coffee,p.toggle_hotel):
                p.worker.preparing=True
                start()
                self.assertFalse(p.worker.preparing)
                defer.assert_called_once()
                defer.reset_mock()

    def test_busy_cannot_change_mode_but_preview_remains_accessible(self):
        p=self.panel()
        p.window_panel.interact['child'].click()
        with patch.object(p.child_control,'run','pending'):
            p.window_panel.refresh()
            self.assertTrue(p.window_panel.child.isEnabled())
            self.assertFalse(any(row.isEnabled() for row in p.window_panel.interact.values()))
            p.window_panel.input(False)
            self.assertTrue(p.child_mode)
        self.ask.assert_not_called()

    def test_all_task_buttons_route_to_child_and_f8_aborts_pending_login(self):
        p=self.panel()
        p.window_panel.interact['child'].click()
        with patch('child_desktop.ensure_connected') as connect, patch('child_launch.launch') as launch:
            for name,start in [('daily',p.start_daily),('coffee',p.toggle_coffee),('vine',p.start_vine),
                               ('advice',lambda:p.start_vine(True)),('trigger',p.power),
                               ('hotel',p.toggle_hotel),('queue',p.suite.start)]:
                with self.subTest(task=name):
                    start()
                    self.assertEqual(p.child_control.task,name)
                    self.assertFalse(p.running or p.brewing or p.entering or p.worker.live)
                    self.assertFalse(p.suite.running)
                    self.assertIn('停止',p.power_text.text())
                    ready=connect.call_args.args[1]
                    with patch('app.down',return_value=True):p.keys()
                    with patch('app.down',return_value=False):p.keys()
                    self.assertFalse(p.child_control.active)
                    ready(2)
                    self.assertTrue(p.pages['tasks'].isEnabled())
            launch.assert_not_called()

    def test_no_fallback_or_delayed_launch_after_error_or_new_run(self):
        p=self.panel()
        p.window_panel.interact['child'].click()
        with patch('child_desktop.ensure_connected') as connect, patch('child_launch.launch') as launch:
            p.toggle_coffee()
            old_ready,old_failed=connect.call_args.args[1:]
            old_failed('已取消 Windows 登录')
            self.assertFalse(p.child_control.active)
            self.assertIn('已取消',p.status.text())
            self.assertFalse(p.brewing)
            p.start_vine()
            old_ready(2)
            old_failed('过期的回调')
            self.assertEqual(p.child_control.task,'vine')
            self.assertIsNone(p.child_control.server)
            p.power()
            launch.assert_not_called()
