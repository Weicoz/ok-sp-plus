"""Offline weekly sprint. Optional original OCR captures never enter the build."""
import contextlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from hotel_resume import weekly_overlay
from hotel_sprint import Sprint, hall_score, weekly_slots
from tests import test_hotel_sprint as replay
from vision import Vision


def slot(img,index,state):
    x=(392,491,592,691,791,889)[index-1]
    color=(80,185,220) if state else 0
    img[269:281,x+22:x+39]=color
    img[297:375,x-40:x+40]=color
    if state=='green':img[317:352,x-15:x+15]=(22,212,45)


class WeeklyBackground(unittest.TestCase):
    def setUp(self):
        self.r=r=replay.SprintReplay()
        self.addCleanup(r.doCleanups)
        r.setUp()
        r.cfg.update(hotel_free='claim',hotel_runs=2)
        r.balance=240

    def first_gift(self,points=500):
        r=self.r
        r.frame(replay.hall(f'{points}/3000'))
        r.act(r.rows,'click','open')
        slot(r.img,1,'gold')
        r.act(replay.overlay(),'click','gift')
        self.assertEqual(r.s.awaiting,1)

    def test_two_new_stays_then_one_free_reward_and_no_more_input(self):
        r=self.r
        dispatch=[]
        original=r.h.record

        def record(seen,now):
            if r.s.pending:dispatch.append(r.s.pending[0])
            original(seen,now)

        self.enterContext(patch.object(r.h,'record',side_effect=record))
        r.begin()
        for i,score in enumerate(('150/3000','500/3000'),1):
            r.fight()
            r.score=score
            r.frame(replay.hall(score),1.)
            self.assertFalse(r.frame().action)
            receipt=r.s.meter.receipt
            self.assertEqual((r.s.done,receipt.number,receipt.gained),(i,i,50 if i==1 else 350))
            self.assertEqual((receipt.display,receipt.start_energy,receipt.end_energy),('background',240,240))
            self.assertFalse(r.s.owned)
            if i==1:r.book()
        opened=r.frame()
        self.assertEqual(r.s.pending[0],'open')
        self.assertTrue(r.s.still_valid(r,r.img,opened,r.t+.01))
        r.h.record(opened,r.t+.02)
        slot(r.img,1,'gold')
        r.act(replay.overlay(),'click','gift')
        for _ in range(3):self.assertFalse(r.frame(dt=.8).action)
        r.act([('已获得',640,156),('点击空白处继续',640,595)],'click','dismiss')
        slot(r.img,1,'green')
        self.assertFalse(r.frame(replay.overlay(),1.).action)
        self.assertFalse(r.s.claimed)
        self.assertFalse(r.frame().action)
        self.assertEqual(r.s.claimed,{1})
        closed=r.frame()
        self.assertTrue(r.s.still_valid(r,r.img,closed,r.t+.01))
        r.h.record(closed,r.t+.02)
        r.frame(replay.hall(r.score),1.)
        self.assertIn('局数上限',r.frame().label)
        for _ in range(4):self.assertFalse(r.frame().action)
        self.assertTrue(r.s.halted)
        self.assertEqual(dispatch,['pause','quit','confirm','exit']*2+['open','gift','dismiss','close'])
        self.assertEqual((r.h.chest.spent,r.s.done),(0,2))

    def test_issued_gift_needs_consecutive_same_slot_green_after_every_gap(self):
        self.first_gift(1000)
        r=self.r
        for gap in ('gold','other_slot','blank','page','interrupt','no_ocr','missing_frame'):
            with self.subTest(gap=gap):
                slot(r.img,1,'green')
                slot(r.img,2,None)
                self.assertFalse(r.frame(replay.overlay(),.95).action)
                self.assertFalse(r.s.claimed)
                if gap=='interrupt':r.h.interrupt()
                elif gap in ('no_ocr','missing_frame'):
                    r.t+=.2
                    v,img=(None,r.img) if gap=='no_ocr' else (r,None)
                    self.assertFalse(r.s.poll(v,img,None,r.cfg,r.t).action)
                elif gap=='page':
                    self.assertFalse(r.frame(replay.hall('1000/3000')).action)
                else:
                    slot(r.img,1,'gold' if gap=='gold' else None)
                    if gap=='other_slot':slot(r.img,2,'green')
                    self.assertFalse(r.frame().action)
                self.assertIsNone(r.s.probe)
                self.assertEqual(r.s.awaiting,1)
        slot(r.img,1,'green')
        self.assertFalse(r.frame(replay.overlay()).action)
        self.assertFalse(r.s.claimed)
        self.assertFalse(r.frame().action)
        self.assertEqual(r.s.claimed,{1})

    def test_receipt_popup_between_green_frames_restarts_confirmation(self):
        r=self.r
        self.first_gift()
        slot(r.img,1,'green')
        self.assertFalse(r.frame(dt=.95).action)
        r.act([('已获得',640,156),('点击空白处继续',640,595)],'click','dismiss')
        self.assertFalse(r.frame(replay.overlay(),.85).action)
        self.assertFalse(r.s.claimed)
        slot(r.img,1,'gold')
        self.assertFalse(r.frame().action)
        slot(r.img,1,'green')
        self.assertFalse(r.frame().action)
        self.assertEqual(r.s.awaiting,1)
        self.assertFalse(r.frame().action)
        self.assertEqual(r.s.claimed,{1})

    def test_missing_previous_check_invalidates_next_gift_before_dispatch(self):
        r=self.r
        self.first_gift(1000)
        slot(r.img,1,'green')
        slot(r.img,2,'gold')
        r.frame(dt=.95)
        r.frame()
        next_gift=r.frame()
        self.assertEqual(r.s.pending[2],2)
        self.assertTrue(r.s.still_valid(r,r.img,next_gift,r.t+.01))
        slot(r.img,1,None)
        self.assertFalse(r.s.still_valid(r,r.img,next_gift,r.t+.02))
        for _ in range(3):self.assertFalse(r.frame().action)
        slot(r.img,1,'gold')
        self.assertFalse(r.frame().action)
        self.assertTrue(r.s.halted)
        self.assertEqual(r.s.claimed,{1})
        self.assertIsNone(r.s.awaiting)

    def test_last_frame_must_still_show_full_set_of_checks(self):
        r=self.r
        r.frame(replay.hall('1000/3000'))
        r.act(r.rows,'click','open')
        for i in (1,2):slot(r.img,i,'green')
        r.frame(replay.overlay(),1.)
        close=r.frame()
        self.assertEqual(r.s.pending[0],'close')
        slot(r.img,2,'gold')
        self.assertFalse(r.s.still_valid(r,r.img,close,r.t+.01))
        self.assertFalse(r.s.free_checked)
        slot(r.img,2,'green')
        self.assertFalse(r.frame().action)
        self.assertEqual(r.frame().action,'click')
        self.assertEqual(r.s.pending[0],'close')

    def test_startup_overlay_can_close_before_hall_score_is_known(self):
        r=self.r
        r.act(replay.overlay(),'click','close')
        self.assertFalse(r.s.free_checked)
        self.assertIsNone(r.s.before)
        self.assertFalse(r.s.claimed)

    def test_lingering_grid_is_not_a_fresh_startup_overlay(self):
        r=self.r
        r.frame(replay.hall('500/3000'))
        r.act(r.rows,'click','open')
        slot(r.img,1,'green')
        r.act(replay.overlay(),'click','close')
        for dt in (.95,.4,.4):self.assertFalse(r.frame(dt=dt).action)
        slot(r.img,1,'gold')
        for _ in range(6):self.assertFalse(r.frame(dt=.8).action)
        self.assertTrue(r.s.free_checked)
        self.assertFalse(r.s.claimed)
        slot(r.img,1,'green')
        self.assertFalse(r.frame().action)
        retry=r.frame()
        self.assertEqual(r.s.pending[:3],('close',(640,577),None))
        slot(r.img,1,'gold')
        self.assertFalse(r.s.still_valid(r,r.img,retry,r.t+.01))

    def test_week_reset_during_unconfirmed_gift_does_not_commit_or_reissue(self):
        r=self.r
        self.first_gift()
        slot(r.img,1,'green')
        r.frame(dt=1.)
        with patch('hotel_sprint.week_id',return_value=(2055,25)):
            self.assertIn('已刷新',r.frame().label)
            self.assertFalse(r.frame().action)
        self.assertFalse(r.s.claimed)
        self.assertEqual(r.s.awaiting,1)
        self.assertTrue(r.s.halted)

    def test_existing_save_on_tier_never_replaced_by_weekly_start(self):
        r=self.r
        level=replay.TITLE+[(replay.TIER,216,44),(replay.TIER,1023,75),
                            ('难度IV',990,100),('续订客房',1111,650),('终止并结算',865,650)]
        self.assertIn('已有存档',r.frame(level).label)
        self.assertTrue(r.s.halted)
        for _ in range(3):self.assertFalse(r.frame().action)
        self.assertFalse(r.s.owned)
        self.assertFalse(r.h.entry.clicked)


@unittest.skipUnless(os.environ.get('OKSP_WEEKLY_REPLAY_ROOT'),'optional local weekly JPEG archive')
class WeeklyOriginalScreens(unittest.TestCase):
    """Replay archived JPEGs with production OCR. Repeated reads are synthetic time steps."""
    @classmethod
    def setUpClass(cls):
        root=Path(os.environ['OKSP_WEEKLY_REPLAY_ROOT']).resolve()
        scratch=cls.enterClassContext(tempfile.TemporaryDirectory())
        cls.enterClassContext(contextlib.chdir(scratch))
        cls.enterClassContext(patch.dict(os.environ,{'LOCALAPPDATA':scratch}))
        cls.v=Vision()
        archive=root/'build028'/'live-trial12-weekly-001758'

        def image(path):
            img=cv2.imdecode(np.frombuffer(path.read_bytes(),np.uint8),cv2.IMREAD_COLOR)
            if img is None or img.shape!=(720,1280,3):raise ValueError(path.name)
            return img

        cls.hall=image(archive/'latest.jpg')
        cls.grid=image(root/'OK-SP-助手调研'/'dev13-实测'/'weekly-rewards.jpg')
        cls.frames={key:image(archive/f'checked-{key}.jpg') for key in ('pause','quit','confirm','exit','back')}

    def setUp(self):
        self.cfg=dict(hotel=True,hotel_start=True,hotel_route=True,hotel_mode='weekly',
                      hotel_level=replay.TIER,hotel_runs=2,hotel_free='manual',hotel_return=False)
        self.s=Sprint()
        self.t=0.
        self.plans=[]

    def poll(self,img,dt=.4):
        self.t+=dt
        self.s.meter.observe(True,self.t)
        return self.s.poll(self.v,img,None,self.cfg,self.t)

    def dispatched(self,key,img,seen):
        # Replay the state transition only. No Worker, window or input device.
        self.assertEqual(self.s.pending[0],key)
        self.assertTrue(self.s.still_valid(self.v,img,seen,self.t+.01))
        self.plans.append((key,self.s.pending[1]))
        self.s.record(self.t+.02)

    def test_full_hall_manual_never_registers(self):
        self.assertEqual(hall_score(self.v,self.hall),(3000,3000))
        self.assertFalse(self.poll(self.hall).action)
        self.assertIn('功绩已满',self.poll(self.hall).label)
        self.assertTrue(self.s.halted)
        self.assertFalse(self.s.owned)
        self.assertFalse(self.s.need_reset)
        self.assertIsNone(self.s.pending)

    def test_full_hall_with_six_green_checks_opens_and_closes_only(self):
        self.cfg['hotel_free']='claim'
        self.assertEqual(weekly_overlay(self.v,self.grid),(640,577))
        self.assertEqual(weekly_slots(self.grid,3000),([],{1,2,3,4,5,6}))
        self.assertFalse(self.poll(self.hall).action)
        self.assertFalse(self.poll(self.hall).action)
        self.dispatched('open',self.hall,self.poll(self.hall))
        self.assertFalse(self.poll(self.grid,.95).action)
        self.dispatched('close',self.grid,self.poll(self.grid))
        self.assertFalse(self.poll(self.hall,.95).action)
        self.assertIn('功绩已满',self.poll(self.hall).label)
        for _ in range(3):self.assertFalse(self.poll(self.hall).action)
        self.assertEqual(self.plans,[('open',(84,209)),('close',(640,577))])
        self.assertTrue(self.s.halted)
        self.assertFalse(self.s.claimed)
        self.assertIsNone(self.s.awaiting)
        self.assertEqual(self.s.done,0)

    def test_archived_first_room_exit_with_seeded_owned_stay_and_no_gain(self):
        # Registration and combat are not in this capture set. They must be
        # supplied separately and cannot be inferred from the room number.
        self.poll(None)
        self.s.before=(3000,3000)
        self.s.enter('entry',self.t)
        self.s.registered(replay.CONTEXT,self.t+.1)
        self.s.assigned=(1,12)
        self.s.battle('normal',(0,9))
        pause=self.frames['pause']
        self.t+=1.
        self.assertFalse(self.s.before_route(self.v,pause,'doors',self.t).action)
        self.t+=.4
        self.dispatched('pause',pause,self.s.before_route(self.v,pause,'doors',self.t))
        for key in ('quit','confirm','exit','back'):
            frame=self.frames[key]
            self.assertFalse(self.poll(frame,.95).action)
            self.dispatched(key,frame,self.poll(frame))
        self.assertEqual(self.plans,[('pause',(0,0)),('quit',(127,656)),('confirm',(754,508)),
                                     ('exit',(529,658)),('back',(1231,43))])
        for dt in (.95,.4,1.,1.,1.,1.,1.,1.1):
            result=self.poll(self.hall,dt)
            self.assertFalse(result.action)
        self.assertIn('未增长',result.label)
        self.assertEqual(self.s.meter.receipt.gained,0)
        self.assertTrue(self.s.halted)
        self.assertFalse(self.s.need_reset)
        self.assertEqual(self.s.done,0)
