"""Offline background menu, settlement and shifted Red Vine regression tests."""
import json
from itertools import count
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

import numpy as np
import win32con as wc

import daily
from affairs import CoffeeInputBusy
from diagnostics import build_diagnostics
from screen import StaleFrame
from tests.test_vine_focus import WindowFixture
from tests.test_vine_takeover import screen, TimedRun
from ui_guard import ClickHistory, StableRegion, UI_TRACE, trace_ui
from vine import ResumablePageChange, Vine, VinePlan, core, delayed_click_check, gray, stage
from vine_vision import BANK, RANK_TEMPLATES, RAISED_RANKS, hand_layout, positions, read_hand


class MenuState(TestCase):
    def test_three_visits_to_pair_require_progress(self):
        history=ClickHistory()
        for op in ('open','close')*3:
            self.assertFalse(history.blocked(op))
            history.record(op)
        self.assertTrue(history.blocked('open'))
        self.assertFalse(history.blocked('next'))
        history.reset()
        self.assertFalse(history.blocked('open'))
        for _ in range(3):history.record('close')
        self.assertTrue(history.blocked('close'))

    def test_drift_epoch_resize_and_frozen_stamp(self):
        stable=StableRegion(.2)
        roi=np.full((20,80),120,np.uint8)
        self.assertFalse(stable.ready(roi,0))
        self.assertFalse(stable.ready(roi+3,.12))
        self.assertFalse(stable.ready(roi+6,.24))
        self.assertTrue(stable.ready(roi+6,.47))
        self.assertFalse(stable.ready(roi+6,.47))
        self.assertFalse(stable.ready(roi+6,.73,key='other'))
        self.assertFalse(stable.ready(roi[:,1:]+6,.98,key='other'))
        self.assertFalse(stable.ready(None,1.4))
        self.assertFalse(stable.ready(roi,1.5))

    def test_only_fixed_labels_in_diagnostic_archive(self):
        self.addCleanup(UI_TRACE.clear)
        UI_TRACE.clear()
        trace_ui('daily','bill','UID 110000005')
        trace_ui('hotel','settle','verified',elapsed_ms=200,score=.954321)
        with tempfile.TemporaryDirectory() as tmp:
            dest=build_diagnostics(Path(tmp)/'trace.zip',logs_dir=tmp,cfg={})
            with ZipFile(dest) as f:
                rows=json.loads(f.read('manifest.json'))['ui_trace']
                self.assertEqual(len(rows),1)
                self.assertEqual((rows[0]['score'],rows[0]['elapsed_ms']),(.9543,200))
                self.assertFalse(any(x.endswith(('.jpg','.png')) for x in f.namelist()))
        for _ in range(105):trace_ui('daily','bill','timeout')
        self.assertEqual(len(UI_TRACE.snapshot()),100)

    def test_daily_waits_for_balance_and_two_independent_reads(self):
        route=daily.Route.__new__(daily.Route)
        route.epoch=0
        route.shape=(1280,720)
        route.valid=lambda:True
        route.wait=Mock()
        stamps=iter((0.,.12,.24,.36,.48,.60,.72,.84,.96))
        route.stamp=0.
        def frame():
            route.stamp=next(stamps)
            img=np.full((720,1280,3),int(route.stamp*120),np.uint8)
            daily.dv.claim_balance(img)[:]=60 if route.stamp<.24 else 90
            return img
        route.frame=frame
        read=Mock(return_value=90)
        with patch('daily.clock',side_effect=lambda:route.stamp):
            self.assertEqual(route.stable(read,'unverified',still=daily.dv.claim_balance),90)
        self.assertEqual(route.stamp,.60)
        self.assertEqual(read.call_count,2)

    def test_daily_cancel_during_balance_animation_never_reads_or_pays(self):
        route=daily.Route.__new__(daily.Route)
        route.stop=Mock()
        route.stop.wait.return_value=True
        route.epoch=0
        route.stamp=0.
        route.frame=Mock(return_value=np.zeros((720,1280,3),np.uint8))
        route.click=Mock()
        read=Mock()
        with patch('daily.down',return_value=False),self.assertRaisesRegex(RuntimeError,'已停止日常'):
            route.stable(read,'unverified',still=daily.dv.claim_balance)
        read.assert_not_called()
        route.stop.wait.assert_called_once_with(.13)
        route.click.assert_not_called()

    def test_late_capture_after_deadline_cannot_confirm_daily_bill(self):
        route=daily.Route.__new__(daily.Route)
        route.epoch=0
        route.shape=(1280,720)
        route.stamp=0.
        route.valid=lambda:True
        route.wait=Mock()
        stamps=iter((0.,.25,9.))
        def capture():
            route.stamp=next(stamps)
            return np.full((720,1280,3),155,np.uint8)
        route.frame=capture
        with (patch('daily.clock',side_effect=lambda:route.stamp),
              self.assertRaisesRegex(RuntimeError,'unverified')):
            route.stable(lambda img:60,'unverified',timeout=7,still=daily.dv.claim_balance)


CARDS=tuple('AB KY TR TG 8R 7G 5R 3B 4R 2G'.split())


def cards_frame(n,dx=13,dy=8,pitch=-1,picked=()):
    labels=['table','wax','play' if picked else 'empty']
    if n==8:labels.append('hand8')
    frame=screen(*labels)
    colors={'Y':(0,140,200),'R':(0,0,190),'G':(100,170,25),'B':(190,80,30)}
    for j,left in enumerate(positions(n)):
        x=left+dx+j*pitch
        rank,suit=CARDS[j]
        if j in picked:
            frame[496+dy:521+dy,x:x+54]=240
            t=next(t[1] for name,t in RAISED_RANKS if name==rank)
            frame[482+dy:482+dy+t.shape[0],x-28:x-28+t.shape[1]]=t[:,:,None]
            continue
        frame[537+dy:650+dy,x:x+56]=244
        t=next(t for name,t in RANK_TEMPLATES if name==rank)
        frame[541+dy:562+dy,x+2:x+24]=t[:,:,None]
        frame[572+dy:617+dy,x+19:x+56]=colors[suit]
    return frame


class ShiftedHands(TestCase):
    def test_partial_and_full_rules_sheet_never_authorize_underlying_cards(self):
        for keys in (('board',),('rules',),('rules','board')):
            with self.subTest(keys=keys):
                img=cards_frame(8)
                for key in keys:
                    x,y=BANK['xy_'+key]
                    h,w=BANK[key].shape
                    img[y:y+h,x:x+w]=BANK[key][:,:,None]
                self.assertNotEqual(stage(gray(img)),'table')
                self.assertFalse(read_hand(img))
                slot=hand_layout(gray(img)).point(3)
                self.assertTrue(delayed_click_check(img,img,tuple(2*v for v in slot))[0])
                if len(keys)==2:
                    self.assertEqual(delayed_click_check(img,img,(1278,1294)),('',False))

    def test_expected_card_count_must_match_current_table(self):
        for n,expected in ((8,10),(10,8)):
            with self.subTest(n=n):
                self.assertFalse(read_hand(cards_frame(n),allow_selected=True,known=CARDS[:expected]))

    def test_rank_consensus_and_correct_click_offset(self):
        for n in (8,10):
            with self.subTest(size=n):
                before=cards_frame(n)
                after=cards_frame(n,picked=(3,))
                layout=hand_layout(gray(before))
                expected=(positions(n)[3]+10+(36 if n==8 else 29),596)
                self.assertEqual(layout.point(3),expected)
                self.assertEqual(read_hand(before),CARDS[:n])
                bot=TimedRun(before,after)
                bot.set_selection(CARDS[:n],(),(3,))
                self.assertEqual(bot.clicks,[expected])

    def test_unknown_face_and_old_layout_cannot_authorize(self):
        original=cards_frame(8)
        shifted=cards_frame(8,dx=-8)
        slot=hand_layout(gray(original)).point(2)
        reason,retry=delayed_click_check(original,shifted,tuple(2*v for v in slot))
        self.assertTrue(reason)
        self.assertFalse(retry)
        x=positions(8)[4]+9
        original[541:576,x:x+26]=255
        self.assertFalse(read_hand(original))

    def test_partial_or_nonuniform_rank_row_is_not_used_to_guess_slots(self):
        shifted=cards_frame(8)
        shifted[528:574,500:940]=0
        self.assertFalse(hand_layout(gray(shifted)).shifted)
        self.assertFalse(read_hand(shifted))
        broken=cards_frame(8)
        x=positions(8)[4]+9
        broken[532:570,x:x+45]=np.roll(broken[532:570,x:x+45],10,axis=1)
        self.assertFalse(hand_layout(gray(broken)).shifted)
        self.assertFalse(read_hand(broken))


class BackgroundMenus(WindowFixture):
    def setUp(self):
        super().setUp()
        self.bot=Vine(self.b,Mock(),VinePlan(cursor_sync=True),Mock())
        self.win.WindowFromPoint.return_value=2
        self.enterContext(patch('actions._attack_app_state',return_value=True))
        self.b.raw()

    def test_covered_window_only_receives_verified_clicks(self):
        for _ in range(3):
            self.bot.menu_click('close_rules',639,647,.1,entry_check=lambda:True)
        with self.assertRaises(core.AbortRequested) as stopped:
            self.bot.menu_click('close_rules',639,647,.1,entry_check=lambda:True)
        self.assertTrue(stopped.exception.final)
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP]*3)
        self.assertTrue(all(c.args[0]==1 for c in self.win.PostMessage.call_args_list))
        self.assertEqual(self.win.GetCursorPos(),(5,7))
        self.send.assert_not_called()

    def test_stale_or_changed_page_never_sends_or_counts(self):
        with self.assertRaises(CoffeeInputBusy):
            self.bot.menu_click('open_rules',96,38,.1,entry_check=Mock(side_effect=StaleFrame()))
        for check in (Mock(side_effect=[StaleFrame(),False]),Mock(return_value=False)):
            self.assertIs(self.bot.menu_click('open_rules',96,38,.1,entry_check=check),False)
            self.assertFalse(self.bot.ui_history.recent)
        self.assertFalse(self.buttons())
        self.move.assert_not_called()
        self.send.assert_not_called()

    def test_background_shifted_card_posts_once_to_covered_game(self):
        before=cards_frame(10)
        after=cards_frame(10,picked=(3,))
        self.b.cam.grab.side_effect=lambda *_:after if self.buttons() else before
        self.bot.set_selection(CARDS,(),(3,))
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        press=next(c for c in self.win.PostMessage.call_args_list if c.args[1]==wc.WM_LBUTTONDOWN)
        self.assertEqual(press.args[0],1)
        xy=press.args[3]
        self.assertEqual((xy & 0xffff,xy >> 16),hand_layout(gray(before)).point(3))
        self.send.assert_not_called()

    def test_background_layout_change_cancels_before_card_press(self):
        before=cards_frame(8)
        self.b.cam.grab.return_value=cards_frame(8,dx=-7)
        layout=hand_layout(gray(before))
        with self.assertRaisesRegex(core.AbortRequested,'布局变化'):
            self.bot._toggle_card(2,layout,(),(2,),lambda a,g:())
        self.assertFalse(self.buttons())
        self.send.assert_not_called()

    def test_old_capture_then_overlay_cannot_retry_a_cancelled_pick(self):
        original=cards_frame(8)
        frames=iter((original,original,StaleFrame(),screen('board','rules')))
        def grab(_):
            frame=next(frames,original)
            if isinstance(frame,Exception):raise frame
            return frame
        self.b.cam.grab.side_effect=grab
        with patch('vine.time') as clock:
            clock.monotonic.side_effect=count(0,.15)
            with self.assertRaises(ResumablePageChange):
                self.bot.set_selection(CARDS[:8],(),(3,))
        self.assertFalse(self.buttons())
        self.move.assert_not_called()

    def test_background_recheck_after_stale_frame_rejects_moved_hand(self):
        original=cards_frame(10)
        self.b.cam.grab.side_effect=[original,original,StaleFrame(),cards_frame(10,dx=-6)]
        with self.assertRaisesRegex(core.AbortRequested,'布局变化'):
            self.bot.set_selection(CARDS,(),(3,))
        self.assertFalse(self.buttons())
        self.move.assert_not_called()

    def test_cancelled_press_with_different_count_cannot_be_retried_on_old_frame(self):
        original=cards_frame(8)
        frames=iter((original,original,cards_frame(10)))
        self.b.cam.grab.side_effect=lambda _:next(frames,original)
        with patch('vine.time') as clock:
            clock.monotonic.side_effect=count(0,.15)
            with self.assertRaisesRegex(core.AbortRequested,'取消原点击'):
                self.bot.set_selection(CARDS[:8],(),(3,))
        self.assertFalse(self.buttons())
        self.move.assert_not_called()
