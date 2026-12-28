"""Offline Red Vine edge vetoes. Synthetic rows use the packaged vine_hud.npz."""
from contextlib import contextmanager
from itertools import count
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
import numpy as np
import win32con as wc

from screen import StaleFrame
from tests.test_ui_guard import CARDS, cards_frame
from tests.test_vine_focus import WindowFixture
from tests.test_vine_takeover import screen
from tests.test_vine_unselect import FakeClock,ScriptRun
from ui_guard import UI_TRACE
from vine import Vine,VinePlan,core,delayed_click_check,gray
from vine_rules import Choice
from vine_vision import BANK,hand_layout,hand_spacing,positions,read_hand,unraised_cards


def row(n=8,picked=(),*,wide=False):
    frame=cards_frame(n,dx=0,dy=0,pitch=0,picked=picked)
    if wide:
        # Shift just the physical border. All original rank, lift, and suit
        # matches still pass, so only the independent spacing check can veto.
        assert n==8
        for j,x in enumerate(positions(n)):
            if j not in picked:frame[537:650,x-12:x]=244
    return frame


def place(img,key):
    x,y=BANK['xy_'+key]
    h,w=BANK[key].shape
    img[y:y+h,x:x+w]=BANK[key][:,:,None]


class EdgeEvidence(TestCase):
    def test_known_layouts_and_drift_with_packaged_rank_templates(self):
        for n in (8,10):
            for dx,dy,pitch in ((0,0,0),(13,8,-1),(-11,-12,1),(2,12,1)):
                with self.subTest(n=n,dx=dx,dy=dy,pitch=pitch):
                    img=cards_frame(n,dx,dy,pitch)
                    evidence=hand_spacing(gray(img))
                    self.assertEqual((evidence.state,evidence.count),('aligned',n))
                    self.assertEqual(read_hand(img),CARDS[:n])

    def test_eight_visible_faces_are_not_an_eight_card_hand_when_lifted(self):
        for n,picks in ((10,(1,5)),(10,(0,9)),(8,(2,3)),(8,(2,3,4,5,6))):
            with self.subTest(n=n,picks=picks):
                img=row(n,picks)
                evidence=hand_spacing(gray(img))
                self.assertEqual(evidence.count,0)
                self.assertFalse(evidence.conflict)
                self.assertEqual(read_hand(img,allow_selected=True,known=CARDS[:n]),CARDS[:n])

    def test_a_changed_visible_raised_suit_blocks_a_retry_after_a_missed_click(self):
        for n in (8,10):
            with self.subTest(n=n),patch('vine.time',FakeClock()) as clock:
                cards=CARDS[:n]
                picks=(2,3)
                before=row(n,picks)
                after=before.copy()
                x=positions(n)[2]
                after[540:565,x+20:x+46]=(190,80,30)  # blue in place of red
                self.assertEqual(read_hand(before,allow_selected=True,known=cards),cards)
                self.assertNotEqual(read_hand(after,allow_selected=True,known=cards),cards)
                self.assertEqual(unraised_cards(after),cards[:2]+('?2','?3')+cards[4:])
                bot=ScriptRun(before,clock)
                def missed(bot,index):
                    bot.state=after
                def advance(t):
                    clock.now+=max(t,.8)
                bot.on_attempt=missed
                bot.pause=advance
                with self.assertRaisesRegex(core.BotError,'未继续'):
                    bot.set_selection(cards,picks,(2,))
                self.assertEqual(bot.retry_modes,[False])
                self.assertEqual(len(bot.sent),1)

    def test_readable_raised_rank_change_blocks_reuse_even_when_suit_is_hidden(self):
        new_cards=CARDS[:2]+('8R',)+CARDS[3:]
        with patch('tests.test_ui_guard.CARDS',new_cards):
            changed=row(10,(2,))
        self.assertFalse(read_hand(changed,allow_selected=True))
        self.assertEqual(read_hand(changed,allow_selected=True,known=new_cards),new_cards)
        self.assertFalse(read_hand(changed,allow_selected=True,known=CARDS))

    def test_dim_low_contrast_or_decorative_lines_cannot_veto(self):
        for kind in ('dark','washed','stripes','texture','fake_faces'):
            with self.subTest(kind=kind):
                img=row()
                band=img[510:660,300:995]
                if kind=='dark':band[:]=band//3
                elif kind=='washed':band[:]=220+band//10
                elif kind=='texture':
                    band[:]=np.random.default_rng(12).integers(0,255,band.shape,dtype=np.uint8)
                else:
                    band[:]=220 if kind=='stripes' else 45
                    for x in positions(10):
                        if kind=='stripes':img[510:660,x:x+3]=40
                        else:img[537:650,x:x+56]=230
                self.assertEqual(hand_spacing(gray(img)).state,'weak')

    def test_rules_cover_blocks_even_a_conflicting_row(self):
        for keys in (('board',),('rules',),('rules','board')):
            img=row(wide=True)
            for key in keys:place(img,key)
            self.assertEqual(hand_spacing(gray(img)).state,'overlay')
            self.assertFalse(read_hand(img))

    def test_missing_suit_cannot_be_reconstructed_from_combined_edges(self):
        img=row()
        x=positions()[3]
        img[572:617,x+19:x+56]=244
        self.assertEqual(hand_spacing(gray(img)).count,8)
        self.assertFalse(read_hand(img))

    def test_single_bright_margin_cannot_shift_the_whole_hand(self):
        img=row()
        x=positions()[3]
        img[537:650,x-12:x]=244
        self.assertFalse(hand_spacing(gray(img)).conflict)
        self.assertEqual(read_hand(img),CARDS[:8])

    def test_weak_edges_leave_strict_face_recognition_intact(self):
        img=row()
        for x in positions():img[628:648,x:x+56]=45
        self.assertFalse(hand_spacing(gray(img)).conflict)
        self.assertEqual(read_hand(img),CARDS[:8])

    def test_both_directions_of_counter_conflict(self):
        for n in (8,10):
            img=row(n)
            if n==10:place(img,'hand8')
            else:img[661:680,624:655]=45
            result=hand_spacing(gray(img))
            self.assertEqual((result.state,result.count),('count_conflict',n))

    def test_delayed_click_rejects_same_faces_with_different_borders(self):
        valid,conflict=row(),row(wide=True)
        self.assertEqual(read_hand(valid),read_hand(conflict))
        layout=hand_layout(gray(valid))
        self.assertEqual(layout,hand_layout(gray(conflict)))
        reason,retry=delayed_click_check(valid,conflict,tuple(2*v for v in layout.point(2)))
        self.assertIn('牌缝',reason)
        self.assertFalse(retry)


class BackgroundSpacing(WindowFixture):
    def setUp(self):
        super().setUp()
        self.bot=Vine(self.b,Mock(),VinePlan(cursor_sync=True),Mock())
        self.win.WindowFromPoint.return_value=2
        self.enterContext(patch('actions._attack_app_state',return_value=True))
        self.enterContext(patch('vine.time')).monotonic.side_effect=count(0,.12)
        self.b.raw()

    def verify(self,kind='offset_conflict'):
        trace=UI_TRACE.snapshot()[-1]
        self.assertEqual((trace['step'],trace['result']),('hand_edges',kind))
        self.win.SetForegroundWindow.assert_not_called()
        self.send.assert_not_called()
        self.assertTrue(all(c.args[0]==1 for c in self.win.PostMessage.call_args_list))

    def test_stable_mismatched_row_pauses_without_input_until_stopped(self):
        img=row(10)
        place(img,'hand8')
        self.b.cam.grab.return_value=img
        waits=[]
        def stop_during_pause(delay):
            if delay<3:return
            waits.append(delay)
            if len(waits)>=3:raise core.AbortRequested('F8')
        self.bot.pause=stop_during_pause
        with self.assertRaisesRegex(core.AbortRequested,'F8') as stopped:
            self.bot.run()
        self.assertTrue(stopped.exception.final)
        self.assertEqual(waits,[3,5,8])
        self.assertIn('10 张',str(self.bot.report.call_args_list))
        self.assertFalse(self.buttons())
        self.move.assert_not_called()
        self.verify('count_conflict')

    def test_stale_then_moving_margin_blocks_first_click(self):
        valid=row()
        self.b.cam.grab.side_effect=[valid,valid,StaleFrame(),row(wide=True)]
        with self.assertRaisesRegex(core.AbortRequested,'牌缝'):
            self.bot.set_selection(CARDS[:8],(),(2,))
        self.assertFalse(self.buttons())
        self.move.assert_not_called()
        self.verify()

    def test_retry_does_not_reuse_first_geometry(self):
        valid,conflict=row(),row(wide=True)
        self.b.cam.grab.side_effect=lambda _:valid if self.b.card_retry is None else conflict
        with self.assertRaisesRegex(core.AbortRequested,'牌缝'):
            self.bot.set_selection(CARDS[:8],(),(2,))
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        self.assertIsNone(self.b.card_retry)
        self.verify()

    def test_raised_face_changes_after_mouse_move_block_unselect(self):
        picks=(2,3)
        before=row(picked=picks)
        after=before.copy()
        x=positions(8)[2]
        after[540:565,x+20:x+46]=(190,80,30)
        self.b.cam.grab.return_value=before
        def post(h,message,*args):
            if message==wc.WM_MOUSEMOVE:self.b.cam.grab.return_value=after
        self.win.PostMessage.side_effect=post
        with self.assertRaisesRegex(core.BotError,'未继续'):
            self.bot.set_selection(CARDS[:8],picks,(2,))
        self.assertFalse(self.buttons())
        self.assertIsNone(self.b.vine_press_check)
        self.assertIsNone(self.b.card_retry)

    def test_hovered_last_card_keeps_its_slot_and_gets_one_press(self):
        for n in (8,10):
            with self.subTest(n=n):
                self.win.PostMessage.reset_mock()
                original=row(n)
                picked=row(n,(n-1,))
                hover=original.copy()
                x=positions(n)[-1]
                hover[526:663,x-7:x+83]=cv2.resize(original[537:652,x:x+76],(90,137))
                self.b.cam.grab.return_value=original
                def post(h,message,*args):
                    if message==wc.WM_MOUSEMOVE:self.b.cam.grab.return_value=hover
                    if message==wc.WM_LBUTTONUP:self.b.cam.grab.return_value=picked
                self.win.PostMessage.side_effect=post
                self.bot.set_selection(CARDS[:n],(),(n-1,))
                self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])

    def test_a_missed_toggle_gets_one_retry_unless_the_lift_arrives_during_hover(self):
        original,picked=row(),row(picked=(2,))
        for late in (False,True):
            with self.subTest(late=late):
                self.win.PostMessage.reset_mock()
                self.b.cam.grab.return_value=original
                def post(h,message,*args):
                    if self.b.card_retry and message==(wc.WM_MOUSEMOVE if late else wc.WM_LBUTTONUP):
                        self.b.cam.grab.return_value=picked
                self.win.PostMessage.side_effect=post
                self.bot.set_selection(CARDS[:8],(),(2,))
                self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP]*(1 if late else 2))
                self.assertIsNone(self.b.vine_press_check)

    def test_changed_selection_after_preview_prevents_submission_without_extra_ocr(self):
        picks=(2,3)
        original,picked=row(),row(picked=picks)
        self.bot.round,self.bot.read_levels,self.bot.levels=1,False,{}
        self.b.cam.grab.return_value=original
        def select(*args):
            self.b.cam.grab.return_value=picked
            return picked
        def post(h,message,*args):
            if message==wc.WM_MOUSEMOVE:self.b.cam.grab.return_value=original
        self.win.PostMessage.side_effect=post
        with (patch('vine.counters',return_value=(1,0,1000,1,3,12)),
              patch('vine.plan',return_value=('',Choice('成对',picks,100))),
              patch('vine.preview',return_value='成对') as preview,
              patch.object(self.bot,'set_selection',side_effect=select),
              self.assertRaisesRegex(core.AbortRequested,'未重复提交')):
            self.bot.play(original)
        self.assertFalse(self.buttons())
        self.assertEqual(preview.call_count,2)
        self.assertIsNone(self.b.vine_press_check)

    def test_final_recheck_after_preview_detects_visible_slot_drift(self):
        original=row()
        picks=(2,3)
        picked=row(picked=picks)
        conflict=row(picked=picks,wide=True)
        for img in (picked,conflict):
            self.assertEqual(read_hand(img,known=CARDS[:8],allow_selected=True),CARDS[:8])
        self.bot.round,self.bot.read_levels,self.bot.levels=1,False,{}
        self.b.cam.grab.side_effect=[original,original,picked,picked,conflict]
        with (patch('vine.counters',return_value=(1,0,1000,1,3,12)),
              patch('vine.plan',return_value=('',Choice('成对',picks,100))),
              patch('vine.preview',return_value='成对'),
              patch.object(self.bot,'set_selection',return_value=picked),
              self.assertRaisesRegex(core.AbortRequested,'牌缝')):
            self.bot.play(original)
        self.assertFalse(self.buttons())
        self.move.assert_not_called()
        self.verify()


class FinalPress(WindowFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch('actions._attack_app_state',return_value=True))
        self.locked=False
        @contextmanager
        def simulate_hook(*args,**kwargs):
            self.assertFalse(self.locked)
            self.locked=True
            try:yield lambda:self.locked
            finally:self.locked=False
        self.enterContext(patch('mouse_guard.protect',side_effect=simulate_hook))

    def test_post_move_recheck_holds_no_mouse_lock_and_never_replays_veto(self):
        for bg,sync,guard in ((False,False,False),(False,True,True),(True,False,False),
                              (True,False,True),(True,True,False),(True,True,True)):
            for valid in (False,True):
                with self.subTest(background=bg,sync=sync,guard=guard,valid=valid):
                    self.focus(2 if bg else 1)
                    self.b.cursor_sync=sync
                    self.b.mouse_guard=guard
                    self.b.raw()
                    self.win.PostMessage.reset_mock()
                    self.send.reset_mock()
                    def verify():
                        self.assertFalse(self.locked)
                        self.assertFalse(self.buttons())
                        self.send.assert_not_called()
                        return valid
                    self.b.vine_press_check=check=Mock(side_effect=verify)
                    self.b.click(self.point,entry_check=lambda:True)
                    check.assert_called_once()
                    self.assertEqual(len(self.buttons()),2 if bg and valid else 0)
                    self.assertEqual(self.send.call_count,2 if not bg and valid else 0)
                    self.assertFalse(self.locked)

    def test_slow_and_unavailable_frames_never_authorize_a_press(self):
        now=[0.]
        self.b.mouse_guard=True
        self.b.raw()
        with patch('coffee.time.monotonic',side_effect=lambda:now[0]):
            for slow in (False,True):
                def verify():
                    self.assertFalse(self.locked)
                    if not slow:raise StaleFrame()
                    now[0]+=.5
                    return True
                self.b.vine_press_check=check=Mock(side_effect=verify)
                self.assertFalse(self.b.click(self.point,entry_check=lambda:True))
                check.assert_called_once()
                self.assertFalse(self.buttons())
                self.assertFalse(self.locked)

    def test_user_motion_while_unlocked_leaves_user_cursor_and_does_not_reposition(self):
        self.b.mouse_guard=True
        self.b.raw()
        def verify():
            self.assertFalse(self.locked)
            self.win.GetCursorPos.return_value=(68,72)
            return True
        self.b.vine_press_check=verify
        self.assertFalse(self.b.click(self.point,entry_check=lambda:True))
        self.assertEqual(self.win.GetCursorPos(),(68,72))
        self.assertEqual(self.move.call_count,1)
        self.assertFalse(self.buttons())
