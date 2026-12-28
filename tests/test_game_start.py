"""No desktop, game or account input is used by these launch tests."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch

import child_game
import entry
import game_start
import game_window
import screen
from task_plan import command


class Launch(TestCase):
    def setUp(self):
        self.start=self.enterContext(patch.object(entry.Entry,'start'))
        self.locate=self.enterContext(patch.object(screen,'locate',return_value=0))
        self.identity=(100,20,4.1)
        self.game=self.enterContext(patch.object(screen,'is_game',return_value=self.identity))
        self.read_only=self.enterContext(patch.object(screen,'read_only',return_value=False))
        p=self.p=SimpleNamespace(config_check=False,config_warning='',child_mode=False,
            buttons={'background':Mock()},executor=False,launcher_path='official.exe',
            launcher_candidate='',launcher_setup_done=True,entering=False,window_guard=Mock(),
            auto_start_game=Mock(),auto_resize_game=Mock(),launch_on_open=Mock(),_game_boot=None,
            server_profile=entry.DEFAULT_SERVER,cursor_sync=True,mouse_guard=True,worker=Mock(),
            note=Mock(),_note_prefixed=Mock(),set_status=Mock(),refresh_power=Mock(),
            suite=Mock(running=False),brew=Mock(),vine_go=Mock(),vine_tip=Mock(),vine_options=[],
            shared_controls=lambda:[])
        p.buttons['background'].isChecked.return_value=True
        p.brew.isEnabled.return_value=False
        p.suite.busy.return_value=False
        p.suite.p=p
        p.auto_start_game.isChecked.return_value=True
        p.launch_on_open.isChecked.return_value=False
        self.callback=Mock()

    def finish(self,job):
        self.locate.return_value=100
        job.verified=self.identity
        job.finished.emit(entry.READY)

    def test_start_once_and_resume_on_verified_client(self):
        p=self.p
        self.assertTrue(game_start.defer(p,self.callback))
        job=p._game_boot
        self.assertTrue(job.plan.background)
        self.assertFalse(job.plan.monthly_prompt)
        self.assertFalse(job.window_only)
        self.assertTrue(p.entering)
        self.assertTrue(game_start.defer(p,Mock()))
        self.start.assert_called_once_with('official.exe',None)
        p.vine_go.setEnabled.assert_called_once_with(False)
        self.finish(job)
        self.finish(job)
        self.callback.assert_called_once_with()
        self.assertIsNone(p._game_boot)
        self.assertFalse(p.entering)
        p.vine_go.setEnabled.assert_called_with(True)
        p.brew.setEnabled.assert_not_called()

    def test_warm_client_disabled_child_and_administrative_checks_never_spawn(self):
        self.locate.return_value=100
        self.assertFalse(game_start.defer(self.p,self.callback))
        self.locate.return_value=0
        self.assertFalse(game_start.defer(self.p))
        for item,value in [('executor',True),('child_mode',True),('window_guard',None),
                           ('config_warning','invalid'),('launcher_setup_done',False)]:
            with patch.object(self.p,item,value):
                self.assertFalse(game_start.defer(self.p,self.callback))
        self.p.auto_start_game.isChecked.return_value=False
        self.assertFalse(game_start.defer(self.p,self.callback))
        self.start.assert_not_called()
        self.callback.assert_not_called()

    def test_cancel_close_and_window_replacement_invalidate_completion(self):
        for case in ('cancel','close','replaced','permission'):
            with self.subTest(case=case):
                self.locate.return_value=0
                self.assertTrue(game_start.defer(self.p,self.callback))
                job=self.p._game_boot
                self.read_only.return_value=case=='permission'
                self.game.return_value=(100,20,4.2) if case=='replaced' else self.identity
                if case in ('cancel','close'):
                    self.assertTrue(game_start.cancel(self.p,closing=case=='close'))
                    self.assertTrue(job.stop.is_set())
                self.finish(job)
                self.assertIsNone(self.p._game_boot)
                self.callback.assert_not_called()
                self.p.entering=False

    def test_open_with_assistant_stops_at_window_and_tasks_never_accept_rewards(self):
        p=self.p
        p.launch_on_open.isChecked.return_value=True
        self.assertTrue(game_start.defer(p))
        self.assertTrue(p._game_boot.window_only)
        self.finish(p._game_boot)
        p.suite.command.assert_not_called()
        self.locate.return_value=0
        self.assertTrue(game_start.defer(p,self.callback))
        for kind in (*entry.CARDS,'reward'):
            with patch.object(entry.Entry,'detect',return_value=entry.Cue(kind,(640,555))):
                self.assertEqual(p._game_boot.detect(None,False,None),entry.Cue('auth'))
        self.callback.assert_not_called()

    def test_manager_resolution_and_deferred_dispatch_keep_budget_and_command(self):
        p=self.p
        args=command(['-t','2','-e','--headless','-r','1600x900','--budget','0'])
        self.assertTrue(game_start.before_queue(p.suite,args,False))
        self.assertEqual(p.window_guard.requested,'1600x900')
        p.suite.command.assert_not_called()
        p.suite.j.begin.assert_not_called()
        self.finish(p._game_boot)
        p.suite.command.assert_called_once_with(args)
        self.assertEqual(args.budget,0)
        self.locate.return_value=0
        p.suite.j.order=['daily','vine']
        self.assertFalse(game_start.before_queue(p.suite,None,False))
        self.assertEqual(p.window_guard.requested,'')
        self.assertIsNone(p._game_boot)

    def test_child_launch_follows_first_pending_task_and_never_starts_advice(self):
        p=self.p
        p.executor=True
        p.daily_launch=Mock()
        p.suite.j.order=['daily','coffee']
        for mode,pending,daily,auto,want in (
                ('queue',[],False,True,False),('queue',[],True,False,True),
                ('resume',['coffee'],False,True,True),('resume',['daily'],False,True,False),
                ('advice',[],True,True,False)):
            with self.subTest(mode=mode,pending=pending,daily=daily):
                p._child_game=None
                p._prepared_task=mode
                p.suite.j.pending=pending
                p.daily_launch.isChecked.return_value=daily
                p.auto_start_game.isChecked.return_value=auto
                child_game.ensure_game(p,Mock(),Mock())
                self.assertIs(p._child_game.plan.launch,want)

    def test_manager_size_owned_during_child_prepare_only(self):
        p=self.p
        p.executor=True
        p.window_guard.requested='1600x900'
        with patch.object(screen,'w') as windows:
            windows.IsIconic.return_value=False
            windows.GetClientRect.return_value=(0,0,1600,1000)
            game_start.check_window(p,100)
            p.window_guard.assert_not_called()
            p._prepared_task='coffee'
            game_start.check_window(p,100)
            p.window_guard.assert_called_once_with(100,1600,1000)
            self.assertEqual(p.window_guard.requested,'1600x900')
            p.executor=False
            game_start.check_window(p,100)
            self.assertEqual(p.window_guard.requested,'')

    def test_busy_task_or_pending_game_blocks_session_switch(self):
        from sessions import Sessions
        tab=Mock()
        tab.p=p=self.p
        tab.recheck.isActive.return_value=False
        tab.names.currentData.return_value='other'
        tab.windows.currentData.return_value=(100,20,4.1)
        p.updates=SimpleNamespace(busy=lambda:False,job=None,stage=None)
        p.worker.probe=False
        p.close=Mock(return_value=True)
        p.session='default'
        with patch.object(screen,'game_identity',return_value=self.identity):
            for p._game_boot,p.suite.running,p.suite.busy.return_value in (
                    (object(),False,False),(None,True,False),(None,False,True)):
                Sessions.switch(tab)
                p.close.assert_not_called()
            p.suite.busy.return_value=False
            Sessions.switch(tab)
            p.close.assert_called_once_with()
            self.assertEqual(p.next_session,('other',self.identity))

    def test_existing_process_on_another_desktop_blocks_second_launcher(self):
        self.assertTrue(game_start.defer(self.p,self.callback))
        with patch.object(child_game.win_api,'current_session_id',return_value=4), \
             patch.object(screen,'binding',return_value=None),patch.object(screen,'game_pids',return_value=[]), \
             patch.object(entry,'multiple_game_windows',return_value=False), \
             patch.object(child_game,'_other_desktop',return_value='跨桌面阻止') as other, \
             patch.object(entry.Entry,'loop') as start:
            self.assertEqual(self.p._game_boot.loop('official.exe',None),'跨桌面阻止')
            other.assert_called_once_with(4)
            start.assert_not_called()


class Sizing(TestCase):
    def setUp(self):
        self.guard=game_window.WindowGuard(Mock())
        self.clock=self.enterContext(patch('game_window.time.monotonic',return_value=10.))
        self.resize=self.enterContext(patch('game_window.resize_game',return_value='resized'))
        self.identity=self.enterContext(patch.object(screen,'is_game',return_value=(1,2,3.)))

    def test_first_bad_frame_is_dropped_until_new_geometry(self):
        guard=self.guard
        self.assertFalse(guard(1,1920,1080))
        self.assertTrue(guard(1,1536,960))
        self.assertTrue(guard(1,1536,960))
        self.resize.assert_called_once()
        self.assertFalse(guard(1,1280,720))
        guard.notify.assert_called_once()
        self.assertTrue(guard(1,1536,960))
        self.assertEqual(self.resize.call_count,2)

    def test_async_request_that_never_takes_effect_is_bounded(self):
        for now,blocked in [(10.,True),(10.1,True),(11.7,True),(13.4,False),(18.,False)]:
            self.clock.return_value=now
            self.assertEqual(self.guard(1,1800,1000),blocked)
        self.assertEqual(self.resize.call_count,2)
        self.guard.notify.assert_called_once()

    def test_guard_disabled_or_process_replaced(self):
        self.guard.enabled=False
        self.assertFalse(self.guard(1,1800,1000))
        self.resize.assert_not_called()
        self.guard.enabled=True
        self.guard.requested='1600x900'
        self.assertTrue(self.guard(1,1280,720))
        self.assertEqual(self.resize.call_args.kwargs['requested'],'1600x900')
        self.identity.return_value=(1,2,4.)
        self.assertFalse(self.resize.call_args.kwargs['valid']())
        self.assertTrue(self.guard(1,1280,720))

    def test_failed_window_can_be_sized_again_after_external_correction(self):
        for now in (10.,12.,14.):
            self.clock.return_value=now
            self.guard(1,1800,1000)
        self.assertEqual(self.resize.call_count,2)
        self.assertFalse(self.guard(1,1600,900))
        self.assertTrue(self.guard(1,1800,1000))
        self.assertEqual(self.resize.call_count,3)

    def test_capture_respects_ownership_before_and_during_a_change(self):
        p=SimpleNamespace(child_mode=True,executor=False,managed_task=False,
                          config_check=False,config_warning='',worker=Mock(),
                          auto_resize_game=Mock(),suite=Mock(running=False),_game_boot=None)
        with patch.object(screen.Capture,'window_guard',None):
            game_start.install(p)
            guard=screen.Capture.window_guard
            self.assertFalse(guard(1,1800,1000))
            p.child_mode=False
            p.executor=True
            self.assertFalse(guard(1,1800,1000))
            p.executor=False
            p.managed_task=True
            self.assertFalse(guard(1,1800,1000))
            self.resize.assert_not_called()
            p.suite.running=True
            self.assertTrue(guard(1,1800,1000))
            valid=self.resize.call_args.kwargs['valid']
            self.assertTrue(valid())
            p.child_mode=True
            self.assertFalse(valid())
            p.child_mode=False
            p.suite.running=False
            p.executor=True
            p._prepared_task='coffee'
            self.assertTrue(valid())

    def test_launcher_capture_never_resizes_and_game_discards_old_size(self):
        guard=Mock(return_value=True)
        with patch.object(screen.Capture,'window_guard',guard), \
             patch.object(screen.w,'GetClientRect',return_value=(0,0,1600,1000)), \
             patch.object(screen.win32process,'GetWindowThreadProcessId',side_effect=RuntimeError('next')):
            camera=screen.Capture(validator=lambda h:True)
            with self.assertRaisesRegex(RuntimeError,'next'):camera.grab(1)
            guard.assert_not_called()
            with self.assertRaises(screen.StaleFrame):screen.Capture().grab(1)
            guard.assert_called_once_with(1,1600,1000)
