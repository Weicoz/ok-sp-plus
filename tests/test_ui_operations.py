"""Anonymous decision/delivery/feedback correlation. No real capture or input."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

import numpy as np

import daily
import entry
from actions import InputAttempt
from diagnostics import build_diagnostics
from hotel_route import Route
from replay import Journal, load_jsonl
from tests import test_daily_ledger, test_entry, test_hotel_motion, test_hotel_sprint_worker, test_ui_guard
from ui_guard import HotelTrace, UiOperation, hotel_observation, ui_operations
from vine import Vine, VinePlan
from vision import Seen


class Operations(TestCase):
    def setUp(self):
        self.events=self.enterContext(patch('ui_guard._OPERATIONS',Journal(300)))
        self.enterContext(patch('ui_guard.UI_TRACE',Journal(100)))

    def check(self,step,reasons,*,bg=True):
        rows=[r for r in ui_operations() if r['step']==step][-3:]
        self.assertEqual([r['phase'] for r in rows],['decision','dispatch','feedback'])
        self.assertEqual([r['reason'] for r in rows],reasons)
        self.assertEqual(len({r['op_id'] for r in rows}),1)
        self.assertEqual({r['background'] for r in rows},{bg})
        elapsed=[r['elapsed_ms'] for r in rows]
        self.assertEqual(sorted(elapsed),elapsed)
        return rows[-1]

    def test_export_allowlist_and_legacy_journal(self):
        import resilience
        self.enterContext(patch('resilience._PAUSES',Journal(120)))
        backoff=resilience.PauseBackoff()
        backoff.next('UID:1234567890',task='daily')
        with backoff.waiting():pass
        UiOperation('vine','private','card_retry',True).finish('cancelled')
        op=UiOperation('hotel','door_walk','door_aligned',True,score=float('nan'))
        op.dispatch('sent')
        op.finish('UID 1000000233',score=2)
        op.finish('verified')
        legacy=[{'seq':1,'kind':'state'}, {'seq':2,'kind':'input','op_id':op.op_id}]
        with tempfile.TemporaryDirectory() as folder:
            dest=build_diagnostics(Path(folder)/'diag.zip',logs_dir=folder,cfg={},replay=legacy)
            with ZipFile(dest) as z:
                manifest=json.loads(z.read('manifest.json'))
                restored=load_jsonl(z.read('operation-events.jsonl').decode('utf8'))
        self.assertEqual(legacy,restored)
        self.assertEqual(manifest['ui_operations'],ui_operations())
        self.assertEqual(manifest['pause_events'],resilience.pause_events())
        self.assertNotIn('1234567890',str(manifest['pause_events']))
        self.assertEqual([r['phase'] for r in manifest['pause_events']],['paused','recheck'])
        self.assertEqual(manifest['ui_summary']['background'],
                         dict(decisions=1,delivered=1,feedback={'unconfirmed':1}))
        for snippet in ('private','1000000233','score'):
            self.assertNotIn(snippet,json.dumps(ui_operations()))

    def sent_reset(self):
        from tests import test_hotel_unstuck
        f=test_hotel_unstuck.HotelReset()
        f.setUp()
        f.pause()
        self.assertFalse(f.see(12.).action)
        seen=f.see(12.2)
        self.assertTrue(f.r.still_valid(f.v,f.img))
        t=HotelTrace()
        h=NS(sprint=NS(pending=None,halted=False),recovery=f.r,stage='doors')
        t.observe(h,seen,True,12.2,{},doors=True)
        link=t.link()
        t.dispatch(True,InputAttempt(),12.2)
        f.r.record(12.2)
        t.end_frame()
        def poll(now,stage='doors'):
            view=f.see(now,stage)
            t.observe(h,view,True,now,{},doors=True)
            t.end_frame()
        return f,t,poll,link['op_id']

    def test_reset_countdown_is_only_an_observation_until_stable_room(self):
        f,t,poll,op_id=self.sent_reset()
        poll(12.4)
        poll(14.)
        f.rows[546]=[('2s',639,346)]
        poll(18.)
        poll(19.)
        phases=[('decision','reset_button_verified'),('dispatch','sent'),('observation','reset_wait')]
        self.assertEqual([(r['phase'],r['reason']) for r in ui_operations()],phases)
        self.assertEqual(t.pending.op_id,op_id)
        f.rows[546]=[]
        t.capture_gap('stale_frame')
        with patch('hotel_resume.floor_number',return_value=(3,12)):
            poll(19.4)
            poll(19.6)
            self.assertEqual(len(ui_operations()),3)
            f.img[300:362,400:462]=38
            poll(19.8)
        rows=ui_operations()
        self.assertEqual({(r['step'],r['op_id']) for r in rows},{('recover_unstuck',op_id)})
        self.assertEqual([(r['phase'],r['reason']) for r in rows],phases+[('feedback','room_verified')])
        self.assertEqual(rows[-1]['capture_gap'],'stale_frame')
        self.assertIsNone(t.pending)
        allowed={'seq','time','kind','op_id','task','step','phase','reason','background',
                 'elapsed_ms','observed_ms','capture_gap'}
        for row in rows:
            self.assertFalse(set(row)-allowed)
        self.assertEqual({r['task'] for r in rows},{'hotel'})

    def test_reset_still_paused_interrupted_or_timed_out_is_not_confirmed(self):
        for case,reason in [('pause','same_page'),('timeout','timeout'),('stop','stopped')]:
            with self.subTest(case=case):
                f,t,poll,op_id=self.sent_reset()
                if case=='pause':
                    poll(19.,'')
                else:
                    f.rows[546]=[('重置中断.',646,405)]
                    for now in (14.,16.,18.):poll(now)
                    if case=='timeout':poll(33.)
                    else:t.interrupt('stopped')
                rows=[r for r in ui_operations() if r['op_id']==op_id]
                self.assertEqual([r['reason'] for r in rows if r['phase']=='feedback'],[reason])
                self.assertEqual(sum(r['reason']=='reset_interrupted' for r in rows),int(case!='pause'))
                self.assertEqual(sum(r['phase']=='dispatch' for r in rows),1)

    def test_camera_and_spatial_path_signals_survive_export_with_matching_action(self):
        from tests import test_hotel_camera14, test_hotel_parallax14
        from ui_guard import emit_motion
        camera=test_hotel_camera14.CameraFeedback()
        route=camera.fresh()
        route.pending='search'
        h=NS(route=route,sprint=NS(pending=None,halted=False))
        t=HotelTrace()
        route.note_camera(1.,camera.quiet,camera.sent)
        t.observe(h,Seen('private','turn_right'),True,1.4,{},doors=True)
        turn=t.link()['op_id']
        t.dispatch(True,InputAttempt(),1.4)
        t.end_frame()
        with hotel_observation() as evidence:
            route.note_camera(1.8,camera.quiet,camera.sent)
            emit_motion('door_turn_right','still',.9,400)
        t.observe(h,Seen('private'),True,1.8,evidence,doors=True)
        table=test_hotel_parallax14.TableRoute()
        self.addCleanup(table.doCleanups)
        table.setUp()
        f=table.flow
        self.assertFalse(f.frame(2.1,4).action)
        with hotel_observation() as evidence:
            step=f.frame(2.3,5,dispatch=False)
        self.assertEqual(step.action,'right')
        t.observe(f.h,step,True,2.3,evidence,doors=True)
        side=t.link()['op_id']
        t.dispatch(True,InputAttempt(),2.3)
        t.end_frame()
        t.interrupt('stopped')
        with tempfile.TemporaryDirectory() as folder:
            dest=build_diagnostics(Path(folder)/'diag.zip',logs_dir=folder,cfg={})
            with ZipFile(dest) as z:manifest=json.loads(z.read('manifest.json'))
        trace={r['seq']:r for r in manifest['ui_trace']}
        links=[r for r in manifest['ui_operations'] if 'trace_seq' in r]
        self.assertEqual([(r['op_id'],r['phase'],r['trace_step'],r['reason']) for r in links],[
            (turn,'feedback','door_camera','no_response'),(side,'decision','door_detour_right','spatial_path')])
        for row in links:
            source=trace[row['trace_seq']]
            self.assertEqual((row['trace_step'],row['reason']),(source['step'],source['result']))
        self.assertNotIn('private',str(manifest))
        from ui_guard import trace_ui
        for _ in range(100):trace_ui('hotel','door_walk','still')
        self.assertEqual(links,[r for r in ui_operations() if 'trace_seq' in r])

    def test_route_reason_does_not_replace_the_measured_motion_step(self):
        t=HotelTrace()
        h=NS(route=NS(pending=''),sprint=NS(pending=None,halted=False))
        for reason,move,step in [('reframe_back','back','door_back'),('uncover_edge','left','door_side_left'),
                                 ('pillar_clear','right','door_side_right'),('reframe','left','door_side_left')]:
            h.route.pending=reason
            t.observe(h,Seen('private',move),True,1.,{},doors=True)
            t.dispatch(True,InputAttempt(),1.)
            t.end_frame()
            t.observe(h,Seen('private'),True,1.5,dict(motion=(step,'still',.9,500)),doors=True)
            self.check(step,[reason,'sent','no_response'])

    def test_bounded_even_when_in_flight_and_snapshot_is_independent(self):
        first=UiOperation('entry','monthly','consecutive_frames',False)
        for _ in range(110):
            UiOperation('daily','claim','budget_guard',True).finish('blocked')
        first.finish('timeout')
        rows=ui_operations()
        self.assertLessEqual(len(rows),300)
        self.assertNotIn(first.op_id,{r['op_id'] for r in rows})
        rows[-1]['reason']='not_persisted'
        self.assertEqual(ui_operations()[-1]['reason'],'blocked')
        self.assertEqual(rows[0]['phase'],'decision')

    def test_archive_redacts_capture_and_last_state_even_when_journal_is_redacted(self):
        private=r'UID:1234567890 C:\Users\Example Person\app\logs account=Alice demo@example.org'
        with tempfile.TemporaryDirectory() as folder:
            Path(folder,'assistant.log').write_text(private,encoding='utf8')
            dest=build_diagnostics(Path(folder)/'diag.zip',logs_dir=folder,cfg={'username':'Alice'},
                replay=[dict(seq=1,kind='state',label=private)],events=[private],
                health={'window':{'hwnd':96811,'width':1280},'events':[private]})
            with ZipFile(dest) as z:
                for name in z.namelist():
                    content=z.read(name).decode('utf8')
                    for value in ('1234567890','Example','Person','Alice','example.org','96811'):
                        self.assertNotIn(value,content,name)
                self.assertEqual(json.loads(z.read('capture-health.json'))['window']['width'],1280)

    def test_background_motion_feedback_and_repeated_unresponsive_walk(self):
        trace=HotelTrace()
        route=Route()
        route.background=True
        route.floor=6
        suite=NS(route=route,sprint=NS(pending=None,halted=False))
        g=test_hotel_motion.landscape()
        route.feedback(g,0.,('normal',720,190))
        for i,(move,x,feedback) in enumerate((('turn_right',680,'calibrated'),
                                             ('walk',680,'no_response'),('walk',680,'no_response'))):
            t=i*.55+.1
            point=(720 if not i else x,190)
            route.propose('normal','secret',point,move)
            d=route.propose('normal','secret',point,move)
            trace.observe(suite,d,True,t,{},doors=True)
            trace.dispatch(True,InputAttempt(),t)
            self.assertTrue(route.record(move,t))
            trace.end_frame()
            if not i:g=test_hotel_motion.moved(g,-40)
            with hotel_observation() as evidence:
                route.feedback(g,t+.4,('normal',x,190))
            trace.observe(suite,Seen('new'),True,t+.4,evidence,doors=True)
            row=self.check('door_'+move,['marker_alignment' if not i else 'door_aligned','sent',feedback])
            self.assertEqual(row['observed_ms'],400)
            self.assertGreater(row['score'],0)
        self.assertEqual(len(ui_operations()),9)
        self.assertNotIn('secret',str(ui_operations()))
        self.assertEqual(ui_operations()[-1]['repeat_of'],ui_operations()[-4]['op_id'])

    def test_sparse_sample_records_change_only_not_motion_or_progress(self):
        tr=HotelTrace()
        hotel=NS(route=NS(pending='normal'),sprint=NS(pending=None,halted=False))
        frame=np.full((720,1280,3),30,np.uint8)
        for i,value in enumerate((30,30,140)):
            tr.observe(hotel,Seen('private','walk'),True,1.+i,{},doors=True,frame=frame*0+value)
            tr.dispatch(True,InputAttempt(),1.+i)
            tr.end_frame()
        rows=[r for r in ui_operations() if r['phase']=='feedback']
        self.assertEqual([r['reason'] for r in rows],['visual_still','visual_change'])
        self.assertEqual(rows[0]['frame_delta'],0)
        self.assertGreater(rows[1]['frame_delta'],.4)
        tr.interrupt()
        self.assertIsNone(tr.sample)
        self.assertNotIn('private',json.dumps(ui_operations()))

    def test_hotel_cards_pause_save_renew_enter_and_start_have_ids(self):
        tr=HotelTrace()
        hotel=NS(route=NS(pending=''),sprint=NS(pending=None,halted=False,phase='room'),
                 recovery=NS(last=None,phase=''),entry=NS(target=True,word=''))
        def action(stage,move,pending,stamp,label=''):
            hotel.stage=stage
            hotel.route.pending=pending
            tr.observe(hotel,Seen(label,move),True,stamp,{},doors=stage=='doors')
            self.assertTrue(tr.link())
            tr.dispatch(True,InputAttempt(),stamp)
            tr.end_frame()
        action('','click','',0.)
        hotel.entry.word='登记入住'
        action('','click','',1.,'登记入住')
        action('start','F','',2.)
        tr.observe(hotel,Seen('battle'),True,3.,{},battle=True)
        action('cards','hotel_card','card_pick',4.)
        action('cards','F','card_f',5.)
        for i,(key,move) in enumerate((('pause','menu'),('save','click'),('renew','click'))):
            hotel.recovery.last=(key,None)
            action('doors',move,'',6.+i)
            hotel.recovery.phase=key
        tr.observe(hotel,Seen('已返回原房间，重新找门'),True,9.,{})
        rows=[r for r in ui_operations() if r['phase']=='feedback']
        self.assertEqual([r['step'] for r in rows],['select_tier','stay','battle_start','card_pick',
                         'card_confirm','recover_pause','recover_save','recover_renew'])
        self.assertEqual(rows[-1]['reason'],'room_verified')
        self.assertEqual(rows[2]['reason'],'battle_confirmed')

    def test_loading_gap_keeps_verified_exit_link_until_rechecked_back(self):
        tr=HotelTrace()
        d=Seen('summary','click')
        sprint=NS(pending=('exit',None,None,d),phase='summary',halted=False)
        tr.observe_sprint(sprint,d,True,1.)
        tr.dispatch(True,InputAttempt(),1.)
        tr.end_frame()
        tr.capture_gap('stale_frame')
        sprint.phase='score'
        sprint.pending=None
        tr.observe_sprint(sprint,None,True,7.)
        self.assertEqual(len(ui_operations()),2)
        sprint.pending=('back',None,None,d)
        tr.observe_sprint(sprint,d,True,13.)
        row=self.check('exit',['summary_verified','sent','page_changed'])
        self.assertEqual(row['capture_gap'],'stale_frame')

    def test_background_worker_sprint_esc_changed_and_partial_dispatch(self):
        fixture=test_hotel_sprint_worker.BackgroundSprint()
        fixture.run_step('room')
        row=self.check('pause',['room_verified','sent','stopped'])
        self.assertEqual(fixture.inputs[0]['op_id'],row['op_id'])
        fixture.run_step('room',changed='room')
        self.assertFalse(fixture.inputs)
        self.check('pause',['room_verified','cancelled','changed'])
        fixture.run_step('preview',changed='partial')
        self.check('confirm',['settlement_verified','unknown','unconfirmed'])

    def test_sprint_awaits_fresh_observation_and_times_out(self):
        tr=HotelTrace()
        d=Seen('sprint','menu')
        sprint=NS(pending=('pause',(0,0),None,d),phase='room',halted=False)
        hotel=NS(sprint=sprint)
        tr.observe(hotel,d,True,1.,{})
        tr.dispatch(True,InputAttempt(),1.)
        tr.end_frame()
        sprint.pending=None
        sprint.phase='paused'
        tr.observe(hotel,Seen('waiting'),True,2.,{})
        self.assertEqual(len(ui_operations()),2)
        sprint.halted=True
        tr.observe(hotel,Seen('速刷 · 等待暂停菜单超时，已停止操作'),True,31.,{})
        self.check('pause',['room_verified','sent','timeout'])

    def test_background_score_only_no_fake_input(self):
        fixture=test_hotel_sprint_worker.BackgroundSprint()
        for change,reason in (('','increased'),('drop','balance_drop')):
            fixture.run_step('score',changed=change)
            row=self.check('settlement',['score_verified','read_only',reason])
            self.assertEqual(fixture.results[0]['op_id'],row['op_id'])
            self.assertFalse(fixture.inputs)
        tr=HotelTrace()
        status=NS(sprint=NS(pending=None,halted=True))
        tr.observe(status,Seen('速刷 · 功绩已满'),True,30.,{})
        self.check('settlement',['score_verified','read_only','score_full'])

    def test_monthly_retry_and_return_to_world(self):
        claim=entry.Cue('monthly',(640,565),'28')
        close=entry.Cue('monthly_close',(640,565),'28')
        frames=[(10,claim)]*4+[(10,close)]*6+[(10,entry.Cue('world'))]*3
        result,_,_=test_entry.TestEntry().replay(frames,background=True,step=1.3)
        self.assertEqual(result,entry.READY)
        self.check('monthly',['card_retry','sent','page_changed'])
        self.check('monthly_close',['card_retry','sent','world_confirmed'])
        self.assertEqual(sum(r['reason']=='no_response' for r in ui_operations()),2)
        self.assertEqual(ui_operations()[3]['retry_of'],ui_operations()[0]['op_id'])

    def test_vine_key_retry_link_and_stop_after_sent(self):
        from ui_guard import note_gesture
        bridge=Mock(last_background=True)
        bot=Vine(bridge,Mock(),VinePlan(),Mock())
        def sent():note_gesture(True,True)
        bot.ui_gesture('enter_table','prompt_verified',sent)
        bot.ui_gesture('enter_table','button_retry',sent)
        bot.ui_finish('page_changed')
        row=self.check('enter_table',['button_retry','sent','page_changed'])
        self.assertEqual(row['retry_of'],ui_operations()[0]['op_id'])
        def pause_interrupted():
            sent()
            raise RuntimeError('stop')
        with self.assertRaises(RuntimeError):
            bot.ui_gesture('select','hand_verified',pause_interrupted)
        self.check('select',['hand_verified','sent','interrupted'])

    def test_coffee_dispatch_and_receipt_are_separate_from_ledger_commit(self):
        from affairs import LeisureLedgerError, Plan
        from tests.test_affairs_ledger import TestAffairsLedger
        from ui_guard import note_gesture
        for success in (True,False):
            task=TestAffairsLedger().cafe(Plan('peak',1,10),10)
            task.bridge.last_background=True
            def pay(charge):
                note_gesture(True,True)
                if not success:raise RuntimeError('账单待核实')
                return 32
            task.pay_and_verify=pay
            with patch('affairs.click720') as exit_button:
                if success:
                    self.assertEqual(task.collect(),32)
                    self.assertEqual(task.ledger.spent('leisure'),10)
                    exit_button.assert_called_once()
                else:
                    with self.assertRaises(LeisureLedgerError):task.collect()
                    self.assertEqual(task.ledger.pending,('leisure',10))
                    exit_button.assert_not_called()
            self.check('bill',['balance_check','read_only','verified'])
            event=self.check('claim',['payment_verified','sent','receipt_confirmed' if success else 'interrupted'])
            self.assertEqual(event['task'],'coffee')

    def test_daily_bill_late_capture_no_debit(self):
        route=daily.Route.__new__(daily.Route)
        route.epoch=0
        route.last_background=True
        route.stamp=0.
        route.shape=(1280,720)
        route.wait=Mock()
        route.valid=lambda:True
        stamps=iter((.05,.31,8.))
        def frame():
            route.stamp=next(stamps)
            return np.ones((720,1280,3),np.uint8)
        route.frame=frame
        with patch('daily.clock',side_effect=lambda:route.stamp),self.assertRaises(RuntimeError):
            route.stable(lambda a:44,'unverified',timeout=7,still=daily.dv.claim_balance)
        self.check('bill',['balance_check','read_only','timeout'])
        self.assertFalse(any(r['reason']=='sent' for r in ui_operations()))

    def test_daily_receipt_confirmed_after_dispatch_and_stale_debit_cancelled(self):
        for delay in (0.,3.):
            fixture=test_daily_ledger.DailyAccounts()
            self.addCleanup(fixture.doCleanups)
            fixture.setUp()
            route=fixture.route(budget=60,background=True)
            del route.click
            route.stable.side_effect=[daily.dv.Bill(200,30,2,2),(30,2)]
            route.last_background=True
            route.stamp=1.
            route.shape=(1280,720)
            route.wait=Mock()
            with (patch('daily.clock',return_value=1.+delay),patch('daily.w') as win,
                  patch('daily.perform') as front,patch('daily.background_input',return_value=True) as bg):
                win.GetForegroundWindow.return_value=900
                if delay:
                    with self.assertRaises(RuntimeError):route.payout()
                    self.check('claim',['payment_verified','cancelled','stale_frame'])
                    bg.assert_not_called()
                else:
                    self.assertFalse(route.payout())
                    self.check('claim',['payment_verified','sent','receipt_confirmed'])
                    self.assertEqual(bg.call_count,2)
                front.assert_not_called()

    def test_covered_card_and_cancelled_layout_change(self):
        fixture=test_ui_guard.BackgroundMenus()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        before=test_ui_guard.cards_frame(10)
        after=test_ui_guard.cards_frame(10,picked=(3,))
        fixture.b.cam.grab.side_effect=lambda *_:after if fixture.buttons() else before
        fixture.bot.set_selection(test_ui_guard.CARDS,(),(3,))
        self.check('select',['hand_verified','sent','selection_changed'])
        fixture.b.cam.grab.side_effect=None
        fixture.b.cam.grab.return_value=test_ui_guard.cards_frame(8,dx=-7)
        layout=test_ui_guard.hand_layout(test_ui_guard.gray(test_ui_guard.cards_frame(8)))
        with self.assertRaises(test_ui_guard.core.AbortRequested):
            fixture.bot._toggle_card(2,layout,(),(2,),lambda a,g:())
        self.check('select',['hand_verified','cancelled','cancelled'])
        self.assertEqual(len(fixture.buttons()),2)
        fixture.send.assert_not_called()
