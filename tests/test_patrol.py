"""Offline patrol route storage, UI guards and scoped key replay tests."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from PySide6.QtWidgets import QApplication, QWidget
import win32con as wc

import patrol
import numpy as np
import patrol_position as position


class FakeToggle:
    def __init__(self, value=True):
        self.value=value

    def isChecked(self):
        return self.value


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def make_panel(self,background=False):
        return SimpleNamespace(running=False,entering=False,brewing=False,hotel_active=False,
                               buttons={'background':FakeToggle(background)})

    def make_patrol(self,root,panel=None):
        p=patrol.Patrol(panel or self.make_panel(),Path(root))
        self.qt.processEvents()
        return p

    def target_mocks(self,foreground=10):
        win=Mock()
        win.IsWindow.return_value=True
        win.IsIconic.return_value=False
        win.GetForegroundWindow.return_value=foreground
        win.GetClientRect.return_value=(0,0,1280,720)
        process=Mock()
        process.GetWindowThreadProcessId.return_value=(1,2)
        user=Mock()
        user.MapVirtualKey.return_value=0x11
        return win,process,user


class Routes(Base):
    def test_duplicate_name_preserves_first_recording(self):
        with TemporaryDirectory() as root:
            route=patrol.write_route(root,'花园',[{'keys':['W'],'ms':500}])
            original=route.read_bytes()
            with self.assertRaisesRegex(ValueError,'同名'):
                patrol.write_route(root,'花园',[{'keys':['D'],'ms':250}])
            self.assertEqual(route.read_bytes(),original)
            self.assertEqual(list(Path(root).resolve().iterdir()),[route])

    def test_roundtrip_whitelist_and_limits(self):
        with TemporaryDirectory() as root:
            folder=Path(root)/'routes'
            steps=[{'keys':['D','W'],'ms':120},{'keys':['S'],'ms':80}]
            path=patrol.write_route(folder,'巡游 1',steps)
            self.assertEqual(path.name,'巡游 1.json')
            loaded=patrol.load_route(path,folder)
            self.assertEqual(loaded['duration_ms'],200)
            self.assertEqual(loaded['steps'][0]['keys'],('W','D'))
            self.assertEqual([r['name'] for r in patrol.list_routes(folder)],['巡游 1'])
            data=json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(set(data),{'version','name','duration_ms','steps'})
            self.assertEqual(set(data['steps'][0]),{'keys','ms'})

    def test_rejects_names_keys_and_bad_files(self):
        with TemporaryDirectory() as root:
            folder=Path(root)/'routes'
            folder.mkdir()
            for name in ('','../x','a/b','CON','x'*33,'路线.'):
                with self.assertRaises(ValueError):patrol.write_route(folder,name,[{'keys':['W'],'ms':10}])
            for steps in ([], [{'keys':['F'],'ms':10}], [{'keys':['W'],'ms':0}],
                          [{'keys':['W'],'ms':patrol.MAX_STEP_MS+1}],
                          [{'keys':['W'],'ms':True}],
                          [{'keys':['W'],'ms':5000} for _ in range(37)],
                          [{'keys':['W'],'ms':10,'extra':1}]):
                with self.assertRaises(ValueError):patrol.write_route(folder,'ok',steps)
            good=patrol.write_route(folder,'good',[{'keys':['W'],'ms':10}])
            (folder/'bad.json').write_text('{"version":1,"name":"bad","duration_ms":10,'
                                           '"steps":[{"keys":["F"],"ms":10}]}',encoding='utf-8')
            (folder/'other.json').write_text('{"version":1}',encoding='utf-8')
            outside=Path(root)/'outside.json'
            outside.write_text(good.read_text(encoding='utf-8'),encoding='utf-8')
            with self.assertRaises(ValueError):patrol.load_route(outside,folder)
            self.assertEqual([r['name'] for r in patrol.list_routes(folder)],['good'])
            self.assertEqual(patrol.list_routes(Path(root)/'missing'),[])

    def test_page_controls_and_busy_guard(self):
        with TemporaryDirectory() as root:
            panel=self.make_panel()
            p=self.make_patrol(root,panel)
            self.assertIsInstance(p.page,QWidget)
            texts=[]
            for child in p.page.findChildren(QWidget):
                if hasattr(child,'text') and callable(child.text):
                    try: texts.append(child.text())
                    except Exception: pass
            joined=' '.join(texts)
            for word in ('使用说明','开始录制','保存路线','回放路线','停止','W、A、S、D'):
                self.assertIn(word,joined)
            self.assertFalse(p.active)
            for name in ('running','entering','brewing','hotel_active'):
                setattr(panel,name,True)
                p.start_record()
                self.qt.processEvents()
                self.assertFalse(p.active)
                self.assertIn('当前任务',p.status.text())
                setattr(panel,name,False)
            p.start_playback()
            self.qt.processEvents()
            self.assertFalse(p.active)
            self.assertIn('请先选择',p.status.text())
            p.stop()


class Input(Base):
    def test_blocked_releases_original_key_before_any_recovery(self):
        p=self.make_patrol(self.enterContext(TemporaryDirectory()))
        win,process,user=self.target_mocks(foreground=99)
        job=patrol._Job('play')
        job.mark_frame(time.monotonic()+10)
        with (patch('patrol.w',win),patch('patrol.win32process',process),
              patch('patrol.win32api',user),patch('patrol.send') as physical,
              patch('patrol.down',return_value=False)):
            p._press('W',10,2,True,job)
            job.blocked.set()
            with self.assertRaises(patrol._Blocked):
                p._play_ok(job,10,2,(1280,720),True)
            self.assertIsNone(p._input)
            self.assertFalse(job.blocked.is_set())
            self.assertEqual([c.args[:3] for c in win.PostMessage.call_args_list],
                             [(10,wc.WM_KEYDOWN,ord('W')),(10,wc.WM_KEYUP,ord('W'))])
            physical.assert_not_called()

    def test_yaw_and_recovery_only_post_to_original_window(self):
        p=self.make_patrol(self.enterContext(TemporaryDirectory()))
        win,process,user=self.target_mocks(foreground=99)
        job=patrol._Job('play')
        job.mark_frame(time.monotonic()+10)
        with (patch('patrol.w',win),patch('patrol.win32process',process),
              patch('patrol.win32api',user),patch('patrol.send') as physical,
              patch('patrol.down',return_value=False),patch('patrol.is_game',return_value=True)):
            p._yaw(job,10,2,(1280,720),True,2)
            self.assertEqual([c.args for c in win.PostMessage.call_args_list],
                             [(10,wc.WM_MOUSEMOVE,0,360<<16|x) for x in (640,671)])
            win.PostMessage.reset_mock()
            win.GetForegroundWindow.return_value=10
            p._play_steps(job,10,2,(1280,720),dict(name='r',duration_ms=60,
                steps=[dict(keys=('D',),ms=60)],correction=True),False)
            self.assertEqual([c.args[:3] for c in win.PostMessage.call_args_list],
                             [(10,wc.WM_KEYDOWN,ord('D')),(10,wc.WM_KEYUP,ord('D'))])
            win.PostMessage.reset_mock()
            def replace(*args):
                process.GetWindowThreadProcessId.return_value=(1,999)
            win.PostMessage.side_effect=replace
            with self.assertRaises(patrol._Stop):p._yaw(job,10,2,(1280,720),True,2)
            self.assertEqual(win.PostMessage.call_count,1)
            physical.assert_not_called()
            user.SetCursorPos.assert_not_called()
            win.SetForegroundWindow.assert_not_called()

    def test_remapped_arrow_keyup_uses_original_key_and_window(self):
        p=self.make_patrol(self.enterContext(TemporaryDirectory()))
        win,process,user=self.target_mocks(foreground=99)
        with (patch('patrol.w',win),patch('patrol.win32process',process),
              patch('patrol.win32api',user),patch('patrol.send') as physical,
              patch.dict(patrol.VIRTUAL,walk=wc.VK_UP)):
            p._press('W',10,2,True)
            patrol.VIRTUAL['walk']=ord('W')
            self.assertTrue(p._release_all())
            physical.assert_not_called()
            self.assertEqual([c.args[:3] for c in win.PostMessage.call_args_list],
                             [(10,wc.WM_KEYDOWN,wc.VK_UP),(10,wc.WM_KEYUP,wc.VK_UP)])
            self.assertTrue(all(c.args[3]&0x01000000 for c in win.PostMessage.call_args_list))

    def test_record_keeps_internal_pauses_and_discards_initial_and_final_idle(self):
        with TemporaryDirectory() as root:
            p=self.make_patrol(root)
            win,process,user=self.target_mocks()
            job=patrol._Job('record')
            job.mark_frame(10)
            samples=iter(((),('W',),(),(),('D',),(),()))
            held=()
            def state(key):
                nonlocal held
                if key==wc.VK_F8:
                    held=next(samples,None)
                    return held is None
                return any(key==patrol.VK[k] for k in held)
            with (patch('patrol.w',win),patch('patrol.win32process',process),
                  patch('patrol.time') as clock,patch('patrol.down',side_effect=state)):
                clock.monotonic.side_effect=[10+i*.1 for i in range(8)]
                steps,total,_=p._record_loop(job,10,2,(1280,720))
            self.assertEqual(total,400)
            recorded=patrol.load_route(patrol.write_route(root,'停顿',steps))
            self.assertEqual([(s['keys'],s['ms']) for s in recorded['steps']],
                             [(('W',),100),((),200),(('D',),100)])

    def test_release_retries_in_original_window_and_retains_failed_keys(self):
        with TemporaryDirectory() as root:
            p=self.make_patrol(root)
            win,process,user=self.target_mocks(foreground=99)
            with (patch('patrol.w',win),patch('patrol.win32process',process),
                  patch('patrol.win32api',user),patch('patrol.send') as physical):
                p._press('W',10,2,True)
                p._press('A',10,2,True)
                win.PostMessage.side_effect=[OSError(),False,None,False,False,False]
                self.assertFalse(p._release_all())
                self.assertEqual(p._input['keys'],['W'])
                win.PostMessage.side_effect=None
                self.assertTrue(p._release_all())
                self.assertIsNone(p._input)
                physical.assert_not_called()
                self.assertTrue(all(c.args[0]==10 for c in win.PostMessage.call_args_list))

    def test_failed_press_still_sends_release(self):
        with TemporaryDirectory() as root:
            p=self.make_patrol(root)
            win,process,user=self.target_mocks()
            with (patch('patrol.w',win),patch('patrol.win32process',process),
                  patch('patrol.win32api',user)):
                win.PostMessage.side_effect=[OSError(),None]
                with self.assertRaises(OSError):p._press('W',10,2,True)
                self.assertEqual(win.PostMessage.call_args.args[1],wc.WM_KEYUP)
                self.assertIsNone(p._input)

    def test_background_messages_are_scoped_to_original_game_window(self):
        with TemporaryDirectory() as root:
            p=self.make_patrol(root)
            win,process,user=self.target_mocks(foreground=99)
            with (patch('patrol.w',win),patch('patrol.win32process',process),
                  patch('patrol.win32api',user),patch('patrol.send') as physical):
                p._press('W',10,2,True)
                p._press('A',10,2,True)
                physical.assert_not_called()
                self.assertEqual(user.MapVirtualKey.call_count,2)
                down_calls=[c.args for c in win.PostMessage.call_args_list]
                self.assertEqual(down_calls,[(10,wc.WM_KEYDOWN,0x57,0x11<<16|1),
                                             (10,wc.WM_KEYDOWN,0x41,0x11<<16|1)])
                with self.assertRaises(ValueError):p._press('F',10,2,True)
                self.assertEqual(win.PostMessage.call_count,2)
                p.stop()
                self.assertFalse(p.active)
                ups=[c.args[:3] for c in win.PostMessage.call_args_list[2:]]
                self.assertEqual(ups,[(10,wc.WM_KEYUP,0x41),(10,wc.WM_KEYUP,0x57)])
                self.assertTrue(all(c.args[3]&0xC0000000 for c in win.PostMessage.call_args_list[2:]))
                with self.assertRaises(RuntimeError):
                    process.GetWindowThreadProcessId.return_value=(1,3)
                    p._press('W',10,2,True)

    def test_foreground_release_never_reaches_another_window(self):
        with TemporaryDirectory() as root:
            p=self.make_patrol(root)
            win,process,user=self.target_mocks(foreground=10)
            with (patch('patrol.w',win),patch('patrol.win32process',process),
                  patch('patrol.win32api',user),patch('patrol.send') as physical):
                p._press('W',10,2,False)
                physical.assert_called_once_with('walk',False)
                win.GetForegroundWindow.return_value=20
                p._release_all()
                self.assertEqual(physical.call_args_list,[call('walk',False)])
                win.PostMessage.assert_called_once_with(10,wc.WM_KEYUP,0x57,0x11<<16|1|0xC0000000)
                win.GetForegroundWindow.return_value=30
                with self.assertRaises(RuntimeError):
                    p._press('D',10,2,False)
                self.assertEqual(physical.call_args_list,[call('walk',False)])

    def test_f8_and_focus_stop_playback_and_release(self):
        route={'name':'r','duration_ms':60,'steps':[{'keys':('W',),'ms':60}]}
        with TemporaryDirectory() as root:
            p=self.make_patrol(root)
            win,process,user=self.target_mocks(foreground=10)
            job=patrol._Job('play')
            job.target(10,2,(1280,720))
            job.mark_frame(time.monotonic()+10)
            job.arm(time.monotonic())
            with (patch('patrol.w',win),patch('patrol.win32process',process),
                  patch('patrol.win32api',user),patch('patrol.send') as physical,
                  patch('patrol.down',return_value=False)):
                p._play_loop(job,10,2,(1280,720),route,False)
                self.assertEqual(physical.call_args_list,[call('walk',False),call('walk',True)])
                win.GetForegroundWindow.return_value=20
                with self.assertRaises(patrol._Stop):
                    p._play_loop(job,10,2,(1280,720),route,False)
                p._release_all()
                self.assertEqual(physical.call_args_list,[call('walk',False),call('walk',True)])
                win.GetForegroundWindow.return_value=10
                with patch('patrol.down',side_effect=lambda vk:vk==wc.VK_F8):
                    with self.assertRaises(patrol._Stop):
                        p._play_loop(job,10,2,(1280,720),route,False)
                with patch('patrol.down',side_effect=lambda vk:vk==wc.VK_LWIN):
                    with self.assertRaisesRegex(patrol._Stop,'组合键'):
                        p._play_loop(job,10,2,(1280,720),route,False)
                self.assertIsNone(p._input)


class Positions(Base):
    def setUp(self):
        self.folder=Path(self.enterContext(TemporaryDirectory()))
        self.p=self.make_patrol(self.folder)
        self.img=np.random.default_rng(478).integers(0,256,(720,1280,3),dtype=np.uint8)
        self.img[180:510]=np.repeat(np.repeat(self.img[:33,:128],10,axis=0),10,axis=1)
        self.steps=[dict(keys=('W',),ms=5000)]
        self.points=[dict(ms=i*2500,signature=position.encode(self.sample(5*i))) for i in range(3)]
        self.route=patrol.route_document('码头',self.steps,self.points)

    def sample(self,shift,vertical=0):
        frame=self.img.copy()
        frame[:150]=np.roll(frame[:150],(2*vertical,2*shift),axis=(0,1))
        return position.signature(frame)

    def play(self,*samples,segment=0,blocked=False,gap=False):
        job=Mock()
        job.latest.side_effect=[s if isinstance(s,Exception) else (float('inf'),s) for s in samples]
        self.actions=[]
        self.delays=[]
        def pause(job,check,pauses,end,reason):
            self.delays.append(pauses.next(end))
        def record(*args):
            self.actions.extend(args[-2]['steps'])
            if blocked and len(self.actions)==1:raise patrol._Blocked('wall')
            if gap and len(self.actions)==1:raise patrol._FrameGap('lost')
        with (patch.object(self.p,'_play_ok'),patch.object(self.p,'_play_steps',side_effect=record),
              patch.object(self.p,'_pause_playback',side_effect=pause)):
            return self.p._play_loop(job,10,2,(1280,720),dict(self.route,segment=segment),True)

    def test_landmarks_recorded_by_time_not_by_step(self):
        job=patrol._Job('record')
        job.mark_frame(1,self.sample(0))
        job.first_movement(1)
        job.mark_frame(2,self.sample(2))
        job.mark_frame(3.5,self.sample(5))
        job.mark_frame(6,self.sample(10))
        self.assertEqual(job.finish_landmarks(5000),self.points)
        self.assertEqual(job.finish_landmarks(2500),self.points[:2])

    def test_fast_movement_uses_observed_velocity_near_landmark(self):
        job=patrol._Job('record')
        job.mark_frame(1,self.sample(0))
        job.first_movement(1)
        job.mark_frame(3.1,self.sample(20))
        job.mark_frame(3.5,self.sample(24))
        points=job.finish_landmarks(2500)
        self.assertEqual(points[-1]['velocity'],[4,0,400])
        self.route=patrol.route_document('码头',[dict(keys=('W',),ms=2500)],points)
        self.play(self.sample(0),self.sample(22),self.sample(24))
        self.assertEqual(self.actions[-1],dict(keys=('W',),ms=200))
        points[-1]['velocity']=[4,0,1500]
        with self.assertRaises(ValueError):patrol.import_route(self.folder,self.route)

    def test_private_landmarks_local_only_share_does_not_overwrite(self):
        path=patrol.write_route(self.folder,'码头',self.steps,self.points)
        self.p._reload_routes()
        self.assertEqual(self.p.segment_combo.count(),2)
        self.assertEqual(patrol.load_route(path)['landmarks'],self.points)
        exported=patrol.export_route(self.folder,'码头')
        self.assertEqual(exported,patrol.route_document('码头',self.steps))
        self.assertEqual(patrol.import_route(self.folder,exported,save=True),'码头')
        self.assertEqual(patrol.load_route(path)['landmarks'],self.points)
        other=self.folder/'import'
        self.assertEqual(patrol.import_route(other,exported),'码头')
        self.assertFalse(other.exists())
        self.assertEqual(patrol.import_route(other,exported,save=True),'码头')
        exported['steps'][0]['keys']=['S']
        with self.assertRaises(ValueError):patrol.import_route(other,exported,save=True)
        self.assertEqual(patrol.load_route(other/path.name)['steps'],self.steps)

    def test_invalid_landmark_or_inserted_interaction_rejected(self):
        for bad in ([],self.points[1:],self.points[::-1],[dict(ms=0,signature='not-a-map')]):
            with self.assertRaises(ValueError):patrol.import_route(self.folder,dict(self.route,landmarks=bad))
        self.route['steps'][0]['keys']=['F']
        with self.assertRaises(ValueError):patrol.import_route(self.folder,self.route)

    def test_wrong_position_blank_map_or_camera_never_moves(self):
        wrong=self.sample(0)
        wrong[-256:]*=-1
        symbol=self.sample(0)
        symbol[:-256]=0
        symbol[:-256].reshape(48,48)[10:17,10:17]=12
        self.assertIsNone(position.offset(symbol,symbol))
        for bad in (self.sample(3),wrong):
            with self.assertRaises(patrol._Stop):self.play(bad)
            self.assertEqual(self.actions,[])
            self.assertEqual(self.delays,[])
        with self.assertRaisesRegex(patrol._Stop,'F8'):
            self.play(*([np.zeros_like(wrong)]*9),patrol._Stop('F8'))
        self.assertEqual(self.actions,[])
        self.assertEqual(self.delays,[3,5,8,8,8])

    def test_missing_map_at_start_waits_without_accepting_a_different_place(self):
        s=self.sample
        blank=np.zeros_like(s(0))
        self.play(*([blank]*9),s(5),s(5),s(10),segment=1)
        self.assertEqual(self.delays,[3,5,8,8,8])
        self.assertEqual(self.actions,[dict(keys=('W',),ms=2500)])
        with self.assertRaisesRegex(patrol._Stop,'起点不匹配'):
            self.play(blank,s(8),s(8),segment=1)
        self.assertEqual(self.actions,[])
        self.assertEqual(self.delays,[3])
        with self.assertRaisesRegex(patrol._Stop,'定位不符'):
            self.play(blank,s(19),s(19),segment=1)
        self.assertEqual(self.actions,[])
        self.assertEqual(self.delays,[3])

    def test_resume_from_verified_landmark_only_runs_remaining_time(self):
        self.assertEqual(self.play(self.sample(5),self.sample(10),segment=1),2500)
        self.assertEqual(self.actions,[dict(keys=('W',),ms=2500)])

    def test_corrects_once_in_measured_direction_and_checks_again(self):
        for shift,key in ((8,'W'),(12,'S')):
            self.play(self.sample(5),self.sample(shift),self.sample(10),segment=1)
            self.assertEqual(self.actions[-1],dict(keys=(key,),ms=250))
        self.play(self.sample(5),*([self.sample(8)]*8),self.sample(10),self.sample(10),segment=1)
        self.assertEqual(self.delays,[3,5,8,8])
        self.assertEqual(len(self.actions),2)
        self.assertIsNone(position.correction(self.sample(5),self.sample(10),(0,3),self.steps))

    def test_corrects_lateral_drift_and_rejects_divergence_and_turns(self):
        s=self.sample
        self.play(s(5),s(8,-3),s(8),s(10),segment=1)
        self.assertEqual([step['keys'] for step in self.actions],[('W',),('D',),('W',)])
        with self.assertRaisesRegex(patrol._Stop,'未靠近'):
            self.play(s(5),s(8,-3),s(8,4),segment=1)
        self.assertEqual(len(self.actions),2)
        wrong=s(8)
        wrong[-256:]*=-1
        with self.assertRaisesRegex(patrol._Stop,'视角不明'):
            self.play(s(5),wrong,segment=1)
        self.assertEqual(len(self.actions),1)
        turns=[dict(keys=(k,),ms=1250) for k in 'WA']
        self.assertIsNone(position.correction(s(5),s(10),(0,3),turns,lateral=True))

    def test_yaw_requires_both_flanks_and_progress_at_same_location(self):
        s=self.sample
        tilted=s(0)
        sides=tilted[-256:].reshape(2,8,16)
        sides[:]=np.roll(sides,2,axis=2)
        with patch.object(self.p,'_yaw') as turn:
            self.play(tilted,s(0),s(5),s(10))
            self.assertEqual(turn.call_args.args[-1],2)
            with self.assertRaisesRegex(patrol._Stop,'F8'):
                self.play(*([tilted]*8),patrol._Stop('F8'))
            self.assertEqual(self.delays,[3,5,8,8])
            self.assertEqual(self.actions,[])
            with self.assertRaisesRegex(patrol._Stop,'转向后位置不符'):self.play(tilted,s(4))
            self.assertEqual(turn.call_count,3)
            sides[1]=np.roll(sides[1],-4,axis=1)
            with self.assertRaisesRegex(patrol._Stop,'未核实录制视角'):self.play(tilted)
            self.assertEqual(turn.call_count,3)

    def test_escape_requires_side_then_forward_progress(self):
        s=self.sample
        self.play(s(5),s(6),s(6),s(6),s(6,2),s(8,2),s(10,2),s(10),segment=1,blocked=True)
        self.assertEqual(self.delays,[3])
        self.assertEqual([(d['keys'][0],d['ms']) for d in self.actions],
                         [('W',2500),('D',200),('W',250),('W',250),('A',250)])
        for frames in [0,7]:
            with self.assertRaisesRegex(patrol._Stop,'侧移无效'):
                self.play(s(5),s(6),s(6),s(6),*([s(6)]*frames),s(6,-2),s(6,-2),segment=1,blocked=True)
            self.assertEqual(len(self.actions),2)
            self.assertEqual(self.delays,[3,5,8,8,8] if frames else [3])
        with self.assertRaisesRegex(patrol._Stop,'仍受阻'):
            self.play(s(5),s(6),s(6),s(6),*([s(6,2)]*8),s(5,2),s(5,2),segment=1,blocked=True)
        self.assertEqual(len(self.actions),3)

    def test_delayed_arrival_does_not_replay_interrupted_section_or_pulse(self):
        s=self.sample
        self.play(s(5),s(6),s(10),s(10),segment=1,blocked=True)
        self.assertEqual(self.actions,[dict(keys=('W',),ms=2500)])
        self.assertEqual(self.delays,[3])
        self.play(s(5),s(8),s(8),s(8),s(8),s(10),s(10),segment=1)
        self.assertEqual(self.delays,[3,5])
        self.assertEqual([a['ms'] for a in self.actions],[2500,250])

    def test_pause_needs_two_matching_fresh_locations_and_views(self):
        s=self.sample
        wrong=s(10)
        wrong[-256:]*=-1
        for a,b in [(s(9),s(10)),(wrong,s(10)),(s(4),s(4))]:
            with self.assertRaises(patrol._Stop):
                self.play(s(5),s(6),a,b,segment=1,blocked=True)
            self.assertEqual(len(self.actions),1)
        self.play(s(5),np.zeros_like(s(5)),s(10),s(10),segment=1)
        self.assertEqual(self.delays,[3])
        self.assertEqual(len(self.actions),1)

    def test_delayed_yaw_confirmation_does_not_send_a_second_turn(self):
        s=self.sample
        tilted=s(0)
        sides=tilted[-256:].reshape(2,8,16)
        sides[:]=np.roll(sides,2,axis=2)
        with patch.object(self.p,'_yaw') as turn:
            self.play(*([tilted]*10),s(0),s(0),s(5),s(10))
            self.assertEqual(self.delays,[3,5,8,8,8])
            turn.assert_called_once()

    def test_frame_gap_resumes_after_verified_landmark_without_replaying_section(self):
        s=self.sample
        gaps=[patrol._FrameGap('frozen') for _ in range(4)]
        self.play(s(0),*gaps,s(5),s(5),s(10),gap=True)
        self.assertEqual(self.delays,[3,5,8,8,8])
        self.assertEqual(self.actions,[dict(keys=('W',),ms=2500)]*2)
        with self.assertRaisesRegex(patrol._Stop,'恢复后位置不符'):
            self.play(s(0),*gaps,s(1),s(1),gap=True)
        self.assertEqual(len(self.actions),1)

    def test_rejoin_only_adjacent_verified_straight(self):
        self.route['landmarks'][2]['signature']=position.encode(self.sample(18))
        self.play(self.sample(0),self.sample(18))
        self.assertEqual(self.actions,[dict(keys=('W',),ms=2500)])
        self.route['steps']=[dict(keys=[k],ms=2500) for k in 'WD']
        with self.assertRaisesRegex(patrol._Stop,'小地图不匹配'):
            self.play(self.sample(0),self.sample(18))
        self.assertEqual(len(self.actions),1)

    def test_stale_render_is_never_treated_as_wall(self):
        for moving_actor,landmark,blank in [(True,False,False),(False,False,False),
                                            (False,True,False),(True,True,True)]:
            win,process,user=self.target_mocks(foreground=99)
            job=patrol._Job('play')
            job.landmark_play=landmark
            job.arm(1)
            job.stop.wait=Mock(side_effect=[False,True])
            cam=Mock()
            after=self.img.copy()
            if moving_actor:after[250:570,492:788]=255
            if blank:after[:150]=0
            cam.grab.side_effect=[self.img,after]
            with (patch('patrol.Capture',return_value=cam),patch('patrol.locate',return_value=10),
                  patch('patrol.is_game',return_value=True),patch('patrol.w',win),
                  patch('patrol.win32process',process),patch('patrol.win32api',user),
                  patch('patrol.navigation',return_value='world'),patch('patrol.active',return_value=False),
                  patch('patrol.time') as clock):
                clock.monotonic.side_effect=[1,1,3,3]
                self.p._input={'keys':['W']}
                try:self.p._capture(job)
                finally:self.p._input=None
            self.assertEqual(job.blocked.is_set(),moving_actor and not blank)
            self.assertEqual(job.frame_gap.is_set(),landmark and (blank or not moving_actor))
            self.assertEqual(job.abort.is_set(),not landmark and not moving_actor)
            cam.close.assert_called_once()

    def test_capture_gap_requires_new_world_frame_from_same_source(self):
        for outcome in ('fresh','combat','changed','window','legacy'):
            with self.subTest(outcome=outcome):
                job=patrol._Job('play')
                job.landmark_play=outcome!='legacy'
                job.stop.wait=Mock(side_effect=[False,False,False,True])
                cam=Mock(method='WGC')
                changed=self.img.copy()
                changed[260:360,510:620]=255
                def last(h):
                    if outcome=='changed':cam.method='other'
                    return changed
                gap=patrol.StaleFrame('窗口已改变' if outcome=='window' else '等待游戏画面变化')
                frames=iter([self.img,gap,self.img,changed])
                def grab(h):
                    frame=next(frames)
                    if isinstance(frame,Exception):raise frame
                    return last(h) if frame is changed else frame
                cam.grab.side_effect=grab
                win,process,user=self.target_mocks(foreground=99)
                actual=job.mark_frame
                job.mark_frame=Mock(side_effect=actual)
                with (patch('patrol.Capture',return_value=cam),patch('patrol.locate',return_value=10),
                      patch('patrol.is_game',return_value=True),patch('patrol.w',win),
                      patch('patrol.win32process',process),patch('patrol.win32api',user),
                      patch('patrol.navigation',return_value='world'),
                      patch('patrol.active',side_effect=[False,outcome=='combat'])):
                    self.p._capture(job)
                self.assertEqual(job.abort.is_set(),outcome!='fresh')
                self.assertEqual(job.frame_gap.is_set(),outcome not in ('legacy','window'))
                self.assertEqual(job.mark_frame.call_count,2 if outcome=='fresh' else 1)
                self.assertFalse(win.PostMessage.called)
                cam.close.assert_called_once()

    def test_dead_monitor_aborts_even_during_read_only_wait(self):
        job=patrol._Job('play')
        job.landmark_play=True
        job.frame_gap.set()
        with patch.object(self.p,'_capture',side_effect=RuntimeError('lost')):
            self.p._monitor(job)
        self.assertTrue(job.abort.is_set())
        self.assertIn('监控中断',job.failure())


class Monitor(Base):
    def test_small_animation_is_not_progress(self):
        import numpy as np
        a=np.zeros((20,40,3),dtype=np.uint8)
        b=a.copy()
        b[0]=245
        self.assertFalse(patrol.scenery_moved(a,b))
        b[2:10]=150
        self.assertTrue(patrol.scenery_moved(a,b))

    def run_monitor(self,state,combat):
        class FakeCapture:
            def __init__(self):self.closed=False
            def grab(self,h):
                import numpy as np
                return np.zeros((720,1280,3),dtype='uint8')
            def close(self):self.closed=True
        cam=FakeCapture()
        win,process,user=self.target_mocks()
        job=patrol._Job('play')
        with (patch('patrol.Capture',return_value=cam),patch('patrol.locate',return_value=10),
              patch('patrol.is_game',return_value=True),patch('patrol.w',win),
              patch('patrol.win32process',process),patch('patrol.win32api',user),
              patch('patrol.navigation',return_value=state),patch('patrol.active',return_value=combat)):
            p=self.make_patrol(Path(self.enterContext(TemporaryDirectory())))
            p._monitor(job)
        return job,cam

    def test_slow_detection_cannot_refresh_old_capture(self):
        with patch('patrol.time') as clock:
            clock.monotonic.side_effect=[10,11+patrol.FRAME_MAX_AGE]
            job,cam=self.run_monitor('world',False)
        self.assertFalse(job.ready)
        self.assertIn('识别超时',job.failure())
        self.assertTrue(cam.closed)

    def test_monitor_rejects_lost_world_and_combat(self):
        job,cam=self.run_monitor('menu',False)
        self.assertTrue(job.abort.is_set())
        self.assertIn('大世界',job.failure())
        self.assertTrue(cam.closed)
        job,cam=self.run_monitor('world',True)
        self.assertTrue(job.abort.is_set())
        self.assertIn('战斗',job.failure())
        self.assertTrue(cam.closed)


if __name__=='__main__':
    unittest.main()
