"""Offline pose tests. No game window, live keyboard or external frames required."""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from hotel_motion import DoorMotion, Feedback
from hotel_optics import _perspective_step
from hotel_route import Route
from hotel_spatial import RoomSpace, detour_path
from tests.test_hotel_spatial import movement, view


class TimedPose(unittest.TestCase):
    context=((2,12),42,(1920,1200))

    def setUp(self):
        self.s=RoomSpace()
        self.s.observe(view(),0.,self.context,Feedback())

    def step(self,fb,now,ms=200,door=1):
        self.s.record(fb.move,now-.25,door)
        self.s.observe(view(int(now*10)%3+1),now,self.context,fb._replace(duration_ms=ms))

    def test_held_duration_scales_only_a_verified_response(self):
        for move,dx in (('right',-40),('left',40)):
            self.setUp()
            self.step(movement(move,dx),1,100)
            self.assertAlmostEqual(self.s.distance,.5)
            self.step(movement(move,dx*2),2,200)
            self.assertAlmostEqual(self.s.distance,1.5)
            self.step(movement(move,still=True),3,420)
            self.assertAlmostEqual(self.s.distance,1.5)
            self.assertTrue(self.s.stationary)
            self.assertAlmostEqual(abs(self.s.contacts[0].x),2.5)

    def test_verified_13h_sightings_and_glide_predict_the_next_door(self):
        # 13h frames 785, 795, 797, 803 and 805. Only numeric observations.
        self.s.remember(1,('normal',862,164))
        self.s.record('right',.221,1)
        self.s.observe(view(1),.67,self.context,
                       movement('right',-92,17)._replace(duration_ms=221,optical='sift'))
        self.s.remember(1,('normal',779,166))
        tail=Feedback(coasting=True,duration_ms=221,optical='sift',flow_dx=-24,
                      flow_spread=2,flow_confidence=.8)
        self.s.observe(view(2),1.,self.context,tail)
        self.s.remember(1,('normal',758,167))
        self.s.record('right',1.146,1)
        self.s.observe(view(3),1.49,self.context,
                       movement('right',-61,11)._replace(duration_ms=146,optical='sift'))
        self.s.remember(1,('normal',705,168))
        self.s.observe(view(4),1.84,self.context,tail._replace(duration_ms=146,flow_dx=-18))
        self.assertAlmostEqual(self.s.project(1)[1],691,delta=5)
        self.assertEqual(self.s.match(('normal',691,169))[0],1)
        self.assertTrue(2.2<self.s.distance<2.5)
        self.assertFalse(self.s.contacts)

    def test_timed_baseline_survives_forward_and_measured_yaw_only(self):
        self.s.remember(7,('normal',640,250))
        for n in (1,2):
            self.step(movement('right',-64),n)
            self.s.remember(7,('normal',640-64*n,250))
        self.assertEqual(self.s.positions[7].views,3)
        self.step(movement('walk',spread=110),3,400)
        self.assertEqual(self.s.project(7)[1],480)
        self.s.remember(7,('normal',480,225))
        self.assertAlmostEqual(self.s.positions[7].y,10.,delta=.1)
        self.step(movement('turn_left',115,yaw=-10),4,0)
        self.assertEqual(self.s.match(('normal',595,225))[0],7)
        self.assertIn(7,self.s.match(('normal',771,225))[1])
        self.step(movement('walk',spread=40),5,0)
        self.assertFalse(self.s.positions)
        self.assertEqual(self.s.distance,0.)

    def test_single_failed_step_never_blocks_a_different_door(self):
        self.step(movement('right',still=True),1)
        self.assertIsNone(self.s.detour(1,2,1,'right'))
        self.step(movement('right',still=True),2)
        for i in range(3,21):
            self.s.observe(view(i),i,self.context,Feedback())
        plan=self.s.detour(20,2,1,'right')
        self.assertEqual(plan.side,'left')
        self.assertNotIn((1,0),plan.path)
        self.step(movement('right',-104),21,400,door=2)
        self.assertFalse(self.s.contacts)
        self.assertIsNone(self.s.detour(21,1,0,'left'))

    def test_new_door_at_old_pixel_does_not_inherit_out_of_view_door(self):
        self.s.remember(1,('normal',640,250))
        for n in (1,2):
            self.step(movement('right',-64),n)
            self.s.remember(1,('normal',640-64*n,250))
        for n in (3,4):
            self.step(movement('turn_right',-235,yaw=20),n,0)
        self.assertIsNone(self.s.project(1))
        self.assertIn(1,self.s.match(('normal',512,250))[1])
        for n in (5,6):
            self.step(movement('turn_left',235,yaw=-20),n,0)
        self.assertEqual(self.s.match(('normal',512,250))[0],1)

    def test_failure_memory_is_local_to_a_continuous_room(self):
        for context in (((3,12),42,(1920,1200)),((2,12),43,(1920,1200)),
                        ((2,12),42,(1280,720)),None,self.context):
            self.setUp()
            for n in (1,2):self.step(movement('left',still=True),n)
            self.assertTrue(self.s.detour(2,2,0,'left'))
            self.s.observe(view(3),4.2 if context==self.context else 3.,context,Feedback())
            self.assertFalse(self.s.contacts)

    def test_malformed_duration_and_unsent_or_conflicting_evidence_never_advance(self):
        for ms,fb in ((9,movement('walk',spread=15)),(1600,movement('walk',spread=15)),
                      (300,Feedback(move='walk')),(150,movement('left',-41)),
                      (150,movement('left',35,yaw=-10)),(150,movement('walk',spread=41,confidence=.2))):
            self.setUp()
            self.step(fb,1,ms)
            self.assertEqual(self.s.distance,0)
        self.s.observe(view(3),1.3,self.context,movement('walk',spread=41)._replace(duration_ms=200))
        self.assertEqual(self.s.distance,0)

    def test_rogue_glide_cannot_accumulate_or_cross_windows(self):
        tail=Feedback(coasting=True,duration_ms=200,optical='lk',flow_dx=-12,flow_confidence=.89)
        for change in ({'duration_ms':210},{'flow_dx':12},{'flow_confidence':.7},
                       {'flow_dx':-89},{'yaw_deg':7},{'move':'right'}):
            self.setUp()
            self.step(movement('right',-50),1)
            self.s.observe(view(3),1.25,self.context,tail._replace(**change))
            self.assertEqual(self.s.distance,0)
        self.setUp()
        self.step(movement('right',-50),2)
        self.s.observe(view(1),2.25,self.context,tail)
        self.assertAlmostEqual(self.s.distance,1.24)
        self.s.observe(view(2),2.35,self.context,tail)
        self.assertEqual(self.s.distance,0.)

    def test_directional_cost_penalises_one_approach_in_eight_neighbour_search(self):
        self.assertEqual(detour_path(0,1,set(),{})[0],(1,0))
        costs={((0,0),(1,0)):5.}
        path=detour_path(0,1,set(),{},edges=costs,destination=(0,9))
        self.assertEqual(path[0],(-1,0))
        self.assertEqual(path[-1],(0,9))


class Optics14(unittest.TestCase):
    def stream(self,duration=160):
        m=DoorMotion()
        def observe(t,shift,x,window=91):
            return m.observe(view(1,shift),t,background=True,room=(1,12,3),kind='normal',
                             point=(x,215),size=(2560,1440),window=window)
        observe(0.,0,640)
        m.record('right',.18,name='normal',duration_ms=duration)
        fb=observe(.38,-40,600)
        self.assertTrue(fb.optical)
        return m,observe,fb

    def test_real_image_flow_recognises_one_slide_without_counting_a_second_input(self):
        m,observe,fb=self.stream()
        self.assertEqual(fb.duration_ms,160)
        residual=observe(.56,-50,590)
        self.assertTrue(residual.coasting)
        self.assertAlmostEqual(residual.flow_dx,-10,delta=1)
        self.assertFalse(residual.move or residual.progress or residual.still)
        self.assertFalse(observe(.76,-60,580).coasting)

    def test_tail_needs_fresh_compatible_marker_and_both_walls(self):
        for args in ((.54,-50,600),(.54,-30,610),(.54,-40,590),(.54,-50,590,98),
                     (1.15,-50,590)):
            m,observe,_=self.stream()
            self.assertFalse(observe(*args).coasting)
        for duration in (0,999,None,float('nan')):
            m,observe,fb=self.stream(duration)
            self.assertEqual(fb.duration_ms,0.)
            self.assertFalse(observe(.55,-50,590).coasting)

    def test_angling_walls_must_agree_on_direction_and_horizon(self):
        p=np.float32([(x,y) for x in (160,320,450,790,960,1120) for y in (55,126,209,328)])
        rate=np.where(p[:,0]<640,.20,.26)[:,None]
        d=(p-(640,295))*rate
        reading=_perspective_step(p,p+d)
        self.assertAlmostEqual(reading.spread,193.2,delta=.1)
        self.assertGreaterEqual(reading.confidence,.8)
        self.assertIsNone(_perspective_step(p,p+(40,0)))
        self.assertIsNone(_perspective_step(p,np.where(p[:,:1]<640,p,p+d)))
        self.assertIsNone(_perspective_step(p,p+d+np.where(p[:,:1]<640,0,55)))

    def test_route_consumes_timing_once_and_drops_on_reframe(self):
        r=Route()
        r.pending='normal'
        r.last=('normal','right',(744,204))
        r.move_ms=190.
        with patch.object(r.motion,'record') as record:
            r.record('right',.5)
            self.assertEqual(record.call_args.kwargs['duration_ms'],190.)
            self.assertEqual(r.move_ms,0.)
            r.pending='reframe_back'
            with patch.object(r.space,'reset') as reset:
                r.record('back',1.)
                reset.assert_called_once()
                self.assertEqual(record.call_args.kwargs['duration_ms'],0.)
