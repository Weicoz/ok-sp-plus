"""Offline hotel accounting through the worker, with no game input."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

import numpy as np

from actions import DEFAULTS
from hotel import Entry,Hotel,PREFIX,STAY_STARTED,TIERS
from hotel_chest import offer
from queue_ledger import Accounts
from vision import Seen
from worker import Worker


class TestHotelLedger(unittest.TestCase):
    def setUp(self):
        self.saved=[]
        self.journal=SimpleNamespace(active='hotel',blocked=False,save=lambda:self.saved.append(self.book.pending))
        self.book=Accounts(self.journal)
        self.ledger=self.book.open('hotel',{'energy':180})
        self.cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,hotel_claim=True,
                      hotel_budget=180,hotel_double=True,background=True,assume_combat=True)

    def test_resume_blocks_registration_and_even_empty_party_recommendation(self):
        img=np.zeros((720,1280,3),np.uint8)
        v=Mock()
        cfg=dict(self.cfg,queue_resume_stay=True,hotel_level=TIERS[0],hotel_team=0)
        for button in ('登记入住','配置阵容'):
            entry=Entry()
            rows={705:[(button,1093,659)],944:[('推荐搭档',1185,540)]}
            v.words.side_effect=lambda img,x,*a:rows.get(x,[])
            with patch('hotel_setup.level_info',return_value=(TIERS[0],4)), \
                 patch('hotel_setup.empty_party',return_value=True):
                for t in (1,2):
                    self.assertFalse(entry.observe(img,v,t,img[:,:,0],cfg).action)
                self.assertTrue(entry.halted)
                self.assertFalse(entry.sent)

    def test_resume_only_opens_configured_tier_and_renews_same_stay(self):
        img=np.zeros((720,1280,3),np.uint8)
        v=Mock()
        cfg=dict(self.cfg,queue_resume_stay=True,hotel_level=TIERS[1],hotel_difficulty=4)
        e=Entry()
        e.drops='需要重新选奖励'
        rows={20:[('希尔伯特旅馆',90,35)],682:[(TIERS[0],750,616),(TIERS[1],990,621)]}
        v.words.side_effect=lambda img,x,*a:rows.get(x,[])
        def observe(t):return e.observe(img,v,t,img[:,:,0],cfg)
        self.assertFalse(observe(1).action)
        self.assertEqual(observe(1.2).point,(1980,1242))
        e.record(1.2)
        rows[705]=[('续订客房',1093,659)]
        with patch('hotel_setup.level_info',return_value=(TIERS[1],4)):
            self.assertFalse(observe(3).action)
            self.assertEqual(observe(3.2).point,(2186,1318))
            self.assertTrue(e.still_valid(img,v,cfg))
            rows[705]=[('登记入住',1093,659)]
            self.assertFalse(e.still_valid(img,v,cfg))

    def test_renewal_retry_ignores_saved_drop_preference_on_resume(self):
        img=np.zeros((720,1280,3),np.uint8)
        v=Mock()
        v.words.side_effect=lambda img,x,*a:[('续订客房',1093,659)] if x==705 else []
        cfg=dict(self.cfg,queue_resume_stay=True)
        e=Entry()
        e.drops='不能覆盖原客房奖励'
        with patch('hotel_setup.level_info',return_value=(TIERS[0],4)):
            for t in (1.,1.2,4.4,4.8):
                s=e.observe(img,v,t,img[:,:,0],cfg)
                if s.action:
                    self.assertEqual(s.label,PREFIX+'续订客房')
                    self.assertTrue(e.still_valid(img,v,cfg))
                    e.record(t)
        self.assertEqual(e.retry.presses,2)

    def test_first_entry_and_first_door_recovery_checkpoint(self):
        h=Hotel()
        h.entry.word='登记入住'
        click=Seen(PREFIX+'登记入住','click',(2186,1318))
        h.checkpoint_entry(self.ledger,click)
        self.assertTrue(self.ledger.completed(STAY_STARTED))
        h.checkpoint_entry(self.ledger,click)
        self.assertEqual(self.ledger.row['steps'],[STAY_STARTED])
        self.assertTrue(Hotel().budget_config(self.cfg,self.ledger)['queue_resume_stay'])
        self.assertNotIn('queue_resume_stay',self.cfg)
        other=Hotel()
        other.recovery.phase='tier'
        other.recovery.last=('renew',(1093,659))
        ledger=Mock()
        other.checkpoint_entry(ledger,Seen('续订客房','click',(2186,1318)))
        ledger.checkpoint.assert_called_once_with(STAY_STARTED)

    def test_receipt_needs_two_frames_and_must_match_active_controller(self):
        h=Hotel()
        h.stage='chest'
        c=h.chest
        c.floor='5/12'
        c.phase='open'
        for _ in range(2):
            payment=c.confirm('pay','领取','click',(904,506),120)
            h.sync_ledger(self.ledger,payment)
        self.assertTrue(h.reserve_payment(self.ledger,payment))
        self.assertEqual(self.saved[-1],('hotel','energy',120))
        c.record(1)
        h.interrupt()
        with self.assertRaises(RuntimeError):
            Hotel().sync_ledger(self.ledger,Seen('重启'))
        h.stage='chest'
        with patch('daily_vision.has',return_value=True):
            for now in (2,2.1):
                self.assertEqual(self.ledger.pending,('energy',120))
                seen=c.observe(None,None,None,'',self.cfg,now)
                h.sync_ledger(self.ledger,seen)
        self.assertEqual(self.ledger.spent('energy'),120)
        self.assertIsNone(self.ledger.pending)
        self.assertIsNone(self.saved[-1])
        self.assertEqual(c.spent,120)
        self.assertEqual(h.budget_config(self.cfg,self.ledger)['hotel_budget'],180)
        fresh=Hotel().budget_config(self.cfg,self.ledger)
        self.assertEqual(offer(fresh,0,240),60)
        self.assertEqual(self.cfg['hotel_budget'],180)

    def test_checkpoint_once_per_verified_floor(self):
        h=Hotel()
        h.stage='doors'
        for n in [3,7,7,7,7,5,5,8,8]:
            h.route.observed_floor=n
            h.sync_ledger(self.ledger,Seen('选门'))
        self.assertEqual(self.ledger.row['steps'],['已确认旅馆第 7 间','已确认旅馆第 8 间'])
        self.assertTrue(Hotel().budget_config(self.cfg,self.ledger)['queue_resume_stay'])
        self.assertEqual(len(self.saved),3)

    def run_worker(self,*,receipt=True,deliver=True,fail_at='',tracked=True,entry=''):
        worker=Worker()
        worker.configure(self.cfg,True)
        if tracked:worker.ledger=self.ledger
        messages=[]
        worker.halted.connect(messages.append)
        steps=[]
        def observe(h,*_):
            if entry:
                h.entry.word=entry
                h.entry.target=(entry,(1093,659))
                return Seen(PREFIX+entry,'click',(2186,1318))
            c=h.chest
            h.stage='chest'
            if c.phase=='pay':
                if not receipt:
                    c.reset_room()
                    return Seen('回到房间')
                return c.confirm('dismiss','关闭','click',(640,660))
            c.floor='6/12'
            c.phase='open'
            return c.confirm('pay','领取','click',(670,506),60)
        def send(hwnd,move,seen,*_):
            if entry:
                self.assertTrue(_[0]['stay_click'])
                self.assertTrue(callable(_[0]['refresh']))
                steps.append((seen.point,self.ledger.completed(STAY_STARTED)))
                return True
            steps.append((seen.point,self.saved[-1]))
            if fail_at=='commit':self.journal.save=Mock(side_effect=OSError('disk'))
            if fail_at=='changed':
                with patch('hotel_chest.panel',return_value=False):
                    return _[0]['refresh']()
            return deliver
        if fail_at=='reserve':
            def save():
                if self.book.pending:raise OSError('disk')
            self.journal.save=save
        if fail_at=='entry':self.journal.save=Mock(side_effect=OSError('disk'))
        ticks=iter(range(20))
        with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.CLOCK',return_value=1.),
              patch('worker.Guard.observe',return_value=None),patch('worker.Hotel.observe',observe),
              patch('worker.perform') as front,patch('worker.background_input',side_effect=send),
              patch.object(worker.exit,'wait',side_effect=lambda _:bool(messages) or len(steps)>=(1 if entry else 2) or next(ticks,20)>=19)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            cam.return_value.grab.return_value=np.zeros((720,1280,3),np.uint8)
            worker.loop()
            front.assert_not_called()
        return steps,messages

    def test_manual_stay_also_refreshes_before_press(self):
        self.assertEqual(self.run_worker(entry='登记入住',tracked=False),([((2186,1318),False)],[]))

    def test_entry_checkpoint_writes_before_dispatch(self):
        self.assertEqual(self.run_worker(entry='续订客房'),([((2186,1318),True)],[]))

    def test_entry_checkpoint_storage_failure_never_dispatches(self):
        steps,messages=self.run_worker(entry='登记入住',fail_at='entry')
        self.assertFalse(steps)
        self.assertIn('暂停',messages[0])

    def test_durable_before_click_and_reconciled_before_dismiss(self):
        steps,messages=self.run_worker()
        self.assertFalse(messages)
        self.assertEqual(steps,[((1340,1012),('hotel','energy',60)),((1280,1320),None)])
        self.assertEqual(self.ledger.spent('energy'),60)

    def test_write_failure_never_clicks(self):
        steps,messages=self.run_worker(fail_at='reserve')
        self.assertFalse(steps)
        self.assertIn('暂停',messages[0])
        self.assertTrue(self.journal.blocked)

    def test_commit_failure_preserves_pending_and_stops(self):
        steps,messages=self.run_worker(fail_at='commit')
        self.assertEqual(len(steps),1)
        self.assertIn('暂停',messages[0])
        self.assertEqual(self.ledger.pending,('energy',60))
        self.assertEqual(self.ledger.spent('energy'),0)

    def test_no_receipt_does_not_commit_or_repeat(self):
        steps,messages=self.run_worker(receipt=False)
        self.assertEqual(len(steps),1)
        self.assertIn('暂停',messages[0])
        self.assertEqual(self.ledger.pending,('energy',60))
        self.assertEqual(self.ledger.spent('energy'),0)
        self.assertFalse(self.run_worker()[0])

    def test_refused_input_stops_without_resending(self):
        steps,messages=self.run_worker(deliver=False)
        self.assertEqual(len(steps),1)
        self.assertIn('暂停',messages[0])
        self.assertEqual(self.ledger.pending,('energy',60))

    def test_background_page_change_during_cursor_wait_stops(self):
        steps,messages=self.run_worker(fail_at='changed')
        self.assertEqual(len(steps),1)
        self.assertIn('未确认领取操作',messages[0])
        self.assertEqual(self.ledger.pending,('energy',60))

    def test_manual_hotel_does_not_use_queue_account(self):
        steps,messages=self.run_worker(tracked=False)
        self.assertEqual(len(steps),2)
        self.assertFalse(messages)
        self.assertEqual(self.saved,[None])
