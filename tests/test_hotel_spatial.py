"""Offline background movement. Synthetic client frames and no real key events."""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from hotel_motion import Feedback
from hotel_route import Route
from hotel_spatial import RoomSpace, detour_path
from tests.test_hotel_nav11 import RoomText
from ui_guard import hotel_observation


def view(n=0, shift=0):
    rng=np.random.default_rng(13)
    image=cv2.resize(rng.integers(15,206,(180,320),dtype=np.uint8),(1280,720))
    image[320:410,590:688]=50+30*(n%5)
    return np.roll(image,shift,axis=1)


def movement(move,dx=0,spread=0,*,still=False,yaw=None,confidence=.89):
    return Feedback(move=move,confidence=.92,dx=dx,spread=spread,still=still,
                    stale_walk=still and move=='walk',stale_side=still and move in ('left','right'),
                    optical='sift' if yaw is not None else 'lk',flow_confidence=confidence,
                    flow_dx=dx,flow_spread=spread,yaw_deg=yaw,elapsed_ms=370.)


class LocalRoom(unittest.TestCase):
    def setUp(self):
        self.s=RoomSpace()
        self.ctx=((2,12),42,(1920,1200))
        self.s.observe(view(),0.,self.ctx,Feedback())
        self.s.remember(1,('normal',640,235))

    def step(self,fb,t=1,*,uid=1,frame=None):
        self.s.record(fb.move,t-.75,uid)
        self.s.observe(view(t) if frame is None else frame,t,self.ctx,fb)

    def test_four_background_sightings_predict_the_last_without_seeing_it(self):
        # Numeric observations from the real 2/12 normal-door strafe, not game images.
        self.s.remember(1,('normal',886,224))
        for t,x,y,dx in ((1,827,224,-66.1),(2,757,225,-82.0)):
            self.step(movement('right',dx),t)
            self.s.remember(1,('normal',x,y))
        self.assertAlmostEqual(self.s.positions[1].y,9.88,places=1)
        self.step(movement('right',-73.8),3)
        kind,x,y=self.s.project(1)
        self.assertEqual(kind,'normal')
        self.assertLessEqual(abs(x-699),6)
        self.assertLessEqual(abs(y-226),2)
        self.assertEqual(self.s.match(('normal',699,226))[0],1)
        self.assertIsNone(self.s.match(('hard',699,226))[0])
        self.assertIn(1,self.s.match(('normal',843,226))[1])
        self.assertEqual(self.s.distance,3.)
        self.s.remember(1,('normal',699,226))
        self.step(movement('right',still=True),4)
        self.s.remember(1,('normal',699,226))
        plan=self.s.detour(4.,1,0,'right')
        self.assertEqual(plan.path[-1],(3,10))
        self.assertEqual(plan.side,'left')
        self.step(movement('walk',spread=22),5)
        self.assertFalse(self.s.positions)
        self.assertIsNone(self.s.project(1))

    def test_bad_parallax_and_mixed_rows_cannot_locate_a_door(self):
        for values in ([(640,230),(641,230)],[(661,235),(740,235)],[(575,235),(510,152)]):
            self.setUp()
            for t,(x,y) in enumerate(values,1):
                self.step(movement('right',-65),t)
                self.s.remember(1,('normal',x,y))
                self.s.remember(1,('normal',x,y))
            self.assertFalse(self.s.positions)

    def test_only_fresh_triangulation_survives_a_verified_yaw(self):
        for t,x in ((1,576),(2,512)):
            self.step(movement('right',-63),t)
            self.s.remember(1,('normal',x,235))
        self.step(movement('turn_left',115,yaw=-10),3)
        self.assertAlmostEqual(self.s.project(1)[1],625,delta=2)
        self.assertEqual(self.s.match(('normal',625,235))[0],1)
        self.s.observe(view(4),4.,((3,12),42,(1920,1200)),Feedback())
        self.assertFalse(self.s.positions)
        self.assertEqual(self.s.distance,0.)

    def test_dispatch_without_measurement_does_not_move_or_create_a_contact(self):
        self.s.record('walk',.2,1)
        self.assertEqual((self.s.x,self.s.y,self.s.contacts),(0.,0.,[]))
        self.s.observe(view(1),.7,self.ctx,Feedback())
        self.assertEqual((self.s.x,self.s.y,self.s.contacts),(0.,0.,[]))
        self.assertFalse(self.s.bearings)

    def test_confirmed_translations_update_once_in_camera_coordinates(self):
        self.step(movement('right',-44))
        self.assertEqual((self.s.x,self.s.y),(1.,0.))
        self.step(movement('walk',spread=27),2)
        self.assertEqual((self.s.x,self.s.y),(1.,1.))
        self.step(movement('back',spread=-22),3)
        self.assertEqual((self.s.x,self.s.y),(1.,0.))
        self.step(movement('turn_right',-180,yaw=30),4)
        self.step(movement('walk',spread=24),5)
        self.assertAlmostEqual(self.s.x,1.5)
        self.assertAlmostEqual(self.s.y,.8660254)
        self.s.observe(view(6),5.2,self.ctx,movement('walk',spread=24))
        self.assertAlmostEqual(self.s.x,1.5)
        self.assertAlmostEqual(self.s.y,.8660254)

    def test_bearing_matches_after_yaw_without_reusing_same_screen_position(self):
        self.step(movement('turn_right',-171,yaw=15))
        self.assertEqual(self.s.match(('normal',469,235))[0],1)
        self.assertIn(1,self.s.match(('normal',640,235))[1])
        self.assertIsNone(self.s.match(('hard',469,235))[0])
        self.s.remember(2,('normal',640,235))
        self.step(movement('turn_left',171,yaw=-15),2)
        self.assertEqual(self.s.match(('normal',812,235))[0],2)
        self.step(movement('left',55),3)
        self.assertFalse(self.s.bearings)

    def test_unconfirmed_or_contradictory_motion_cannot_preserve_pose(self):
        for fb in (movement('right',45),movement('walk',spread=-24),
                   movement('back',spread=22),movement('left',61,confidence=.59),
                   movement('turn_left',100,yaw=8),movement('turn_right',-90),
                   movement('left',70)._replace(invalidated=True),
                   movement('walk',spread=22)._replace(optical='')):
            with self.subTest(move=fb.move):
                self.setUp()
                self.step(movement('left',32))
                self.step(fb,2)
                self.assertEqual((self.s.x,self.s.y,self.s.yaw),(0.,0.,0.))
                self.assertFalse(self.s.contacts)

    def test_repeated_capture_and_unsent_feedback_cannot_record_collision(self):
        stale=movement('right',still=True)
        self.step(stale,frame=view())
        self.assertFalse(self.s.contacts)
        self.s.observe(view(1),1.4,self.ctx,stale)
        self.assertFalse(self.s.contacts)
        self.step(stale._replace(flow_dx=48),2)
        self.assertFalse(self.s.contacts)

    def test_large_expansion_requires_matching_sift_and_a_verified_approach(self):
        for spread,dx,dy in ((143.,-.3,.6),(208.,-.3,.1),(233.,-12.,1.1),(299.,-9.,0.)):
            with self.subTest(spread=spread):
                self.setUp()
                fb=movement('walk',dx=dx,spread=spread)._replace(optical='sift',progress=True,
                                                               flow_dy=dy,dy=dy)
                self.step(fb)
                self.assertEqual((self.s.x,self.s.y),(0.,1.))
                self.s.observe(view(2),1.4,self.ctx,fb)
                self.assertEqual(self.s.y,1.)

    def test_large_expansion_rejects_sideways_yaw_weak_or_unconfirmed_movement(self):
        valid=movement('walk',dx=10,spread=208.)._replace(optical='sift',progress=True)
        for change in (dict(yaw_deg=8),dict(progress=False),dict(flow_confidence=.75),
                       dict(flow_dx=95,dx=95),dict(flow_spread=301,spread=301),
                       dict(flow_spread=163),dict(optical='lk'),dict(invalidated=True),
                       dict(flow_dy=70),dict(move='back',spread=-208.,flow_spread=-208.)):
            with self.subTest(change=change):
                self.setUp()
                self.step(valid._replace(**change))
                self.assertEqual((self.s.x,self.s.y),(0.,0.))

    def test_stationary_walls_need_corroboration_when_few_patches_match(self):
        fb=movement('left',still=True)._replace(confidence=.5,flow_confidence=.93)
        for change in (dict(optical=''),dict(flow_confidence=.75),dict(flow_dx=7.),
                       dict(stale_side=False),dict(confidence=.2)):
            with self.subTest(change=change):
                self.setUp()
                self.step(fb._replace(**change))
                self.assertFalse(self.s.contacts)
        self.setUp()
        self.step(fb,frame=view())
        self.assertFalse(self.s.contacts)
        self.step(fb,2)
        self.assertEqual(len(self.s.contacts),1)
        self.assertEqual((self.s.x,self.s.y),(0.,0.))

    def test_both_room_halves_mirror_blocked_directions(self):
        for blocked,avoid,lane in (('left','right',-1),('right','left',1)):
            with self.subTest(blocked=blocked):
                self.setUp()
                self.step(movement(blocked,still=True))
                self.assertEqual((self.s.x,self.s.y),(0.,0.))
                plan=self.s.detour(1.,1,lane,blocked)
                self.assertEqual(plan.side,avoid)
                self.assertEqual(plan.path[0],(-lane,0))
                self.assertEqual(plan.path[-1],(lane,4))
                self.assertIsNone(self.s.detour(1.,2,lane,blocked))
                self.assertIsNone(self.s.detour(1.8,1,lane,blocked))

    def test_near_leaf_backtracking_keeps_contact_in_original_lane(self):
        self.step(movement('right',still=True))
        self.step(movement('right',still=True),2)
        self.step(movement('back',spread=-19),3)
        plan=self.s.detour(3.,1,0,'right',near=True)
        self.assertEqual(plan.side,'left')
        self.assertNotIn((1,1),plan.path)
        self.assertEqual(plan.path[-1],(0,5))
        self.assertEqual(plan.path[-2],(0,4))
        self.assertNotIn((0,2),plan.path)

    def test_crossing_previously_blocked_cell_clears_it(self):
        self.step(movement('left',still=True))
        self.step(movement('left',38),2)
        self.assertEqual((self.s.x,self.s.y),(-1.,0.))
        self.assertFalse(self.s.contacts)
        self.assertIsNone(self.s.detour(2.,1,0,'left'))

    def test_lost_context_invalidates_history_and_pending_motion(self):
        for ctx in (((3,12),42,(1920,1200)),((2,8),42,(1920,1200)),
                    ((2,12),12,(1920,1200)),((2,12),42,(2560,1440)),None):
            with self.subTest(ctx=ctx):
                self.setUp()
                self.step(movement('right',still=True))
                self.s.record('walk',1.1,1)
                self.s.observe(view(2),1.4,ctx,movement('walk',spread=12))
                self.assertFalse(self.s.contacts or self.s.bearings)
                self.assertEqual(self.s.y,0.)

    def test_manual_camera_change_and_slow_frames_clear_pose(self):
        for gap,frame in ((.4,view(2,80)),(2.25,view(2))):
            self.setUp()
            self.step(movement('left',42))
            self.s.observe(frame,1.+gap,self.ctx,Feedback())
            self.assertEqual(self.s.x,0.)
        self.step(movement('right',still=True),4)
        self.s.record('walk',4.2,1)
        self.s.observe(view(),6.4,self.ctx,movement('walk',spread=28))
        self.assertFalse(self.s.contacts)
        self.assertEqual(self.s.y,0.)


class Planner(unittest.TestCase):
    def test_must_retreat_to_pass_closed_side_lane(self):
        walls={(-1,0),(2,0),(1,1),(0,-1)}
        path=detour_path(0,1,walls,{})
        self.assertEqual(path[:2],((1,0),(1,-1)))
        self.assertTrue(any(x>2 for x,y in path))
        self.assertTrue(any(a!=x and b!=y for (a,b),(x,y) in zip(path,path[1:])))
        self.assertEqual(path[-1],(0,4))

    def test_no_corner_cut_near_a_leaf(self):
        walls={(-1,0),(1,1),(0,1),(0,2)}
        path=detour_path(0,1,walls,{},near=True)
        self.assertEqual(path[0],(1,0))
        for (x,y),(u,v) in zip(path,path[1:]):
            if x!=u and y!=v:
                self.assertNotIn((x,v),walls)
                self.assertNotIn((u,y),walls)

    def test_blocked_first_step_or_unreachable_target_produces_no_plan(self):
        for walls in ({(-1,0),(1,0)},{(0,4)},{(x,2) for x in range(-5,6)}):
            self.assertFalse(detour_path(0,1,walls,{}))


class RouteSpace(unittest.TestCase):
    def setUp(self):
        self.r=Route()
        self.r.background=True
        self.r.window=44
        self.r.client_size=(1920,1200)
        self.text=RoomText()
        self.marker=self.enterContext(patch('hotel_route.doorway',return_value=('normal',610,216)))

    def frame(self,t,frame):
        return self.r.observe(cv2.cvtColor(frame,cv2.COLOR_GRAY2BGR),frame,'doors',t,self.text)

    def start(self):
        self.assertFalse(self.frame(.1,view()).action)
        self.assertEqual(self.frame(.3,view()).action,'walk')
        self.assertEqual(self.r.confirmed_room,(1,12))

    def test_optical_yaw_returns_to_same_door_across_camera_scan(self):
        # Known camera projection, no motion estimates injected. Put another
        # same-colour sword at the old pixel after panning. Only its current
        # image may drive navigation and it must receive a different UID.
        self.marker.return_value=('normal',840,216)
        self.assertFalse(self.frame(.1,view()).action)
        self.assertEqual(self.frame(.3,view()).action,'turn_right')
        uid=self.r.door_id
        self.assertTrue(self.r.record('turn_right',.31))
        a=np.radians(6.)
        camera=np.array([[640.,0,640],[0,640.,360],[0,0,1.]])
        yaw=np.array([[np.cos(a),0,-np.sin(a)],[0.,1,0],[np.sin(a),0,np.cos(a)]])
        turned=cv2.warpPerspective(view(),camera@yaw@np.linalg.inv(camera),(1280,720))
        self.assertFalse(self.frame(.75,turned).action)
        self.assertAlmostEqual(self.r.space.yaw,6.,delta=.3)
        self.assertNotEqual(self.r.door_id,uid)
        self.marker.return_value=('normal',769,216)
        self.assertFalse(self.frame(.95,turned).action)
        self.assertEqual(self.r.door_id,uid)
        self.assertEqual(self.frame(1.15,turned).action,'turn_right')

    def test_real_optics_feed_blocked_side_and_remeasure_one_pulse(self):
        self.start()
        self.assertTrue(self.r.record('walk',.31))
        self.r.stalls=4
        self.assertFalse(self.frame(.5,view()).action)
        self.assertEqual(self.frame(.7,view(1)).action,'right')
        self.assertTrue(self.r.record('right',.71))
        with hotel_observation() as report:
            self.assertFalse(self.frame(1.3,view(2)).action)
            self.assertEqual(len(self.r.space.contacts),1)
            self.assertNotIn('detour',report)
            self.assertEqual(self.frame(1.6,view(3)).action,'left')
            self.assertEqual(report['detour'],'door_detour_left')
        self.assertTrue(self.r.record('left',1.61))
        self.assertEqual(self.r.space.x,0.)
        self.marker.return_value=('normal',632,216)
        self.assertFalse(self.frame(2.3,view(4,22)).action)
        self.assertEqual(self.r.space.x,-1.)
        self.assertEqual(self.frame(2.6,view(5,22)).action,'walk')

    def test_real_large_affine_approach_adds_only_one_step(self):
        self.start()
        self.assertTrue(self.r.record('walk',.95))
        transform=cv2.getRotationMatrix2D((640,360),0.,1.27)
        enlarged=cv2.warpAffine(view(),transform,(1280,720))
        self.marker.return_value=('normal',602,177)
        self.assertFalse(self.frame(1.4,enlarged).action)
        self.assertEqual(self.r.space.y,1.)
        self.assertEqual(self.r.confirmed_room,(1,12))
        self.assertEqual(self.frame(1.65,enlarged).action,'walk')
        self.assertEqual(self.r.space.y,1.)

    def test_frozen_observation_uses_legacy_fallback_and_no_spatial_log(self):
        self.start()
        self.assertTrue(self.r.record('walk',.31))
        self.r.stalls=4
        self.assertFalse(self.frame(.5,view()).action)
        self.assertEqual(self.frame(.7,view()).action,'right')
        self.assertTrue(self.r.record('right',.71))
        with patch.object(self.r.motion,'bypass',return_value='left') as fallback,hotel_observation() as log:
            self.assertFalse(self.frame(1.3,view()).action)
            self.assertEqual(self.frame(1.6,view()).action,'left')
            self.assertTrue(fallback.called)
            self.assertNotIn('detour',log)
            self.assertFalse(self.r.space.contacts)

    def test_leaf_detour_rechecks_side_and_respects_backstep_cap(self):
        self.start()
        self.r.focus_kind='normal'
        self.r.near_door=self.r.approaching=True
        self.r.recover_at=.4
        self.r.back_steps=3
        self.r.approach_x=525
        self.marker.return_value=None
        with patch('hotel_route.threshold_center',return_value=None):
            self.assertFalse(self.frame(.6,view(1)).action)
            self.assertEqual(self.frame(.8,view(2)).action,'right')
            self.assertEqual(self.r.pending,'bypass')
            self.assertTrue(self.r.record('right',.81))
            with hotel_observation() as log:
                self.assertFalse(self.frame(1.4,view(3)).action)
                self.assertEqual(self.frame(1.7,view(4)).action,'left')
                self.assertEqual(log['detour'],'door_detour_left')
            self.assertTrue(self.r.record('left',1.71))
            self.assertEqual(self.r.back_steps,5)
            self.assertFalse(self.frame(2.3,view(5,24)).action)
            self.assertNotEqual(self.r.pending,'bypass')
            self.assertEqual(self.r.recoveries,1)

    def test_real_route_two_views_before_planned_sidestep_and_diagnostic(self):
        self.start()
        self.assertTrue(self.r.record('walk',.31))
        self.r.stalls=4
        self.assertFalse(self.frame(.5,view()).action)
        self.assertEqual(self.frame(.7,view()).action,'right')
        self.assertTrue(self.r.record('right',.71))
        with patch.object(self.r.motion,'observe',side_effect=[movement('right',still=True),Feedback()]), \
                patch.object(self.r.motion,'bypass',return_value='right'),hotel_observation() as report:
            self.assertFalse(self.frame(1.3,view(1)).action)
            self.assertIn('motion',report)
            self.assertFalse(any('detour' in str(v) for v in report.values()))
            next_step=self.frame(1.6,view(2))
            self.assertEqual(next_step.action,'left')
            self.assertEqual(report['detour'],'door_detour_left')
            self.assertEqual((self.r.space.x,self.r.space.y),(0.,0.))

    def test_uid_follows_measured_yaw_even_when_two_swords_overlap_in_pixels(self):
        self.marker.return_value=('normal',800,216)
        self.assertFalse(self.frame(.1,view()).action)
        self.assertEqual(self.frame(.3,view()).action,'turn_right')
        self.r.record('turn_right',.31)
        uid=self.r.door_id
        with patch.object(self.r.motion,'observe',side_effect=[
                movement('turn_right',-160,yaw=14),Feedback(),Feedback(),Feedback()]):
            self.marker.return_value=('normal',800,216)
            self.assertFalse(self.frame(.65,view(1,-160)).action)
            self.assertNotEqual(self.r.door_id,uid)
            self.marker.return_value=('normal',640,216)
            self.assertFalse(self.frame(.9,view(2,-160)).action)
            self.assertEqual(self.r.door_id,uid)

    def test_interruption_window_renewal_and_total_change_drop_live_pose(self):
        for reason in ('interrupt','window','renewed','ocr','battle'):
            with self.subTest(reason=reason):
                self.r=Route()
                self.r.background=True
                self.r.window=44
                self.text.number='1/12'
                self.start()
                self.r.record('walk',.31)
                with patch.object(self.r.motion,'observe',return_value=movement('walk',spread=18)):
                    self.frame(.8,view(1))
                self.assertEqual(self.r.space.y,1.)
                if reason=='interrupt':self.r.interrupt()
                if reason=='window':
                    self.r.window=56
                    self.assertFalse(self.frame(1.,view(2)).action)
                if reason=='renewed':
                    self.r=self.r.renewed()
                    self.assertEqual(self.r.window,44)
                if reason=='ocr':
                    self.text.number='1/8'
                    self.assertFalse(self.frame(1.,view(2)).action)
                if reason=='battle':self.r.battle_seen(1.)
                self.assertFalse(self.r.space.contacts)
                if reason=='window':
                    # Only a freshly seen marker from this new client survives.
                    self.assertEqual(self.r.space.context[1],56)
                    self.assertTrue(all(v[3]==1. for v in self.r.space.bearings.values()))
                else:self.assertFalse(self.r.space.bearings)
                self.assertEqual(self.r.space.y,0.)
