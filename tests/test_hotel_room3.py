"""Offline background replays for empty turn scans and occluded far crests."""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from hotel_route import Route, left_event_gap, open_aisle, pillar_over_lane
from hotel_motion import Feedback
from tests.test_hotel_nav11 import RoomText
from tests.test_hotel_spatial import view


def hall(n, shift=0):
    g=view(n)
    g[:300]//=2
    g[352:600]=g[352:600]//2+70
    g[352:600,740:1050]+=45
    return np.roll(g,shift,axis=1)


class Replay(unittest.TestCase):
    def setUp(self):
        self.text=RoomText()
        self.text.number='3/12'
        self.r=Route()
        self.r.background=True
        self.r.window=71
        self.r.client_size=(2560,1440)
        self.crest=self.enterContext(patch('hotel_route.doorway',return_value=None))
        self.enterContext(patch('hotel_route.supply_opening',return_value=None))
        self.enterContext(patch('hotel_route.supply_door',return_value=None))
        self.sent=[]

    def step(self,t,g,mark=None,*,dispatch=True,stage='doors',ring=None):
        self.crest.return_value=mark
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        if ring:cv2.circle(img,ring,9,(111,43,89),3)
        s=self.r.observe(img,g,stage,t,self.text)
        if s and s.action and dispatch:
            self.sent.append((s.action,self.r.pending))
            self.assertTrue(self.r.record(s.action,t+.02))
        return s


class RoomSearch(Replay):
    def scan(self,post=True):
        for i,t in enumerate((.1,.3,.7,1.,1.4,1.6)):
            self.step(t,hall(i),dispatch=i<5 or post)
        self.assertEqual(self.sent,[('turn_right','search')]*2+[('left','reframe')]*int(post))
        self.assertEqual(self.r.failed_scans,2)

    def test_stationary_yaw_and_measured_slide_probe_reverse_once(self):
        self.scan()
        self.assertFalse(self.step(2.2,hall(6,54)).action)
        self.assertEqual(self.r.reframe_scan_end,4)
        self.assertEqual(self.step(2.5,hall(7,54)).action,'back')
        self.assertEqual(self.sent[-1],('back','reframe_back'))
        self.assertFalse(self.step(3.,hall(8,54)).action)
        for i in range(7):
            self.assertFalse(self.step(3.3+i*.3,hall(9+i,54)).action)
        self.assertEqual((self.r.steps,self.r.searches,self.r.reframes),(4,2,1))
        self.assertFalse(self.r.door_progress or self.r.passage)
        self.assertFalse(self.step(5.4,hall(17),('supply',624,288)).action)
        self.assertEqual(self.step(5.7,hall(18),('supply',624,288)).action,'walk')

    def test_frozen_or_unsettled_frames_never_authorize_reverse(self):
        self.scan()
        for t,n,dx in ((2.2,6,54),(2.5,6,54),(2.8,7,90)):
            self.assertFalse(self.step(t,hall(n,dx)).action)
        self.assertNotIn(('back','reframe_back'),self.sent)

    def test_strong_parallax_confirms_reframe_without_counting_progress(self):
        self.scan()
        # Far wall +45 px, foreground +125 px. No metric motion estimate.
        with patch.object(self.r.motion,'observe',return_value=Feedback(move='left',side_direction='left')):
            self.assertFalse(self.step(2.2,hall(6,54)).action)
        self.assertEqual((self.r.failed_scans,self.r.reframe_scan_end),(0,4))
        self.assertFalse(self.r.door_progress or self.r.walks or self.r.recovery_reason)
        self.assertEqual(self.step(2.5,hall(7,54)).action,'back')
        self.assertFalse(self.r.passage)

    def test_inconsistent_direction_cannot_clear_failed_scans(self):
        self.scan()
        with patch.object(self.r.motion,'observe',return_value=Feedback(move='left',side_direction='right')):
            self.assertFalse(self.step(2.2,hall(6,54)).action)
        self.assertEqual((self.r.failed_scans,self.r.reframe_scan_end),(2,None))
        self.assertFalse(self.r.door_progress)

    def back(self):
        self.scan()
        self.step(2.2,hall(6,54))
        self.assertEqual(self.step(2.5,hall(7,54)).action,'back')

    def test_unchanged_walls_request_recovery_only_after_a_settled_pair(self):
        self.back()
        for t,n in ((3.,8),(3.3,9),(3.5,10),(3.7,10)):
            self.assertFalse(self.step(t,hall(n,54)).action)
            self.assertFalse(self.r.recovery_reason)
        self.assertFalse(self.step(3.9,hall(11,54)).action)
        self.assertIn('后撤',self.r.recovery_reason)
        self.assertFalse(self.step(4.1,hall(12,54),('supply',624,288)).action)
        self.assertFalse(self.r.recovery_reason or self.r.back_unchanged)

    def test_a_changed_view_does_not_request_early_recovery(self):
        self.back()
        for i in range(5):
            scene=cv2.flip(hall(i+8,54),1)
            self.assertFalse(self.step(3.4+i*.35,scene).action)
            self.assertFalse(self.r.recovery_reason)

    def test_strong_symmetric_retreat_only_arms_the_watchdog(self):
        self.back()
        move=Feedback(move='back',dx=-1.4,dy=-9.2,spread=-96.4,confidence=.9,
                      optical='sift',flow_dx=-1.4,flow_dy=-9.2,flow_spread=-96.4,flow_confidence=.9)
        with patch.object(self.r.motion,'observe',return_value=move):
            self.assertFalse(self.step(3.45,hall(8,54)).action)
        self.assertTrue(self.r.back_unchanged)
        self.assertFalse(self.r.recovery_reason)
        self.assertFalse(self.step(3.75,hall(9,54)).action)
        self.assertIn('后撤',self.r.recovery_reason)
        self.assertEqual(self.sent[-1],('back','reframe_back'))

    def test_retreat_with_drift_yaw_or_inconsistent_walls_cannot_shorten_wait(self):
        move=Feedback(move='back',dx=1.,dy=-8.,spread=-101.,confidence=.92,
                      optical='sift',flow_dx=1.,flow_dy=-8.,flow_spread=-101.,flow_confidence=.92)
        self.back()
        for change in (dict(optical='lk'),dict(yaw_deg=1.),dict(flow_dx=20.),dict(flow_dy=-19.),
                       dict(flow_spread=-70.),dict(flow_confidence=.7),dict(invalidated=True)):
            with self.subTest(change=change),patch.object(self.r.motion,'observe',return_value=move._replace(**change)):
                self.r.sent_step=('reframe_back',0)
                self.r.feedback(hall(8,54),3.5)
                self.assertFalse(self.r.back_unchanged)

    def test_interrupted_back_does_not_trigger_early_recovery(self):
        self.back()
        self.step(3.3,hall(8,54))
        self.assertTrue(self.r.back_unchanged)
        self.r.interrupt()
        self.step(3.9,hall(9,54),dispatch=False)
        self.assertFalse(self.r.back_unchanged or self.r.recovery_reason)

    def test_unposted_reverse_keeps_search_and_step_counts(self):
        self.scan()
        self.step(2.2,hall(6,54))
        self.assertEqual(self.step(2.5,hall(7,54),dispatch=False).action,'back')
        self.assertEqual((self.r.steps,self.r.searches),(3,2))
        self.assertFalse(self.r.back_unchanged)
        self.step(3.,hall(8,54),('supply',624,288))
        self.assertFalse(self.r.recovery_reason or self.r.back_unchanged)
        self.assertEqual(self.step(3.4,hall(9,54),('supply',624,288)).action,'walk')

    def test_new_crest_preempts_reverse(self):
        self.scan()
        self.assertFalse(self.step(2.2,hall(6,54)).action)
        self.assertFalse(self.step(2.5,hall(7,54),('supply',624,288)).action)
        self.assertEqual(self.step(2.8,hall(8,54),('supply',624,288)).action,'walk')
        self.assertNotIn(('back','reframe_back'),self.sent)

    def test_context_change_cancels_probe(self):
        self.scan()
        self.assertFalse(self.step(2.2,hall(6,54)).action)
        self.r.window=72
        self.assertFalse(self.step(2.5,hall(7,54)).action)
        self.assertIsNone(self.r.reframe_scan_end)
        self.assertNotIn(('back','reframe_back'),self.sent)

    def test_no_reverse_on_unposted_strafe(self):
        self.scan(post=False)
        self.step(2.2,hall(6,54),dispatch=False)
        self.step(2.5,hall(7,54),dispatch=False)
        self.assertIsNone(self.r.reframe_scan_end)
        self.assertEqual(self.r.reframes,0)

    def test_scenery_rejects_flat_and_dark_screens(self):
        self.assertTrue(open_aisle(hall(0)))
        for g in (view(0),np.full((720,1280),180,np.uint8),np.zeros((720,1280),np.uint8)):
            self.assertFalse(open_aisle(g))
            self.assertFalse(pillar_over_lane(g,764,'right'))

    def test_dispatched_duration_passes_once(self):
        self.step(.1,hall(1))
        self.step(.3,hall(2),dispatch=False)
        with patch.object(self.r.motion,'record') as save:
            self.r.move_ms=177.
            self.r.record('turn_right',.45)
            self.assertEqual(save.call_args.kwargs['duration_ms'],177.)
            self.assertEqual(self.r.move_ms,0.)
            self.r.move_ms=188.
            self.r.interrupt()
            self.assertEqual(self.r.move_ms,0.)


class EventEdge(Replay):
    def scan(self):
        self.text.number='2/12'
        for i,t in enumerate((.1,.3,.7,1.,1.4,1.6)):
            self.step(t,view(i),('event',210,225))
        self.assertEqual(self.sent,[('turn_right','search')]*2+[('left','reframe')])
        self.assertEqual(self.r.failed_scans,2)

    def edge(self,t,i,shift,*,x=None,ring=True,dispatch=True):
        if x is None:x=210+shift
        return self.step(t,view(i,shift),('event',x,227),
                         ring=(x-185,226) if ring else None,dispatch=dispatch)

    def test_uncover_left_battle_without_entering_event(self):
        self.scan()
        self.assertFalse(self.edge(2.2,6,60).action)
        self.assertEqual(self.edge(2.5,7,60).action,'left')
        self.assertEqual(self.sent[-1],('left','uncover_edge'))
        self.assertEqual((self.r.uncover_steps,self.r.align_steps),(1,1))
        self.assertFalse(self.r.passage or self.r.door_progress or self.r.focus_kind)
        self.assertFalse(self.step(3.1,view(8,120),('normal',105,229)).action)
        self.assertIsNone(self.r.edge_scan)
        self.assertNotIn(self.step(3.4,view(9,120),('normal',105,229)).action,('F','walk'))
        self.assertFalse(self.r.walks)

    def test_each_step_requires_a_measured_change_and_consumes_the_original_limit(self):
        self.scan()
        for i in range(3):
            t=2.2+i
            self.assertFalse(self.edge(t,6+i*2,60*(1+i)).action)
            self.assertEqual(self.edge(t+.3,7+i*2,60*(1+i)).action,'left')
        self.edge(5.2,12,240)
        self.edge(5.5,13,240)
        self.assertEqual(self.r.uncover_steps,3)
        self.assertEqual(self.sent.count(('left','uncover_edge')),3)
        self.assertFalse(self.r.walks or self.r.door_progress)

    def test_stuck_after_one_step_cannot_repeat(self):
        self.scan()
        self.edge(2.2,6,60)
        self.edge(2.5,7,60)
        self.edge(3.1,8,60)
        self.edge(3.4,9,60)
        self.assertEqual(self.sent.count(('left','uncover_edge')),1)
        self.assertIsNone(self.r.edge_scan)

    def test_no_directional_hint_from_a_lone_crest_or_ambiguous_ring(self):
        self.scan()
        self.edge(2.2,6,60,ring=False)
        self.edge(2.5,7,60)
        self.assertNotIn(('left','uncover_edge'),self.sent)
        img=np.zeros((720,1280,3),np.uint8)
        for point in ((85,226),(130,226)):
            cv2.circle(img,point,9,(111,43,89),3)
        self.assertIsNone(left_event_gap(img,270,227))
        self.assertIsNone(left_event_gap(img,270,254))

    def test_rejected_when_crest_moves_against_flow(self):
        self.scan()
        self.edge(2.2,6,60,x=196)
        self.edge(2.5,7,60,x=196)
        self.assertNotIn(('left','uncover_edge'),self.sent)
        self.assertIsNone(self.r.edge_scan)

    def test_direction_alone_cannot_authorize_a_second_side_step(self):
        self.scan()
        with patch.object(self.r.motion,'observe',return_value=Feedback(move='left',side_direction='left')):
            self.edge(2.2,6,60)
        self.edge(2.5,7,60)
        self.assertNotIn(('left','uncover_edge'),self.sent)
        self.assertIsNone(self.r.edge_scan)

    def test_cross_room_reacquisition_cannot_use_prior_event(self):
        self.scan()
        self.edge(2.2,6,60)
        self.text.number='3/12'
        self.assertFalse(self.edge(2.5,7,60).action)
        self.assertNotIn(('left','uncover_edge'),self.sent)
        self.assertIsNone(self.r.edge_scan)

    def test_ambiguous_door_cancels_second_check(self):
        self.scan()
        self.edge(2.2,6,60)
        def doors(*args,alternatives,**kw):
            alternatives.append(('hard',169,231))
            return 'event',270,227
        self.crest.side_effect=doors
        self.edge(2.5,7,60)
        self.assertNotIn(('left','uncover_edge'),self.sent)
        self.assertIsNone(self.r.edge_scan)

    def test_rejected_after_window_change(self):
        self.scan()
        self.edge(2.2,6,60)
        self.r.window=89
        self.edge(2.5,7,60)
        self.assertNotIn(('left','uncover_edge'),self.sent)
        self.assertIsNone(self.r.edge_scan)

    def test_frozen_pair_and_unsent_step_do_not_spend_budget(self):
        self.scan()
        self.edge(2.2,6,60)
        self.assertFalse(self.edge(2.5,6,60).action)
        self.assertEqual(self.edge(2.8,7,60,dispatch=False).action,'left')
        self.assertEqual((self.r.uncover_steps,self.r.align_steps),(0,0))


class PillarSearch(Replay):
    def approach(self,kind='supply',x=764):
        for i,t in enumerate((.1,.3,.7,1.,1.4,1.6)):
            self.step(t,view(i),(kind,x,236))
        self.assertEqual(self.sent,[('turn_right',kind)]*2+[('right',kind)])
        self.assertEqual(self.r.stale_turns,2)

    @staticmethod
    def post(n):
        g=view(n,-57)
        g[115:640,608:752]=11
        return g

    def clear(self):
        self.assertFalse(self.step(2.2,self.post(6)).action)
        self.assertEqual(self.step(2.55,self.post(7)).action,'left')
        self.assertEqual(self.sent[-1],('left','pillar_clear'))
        self.assertEqual(self.r.align_steps,2)
        self.assertFalse(self.r.walks or self.r.door_progress)

    def test_far_shop_crest_reappears_then_single_short_step(self):
        self.approach()
        self.clear()
        self.assertFalse(self.step(3.2,view(8),('supply',774,236)).action)
        s=self.step(3.45,view(9),('supply',793,235))
        self.assertEqual((s.action,self.r.pending),('walk',None))
        self.assertIn('短步',s.label)
        self.assertFalse(self.r.door_progress or self.r.near_door)
        self.assertIsNone(self.r.pillar)
        self.assertFalse(self.step(3.8,view(10),('supply',793,235)).action)
        self.assertEqual(self.r.walks,1)

    def test_valid_normal_door_on_another_floor(self):
        self.text.number='2/12'
        self.approach('normal')
        self.clear()
        self.assertFalse(self.step(3.2,view(8),('normal',762,235)).action)
        self.assertEqual(self.step(3.5,view(9),('normal',764,236)).action,'walk')

    def test_a_frozen_post_never_authorizes_a_strafe(self):
        self.approach()
        self.assertFalse(self.step(2.2,self.post(6)).action)
        self.assertFalse(self.step(2.55,self.post(6)).action)
        self.assertFalse(self.r.pillar_used)

    def test_no_short_step_on_wrong_room_or_action_budget(self):
        self.approach()
        self.clear()
        self.assertFalse(self.step(3.2,view(8),('supply',774,236)).action)
        self.text.number='3/8'
        self.assertFalse(self.step(3.45,view(9),('supply',774,236)).action)
        self.assertFalse(self.r.pillar or self.r.walks)
        self.text.number='3/12'
        self.r.steps=46+self.r.searches
        self.assertFalse(self.step(3.7,view(10),('supply',774,236)).action)
        self.assertFalse(self.r.walks)

    def test_unrelated_column_and_avatar_rejected(self):
        self.assertTrue(pillar_over_lane(self.post(6),764,'right'))
        self.assertFalse(pillar_over_lane(self.post(6),920,'right'))
        self.assertFalse(pillar_over_lane(self.post(6),764,'left'))
        g=view(0)
        g[120:630,344:480]=10
        self.assertFalse(pillar_over_lane(g,507,'right'))
        g[120:630,200:300]=10
        self.assertTrue(pillar_over_lane(g,180,'left'))

    def test_battle_veto_on_second_frame_cancels_short_step(self):
        self.text.number='2/12'
        self.approach('normal')
        self.clear()
        self.assertFalse(self.step(3.2,view(8),('normal',762,235)).action)
        self.text.blocked.add(764)
        self.assertFalse(self.step(3.45,view(9),('normal',764,236)).action)
        self.assertIsNone(self.r.pillar)
        self.assertFalse(self.r.walks)

    def test_interruption_or_stale_crest_never_resumes_the_short_step(self):
        self.approach()
        self.clear()
        self.assertFalse(self.step(3.2,view(8),('supply',774,236)).action)
        self.step(3.35,view(9),stage='')
        self.assertFalse(self.step(3.55,view(10),('supply',774,236)).action)
        self.assertIsNone(self.r.pillar)
        self.assertFalse(self.r.walks)

    def test_repeatedly_hidden_or_changed_door_never_authorizes_walk(self):
        self.approach()
        self.clear()
        self.assertFalse(self.step(3.2,self.post(8)).action)
        self.assertFalse(self.step(3.45,view(9),('normal',774,236)).action)
        self.assertIsNone(self.r.pillar)
        self.assertFalse(self.r.walks)
