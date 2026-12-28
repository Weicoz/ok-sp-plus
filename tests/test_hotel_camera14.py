"""Background camera feedback and the narrow lintel seen in the 14a replay.

Only generated 1280 x 720 scenes are used. No input is sent to a window.
"""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from hotel_motion import Feedback
from hotel_route import Route, portal_lintel
from tests.test_hotel_nav11 import RoomText
from tests.test_hotel_spatial import view


def frame(n,centre=None,width=209,shift=38):
    image=cv2.cvtColor(view(n,shift),cv2.COLOR_GRAY2BGR)
    if centre is not None:
        x=centre-width//2-1
        color=cv2.cvtColor(np.uint8([[[17,136,195]]]),cv2.COLOR_HSV2BGR)[0,0]
        image[140:151,x:x+width]=color
        bottom=max(450,round(140+width*1.62)-16)
        image[bottom:bottom+32,x+width-65:x+width]=color
    return image


def route():
    r=Route()
    r.background=True
    r.client_size=(2560,1440)
    r.window=54
    return r


def observe(r,t,image):
    reader=RoomText()
    reader.number='2/12'
    return r.observe(image,cv2.cvtColor(image,cv2.COLOR_BGR2GRAY),'doors',t,reader)


class CameraFeedback(unittest.TestCase):
    quiet=Feedback(move='turn_right',confidence=.9,still=True,stale_turn=True,
                   optical='lk',flow_confidence=.93,elapsed_ms=300.)
    sent=('search',0)

    def fresh(self):
        r=route()
        r.floor,r.total=r.confirmed_room=(2,12)
        r.space.stationary=True
        return r

    def learned(self):
        r=self.fresh()
        r.note_camera(1.,self.quiet,self.sent)
        self.assertFalse(r.prefer_strafe(1.))
        r.note_camera(1.8,self.quiet,self.sent)
        self.assertTrue(r.prefer_strafe(1.8))
        return r

    def test_unposted_or_missing_comparison_is_not_a_failed_turn(self):
        for fb,sent in ((self.quiet,None),(Feedback(),self.sent),
                        (self.quiet,('threshold',0)),(self.quiet._replace(invalidated=True),self.sent),
                        (self.quiet._replace(optical=''),self.sent),
                        (self.quiet._replace(flow_confidence=.79),self.sent)):
            with self.subTest(fb=fb,sent=sent):
                r=self.fresh()
                r.note_camera(1.,fb,sent)
                r.note_camera(1.8,fb,sent)
                self.assertFalse(r.prefer_strafe(1.8))

    def test_window_size_and_background_are_mandatory(self):
        for field,value in (('window',None),('window',0),('client_size',None),('background',False)):
            with self.subTest(field=field,value=value):
                r=self.fresh()
                setattr(r,field,value)
                r.note_camera(1.,self.quiet,self.sent)
                r.note_camera(1.8,self.quiet,self.sent)
                self.assertFalse(r.prefer_strafe(1.8))

    def test_two_quiet_turns_must_share_context_door_and_direction(self):
        for change in ('room','window','size','door','direction','gap','invalid','interrupt'):
            with self.subTest(change=change):
                r=self.fresh()
                r.note_camera(1.,self.quiet,self.sent)
                fb,sent,now=self.quiet,self.sent,1.8
                if change=='room':r.floor,r.total=r.confirmed_room=(3,12)
                if change=='window':r.window+=1
                if change=='size':r.client_size=(1920,1080)
                if change=='door':sent=('normal',1)
                if change=='direction':fb=fb._replace(move='turn_left')
                if change=='gap':now=3.01
                if change=='invalid':r.note_camera(1.2,Feedback(invalidated=True),None)
                if change=='interrupt':r.interrupt()
                r.space.stationary=True
                r.note_camera(now,fb,sent)
                self.assertFalse(r.prefer_strafe(now))

    def test_frozen_wgc_does_not_teach_no_response(self):
        r=route()
        image=frame(1)
        with patch('hotel_route.doorway',return_value=None):
            for t in (.1,.3,.7,1.,1.4):
                s=observe(r,t,image)
                if s.action:r.record(s.action,t+.02)
        self.assertEqual(r.searches,2)
        self.assertFalse(r.prefer_strafe(1.4))
        self.assertFalse(r.quiet_turn or r.space.stationary)

    def test_unposted_route_proposals_do_not_teach_no_response(self):
        r=route()
        with patch('hotel_route.doorway',return_value=None):
            for i,t in enumerate((.1,.3,.7,1.,1.4)):
                observe(r,t,frame(i))
        self.assertEqual(r.searches,0)
        self.assertFalse(r.prefer_strafe(1.4))

    def test_ttl_and_renewal_never_copy_a_room_bearing(self):
        r=self.learned()
        self.assertFalse(r.prefer_strafe(1.79))
        renewed=r.renewed()
        self.assertTrue(renewed.prefer_strafe(61.79))
        self.assertFalse(renewed.prefer_strafe(61.8))
        self.assertFalse(renewed.space.bearings or renewed.door_hint or renewed.quiet_turn)
        renewed.client_size=(1280,720)
        self.assertFalse(renewed.prefer_strafe(2.))

    def test_real_yaw_or_calibration_cancels_strafe_preference(self):
        for fb in (Feedback(move='turn_left',yaw_deg=-4.2),
                   Feedback(move='turn_right',calibrated=True),
                   Feedback(move='turn_left',confidence=.89,dx=50)):
            with self.subTest(fb=fb):
                r=self.learned()
                r.note_camera(2.,fb,('normal',2))
                self.assertFalse(r.prefer_strafe(2.))

    def test_visible_door_still_needs_two_observations(self):
        r=self.learned().renewed()
        with patch('hotel_route.doorway',return_value=('normal',492,271)):
            self.assertFalse(observe(r,2.,frame(0)).action)
            self.assertEqual(observe(r,2.2,frame(1)).action,'left')
        self.assertFalse(r.walks or r.door_progress)
        r.window=55
        with patch('hotel_route.doorway',return_value=('normal',492,271)):
            self.assertFalse(observe(r,2.4,frame(2)).action)
            self.assertEqual(observe(r,2.6,frame(3)).action,'turn_left')
        self.assertFalse(r.prefer_strafe(2.6))

    def test_no_marker_does_not_authorize_a_remembered_strafe(self):
        r=self.learned().renewed()
        with patch('hotel_route.doorway',return_value=None):
            self.assertFalse(observe(r,2.,frame(0)).action)
            self.assertEqual(observe(r,2.2,frame(1)).action,'turn_right')


class NarrowLintel(unittest.TestCase):
    def approach(self):
        # Geometry of 14a frames 1893 and 1901. A reached marker at y=61
        # followed an actual posted forward step near the battle doorway.
        r=route()
        with patch('hotel_route.doorway',return_value=('normal',611,123)) as mark:
            self.assertFalse(observe(r,.1,frame(1,shift=0)).action)
            s=observe(r,.3,frame(2,shift=0))
            self.assertEqual(s.action,'walk')
            r.record(s.action,.76)
            mark.return_value=('normal',536,61)
            self.assertFalse(observe(r,1.,frame(3)).action)
        self.assertTrue(r.approaching and r.near_door)
        self.assertFalse(r.walk_still)
        return r

    def test_original_lintel_dimensions_two_fresh_hits_walk_not_strafe(self):
        r=self.approach()
        a,b=frame(4,532),frame(5,532)
        for image in (a,b):
            self.assertEqual(portal_lintel(image,with_width=True),(532,209))
        self.assertFalse(observe(r,1.18,a).action)
        self.assertIsNone(r.pending)
        s=observe(r,1.39,b)
        self.assertEqual((s.action,r.pending),('walk','leaf_walk'))
        self.assertFalse(r.threshold_turns)
        self.assertEqual(r.passage.sent,.76)  # The proposal did not mark a crossing.

    def test_duplicate_buffer_cannot_confirm_lintel(self):
        r=self.approach()
        still=frame(4,532)
        for t in (1.2,1.4,1.6):
            self.assertFalse(observe(r,t,still).action)
            self.assertIsNone(r.pending)
        self.assertEqual(observe(r,1.8,frame(5,532)).action,'walk')

    def test_two_inconsistent_spans_do_not_walk(self):
        for x,width in ((516,209),(532,236)):
            with self.subTest(x=x,width=width):
                r=self.approach()
                self.assertFalse(observe(r,1.2,frame(4,532)).action)
                self.assertFalse(observe(r,1.45,frame(5,x,width)).action)
                self.assertEqual(observe(r,1.7,frame(6,x,width)).action,'walk')

    def test_normal_and_narrow_walk_proposals_cannot_form_one_pair(self):
        for first,second in ((335,209),(209,335)):
            with self.subTest(first=first):
                r=self.approach()
                self.assertFalse(observe(r,1.2,frame(4,532,first)).action)
                self.assertFalse(observe(r,1.45,frame(5,532,second)).action)
                self.assertEqual(observe(r,1.7,frame(6,532,second)).action,'walk')

    def test_weak_or_stale_approach_does_not_relax_alignment(self):
        for field,value in (('walk_at',None),('walk_at',-1.),('walk_still',True),
                            ('door_hint',None),('door_hint',('normal',470,62)),
                            ('door_hint',('normal',529,101)),('door_hint',('hard',528,61)),
                            ('inside_shop',True),('focus_kind','supply')):
            with self.subTest(field=field,value=value):
                r=self.approach()
                setattr(r,field,value)
                self.assertFalse(observe(r,1.2,frame(4,532)).action)
                s=observe(r,1.45,frame(5,532))
                self.assertEqual(s.action,'right')
                self.assertEqual(r.pending,'threshold')

    def test_boundaries_retain_original_alignment_elsewhere(self):
        for x,width,move in ((516,200,'walk'),(542,329,'walk'),
                             (532,199,'right'),(543,209,'right')):
            with self.subTest(x=x,width=width):
                r=self.approach()
                self.assertFalse(observe(r,1.2,frame(4,x,width)).action)
                self.assertEqual(observe(r,1.45,frame(5,x,width)).action,move)

    def test_different_floor_cancels_the_pending_pair(self):
        r=self.approach()
        self.assertFalse(observe(r,1.2,frame(4,532)).action)
        with patch('hotel_route.floor_number',return_value=(2,8)):
            self.assertFalse(observe(r,1.45,frame(5,532)).action)
        self.assertFalse(observe(r,1.7,frame(6,532)).action)
        self.assertIsNone(r.pending)
