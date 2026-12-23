"""Launcher and game-body locations are separate; custom launcher folders work."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock,patch

import numpy as np
import entry


class LauncherButton(unittest.TestCase):
    def test_split_button_requires_a_unique_aligned_pair(self):
        for left,right in [('开始','游戏'),('開始','遊戲'),('Start','GAME'),('LAUNCH','Game')]:
            rows=[(right,1132,578),(left,1068,574)]
            self.assertEqual(entry.classify(rows,True),entry.Cue('start',(1100,576)))
            for extra in ('开始游戏','Updating','登入','驗證碼','选择服务器'):
                self.assertFalse(entry.classify(rows+[(extra,1100,620)],True).point)
            for x,y in [(1070,612),(1200,578),(1020,574),(1068,500)]:
                self.assertFalse(entry.classify([rows[1],(right,x,y)],True).point)

    def test_crop_only_after_unblocked_full_frame_miss(self):
        frame=np.zeros((736,1296,3),np.uint8)
        button=('开始游戏',1100,575)
        reader=Mock()
        reader.words.side_effect=[[],[button]]
        self.assertEqual(entry.recognize(frame,True,reader),entry.Cue('start',button[1:]))
        self.assertEqual(reader.words.call_args.args[1:],(870,480,1280,690,.79,2))
        for rows in ([button,button],[('登录',640,350)],[('Updating',640,350)],[('用户协议',640,350)]):
            reader.words.side_effect=[rows]
            self.assertFalse(entry.recognize(frame,True,reader).point)
        for crop in ([button,button],[button,('下载中',1100,650)],[('游戏',1132,578)]):
            reader.words.side_effect=[[('开始',1068,574)],crop]
            self.assertFalse(entry.recognize(frame,True,reader).point)


class Proc:
    def __init__(self,name,exe):
        self.pid=os.getpid()
        self.info={'name':name,'exe':exe}
    def name(self):return self.info['name']
    def exe(self):return self.info['exe']


class LauncherPaths(unittest.TestCase):
    def setUp(self):
        self.tmp=Path(self.enterContext(TemporaryDirectory()))
        self.root=self.tmp/'示例 游戏'/'SilverPalaceLauncherCN'
        self.exe=self.root/'Launcher.exe'
        self.versioned=self.root/'1.0'/'SilverPalaceLauncherCN.exe'
        for path in (self.exe,self.versioned):
            path.parent.mkdir(parents=True,exist_ok=True)
            path.touch()
        self.custom=self.tmp/'自定义启动器'
        self.custom_exe=self.custom/'Launcher.exe'
        self.custom.mkdir()
        self.custom_exe.touch()

        self.global_exe=self.custom/'1.2'/'SilverPalaceLauncherGlobal.exe'
        self.global_exe.parent.mkdir()

    def test_global_versioned_or_sibling_launcher(self):
        for binary in (self.global_exe,self.custom/self.global_exe.name):
            binary.touch()
            self.assertTrue(entry.official(binary))
            self.assertTrue(entry.official(self.custom_exe))
            self.assertEqual(entry.launcher_entry(binary),str(self.custom_exe))
            binary.unlink()

    def test_game_installation_channel_uses_only_local_launcher_binaries(self):
        self.global_exe.touch()
        proc=Proc(entry.GAME,'')
        with patch.object(entry.psutil,'Process',return_value=proc):
            for root,channel in ((self.custom,entry.GLOBAL_LAUNCHER),(self.root,entry.LAUNCHER),(self.tmp,None)):
                proc.info['exe']=str(root/'Game/SilverPalace/Binaries/Win64'/entry.GAME)
                self.assertEqual(entry.game_channel(123),channel)

    def test_mixed_folder_requires_named_executable(self):
        other=self.versioned.with_name(self.global_exe.name)
        other.touch()
        self.assertFalse(entry.official(self.exe))
        for path in (other,self.versioned):
            self.assertEqual(entry.launcher_entry(path),str(path))

    def test_running_launcher_before_shortcut_and_no_ambiguous_default(self):
        self.global_exe.touch()
        running=[Proc(p.name,str(p)) for p in (self.global_exe,self.custom_exe)]
        with patch.object(entry,'_shortcut_links',return_value=[self.exe]), \
             patch.object(entry,'_shortcut_target',side_effect=str), \
             patch.object(entry.psutil,'process_iter',return_value=running):
            self.assertEqual(entry.discover(),str(self.custom_exe))
            running.append(Proc(self.exe.name,str(self.exe)))
            self.assertEqual(entry.discover(),'')
            running.clear()
            self.assertEqual(entry.discover(),str(self.exe))
            entry._shortcut_links.return_value.append(self.global_exe)
            self.assertEqual(entry.discover(),'')

    def test_global_shortcut_names(self):
        menu=self.tmp/'menu'
        menu.mkdir()
        links=[self.tmp/'Silver Palace Global.lnk',menu/'白银之城Global.lnk']
        for p in [*links,self.tmp/'SilverPalaceHelper.lnk']:p.touch()
        with patch.object(entry.shell,'SHGetFolderPath',return_value=str(self.tmp)):
            self.assertCountEqual(entry._shortcut_links(),links)

    def test_launcher_title_and_process_must_agree_with_selection(self):
        self.global_exe.touch()
        proc=Proc(self.global_exe.name,str(self.global_exe))
        with patch.object(entry.w,'IsWindowVisible',return_value=True), \
             patch.object(entry.w,'GetWindowText') as title, \
             patch.object(entry.win32process,'GetWindowThreadProcessId',return_value=(0,123)), \
             patch.object(entry.psutil,'Process',return_value=proc):
            for text in ('白银之城Global','白银之城',' Silver Palace Global ','SilverPalace'):
                title.return_value=text
                self.assertTrue(entry.is_launcher(1,self.custom_exe))
                self.assertFalse(entry.is_launcher(1,self.exe))
                self.assertFalse(entry.is_launcher(1,self.versioned))
            title.return_value='Silver Palace Helper'
            self.assertFalse(entry.is_launcher(1,self.custom_exe))
            title.return_value='白银之城Global'
            proc.info.update(name=self.versioned.name,exe=str(self.versioned))
            self.assertFalse(entry.is_launcher(1,self.exe))
            title.return_value='白银之城'
            proc.info.update(name='Launcher.exe',exe=str(self.exe))
            self.assertFalse(entry.is_launcher(1,self.custom_exe))
            self.assertTrue(entry.is_launcher(1,self.exe))

    def test_english_start_requires_one_button_and_no_other_prompt(self):
        for text in ('Start Game','LAUNCH GAME','开始游戏'):
            row=(text,1100,575)
            self.assertEqual(entry.classify([row],True).kind,'start')
            self.assertFalse(entry.classify([row,row],True).point)
            self.assertFalse(entry.classify([(text,30,80)],True).point)
            for prompt in ('Updating','Sign In','下载中','验证码'):
                self.assertFalse(entry.classify([row,(prompt,100,200)],True).point)
        for text in ('Start','Play','Restart Game'):
            self.assertFalse(entry.classify([(text,1100,575)],True).point)

    def test_custom_folder_launcher_with_official_metadata_is_valid(self):
        self.assertFalse(entry.official(str(self.custom_exe)))
        self.assertIn('SilverPalaceLauncherCN',entry.official_error(str(self.custom_exe)))
        with patch.object(entry,'official_identity',return_value=True):
            self.assertTrue(entry.official(str(self.custom_exe)))
            self.assertEqual(entry.official_error(str(self.custom_exe)),'')

    def test_versioned_launcher_exe_is_accepted_and_normalized(self):
        self.assertTrue(entry.official(str(self.versioned)))
        self.assertEqual(entry.launcher_entry(str(self.versioned)),str(self.exe))
        # No sibling game folder is required in either case.
        self.assertFalse((self.root/'Silver Palace').exists())

    def test_discover_finds_running_launcher_and_returns_root_stub(self):
        proc=Proc('SilverPalaceLauncherCN.exe',str(self.versioned))
        with patch.object(entry,'_shortcut_links',return_value=[]), \
             patch.object(entry.psutil,'process_iter',return_value=[proc]):
            self.assertEqual(entry.discover(),str(self.exe))

    def test_discover_accepts_custom_folder_shortcut(self):
        with patch.object(entry,'_shortcut_links',return_value=[Path('x.lnk')]), \
             patch.object(entry,'_shortcut_target',return_value=str(self.custom_exe)), \
             patch.object(entry,'official_identity',return_value=True), \
             patch.object(entry.psutil,'process_iter',return_value=[]):
            self.assertEqual(entry.discover(),str(self.custom_exe))

    def test_launcher_window_does_not_require_same_folder_as_selected_path(self):
        selected=self.versioned
        proc=Proc('SilverPalaceLauncherCN.exe',str(self.tmp/'另一个安装'/'1.0'/'SilverPalaceLauncherCN.exe'))
        with patch.object(entry.w,'IsWindowVisible',return_value=True), \
             patch.object(entry.w,'GetWindowText',return_value='白银之城'), \
             patch.object(entry.win32process,'GetWindowThreadProcessId',return_value=(0,123)), \
             patch.object(entry.psutil,'Process',return_value=proc):
            self.assertTrue(entry.is_launcher(1,str(selected)))
        wrong=Proc('notepad.exe',str(self.exe))
        with patch.object(entry.w,'IsWindowVisible',return_value=True), \
             patch.object(entry.w,'GetWindowText',return_value='白银之城'), \
             patch.object(entry.win32process,'GetWindowThreadProcessId',return_value=(0,123)), \
             patch.object(entry.psutil,'Process',return_value=wrong):
            self.assertFalse(entry.is_launcher(1,str(selected)))


if __name__=='__main__':unittest.main()
