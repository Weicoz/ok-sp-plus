"""Room transitions on background capture, with no real window or input."""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from hotel_route import Route
from tests.test_hotel_gate import scene
from tests.test_hotel_nav11 import RoomText


class BackgroundTransition(unittest.TestCase):
    def setUp(self):
        self.r=Route()
        self.r.background=True
        self.r.client_size=(1920,1200)
        self.text=RoomText()
        marker=patch('hotel_route.doorway',return_value=('normal',580,125))
        self.marker=marker.start()
        self.addCleanup(marker.stop)
        rng=np.random.default_rng(12)
        self.g=cv2.resize(rng.integers(15,195,(180,320),dtype=np.uint8),(1280,720))

    def frame(self,t,shift=0):
        g=np.roll(self.g,shift,axis=1)
        return self.r.observe(cv2.cvtColor(g,cv2.COLOR_GRAY2BGR),g,'doors',t,self.text)

    def pair(self,t,shift=0):
        self.assertFalse(self.frame(t,shift).action)
        return self.frame(t+.2,shift+8 if shift else 0)

    def approach(self,send=True):
        self.assertEqual(self.pair(0).action,'walk')
        if send:self.assertTrue(self.r.record('walk',.2))
        self.r.steps=31
        self.text.number='2/12'
        self.marker.return_value=('hard',610,185)

    def blocked(self):
        self.assertEqual((self.r.confirmed_room,self.r.steps),((1,12),31))
        self.assertIsNone(self.r.observed_floor)
        self.assertFalse(self.r.door_progress)

    def test_unposted_walk_never_authorizes_new_room(self):
        self.approach(send=False)
        self.assertFalse(self.pair(.7,90).action)
        self.blocked()

    def test_frozen_scenery_and_repeated_new_capture_do_not_count(self):
        self.approach()
        self.assertFalse(self.pair(.7).action)
        self.blocked()
        self.assertFalse(self.frame(1.2,90).action)
        self.assertFalse(self.frame(1.4,90).action)
        self.blocked()
        self.assertEqual(self.frame(1.7,98).action,'walk')
        self.assertEqual(self.r.confirmed_room,(2,12))

    def test_old_marker_still_visible_does_not_advance(self):
        self.approach()
        self.marker.return_value=('normal',583,121)
        self.assertFalse(self.pair(.7,90).action)
        self.blocked()

    def test_old_marker_reappears_during_verification(self):
        self.approach()
        self.assertFalse(self.frame(.7,90).action)
        self.marker.return_value=('normal',583,121)
        self.assertFalse(self.frame(.9,98).action)
        self.blocked()

    def test_closer_same_crest_must_leave_view_before_confirmation(self):
        self.approach()
        self.marker.return_value=('normal',560,65)
        self.assertFalse(self.pair(.7,90).action)
        self.blocked()

    def test_confirmed_shop_vendor_is_not_the_previous_supply_door(self):
        self.text.number='3/12'
        self.marker.return_value=('supply',580,125)
        self.assertEqual(self.pair(0).action,'walk')
        self.assertTrue(self.r.record('walk',.2))
        self.text.number='4/12'
        self.assertFalse(self.pair(.7,90).action)
        self.assertEqual(self.r.confirmed_room,(3,12))
        for t,x in ((1.1,110),(1.4,128)):
            g=np.roll(self.g,x,axis=1)
            step=self.r.observe(cv2.cvtColor(g,cv2.COLOR_GRAY2BGR),g,'shop_exit',t,self.text)
            self.assertNotEqual(step.action,'walk')
        self.assertEqual(self.r.confirmed_room,(4,12))
        self.assertTrue(self.r.inside_shop)
        self.assertFalse(self.r.observed_marker)

    def test_old_marker_in_second_place_vetoes_transition(self):
        self.approach()
        def scan(*args,alternatives,**kwargs):
            alternatives.append(('normal',577,122))
            return 'hard',610,185
        self.marker.side_effect=scan
        self.assertFalse(self.pair(.7,90).action)
        self.blocked()

    def test_mismatched_total_interrupts_the_required_pair(self):
        self.approach()
        self.assertFalse(self.frame(.7,90).action)
        self.text.number='2/8'
        self.assertFalse(self.frame(.9,98).action)
        self.text.number='2/12'
        self.assertFalse(self.frame(1.1,107).action)
        self.blocked()
        self.assertEqual(self.frame(1.4,118).action,'walk')
        self.assertEqual(self.r.confirmed_room,(2,12))

    def test_too_slow_or_resized_capture_cannot_finish_previous_pair(self):
        self.approach()
        self.assertFalse(self.frame(.7,90).action)
        self.assertFalse(self.frame(2.9,98).action)
        self.blocked()
        self.r.client_size=(2560,1440)
        self.assertFalse(self.pair(3.2,110).action)
        self.blocked()

    def test_black_frames_cannot_confirm_takeover_or_crossing(self):
        valid=self.g
        self.g=np.zeros_like(valid)
        self.assertFalse(self.pair(0.).action)
        self.assertIsNone(self.r.confirmed_room)
        self.g[95:126,19:106]=210
        self.assertFalse(self.pair(.5).action)
        self.assertIsNone(self.r.confirmed_room)
        self.g=valid
        self.r=Route()
        self.r.background=True
        self.r.client_size=(1920,1200)
        self.approach()
        self.g=np.zeros_like(valid)
        self.g[95:126,19:106]=210
        self.assertFalse(self.pair(.7).action)
        self.blocked()
        self.g=valid
        self.assertEqual(self.pair(1.5,90).action,'walk')

    def test_frozen_new_room_eventually_prompts_for_manual_intervention(self):
        self.approach()
        for t in (.7,1.,1.6,2.1,2.8,3.,3.3,3.9):
            seen=self.frame(t,90)
            self.assertFalse(seen.action)
            self.blocked()
        self.assertIn('请手动',seen.label)

    def test_untextured_stationary_wall_does_not_grant_marker_progress(self):
        self.g.fill(24)
        self.g[90:120,15:115]=240
        self.marker.return_value=('normal',610,219)
        self.assertEqual(self.pair(0).action,'walk')
        self.assertTrue(self.r.record('walk',.2))
        self.marker.return_value=('normal',610,185)
        self.assertEqual(self.pair(.7).action,'walk')
        self.assertFalse(self.r.door_progress)
        self.assertGreaterEqual(self.r.stalls,1)

    def test_no_walk_even_a_real_battle_cannot_authorize_plus_one(self):
        self.approach(send=False)
        self.r.interrupt()
        self.r.battle_seen(1.)
        self.assertFalse(self.pair(1.2,90).action)
        self.assertIsNone(self.r.observed_floor)
        self.assertEqual(self.r.confirmed_room,(1,12))

    def test_far_walk_needs_confirmed_battle_within_the_same_run(self):
        self.marker.return_value=('normal',610,224)
        self.approach()
        self.assertFalse(self.pair(.7,90).action)
        self.blocked()
        self.r.interrupt()
        self.r.battle_seen(1.)
        self.r.battle_seen(54.)
        self.r.battle_seen(108.)
        self.r.reset_door()
        self.assertFalse(self.frame(125.,90).action)
        self.assertFalse(self.frame(125.2,90).action)
        self.assertEqual(self.r.confirmed_room,(1,12))
        self.assertEqual(self.frame(125.4,100).action,'walk')
        self.assertEqual(self.r.confirmed_room,(2,12))

    def test_renewal_or_long_delay_invalidates_passage(self):
        self.approach()
        self.assertFalse(self.pair(14.,80).action)
        self.blocked()
        self.r=self.r.renewed()
        self.assertFalse(self.pair(15.,90).action)
        self.assertEqual(self.r.confirmed_room,(1,12))

    def test_posted_crossing_is_enough_even_without_a_battle(self):
        self.approach()
        self.text.number='1/12'
        self.marker.return_value=None
        self.assertFalse(self.frame(.7).action)
        self.g[285:350,550:610]=90
        self.assertEqual(self.frame(.9).action,'walk')
        self.assertEqual(self.r.pending,'cross')
        self.assertTrue(self.r.record('walk',.9))
        self.r.interrupt()
        self.text.number='2/12'
        self.marker.return_value=('normal',580,219)
        self.assertEqual(self.pair(2.2,110).action,'walk')
        self.assertEqual(self.r.confirmed_room,(2,12))

    def test_gate_only_corrects_side_after_near_walk_and_two_fresh_views(self):
        self.marker.return_value=('normal',615,118)
        self.g=scene(0)
        self.assertFalse(self.frame(0).action)
        self.g=scene(1)
        self.assertEqual(self.frame(.2).action,'walk')
        self.assertTrue(self.r.record('walk',.2))
        self.marker.return_value=None
        self.g=scene(2)
        self.assertFalse(self.frame(.5).action)
        self.g=scene(3)
        self.assertEqual(self.frame(.8).action,'right')
        self.assertEqual(self.r.pending,'threshold')
        self.assertFalse(self.r.door_progress)
        self.r.interrupt()
        for i in range(4,8):
            self.g=scene(i)
            self.assertFalse(self.frame(.3*i).action)

    def test_gate_alone_never_authorizes_forward_movement(self):
        self.marker.return_value=('normal',542,110)
        self.g=scene(0,540)
        self.assertFalse(self.frame(0).action)
        self.g=scene(1,540)
        self.assertEqual(self.frame(.2).action,'walk')
        self.marker.return_value=None
        for i in range(2,6):
            self.g=scene(i,540)
            self.assertNotEqual(self.frame(.3*i).action,'walk')

    def side(self,t):
        self.assertEqual(self.pair(t).action,'walk')
        self.r.approaching=True
        self.r.stalls=4
        self.r.last=None
        return self.pair(t+.4).action

    def test_new_door_does_not_inherit_previous_side_on_renewal(self):
        self.marker.return_value=('normal',580,219)
        self.assertEqual(self.side(0),'right')
        self.r.record('right',.61)
        self.r=self.r.renewed()
        self.marker.return_value=('hard',580,219)
        self.assertEqual(self.side(1.5),'right')

    def test_two_swords_of_same_kind_are_distinct(self):
        self.marker.return_value=('normal',556,219)
        self.assertEqual(self.side(0),'right')
        self.r.record('right',.61)
        self.r=self.r.renewed()
        self.marker.return_value=('normal',664,219)
        self.assertEqual(self.side(1.5),'right')
        self.r.record('right',2.1)
        self.r=self.r.renewed()
        self.marker.return_value=('normal',557,221)
        self.assertEqual(self.side(3.),'left')
        self.r=Route()
        self.r.background=True
        self.assertEqual(self.side(4.5),'right')

    def test_verified_lateral_motion_keeps_same_side_history_across_occlusion(self):
        self.marker.return_value=('normal',656,220)
        self.assertEqual(self.side(0),'right')
        self.r.record('right',.61)
        self.marker.return_value=None
        self.assertFalse(self.frame(1.2,-80).action)
        self.assertIsNotNone(self.r.motion.relative(1.2))
        self.marker.return_value=('normal',576,220)
        self.g=np.roll(self.g,-80,axis=1)
        self.assertEqual(self.side(1.4),'left')
