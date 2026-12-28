"""Offline WGC-style sequences. No real window, keystrokes or mouse events."""
import unittest
from unittest.mock import patch
import cv2
import numpy as np

from hotel_route import BATTLE_MARKERS, Route, T, floor_number
from hotel_resume import DoorRecovery


class RoomText:
    def __init__(self):
        self.number='1/12'
        self.blocked=set()

    def words(self,img,left,top,right,bottom,*args,**kwargs):
        if left==19 and top==95:
            return [(self.number,55,110)] if self.number else []
        return [('无尽战斗',x,258) for x in self.blocked if left<x<right and top<258<bottom]


def swords(xs):
    g=np.zeros((720,1280),np.uint8)
    t=next(t for kind,t in BATTLE_MARKERS if kind=='normal' and len(t)==26)
    text=T['battle_text']
    for x in xs:
        g[208:234,x-13:x+13]=t
        if x==675:g[208:215,x-8:x-4]=0
        u=x-text.shape[1]//2
        g[236:236+text.shape[0],u:u+text.shape[1]]=text
    return g


class BackgroundNavigation(unittest.TestCase):
    def setUp(self):
        self.route=Route()
        self.route.background=True
        self.route.client_size=(1920,1200)
        self.text=RoomText()
        self.texture()

    def see(self,t,g=None):
        if g is None:g=self.g
        return self.route.observe(cv2.cvtColor(g,cv2.COLOR_GRAY2BGR),g,'doors',t,self.text)

    def pair(self,t,g=None):
        self.assertFalse(self.see(t,g).action)
        return self.see(t+.2,g)

    def texture(self):
        rng=np.random.default_rng(42)
        self.g=cv2.resize(rng.integers(0,256,(180,320),dtype=np.uint8),(1280,720))

    def next_room(self,t):
        self.assertFalse(self.see(t,np.roll(self.g,80,axis=1)).action)
        self.g=np.roll(self.g,92,axis=1)
        return self.see(t+.2)

    def test_stronger_vetoed_sword_cannot_hide_other_normal_door(self):
        self.text.blocked={487}
        step=self.pair(0,swords((487,675)))
        self.assertEqual((step.action,step.point),('walk',(1350,442)))

    def test_all_visible_swords_vetoed_or_candidate_disappears(self):
        self.text.blocked={487,675}
        self.assertEqual(self.pair(0,swords((487,675))).action,'turn_right')
        self.text.blocked={487}
        self.assertFalse(self.see(.5,swords((487,675))).action)
        self.assertFalse(self.see(.7,swords((487,))).action)
        self.assertFalse(self.route.pending)

    def test_alternative_supply_crest_still_checks_merchant(self):
        self.text.number='3/12'
        self.text.blocked={487}
        read=self.text.words
        def labels(img,x,*rest):
            if x==25:return [('购买',612,220)]
            return read(img,x,*rest)
        self.text.words=labels
        def detect(*args,alternatives,**kwargs):
            alternatives.append(('supply',610,220))
            return 'normal',487,221
        with patch('hotel_route.doorway',side_effect=detect):
            self.assertEqual(self.pair(0.).action,'turn_right')
        self.assertTrue(self.route.inside_shop)

    def test_live_route_only_reaches_background_dispatch(self):
        from actions import DEFAULTS
        from worker import Worker
        self.text.blocked={487}
        frame=cv2.cvtColor(swords((487,675)),cv2.COLOR_GRAY2BGR)
        worker=Worker()
        worker.configure(dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,
                              hotel_claim=False,hotel_grapple=False,
                              assume_combat=True,background=True),True)
        observed=[]
        tries=iter(range(16))
        def observe(hotel,img,battle,v,cfg,now):
            hotel.stage='doors'
            observed.append((hotel.route.background,hotel.route.client_size))
            gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
            seen=hotel.route.observe(img,gray,'doors',now,self.text)
            clock.return_value+=.15
            return seen
        with (patch('worker.Capture') as cam,patch('worker.Vision'),
              patch('worker.w') as win,patch('worker.is_game',return_value=True),
              patch('worker.locate',return_value=1),patch('worker.read_only',return_value=False),
              patch('worker.CLOCK',return_value=1.) as clock,
              patch('worker.Guard.observe',return_value=None),
              patch('worker.Hotel.observe',observe),patch('worker.down',return_value=False),
              patch('worker.perform') as foreground,patch('worker.background_input',return_value=True) as back,
              patch.object(worker.exit,'wait',side_effect=lambda _:back.called or next(tries,None) is None)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            cam.return_value.grab.return_value=frame
            worker.loop()
        self.assertGreaterEqual(len(observed),2)
        self.assertTrue(all(bg and size==(1280,720) for bg,size in observed))
        foreground.assert_not_called()
        back.assert_called_once()
        self.assertEqual((back.call_args.args[1],back.call_args.args[2].point),('walk',(1350,442)))

    @patch('hotel_route.doorway',return_value=('normal',610,221))
    def test_takeover_full_fraction_and_impossible_change(self,detect):
        self.text.number='6/8'
        self.assertFalse(self.see(0.).action)
        self.text.number='6/12'
        self.assertFalse(self.see(.2).action)
        self.assertIsNone(self.route.confirmed_room)
        self.assertEqual(self.see(.4).action,'walk')
        self.route.record('walk',.4)
        self.assertEqual(self.route.confirmed_room,(6,12))
        for i,value in enumerate(('5/12','9/12','6/8','7/8','11/1','','8/12')):
            self.text.number=value
            self.assertFalse(self.see(1+i*.3).action)
            self.assertEqual(self.route.confirmed_room,(6,12))
            self.assertIsNone(self.route.observed_floor)
            self.assertEqual(self.route.steps,1)
        self.text.number='6/12'
        self.assertEqual(self.pair(4.).action,'walk')

    def test_blank_ocr_cannot_substitute_a_leading_digit_for_the_fraction(self):
        self.g.fill(0)
        self.text.number=''
        x,y=T['xy_floor1']
        digit=T['floor1']
        h,w=digit.shape
        self.g[y:y+h,x:x+w]=digit
        self.assertEqual(floor_number(self.g),1)
        self.assertIsNone(floor_number(self.g,with_total=True))
        self.assertFalse(self.pair(0.).action)
        self.assertIsNone(self.route.confirmed_room)
        self.assertIsNone(self.route.observed_floor)

    @patch('hotel_route.doorway',return_value=None)
    def test_alternating_room_totals_cannot_open_recovery_menu(self,detect):
        recovery=DoorRecovery()
        for i in range(48):
            self.text.number='2/8' if i%2 else '2/12'
            self.assertFalse(self.see(i/2).action)
            if i:self.assertIsNone(self.route.observed_floor)
            result=recovery.watch(self.route.observed_floor,True,i/2)
            self.assertFalse(result and result.action)
        self.assertIsNone(self.route.confirmed_room)

    @patch('hotel_route.doorway',return_value=('normal',610,221))
    def test_transient_next_room_does_not_replenish_budget(self,detect):
        self.assertEqual(self.pair(0.).action,'walk')
        self.route.record('walk',.2)
        self.route.steps=42
        self.text.number='2/12'
        self.assertFalse(self.see(.6).action)
        self.assertEqual((self.route.steps,self.route.floor),(42,1))
        self.text.number='1/12'
        self.assertEqual(self.pair(1.).action,'walk')
        self.assertEqual(self.route.steps,42)
        self.text.number='2/12'
        self.assertFalse(self.pair(1.6).action)
        self.assertEqual((self.route.steps,self.route.floor),(42,1))
        self.text.number='1/12'
        detect.return_value=('normal',580,120)
        self.assertEqual(self.pair(2.).action,'walk')
        self.assertTrue(self.route.record('walk',2.2))
        self.text.number='2/12'
        detect.return_value=('hard',610,220)
        self.assertEqual(self.next_room(2.6).action,'walk')
        self.assertEqual((self.route.steps,self.route.floor),(0,2))
        self.assertEqual(self.route.confirmed_room,(2,12))

    @patch('hotel_route.doorway',return_value=('normal',610,221))
    def test_battle_resets_door_not_denominator_then_two_new_frames(self,detect):
        self.text.number='9/12'
        self.assertEqual(self.pair(0.).action,'walk')
        self.assertTrue(self.route.record('walk',.2))
        self.route.interrupt()
        self.route.battle_seen(.8)
        self.text.number='1/8'
        self.assertFalse(self.see(1.).action)
        self.text.number='10/12'
        self.assertEqual(self.next_room(1.2).action,'walk')
        self.assertEqual(self.route.confirmed_room,(10,12))

    @patch('hotel_route.doorway',return_value=('normal',610,221))
    def test_stale_frame_and_client_resize_both_cancel_pending_movement(self,detect):
        self.assertFalse(self.see(0.).action)
        self.assertFalse(self.see(2.1).action)
        self.route.client_size=(2560,1440)
        self.assertFalse(self.see(2.3).action)
        self.assertEqual(self.see(2.6).action,'walk')

    @patch('hotel_route.doorway')
    def test_recorded_yaw_changes_next_command_only_when_background_moves(self,detect):
        self.texture()
        detect.return_value=('normal',790,220)
        move=self.pair(0.)
        self.assertEqual((move.action,move.point),('turn_right',(1640,440)))
        self.route.record(move.action,.2)
        # Marker and both halves of the scene slide by the same 50 pixels.
        detect.return_value=('normal',740,220)
        moved=np.roll(self.g,-50,axis=1)
        next_move=self.pair(.6,moved)
        self.assertEqual(next_move.action,'turn_right')
        self.assertGreater(next_move.point[0],1540)
        self.route.client_size=(1280,720)
        self.assertEqual(self.pair(1.,moved).point,(1540,440))

    @patch('hotel_route.doorway')
    def test_unrecorded_yaw_does_not_calibrate(self,detect):
        self.texture()
        detect.return_value=('normal',790,220)
        self.assertEqual(self.pair(0.).action,'turn_right')
        detect.return_value=('normal',740,220)
        moved=np.roll(self.g,-50,axis=1)
        self.assertEqual(self.pair(.6,moved).point,(1540,440))

    @patch('hotel_route.doorway')
    def test_idle_camera_and_wrong_way_marks_are_not_progress(self,detect):
        self.texture()
        detect.return_value=('normal',610,225)
        self.assertEqual(self.pair(0.).action,'walk')
        self.route.record('walk',.2)
        detect.return_value=('normal',600,190)
        self.assertEqual(self.pair(.5).action,'walk')
        self.assertFalse(self.route.door_progress)
        self.assertEqual(self.route.stalls,1)
        self.route.record('walk',.7)
        detect.return_value=('normal',590,215)
        self.assertEqual(self.pair(1.,np.roll(self.g,20,axis=1)).action,'walk')
        self.assertEqual(self.route.stalls,2)

    @patch('hotel_route.doorway')
    def test_four_pixel_bob_triggers_bounded_detour_then_tries_other_side(self,detect):
        self.texture()
        for i,y in enumerate((220,216,220,216,220)):
            detect.return_value=('normal',580,y)
            step=self.pair(i)
            self.assertEqual(step.action,'walk' if i<4 else 'right')
            self.assertFalse(self.route.door_progress)
            self.route.record(step.action,i+.2)
        self.assertEqual(self.pair(5.).action,'left')

    @patch('hotel_route.doorway')
    def test_repeated_loss_after_sent_walk_cannot_reset_stalls(self,detect):
        for i in range(3):
            detect.return_value=('normal',580,215)
            self.assertEqual(self.pair(i).action,'walk')
            self.route.record('walk',i+.2)
            detect.return_value=None
            self.assertFalse(self.see(i+.5).action)
        detect.return_value=('normal',580,215)
        self.assertEqual(self.pair(3.).action,'right')
        self.assertEqual(self.route.steps,3)

    @patch('hotel_route.doorway',return_value=('normal',580,219))
    def test_failed_side_survives_renewal_only_in_original_room(self,detect):
        self.assertEqual(self.pair(0.).action,'walk')
        self.route.approaching=True
        self.route.stalls=4
        self.route.last=None
        self.assertEqual(self.pair(.5).action,'right')
        self.route.record('right',.7)
        self.route.interrupt()
        self.route=self.route.renewed()
        self.route.background=True
        self.assertEqual(self.route.confirmed_room,(1,12))
        self.assertEqual(self.pair(1.5).action,'walk')
        self.route.approaching=True
        self.route.stalls=4
        self.route.last=None
        self.assertEqual(self.pair(2.).action,'left')
        self.route.stalls=0
        self.route.last=None
        detect.return_value=('normal',580,160)
        self.assertEqual(self.pair(2.5).action,'walk')
        self.assertTrue(self.route.record('walk',2.7))
        self.text.number='2/12'
        detect.return_value=('normal',580,219)
        self.assertEqual(self.next_room(3.).action,'walk')
        self.route.approaching=True
        self.route.stalls=4
        self.route.last=None
        self.assertEqual(self.pair(3.5).action,'right')


class BackgroundRecovery(unittest.TestCase):
    """Pause, background cursor revalidation, retry and renewal must agree."""
    def setUp(self):
        self.r=DoorRecovery()
        self.context=('辉煌岁月层级',4)
        self.img=np.zeros((720,1280,3),np.uint8)
        self.g=np.zeros((720,1280),np.uint8)
        self.number='2/12'

    def words(self,img,left,*args):
        difficulty=('辉煌岁月层级难度IV',109,222)
        return {18:[('暂停中',117,63),('进度',55,125),(self.number,61,148),difficulty],
                19:[(self.number,55,110)],24:[difficulty],27:[difficulty],
                22:[('继续',112,538),('保留进度',127,597),('退出战斗',127,656)]}.get(left,[])

    def watch(self,t,total=12):
        return self.r.watch(2,True,t,total_rooms=total,entry=self.context)

    def pause(self):
        self.assertIsNone(self.watch(0))
        self.assertFalse(self.watch(10).action)
        self.assertEqual(self.watch(10.3).action,'menu')
        self.r.record(10.3)

    def test_mismatched_room_cancels_escape_without_resetting_timer(self):
        self.assertIsNone(self.watch(0))
        self.assertFalse(self.watch(10).action)
        self.assertFalse(self.watch(10.3,8).action)
        self.assertEqual(self.r.total_rooms,12)
        self.assertFalse(self.watch(10.6).action)
        self.assertEqual(self.watch(10.9).action,'menu')

    def test_wrong_run_revokes_pause_button_cursor_wait_and_retry(self):
        self.pause()
        def see(t):return self.r.observe(self,self.img,self.g,'',t)
        self.number='2/8'
        for t in (11,11.3):self.assertFalse(see(t).action)
        self.number='2/12'
        self.assertFalse(see(11.6).action)
        self.assertEqual(see(11.9).point,(254,1194))
        self.assertTrue(self.r.still_valid(self,self.img))
        self.number='2/8'
        self.assertFalse(self.r.still_valid(self,self.img))
        self.number='2/12'
        self.assertTrue(self.r.still_valid(self,self.img))
        self.r.record(12)
        self.assertEqual(self.r.same_menu_point(self,self.img),(127,597))
        self.number='2/8'
        self.assertIsNone(self.r.same_menu_point(self,self.img))
        self.assertFalse(see(16).action)
        self.assertIsNone(self.r.menu_retry.point)

    def test_return_requires_two_matching_full_fractions(self):
        self.pause()
        self.r.context=self.context
        self.r.phase='renew'
        for t,value in ((11,'2/8'),(11.3,'2/8'),(11.6,'2/12'),(12,''),(12.3,'2/12')):
            self.number=value
            self.assertFalse(self.r.observe(self,self.img,self.g,'doors',t).action)
            self.assertEqual(self.r.phase,'renew')
        self.assertFalse(self.r.observe(None,self.img,self.g,'doors',12.4).action)
        self.assertFalse(self.r.observe(self,self.img,self.g,'doors',12.5).action)
        self.assertEqual(self.r.phase,'renew')
        self.assertFalse(self.r.observe(self,self.img,self.g,'doors',12.6).action)
        self.assertEqual(self.r.phase,'renew')
        self.g[280:331,530:611]=50
        self.assertFalse(self.r.observe(self,self.img,self.g,'doors',12.9).action)
        self.assertFalse(self.r.phase)
