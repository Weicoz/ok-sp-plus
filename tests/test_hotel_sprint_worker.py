"""Sprint through actual Worker.loop, Hotel and PostMessage routing on fake windows."""
from contextlib import ExitStack
from itertools import count
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np
import win32con as wc

import actions
from hotel import Hotel
from hotel_setup import TIERS
from hotel_sprint import PAUSE_SPRINT, week_id
from screen import CaptureUnavailable, StaleFrame
from worker import Worker


class BackgroundSprint(TestCase):
    GAME=19
    OTHER=37

    def run_step(self,phase,*,changed='',sync=False,owned=True,mode='weekly'):
        # Real recognition of the settlement wording, real sprint double-read,
        # refresh and record. Seed only the already completed room and mock HUD.
        worker=Worker()
        self.receipts=[]
        self.messages=[]
        worker.event.connect(self.messages.append)
        worker.hotel_receipt.connect(self.receipts.append)
        worker.configure(dict(actions.DEFAULTS,background=True,auto_combat=False,
                              hotel=True,hotel_start=True,hotel_route=True,hotel_mode=mode,
                              hotel_claim=True,hotel_budget=240,hotel_double=True,hotel_return=False,
                              mouse_guard=False,cursor_sync=sync),True)
        self.assertFalse(worker.cfg['hotel_claim'])
        self.assertFalse(worker.cfg['hotel_double'])
        self.assertEqual(worker.cfg['hotel_budget'],0)
        now=[10.]
        frame=np.full((720,1280,3),25,np.uint8)
        if phase in ('rewards','receipt'):
            frame[269:281,414:431]=[80,185,220]
            frame[297:375,352:432]=[80,185,220]
        room=(5,12) if mode=='elite' else (1,8)
        def controller(*args):
            hotel=Hotel(*args)
            sprint=hotel.sprint
            sprint.mode=mode
            sprint.week=week_id()
            sprint.start=8.
            if owned:
                sprint.before=(100,3000)
                sprint.enter('entry',8.1)
                sprint.registered((TIERS[0],4),8.2)
            if phase in ('rewards','receipt'):
                sprint.before=(500,3000)
                sprint.free=True
                if phase=='receipt':sprint.awaiting=1
            if phase=='score':
                sprint.limit=1
                sprint.free=False
                sprint.meter.observe(True,8.)
                sprint.meter.initial={'hall':200}
                if mode=='elite':
                    sprint.meter.unstuck_attempts=1
                    sprint.meter.recoveries=2
            sprint.fought=True
            sprint.elite=mode=='elite'
            sprint.room=sprint.assigned=room
            if phase in ('preview','score'):
                # Seed the actual prior pause and quit transitions. The worker
                # must still verify the preview again on the dispatch frame.
                for key,point in (('pause',(0,0)),('quit',(127,656))):
                    sprint.plan(key,point,8.3,room)
                    sprint.plan(key,point,8.4,room)
                    sprint.record(8.5)
            sprint.enter(phase,9.)
            if changed.startswith('timeout'):
                sprint.deadline=10.
            self.hotel=hotel
            return hotel

        def grab(h):
            self.assertEqual(h,self.GAME)
            now[0]+=.3 if phase=='score' else .1
            if capture.call_count<3:return frame
            if changed=='stale':raise StaleFrame()
            if changed=='missing':raise CaptureUnavailable()
            if changed=='resize':return np.zeros((1080,1920,3),np.uint8)
            if changed=='focus':win.GetForegroundWindow.return_value=self.GAME
            if changed=='stop':worker.live=False
            if changed=='expired':now[0]+=1.5
            if changed=='already_claimed':
                fresh=frame.copy()
                fresh[317:352,375:409]=[22,212,45]
                return fresh
            return frame+5 if changed else frame

        def words(img,*args):
            if phase in ('rewards','receipt'):
                from tests.test_hotel_sprint import overlay
                x,y,r,b=args[:4]
                if changed=='other_dialog' and img[0,0,0]==30:return []
                return [(s,i,j) for s,i,j in overlay() if x<=i<r and y<=j<b]
            if phase=='score':
                x,y,r,b=args[:4]
                balance=140 if changed=='drop' else 200
                rows=[('希尔伯特旅馆',118,40),('每周报酬',84,209),('150/3000',92,228)]
                if changed!='no_meter':rows.append((f'{balance}/240',1142,42))
                return [(s,i,j) for s,i,j in rows if x<=i<r and y<=j<b]
            if args[:4]!=(240,135,1040,690):return []
            fresh=img[0,0,0]==30
            text='当前结算可获得以上奖励，是否继续？'
            if (fresh and changed=='payment') or changed=='timeout_payment' and self.ticks>=30:
                text+='消耗精力'
            if fresh and changed=='unknown':text='是否继续？'
            x=860 if fresh and changed=='button' else 810
            return [(text,640,360),('取消',470,550),('确认',x,550)]

        def floor(v,img):
            return (2,8) if changed=='room' and img[0,0,0]==30 else room

        # Keep all Win32 boundaries inert even if production routing regresses.
        win=Mock()
        win.GetForegroundWindow.return_value=self.OTHER
        win.IsWindow.return_value=True
        win.IsIconic.return_value=False
        win.WindowFromPoint.return_value=self.OTHER
        win.GetClientRect.return_value=(0,0,1280,720)
        win.GetCursorPos.return_value=(26,38)
        win.ClientToScreen.side_effect=lambda h,p:p
        if changed=='partial':
            def switch_after_press(h,msg,*_):
                if msg==wc.WM_LBUTTONDOWN:win.GetForegroundWindow.return_value=self.GAME
            win.PostMessage.side_effect=switch_after_press
        loops=count()
        self.ticks=0
        def stop(delay):
            if changed.startswith('timeout') and delay==.1:
                now[0]+=.1
                self.ticks+=1
                if changed=='timeout_stop' and self.ticks==9:worker.live=False
                if changed=='timeout_replaced' and self.ticks==9:
                    same_game.return_value=(self.GAME,27,400.)
                if self.ticks>40:self.fail('repeated pause without a fresh observation')
                return not worker.live
            if next(loops)>12:self.fail('worker did not finish its guarded gesture')
            return capture.call_count>=(4 if changed.startswith('timeout') else 3) or not worker.live

        with ExitStack() as stack:
            def fake(name,*args,**kwargs):
                return stack.enter_context(patch(name,*args,**kwargs))
            camera=fake('worker.Capture')
            vision=fake('worker.Vision')
            for module in ('worker','actions'):
                fake(module+'.w',win)
                fake(module+'.down',return_value=False)
            fake('actions.is_game',return_value=True)
            same_game=fake('worker.is_game',return_value=(self.GAME,27,300.))
            fake('worker.locate',return_value=self.GAME)
            fake('worker.read_only',return_value=False)
            fake('actions.win32process.GetWindowThreadProcessId',return_value=(17,27))
            fake('actions.win32api.MapVirtualKey',return_value=1)
            cursor=fake('actions.win32api.SetCursorPos')
            physical=fake('actions.send')
            active=fake('actions._attack_app_state',return_value=True)
            action_time=fake('actions.time')
            fake('worker.CLOCK',side_effect=lambda:now[0])
            fake('worker.Guard.observe',return_value=None)
            fake('worker.Hotel',side_effect=controller)
            fake('hotel.room_objective',return_value='doors')
            fake('hotel_sprint.room_id',side_effect=floor)
            fake('hotel.timed_battle',return_value='')
            fake('hotel.door_objective',return_value=True)
            fake('hotel.at_checkout',return_value=False)
            front=fake('worker.perform')
            background=fake('worker.background_input',wraps=actions.background_input)
            stack.enter_context(patch.object(worker.exit,'wait',side_effect=stop))
            capture=camera.return_value.grab
            capture.side_effect=grab
            vision.return_value.words.side_effect=words
            action_time.monotonic.side_effect=count(0,.02)
            worker.loop()
            front.assert_not_called()
            physical.assert_not_called()
            cursor.assert_not_called()
            win.SetForegroundWindow.assert_not_called()
            if not sync:active.assert_not_called()
            self.assertTrue(all(c.args[0]==self.GAME for c in win.PostMessage.call_args_list))
            self.posts=[c.args[1:] for c in win.PostMessage.call_args_list]
            self.inputs=[r for r in worker.journal.snapshot() if r['kind']=='input']
            self.results=[r for r in worker.journal.snapshot() if r['kind']=='hotel_receipt']
            self.dispatches=background.call_args_list
            self.frames=capture.call_count
            self.pauses=[r for r in worker.journal.snapshot() if r['kind']=='retry_pause']
            self.live=worker.live

    def test_window_reused_by_new_process_cannot_take_over_original_stay(self):
        self.run_step('room',changed='timeout_replaced',mode='elite')
        self.assertEqual(self.ticks,30)
        self.assertFalse(self.live)
        self.assertEqual(self.frames,1)
        self.assertFalse(self.posts)
        self.assertFalse(self.inputs)
        self.assertEqual(self.hotel.sprint.phase,'room')

    def test_soft_timeout_keeps_background_stay_and_rechecks_before_one_input(self):
        for mode in ('weekly','elite'):
            with self.subTest(mode=mode):
                self.run_step('room',mode=mode,changed='timeout')
                self.assertTrue(self.live)
                self.assertTrue(self.hotel.sprint.owned)
                self.assertEqual(self.hotel.sprint.phase,'paused')
                self.assertEqual(self.frames,4)
                self.assertEqual(self.ticks,30)
                self.assertEqual([p['seconds'] for p in self.pauses],[3])
                self.assertEqual([m[:2] for m in self.posts],
                                 [(wc.WM_KEYDOWN,wc.VK_ESCAPE),(wc.WM_KEYUP,wc.VK_ESCAPE)])
                self.assertEqual(len(self.inputs),1)
                self.assertTrue(self.inputs[0]['background'])

    def test_user_stop_or_changed_payment_during_pause_cancels_old_gesture(self):
        for case in ('timeout_stop','timeout_payment'):
            with self.subTest(case=case):
                self.run_step('preview',changed=case)
                self.assertEqual(self.ticks,9 if case=='timeout_stop' else 30)
                self.assertEqual(self.live,case!='timeout_stop')
                self.assertFalse(self.inputs)
                self.assertFalse(self.posts)
                self.assertEqual(self.hotel.sprint.phase,'preview')

    def test_each_score_is_emitted_once_without_spend_or_assumed_balance(self):
        for mode in ('weekly','elite'):
            for case,end in [('',200),('no_meter',None),('drop',140)]:
                with self.subTest(mode=mode,case=case):
                    self.run_step('score',mode=mode,changed=case)
                    self.assertFalse(self.inputs)
                    self.assertFalse(self.posts)
                    self.assertEqual(len(self.receipts),1)
                    self.assertEqual(len(self.results),1)
                    r=self.receipts[0]
                    self.assertEqual((r.mode,r.display,r.gained,r.end_energy),(mode,'background',50,end))
                    self.assertEqual(self.results[0]['energy_reserved'],0)
                    self.assertEqual(self.results[0]['end_energy'],end)
                    attempts,recoveries=(1,2) if mode=='elite' else (0,0)
                    self.assertEqual(self.results[0]['unstuck_attempts'],attempts)
                    self.assertEqual(self.results[0]['recoveries'],recoveries)
                    label=f'复位尝试 {attempts} 次 · 卡门恢复 {recoveries} 次（保留/续订）'
                    self.assertEqual(sum(label in text for text in self.messages),1)
                    if case=='drop':
                        self.assertTrue(self.hotel.sprint.halted)
                        self.assertIn('余额下降',self.hotel.sprint.last_message)

    def test_esc_only_after_two_agreeing_frames_and_fresh_same_room(self):
        for mode in ('weekly','elite'):
            with self.subTest(mode=mode):
                self.run_step('room',mode=mode)
                self.assertEqual(self.frames,3)
                self.assertEqual([m[:2] for m in self.posts],
                                 [(wc.WM_KEYDOWN,wc.VK_ESCAPE),(wc.WM_KEYUP,wc.VK_ESCAPE)])
                self.assertEqual(len(self.dispatches),1)
                self.assertTrue(self.dispatches[0].args[3]['sprint_verified'])
                self.assertEqual(self.inputs[0]['label'],PAUSE_SPRINT)
                self.assertEqual(self.inputs[0]['result'],'sent')
                self.assertTrue(self.inputs[0]['background'])
                self.assertEqual(self.hotel.sprint.phase,'paused')
                self.assertFalse(self.hotel.recovery.phase)

    def test_esc_cancelled_on_new_room_or_lost_permission(self):
        for change in ('room','resize','focus','stop','expired'):
            with self.subTest(change=change):
                self.run_step('room',changed=change)
                self.assertFalse(self.posts)
                self.assertFalse(self.inputs)
                self.assertEqual(self.hotel.sprint.phase,'room')

    def test_preexisting_room_is_never_abandoned(self):
        self.run_step('room',owned=False)
        self.assertFalse(self.posts)
        self.assertTrue(self.hotel.sprint.halted)

    def test_free_slot_posts_one_background_click_only_after_color_and_fresh_overlay(self):
        self.run_step('rewards')
        self.assertEqual([m[0] for m in self.posts],
                         [wc.WM_MOUSEMOVE,wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        self.assertTrue(all(m[2]==(335<<16)|392 for m in self.posts))
        self.assertEqual(self.hotel.sprint.awaiting,1)
        self.assertEqual(self.hotel.sprint.phase,'receipt')
        self.assertFalse(self.hotel.sprint.claimed)
        self.assertTrue(self.inputs[0]['background'])
        self.assertEqual(self.hotel.chest.spent,0)

    def test_changed_weekly_overlay_or_missing_receipt_never_clicks_reward_again(self):
        for phase,case in (('rewards','already_claimed'),('rewards','other_dialog'),('receipt','timeout')):
            with self.subTest(phase=phase,case=case):
                self.run_step(phase,changed=case)
                self.assertFalse(self.inputs)
                self.assertFalse(self.posts)
                self.assertFalse(self.hotel.sprint.claimed)
                if phase=='receipt':
                    self.assertEqual(self.ticks,30)
                    self.assertTrue(self.live)
                    self.assertEqual(self.hotel.sprint.awaiting,1)

    def test_message_only_settlement_posts_client_coordinates_once(self):
        self.run_step('preview')
        self.assertEqual(self.frames,3)
        self.assertEqual([m[0] for m in self.posts],
                         [wc.WM_MOUSEMOVE,wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        self.assertTrue(all(m[2]==(550<<16)|810 for m in self.posts))
        self.assertEqual(self.hotel.sprint.phase,'summary')
        self.assertEqual([r['result'] for r in self.inputs],['sent'])

    def test_changed_or_obscured_confirmation_does_not_send_or_advance(self):
        for sync in (False,True):
            for change in ('payment','unknown','button','resize','expired','stop','focus'):
                with self.subTest(sync=sync,change=change):
                    self.run_step('preview',changed=change,sync=sync)
                    self.assertEqual(self.frames,3)
                    self.assertFalse(self.posts)
                    self.assertTrue(all(r['result']=='not_sent' for r in self.inputs))
                    self.assertEqual(self.hotel.sprint.phase,'preview')
                    self.assertFalse(self.hotel.menu_history.recent)

    def test_background_switch_during_press_releases_then_halts_without_retry(self):
        self.run_step('preview',changed='partial')
        self.assertEqual([m[0] for m in self.posts],
                         [wc.WM_MOUSEMOVE,wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        self.assertEqual([r['result'] for r in self.inputs],['unknown'])
        self.assertTrue(self.hotel.sprint.halted)
        self.assertEqual(self.hotel.sprint.phase,'preview')
        self.assertFalse(self.hotel.menu_history.recent)

    def test_missing_recheck_cancels_in_place_without_worker_restart(self):
        for phase,sync in (('room',False),('preview',False),('preview',True)):
            for change in ('stale','missing'):
                with self.subTest(phase=phase,sync=sync,change=change):
                    self.run_step(phase,changed=change,sync=sync)
                    self.assertFalse(self.posts)
                    self.assertEqual(self.hotel.sprint.phase,phase)
