"""Synthetic game windows only. No capture or input."""
import itertools
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import screen


class ClientWindows(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(screen,'_binding',None))
        self.w=self.enterContext(patch.object(screen,'w',error=screen.w.error))
        self.w.IsWindowVisible.return_value=True
        self.w.IsIconic.return_value=False
        self.w.IsWindow.return_value=True
        self.w.IsWindowEnabled.return_value=True
        self.w.GetClassName.return_value='UnrealWindow'
        self.w.GetWindowText.return_value='Silver Palace Global'
        self.w.GetClientRect.return_value=(0,0,1280,720)
        self.w.GetForegroundWindow.return_value=1
        self.handles=[1]
        self.w.EnumWindows.side_effect=lambda callback,arg:[callback(h,arg) for h in self.handles]
        self.enterContext(patch.object(screen.win32process,'GetWindowThreadProcessId',
                                      side_effect=lambda h:(0,h+10)))
        self.cloaked=self.enterContext(patch.object(screen,'_dwm_cloaked',return_value=False))
        self.enterContext(patch.object(screen.u,'GetDpiForWindow',return_value=96))
        self.enterContext(patch.object(screen.win32ts,'ProcessIdToSessionId',return_value=1))
        self.proc=self.enterContext(patch.object(screen.psutil,'Process')).return_value
        self.proc.name.return_value='SilverPalaceClient-Win64-Shipping.exe'
        self.proc.create_time.return_value=100
        self.proc.is_running.return_value=True
        self.proc.status.return_value='running'
        self.session=self.enterContext(patch.object(screen.win32ts,'ProcessIdToSessionId',return_value=3))

    def test_bound_window_in_parent_session_is_rejected_without_adopting_other_client(self):
        self.handles.append(2)
        self.session.side_effect=lambda pid:8 if pid==12 else 3
        self.assertEqual(screen.locate(),1)
        self.assertIsNone(screen.game_identity(2))
        screen.bind_game((2,12,100))
        self.assertFalse(screen.locate())
        self.assertIn('当前 Windows 会话',screen.game_window_issue({11,12}))
        self.assertEqual(screen.game_windows(),[(1,(1,11,100))])
        self.session.side_effect=PermissionError('private')
        self.assertFalse(screen.locate())
        self.assertIn('权限',screen.game_window_issue({11,12}))
        self.assertNotIn('private',screen.game_window_issue({11,12}))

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
        self.assertEqual(screen.game_window_issue({11,12}),'')
        self.proc.create_time.return_value=101
        self.assertEqual(screen.locate(),0)
        self.assertIn('重新绑定',screen.game_window_issue({11,12}))
        self.assertIn('已关闭',screen.game_window_issue({11}))

    def test_cloaked_zero_size_and_exiting_process_are_explained(self):
        self.cloaked.return_value=True
        self.assertFalse(screen.locate())
        self.assertIn('隐藏',screen.game_window_issue({11}))
        self.cloaked.return_value=False
        self.w.GetClientRect.return_value=(0,0,0,0)
        self.assertFalse(screen.locate())
        self.assertIn('尺寸为 0',screen.game_window_issue({11}))
        self.w.GetClientRect.return_value=(0,0,1280,720)
        self.proc.is_running.return_value=False
        self.assertFalse(screen.locate())
        self.assertIn('正在退出',screen.game_window_issue({11}))

    def test_any_disqualifying_window_state_never_binds(self):
        for visible,iconic,cloaked,width,title_ok,running in itertools.product([True,False],repeat=6):
            with self.subTest(visible=visible,iconic=iconic,cloaked=cloaked,width=width,
                              title_ok=title_ok,running=running):
                self.w.IsWindowVisible.return_value=visible
                self.w.IsIconic.return_value=iconic
                self.cloaked.return_value=cloaked
                self.w.GetClientRect.return_value=(0,0,width and 1280,720)
                self.w.GetWindowText.return_value=('Silver Palace' if title_ok else 'private account')
                self.proc.is_running.return_value=running
                self.proc.status.return_value='running' if running else screen.psutil.STATUS_ZOMBIE
                bound=visible and not iconic and not cloaked and width and title_ok and running
                self.assertEqual(bool(screen.locate()),bound)
                if not bound:
                    hint=screen.game_window_issue({11})
                    self.assertTrue(hint)
                    self.assertNotIn('private',hint)

    def test_window_diagnosis_is_structured_and_sanitized(self):
        self.w.GetWindowText.return_value='private account'
        capture=SimpleNamespace(attempts={'WGC':3,'WGC HDR':2},failures={'WGC':3},
                                last_errors={'WGC':'未返回有效帧'},preference='WGC',method='')
        diag=screen.window_diagnosis(1,capture=capture,binding_identity=(1,11,100),pids={11})
        state=diag['window']
        self.assertTrue(state['hwnd_valid'])
        self.assertEqual((state['width'],state['height'],state['dpi']),(1280,720,96))
        self.assertTrue(state['visible'])
        self.assertFalse(state['minimized'])
        self.assertFalse(state['cloaked'])
        self.assertTrue(state['foreground'])
        self.assertTrue(state['pid_matches_window'])
        self.assertTrue(state['process_exists'])
        self.assertFalse(state['process_exiting'])
        self.assertTrue(state['session_ok'])
        self.assertFalse(state['title_ok'])
        self.assertEqual(diag['attempts'],{'WGC':3,'WGC HDR':2})
        text=screen.format_window_diagnosis(diag)
        for field in ('类型=游戏主窗口','绑定=是','hwnd有效=是','尺寸=1280×720','DPI=96',
                      '前台=是','可见=是','最小化=否','系统隐藏=否','PID归属=是',
                      '进程=存在','退出中=否','会话=一致','后端尝试=WGC×3、WGC HDR×2',
                      '窗口标题不匹配','最近失败=WGC:未返回有效帧'):
            self.assertIn(field,text)
        self.assertNotIn('private',text)
        self.assertNotIn('Silver Palace',text)
        launcher=screen.window_diagnosis(1,launcher=True)
        launcher_text=screen.format_window_diagnosis(launcher)
        self.assertIn('类型=启动器窗口',launcher_text)
        self.assertIn('绑定=否',launcher_text)
        self.assertNotIn('窗口标题不匹配',launcher_text)
