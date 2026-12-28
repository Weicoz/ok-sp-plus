"""Reproduce the 18/24 timeout without a live window or real inputs."""
import unittest
from unittest.mock import Mock,patch
import numpy as np

from actions import DEFAULTS
from hotel import Hotel
from vision import Seen

FIGHT=('战斗中',(),'')
GUARD=('按键提示 · 右键化解',(100,200),'guard')
DODGE=('红光 · 闪避',(100,200),'dodge')


class HotelWave(unittest.TestCase):
    def setUp(self):
        self.h=Hotel()
        self.h.verified_until=10
        self.pic=np.zeros((720,1280,3),np.uint8)
        self.cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,
                      auto_combat=False,guard=True,dodge=True)
        self.kind=self.enterContext(patch('hotel.timed_battle',return_value='normal'))
        self.count=self.enterContext(patch('hotel.read_count',return_value=(18,24)))

    def frame(self,t,battle=FIGHT):
        return self.h.observe(self.pic,battle,None,self.cfg,t)

    def hold_count(self,end):
        for i in range(1,end+1):
            seen=self.frame(i)
            self.assertNotIn(seen.action,('left','right'))
        return seen

    def test_clicks_continue_past_42_seconds_and_defense_still_wins(self):
        last=self.hold_count(45)
        self.assertEqual(last.action,'attack')
        self.assertFalse(self.h.attack_blocked)
        self.h.record(last,45.)
        self.assertFalse(self.frame(45.1).action)
        self.assertEqual(self.frame(45.2).action,'attack')
        for prompt in (GUARD,DODGE):
            self.assertEqual(self.frame(45.3,prompt).action,prompt[2])
        self.assertEqual(self.frame(45.5).action,'attack')
        self.count.return_value=(24,24)
        self.assertFalse(self.frame(46).action)
        self.assertTrue(self.h.attack_blocked)

    def test_short_wave_boss_and_manual_route(self):
        self.count.return_value=(1,3)
        self.assertEqual(self.hold_count(21).action,'attack')
        self.cfg['hotel_route']=False
        self.assertFalse(self.frame(22).action)
        self.assertTrue(self.h.attack_blocked)
        self.cfg['hotel_route']=True
        self.kind.return_value='boss'
        with patch('hotel.boss_health',return_value=42) as hp:
            for i in range(23,75):
                seen=self.frame(i,GUARD if i==72 else FIGHT)
                self.assertNotIn(seen.action,('left','right'))
            self.assertEqual(seen.action,'attack')
            hp.return_value=None
            self.assertFalse(self.frame(75).action)

    def test_strafe_requires_recent_cue_and_is_bounded_per_count(self):
        self.hold_count(18)
        for t,next_cue in ((19,25),(25,31),(31,43),(43,46)):
            self.assertEqual(self.frame(t,DODGE).action,'dodge')
            self.assertNotIn(self.frame(t+.5).action,('left','right'))
            seen=self.frame(t+1)
            if t in (19,31):
                self.assertEqual(seen.action,'left' if t==19 else 'right')
                self.h.record(seen,t+1)
                self.assertEqual(self.h.route.steps,0)
            else:self.assertEqual(seen.action,'attack')
            for i in range(t+2,next_cue):
                self.assertEqual(self.frame(i).action,'attack')
        self.assertEqual(self.h.wave_steps,2)
        self.count.return_value=(19,24)
        self.frame(46)
        self.frame(47)
        self.assertEqual(self.h.wave_steps,0)
        self.assertEqual(self.frame(48,GUARD).action,'guard')
        self.assertEqual(self.frame(49).action,'attack')

    def test_no_strafe_on_bad_counts_or_missing_timer_or_after_interrupt(self):
        self.hold_count(18)
        self.frame(19,GUARD)
        for i,reading in enumerate([None,(17,24),(17,24),(18,24),(24,24)]):
            self.count.return_value=reading
            self.assertNotIn(self.frame(20+i).action,('left','right'))
        self.count.return_value=(18,24)
        self.kind.return_value=''
        self.assertFalse(self.frame(25).action)
        self.kind.return_value='normal'
        self.frame(26)
        self.assertEqual(self.frame(27).action,'attack')
        self.frame(28,GUARD)
        self.h.interrupt()
        self.frame(29)
        self.assertEqual(self.frame(30).action,'attack')

    def test_no_strafe_without_auto_navigation_or_in_single_target_fight(self):
        self.hold_count(18)
        for i,k in enumerate(('hotel_start','hotel_route')):
            self.cfg[k]=False
            self.frame(19+2*i,GUARD)
            self.assertNotIn(self.frame(20+2*i).action,('left','right'))
            self.cfg[k]=True
        self.count.return_value=(0,1)
        for t in range(23,45):
            self.assertNotIn(self.frame(t,GUARD if t==42 else FIGHT).action,('left','right'))

    def test_manual_keys_block_foreground_strafe(self):
        from actions import perform
        with (patch('actions.w') as win,patch('actions.is_game',return_value=True),
              patch('actions.down') as down,patch('actions.send') as send,
              patch('actions.physical_shape',return_value=(720,1280))):
            win.GetForegroundWindow.return_value=1
            win.GetClientRect.return_value=(0,0,1280,720)
            for key in (1,ord('W'),ord('E'),ord('Q'),ord('2')):
                down.side_effect=lambda k:k==key
                self.assertFalse(perform(1,'left',Seen('希尔伯特旅馆 · 向左短移','left'),
                    dict(self.cfg,verified_battle=True),lambda:True,None))
            send.assert_not_called()

    def run_worker(self,bg,auto,frames,actions,age=0.):
        from worker import Worker
        worker=Worker()
        worker.configure(dict(self.cfg,auto_combat=auto,background=True,combat_background=True),True)
        worker.attack=Mock(held=not bg,posted=bg,defend_until=0,locked=None)
        worker.attack.update.return_value=True
        tick=iter(range(len(frames)+1))
        def stop(_):return next(tick,len(frames))>=len(frames)
        now=[100.]
        def observe(*args,**kwargs):
            now[0]+=age
            return next(actions)
        actions=iter(actions)
        with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.perform',return_value=True) as send,
              patch('worker.background_input',return_value=True) as post,patch('worker.Setup'),
              patch('worker.CLOCK',side_effect=lambda:now[0]),patch.object(worker.exit,'wait',side_effect=stop),
              patch('worker.Guard.observe',side_effect=frames),
              patch('worker.Hotel.observe',side_effect=observe),
              patch('worker.Hotel.retry_hold',return_value=True) as retry,
              patch('worker.verified_this_run',return_value=True)):
            win.GetForegroundWindow.return_value=2 if bg else 1
            win.IsIconic.return_value=False
            win.IsWindow.return_value=True
            cam.return_value.grab.return_value=self.pic
            worker.loop()
        (send if bg else post).assert_not_called()
        return worker,(post if bg else send),retry

    def test_worker_dispatches_one_short_move_before_resuming_each_mode(self):
        for bg in (False,True):
            for auto in (False,True):
                with self.subTest(bg=bg,auto=auto):
                    w,send,retry=self.run_worker(bg,auto,[FIGHT,FIGHT],
                        [Seen('希尔伯特旅馆 · 向左短移','left'),Seen('希尔伯特旅馆 · 普攻','attack')])
                    self.assertEqual([c.args[1] for c in send.call_args_list],['left'] if auto else ['left','attack'])
                    self.assertTrue(send.call_args_list[0].args[3]['verified_battle'])
                    if auto:
                        retry.assert_called_once()
                        self.assertEqual(w.attack.update.call_args.kwargs['retry'],bg)
                        self.assertEqual(w.journal.summary()['kinds'].get('hotel_rearm',0),int(not bg))
                    else:
                        retry.assert_not_called()
                        w.attack.update.assert_not_called()

    def test_worker_never_rearms_or_steps_on_defense(self):
        for bg in (False,True):
            _,send,retry=self.run_worker(bg,True,[GUARD,GUARD],
                [Seen('希尔伯特旅馆 · 化解','guard'),Seen('希尔伯特旅馆 · 向右短移','right')])
            retry.assert_not_called()
            self.assertEqual([c.args[1] for c in send.call_args_list],['guard'])

    def test_worker_drops_stale_strafe_and_rearm(self):
        for bg in (False,True):
            w,send,retry=self.run_worker(bg,True,[FIGHT,FIGHT],
                [Seen('希尔伯特旅馆 · 向右短移','right'),Seen('希尔伯特旅馆 · 普攻','attack')],age=.25)
            send.assert_not_called()
            retry.assert_not_called()
            w.attack.update.assert_not_called()
