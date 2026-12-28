"""Background camera translation without borrowing displacement from the key."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from hotel_motion import DoorMotion, Feedback
from hotel_optics import Reading, _parallax_side, _wide_step
from hotel_spatial import RoomSpace
from tests.test_hotel_spatial import view, movement


CONTEXT=((2,12),42,(2560,1440))


def landmarks():
    return np.float32([(x,y) for x in (120,220,315,840,950,1070)
                       for y in (70,127,190,311)])


def reframe(a,b,*,move='left',name='reframe',background=True,dt=.9,window=42,room=3):
    m=DoorMotion()
    m.observe(a,0.,background=background,room=(3,12,0),window=42)
    m.record(move,.5,name=name)
    return m.observe(b,dt,background=background,room=(room,12,0),window=window)


class DirectionOnly(unittest.TestCase):
    def test_symmetric_parallax_supplies_only_a_sign(self):
        p=landmarks()
        for sign,side in ((1,'left'),(-1,'right')):
            q=p.copy()
            q[:,0]+=sign*np.where(p[:,0]<640,125,45)
            self.assertEqual(_parallax_side(p,q),side)
            with patch('hotel_optics._matches',return_value=(p/4,q/4)):
                read=_wide_step(view()[:360,:640],view(1)[:360,:640],None)
            self.assertEqual(read,Reading(side_direction=side))

    def test_ambiguous_or_unsupported_direction_is_unknown(self):
        p=landmarks()
        for left,right,vertical in ((45,45,0),(90,-45,0),(125,45,12),
                                    (125,0,0),(180,20,0),(9,3,0)):
            q=p.copy()
            q[:,0]+=np.where(p[:,0]<640,left,right)
            q[:,1]+=vertical
            self.assertFalse(_parallax_side(p,q))
        q=p.copy()
        q[:,0]+=np.where(p[:,0]<640,100,40)
        self.assertFalse(_parallax_side(p[9:],q[9:]))
        narrow=p[:,0]<640
        p[narrow,1]=q[narrow,1]=99
        self.assertFalse(_parallax_side(p,q))

    def test_only_same_window_fresh_background_reframe_can_consume_sign(self):
        with patch('hotel_motion._motion',return_value=None), \
             patch('hotel_optics.Optics.measure',return_value=Reading(side_direction='left')):
            a,b=view(),view(2)
            fb=reframe(a,b)
            self.assertEqual(fb.side_direction,'left')
            self.assertFalse(fb.still or fb.optical or fb.progress or fb.calibrated)
            self.assertFalse(fb.flow_dx or fb.flow_spread or fb.flow_confidence)
            self.assertIsNone(fb.yaw_deg)
            for change in (dict(window=99),dict(room=4),dict(move='right'),dict(move='turn_left'),
                           dict(background=False),dict(name='normal'),dict(dt=1.7),dict(dt=.51)):
                self.assertFalse(reframe(a,b,**change).side_direction)

    def test_direction_without_scale_discards_old_position_and_contacts(self):
        s=RoomSpace()
        s.observe(view(),0.,CONTEXT,Feedback())
        s.record('left',.2,1)
        s.observe(view(1),.5,CONTEXT,movement('left',40))
        s.record('walk',.75,1)
        s.observe(view(2),1.,CONTEXT,movement('walk',still=True))
        self.assertTrue(s.distance and s.contacts)
        s.observe(view(3),1.3,CONTEXT,Feedback(side_direction='left'))
        self.assertFalse(s.distance or s.contacts or s.positions or s.turns)


class FineApproach(unittest.TestCase):
    def run_step(self,*,background=True,move='walk',duration=920,kind='normal',
                 point=(496,241),refined=None,original=None):
        m=DoorMotion()
        m.observe(view(),0.,background=background,room=(2,12,1),kind='normal',point=(521,258))
        m.record(move,.95,name='normal',duration_ms=duration)
        with patch('hotel_motion._motion',return_value=None), \
             patch('hotel_optics._lk',return_value=None), \
             patch('hotel_optics._wide_step',side_effect=[original,refined]) as step:
            fb=m.observe(view(2,70),1.28,background=background,room=(2,12,1),kind=kind,point=point)
        return fb,step

    def test_refine_only_a_large_verified_delivery(self):
        good=Reading('sift',dx=1.,dy=-2.,spread=181.,confidence=.84)
        fb,step=self.run_step(refined=good)
        self.assertEqual(step.call_count,2)
        self.assertTrue(step.call_args.kwargs['detail'])
        self.assertTrue(fb.progress)
        self.assertEqual(fb.flow_spread,181.)
        self.assertEqual(self.run_step(original=good)[1].call_count,1)
        for change in (dict(background=False),dict(move='left'),dict(duration=120),
                       dict(kind='hard'),dict(point=(520,256)),dict(point=(401,224)),
                       dict(duration=1250)):
            fb,step=self.run_step(refined=good,**change)
            self.assertEqual(step.call_count,1)
            self.assertFalse(fb.progress or fb.optical)

    def test_refinement_cannot_rescue_low_confidence_or_nonexpansion(self):
        good=Reading('sift',dx=1.,dy=-2.,spread=181.,confidence=.84)
        for change in (dict(confidence=.79),dict(spread=301),dict(dx=150),
                       dict(spread=-181),dict(source='lk'),dict(yaw_deg=3.),dict(dy=80.)):
            fb,_=self.run_step(refined=good._replace(**change))
            self.assertFalse(fb.progress or fb.optical)

    def test_neither_one_wall_nor_a_camera_jump_can_establish_a_step(self):
        p=landmarks()
        a,b=view()[:360,:640],view(1)[:360,:640]
        for both in (True,False):
            q=p+(p-(640,360))*.21
            if not both:q[p[:,0]<640]=p[p[:,0]<640]
            with patch('hotel_optics._matches',return_value=(p/2,q/2)):
                result=_wide_step(a,b,None,detail=True)
            if both:self.assertAlmostEqual(result.spread,176.4,delta=.5)
            else:self.assertIsNone(result)


class TableRoute(unittest.TestCase):
    def setUp(self):
        from tests import test_hotel_route_recovery as recovery
        self.flow=f=recovery.RecoveryFlow()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.enterContext(patch('hotel_route.healing_prompt',return_value=True))
        f.blocked_steps(2)
        self.route=f.h.route

    def test_only_right_step_is_planned_and_only_after_two_checks(self):
        from ui_guard import hotel_observation
        with hotel_observation() as report:
            self.assertFalse(self.flow.frame(2.1,4).action)
            self.assertNotIn('detour',report)
            self.assertEqual(self.flow.frame(2.3,5).action,'right')
            self.assertEqual(report.get('detour'),'door_detour_right')
        self.assertEqual(self.flow.actions,['walk','walk','right'])

    def test_two_right_contacts_block_the_step_and_trigger_existing_recovery(self):
        from hotel_spatial import Contact
        from ui_guard import hotel_observation
        f=self.flow
        self.assertFalse(f.frame(2.1,4).action)
        r=self.route
        r.space.contacts.extend(Contact(r.door_id,1,0,t,.90,1,0) for t in (1.1,1.6))
        self.assertEqual(r.space.detour(2.1,r.door_id,0,'right').side,'left')
        self.assertFalse(r.space.detour(2.1,r.door_id,0,'right',right_first=True).path)
        with hotel_observation() as report:
            self.assertFalse(f.frame(2.3,5).action)
            self.assertIn('回血桌右侧',r.recovery_reason)
            self.assertNotIn('detour',report)
            self.assertEqual(f.frame(2.6,6).action,'menu')
        self.assertEqual(f.actions,['walk','walk','menu'])

    def test_missing_map_retains_right_fallback_without_spatial_trace(self):
        from ui_guard import hotel_observation
        f=self.flow
        self.route.space.reset()
        with hotel_observation() as report:
            self.assertFalse(f.frame(2.1,4).action)
            self.assertEqual(f.frame(2.3,5).action,'right')
            self.assertNotIn('detour',report)
        self.assertEqual(f.actions,['walk','walk','right'])


@unittest.skipUnless(os.environ.get('OKSP_POSE14_REPLAY'),'optional local dev14a JPEG archive')
class Archived14a(unittest.TestCase):
    """Original gray frames, door centres and key durations from supervised.txt."""
    def image(self,n):
        file=Path(os.environ['OKSP_POSE14_REPLAY'])/f'door-{n:05d}.jpg'
        bgr=cv2.imdecode(np.frombuffer(file.read_bytes(),np.uint8),cv2.IMREAD_COLOR)
        return cv2.cvtColor(bgr,cv2.COLOR_BGR2GRAY)

    def test_room_three_reframe_proves_direction_but_not_distance(self):
        a=self.image(2691)
        for end in (2697,2699,2703):
            fb=reframe(a,self.image(end),dt=(end-2691)/10.)
            self.assertEqual(fb.side_direction,'left')
            self.assertFalse(fb.optical or fb.flow_dx or fb.invalidated or fb.still)
            self.assertIsNone(fb.yaw_deg)

    def test_two_room_two_sequences_keep_three_measured_steps(self):
        for frames in ([(1793,534,271,0),(1805,521,258,921),(1819,496,241,922),
                        (1821,496,241,0),(1833,455,218,921)],
                       [(2242,534,271,0),(2254,521,258,922),
                        (2268,496,241,911),(2282,455,218,923)]):
            s=RoomSpace()
            m=DoorMotion()
            for n,x,y,ms in frames:
                now=n/10.
                img=self.image(n)
                if ms:
                    m.record('walk',now-.32,name='normal',duration_ms=ms)
                    s.record('walk',now-.32,1)
                fb=m.observe(img,now,room=(2,12,1),kind='normal',point=(x,y),
                             background=True,window=42,size=(2560,1440))
                s.observe(img,now,CONTEXT,fb)
                s.remember(1,('normal',x,y))
                if ms:
                    self.assertTrue(fb.progress,n)
                    self.assertEqual(fb.optical,'sift')
                    self.assertGreaterEqual(fb.flow_confidence,.80)
                    self.assertTrue(120<fb.flow_spread<=300)
            self.assertTrue(14<s.distance<17)
            self.assertFalse(s.contacts)
            self.assertIsNone(s.project(1))

    def test_unknown_long_step_does_not_authorize_progress(self):
        for first,end,room,kind,old,new in (
                (1035,1049,1,'normal',(618,259),(610,228)),
                (3027,3044,3,'supply',(619,263),(613,252)),
                (3062,3075,3,'supply',(604,224),(585,163))):
            m=DoorMotion()
            m.observe(self.image(first),0.,room=(room,12,1),kind=kind,point=old,background=True)
            m.record('walk',.94,name=kind,duration_ms=922)
            fb=m.observe(self.image(end),1.36,room=(room,12,1),kind=kind,point=new,background=True)
            self.assertFalse(fb.progress or fb.optical or fb.side_direction)

    def test_room_four_blocked_walks_leave_two_contacts_until_unresolved_table_strafe(self):
        s=RoomSpace()
        m=DoorMotion()
        context=((4,12),42,(2560,1440))
        for n,move,expected in ((3113,'',0),(3126,'walk',1),(3128,'',1),
                                (3141,'walk',2),(3144,'',2),(3154,'right',0)):
            now=n/10.
            img=self.image(n)
            if move:
                table=move=='right'
                m.record(move,now-.32,name='sidestep_table_right' if table else 'hard',
                         duration_ms=201 if table else 921)
                s.record(move,now-.32,0 if table else 1)
            fb=m.observe(img,now,room=(4,12,1),kind='hard' if move!='right' else '',
                         point=(600,212) if move!='right' else None,background=True,window=42)
            s.observe(img,now,context,fb)
            self.assertEqual(len(s.contacts),expected)
            if move=='walk':self.assertTrue(fb.stale_walk and s.stationary)
            if expected==2:self.assertIsNotNone(s.detour(now,1,0,'right'))
        self.assertEqual(s.distance,0)
        self.assertIsNone(s.detour(now,1,0,'right'))

    def test_14a_b_table_ocr_plans_only_the_delivered_right_step(self):
        from contextlib import chdir
        import tempfile
        from hotel_route import Route
        from ui_guard import hotel_observation
        from vision import Vision
        source=Path(os.environ['OKSP_POSE14_REPLAY']).resolve()
        other=source.parent/'live-trial14b-elite-021543'
        if not other.is_dir():self.skipTest('optional 14b capture archive')
        folder=self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(folder))
        self.enterContext(patch.dict(os.environ,{'LOCALAPPDATA':folder}))
        reader=Vision()
        for archive,frames in (
                (source,[(3110,0),(3113,921),(3126,0),(3128,921),(3141,0),(3144,201),(3154,0)]),
                (other, [(2320,0),(2323,911),(2336,0),(2340,923),(2353,0),(2356,190),(2365,0)])):
            r=Route()
            r.background=True
            r.client_size=(2560,1440)
            r.window=42
            steps=[]
            for i,(n,ms) in enumerate(frames):
                data=(archive/f'door-{n:05d}.jpg').read_bytes()
                img=cv2.imdecode(np.frombuffer(data,np.uint8),cv2.IMREAD_COLOR)
                gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
                with hotel_observation() as report:
                    seen=r.observe(img,gray,'doors',n/10,reader)
                    self.assertEqual(report.get('detour'),'door_detour_right' if i==5 else None)
                self.assertEqual(bool(seen.action),bool(ms))
                if i in (4,5):
                    self.assertEqual(r.confirmed_room,(4,12))
                    self.assertEqual(len(r.space.contacts),2)
                    self.assertEqual(r.last[0],'sidestep_table_hard')
                if ms:
                    steps.append(seen.action)
                    r.move_ms=ms
                    self.assertTrue(r.record(seen.action,n/10+ms/1000))
            self.assertEqual(steps,['walk','walk','right'])
            self.assertFalse(r.space.contacts)
