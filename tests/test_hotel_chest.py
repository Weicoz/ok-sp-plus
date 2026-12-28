"""Offline background path recovery and one-shot lodging debit checks."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from hotel import Hotel
from hotel_chest import DROP_PAIRS


class ChestPathRetry(unittest.TestCase):
    def setUp(self):
        self.hotel=Hotel()
        self.chest=self.hotel.chest
        self.pair=next(iter(DROP_PAIRS))
        self.chest.new_stay(self.pair)
        self.chest.spent=60
        self.chest.done.add('5/12')
        self.cfg=dict(background=True,hotel=True,hotel_start=True,hotel_route=True,
                      hotel_claim=True,hotel_budget=120,hotel_drops=self.pair)
        self.img=np.zeros((720,1280,3),np.uint8)
        self.reader=Mock()
        self.reader.words.return_value=[('12/12',61,110)]
        for name,result in [('hotel_chest.optional_reward',True),('hotel_chest.chest_prompt',False),
                            ('hotel_chest.marker',(420,180)),('vision.locate',None)]:
            p=patch(name,return_value=result)
            setattr(self,name.split('.')[-1],p.start())
            self.addCleanup(p.stop)

    def frame(self,now,stage='finish'):
        return self.chest.observe(self.reader,self.img,self.img[:,:,0],stage,self.cfg,now)

    def move(self,now,expected):
        self.assertFalse(self.frame(now).action)
        self.assertEqual(self.frame(now+.3).action,expected)
        self.chest.record(now+.3)

    def paused(self,decision):
        self.assertFalse(decision.action)
        self.assertTrue(self.chest.halt)
        self.assertEqual(self.chest.retry_kind,'chest_path')
        self.assertIsNone(self.chest.last)
        self.assertIsNone(self.chest.pending)
        self.assertEqual(self.chest.payment(decision),0)

    def test_timeout_restarts_from_fresh_frames_preserving_stay_and_previous_debit(self):
        self.move(1,'left')
        stopped=self.frame(72)
        self.paused(stopped)
        self.hotel.stage='chest'
        self.hotel.reward_page=True
        self.hotel.bill=(object(),60)
        self.assertFalse(self.hotel.retry_reason(stopped,72))
        self.hotel.bill=None
        self.assertEqual(self.hotel.retry_reason(stopped,72),'chest_path')
        self.hotel.resume_stage('chest_path',200)
        self.assertFalse(self.chest.halt or self.chest.retry_kind)
        self.assertEqual((self.chest.floor,self.chest.pair,self.chest.spent,self.chest.done),
                         ('12/12',self.pair,60,{'5/12'}))
        self.assertFalse(self.chest.resume_path())
        self.assertIsNone(self.chest.last_marker)
        self.move(220,'left')
        self.assertEqual(self.chest.steps,1)
        self.paused(self.frame(291))

    def test_final_scan_restarts_without_stale_sidestep_or_click(self):
        self.marker.return_value=None
        for i,move in enumerate(['turn_right']*2+['back']*14+['left']*10+['right']*16):
            self.move(i,move)
        self.paused(self.frame(43))
        self.assertTrue(self.chest.resume_path())
        self.assertEqual((self.chest.widen_steps,self.chest.scans),(0,0))
        self.move(100,'turn_right')

    def test_repeated_strafe_and_bypass_stall_is_retryable(self):
        for i,move in enumerate((['left']*3+['near'])*5+['left']*3):
            self.move(i,move)
        self.paused(self.frame(23))
        self.assertTrue(self.chest.resume_path())
        self.assertEqual((self.chest.still_strafes,self.chest.bypasses),(0,0))
        self.move(24,'left')

    def test_mid_stay_retry_discards_old_open_confirmation_and_rechecks_budget(self):
        self.reader.words.return_value=[('7/12',61,110)]
        self.chest_prompt.return_value=True
        self.assertFalse(self.frame(1,'doors').action)
        self.paused(self.frame(72,'doors'))
        self.assertTrue(self.chest.resume_path())
        self.assertFalse(self.frame(100,'doors').action)
        self.assertEqual(self.frame(100.3,'doors').action,'F')
        self.chest.record(100.3)
        self.cfg['hotel_double']=True
        with patch('hotel_chest.panel',return_value=True),patch('hotel_chest.price_page',return_value=200):
            self.assertFalse(self.frame(101,'').action)
            self.assertEqual(self.chest.payment(self.frame(101.3,'')),60)

    def test_reset_or_late_room_debit_invalidates_retry(self):
        self.move(0,'left')
        self.paused(self.frame(71))
        self.chest.done.add('12/12')
        self.assertFalse(self.chest.resume_path())
        self.chest.reset_room()
        self.assertFalse(self.chest.retry_kind or self.chest.resume_path())
        self.assertIsNone(self.chest.floor)
        self.assertEqual(self.chest.done,{'5/12','12/12'})

    def test_protected_reward_page_or_drop_mismatch_cancels_old_retry(self):
        self.move(1,'left')
        self.paused(self.frame(72))
        self.cfg['hotel_drops']='other'
        self.frame(73)
        self.assertTrue(self.chest.halt)
        self.assertFalse(self.chest.retry_kind or self.chest.resume_path())
        with patch('hotel_chest.panel',return_value=True):
            self.frame(74,'')
        self.assertTrue(self.chest.halt)
        self.assertFalse(self.chest.retry_kind or self.chest.resume_path())

    def test_open_timeout_and_payment_proposal_are_never_path_retries(self):
        self.chest_prompt.return_value=True
        self.move(1,'F')
        with patch('hotel_chest.panel',return_value=True),patch('hotel_chest.price_page',return_value=120):
            self.frame(2,'')
            seen=self.frame(2.3,'')
        self.assertEqual(self.chest.payment(seen),60)
        self.assertFalse(self.chest.resume_path())
        self.assertEqual(self.chest.payment(seen),60)
        self.frame(13,'')
        self.assertTrue(self.chest.halt)
        self.assertFalse(self.chest.resume_path() or self.chest.retry_kind)
        self.assertEqual(self.chest.spent,60)

    def test_payment_timeout_keeps_charge_and_done_room(self):
        self.chest_prompt.return_value=True
        self.move(1,'F')
        with patch('hotel_chest.panel',return_value=True),patch('hotel_chest.price_page',return_value=120):
            self.frame(2,'')
            self.assertEqual(self.chest.payment(self.frame(2.3,'')),60)
        self.chest.record(2.3)
        self.frame(18,'')
        self.assertTrue(self.chest.halt)
        self.assertFalse(self.chest.resume_path() or self.chest.retry_kind)
        self.assertEqual((self.chest.spent,self.chest.done),(120,{'5/12','12/12'}))
