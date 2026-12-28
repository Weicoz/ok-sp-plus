"""Background task stalls must preserve the game session and not replay input."""
from unittest import TestCase
from unittest.mock import Mock,patch
import numpy as np
from actions import DEFAULTS
from coffee import Coffee
from affairs import Plan
from hotel import Hotel, PREFIX
from hotel_route import CARD_ROUNDS
from hotel_sprint import week_id
from resilience import PauseBackoff,recoverable
from vision import Seen
from worker import Worker
from tests.test_vine_focus import WindowFixture
from spcoffee import coffee_bot as core


class BackgroundPauses(TestCase):
    def setUp(self):
        self.worker=Worker()
        self.worker.configure(dict(DEFAULTS,background=True,hotel=True,hotel_mode='elite'),True)
        self.hotel=Hotel()
        self.hotel.route.background=True
        self.hotel.route.client_size=(2560,1440)
        self.seen=Seen(PREFIX+'等待画面变化')

    def check(self,kind):
        h=self.hotel
        self.assertEqual(h.retry_reason(self.seen,110),kind)
        h.resume_stage(kind,113)
        self.assertFalse(h.sprint.pending)
        self.assertFalse(h.route.pending)
        self.assertFalse(h.route.last)
        self.assertFalse(h.entry.target)
        self.assertFalse(h.recovery.last)
        self.assertFalse(h.checkout.last)

    def test_backoff_bounded_delay_not_a_stop(self):
        pauses=PauseBackoff()
        self.assertEqual([pauses.next('shop',i) for i in range(7)],[3,5,8,8,8,8,8])
        self.assertEqual(pauses.next('other',8),3)
        self.assertEqual(pauses.next('other',130),3)
        self.assertFalse(recoverable(PermissionError()))
        self.assertFalse(recoverable(TypeError()))
        message=pauses.describe('旅馆',3,'旅馆 · 本层已恢复两次，仍未过门，请手动过门')
        self.assertIn('重新找门，不再续订',message)
        self.assertNotIn('请手动过门',message)

    def test_game_binding_checks_the_process_start_time_and_global_binding(self):
        import screen
        identity=(12,7,303.)
        with patch('screen.game_identity',return_value=identity),patch('screen._binding',identity):
            self.assertIs(screen.is_game(12),True)
            self.assertEqual(screen.is_game(12,return_identity=True),identity)
            with patch('screen._binding',(12,7,303.5)):
                self.assertIs(screen.is_game(12),False)
                self.assertIsNone(screen.is_game(12,return_identity=True))

    def test_soft_pause_releases_controls_and_never_reports_task_completion(self):
        w=self.worker
        halted=[]; events=[]
        w.halted.connect(halted.append)
        w.event.connect(events.append)
        w.attack=Mock()
        with patch.object(w.exit,'wait',return_value=False) as wait:
            self.assertTrue(w.retry_pause(w.version,'doors','同一房号'))
            self.assertEqual(wait.call_count,30)
        w.attack.end_battle.assert_called_once()
        self.assertTrue(w.live)
        self.assertFalse(halted)
        self.assertIn('3 秒后自动继续',events[0])
        self.assertEqual(w.journal.snapshot()[-1]['kind'],'retry_pause')

    def test_wait_cancelled_on_manual_f8_or_config_replacement(self):
        w=self.worker
        for live in (False,True):
            w.configure(dict(DEFAULTS,hotel=True),True)
            def change(_):
                w.configure(dict(DEFAULTS,hotel=True),live)
                return False
            with patch.object(w.exit,'wait',side_effect=change) as wait:
                self.assertFalse(w.retry_pause(w.version,'doors','无门标'))
                wait.assert_called_once()
            self.assertEqual(w.live,live)

    def observe_background(self,setup,*,battle=None,partial=None,now=1220.):
        w=Worker()
        w.configure(dict(DEFAULTS,auto_combat=False,background=True,hotel=True,
                         hotel_start=True,hotel_route=True,hotel_mode='elite'),True)
        h=w.run_hotel=Hotel(w.hotel_chest,w.hotel_checkout)
        s=h.checkout.sprint=h.sprint
        s.mode='elite'
        s.week=week_id()
        s.start=8.
        s.done=2
        s.enter('entry',10)
        s.registered(('辉煌岁月层级',4),15)
        setup(h)
        halted=[]
        w.halted.connect(halted.append)
        ticks=[]
        def wait(delay):
            if delay==.1:
                ticks.append(delay)
                return False
            return camera.return_value.grab.called
        with (patch('worker.Capture') as camera,patch('worker.Vision'),
              patch('worker.w') as window,patch('worker.locate',return_value=12),
              patch('worker.is_game',return_value=(12,7,303.)) as target,
              patch('worker.read_only',return_value=False),patch('worker.down',return_value=False),
              patch('worker.Guard.observe',return_value=battle),
              patch('worker.CLOCK',return_value=now),patch('worker.perform') as front,
              patch('worker.background_input') as back,patch.object(w.exit,'wait',side_effect=wait)):
            camera.return_value.grab.return_value=np.full((720,1280,3),48,np.uint8)
            window.GetForegroundWindow.return_value=20
            window.GetClientRect.return_value=(0,0,1280,720)
            window.IsIconic.return_value=False
            if partial:
                def dispatch(hwnd,move,seen,cfg,allowed,layout):
                    cfg['attempt'].pressed=True
                    partial(w,h,target)
                    return False
                back.side_effect=dispatch
            w.loop()
            front.assert_not_called()
            self.assertEqual(back.call_count,int(bool(partial)))
        return w,h,halted,len(ticks)

    def test_battle_at_room_timeout_requires_owned_stay_without_conflicts(self):
        for case in ('owned','unowned','renew','checkout','bill','week','limit'):
            with self.subTest(case=case):
                def setup(h):
                    if case=='unowned':h.sprint.owned=False
                    if case=='renew':h.recovery.phase='renew'
                    if case=='checkout':h.checkout.phase='return'
                    if case=='bill':h.bill=(object(),60)
                    if case=='week':h.sprint.week=None
                    if case=='limit':h.sprint.start=-11000.
                w,h,halted,ticks=self.observe_background(setup,battle=('战斗中',(0,0),''))
                if case=='owned':
                    self.assertTrue(w.live)
                    self.assertFalse(halted)
                    self.assertFalse(h.sprint.halted)
                    self.assertEqual(ticks,30)
                    self.assertGreater(h.sprint.deadline,1220.)
                    self.assertEqual((h.sprint.done,h.sprint.phase,h.sprint.start),(2,'room',8.))
                else:
                    self.assertFalse(w.live)
                    self.assertTrue(halted)
                    self.assertEqual(ticks,0)

    def test_partial_background_door_step_never_credits_a_crossing_or_replays(self):
        for case in ('walk','left','replaced','unowned','bill','wrong_floor','f8'):
            with self.subTest(case=case):
                move='left' if case=='left' else 'walk'
                def setup(h):
                    h.sprint.assigned=(4,12)
                    h.sprint.owned=case!='unowned'
                    if case=='bill':h.bill=(object(),60)
                def doors(h,img,battle,vision,cfg,stamp):
                    h.stage='doors'
                    r=h.route
                    r.confirmed_room=(4,12)
                    r.room_probe=((4,12),stamp)
                    r.observed_floor=3 if case=='wrong_floor' else 4
                    r.view_key=(True,(1280,720),12)
                    r.pending='cross' if move=='walk' else 'sidestep_hard'
                    r.scene=np.full((30,96),48,np.uint8)
                    r.markers[1]=(('hard',620,101),())
                    r.door_id=1
                    return Seen(PREFIX+'穿过金色门框',move,(1280,160))
                def partial(w,h,target):
                    if case=='replaced':target.return_value=(12,7,304.)
                    if case=='f8':w.configure(w.cfg,False)
                with (patch('worker.Hotel.observe',doors),patch('worker.Hotel.record') as record):
                    w,h,halted,ticks=self.observe_background(setup,partial=partial,now=125.)
                record.assert_not_called()
                self.assertEqual(h.sprint.assigned,(4,12))
                self.assertFalse(h.sprint.crossed_elite)
                self.assertEqual(h.route.confirmed_room,(4,12))
                if case in ('walk','left'):
                    self.assertTrue(w.live)
                    self.assertFalse(halted)
                    self.assertEqual(ticks,30)
                    self.assertIsNone(h.route.pending)
                    self.assertIsNone(h.route.last)
                    if move=='walk':
                        p=h.route.passage
                        self.assertEqual(p.room,(4,12))
                        self.assertFalse(p.changed(129.,p.scene))
                        self.assertFalse(p.changed(129.,np.zeros_like(p.scene)))
                        self.assertTrue(p.old_door([('hard',620,100)],False))
                    else:self.assertIsNone(h.route.passage)
                else:
                    self.assertFalse(w.live)
                    self.assertEqual(ticks,0)
                    if case=='f8':self.assertFalse(halted)
                    else:self.assertTrue(halted)

    def test_capture_loop_restart_preserves_only_a_matching_active_stay(self):
        w=self.worker
        h=w.run_hotel=Hotel(w.hotel_chest,w.hotel_checkout)
        s=h.checkout.sprint=h.sprint
        s.done=2
        s.enter('entry',10)
        s.registered(('辉煌岁月层级',4),15)
        s.pending=('pause',(0,0))
        w.run_target=(12,(12,7,303.))
        halted=[]
        w.halted.connect(halted.append)

        def restart(started=303.):
            w.version+=1
            with (patch('worker.Capture') as camera,patch('worker.Vision'),
                  patch('worker.w') as window,patch('worker.locate',return_value=12),
                  patch('worker.is_game',return_value=(12,7,started)),
                  patch('worker.read_only',return_value=False),
                  patch.object(w.exit,'wait',side_effect=[False,True,True])):
                window.GetForegroundWindow.return_value=20
                camera.return_value.grab.side_effect=RuntimeError('等待新画面')
                w.loop()
                return camera.return_value.grab.call_count

        self.assertEqual(restart(),1)
        self.assertIs(w.run_hotel,h)
        self.assertFalse(s.halted)
        self.assertEqual((s.phase,s.done,s.owned,s.registered_at),('room',2,True,15))
        self.assertIsNone(s.pending)
        self.assertTrue(w.live)
        self.assertFalse(halted)
        self.assertEqual(restart(304.),0)
        self.assertFalse(w.live)
        self.assertIn('进程已更换',halted[-1])
        w.configure(w.cfg,True)
        self.assertEqual(restart(),1)
        self.assertIsNot(w.run_hotel,h)
        self.assertTrue(s.halted)
        self.assertIn('任务已重建',s.last_message)
        self.assertFalse(s.retry_kind)

    def test_two_renewals_give_fresh_search_without_third_save(self):
        h=self.hotel
        h.route.confirmed_room=(3,12)
        h.route.steps=41
        h.route.window=763
        h.recovery.floor=3
        h.recovery.total_rooms=12
        h.recovery.repeated.add(3)
        h.recovery.used.add(3)
        h.recovery.stop('仍未过门',retry_kind='route')
        self.check('route')
        self.assertFalse(h.recovery.halted)
        self.assertEqual((h.route.confirmed_room,h.route.window,h.route.steps),((3,12),763,0))
        self.assertEqual(h.recovery.repeated,{3})
        self.assertEqual(h.recovery.used,{3})
        self.assertTrue(h.route.background)

    def test_phase_timeout_keeps_saved_room_and_original_context(self):
        for phase in ('pause','save','tier','renew'):
            r=self.hotel.recovery
            r.phase=phase
            r.floor=3
            r.context=('辉煌岁月层级',4)
            r.stop('未能确认',retry_kind='recovery')
            self.check('recovery')
            self.assertEqual((r.phase,r.context,r.floor),(phase,('辉煌岁月层级',4),3))
            self.assertFalse(r.halted)
            self.assertGreater(r.deadline,113)
        r.stop('每周报酬遮挡',retry_kind='weekly_overlay')
        r.weekly_closed=True
        self.check('weekly_overlay')
        self.assertFalse(r.weekly_closed)

    def test_score_timeout_never_books_another_room_or_reissues_a_gift(self):
        h=self.hotel
        s=h.sprint
        s.week=week_id()
        s.mode='elite'
        s.owned=True
        s.done=2
        s.before=(1800,3000)
        s.claimed.add(1)
        s.awaiting=2
        s.start=10
        s.enter('verify_gift',40)
        result=s.poll(None,None,None,{'hotel_mode':'elite'},110)
        self.assertFalse(result.action)
        self.assertTrue(s.halted)
        self.check('sprint_timeout')
        self.assertFalse(s.halted)
        self.assertEqual((s.phase,s.done,s.awaiting,s.claimed),('verify_gift',2,2,{1}))
        self.assertEqual(s.start,10)
        self.assertTrue(s.owned)

    def test_enter_and_checkout_keep_one_shot_actions(self):
        h=self.hotel
        h.entry.clicked=True
        h.entry.sent={'登记入住'}
        h.entry.word='登记入住'
        h.entry.observe(None,None,110,None,{})
        self.check('enter_wait')
        self.assertTrue(h.entry.clicked)
        self.assertEqual(h.entry.sent,{'登记入住'})
        self.assertFalse(h.entry.observe(None,None,115,None,{}).action)
        h.checkout.sent={'exit'}
        h.checkout.phase='return'
        h.checkout.stop('确认',retry_kind='checkout_wait')
        self.check('checkout_wait')
        self.assertEqual(h.checkout.sent,{'exit'})
        self.assertEqual(h.checkout.phase,'return')
        self.assertFalse(h.checkout.halted)

    def test_stalled_start_phone_cards_discard_queued_clicks(self):
        h=self.hotel
        h.stage='start'
        h.started=True
        h.start_attempts=2
        self.check('start')
        self.assertFalse(h.started)
        h.stage='approach'
        h.path.steps=16
        self.check('approach')
        self.assertEqual(h.path.steps,0)
        h.stage='event'
        h.phone.presses=2
        h.phone.sent={'dialogue'}
        self.check('phone')
        self.assertEqual(h.phone.sent,{'dialogue'})
        h.stage='cards'
        h.route.card_clicks=CARD_ROUNDS
        h.route.pending='card_pick'
        self.check('pick')
        self.assertEqual(h.route.card_clicks,0)
        h.stage='card_notice'
        h.route.notices=3
        self.check('notice')
        self.assertEqual(h.route.notices,0)

    def test_non_retryable_final_results_and_payment_are_not_restarted(self):
        for item in (self.hotel.checkout,self.hotel.sprint,self.hotel.recovery):
            item.stop('终止')
            self.assertFalse(self.hotel.retry_reason(self.seen,10))
            item.halted=False
        self.hotel.reward_page=True
        self.assertFalse(self.hotel.retry_reason(self.seen,10))
        self.hotel.reward_page=False
        self.hotel.recovery.stop('已恢复两次',retry_kind='route')
        self.hotel.bill=(object(),120)
        self.assertFalse(self.hotel.retry_reason(self.seen,110))
        self.hotel.bill=None
        self.assertFalse(self.hotel.retry_reason(Seen('action','click',(40,55)),110))


class AffairsPause(TestCase):
    def run_cafe(self,owner_changed=False):
        task=Coffee()
        self.finished=[]
        task.finished.connect(self.finished.append)
        attempts=[]
        def build(*args,capture_hud):
            self.assertIs(capture_hud,args[0].raw)
            instance=Mock()
            def serve():
                if len(attempts)==1:
                    instance.done=1
                    instance.spent=10
                    instance.coins=257
                    instance._uid='previous-user'
                    raise RuntimeError('菜单未加载')
                return '已继续'
            instance.run.side_effect=serve
            attempts.append(instance)
            return instance
        with patch('coffee.pythoncom'),patch('coffee.locate',return_value=1), \
             patch('coffee.read_only',return_value=False),patch('coffee.core.load_config'), \
             patch('coffee.CafeBot'),patch('coffee.Vision'),patch('coffee.Affairs',side_effect=build), \
             patch('coffee.Bridge',side_effect=[Mock(owner=(1,2)),Mock(owner=(1,3 if owner_changed else 2))]), \
             patch('coffee.resilience.wait_for_retry',return_value=True):
            task.run(True,Plan('daily',2,20))
        return attempts

    def test_standalone_coffee_keeps_spent_and_completed_rounds(self):
        a,b=self.run_cafe()
        self.assertEqual(self.finished,['已继续'])
        self.assertEqual((b.done,b.spent,b.coins),(1,10,257))
        self.assertEqual(b._uid,'previous-user')
        self.assertNotIn('previous-user',self.finished[0])

    def test_another_window_cannot_take_over_spending(self):
        self.assertEqual(len(self.run_cafe(owner_changed=True)),1)
        self.assertIn('游戏窗口发生变化',self.finished[0])

    def test_vine_rechecks_same_game_without_losing_deck_or_replaying_shop(self):
        from vine import VinePlan
        from types import SimpleNamespace
        originals={1:((10,'Y'),(10,'Y'))}
        attempts=[]
        def build(*args):
            instance=SimpleNamespace(started=0,done=0,spent=0,round=0)
            def run():
                if len(attempts)==1:
                    instance.started=1
                    instance.round=2
                    instance._paired_ranks={10}
                    instance._moon_openers=originals
                    instance.shop_entered=True
                    raise RuntimeError('商店画面迟到')
                return '继续中'
            instance.run=run
            attempts.append(instance)
            return instance
        task=Coffee()
        with patch('coffee.pythoncom'),patch('coffee.locate',return_value=1), \
             patch('coffee.read_only',return_value=False),patch('coffee.core.load_config'), \
             patch('coffee.Capture'),patch('coffee.Vision'),patch('coffee.Vine',side_effect=build), \
             patch('coffee.Bridge',return_value=Mock(owner=(1,2))), \
             patch('coffee.resilience.wait_for_retry',return_value=True):
            task.run(True,VinePlan())
        self.assertEqual(len(attempts),2)
        new=attempts[-1]
        self.assertEqual(new._moon_openers,originals)
        self.assertIsNot(new._moon_openers,originals)
        self.assertEqual(new._paired_ranks,{10})
        self.assertTrue(new.resume_keep and new.shop_entered)
        self.assertEqual((new.round,new.started,new.spent),(2,1,0))


class PaymentRecheck(WindowFixture):
    def test_reused_hwnd_and_thread_ids_are_not_the_same_game(self):
        with patch('coffee.is_game',return_value=(1,33,200.)):
            with self.assertRaisesRegex(core.AbortRequested,'窗口已关闭或更换'):
                self.b.check()
        self.win.PostMessage.assert_not_called()

    def setUp(self):
        super().setUp()
        self.b.vine_report=None
        self.b.coffee_click=True
        self.b.payment_check=Mock(return_value=True)
        self.b.raw()

    def test_payment_with_changed_bill_never_reaches_either_input_path(self):
        with patch('coffee.background_input') as back,patch('coffee.perform') as front:
            for focus,sync in ((2,False),(2,True),(1,True)):
                self.focus(focus)
                self.b.cursor_sync=sync
                self.b.last_background=None
                check=Mock(return_value=False)
                self.b.click((1728,1320),entry_check=check)
                check.assert_called_once()
            back.assert_not_called()
            front.assert_not_called()

    def test_missing_bill_predicate_does_not_authorize_a_click(self):
        with self.assertRaises(core.AbortRequested) as refused:
            self.b.click((1728,1320))
        self.assertTrue(refused.exception.final)
        self.assertEqual(self.buttons(),[])

    def test_changed_bill_during_idle_wait_blocks_post(self):
        def stalled(h,move,seen,cfg,allowed,dims):
            return cfg['refresh']()
        check=Mock(side_effect=(True,False))
        with patch('coffee.background_input',side_effect=stalled):
            self.b.click((1728,1320),entry_check=check)
        self.assertEqual(check.call_count,2)
        self.assertEqual(self.buttons(),[])
