"""Offline checkout guards and near-door recovery. No desktop interaction."""
import contextlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np

import hotel_route as hr
from hotel_sprint import summary_exit,settlement
from tests import test_hotel_sprint as demo


class UnregisteredRoom(unittest.TestCase):
    def setUp(self):
        r=self.r=demo.SprintReplay()
        self.addCleanup(r.doCleanups)
        r.setUp()
        r.frame(demo.hall('100/3000'))
        r.frame()
        self.assertEqual(r.s.phase,'entry')
        self.assertFalse(r.s.owned)

    def test_ocr_only_start_cannot_fight_a_preexisting_room(self):
        self.r.stage.return_value='start'
        for _ in range(3):
            self.assertFalse(self.r.frame([('1/12',55,112)]).action)
        self.assertTrue(self.r.s.halted)
        self.assertFalse(self.r.s.owned)

    def test_entry_never_reaches_ordinary_menu_or_combat_takeover(self):
        with (patch.object(self.r.h.route,'observe') as route,
              patch.object(self.r.h.phone,'observe') as phone,
              patch.object(self.r.h.chest,'observe') as chest):
            for _ in range(3):
                self.assertFalse(self.r.frame([('催化剂重塑',640,41)],1.).action)
            route.assert_not_called()
            phone.assert_not_called()
            chest.assert_not_called()
        self.assertFalse(self.r.s.owned)


class Checkout(unittest.TestCase):
    def setUp(self):
        r=self.r=demo.SprintReplay()
        self.addCleanup(r.doCleanups)
        r.setUp()
        r.begin()
        self.s=r.s
        r.s.assigned=(1,12)
        r.s.battle('normal',(0,9))
        r.stage.return_value='doors'

    def pause(self):
        self.r.act([('1/12',55,112)],'menu','pause')
        self.r.stage.return_value=''

    def quit(self):
        self.pause()
        self.r.act(demo.menu('1/12'),'click','quit')

    def test_owned_flag_cannot_replace_this_registration(self):
        self.s.registration=None
        seen=self.r.frame([('1/12',55,112)],1.)
        self.assertFalse(seen.action)
        self.assertTrue(self.s.halted)

    def test_stale_room_in_matching_pause_cannot_exit(self):
        self.pause()
        self.s.room=self.s.assigned=self.s.paused_room=(3,12)
        for _ in range(2):
            self.assertFalse(self.r.frame(demo.menu('3/12'),1.).action)
        self.assertTrue(self.s.halted)

    def test_before_dispatch_rejects_changed_receipt_or_context(self):
        self.pause()
        for key,value in (('before',(110,3000)),('done',1),('assigned',(1,8)),
                          ('context',(demo.TIER,3)),('paused_room',(1,8)),('fought',False)):
            with self.subTest(field=key):
                self.assertFalse(self.r.frame(demo.menu('1/12'),1.).action)
                seen=self.r.frame()
                self.assertEqual(seen.action,'click')
                with patch.object(self.s,key,value):
                    self.assertFalse(self.s.still_valid(self.r,self.r.img,seen,self.r.t+.01))
                self.assertIsNone(self.s.pending)
                self.assertIsNone(self.s.probe)

    def test_preview_other_room_and_lost_page_invalidate_pair(self):
        self.quit()
        r=self.r
        for bad in ([],demo.PREVIEW+[('3/12',640,235)],demo.PREVIEW+[('支付',640,230)]):
            self.assertFalse(r.frame(demo.PREVIEW,1.).action)
            self.assertFalse(r.frame(bad).action)
            self.assertFalse(r.frame(demo.PREVIEW).action)
            seen=r.frame()
            self.assertEqual(seen.action,'click')
            r.rows=bad
            self.assertFalse(self.s.still_valid(r,r.img,seen,r.t+.01))
            self.assertIsNone(self.s.pending)
        self.s.assigned=self.s.room=(5,12)
        self.assertFalse(r.frame(demo.PREVIEW).action)
        self.assertTrue(self.s.halted)

    def test_interruption_summary_requires_exact_progress_and_rank(self):
        self.quit()
        r=self.r
        r.act(demo.PREVIEW,'click','confirm')
        for title,rank,room in (('住宿中止','难度IV','1/8'),('住宿中止','难度IV','5/12'),
                                ('住宿中止','难度III','1/12'),('住宿中止','',''),
                                ('退房离店','难度IV','1/12')):
            bad=[(title,640,41),(rank,619,68),(room,666,69)]+demo.END[3:]
            self.assertFalse(r.frame(bad,1.).action)
            self.assertFalse(r.frame().action)
            self.assertFalse(r.frame(demo.END).action)
            seen=r.frame()
            self.assertEqual(seen.action,'click')
            r.rows=bad
            self.assertFalse(self.s.still_valid(r,r.img,seen,r.t+.01))
        r.act(demo.END,'click','exit')

    def test_eight_room_first_battle_keeps_its_total(self):
        r=self.r
        self.s.assigned=(1,8)
        r.act([('1/8',55,112)],'menu','pause')
        r.stage.return_value=''
        r.act(demo.menu('1/8'),'click','quit')
        r.act(demo.PREVIEW,'click','confirm')
        r.act(demo.END[:2]+[('1/8',666,69)]+demo.END[3:],'click','exit')


def approach():
    route=hr.Route()
    route.background=True
    route.window=42
    route.client_size=(2560,1440)
    route.floor,route.total=route.confirmed_room=(2,12)
    route.room_probe=((2,12),193.8)
    route.recover_at=194.3
    route.approaching=True
    route.focus_kind='normal'
    route.approach_x=529
    return route


class Retreat(unittest.TestCase):
    def setUp(self):
        self.r=approach()
        self.r.back_steps=self.r.reposition_steps=1
        self.r.scene=np.zeros((30,96),np.uint8)
        self.r.now=194.4
        self.reader=object()
        self.door=self.enterContext(patch.object(self.r,'find_door',return_value=('normal',311,78)))
        self.verify=self.enterContext(patch.object(self.r,'verified_door',side_effect=lambda raw,*a:raw))
        self.r.alternatives=[]

    def check(self):
        r=self.r
        seen=r.recheck_retreat(None,None,r.now,self.reader,2)
        r.room_probe=((2,12),r.now)
        r.now+=.22
        self.assertFalse(seen and seen.action)
        return seen

    def test_freeze_never_completes_pair_or_arms_passage(self):
        for _ in range(3):
            self.assertIn('核对',self.check().label)
            self.assertTrue(self.r.recover_at)
        self.r.scene=self.r.scene+8
        self.assertIn('重新定位',self.check().label)
        self.assertEqual((self.r.recoveries,self.r.reposition_steps),(1,1))
        self.assertFalse(self.r.approaching or self.r.passage or self.r.door_progress)
        self.assertIsNone(self.r.approach_x)

    def test_rejected_other_or_distant_door_cannot_cancel_retreat(self):
        for bad in (None,('event',311,78),('hard',311,78),('normal',310,242),('normal',270,54)):
            self.door.return_value=bad
            self.assertIsNone(self.check())
        self.door.return_value=('normal',311,78)
        self.r.alternatives=[('normal',640,76)]
        self.assertIsNone(self.check())
        self.r.alternatives=[]
        self.verify.side_effect=None
        self.verify.return_value=None
        self.assertIsNone(self.check())
        self.assertTrue(self.r.recover_at)

    def test_conflict_interrupt_or_slow_frame_drops_probe(self):
        self.check()
        self.r.scene=self.r.scene+2
        self.r.now+=hr.NAV_RECHECK_MAX
        self.assertIsNone(self.check())
        self.assertIn('核对',self.check().label)
        self.r.wait_room('核对')
        self.assertIsNone(self.r.retreat_probe)
        self.assertIsNone(self.check())
        self.r.interrupt()
        self.assertIsNone(self.r.retreat_probe)


@unittest.skipUnless(os.environ.get('OKSP_POSE14_REPLAY'),'optional supervised frames')
class Archive(unittest.TestCase):
    def test_real_retreat_supply_and_early_exit(self):
        from vision import Vision
        root=Path(os.environ['OKSP_POSE14_REPLAY']).resolve()
        with tempfile.TemporaryDirectory() as d,contextlib.chdir(d),patch.dict(os.environ,{'LOCALAPPDATA':d}):
            v=Vision()
            r=approach()
            for n,t,action in ((1939,194.35,''),(1944,194.57,'back'),(1950,195.23,''),
                               (1952,195.45,''),(1957,195.70,''),(1960,196.,'turn_left')):
                img=cv2.imread(str(root/f'door-{n:05}.jpg'))
                seen=r.observe(img,cv2.cvtColor(img,cv2.COLOR_BGR2GRAY),'doors',t,v)
                self.assertEqual(seen.action,action,(n,seen.label))
                if action:r.record(action,t+.02)
                if n==1952:self.assertEqual((r.recoveries,r.back_steps,r.reposition_steps),(1,0,1))
            for p in sorted(root.parent.glob('live-trial*/checked-exit.jpg')):
                if not (p.parent.name.startswith('live-trial12-weekly-') or
                        '-elite-' in p.parent.name and p.parent.name.startswith(('live-trial13','live-trial14'))):
                    continue
                expected=(1,12) if 'weekly' in p.parent.name else (5,12)
                other=(5,12) if expected==(1,12) else (1,12)
                img=cv2.imread(str(p))
                self.assertIsNotNone(summary_exit(v,img,expected,demo.CONTEXT),p)
                self.assertIsNone(summary_exit(v,img,other,demo.CONTEXT),p)
                self.assertIsNone(summary_exit(v,img,expected,(demo.TIER,3)),p)
                confirm=p.with_name('checked-confirm.jpg')
                if confirm.is_file():
                    self.assertIsNotNone(settlement(v,cv2.imread(str(confirm)),expected),confirm)
            for n in (1822,1899):
                p=root.parent/'live-trial14f-elite-023916'/f'door-{n:05}.jpg'
                if not p.is_file():continue
                img=cv2.imread(str(p))
                self.assertEqual(hr.doorway(img,cv2.cvtColor(img,cv2.COLOR_BGR2GRAY),v)[0],'supply')
