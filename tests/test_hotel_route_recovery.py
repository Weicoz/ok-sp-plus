"""Background door stalls, two-frame verification and the existing stay recovery."""
import unittest
from contextlib import nullcontext
from unittest.mock import patch

import cv2

from actions import DEFAULTS
from hotel import Hotel
from hotel_resume import DoorRecovery, PAUSE_LABEL
from hotel_route import doorway
from tests.test_hotel_nav11 import RoomText, swords
from tests.test_hotel_spatial import view
from ui_guard import hotel_observation


class RecoveryFlow(unittest.TestCase):
    def setUp(self):
        self.h=Hotel()
        self.h.route.background=True
        self.h.route.window=52
        self.h.route.client_size=(1920,1200)
        self.cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,background=True,
                      hotel_grapple=False,hotel_claim=False)
        self.text=RoomText()
        self.marker=self.enterContext(patch('hotel_route.doorway',return_value=None))
        self.stage=self.enterContext(patch('hotel.room_objective',return_value='doors'))
        self.enterContext(patch('hotel.score',return_value=.96))
        self.enterContext(patch('hotel.timed_battle',return_value=''))
        self.actions=[]

    def frame(self,t,n,*,dispatch=True,shift=0,markers=()):
        g=view(n,shift)
        for x,y,weak in markers:
            g[y-18:y+53,x-30:x+30]=swords([x])[203:274,x-30:x+30]
            if weak:g[y-13:y-6,x-8:x-4]=0
        s=self.h.observe(cv2.cvtColor(g,cv2.COLOR_GRAY2BGR),None,self.text,self.cfg,t)
        if s.action and dispatch:
            self.actions.append(s.action)
            self.h.record(s,t+.02)
        return s

    def scan(self):
        for i,t in enumerate((.1,.3,.7,1.,1.4,1.6)):
            self.frame(t,i)
        self.assertEqual(self.actions,['turn_right','turn_right','left'])

    def test_two_confirmed_failed_scans_one_reframe_then_single_pause(self):
        self.scan()
        self.assertFalse(self.frame(1.99,1).action)
        self.assertFalse(self.frame(2.25,2).action)
        self.assertIn('转向',self.h.route.recovery_reason)
        self.assertFalse(self.frame(2.4,2).action)
        step=self.frame(2.65,3)
        self.assertEqual((step.label,step.action),(PAUSE_LABEL,'menu'))
        self.assertEqual(self.actions,['turn_right','turn_right','left','menu'])
        self.assertEqual(self.h.recovery.phase,'pause')
        self.assertEqual(self.h.recovery.used,{1})
        self.assertFalse(self.h.route.recovery_reason)
        self.assertFalse(self.h.route.space.contacts)

    def test_frozen_camera_is_not_two_proven_failed_turns(self):
        for t in (.1,.3,.7,1.,1.4,1.6,2.3,2.6):
            self.frame(t,0)
        self.assertFalse(self.h.route.failed_scans)
        self.assertEqual(self.actions,['turn_right','turn_right'])
        self.assertEqual(self.h.route.reframes,0)

    def test_timeout_cannot_turn_a_repeated_capture_into_permission_to_save(self):
        self.frame(.1,0)
        for t in (10.2,10.4,10.8,11.3,12.5,12.9):
            self.frame(t,0)
        self.assertFalse(self.h.recovery.used or self.h.recovery.phase)
        self.assertNotIn('menu',self.actions)
        self.assertEqual(self.frame(13.2,1).action,'menu')

    def test_no_endless_retry_on_renewed_room_with_unresponsive_camera(self):
        self.h.recovery.used.add(1)
        for t in (.1,.3,10.2):
            seen=self.frame(t,0)
        self.assertEqual(self.h.retry_reason(seen,10.2),'route')
        self.h.resume_stage('route',13.2)
        for t in (13.3,13.5,23.4):
            seen=self.frame(t,1)
        self.assertFalse(seen.action or self.h.retry_reason(seen,23.4))
        self.assertTrue(self.h.recovery.halted)
        self.assertNotIn('menu',self.actions)

    def test_another_sword_cannot_grant_forward_progress(self):
        self.marker.return_value=('normal',610,254)
        self.frame(.1,0)
        self.assertEqual(self.frame(.3,1).action,'walk')
        original=self.h.route.door_id
        self.marker.return_value=('normal',760,160)
        self.frame(.7,2,shift=8)
        self.frame(1.,3,shift=8,dispatch=False)
        self.assertNotEqual(self.h.route.door_id,original)
        self.assertFalse(self.h.route.door_progress)
        self.assertIsNone(self.h.recovery.progress_at)

    def test_verified_reframe_rechecks_before_using_new_failed_scans(self):
        self.scan()
        route=self.h.route
        self.assertEqual(route.failed_scans,2)
        since=self.h.recovery.since
        # The 13f background trial measured +85 px after the left reframe.
        self.assertFalse(self.frame(2.2,1,shift=85).action)
        self.assertEqual((route.failed_scans,route.reframes,route.searches),(0,1,2))
        self.assertFalse(route.recovery_reason or route.door_progress)
        self.assertEqual(self.frame(2.5,2,shift=85).action,'turn_right')
        self.assertFalse(self.frame(2.9,3,shift=85).action)
        self.assertEqual(self.frame(3.2,4,shift=85).action,'turn_right')
        self.assertFalse(self.frame(3.6,5,shift=85).action)
        self.assertIn('转向',route.recovery_reason)
        self.assertEqual((route.failed_scans,route.reframes,route.searches),(2,1,4))
        self.assertEqual(self.h.recovery.since,since)
        self.assertEqual(self.frame(3.9,6,shift=85).action,'menu')
        self.assertEqual(self.actions,['turn_right']*2+['left']+['turn_right']*2+['menu'])

    def test_reappearing_mark_needs_two_frames_after_verified_reframe(self):
        self.scan()
        self.assertFalse(self.frame(2.0,1,shift=36).action)
        self.assertEqual(self.h.route.failed_scans,0)
        self.marker.return_value=('normal',610,205)
        self.assertFalse(self.frame(2.3,2,shift=36).action)
        self.assertIsNone(self.h.route.reframe_scan_end)
        self.assertEqual(self.frame(2.6,3,shift=36).action,'walk')
        self.assertEqual(self.actions,['turn_right','turn_right','left','walk'])

    def test_unposted_reframe_cannot_create_a_recheck(self):
        for i,t in enumerate((.1,.3,.7,1.,1.4,1.6)):
            self.frame(t,i,dispatch=i<5)
        self.assertEqual(self.actions,['turn_right','turn_right'])
        self.frame(2.2,1,shift=85,dispatch=False)
        self.assertIsNone(self.h.route.reframe_scan_end)
        self.assertEqual(self.h.route.reframes,0)
        self.assertFalse(self.h.route.recovery_reason)

    def test_changed_window_invalidates_the_pending_reframe(self):
        self.scan()
        self.h.route.window=53
        self.frame(2.2,1,shift=85)
        self.assertIsNone(self.h.route.reframe_scan_end)
        self.assertFalse(self.h.route.failed_scans or self.h.route.recovery_reason)
        self.assertEqual(self.actions,['turn_right','turn_right','left'])

    def test_background_mode_change_drops_old_camera_evidence(self):
        self.scan()
        self.h.route.background=False
        self.frame(2.2,1,shift=85,dispatch=False)
        self.assertIsNone(self.h.route.reframe_scan_end)
        self.assertFalse(self.h.route.failed_scans or self.h.route.recovery_reason)
        self.assertFalse(self.h.recovery.last)

    def test_recheck_cannot_reset_search_cap_or_add_an_extra_strafe(self):
        self.scan()
        route=self.h.route
        route.searches=59
        route.steps=60
        self.assertFalse(self.frame(2.2,1,shift=85).action)
        self.assertEqual(route.reframe_scan_end,60)
        self.assertEqual(self.frame(2.5,2,shift=85).action,'turn_right')
        self.assertFalse(self.frame(2.9,3,shift=85).action)
        self.assertIn('多次转向',route.recovery_reason)
        self.assertEqual((route.searches,route.reframes),(60,1))
        self.assertEqual(self.frame(3.2,4,shift=85).action,'menu')

    def test_low_confidence_lateral_match_cannot_clear_a_stall(self):
        self.scan()
        motion=self.h.route.motion
        observe=motion.observe
        def weak(*args,**kwargs):
            return observe(*args,**kwargs)._replace(flow_confidence=.79)
        with patch.object(motion,'observe',side_effect=weak):
            self.assertFalse(self.frame(2.2,1,shift=85).action)
        self.assertEqual(self.h.route.failed_scans,2)
        self.assertIsNone(self.h.route.reframe_scan_end)
        self.assertIn('转向',self.h.route.recovery_reason)

    def test_wrong_direction_does_not_erase_two_failures(self):
        self.scan()
        self.assertFalse(self.frame(2.2,1,shift=-85).action)
        self.assertEqual(self.h.route.failed_scans,2)
        self.assertIsNone(self.h.route.reframe_scan_end)
        self.assertIn('转向',self.h.route.recovery_reason)

    def test_unmeasured_turns_after_reframe_stop_at_two_without_faking_a_stall(self):
        self.scan()
        for t in (2.2,2.5,2.9,3.2,3.6,3.9,4.3):
            self.frame(t,1,shift=85)  # identical buffers cannot prove stationary yaw
        self.assertEqual(self.actions,['turn_right']*2+['left']+['turn_right']*2)
        self.assertFalse(self.h.route.failed_scans or self.h.route.recovery_reason)
        self.assertEqual((self.h.route.reframes,self.h.route.searches),(1,4))

    def renew_original_room(self):
        self.scan()
        self.assertFalse(self.frame(2.2,2).action)
        self.assertEqual(self.frame(2.5,3).action,'menu')
        self.stage.return_value=''
        context=('辉煌岁月层级',4)
        with (patch('hotel_resume.pause_choice',return_value=(context,(127,597))) as choose,
              patch('hotel_resume.renew',return_value=(1150,651)),
              patch('hotel_resume.weekly_overlay',return_value=None)):
            self.assertFalse(self.frame(3.1,4).action)
            save=self.frame(3.45,5)
            self.assertEqual((save.action,save.point),('click',(254,1194)))
            self.assertIn('保留进度',save.label)
            choose.return_value=None
            self.assertFalse(self.frame(4.85,6).action)
            self.assertIn('续订客房',self.frame(5.1,7).label)
            self.assertEqual(self.h.recovery.phase,'renew')
            self.stage.return_value='doors'
            self.marker.return_value=('normal',610,206)
            self.assertFalse(self.frame(6.6,8).action)
            self.assertFalse(self.frame(6.9,9).action)
            self.assertFalse(self.h.recovery.phase)
            self.assertEqual(self.h.route.confirmed_room,(1,12))
            self.assertFalse(self.h.route.space.contacts or self.h.route.space.bearings)

    def test_early_pause_saves_renews_and_reacquires_door_in_original_room(self):
        self.renew_original_room()
        self.assertFalse(self.frame(7.3,10).action)
        self.assertEqual(self.frame(7.55,11).action,'walk')
        self.assertEqual(self.actions,['turn_right','turn_right','left','menu','click','click','walk'])

    def test_marker_reappears_before_pause(self):
        self.scan()
        self.assertFalse(self.frame(2.25,1).action)
        self.marker.return_value=('normal',610,205)
        self.assertFalse(self.frame(2.5,2).action)
        self.assertFalse(self.h.route.recovery_reason)
        self.assertEqual(self.frame(2.7,3).action,'walk')
        self.assertNotIn('menu',self.actions)

    def test_same_door_after_renew_and_route_resume_cannot_repeat_the_save(self):
        # Use the real menu/return transitions and navigator rebuilds.
        # Seeing a crest again and walking into an unmarked opening
        # cannot by themselves establish that the character got closer.
        self.renew_original_room()
        recovery=self.h.recovery
        self.assertFalse(recovery.phase)
        for start,retry in ((7.3,'route'),(31.,'')):
            self.marker.return_value=('normal',525,112)
            self.frame(start,0)
            self.assertEqual(self.frame(start+.2,1).action,'walk')
            self.marker.return_value=None
            self.frame(start+.65,2)
            self.assertEqual(self.frame(start+.9,3).action,'walk')
            self.frame(start+2.3,4)
            self.assertEqual(self.frame(start+2.55,5).action,'back')
            self.assertIsNone(recovery.progress_at)
            seen=self.frame(start+21.,6)
            self.assertFalse(seen.action)
            self.assertTrue(recovery.halted)
            self.assertEqual(self.h.retry_reason(seen,start+21.),retry)
            if retry:self.h.resume_stage(retry,start+22.)
            self.assertIs(self.h.recovery,recovery)
            self.assertEqual(self.h.route.confirmed_room,(1,12))
        self.assertEqual((recovery.used,recovery.repeated,recovery.rechecked),({1},set(),{1}))
        self.assertEqual(self.actions.count('menu'),1)
        self.assertEqual(self.actions.count('click'),2)

    def test_close_door_is_checked_before_first_retreat_after_crossing(self):
        # The threshold faded, but the same crest comes back as the camera
        # settles. Do not spend a reverse step simply to start looking for it.
        self.marker.return_value=('normal',525,112)
        self.frame(.1,0)
        self.assertEqual(self.frame(.3,1).action,'walk')
        self.marker.return_value=None
        self.frame(.65,2)
        self.assertEqual(self.frame(.9,3).action,'walk')
        self.marker.return_value=('normal',516,87)
        self.assertFalse(self.frame(2.3,4,shift=10).action)
        self.assertFalse(self.frame(2.55,4,shift=10).action)
        route=self.h.route
        self.assertTrue(route.recover_at)
        self.assertFalse(self.frame(2.8,6,shift=12).action)
        self.assertFalse(route.recover_at or route.passage or route.door_progress)
        self.assertEqual((route.recoveries,route.reposition_steps),(1,0))
        self.assertFalse(self.frame(3.,7,shift=12).action)
        self.assertEqual(self.frame(3.3,8,shift=12).action,'walk')
        self.assertEqual(self.actions,['walk']*3)

    def test_frozen_view_after_crest_loss_cannot_walk_or_retreat(self):
        self.marker.return_value=('normal',525,112)
        self.frame(.1,0)
        self.assertEqual(self.frame(.3,1).action,'walk')
        self.marker.return_value=None
        for t in (.65,.9,1.2,1.8,2.2,2.55,2.95,3.4):
            self.assertFalse(self.frame(t,2).action)
        self.assertEqual(self.actions,['walk'])
        self.assertFalse(self.h.route.door_progress)

    def approach_and_cross(self,background):
        # Exercise the production ranker. A stronger second sword can also
        # change which of the two candidates comes first in the full scan.
        self.marker.side_effect=doorway
        self.h.route.background=self.cfg['background']=background
        start=[(525 if background else 584,112,False)]
        self.frame(.1,0,markers=start)
        self.assertEqual(self.frame(.3,1,markers=start).action,'walk')
        self.frame(.65,2)
        self.assertEqual(self.frame(.9,3).action,'walk')

    def reappearing_door(self,background,markers):
        self.approach_and_cross(background)
        route=self.h.route
        self.assertFalse(self.frame(2.3,4,shift=10,markers=markers).action)
        self.assertFalse(self.frame(2.55,5,shift=10,markers=markers).action)
        # A moving avatar alone is not a second view of the room.
        self.assertTrue(route.recover_at)
        self.assertFalse(self.frame(2.8,6,shift=12,markers=markers).action)
        self.assertFalse(route.recover_at or route.passage or route.door_progress)
        self.assertEqual((route.recoveries,route.reposition_steps),(1,0))
        self.assertFalse(self.frame(3.,7,shift=12,markers=markers).action)
        self.assertEqual(self.frame(3.3,8,shift=12,markers=markers).action,'walk')
        self.assertEqual(self.actions,['walk']*3)

    def test_close_door_reappears_beside_a_distant_door_before_retreat(self):
        self.reappearing_door(True,[(517,87,False),(945,211,True)])

    def test_partly_covered_close_door_is_rechecked_before_higher_scoring_remote_sword(self):
        self.reappearing_door(True,[(517,87,True),(945,211,False)])

    def test_foreground_rechecks_a_returned_close_door_before_backing_away(self):
        self.reappearing_door(False,[(576,87,False)])

    def test_competing_nearby_swords_do_not_cancel_a_bounded_detour(self):
        self.approach_and_cross(True)
        markers=[(517,87,False),(590,107,True)]
        self.assertFalse(self.frame(2.3,4,shift=10,markers=markers).action)
        self.assertIsNone(self.h.route.retreat_probe)
        self.assertEqual(self.frame(2.55,5,shift=10,markers=markers).action,'back')
        self.assertEqual(self.h.route.recoveries,0)

    def test_rejected_close_sword_cannot_be_recovered_from_second_place(self):
        self.approach_and_cross(True)
        read=self.text.words
        def blocked(img,left,top,right,bottom,*args):
            if left<517<right and top<112<bottom:return [('无尽战斗',517,112)]
            return read(img,left,top,right,bottom,*args)
        self.text.words=blocked
        markers=[(517,87,True),(945,211,False)]
        for i,t in enumerate((2.3,2.55,2.8),4):
            self.assertNotEqual(self.frame(t,i,shift=i,markers=markers).action,'walk')
            self.assertIsNone(self.h.route.retreat_probe)
            self.assertTrue(self.h.route.recover_at)

    def test_wrong_fraction_drops_early_request(self):
        self.scan()
        self.assertFalse(self.frame(2.25,1).action)
        self.text.number='1/8'
        self.assertFalse(self.frame(2.5,2).action)
        self.assertFalse(self.h.route.recovery_reason)
        self.text.number='1/12'
        self.assertFalse(self.frame(2.8,3).action)
        self.assertNotIn('menu',self.actions)

    def test_unposted_turn_and_interruption_never_authorize_pause(self):
        for i,t in enumerate((.1,.3,.7,1.,1.4,1.6)):
            self.frame(t,i,dispatch=False)
        self.assertFalse(self.h.route.failed_scans)
        self.assertFalse(self.h.route.recovery_reason)
        self.h.interrupt()
        self.assertFalse(self.frame(2.2,3).action)
        self.assertFalse(self.h.recovery.last)

    def blocked_steps(self,n):
        self.marker.return_value=('normal',580,215)
        for i in range(n):
            self.assertFalse(self.frame(i+.1,2*i).action)
            self.frame(i+.3,2*i+1)

    def test_exhausted_sidestep_limit_pauses_without_more_forward_input(self):
        self.blocked_steps(7)
        self.assertEqual(self.actions[:4],['walk']*4)
        self.assertEqual(len(self.actions),7)
        self.assertTrue(all(a in ('left','right') for a in self.actions[4:]))
        self.assertFalse(self.frame(7.1,14).action)
        self.assertTrue(self.h.route.recovery_reason)
        self.assertEqual(self.frame(7.3,15).action,'menu')

    def test_twice_blocked_on_verified_healing_table_never_interacts(self):
        with patch('hotel_route.healing_prompt',return_value=True):
            self.blocked_steps(4)
            self.assertEqual(self.actions,['walk','walk','right','right'])
            self.assertFalse(self.frame(4.1,8).action)
            self.assertIn('回血桌',self.h.route.recovery_reason)
            # Dedicated table corrections must not become door-leaf contacts.
            self.assertTrue(all(abs(c.x)<.01 for c in self.h.route.space.contacts))
            self.assertEqual(self.frame(4.3,9).action,'menu')
        self.assertNotIn('F',self.actions)

    def test_loss_at_a_confirmed_threshold_uses_recovery_only_after_local_attempts(self):
        self.marker.return_value=('normal',580,119)
        self.assertFalse(self.frame(.1,0).action)
        self.assertEqual(self.frame(.3,1).action,'walk')
        self.marker.return_value=None
        self.assertFalse(self.frame(.65,2).action)
        self.assertEqual(self.frame(.9,3).action,'walk')
        self.assertFalse(self.frame(1.4,4).action)
        self.assertFalse(self.h.route.recovery_reason)
        self.h.route.recoveries=2
        self.assertFalse(self.frame(2.35,5).action)
        self.assertIn('绕门',self.h.route.recovery_reason)
        self.assertEqual(self.frame(2.6,6).action,'menu')

    def test_door_leaf_with_and_without_spatial_planning(self):
        # Replay the same verified approach, crossing, three retreats and
        # failed right strafe. Do not inject pose, counters or a planned side.
        for enabled in (False,True):
            with self.subTest(enabled=enabled):
                self.h=Hotel()
                self.h.route.background=True
                self.actions=[]
                self.marker.return_value=('normal',525,112)
                stamps=(.1,.3,.65,.9,2.3,2.55,3.2,3.45,4.1,4.35,5.,5.25,5.9,6.15,6.8)
                plans=[]
                with (nullcontext() if enabled else patch.object(self.h.route.space,'detour',return_value=None)):
                    for i,t in enumerate(stamps):
                        if i==2:self.marker.return_value=None
                        with hotel_observation() as evidence:
                            self.frame(t,i)
                        if 'detour' in evidence:plans.append(evidence['detour'])
                self.assertEqual(self.actions,['walk','walk','back','back','back','right',
                                               'left' if enabled else 'right'])
                self.assertEqual(plans,['door_detour_right','door_detour_left'] if enabled else [])

    def test_remaining_navigation_budgets_use_the_same_verified_pause(self):
        for budget in ('steps','searches','threshold_turns'):
            with self.subTest(budget=budget):
                h=self.h=Hotel()
                h.route.background=True
                self.marker.return_value=None
                self.assertFalse(self.frame(.1,0).action)
                self.frame(.3,1,dispatch=False)
                setattr(h.route,budget,{'steps':46,'searches':60,'threshold_turns':9}[budget])
                if budget=='threshold_turns':
                    h.route.approaching=h.route.near_door=True
                    h.route.focus_kind='normal'
                centre=390 if budget=='threshold_turns' else None
                with patch('hotel_route.threshold_center',return_value=centre):
                    self.assertFalse(self.frame(.7,2).action)
                    self.assertTrue(h.route.recovery_reason)
                    self.assertEqual(self.frame(.95,3).action,'menu')


class RecoveryGuard(unittest.TestCase):
    def setUp(self):
        self.r=DoorRecovery()

    def watch(self,t,**overrides):
        args=dict(floor=3,verified=True,total_rooms=12,entry=('辉煌岁月层级',4),
                  stalled='侧移仍未对准')
        result=self.r.watch(now=t,**(args|overrides))
        return result.action if result else ''

    def test_early_pause_must_remain_verified(self):
        for changes in (dict(progress=True),dict(finishing=True),dict(stalled=''),
                        dict(stalled='另一个原因'),dict(verified=False),dict(floor=None),
                        dict(entry=('辉煌岁月层级',3)),dict(total_rooms=8)):
            with self.subTest(changes=changes):
                self.r=DoorRecovery()
                self.assertFalse(self.watch(1.))
                self.assertFalse(self.watch(1.2,**changes))
                self.assertFalse(self.watch(1.4))
                self.assertEqual(self.watch(1.6),'menu')

    def test_no_saving_on_unreadable_total_final_room_or_stale_sample(self):
        for values in (dict(total_rooms=None),dict(floor=12)):
            self.r=DoorRecovery()
            for t in (1.,1.3,2.):self.assertFalse(self.watch(t,**values))
        self.r=DoorRecovery()
        self.assertFalse(self.watch(1.))
        self.assertFalse(self.watch(3.5))
        self.assertEqual(self.watch(3.9),'menu')

    def test_early_recovery_does_not_raise_retry_limits(self):
        self.r.used.add(3)
        for t in (0.,.2,1.):self.assertFalse(self.watch(t))
        self.assertFalse(self.watch(1.6,approaching=True,progress=True,stalled=''))
        self.assertFalse(self.watch(2.,approaching=True))
        self.assertEqual(self.watch(2.4,approaching=True),'menu')
        self.r.record(2.4)
        self.assertEqual(self.r.repeated,{3})
        self.r.phase=''
        self.r.interrupt()
        for t in (4.,4.25,5.):self.assertFalse(self.watch(t,approaching=True))
        self.assertFalse(self.watch(25.,approaching=True))
        self.assertTrue(self.r.halted)
        self.assertEqual(self.r.retry_kind,'route')

    def test_marker_alone_does_not_rearm_recovery_after_renewal(self):
        self.r.used.add(3)
        for t in (0.,.4,1.,1.5,5.,15.,19.):
            self.assertFalse(self.watch(t,approaching=t<1.))
        self.assertFalse(self.watch(20.1,approaching=True))
        self.assertTrue(self.r.halted)
        self.assertFalse(self.r.repeated or self.r.last)

    def test_progress_before_interruption_cannot_authorize_second_pause(self):
        self.r.used.add(3)
        self.assertFalse(self.watch(1.,approaching=True,progress=True,stalled=''))
        self.r.interrupt()
        for t in (2.,2.3,2.6,22.5):
            self.assertFalse(self.watch(t,approaching=True))
        self.assertTrue(self.r.halted)
        self.assertFalse(self.r.repeated)

    def test_retry_classification_never_turns_battle_conflict_into_a_retry(self):
        self.assertEqual(self.r.retry_kind,'')
        self.r.used.add(3)
        self.assertFalse(self.watch(1.))
        self.assertFalse(self.watch(11.5))
        self.assertTrue(self.r.halted)
        self.assertEqual(self.r.retry_kind,'route')
        self.r.stop('恢复期间出现战斗，请手动核对进度')
        self.assertTrue(self.r.halted)
        self.assertEqual(self.r.retry_kind,'')

    def test_only_recognised_menu_timeouts_are_retryable(self):
        for phase in ('pause','save','tier','renew','unknown'):
            with self.subTest(phase=phase):
                r=DoorRecovery()
                r.phase=phase
                r.deadline=2.
                self.assertFalse(r.observe(None,None,None,'',3.).action)
                self.assertTrue(r.halted)
                self.assertEqual(r.retry_kind,'recovery' if phase!='unknown' else '')

    def test_persistent_weekly_overlay_remains_halted_until_supervised_retry(self):
        self.r.phase='save'
        self.r.deadline=8.
        self.r.weekly_closed=True
        with patch('hotel_resume.weekly_overlay',return_value=(640,550)):
            self.assertFalse(self.r.observe(RoomText(),None,None,'',2.).action)
        self.assertTrue(self.r.halted)
        self.assertEqual(self.r.retry_kind,'weekly_overlay')
