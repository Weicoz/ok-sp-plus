"""Stalled reads stay inside the transaction. All window APIs are inert."""
import threading
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, call, patch

from automation_ui import Suite
import daily
import daily_roam
import queue_handoff as handoff
from tests import test_daily_ledger


class ReadOnlyPause(TestCase):
    def setUp(self):
        self.h=42
        self.identity=(self.h,5)
        self.bind=self.enterContext(patch('daily.locate',return_value=self.h))
        self.owner=self.enterContext(patch('daily.owner',return_value=self.identity))
        self.enterContext(patch('daily.read_only',return_value=False))
        self.enterContext(patch('daily.down',return_value=False))

    def route(self):
        return SimpleNamespace(stop=threading.Event(),h=self.h,identity=self.identity,reader=None,
            note=Mock(),wait=Mock(),stable=Mock(),send=Mock(),click=Mock(),job=SimpleNamespace())

    def test_receipt_reappears_after_three_pauses_and_only_one_claim(self):
        fixture=test_daily_ledger.DailyAccounts()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        r=fixture.route(budget=60,background=True)
        r.identity=self.identity
        r.stop=threading.Event()
        r.wait=Mock()
        r.stable.side_effect=[daily.dv.Bill(200,30,2,2),daily.ObservationTimeout(),
                              daily.ObservationTimeout(),daily.ObservationTimeout(),(30,2)]
        self.assertFalse(r.payout())
        self.assertEqual(r.click.call_args_list,[call(754,510),call(470,660)])
        self.assertEqual(r.book.confirmed,60)
        self.assertEqual(fixture.ledger.spent('energy'),60)
        self.assertAlmostEqual(sum(c.args[0] for c in r.wait.call_args_list),16.)
        messages=[c.args[0] for c in r.note.call_args_list if '秒后自动继续' in c.args[0]]
        self.assertEqual(len(messages),3)
        for delay,text in zip((3,5,8),messages):
            self.assertIn(f'{delay} 秒后自动继续',text)

    def test_receipt_window_change_retains_pending_debit(self):
        fixture=test_daily_ledger.DailyAccounts()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        r=fixture.route(budget=60,background=True)
        r.identity=self.identity
        r.stop=threading.Event()
        r.wait=Mock(side_effect=lambda _:setattr(self.owner,'return_value',(self.h,99)))
        r.stable.side_effect=[daily.dv.Bill(200,30,2,2),daily.ObservationTimeout(),(30,2)]
        with self.assertRaises(daily_roam.ReviewRequired):r.payout()
        r.click.assert_called_once_with(754,510)
        self.assertEqual(r.stable.call_count,2)
        self.assertEqual(fixture.journal.accounts.pending,('daily','energy',60))

    def test_hotel_travel_never_resends_f_during_delayed_arrival(self):
        import hotel_entry
        r=self.route()
        r.frame=Mock()
        r.page=Mock(return_value='world')
        r.stable.side_effect=[True,daily.ObservationTimeout(),daily.ObservationTimeout(),True]
        with patch('hotel_entry.interaction',return_value=True):
            hotel_entry.travel(r)
        r.send.assert_called_once_with('F',delay=1.4)
        self.assertAlmostEqual(sum(c.args[0] for c in r.wait.call_args_list),8.)
        r.click.assert_not_called()

    def test_hotel_card_exhaustion_keeps_click_cap_while_waiting_for_transfer(self):
        import hotel_entry
        r=self.route()
        r.frame=Mock()
        tile=(610,450)
        r.stable.side_effect=[(),tile,tile,tile,daily.ObservationTimeout(),True]
        page=next(iter(daily.F2))
        with patch('hotel_entry.dv.navigation',return_value=page):
            hotel_entry.open_tile(r,page)
        self.assertEqual([c.args[:2] for c in r.send.call_args_list],[('click',tile)]*3)
        self.assertAlmostEqual(sum(c.args[0] for c in r.wait.call_args_list),3.)
        r.click.assert_not_called()

    def test_queue_expiry_keeps_sent_set_and_rechecks_the_destination(self):
        r=self.route()
        phases=iter([('receipt',(467,659)),('receipt',(467,659)),('world',())])
        def stable(read,*args,**kwargs):
            value=read(None)
            if value is None:raise daily.ObservationTimeout()
            return value
        r.stable.side_effect=stable
        with patch('queue_handoff.exit_step',side_effect=phases):
            self.assertEqual(handoff.return_world(r,'vine',False),'world')
        r.click.assert_called_once_with(467,659)
        r.send.assert_not_called()
        self.assertAlmostEqual(sum(c.args[0] for c in r.wait.call_args_list),3.)

    def test_queue_cancel_immediately_on_f8(self):
        r=self.route()
        r.wait=lambda seconds:daily.Route.wait(r,seconds)
        r.stable.side_effect=daily.ObservationTimeout()
        with patch('daily.down',return_value=True):
            with self.assertRaisesRegex(RuntimeError,'已停止'):
                handoff.return_world(r,'vine',False)
        self.assertTrue(r.stop.is_set())
        r.stable.assert_called_once()
        r.click.assert_not_called()

    def handoff(self):
        job=handoff.Handoff(self.h,'daily',False,'',False,True,False)
        job.identity=(*self.identity,1000.)
        self.enterContext(patch('queue_handoff.pythoncom'))
        self.enterContext(patch('queue_handoff.locate',return_value=self.h))
        self.enterContext(patch('queue_handoff.read_only',return_value=False))
        self.identity_check=self.enterContext(patch('queue_handoff.game_identity',return_value=job.identity))
        self.r=self.route()
        self.r.cam=Mock()
        self.r.stable.side_effect=[daily.ObservationTimeout(),('world',())]
        def route(owner,h):
            self.r.job=owner
            return self.r
        self.enterContext(patch('queue_handoff.Route',side_effect=route))
        return job

    def test_handoff_never_transfers_after_process_replacement(self):
        job=self.handoff()
        self.r.wait.side_effect=lambda _:setattr(self.identity_check,'return_value',(*self.identity,2000.))
        job.run()
        self.assertFalse(job.verified)
        self.assertIn('窗口或权限已变化',job.error)
        self.r.cam.close.assert_called_once()

    def test_account_after_wait_requires_same_uid_without_switching(self):
        job=self.handoff()
        job.account=dict(phone='private',uid='private',allow_switch=True,resume=False)
        with patch('account_switch.switch') as switch:
            job.run()
            switch.assert_called_once_with(self.r,phone='private',uid='private',allow_switch=False,resume=True)
        self.assertTrue(job.verified)
        self.assertTrue(job.account['allow_switch'])
        self.assertEqual(job.recheck_until,0)

    def queue(self,job):
        q=Suite.__new__(Suite)
        q.running=True
        q.awaiting=90.
        q.run_identity=job.identity
        q.stopping=q.pause_after=q.recovering=False
        q.handoff=job
        q.j=SimpleNamespace(active='',rotation=None,blocked=False,accounts=SimpleNamespace(pending=None))
        q.show_plan=Mock()
        q.busy=Mock(return_value=False)
        q.launch=Mock()
        def interrupt(reason):
            q.running=False
            q.awaiting=0
            job.stop.set()
        q.interrupt=Mock(side_effect=interrupt)
        self.enterContext(patch('automation_ui.game_identity',return_value=job.identity))
        self.permission=self.enterContext(patch('automation_ui.read_only',return_value=False))
        self.clock=80.
        self.enterContext(patch('automation_ui.time',monotonic=lambda:self.clock))
        self.enterContext(patch('queue_handoff.monotonic',side_effect=lambda:self.clock))
        job.thread=Mock()
        job.thread.is_alive.return_value=True
        return q

    def test_queue_read_retry_crosses_deadline_in_same_handoff(self):
        job=self.handoff()
        q=self.queue(job)
        self.r.stable.side_effect=[('receipt',(467,659))]+[daily.ObservationTimeout()]*5+[('world',())]
        def wait(delta):
            self.clock+=delta
            q.transfer(self.h)
        self.r.wait.side_effect=wait
        job.run()
        self.assertTrue(job.verified,job.error)
        self.assertGreater(self.clock,90)
        self.assertIs(q.handoff,job)
        self.r.click.assert_called_once_with(467,659)
        q.launch.assert_not_called()
        job.thread.is_alive.return_value=False
        q.transfer(self.h)
        q.launch.assert_called_once_with(resume=False)
        q.interrupt.assert_not_called()
        self.assertIsNone(q.handoff)

    def test_verified_retry_finishing_at_deadline_is_not_discarded(self):
        job=self.handoff()
        q=self.queue(job)
        job.run()
        self.clock=90.
        job.thread.is_alive.return_value=False
        q.transfer(self.h)
        q.launch.assert_called_once_with(resume=False)
        self.assertFalse(job.stop.is_set())

    def test_no_extension_on_pending_charge_account_or_stale_wait(self):
        job=self.handoff()
        q=self.queue(job)
        self.clock=91.
        for reason in ('pending','rotation','cancel','expired','initial','error','account','readonly','saved'):
            with self.subTest(reason=reason):
                q.running=True
                q.awaiting=90.
                q.j.accounts.pending=('coffee','leisure',10) if reason=='pending' else None
                q.j.rotation={'first':True} if reason=='rotation' else None
                q.j.active='hotel' if reason=='saved' else ''
                job.stop.clear()
                job.error='权限已变化' if reason=='error' else ''
                job.account={'resume':True} if reason=='account' else None
                self.permission.return_value=reason=='readonly'
                if reason=='cancel':job.stop.set()
                job.recheck_until={'expired':89.,'initial':0.}.get(reason,105.)
                q.transfer(self.h)
                self.assertFalse(q.running)
                self.assertTrue(job.stop.is_set())
                q.launch.assert_not_called()

    def test_same_window_but_identity_changed_just_before_transfer(self):
        job=self.handoff()
        self.r.cam.close.side_effect=lambda:setattr(self.identity_check,'return_value',(*self.identity,2000.))
        job.run()
        self.assertFalse(job.verified)
        self.assertIn('窗口或权限已变化',job.error)
