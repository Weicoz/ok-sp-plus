"""Worker must remember a press even when the hold is interrupted."""
import threading
import unittest
from unittest.mock import patch

import numpy as np

from actions import DEFAULTS
from vision import Seen
from worker import FrameLog, Worker


class WorkerPressed(unittest.TestCase):
    def test_resume_is_reported_only_when_attack_actually_restarts(self):
        from tests.test_defense import hud
        for bg in (False,True):
            worker=Worker()
            worker.configure(dict(DEFAULTS,auto_combat=True,assume_combat=True,background=True),True)
            def wait(_):
                clock.return_value=1+capture.call_count*.1
                return capture.call_count>=5
            def update(*args,reaction=False,**kwargs):
                if reaction:
                    worker.attack.held=worker.attack.posted=None
                    return False
                if capture.call_count==1:
                    if bg:worker.attack.posted=(1,2,3)
                    else:worker.attack.held=(1,2)
                return capture.call_count!=3
            with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
                  patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
                  patch('worker.read_only',return_value=False),patch('worker.CLOCK') as clock,
                  patch('worker.perform',return_value=True),patch('worker.background_input',return_value=True),
                  patch.object(worker.attack,'update',side_effect=update),
                  patch.object(worker.attack,'release'),patch.object(worker.exit,'wait',side_effect=wait)):
                win.GetForegroundWindow.return_value=2 if bg else 1
                win.IsWindow.return_value=True
                win.IsIconic.return_value=False
                capture=cam.return_value.grab
                capture.side_effect=[hud(),hud('guard','guard'),hud(),hud(),hud()]
                worker.loop()
            resumed=[r for r in worker.journal.snapshot() if r['kind']=='attack_resumed']
            self.assertEqual([(r['after'],r['background'],r['elapsed_ms']) for r in resumed],[('guard',bg,200)])

    def test_background_continuous_defense_is_bounded_and_traced(self):
        from tests.test_defense import hud
        from replay import to_jsonl
        for move in ('guard','dodge'):
            worker=Worker()
            worker.configure(dict(DEFAULTS,auto_combat=True,assume_combat=True,background=True),True)
            def wait(_):
                if capture.call_count>=14:return True
                clock.return_value=1+capture.call_count*.05
                return False
            def grab(_):
                frame=hud(move,move)
                frame[190:420,400:850]=capture.call_count*10
                clock.return_value+=.008
                return frame
            with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
                  patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
                  patch('worker.read_only',return_value=False),patch('worker.CLOCK') as clock,
                  patch('worker.perform') as front,patch('worker.background_input',return_value=True) as back,
                  patch.object(worker.attack,'update',return_value=False) as attack,
                  patch.object(worker.exit,'wait',side_effect=wait)):
                win.GetForegroundWindow.return_value=2
                win.IsWindow.return_value=True
                win.IsIconic.return_value=False
                capture=cam.return_value.grab
                capture.side_effect=grab
                worker.loop()
            self.assertEqual([c.args[1] for c in back.call_args_list],[move,move])
            self.assertEqual(sum(c.kwargs['reaction'] for c in attack.call_args_list),2)
            front.assert_not_called()
            traces=[r for r in worker.journal.snapshot() if r['kind']=='defense']
            self.assertEqual([r['decision'] for r in traces if r['decision']!='latched'],['first','repeat'])
            self.assertTrue(all(r['capture_ms']==8 and r['candidate']==move for r in traces))
            self.assertIn('processing_ms',to_jsonl(traces))

    def test_door_refresh_ignores_idle_avatar_but_not_changed_objective_or_camera(self):
        import worker
        im=np.zeros((720,1280,3),np.uint8)
        fresh=im.copy()
        fresh[280:340,405:480]=180
        with patch('worker.room',return_value='doors') as room:
            self.assertTrue(worker.same_door_view(im,fresh))
            fresh[198:214,55:150]=100
            self.assertFalse(worker.same_door_view(im,fresh))
            fresh[:]=im
            fresh[80:360,920:1100]=60
            self.assertFalse(worker.same_door_view(im,fresh))
            room.return_value='lobby'
            self.assertFalse(worker.same_door_view(im,im))

    def test_alt_tab_rechecks_unpressed_cue_without_repeating_a_sent_one(self):
        from tests.test_defense import hud
        for hotel in (False,True):
            for pressed in (False,True):
                worker=Worker()
                worker.configure(dict(DEFAULTS,auto_combat=True,assume_combat=True,
                                      hotel=hotel,background=True),True)
                frame=hud('guard','guard')
                def wait(_):
                    if capture.call_count>=3:return True
                    win.GetForegroundWindow.return_value=2 if capture.call_count else 1
                    clock.return_value=1+.4*min(capture.call_count,1)+.04*capture.call_count
                    return False
                def front(h,move,seen,cfg,allowed,layout):
                    cfg['attempt'].pressed=pressed
                    return False
                def observe(self,img,battle,*args):
                    title,point,react=battle
                    return Seen('希尔伯特旅馆 · '+title,react,point)
                with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
                      patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
                      patch('worker.read_only',return_value=False),patch('worker.CLOCK') as clock,
                      patch('worker.Hotel.observe',observe),patch('worker.perform',side_effect=front) as send,
                      patch('worker.background_input',return_value=True) as back,
                      patch.object(worker.attack,'update',return_value=True) as attack,
                      patch.object(worker.exit,'wait',side_effect=wait)):
                    win.IsWindow.return_value=True
                    win.IsIconic.return_value=False
                    capture=cam.return_value.grab
                    capture.return_value=frame
                    worker.loop()
                self.assertEqual([c.args[1] for c in attack.call_args_list],[False,True,True])
                changes=[r for r in worker.journal.snapshot() if r['kind']=='combat_focus']
                self.assertEqual([(r['background'],r['enabled']) for r in changes],[(True,True)])
                send.assert_called_once()
                self.assertEqual(back.call_count,0 if pressed else 1)
                if not pressed:self.assertEqual(back.call_args.args[:2],(1,'guard'))
                win.SetForegroundWindow.assert_not_called()

    def test_background_pauses_before_capture_then_resumes_on_live_opt_in(self):
        worker=Worker()
        cfg=dict(DEFAULTS,auto_combat=True,assume_combat=True,background=False,combat_background=False)
        worker.configure(cfg,True)
        messages=[]
        worker.status.connect(messages.append)
        ticks=iter(range(12))
        def wait(_):
            if next(ticks,12)>=11 or attack.called:return True
            if messages and not worker.cfg['background']:
                cam.return_value.grab.assert_not_called()
                worker.configure(dict(cfg,background=True,combat_background=True),True)
            return False
        with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),
              patch('worker.Guard.observe',return_value=('战斗中',(),'')),
              patch('worker.perform') as front,patch.object(worker.attack,'update',return_value=True) as attack,
              patch.object(worker.exit,'wait',side_effect=wait)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            cam.return_value.grab.return_value=np.zeros((720,1280,3),np.uint8)
            worker.loop()
        self.assertIn('后台运行已关闭',messages[0])
        self.assertIn('长按普攻',messages[-1])
        attack.assert_called_once()
        self.assertEqual(attack.call_args.args[:2],(1,True))
        front.assert_not_called()
        win.SetForegroundWindow.assert_not_called()

    def test_slow_card_ocr_must_recheck_selection_before_dispatch(self):
        from tests.test_hotel_route import draw,put
        from screen import StaleFrame
        worker=Worker()
        worker.configure(dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,
                              hotel_claim=False,assume_combat=True,background=True),True)
        gray=draw('one','two','three')
        frame=np.repeat(gray[:,:,None],3,axis=2)
        put(gray,'ok')
        gray[647:669,1067:1105]=225
        picked=np.repeat(gray[:,:,None],3,axis=2)
        def observe(hotel,*args):
            hotel.stage='cards'
            hotel.route.pending='card_pick'
            clock.return_value+=.45
            return Seen('希尔伯特旅馆 · 按 2 选卡','hotel_card',(1280,444))
        with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.CLOCK',return_value=1.) as clock,
              patch('worker.Guard.observe',return_value=None),patch('worker.Hotel.observe',observe),
              patch('worker.Hotel.record') as record,patch('worker.perform') as front,
              patch('worker.background_input',return_value=True) as back,
              patch.object(worker.exit,'wait',side_effect=lambda _:back.called or capture.call_count>=6)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            capture=cam.return_value.grab
            capture.side_effect=[frame,StaleFrame(),frame,picked,frame,frame]
            worker.loop()
        self.assertEqual(capture.call_count,6)
        record.assert_called_once()
        back.assert_called_once()
        self.assertEqual(back.call_args.args[1],'hotel_card')
        front.assert_not_called()

    def test_hotel_door_timeout_is_logged_and_fresh_frame_walks_in_background(self):
        worker=Worker()
        worker.configure(dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,
                              hotel_claim=False,assume_combat=True,background=True),True)
        messages=[]
        worker.event.connect(messages.append)
        ticks=iter(range(10))
        def observe(hotel,*args):
            hotel.stage='doors'
            hotel.route.floor=9
            if observe.calls<2:clock.return_value+=.45
            observe.calls+=1
            return Seen('希尔伯特旅馆 · 走向补给商店门','walk',(1108,368))
        observe.calls=0
        with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.CLOCK',return_value=1.) as clock,
              patch('worker.Guard.observe',return_value=None),patch('worker.Hotel.observe',observe),
              patch('worker.Hotel.record') as record,patch('worker.perform') as front,
              patch('worker.background_input',return_value=True) as back,
              patch.object(worker.exit,'wait',side_effect=lambda _:back.called or next(ticks,10)>=9)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            cam.return_value.grab.return_value=np.zeros((720,1280,3),np.uint8)
            worker.loop()
        self.assertEqual(observe.calls,3)
        record.assert_called_once()
        back.assert_called_once()
        self.assertEqual(back.call_args.args[1],'walk')
        front.assert_not_called()
        win.SetForegroundWindow.assert_not_called()
        self.assertEqual(sum('未发送移动' in msg for msg in messages),1)
        self.assertIn('后台投递',messages[-1])
        self.assertEqual([r['age_ms'] for r in worker.journal.snapshot()
                          if r['kind']=='hotel_move_skipped'],[450,450])

    def test_slow_entry_confirmation_survives_until_verified_click(self):
        # Exercise the real Entry two-frame latch and still_valid, including
        # a third, low-cost visual check if the OCR recheck is itself slow.
        for changed,focus in ((False,False),(True,False),(False,True)):
            with self.subTest(changed=changed,focus=focus):
                worker=Worker()
                worker.configure(dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,
                                      hotel_claim=False,assume_combat=True,background=True),True)
                image=np.zeros((720,1280,3),np.uint8)
                latest=image.copy()
                if changed:latest[624:656,910:1020]=255
                def candidate(*args):
                    clock.return_value+=1.922 if capture.call_count==1 else 1.047
                    return '续订客房',(960,640)
                def observe(hotel,img,battle,v,cfg,now):
                    return hotel.entry.observe(img,v,now,img[:,:,0],cfg)
                def grab(h):
                    if capture.call_count==4:
                        if focus:win.GetForegroundWindow.return_value=2
                        return latest
                    return image
                with (patch('worker.Capture') as cam,patch('worker.Vision'),
                      patch('worker.w') as win,patch('worker.is_game',return_value=True),
                      patch('worker.locate',return_value=1),patch('worker.read_only',return_value=False),
                      patch('worker.CLOCK',return_value=1.) as clock,patch('worker.Guard.observe',return_value=None),
                      patch('worker.Hotel.observe',observe),patch('hotel.Entry.candidate',side_effect=candidate),
                      patch('worker.perform',return_value=True) as front,patch('worker.background_input') as back,
                      patch.object(worker.exit,'wait',side_effect=lambda _:capture.call_count>=4)):
                    win.GetForegroundWindow.return_value=1
                    win.IsWindow.return_value=True
                    win.IsIconic.return_value=False
                    capture=cam.return_value.grab
                    capture.side_effect=grab
                    worker.loop()
                back.assert_not_called()
                if changed or focus:front.assert_not_called()
                else:
                    front.assert_called_once()
                    self.assertEqual(front.call_args.args[1],'click')
                self.assertEqual(capture.call_count,4)

    def test_slow_hotel_click_whitelist_and_skip_reports(self):
        from hotel import PREFIX
        cases=(('续订客房','',True,1.094,True),('登记入住','',True,.9,True),
               ('续订客房','',True,1.047,True),('续订客房','',True,1.922,True),
               ('续订客房','',True,2.,False),
               ('续订客房','',False,.91,False),('续订客房','',True,3.,False),
               ('确认通关奖励','',True,.55,False),('领取','chest',True,.55,False))
        for word,stage,valid,delay,expected in cases:
            with self.subTest(word=word,valid=valid,delay=delay):
                worker=Worker()
                worker.configure(dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,
                                      hotel_claim=False,assume_combat=True,background=True),True)
                messages=[]
                worker.event.connect(messages.append)
                def observe(hotel,*args):
                    hotel.stage=stage
                    hotel.entry.word=word
                    hotel.entry.target=(word,(960,640))
                    clock.return_value+=delay
                    return Seen(PREFIX+word,'click',(1920,1280))
                with (patch('worker.Capture') as cam,patch('worker.Vision'),
                      patch('worker.w') as win,patch('worker.is_game',return_value=True),
                      patch('worker.locate',return_value=1),patch('worker.read_only',return_value=False),
                      patch('worker.CLOCK',return_value=1.) as clock,patch('worker.Guard.observe',return_value=None),
                      patch('worker.Hotel.observe',autospec=True,side_effect=observe) as seen,
                      patch('hotel.Entry.still_valid',return_value=valid) as check,
                      patch('worker.perform') as front,patch('worker.background_input',return_value=True) as back,
                      patch.object(worker.exit,'wait',side_effect=lambda _:back.called or seen.call_count>=4)):
                    win.GetForegroundWindow.return_value=2
                    win.IsWindow.return_value=True
                    win.IsIconic.return_value=False
                    cam.return_value.grab.return_value=np.zeros((720,1280,3),np.uint8)
                    worker.loop()
                front.assert_not_called()
                self.assertEqual(back.called,expected)
                if expected:
                    self.assertTrue(check.called)
                    self.assertEqual(back.call_args.args[1],'click')
                if not valid:
                    skips=[r for r in worker.journal.snapshot() if r['kind']=='hotel_entry_skipped']
                    self.assertEqual([r['consecutive'] for r in skips],[1,2,3,4])
                    self.assertEqual(sum('连续 3 次未点击' in msg for msg in messages),1)
                if delay>=2 or word not in ('登记入住','续订客房'):check.assert_not_called()

    def test_navigation_recheck_rejects_ocr_at_two_seconds(self):
        from worker import HotelNavigation,NAV_RECHECK_MAX
        image=np.zeros((720,1280,3),np.uint8)
        for delay in (1.922,2.,2.001):
            with self.subTest(delay=delay),patch('worker.CLOCK',side_effect=[0.,delay,delay]):
                result=HotelNavigation.recheck(lambda:image,lambda img:True,NAV_RECHECK_MAX)
                self.assertEqual(result,(delay,'') if delay<2. else (None,'stale_frame'))

    def test_frame_log_requires_opt_in_and_limits_changing_labels(self):
        frames=FrameLog()
        with (patch('worker.detail_log.enabled',return_value=False) as enabled,
              patch('worker.detail_log.log') as log,patch('worker.CLOCK',return_value=1.) as clock):
            frames.record('状态','前台','关闭',.9)
            log.assert_not_called()
            enabled.return_value=True
            for i in range(20):
                frames.record('状态','前台',str(i),.9)
            frames.record('输入','前台','跳过',.9,'skip','sent')
            frames.record('丢弃','前台','跳过',.9,'整帧门')
            self.assertEqual(log.call_count,3)
            self.assertIn('帧龄 100ms',log.call_args.args[0])
            clock.return_value=1.25
            frames.record('状态','前台','更新',1.)
            self.assertEqual(log.call_count,4)

    def test_pressed_false_result_still_records_cooldown(self):
        w=Worker()
        w.configure(dict(DEFAULTS,background=False,auto_combat=False),True)
        sent=threading.Event()
        attempts=[]
        def perform(h,move,seen,cfg,allowed,layout):
            attempts.append(cfg.get('attempt'))
            cfg['attempt'].pressed=True
            sent.set()
            return False
        with (patch('worker.Capture') as cam,patch('worker.Vision') as vis,patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),
              patch('worker.Guard.observe',return_value=None),
              patch('worker.perform',side_effect=perform) as send,
              patch('worker.Gate.record') as record,
              patch.object(w.exit,'wait',side_effect=lambda _:sent.is_set() or cam.return_value.grab.call_count>8)):
            win.GetForegroundWindow.return_value=1
            win.GetCursorInfo.return_value=(1,3,(320,200))
            win.WindowFromPoint.return_value=1
            win.ScreenToClient.return_value=(320,200)
            win.GetClientRect.return_value=(0,0,1280,720)
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            cam.return_value.grab.return_value=np.zeros((720,1280,3),np.uint8)
            vis.return_value.scan.return_value=Seen('测试跳过','skip',(640,360))
            with patch('worker.print') as output:
                w.loop()
            for event in ('状态 ·','丢弃 ·','输入 ·'):
                self.assertNotIn(event,str(output.call_args_list))
        self.assertEqual(send.call_count,1)
        self.assertTrue(attempts and attempts[0] is not None and attempts[0].pressed)
        record.assert_called_once()
        journal=w.journal.snapshot()
        self.assertEqual([r['kind'] for r in journal],['configure','state','input'])
        self.assertEqual(journal[-1]['result'],'unknown')


if __name__=='__main__':
    unittest.main()
