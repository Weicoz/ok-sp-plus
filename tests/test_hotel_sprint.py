"""Replay a background hotel through OCR points. No window or input is opened."""
import unittest
from unittest.mock import patch
import numpy as np

from actions import DEFAULTS
from hotel import Hotel
from hotel_setup import TIERS
from vision import Seen
from hotel_sprint import (hall_score,settlement,summary_exit,menu_exit,
                          weekly_slots,PAUSE_SPRINT)

HALL='希尔伯特旅馆'
TIER=TIERS[0]
CONTEXT=(TIER,4)
TITLE=[(HALL,117,43)]
PREVIEW=[('当前结算可获得以上奖励，是否继续？',640,375),('取消',474,548),('确认',810,548)]
END=[('住宿中止',640,41),('难度IV',619,68),('1/12',666,69),('退出',530,659),('重新挑战',760,659)]
BATTLE=('战斗中',(),'')


def hall(score):
    return TITLE+[('每周报酬',84,209),(score,91,228),(TIER,900,568)]


def menu(fraction):
    return [('暂停中',80,46),('进度',53,102),(fraction,61,144),
            (TIER+'难度IV',146,224),('继续',120,530),('保留进度',130,597),('退出战斗',140,658)]


def overlay():
    return [('每周报酬',452,231),('功绩进度',1070,505)]+[(str(i*500),293+i*99,275) for i in range(1,7)]


class SprintReplay(unittest.TestCase):
    def setUp(self):
        self.img=np.zeros((720,1280,3),np.uint8)
        self.img[627:675,628:742]=200
        self.rows=[]
        self.cfg=dict(DEFAULTS,background=True,hotel=True,hotel_mode='weekly',hotel_level=TIER,
                      hotel_start=True,hotel_route=True,hotel_return=False,hotel_claim=True,
                      hotel_budget=240,hotel_double=True,hotel_drops='paid')
        self.h=Hotel()
        self.h.route.background=True
        self.h.route.client_size=(2560,1440)
        self.s=self.h.sprint
        self.t=10.
        self.enterContext(patch('hotel_sprint.monotonic',side_effect=lambda:self.t))
        self.stage=self.enterContext(patch('hotel.room_objective',return_value=''))
        self.timer=self.enterContext(patch('hotel.timed_battle',return_value=''))
        self.enterContext(patch('hotel.read_count',return_value=(0,9)))
        self.enterContext(patch('hotel.door_objective',side_effect=lambda *a:self.stage.return_value=='doors'))

    def words(self,img,x,y,r,b,*a,**kwargs):
        rows=self.rows
        if getattr(self,'balance',None) is not None:
            rows=rows+[(f'{self.balance}/240',1142,42)]
        return [(t,u,v) for t,u,v in rows if x<=u<r and y<=v<b]

    def frame(self,rows=None,dt=.4,battle=None):
        if rows is not None:self.rows=rows
        self.t+=dt
        return self.h.observe(self.img,battle,self,self.cfg,self.t)

    def act(self,rows,action,key=None):
        self.assertFalse(self.frame(rows,.95).action)
        seen=self.frame()
        self.assertEqual(seen.action,action,seen.label)
        if key:
            self.assertEqual(self.s.pending[0],key)
            self.assertTrue(self.s.still_valid(self,self.img,seen,self.t+.01))
        self.h.record(seen,self.t+.02)
        return seen

    def book(self):
        self.assertEqual(self.s.phase,'entry')
        self.assertFalse(self.h.entry.clicked)
        self.assertTrue(self.h.route.background)
        self.assertEqual(self.h.route.client_size,(2560,1440))
        self.assertEqual(self.act(hall(self.score),'click').point,(1800,1136))
        level=TITLE+[(TIER,216,44),(TIER,1023,75),('难度IV',990,100),('登记入住',1122,654)]
        self.assertFalse(self.frame(level,1.3).action)
        seen=self.frame()
        self.assertEqual(seen.action,'click',seen.label)
        self.assertTrue(self.h.entry.still_valid(self.img,self,self.h.settings(self.cfg)))
        self.h.record(seen,self.t+.01)
        self.assertTrue(self.s.owned)
        self.assertEqual(self.s.context,CONTEXT)
        self.assertEqual(self.h.chest.pair,'')
        self.assertFalse(self.h.settings(self.cfg)['hotel_claim'])

    def begin(self):
        self.score='100/3000'
        self.frame(hall(self.score))
        self.frame()
        self.book()

    def fight(self):
        self.stage.return_value='start'
        self.rows=[('1/12',55,112)]
        self.frame(dt=.92)
        self.frame()
        begin=self.frame()
        self.assertEqual(begin.action,'F',begin.label)
        self.h.record(begin,self.t)
        self.timer.return_value='normal'
        self.frame(battle=BATTLE,dt=.65)
        self.frame(battle=BATTLE)
        self.assertTrue(self.s.fought)
        self.timer.return_value=''
        self.stage.return_value='doors'
        self.assertFalse(self.frame(dt=.7).action)
        pause=self.act(self.rows,'menu','pause')
        self.assertEqual(pause.label,PAUSE_SPRINT)
        self.stage.return_value=''
        self.act(menu('1/12'),'click','quit')
        self.act(PREVIEW,'click','confirm')
        self.act(END,'click','exit')
        self.assertEqual(self.s.phase,'score')

    def test_two_confirmed_receipts_and_round_limit(self):
        self.cfg['hotel_runs']=2
        self.begin()
        self.h.recovery.unstuck_sent.add(1)
        for i in (1,2):
            self.fight()
            self.score=f'{100+i*50}/3000'
            self.frame(hall(self.score),1)
            result=self.frame()
            self.assertEqual(self.s.done,i)
            receipt=self.s.meter.receipt
            self.assertEqual((receipt.number,receipt.gained,receipt.display),(i,50,'background'))
            self.assertEqual((receipt.unstuck_attempts,receipt.recoveries),(1 if i==1 else 0,0))
            self.assertEqual(receipt.balance_label,'精力未核实')
            self.assertGreater(receipt.elapsed_ms,receipt.stay_ms)
            self.assertIn('上局 +50',result.label)
            self.assertFalse(self.s.owned)
            self.assertEqual(self.h.chest.spent,0)
            self.assertEqual(self.s.halted,i==2)
            if i==1:
                self.cfg['queue_resume_stay']=True
                self.book()
        self.assertIn('已到局数上限',result.label)

    def test_unexpected_energy_loss_stops_even_after_positive_score(self):
        self.balance=190
        self.begin()
        self.h.recovery.used.add(1)
        self.fight()
        self.balance=130
        self.frame(hall('150/3000'),1)
        result=self.frame()
        self.assertFalse(result.action)
        self.assertIn('余额下降',result.label)
        self.assertTrue(self.s.halted)
        self.assertEqual(self.s.done,0)
        r=self.s.meter.receipt
        self.assertEqual((r.gained,r.status,r.source,r.recoveries),(50,'精力下降','hall',1))
        self.assertEqual(r.unstuck_attempts,0)
        self.assertEqual((r.start_energy,r.end_energy),(190,130))
        self.assertEqual(self.h.chest.spent,0)
        self.assertFalse(self.frame(hall('150/3000'),1).action)
        self.assertIs(self.s.meter.receipt,r)

    def test_switch_window_is_a_separate_result_and_regeneration_is_allowed(self):
        self.balance=0
        self.begin()
        self.fight()
        self.h.route.background=False
        self.balance=1
        self.frame(hall('150/3000'),1)
        self.frame()
        self.assertEqual(self.s.done,1)
        r=self.s.meter.receipt
        self.assertEqual((r.start_energy,r.end_energy,r.display),(0,1,'mixed'))
        self.assertFalse(r.decreased)
        self.assertFalse(self.s.halted)

    def test_unchanged_score_waits_then_stops(self):
        self.begin()
        self.fight()
        for dt in [1,.3]+[1.]*7:
            seen=self.frame(hall('100/3000'),dt)
            self.assertFalse(seen.action)
        self.assertTrue(self.s.halted)
        self.assertIn('未增长',seen.label)
        self.assertEqual(self.s.done,0)
        self.assertEqual(self.s.meter.receipt.status,'未涨分')

    def test_changed_score_or_cap_stops_without_reset(self):
        self.begin()
        self.fight()
        self.frame(hall('150/3500'),1)
        self.assertIn('上限发生变化',self.frame().label)
        self.assertTrue(self.s.halted)

    def test_post_score_must_still_belong_to_original_room_and_stay(self):
        self.begin()
        self.fight()
        self.s.paused_room=(1,8)
        for _ in range(3):
            self.assertFalse(self.frame(hall('150/3000')).action)
        self.assertTrue(self.s.halted)
        self.assertIsNone(self.s.meter.receipt)
        self.assertEqual((self.s.done,self.s.before),(0,(100,3000)))

    def test_conflicting_score_scales_then_delayed_gain_only_record_once(self):
        self.cfg['hotel_runs']=1
        self.begin()
        self.fight()
        read=self.words
        def conflicting(img,x,y,r,b,threshold,scale):
            if x==35 and scale==3:return [('每周报酬',84,209),('100/3000',91,228)]
            return read(img,x,y,r,b,threshold,scale)
        with patch.object(self,'words',side_effect=conflicting):
            for dt in (1.,.4,.4):
                self.assertFalse(self.frame(hall('150/3000'),dt).action)
            self.assertIsNone(self.s.meter.receipt)
            self.assertFalse(self.s.done or self.s.halted)
        for _ in range(3):self.assertFalse(self.frame(hall('100/3000')).action)
        self.assertFalse(self.s.done or self.s.halted)
        for _ in range(3):self.assertFalse(self.frame(hall('150/3000')).action)
        self.assertEqual(self.s.done,1)
        self.assertEqual(self.s.meter.receipt.gained,50)
        self.assertTrue(self.s.halted)

    def test_hall_ignores_malformed_grouping_but_accepts_real_thousands(self):
        for value in ('1,50/3000','15,0/3,000','150/30,00','150/,,3000',',150/3000'):
            self.rows=hall(value)
            with self.subTest(value=value):
                self.assertIsNone(hall_score(self,self.img))
        for value in ('1,050/3,000','１，０５０／３，０００','1050/3000'):
            self.rows=hall(value)
            self.assertEqual(hall_score(self,self.img),(1050,3000))

    def test_save_under_hall_score_blocks_receipt_or_new_stay(self):
        self.begin()
        self.fight()
        mixed=hall('150/3000')+[('续订',1100,650),('客房',1130,650)]
        for _ in range(3):self.assertFalse(self.frame(mixed,1.).action)
        self.assertTrue(self.s.halted)
        self.assertIsNone(self.s.meter.receipt)
        self.assertEqual(self.s.done,0)
        self.assertFalse(self.s.need_reset)

    def test_late_saved_room_vetoes_full_hall_action(self):
        self.cfg['hotel_return']=True
        self.frame(hall('3000/3000'))
        self.frame()
        seen=self.frame()
        self.assertEqual(self.s.pending[0],'world')
        self.rows+= [('终止并',885,647),('结算',927,648)]
        self.assertFalse(self.s.still_valid(self,self.img,seen,self.t+.01))

    def test_split_save_button_cannot_hide_behind_a_registration_label(self):
        level=TITLE+[(TIER,216,44),(TIER,1023,75),('难度IV',990,100),('登记入住',1122,654)]
        for old in ([('续订',1100,650),('客房',1130,650)],
                    [('终止并',1090,647),('结算',1145,648)]):
            with self.subTest(old=old):
                self.h=Hotel()
                self.s=self.h.sprint
                self.frame(hall('100/3000'))
                self.frame()
                self.frame(level)
                self.assertEqual(self.frame().action,'click')
                self.rows=level+old
                self.assertFalse(self.h.entry.still_valid(self.img,self,self.cfg))
                self.assertFalse(self.s.owned or self.h.entry.clicked)
                self.h=Hotel()
                self.assertFalse(self.frame(level+old).action)
                self.assertFalse(self.frame().action)
                self.assertTrue(self.h.sprint.halted)

    def test_no_entry_when_full_or_progress_unstable(self):
        self.frame(hall('2000/3000'))
        self.frame(hall('3000/3000'))
        self.assertIsNone(self.s.before)
        self.assertFalse(self.frame().action)
        self.assertTrue(self.s.halted)
        self.assertEqual(self.s.done,0)

    def test_hall_must_still_match_while_selecting_the_tier(self):
        for changed in (hall('3000/3000'),hall('100/3500'),hall('150/3000'),
                        hall('100/3000')+[('续订',1100,650),('客房',1130,650)]):
            with self.subTest(changed=changed):
                self.h=Hotel()
                self.s=self.h.sprint
                for _ in range(3):self.assertFalse(self.frame(hall('100/3000')).action)
                self.assertEqual(self.s.phase,'entry')
                self.assertIsNotNone(self.h.entry.target)
                self.assertFalse(self.frame(changed).action)
                self.assertTrue(self.s.halted)
                self.assertIsNone(self.h.entry.target)
                self.assertFalse(self.s.owned or self.s.done)
                self.assertEqual(self.s.before,(100,3000))

    def test_unreadable_hall_breaks_tier_agreement_until_two_fresh_reads(self):
        for _ in range(3):self.assertFalse(self.frame(hall('100/3000')).action)
        for _ in range(2):
            self.assertFalse(self.frame(hall('???')).action)
            self.assertIsNone(self.h.entry.target)
        self.assertFalse(self.frame(hall('100/3000'),.8).action)
        self.assertEqual(self.frame().action,'click')
        self.assertEqual(self.h.entry.word,TIER)

    def test_delayed_tier_click_cannot_reuse_changed_or_unreadable_score(self):
        for changed in (hall('3000/3000'),hall('150/3000'),hall('?'),
                        hall('100/3000')+[('终止并',885,647),('结算',927,648)]):
            with self.subTest(changed=changed):
                self.h=Hotel()
                self.s=self.h.sprint
                for _ in range(4):seen=self.frame(hall('100/3000'))
                self.assertEqual(seen.action,'click')
                self.assertTrue(self.h.entry.still_valid(self.img,self,self.cfg))
                self.rows=changed
                self.assertFalse(self.h.entry.still_valid(self.img,self,self.cfg))
                self.assertFalse(self.s.owned or self.s.done)

    def test_registration_rechecks_week_and_absolute_limit_after_ocr(self):
        from hotel_sprint import MAX_SECONDS
        for change in ('week','time'):
            with self.subTest(change=change):
                self.h=Hotel()
                self.s=self.h.sprint
                self.frame(hall('100/3000'))
                self.frame()
                level=TITLE+[(TIER,216,44),(TIER,1023,75),('难度IV',990,100),('登记入住',1122,654)]
                self.frame(level)
                self.assertEqual(self.frame().action,'click')
                self.assertEqual(self.h.entry.word,'登记入住')
                real=self.h.entry.candidate
                old_week=self.s.week
                def rollover(*args):
                    result=real(*args)
                    if change=='week':self.s.week=(2055,25)
                    else:self.t=self.s.start+MAX_SECONDS
                    return result
                with patch.object(self.h.entry,'candidate',side_effect=rollover):
                    self.assertFalse(self.h.entry.still_valid(self.img,self,self.cfg))
                self.assertFalse(self.s.owned or self.h.entry.clicked)
                self.s.week=old_week

    def test_global_limit_and_week_boundary_cancel_delayed_final_sprint_action(self):
        from hotel_sprint import MAX_SECONDS
        for free in ('manual','claim'):
            with self.subTest(free=free):
                self.h=Hotel()
                self.s=self.h.sprint
                self.cfg.update(hotel_free=free,hotel_return=True)
                self.frame(hall('3000/3000'))
                limit=self.s.start+MAX_SECONDS
                self.t=limit-1.3
                self.s.enter('score',self.t)
                for _ in range(3):seen=self.frame()
                self.assertEqual(self.s.pending[0],'world' if free=='manual' else 'open')
                self.assertTrue(self.s.still_valid(self,self.img,seen,self.t))
                with patch('hotel_sprint.week_id',side_effect=[self.s.week,(2055,25)]):
                    self.assertFalse(self.s.still_valid(self,self.img,seen,self.t))
                self.assertFalse(self.s.still_valid(self,self.img,seen,limit))
                self.assertLessEqual(self.s.deadline,limit)
                self.assertIn('3 小时',self.frame(dt=limit-self.t).label)

    def test_return_to_world_requires_consecutive_proof(self):
        self.cfg['hotel_return']=True
        self.frame(hall('3000/3000'))
        self.act(self.rows,'click','world')
        with patch('daily_vision.navigation',side_effect=['world','','world','world']):
            for i in range(3):
                self.assertFalse(self.frame([],1).action)
                self.assertFalse(self.s.halted)
            self.assertIn('已退房并返回大世界',self.frame().label)
        self.assertTrue(self.s.halted)

    def test_score_must_be_next_to_weekly_label_and_uncovered(self):
        for row in [TITLE+[('150/3000',90,228)],hall('3500/3000'),hall('O/3000'),
                    hall('0/3000')+overlay(),hall('50/3000')+[('40/500',110,228)]]:
            self.rows=row
            self.assertIsNone(hall_score(self,self.img))
        self.rows=hall('0/3,000')
        self.assertEqual(hall_score(self,self.img),(0,3000))

    def test_existing_save_is_never_resumed(self):
        self.frame(hall('500/3000'))
        self.frame()
        self.frame([('续订客房',1111,650)])
        reason=self.frame(dt=.8)
        self.assertFalse(reason.action)
        self.assertTrue(self.h.entry.halted)
        self.assertFalse(self.s.owned)

    def test_queue_checkpoint_blocks_first_registration(self):
        self.cfg['queue_resume_stay']=True
        self.assertIn('入住记录',self.frame(hall('0/3000')).label)
        self.assertTrue(self.s.halted)

    def test_no_takeover_on_window_replacement_or_week_reset(self):
        self.begin()
        new=Hotel(self.h.chest,self.h.checkout)
        self.assertTrue(new.sprint.halted)
        self.assertIn('重建',new.observe(self.img,None,self,self.cfg,self.t+1).label)

    def owned_room(self):
        self.h=Hotel()
        self.h.route.background=True
        self.h.route.client_size=(2560,1440)
        self.s=self.h.sprint
        self.stage.return_value=''
        self.begin()
        self.stage.return_value='start'
        self.rows=[('1/12',55,112)]
        self.frame(dt=.92)
        self.frame()
        begin=self.frame()
        self.assertEqual(begin.action,'F')
        self.h.record(begin,self.t)
        self.timer.return_value='normal'
        self.frame(battle=BATTLE,dt=.65)
        self.frame(battle=BATTLE)
        self.timer.return_value=''
        self.stage.return_value=''
        self.assertTrue(self.s.fought and self.s.registration)

    def assert_stay_revoked(self):
        self.assertTrue(self.s.halted)
        self.assertFalse(self.s.owned or self.s.registration or self.s.pending or self.s.retry_kind)
        self.assertFalse(self.s.owns_exit())
        self.h.resume_stage('sprint_timeout',self.t+.1)
        self.assertTrue(self.s.halted)
        for rows,stage in (([('1/12',55,112)],'doors'),(menu('1/12'),''),(PREVIEW,'')):
            self.stage.return_value=stage
            for _ in range(3):self.assertFalse(self.frame(rows).action)
        self.assertFalse(self.s.done or self.s.meter.receipt)

    def test_rebuild_cannot_revive_a_retryable_stay_even_in_the_same_room(self):
        for reason in ('sprint_timeout','menu'):
            with self.subTest(reason=reason):
                self.owned_room()
                if reason=='sprint_timeout':stopped=self.frame(dt=1202.)
                else:stopped=self.s.stop('菜单暂停',retry_kind='menu')
                self.assertEqual(self.h.retry_reason(stopped,self.t),reason)
                self.h=Hotel(self.h.chest,self.h.checkout)
                self.s=self.h.sprint
                self.assertIn('重建',self.frame().label)
                self.assertFalse(self.h.retry_reason(stopped,self.t))
                self.assert_stay_revoked()

    def test_contradictory_stay_screen_prevents_checkout_of_an_identical_room(self):
        saved_level=TITLE+[(TIER,216,44),(TIER,1023,75),('难度IV',990,100),
                           ('续订客房',1122,654),('终止并结算',835,651)]
        for rows in (saved_level,hall('100/3000')):
            for interrupted in (False,True):
                with self.subTest(rows=rows,interrupted=interrupted):
                    self.owned_room()
                    if interrupted:self.h.interrupt()
                    self.assertFalse(self.frame(rows,1.2).action)
                    self.assert_stay_revoked()

    def test_late_conflict_revokes_pause_and_quit_before_dispatch(self):
        for phase in ('room','paused','preview'):
            with self.subTest(phase=phase):
                self.owned_room()
                self.stage.return_value='doors'
                self.frame(dt=1.2)
                seen=self.frame()
                self.assertEqual(seen.action,'menu')
                if phase!='room':
                    self.h.record(seen,self.t+.01)
                    self.stage.return_value=''
                    self.frame(menu('1/12'),.9)
                    seen=self.frame()
                    self.assertEqual(self.s.pending[0],'quit')
                if phase=='preview':
                    self.h.record(seen,self.t+.01)
                    self.frame(PREVIEW,.9)
                    seen=self.frame()
                    self.assertEqual(self.s.pending[0],'confirm')
                self.rows=self.rows+[('续订客房',1122,654)]
                self.assertFalse(self.s.still_valid(self,self.img,seen,self.t+.01))
                self.assert_stay_revoked()

    def test_saved_screen_during_transition_or_timeout_is_not_ignored(self):
        for when in ('loading','room_timeout','paused','preview'):
            with self.subTest(when=when):
                self.owned_room()
                if when=='loading':self.s.until=self.t+.6
                if when=='room_timeout':self.s.deadline=self.t+.05
                if when in ('paused','preview'):
                    self.stage.return_value='doors'
                    self.frame(dt=1.2)
                    self.h.record(self.frame(),self.t+.01)
                    self.stage.return_value=''
                    if when=='preview':self.act(menu('1/12'),'click','quit')
                self.assertFalse(self.frame([('续订客房',1122,654)],.1).action)
                self.assert_stay_revoked()

    def test_capture_gap_alone_keeps_ownership_but_not_the_old_pause(self):
        self.owned_room()
        self.stage.return_value='doors'
        self.frame(dt=1.2)
        seen=self.frame()
        self.assertEqual(seen.action,'menu')
        original=self.s.registration
        self.h.interrupt()
        self.assertFalse(self.s.still_valid(self,self.img,seen,self.t+.01))
        self.assertFalse(self.frame(dt=1.4).action)
        fresh=self.frame()
        self.assertEqual(fresh.action,'menu')
        self.assertTrue(self.s.still_valid(self,self.img,fresh,self.t+.01))
        self.assertEqual(self.s.registration,original)

    def test_own_save_and_renew_may_pass_through_the_verified_hall(self):
        self.owned_room()
        r=self.h.recovery
        r.floor,r.total_rooms,r.context=1,12,CONTEXT
        r.used.add(1)
        r.last=('save',(130,597))
        r.record(self.t)
        self.h.interrupt()
        self.assertFalse(self.frame(hall('100/3000'),1.4).action)
        seen=self.frame()
        self.assertEqual((seen.action,r.last[0]),('click','tier'))
        self.h.record(seen,self.t+.01)
        level=TITLE+[(TIER,216,44),(TIER,1023,75),('难度IV',990,100),('续订客房',1122,654)]
        self.assertFalse(self.frame(level,1.4).action)
        seen=self.frame()
        self.assertEqual((seen.action,r.last[0]),('click','renew'))
        self.assertTrue(self.s.owned)
        self.assertFalse(self.s.halted)

    def test_week_reset_and_interrupted_pause(self):
        self.begin()
        self.s.assigned=(1,8)
        self.s.fought=True
        self.stage.return_value='doors'
        self.frame([('1/8',55,112)],1.)
        pause=self.frame()
        self.assertEqual(pause.action,'menu')
        self.h.interrupt()
        self.assertFalse(self.s.still_valid(self,self.img,pause,self.t))
        with patch('hotel_sprint.week_id',return_value=(2055,25)):
            self.assertIn('已刷新',self.frame().label)
            self.assertTrue(self.s.halted)

    def test_early_exit_requires_own_fight(self):
        self.begin()
        self.stage.return_value='doors'
        self.assertFalse(self.frame([('1/8',55,112)],1.).action)
        self.assertTrue(self.s.halted)

    def test_direct_elite_battle_needs_verified_crossing_and_reward(self):
        self.cfg['hotel_mode']='elite'
        self.begin()
        self.s.crossed((4,12),'hard')
        self.s.battle('normal',(0,1))
        self.stage.return_value='doors'
        with patch('hotel_sprint.optional_reward',return_value=True):
            self.act([('5/12',55,112)],'menu','pause')

    def test_walk_into_elite_without_threshold_needs_real_fight_and_reward(self):
        self.cfg['hotel_mode']='elite'
        self.begin()
        r=self.h.route
        r.confirmed_room=(4,12)
        r.scene=np.zeros((32,96),np.uint8)
        r.markers={1:(('hard',625,210),())}
        r.door_id=1
        r.focus_kind=r.pending='hard'
        r.last=('hard','walk',(625,210))
        self.h.record(Seen('走向困难战斗门','walk',(1250,420)),self.t)
        self.assertFalse(self.s.crossed_elite)
        self.assertIsNotNone(r.passage)
        self.h.verified_until=self.t+10
        self.timer.return_value='normal'
        with patch('hotel.read_count',return_value=(0,1)):
            self.frame(battle=BATTLE,dt=1)
            self.assertTrue(self.s.crossed_elite)
            self.assertFalse(self.s.fought)
            self.frame(battle=BATTLE,dt=.5)
        self.assertTrue(self.s.fought)
        self.assertEqual(self.s.assigned,(5,12))
        self.stage.return_value='doors'
        self.timer.return_value=''
        with patch('hotel_sprint.optional_reward',return_value=False),patch('hotel_sprint.marker',return_value=None):
            seen=self.frame([('5/12',55,112)],dt=1.15)
            self.assertFalse(seen.action)
            self.assertTrue(self.s.halted,seen.label)
            self.assertIn('凭据',seen.label)

    def test_old_hard_walk_cannot_arm_next_combat(self):
        self.cfg['hotel_mode']='elite'
        self.begin()
        from hotel_route import Passage
        r=self.h.route
        r.confirmed_room=(4,12)
        r.passage=Passage((4,12),self.t-61,('hard',624,232),self.img,False)
        self.h.verified_until=self.t+10
        self.timer.return_value='normal'
        with patch('hotel.read_count',return_value=(0,1)):
            self.frame(battle=BATTLE,dt=1.)
            self.frame(battle=BATTLE,dt=.5)
        self.assertFalse(self.s.crossed_elite)
        self.assertIsNone(r.passage)
        self.assertFalse(self.s.fought)

    def test_leaf_crossing_only_arms_direct_battle_from_fourth_elite_door(self):
        self.cfg['hotel_mode']='elite'
        self.begin()
        for floor,kind,step,expected in [
            ((3,12),'hard','leaf_walk',False),((4,12),'normal','leaf_walk',False),
            ((4,12),'hard','leaf_walk',True),((4,12),'hard','leaf_diagonal',True)]:
            route=self.h.route
            route.confirmed_room,route.focus_kind,route.pending=floor,kind,step
            self.h.record(Seen('门槛','walk',(1000,160)),self.t)
            self.assertEqual(self.s.crossed_elite,expected)
            self.assertFalse(self.s.fought)

    def test_elite_does_not_checkout_at_four_or_on_eight_room_route(self):
        self.cfg['hotel_mode']='elite'
        self.begin()
        self.rows=[('4/12',55,112)]
        self.assertIsNone(self.s.before_route(self,self.img,'doors',self.t))
        self.rows=[('1/8',55,112)]
        self.assertIn('12 间',self.s.before_route(self,self.img,'start',self.t).label)
        self.assertTrue(self.s.halted)

    def test_pause_uses_correct_rank_and_denominator(self):
        self.rows=menu('1/8')
        self.assertEqual(menu_exit(self,self.img,(1,8),CONTEXT),(140,658))
        self.assertIsNone(menu_exit(self,self.img,(1,12),CONTEXT))
        self.assertIsNone(menu_exit(self,self.img,(1,8),(TIER,2)))
        self.rows[3]=(TIER+'难度',146,224)
        self.assertIsNone(menu_exit(self,self.img,(1,8),CONTEXT))

    def test_generic_payment_or_covered_summary_cannot_confirm(self):
        for denied in ('消耗体力','放弃','覆盖','兑换','购买','终止并结算'):
            self.rows=PREVIEW+[(denied,581,490)]
            self.assertIsNone(settlement(self,self.img))
        self.rows=PREVIEW[1:]
        self.assertIsNone(settlement(self,self.img))
        for text in ('当前结算无法获得以上奖励，是否继续？','当前结算不可获得以上奖励，是否继续？',
                     '当前结算可获得以上奖励，是否继续？需支付费用'):
            self.rows=[(text,640,375),*PREVIEW[1:]]
            self.assertIsNone(settlement(self,self.img))
        self.rows=[('当前进度可获得以上奖励，是否结算？',640,375),('取消',460,656),('退出',864,656)]
        self.assertEqual(settlement(self,self.img),(864,656))
        self.rows=END+[('提示',350,195)]
        self.assertIsNone(summary_exit(self,self.img))
        self.rows=END[1:]+[('战斗失败',640,41)]
        self.assertIsNone(summary_exit(self,self.img))

    def test_reward_slot_must_turn_green_before_another_click(self):
        self.cfg['hotel_free']='claim'
        self.frame(hall('500/3000'))
        self.act(self.rows,'click','open')
        self.img[269:281,414:431]=[80,185,220]
        self.img[297:375,352:432]=[80,185,220]
        self.assertEqual(weekly_slots(self.img,500)[0],[(1,(392,335))])
        self.act(overlay(),'click','gift')
        for _ in range(4):self.assertFalse(self.frame(dt=1.).action)
        self.assertFalse(self.s.claimed)
        self.img[317:352,375:409]=[22,212,45]
        self.frame()
        self.assertFalse(self.frame().action)
        self.assertEqual(self.s.claimed,{1})
        self.assertEqual(self.frame().action,'click')
        self.assertEqual(self.s.pending[0],'close')

    def test_six_receipts_are_progress_and_do_not_trigger_a_menu_loop(self):
        self.cfg['hotel_free']='claim'
        self.frame(hall('3000/3000'))
        self.act(self.rows,'click','open')
        slots=(392,491,592,691,791,889)
        for x in slots:
            self.img[269:281,x+22:x+39]=[80,185,220]
            self.img[297:375,x-40:x+40]=[80,185,220]
        for i,x in enumerate(slots,1):
            if i==1:self.act(overlay(),'click','gift')
            else:
                seen=self.frame()
                self.assertEqual(self.s.pending[0],'gift')
                self.assertEqual(seen.point,(2*x,670))
                self.h.record(seen,self.t)
            self.act([('已获得',640,156),('点击空白处继续',640,595)],'click','dismiss')
            self.img[317:352,x-15:x+15]=[22,212,45]
            self.frame(overlay(),1)
            self.assertFalse(self.frame().action)
            self.assertEqual(self.s.claimed,set(range(1,i+1)))
        close=self.frame()
        self.assertEqual(self.s.pending[0],'close')
        self.h.record(close,self.t)
        self.frame(hall('3000/3000'),1)
        self.assertIn('功绩已满',self.frame().label)
        self.assertTrue(self.s.halted)
