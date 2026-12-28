"""No real game, launcher, or desktop input is needed for these tests."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import psutil
import game_exit as ge


class ExitTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name).resolve()
        self.game=self.root/'Silver Palace'
        self.version=self.root/'1.2.8.2416'
        self.paths=[self.game/'SilverPalace/Binaries/Win64'/ge.GAME,
                    self.game/ge.BOOT,self.root/'Launcher.exe',
                    self.version/ge.LAUNCHER,self.version/ge.MONITOR,
                    self.root/'other/Launcher.exe',self.root/'other'/ge.BOOT,
                    self.root/'other/BootstrapPackagedGame.exe',
                    self.game/'unrelated.exe']

    def test_paths_and_session(self):
        self.version.mkdir()
        (self.version/ge.LAUNCHER).touch()
        self.paths[2].touch()
        procs=[]
        for pid,path in enumerate([*self.paths,self.paths[2]]):
            proc=Mock(pid=pid,info={'name':path.name})
            proc.exe.return_value=str(path)
            procs.append(proc)
        with (patch.object(psutil,'Process',return_value=procs[0]),
              patch.object(psutil,'process_iter',return_value=procs),
              patch.object(ge,'_session',side_effect=lambda p:int(p!=procs[-1]))):
            self.assertEqual(ge.snapshot(0,None)[2],procs[1:5])
            self.assertEqual(ge._launcher_root(None,self.version/ge.LAUNCHER),self.root)

    def test_global_cleanup_stays_under_client_installation(self):
        binary=self.version/ge.GLOBAL_LAUNCHER
        binary.parent.mkdir()
        binary.touch()
        self.paths[2].touch()
        game,helper,other=[Mock(pid=i) for i in range(3)]
        game.exe.return_value=str(self.paths[0])
        helper.exe.return_value=str(binary)
        other.exe.return_value=str(self.root/'other'/'1.2'/ge.LAUNCHER)
        with patch.object(psutil,'Process',return_value=game), \
             patch.object(ge,'_session',return_value=1), \
             patch.object(ge,'_clients',return_value=[helper,other]):
            self.assertEqual(ge.snapshot(0,None)[2],[helper])
            # Two channels sharing the same installation root cannot share cleanup.
            other_path=self.version/ge.LAUNCHER
            other_path.touch()
            other.exe.return_value=str(other_path)
            self.assertEqual(ge.snapshot(0,None)[2],[])
            self.assertEqual(ge.snapshot(0,binary)[2],[helper])

    def test_manager_rechecks_creation_time_and_f8_before_posting(self):
        original=(51,88,1000.)
        replacement=(51,88,2000.)
        for stop,identities,reason in ((True,[],'取消'),(False,[replacement],'窗口变化'),
                                      (False,[original,replacement],'窗口变化')):
            job=ge.ManagedExit(original,None)
            job.stop=Mock()
            job.stop.wait.return_value=False
            with (self.subTest(stop=stop,identities=identities),patch('actions.down',return_value=stop),
                  patch.object(ge,'game_identity',side_effect=identities),
                  patch.object(ge,'owner',return_value=original[:2]),patch.object(ge,'is_game',return_value=True),
                  patch.object(ge,'read_only',return_value=False),patch.object(ge,'w') as windows,
                  patch.object(ge,'snapshot',return_value=(Mock(),1,[])) as snapshot,
                  patch.object(ge,'cleanup') as cleanup):
                job.run()
                self.assertIn(reason,job.result)
                windows.PostMessage.assert_not_called()
                cleanup.assert_not_called()
                self.assertEqual(snapshot.call_count,int(len(identities)>1))

    def test_manager_waits_for_window_to_disappear_before_cleaning_helpers(self):
        original=(51,88,1000.)
        for remains in (True,False):
            job=ge.ManagedExit(original,None)
            job.stop=Mock()
            job.stop.wait.return_value=False
            with (self.subTest(remains=remains),patch('actions.down',return_value=False),
                  patch.object(ge,'game_identity',return_value=original),
                  patch.object(ge,'owner',return_value=original[:2]),patch.object(ge,'is_game',return_value=True),
                  patch.object(ge,'read_only',return_value=False),patch.object(ge,'w') as windows,
                  patch.object(ge,'snapshot',return_value=(Mock(),1,[])),
                  patch.object(ge,'cleanup',return_value='') as cleanup):
                windows.IsWindow.return_value=remains
                job.run()
                windows.PostMessage.assert_called_once_with(51,0x0010,0,0)
                self.assertEqual(bool(job.result),remains)
                self.assertEqual(cleanup.call_count,0 if remains else 1)

    def test_cancel_reopened_game_and_pid_reuse(self):
        game,helper=Mock(),Mock()
        targets=(game,1,[helper])
        game.is_running.return_value=False
        with (patch.object(ge,'_clients',return_value=[Mock()]) as clients,
              patch.object(ge,'_windows',return_value=[]) as windows):
            self.assertIn('取消',ge.cleanup(targets,lambda _:True))
            self.assertIn('共享',ge.cleanup(targets,lambda _:False))
            windows.assert_not_called()
            clients.side_effect=[[],[Mock()]]
            self.assertIn('重启',ge.cleanup(targets,lambda _:False))
            clients.side_effect=None
            clients.return_value=[]
            helper.is_running.return_value=False
            self.assertEqual(ge.cleanup(targets,lambda _:False),'')
            game.is_running.return_value=True
            windows.return_value=[123]
            self.assertIn('仍有窗口',ge.cleanup(targets,lambda _:False))
            game.terminate.assert_not_called()
            helper.terminate.assert_not_called()

    def test_tray_and_access_denied(self):
        game,blocked,tray=Mock(),Mock(info={'name':ge.MONITOR}),Mock()
        game.is_running.return_value=False
        blocked.terminate.side_effect=psutil.AccessDenied()
        with (patch.object(ge,'_clients',return_value=[]),
              patch.object(ge,'_windows',return_value=[123]),
              patch.object(ge.w,'PostMessage') as post):
            note=ge.cleanup((game,1,[blocked,tray]),lambda _:False)
            self.assertIn(ge.MONITOR,note)
            post.assert_called_once_with(123,0x0010,0,0)
            tray.terminate.assert_called_once()

    def test_real_processes_in_temporary_installation(self):
        # Only the child PIDs created here are exposed to the cleanup routine.
        children=[]
        def stop_children():
            for child in children:
                if child.poll() is None:child.terminate()
                child.wait(timeout=5)
        self.addCleanup(stop_children)
        for path in self.paths:
            path.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(Path(os.environ['SystemRoot'])/'System32/ping.exe',path)
            children.append(subprocess.Popen([str(path),'-n','45','127.0.0.1'],
                            creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL))
        pids={child.pid for child in children}
        process_iter=psutil.process_iter
        with patch.object(psutil,'process_iter',lambda attrs:
                          (p for p in process_iter(attrs) if p.pid in pids)):
            targets=ge.snapshot(children[0].pid,None)
            self.assertEqual({p.pid for p in targets[2]},{c.pid for c in children[1:5]})
            self.assertEqual(ge.cleanup(targets,threading.Event().wait),'')
            self.assertTrue(all(c.poll() is not None for c in children[:5]))
            self.assertTrue(all(c.poll() is None for c in children[5:]))
