import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from rotation_trial import (CENTERS, Rotation, TeamRotation, DetectiveRotation, LONGWIND,
                            active_slot, read_team, lit_skill, _icons, detective_resources)


class CinderellaTests(unittest.TestCase):
    def test_two_cycles_and_interrupt(self):
        from rotation_trial import CinderellaRotation,CINDERELLA
        r=CinderellaRotation(CINDERELLA)
        slot=1
        switches=[]
        bursts=[]
        for tick in range(900):
            now=tick/10
            if tick in (191,193,444):r.interrupt(now)
            key=r.observe(now,slot,True,True)
            if not key:continue
            if key.isdigit():
                slot=int(key)
                switches.append(slot)
            if key=='Q' and slot==1:bursts.append(now)
            r.sent(now,key)
        self.assertEqual(switches[:13],[4,2,4,3,2,1,3,4,2,4,3,2,1])
        self.assertGreaterEqual(len(bursts),2)
        self.assertGreater(bursts[1]-bursts[0],12.5)

    def test_shield_survives_measured_cast_animation(self):
        from rotation_trial import CinderellaRotation,CINDERELLA
        r=CinderellaRotation(CINDERELLA)
        r.step=1
        for t in (0,.1,.3):r.observe(t,4,True,True)
        self.assertEqual(r.observe(.4,4,True,True),'Q')
        r.sent(.4,'Q')
        r.hud_lost(.6)
        r.interrupt(3.6)
        r.observe(3.9,4,True,False)
        r.observe(4.0,4,True,False)
        r.observe(4.6,4,True,False)
        self.assertEqual(r.observe(4.7,4,True,False),'E')

    def test_first_combo_starts_after_movie_and_missed_taps_are_not_replayed(self):
        from rotation_trial import CinderellaRotation,CINDERELLA
        r=CinderellaRotation(CINDERELLA)
        r.step=6
        for t in (0,.1,1.):r.observe(t,1,True,True)
        self.assertEqual(r.observe(1.1,1,True,True),'Q')
        r.sent(1.1,'Q')
        r.hud_lost(1.5)
        r.interrupt(4.75)
        r.observe(5.,1,True,False)
        r.observe(5.2,1,True,False)
        self.assertEqual(r.observe(5.3,1,True,False),'tap')
        r.sent(5.3,'tap')
        for i in range(4):
            t=11+i*.45
            self.assertEqual(r.observe(t,1,False,False),'tap')
            r.sent(t,'tap')
        self.assertIsNone(r.observe(13.,1,False,False))

    def test_exhaustion_needs_both_hud_and_text_and_skips_both_visits(self):
        from rotation_trial import CINDERELLA,CinderellaRotation,exhausted_slot
        frame=np.zeros((720,1280,3),np.uint8)
        reader=Mock()
        reader.words.return_value=[]
        self.assertFalse(exhausted_slot(reader,frame,2))
        reader.words.return_value=[('角色已经力竭，无法继续战斗',642,104)]
        self.assertTrue(exhausted_slot(reader,frame,2))
        frame[:,:,2]=100
        self.assertFalse(exhausted_slot(reader,frame,2))
        r=CinderellaRotation(CINDERELLA)
        r.step,r.slot,r.target=2,4,2
        r.skip_exhausted(6)
        self.assertIsNone(r.target)
        self.assertEqual(r.step,3)
        self.assertEqual(r.advance(10),'3')
        self.assertEqual(r.advance(15),'1')
        self.assertEqual(r.switches,0)

    def test_maps_order_and_refuses_wrong_team(self):
        from rotation_trial import CinderellaRotation,CINDERELLA,TEAM
        with self.assertRaises(ValueError):CinderellaRotation(TEAM)
        r=CinderellaRotation(CINDERELLA[::-1])
        for t in (0,.1):r.observe(t,1,True,True)
        self.assertEqual(r.observe(.2,1,True,True),'4')


class DetectiveTests(unittest.TestCase):
    def test_bar_and_hint_both_required(self):
        f=np.zeros((720,1280,3),np.uint8)
        for x in range(533,605,12):f[642:646,x:x+6]=230
        f[654:659,533:747]=210
        self.assertEqual(detective_resources(f),(6,100,False))
        f[641:646,793:797]=190
        self.assertEqual(detective_resources(f),(6,100,True))
        f[654:659,723:747]=0
        self.assertFalse(detective_resources(f)[2])
        f[639:650,533:545]=0
        self.assertIsNone(detective_resources(f))

    def test_no_follow_up_on_one_empty_frame(self):
        r=DetectiveRotation()
        def step(t,fill):
            r.resources=(6,fill,fill==100)
            return r.observe(t,1,True,True)
        for t in (0,.1,.2):self.assertIsNone(step(t,100))
        self.assertEqual(step(.3,100),'holdE')
        r.sent(.3,'holdE')
        for t,fill in ((.7,0),(.8,100),(.9,0),(1.,0)):
            self.assertIsNone(step(t,fill))
        self.assertEqual(r.discharges,1)
        self.assertEqual(step(1.1,0),'Q')

    def test_no_repeat_on_unchanged_ammo_and_defense(self):
        r=DetectiveRotation()
        r.resources=(5,20,False)
        for t in (0,.1,.5):r.observe(t,1,True,False)
        self.assertEqual(r.observe(.6,1,True,False),'E')
        r.sent(.6,'E')
        self.assertIsNone(r.observe(1.2,1,True,False))
        self.assertEqual(r.shots,0)
        r.interrupt(1.3)
        self.assertIsNone(r.pending_shot)
        self.assertIsNone(r.resources)

    def test_team_sequences_are_distinct(self):
        r=DetectiveRotation(LONGWIND)
        first=(2,4,3,2,3,4,2,1,2,1)
        visits=first+(4,)+first+(4,)
        for n,slot in enumerate(visits[:-1]):
            now=20*n
            r.observe(now,slot,False,False)
            r.observe(now+.1,slot,False,False)
            self.assertEqual(r.observe(now+14,slot,False,False),str(visits[n+1]))
        self.assertEqual(DetectiveRotation().sequence,(1,2))

    def test_detective_prep_saves_charge_and_weekly_support_can_cast(self):
        r=DetectiveRotation(LONGWIND)
        r.step=7
        r.resources=(6,100,True)
        for t in (0,.1,.2,.3):self.assertIsNone(r.observe(t,1,True,True))
        self.assertEqual(r.observe(1,1,True,True),'2')
        r=DetectiveRotation()
        r.step=1
        for t in (0,.1,.8):self.assertIsNone(r.observe(t,2,True,True))
        self.assertEqual(r.observe(.9,2,True,True),'E')

    def test_unknown_slot_breaks_charge_confirmation(self):
        r=DetectiveRotation()
        r.resources=(6,100,True)
        for i,slot in enumerate((1,1,1,None,1,1)):
            self.assertIsNone(r.observe(i*.1,slot,True,True))
        self.assertEqual(r.observe(.6,1,True,True),'holdE')

    def test_clipped_gold_ray_trial_only(self):
        from combat import Guard
        g=Guard()
        def cue(y):
            f=np.array([.342,.796,.430,.051,.035,0.,.0393,1.31],dtype=np.float32)
            with patch('combat.star',return_value=(f,(595,y))), patch('combat.red_features',return_value=(None,())):
                return g.cue(None)
        self.assertEqual(cue(80),('',()))
        g.upper_ray=True
        self.assertEqual(cue(80),('guard',(595,80)))
        self.assertEqual(cue(320),('',()))

    def test_charge_cancel_joins_dispatcher(self):
        from tools.weekly_rotation_trial import Charge
        import threading
        started=threading.Event()
        def dispatch(h,action,seen,cfg,valid,shape):
            started.set()
            while valid():started.wait(.001)
            return False
        charge=Charge()
        charge.begin(dispatch,1,{},lambda:True,None)
        self.assertTrue(started.wait(1))
        charge.release()
        self.assertIsNone(charge.worker)
        self.assertFalse(charge.sent)


class TeamTests(unittest.TestCase):
    def test_icon_needs_shape_and_brightness(self):
        image=np.zeros((720,1280,3),np.uint8)
        icon=_icons()['15093']
        area=image[632:670,1111:1149]
        area[:]=icon[:,:,None]
        self.assertTrue(lit_skill(image,'1509','Q'))
        area[:]=icon[:,:,None]//2
        self.assertFalse(lit_skill(image,'1509','Q'))
        area[:]=255
        self.assertFalse(lit_skill(image,'1509','Q'))

    def test_saturated_scene_is_not_a_skill_ring(self):
        frame=np.zeros((720,1280,3),np.uint8)
        for colour in ((0,10,160),(0,0,40),(10,20,210)):
            frame[:]=colour
            for key in 'EQ':
                self.assertFalse(lit_skill(frame,'1509',key,use_ring=True))

    def test_clear_glyph_wins_over_saturated_or_neutral_environment(self):
        icon=_icons()['15093']
        for bg in ((0,12,160),(190,190,190)):
            frame=np.zeros((720,1280,3),np.uint8)
            frame[:]=bg
            for bright in (True,False):
                frame[632:670,1111:1149]=(icon if bright else icon//2)[:,:,None]
                self.assertEqual(lit_skill(frame,'1509','Q',use_ring=True),bright)
                self.assertEqual(lit_skill(frame,'1509','Q'),bright)

    def test_missing_ring_edge_is_not_a_button(self):
        frame=np.full((720,1280,3),110,np.uint8)
        yy,xx=np.ogrid[:720,:1280]
        radius=np.hypot(yy-651,xx-1130)
        frame[(radius>=16)&(radius<29)&((xx<=1130)|(yy>=651))]=(15,165,200)
        self.assertFalse(lit_skill(frame,'1509','Q',use_ring=True))

    def test_ready_skill_is_read_from_the_glow_ring(self):
        # An isolated, well-defined ring can support an unreadable glyph.
        image=np.zeros((720,1280,3),np.uint8)
        # A grey background, so a lit ring is the only saturated thing present.
        image[:,:]=110
        for key,(x,y) in (('E',(1202,589)),('Q',(1130,651))):
            self.assertFalse(lit_skill(image,'1509',key,use_ring=True),f'{key} must be dark on a flat frame')
        # Paint the ring band around the Q button in a saturated colour.
        hsv=np.zeros((720,1280,3),np.uint8)
        hsv[:,:,2]=110
        yy,xx=np.ogrid[0:720,0:1280]
        band=np.hypot(yy-651,xx-1130)
        hsv[(band>=16)&(band<29)]=(25,220,200)      # saturated, bright
        ringed=cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)
        self.assertTrue(lit_skill(ringed,'1509','Q',use_ring=True),'a lit ring must read as ready')
        self.assertFalse(lit_skill(ringed,'1509','E',use_ring=True),'the E ring is still dark')

    def test_start_with_shield_then_rotate(self):
        r=TeamRotation()
        def step(t,n):return r.observe(t,n,False,False)
        step(0,2)
        step(.1,2)
        self.assertEqual(step(.2,2),'3')
        for i,(n,target) in enumerate(((3,4),(4,2),(2,1),(1,3))):
            t=1+i*8
            step(t,n)
            step(t+.1,n)
            self.assertIsNone(step(t+.2,n))
            self.assertEqual(step(t+7,n),str(target))
        self.assertEqual(r.switches,4)

    def test_burst_survives_defense_and_cannot_be_recast(self):
        r=TeamRotation()
        r.opening=False
        def step(t):return r.observe(t,1,False,True)
        step(0)
        step(.1)
        self.assertIsNone(step(.6))
        r.interrupt(.7)
        step(1.1)
        self.assertIsNone(step(1.2))
        self.assertEqual(step(1.3),'Q')
        r.sent(1.4,'Q')
        r.interrupt(1.5)
        for t in (1.6,2.5,2.6,6.2,13.8):
            self.assertIsNone(step(t))
        self.assertEqual(step(14),'3')


class RotationTests(unittest.TestCase):
    @staticmethod
    def bright_ground(slot):
        # Pale stone fills part of every inactive rim. Only the enlarged
        # portrait has a white rim and lacks a dark number badge.
        image=np.full((720,1280,3),155,np.uint8)
        for i,((x,y),(dx,dy)) in enumerate(zip(CENTERS,((-7,18),(-7,18),(-9,15),(-7,17))),1):
            if i==slot:
                cv2.circle(image,(x,y),25,(210,220,255),4)
                continue
            cv2.ellipse(image,(x,y),(25,25),0,15,56,(80,90,95),5)
            cv2.rectangle(image,(x+dx-5,y+dy-5),(x+dx+5,y+dy+5),(20,24,30),-1)
            cv2.line(image,(x+dx,y+dy-4),(x+dx,y+dy+4),(150,185,205),1)
        return image

    def test_bright_ground_needs_one_white_rim_three_badges_and_four_distinct_faces(self):
        with patch('rotation_trial.read_team',return_value=LONGWIND) as team:
            for slot in range(1,5):
                with self.subTest(slot=slot):
                    image=self.bright_ground(slot)
                    self.assertEqual(active_slot(image),slot)
                    x,y=CENTERS[slot%4]
                    image[y+9:y+24,x-15:x]=155
                    self.assertIsNone(active_slot(image))
            for hidden in (None,LONGWIND[:3],(LONGWIND[0],)*4):
                team.return_value=hidden
                self.assertIsNone(active_slot(self.bright_ground(1)))

    def test_bright_ground_does_not_use_badge_absence_alone(self):
        with patch('rotation_trial.read_team',return_value=LONGWIND):
            image=self.bright_ground(1)
            cv2.circle(image,CENTERS[0],25,(155,155,155),5)
            self.assertIsNone(active_slot(image))
            image=self.bright_ground(1)
            cv2.circle(image,CENTERS[1],25,(210,220,255),4)
            self.assertIsNone(active_slot(image))
            image=self.bright_ground(1)
            image[619:,:]=0
            self.assertIsNone(active_slot(image))

    def test_clipped_or_unscaled_capture_cannot_identify_a_slot_or_roster(self):
        image=self.bright_ground(1)
        for invalid in (None,image[:640],image[::2,::2],image[:,:,0],image.astype(np.float32)):
            self.assertIsNone(active_slot(invalid))
            self.assertIsNone(read_team(invalid))

    def test_dark_scene_shifted_third_portrait(self):
        image=np.zeros((720,1280,3),np.uint8)
        cv2.circle(image,(151,657),25,(139,145,164),3)
        self.assertEqual(active_slot(image),3)
        image[:]=145
        self.assertIsNone(active_slot(image))

    def test_opening_animation_does_not_spend_retries(self):
        from tools import weekly_rotation_trial as trial
        route=Mock(epoch=0)
        route.reader.words.return_value=[]
        with (patch.object(trial.dv,'weekly_complete',side_effect=[False,True]),
              patch.object(trial.dv,'prompt',return_value=False),
              patch.object(trial,'Guard') as guard,
              patch.object(trial.cv2,'imwrite'),patch.object(trial,'note'),
              patch.object(trial.Rotation,'observe') as observe):
            guard.return_value.observe.return_value=('战斗中',(),'')
            trial.fight(route)
        observe.assert_not_called()
        route.attack.update.assert_not_called()

    def test_ambiguous_rims_do_not_count(self):
        for i,center in enumerate(CENTERS):
            image=np.zeros((720,1280,3),np.uint8)
            self.assertIsNone(active_slot(image))
            cv2.circle(image,center,25,(210,220,255),4)
            self.assertEqual(active_slot(image),i+1)
            cv2.circle(image,CENTERS[i-1],25,(210,220,255),4)
            self.assertIsNone(active_slot(image))

    def test_confirm_switch_and_defense_preemption(self):
        r=Rotation()
        def step(t,n):return r.observe(t,n,True,True)
        self.assertIsNone(step(0,4))
        self.assertIsNone(step(.1,4))
        self.assertEqual(step(.8,4),'E')
        self.assertIsNone(step(1,4))
        self.assertEqual(step(2.2,4),'Q')
        r.interrupt(3.6)
        self.assertIsNone(step(3.7,4))
        self.assertIsNone(step(3.8,4))
        self.assertEqual(step(4,4),'1')
        self.assertIsNone(step(4.2,1))
        self.assertEqual(r.switches,0)
        self.assertIsNone(step(4.3,1))
        self.assertEqual((r.slot,r.switches),(1,1))
        self.assertEqual(step(5.1,1),'E')

    def test_missed_switch_retries_then_falls_back(self):
        r=Rotation()
        actions=[r.observe(t,2,False,False) for t in (0,.1,4,4.5,6,8,10,12)]
        self.assertEqual([a for a in actions if a],['3']*3)
        self.assertTrue(r.fallback)
        self.assertEqual(r.switches,0)

    def test_unknown_and_manual_change(self):
        r=Rotation()
        for t,n in enumerate((1,1,None,None,None,1,1,4,4)):
            r.observe(t,n,False,False)
        self.assertEqual((r.slot,r.target,r.switches),(4,None,0))

    def test_trial_ends_before_input(self):
        from tools import weekly_rotation_trial as trial
        for complete in (True,False):
            route=Mock()
            with (patch.object(trial.dv,'weekly_complete',return_value=complete),
                  patch.object(trial.dv,'prompt',return_value=not complete),
                  patch.object(trial.cv2,'imwrite'),patch.object(trial,'note')):
                trial.fight(route)
            route.attack.release.assert_called_once()
            route.decline_weekly_reward.assert_called_once_with()
            route.attack.update.assert_not_called()
            route.click.assert_not_called()
            route.send.assert_not_called()

    def test_only_expected_boss(self):
        from tools.weekly_rotation_trial import boss_visible
        reader=Mock()
        for title,x,y,expected in [('生与死',641,29,True),('生与死',640,140,False),
                                   ('生与死',43,28,False),('其他',640,28,False)]:
            reader.words.return_value=[(title,x,y)]
            self.assertEqual(boss_visible(reader,None),expected)
