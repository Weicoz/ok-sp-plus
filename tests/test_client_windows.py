"""Synthetic game windows only. No capture or input."""
import unittest
from unittest.mock import patch

import screen


class ClientWindows(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(screen,'_binding',None))
        self.w=self.enterContext(patch.object(screen,'w',error=screen.w.error))
        self.w.IsWindowVisible.return_value=True
        self.w.IsIconic.return_value=False
        self.w.GetClassName.return_value='UnrealWindow'
        self.w.GetWindowText.return_value='Silver Palace Global'
        self.handles=[1]
        self.w.EnumWindows.side_effect=lambda callback,arg:[callback(h,arg) for h in self.handles]
        self.enterContext(patch.object(screen.win32process,'GetWindowThreadProcessId',
                                      side_effect=lambda h:(0,h+10)))
        self.proc=self.enterContext(patch.object(screen.psutil,'Process')).return_value
        self.proc.name.return_value='SilverPalaceClient-Win64-Shipping.exe'
        self.proc.create_time.return_value=100

    def test_child_session_excludes_parent_and_exited_processes(self):
        from types import SimpleNamespace
        import entry
        processes=[SimpleNamespace(pid=pid,info={'name':name,'exe':name})
                   for pid,name in ((10,screen.GAME),(11,screen.GAME),(12,screen.GAME),
                                    (13,entry.LAUNCHER),(14,entry.GLOBAL_LAUNCHER))]
        def session(pid):
            if pid==12:raise screen.pywintypes.error(87,'ProcessIdToSessionId','process exited')
            return 1 if pid in (10,13) else 2
        with patch.object(screen.psutil,'process_iter',return_value=processes), \
                patch.object(screen.win32ts,'ProcessIdToSessionId',side_effect=session):
            self.assertEqual(screen.game_pids(),{11})
            self.assertEqual(list(entry._running_launchers()),[entry.GLOBAL_LAUNCHER])

    def test_game_variants_preserve_identity(self):
        for title in ('SilverPalace  ','SilverPalaceGlobal','SilverPalace (EU)','白银之城Global',
                      'Silver Palace','Silver Palace - Win64','SilverPalace【测试】'):
            self.w.GetWindowText.return_value=title
            self.assertEqual(screen.game_identity(1),(1,11,100),title)
        for title in ('','SilverPalaceHelper','Not SilverPalace','SilverPalaceLauncherGlobal'):
            self.w.GetWindowText.return_value=title
            self.assertFalse(screen.locate(),title)

    def test_wrong_class_process_and_permission_are_rejected(self):
        self.w.GetClassName.return_value='OtherClass'
        self.assertFalse(screen.locate())
        self.assertIn('窗口类',screen.game_window_issue({11}))
        self.w.GetClassName.return_value='UnrealWindow'
        self.proc.name.return_value='SilverPalaceLauncherGlobal.exe'
        self.assertFalse(screen.locate())
        self.proc.name.side_effect=screen.psutil.AccessDenied()
        self.assertFalse(screen.locate())
        self.assertIn('权限',screen.game_window_issue({11}))

    def test_diagnostics_do_not_log_user_titles(self):
        self.assertIn('未发现',screen.game_window_issue(set()))
        self.w.GetWindowText.return_value='private account'
        self.assertFalse(screen.locate())
        hint=screen.game_window_issue({11})
        self.assertIn('标题',hint)
        self.assertNotIn('private',hint)
        self.w.IsIconic.return_value=True
        self.assertIn('最小化',screen.game_window_issue({11}))
        self.w.IsWindowVisible.return_value=False
        self.assertIn('尚未显示',screen.game_window_issue({11}))
        self.assertIn('等待窗口',screen.game_window_issue({99}))

    def test_binding_never_follows_another_client_or_reused_pid(self):
        self.handles.append(2)
        self.assertEqual(screen.locate(),0)
        self.assertIn('多个',screen.game_window_issue({11,12}))
        screen.bind_game((2,12,100))
        self.assertEqual(screen.locate(),2)
        self.proc.create_time.return_value=101
        self.assertEqual(screen.locate(),0)
        self.assertIn('重新绑定',screen.game_window_issue({11,12}))
        self.assertIn('已关闭',screen.game_window_issue({11}))
