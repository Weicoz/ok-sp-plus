"""Offline hotel crossing checks. The fixture is synthetic, no captured screens."""
import unittest
from unittest.mock import Mock,patch

import cv2
import numpy as np

from actions import DEFAULTS
from hotel import Hotel
from hotel_resume import DoorRecovery
from hotel_route import Route,white_sill
from tests.test_hotel_route import draw


def portal():
    img=np.zeros((720,1280,3),np.uint8)
    img[150:410,250:390]=(16,42,80)
    img[140:640,570:630]=(12,35,78)
    img[140:640,593:598]=(8,14,23)
    img[530:610,470:570]=210
    return img


def gray(img):
    return cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)


class LastStepTests(unittest.TestCase):
    def test_white_glare_needs_the_jamb_and_both_leaves(self):
        img=portal()
        self.assertAlmostEqual(white_sill(img,gray(img),512),570,delta=1)
        self.assertIsNone(white_sill(img,gray(img),390))
        for area in (np.s_[480:650],np.s_[:,250:390],np.s_[:,570:640]):
            bad=img.copy()
            bad[area]=0
            self.assertIsNone(white_sill(bad,gray(bad),512))
        img[:,593:598]=img[:,585:590]
        self.assertIsNone(white_sill(img,gray(img),512))

    def test_4k_walk_at_deadline_can_complete_once_even_after_two_renewals(self):
        h=Hotel()
        d=h.recovery
        d.used.add(6)
        d.repeated.add(6)
        d.watch(6,True,0,approaching=True)
        d.watch(6,True,18,approaching=True,progress=True)
        d.watch(6,True,20,approaching=True)
        r=h.route
        r.floor,r.focus_kind,r.walks,r.approaching=6,'normal',11,True
        h.stage,h.last_frame='doors',29.
        reader=Mock()
        reader.words.return_value=[]
        cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True)
        img=portal()
        def check(t):
            return h.observe(img,None,reader,cfg,t)
        with (patch('hotel.room',return_value='doors'),patch('hotel.score',return_value=.96),
              patch('hotel_route.floor_number',return_value=6),
              patch('hotel_route.doorway',return_value=('normal',512,63)) as detect):
            self.assertFalse(check(29.1).action)
            approach=check(29.65)
            self.assertEqual(approach.action,'walk')
            h.record(approach,30.41)
            detect.return_value=None
            first=check(30.62)
            self.assertIn('核对穿过白雾门槛',first.label)
            self.assertFalse(first.action)
            # A rejected fresh-frame check must not count as a sent walk.
            self.assertEqual(check(31.16).action,'walk')
            cross=check(31.87)
            self.assertEqual((cross.action,r.pending),('walk','cross'))
            self.assertGreater(31.87,r.cross_until)
            h.record(cross,32.83)
            self.assertFalse(check(33.1).action)
            self.assertEqual(r.cross_steps,1)
            self.assertFalse(d.halted)
            self.assertEqual(d.since,0)
            self.assertIn('已恢复两次',check(34.05).label)
            self.assertTrue(d.halted)

    def test_mist_cannot_choose_a_door_or_restore_an_expired_approach(self):
        img=portal()
        for mode in ('start','expired','other_floor','interrupted','left_doors','other_target','not_near'):
            with self.subTest(mode=mode),patch('hotel_route.doorway') as detect:
                detect.return_value=('hard',800,190) if mode=='other_target' else None
                r=Route()
                r.floor=6
                if mode!='start':
                    r.approaching=True
                    r.near_door=mode!='not_near'
                    r.approach_x=512
                    r.focus_kind='normal'
                    r.walk_at=0. if mode=='expired' else 2.
                if mode=='interrupted':r.interrupt()
                if mode=='left_doors':r.observe(img,gray(img),'',3.)
                with patch('hotel_route.floor_number',return_value=7 if mode=='other_floor' else 6):
                    if mode=='other_target':
                        r.cross_until=3.35
                        self.assertFalse(r.observe(img,gray(img),'doors',2.4).action)
                        detect.return_value=None
                    for t in (3.6,3.9):
                        s=r.observe(img,gray(img),'doors',t)
                        self.assertNotEqual(s.action,'walk')
                        self.assertFalse(r.finishing_crossing(t))

    def test_no_grace_for_search_or_already_pending_pause(self):
        d=DoorRecovery()
        d.watch(6,True,0)
        self.assertIn('找门超时',d.watch(6,True,10,finishing=True).label)
        d=DoorRecovery()
        d.watch(6,True,0,approaching=True)
        self.assertIn('过门超时',d.watch(6,True,20).label)
        self.assertEqual(d.watch(6,True,20.3,finishing=True).action,'menu')
        d=DoorRecovery()
        d.watch(6,True,0,approaching=True)
        self.assertIsNone(d.watch(6,True,20.1,finishing=True))
        self.assertIn('过门超时',d.watch(6,True,24,finishing=True).label)

    def test_small_turn_local_search_must_still_find_fresh_sword(self):
        r=Route()
        img=portal()
        g=draw('floor6')
        with patch('hotel_route.doorway',return_value=('normal',470,62)) as detect:
            for t in (0,.3):turn=r.observe(img,g,'doors',t)
            self.assertEqual(turn.action,'turn_left')
            r.record(turn.action,.4)
            detect.return_value=None
            self.assertFalse(r.observe(img,g,'doors',.7).action)
            self.assertEqual(detect.call_args.kwargs['hint'],('normal',470,62))
            self.assertFalse(r.observe(img,draw('floor7'),'doors',1.).action)
            self.assertIsNone(detect.call_args.kwargs['hint'])
