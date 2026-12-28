"""Offline worker decisions. Every window and input in these tests is a stub."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
from zipfile import ZipFile

import numpy as np
import daily
import hotel_entry
import patrol
from actions import DEFAULTS,InputAttempt
from combat_health import CombatHealth,HoldTrace,IncidentBuffer
from diagnostics import build_diagnostics
from quest import Objective,Quest
from replay import Journal
from rotation_driver import Director
from screen import StaleFrame
from team_workshop import preset
from ui_guard import HotelTrace,OperationLog,TaskTrace,UiOperation,ui_operations
from vision import Seen
from worker import Worker


class TaskOperations(unittest.TestCase):
    def setUp(self):
        self.log=self.enterContext(patch('ui_guard._OPERATIONS',OperationLog()))
        self.frame=np.zeros((720,1280,3),np.uint8)

    def check(self,step,delivery,feedback):
        rows=[r for r in ui_operations() if r['step']==step][-3:]
        self.assertEqual([r['phase'] for r in rows],['decision','dispatch','feedback'])
        self.assertEqual([r['reason'] for r in rows[1:]],[delivery,feedback])
        self.assertEqual(len({r['op_id'] for r in rows}),1)
        self.assertTrue(all(r['background'] is True for r in rows))
        return rows[-1]

    def story(self,refresh=True,*,gap=False,partial=False):
        worker=Worker()
        worker.configure(dict(DEFAULTS,skip=True,background=True),True)
        skip=Seen('私人对话 uid:1234567890','skip',(144,222))
        frames=[self.frame,self.frame,StaleFrame() if gap else self.frame]
        with (patch('worker.Capture') as cam,patch('worker.Vision') as vision,patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.Guard.observe',return_value=None),
              patch('worker.story_pointer',return_value=True),patch('worker.story_recheck',return_value=refresh),
              patch('worker.perform') as front,patch('worker.background_input') as post,
              patch('worker.CLOCK',side_effect=lambda:10+.15*cam.return_value.grab.call_count),
              patch.object(worker.exit,'wait',side_effect=lambda _:cam.return_value.grab.call_count>=3)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            cam.return_value.grab.side_effect=frames
            vision.return_value.scan.side_effect=[skip,skip,Seen('探索中')]
            def send(h,move,seen,cfg,*args):
                cfg['attempt'].pressed=True
                return not partial
            post.side_effect=send
            worker.loop()
        front.assert_not_called()
        self.assertEqual(post.call_count,int(refresh))
        self.assertNotIn('私人对话',str(ui_operations()))
        return [r for r in worker.journal.snapshot() if r['kind']=='input']

    def test_story_worker_joins_input_and_new_world_frame(self):
        rows=self.story()
        feedback=self.check('skip','sent','world_confirmed')
        self.assertEqual(rows[0]['op_id'],feedback['op_id'])

    def test_story_changed_before_click_partial_press_or_capture_gap(self):
        self.assertFalse(self.story(False))
        self.check('skip','cancelled','changed')
        self.story(partial=True)
        self.check('skip','unknown','unconfirmed')
        self.story(gap=True)
        self.check('skip','sent','stale_frame')

    def test_quest_only_uses_fresh_readings_for_same_goal(self):
        for dist,name,expected in [(21,'前往码头','approaching'),(25,'前往码头','no_progress'),
                                   (30,'前往码头','distance_increased'),(3,'寻找马车','objective_changed')]:
            q=Quest()
            trace=TaskTrace()
            seen=q.navigation(Objective('姓名','前往码头',25),(640,200),True,1.)
            trace.observe(seen,True,1.,quest=q)
            trace.choose(seen.action,True,1.,quest=True)
            trace.delivered(True,InputAttempt())
            trace.end_frame()
            trace.observe(seen,True,1.1,quest=q)
            self.assertEqual(ui_operations()[-1]['phase'],'dispatch')
            fresh=q.navigation(Objective('姓名',name,dist),(640,200),True,1.4)
            trace.observe(fresh,True,1.4,quest=q)
            self.check('walk','sent',expected)
        self.assertNotIn('码头',str(ui_operations()))

    def test_same_dialog_retries_and_f8(self):
        t=TaskTrace()
        first=t.choose('confirm',True,1.)
        t.delivered(True,InputAttempt())
        t.end_frame()
        t.observe(Seen('隐私','confirm'),True,1.5)
        self.check('confirm','sent','dialog_visible')
        t.choose('confirm',True,4.)
        t.interrupt('stopped')
        self.assertEqual(self.check('confirm','cancelled','stopped')['retry_of'],first.op_id)

    def test_defense_attempts_are_linked_and_need_two_clear_frames(self):
        for action in ('guard','dodge'):
            journal=Journal()
            health=CombatHealth(journal,IncidentBuffer(),Mock())
            for decision,stamp in [('first',1.),('repeat',1.2)]:
                health.observe(self.frame,stamp,True,action,decision)
                retry=health.pending.operation.op_id if health.pending else None
                t=TaskTrace()
                op=t.choose(action,True,stamp,repeat=decision=='repeat',retry_of=retry)
                t.delivered(True,InputAttempt(),external=True)
                row=journal.add('input',background=True,move=action,result='sent',**op.link())
                health.dispatched(row,stamp,decision,op)
            self.assertEqual(ui_operations()[-1]['reason'],'prompt_persistent')
            health.observe(self.frame,1.3,True,'',None)
            self.assertFalse(op.closed)
            health.observe(self.frame,1.4,True,'',None)
            self.assertEqual(ui_operations()[-1]['reason'],'prompt_cleared')
            self.assertEqual(ui_operations()[-1]['retry_of'],retry)
            self.assertEqual(journal.snapshot()[-1]['op_id'],op.op_id)

    def test_worker_keeps_recognition_input_and_feedback_in_the_selected_journal(self):
        from tests.test_defense import hud
        worker=Worker()
        worker.journal=Journal(5000)
        worker.configure(dict(DEFAULTS,auto_combat=True,assume_combat=True,background=True),True)
        captures=[hud('guard','guard'),hud(),hud()]
        with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),
              patch('worker.perform') as front,patch('worker.background_input',return_value=True),
              patch.object(worker.attack,'update',return_value=False),
              patch('worker.CLOCK',side_effect=lambda:10+.1*cam.return_value.grab.call_count),
              patch.object(worker.exit,'wait',side_effect=lambda _:cam.return_value.grab.call_count>=3)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            cam.return_value.grab.side_effect=captures
            worker.loop()
        front.assert_not_called()
        events=worker.journal.snapshot()
        decision,dispatch,feedback=ui_operations()
        cue,=[r for r in events if r['seq']==decision['evidence_seq']]
        self.assertEqual(cue['decision'],'first')
        self.assertEqual(dispatch['reason'],'sent')
        self.assertEqual(feedback['reason'],'prompt_cleared')
        result,=[r for r in events if r['kind']=='defense_feedback']
        first,=[r for r in events if r['seq']==result['input_seq']]
        self.assertEqual(first['op_id'],decision['op_id'])
        self.assertEqual(result['op_id'],feedback['op_id'])

    def test_souvenir_and_hourglass_have_concrete_steps(self):
        hotel=SimpleNamespace(sprint=SimpleNamespace(pending=None,phase='room',halted=False),
                              route=SimpleNamespace(pending='card_pick'),stage='souvenir',
                              path=SimpleNamespace(stalled=0))
        t=HotelTrace()
        def move(action,stamp):
            t.observe(hotel,Seen('private',action),True,stamp,{})
            t.dispatch(True,InputAttempt(),stamp)
            t.end_frame()
        move('click',1.)
        hotel.route.pending='card_f'
        move('F',2.)
        self.check('card_pick','sent','page_changed')
        hotel.stage='approach'
        hotel.route.pending=None
        move('near',3.)
        self.check('card_confirm','sent','page_changed')
        hotel.path.stalled=1
        move('near',4.)
        t.interrupt('stopped')
        feedback=[r['reason'] for r in ui_operations() if r['phase']=='feedback']
        self.assertEqual(feedback[-2:],['no_progress','stopped'])

    def test_keepalive_is_not_a_new_delivery(self):
        trace=HoldTrace()
        attack=SimpleNamespace(posted=None,held=False,hits=1,refreshes=0,defend_until=0.)
        for n in range(100):
            stamp=1.+n*.025
            trace.observe(self.frame,stamp)
            trace.before(attack,True,stamp)
            attack.posted=True
            if n in (15,30,45):attack.refreshes+=1
            trace.after(attack,True,self.frame,True,stamp)
            self.frame[200:410]=n
        self.assertEqual(self.check('hold','sent','player_change')['reposts'],3)
        self.assertEqual(len(ui_operations()),3)

    def test_icon_needs_two_frames_and_link_survives_export(self):
        journal=Journal()
        d=Director(preset('cinderella'),journal,Mock())
        d.background=True
        d.rotation=Mock(slot=1,step=2,reason='',rounds=0)
        with (patch.object(d,'decide',return_value='E'),patch('rotation_driver.down',return_value=False),
              patch('rotation_driver.time.monotonic',return_value=1.)):
            d.tick(self.frame,1.,None,Mock(),Mock(return_value=True),1,{},lambda:True,None)
        d.skill_feedback(1.1,1,False,False)
        self.assertEqual(ui_operations()[-1]['phase'],'dispatch')
        d.skill_feedback(1.2,1,False,False)
        row=self.check('skill_e','sent','icon_dim')
        with tempfile.TemporaryDirectory() as folder:
            path=build_diagnostics(Path(folder)/'x.zip',logs_dir=folder,cfg={},combat_status={},
                                   replay=journal.snapshot())
            with ZipFile(path) as f:
                self.assertEqual(json.loads(f.read('combat-feedback.json'))[-1]['op_id'],row['op_id'])
                task=json.loads(f.read('manifest.json'))['ui_by_task']['combat']['background']
                self.assertEqual(task['feedback'],{'icon_dim':1})

    def rotation(self):
        d=Director(preset('detective'),Journal(),Mock())
        d.background=True
        d.rotation=Mock(slot=1,step=2,reason='',rounds=0)
        self.enterContext(patch('rotation_driver.down',return_value=False))
        clock=self.enterContext(patch('rotation_driver.time.monotonic'))
        def tick(key,now,sent=True):
            clock.return_value=now
            with patch.object(d,'decide',return_value=key):
                d.tick(self.frame,now,None,Mock(),Mock(return_value=sent),1,{},lambda:True,None)
        return d,tick

    def test_switch_retries_without_claiming_a_character_change(self):
        d,tick=self.rotation()
        tick('2',1.)
        first=d.switch_op.op_id
        tick('2',3.)
        self.assertEqual(d.switch_op.retry_of,first)
        self.assertEqual(ui_operations()[2]['reason'],'no_response')
        d.reset()
        self.check('switch','sent','interrupted')

    def test_charge_uses_dispatch_result_not_thread_start(self):
        d,tick=self.rotation()
        tick('holdE',1.,False)
        d.reset()
        self.check('charge','not_sent','cancelled')
        d2,tick2=self.rotation()
        tick2('holdE',2.)
        self.assertEqual(ui_operations()[-1]['phase'],'decision')
        d2.reset()
        self.check('charge','sent','interrupted')

    def test_taps_merge_until_visual_measurement(self):
        d,tick=self.rotation()
        tick('tap',1.)
        tick('tap',1.2)
        tick('tap',1.4)
        self.frame.fill(80)
        tick('idle',1.6)
        self.assertEqual(self.check('tap','sent','visual_change')['reposts'],2)
        self.assertEqual(len(ui_operations()),3)

    def test_quest_counter_only_advances_after_real_ocr(self):
        q=Quest()
        t=TaskTrace()
        reader=Mock()
        reader.words.side_effect=[[('击败敌人 1/5',10,10)],[('击败敌人 2/5',10,10)]]
        with patch('quest.score',return_value=.9):
            for stamp in (1.,1.1,1.4,1.7):
                seen=q.combat(self.frame,reader,stamp)
                t.observe(seen,True,stamp,quest=q,battle=True)
                if stamp==1.1:
                    t.choose(seen.action,True,stamp,quest=True)
                    t.delivered(True,InputAttempt())
                    t.end_frame()
                if stamp==1.4:self.assertEqual(ui_operations()[-1]['phase'],'dispatch')
        self.check('attack','sent','counter_increased')

    def test_patrol_verifies_measured_end_not_dispatch_or_route_name(self):
        p=Mock()
        p._play_route=patrol.Patrol._play_route.__get__(p)
        p._play_steps=patrol.Patrol._play_steps.__get__(p)
        p._release_all.return_value=True
        job=patrol._Job('play')
        job.latest=Mock(side_effect=[(float('inf'),1),(float('inf'),2)])
        route=dict(name='私人路线',duration_ms=2,steps=[dict(keys=['W'],ms=2)],
                   landmarks=[dict(ms=0,signature='private'),dict(ms=2,signature='secret')])
        with (patch('patrol.position.decode',side_effect=[1,2]),
              patch('patrol.position.offset',return_value=(0,0)),
              patch('patrol.position.camera_match',return_value=True)):
            patrol.Patrol._play_loop(p,job,11,22,(1280,720),route,True)
        self.check('start','read_only','landmark_verified')
        self.check('section','sent','landmark_verified')
        route.pop('landmarks')
        patrol.Patrol._play_loop(p,job,11,22,(1280,720),route,True)
        self.check('timed','sent','no_measurement')
        p._play_ok.side_effect=patrol._Stop('F8')
        with self.assertRaises(patrol._Stop):
            patrol.Patrol._play_loop(p,job,11,22,(1280,720),route,True)
        self.check('timed','cancelled','stopped')
        for label in ('私人路线','secret','private'):self.assertNotIn(label,str(ui_operations()))

    def test_fast_streams_are_bounded_and_do_not_evict_menus(self):
        UiOperation('daily','bill','budget_guard',True).finish('blocked')
        for _ in range(120):
            for task,step in [('combat','hold'),('story','skip'),('quest','attack'),('patrol','section')]:
                UiOperation(task,step,'action_visible',True).finish('cancelled')
        rows=ui_operations()
        self.assertEqual(rows[0]['task'],'daily')
        self.assertEqual(len(rows),3+150+60+90+90)
        self.assertEqual([r['seq'] for r in rows],sorted({r['seq'] for r in rows}))
        for _ in range(120):UiOperation('hotel','door_walk','door_aligned',True).finish('no_response')
        rows=ui_operations()
        self.assertEqual(rows[0]['task'],'daily')
        self.assertEqual(len(rows),3+150+60+90+90+300)

    def handoff(self,reads):
        r=daily.Route.__new__(daily.Route)
        r.h,r.identity,r.shape=1,(1,77),(720,1280)
        r.plan=SimpleNamespace(background=True,cursor_sync=True,mouse_guard=True,group='')
        r.last_background=True
        r.stamp=9.7
        r.note,r.wait,r.stable=Mock(),Mock(),Mock(side_effect=reads)
        r.frame,r.reader,r.valid=Mock(),Mock(),Mock(return_value=True)
        r.stop=Mock()
        r.stop.is_set.return_value=False
        for key,val in [('daily.locate',1),('daily.owner',r.identity),('daily.read_only',False),
                        ('daily.clock',10.),('daily.w.GetForegroundWindow',2),
                        ('hotel_entry.interaction',False),('hotel_entry.dv.navigation','world')]:
            self.enterContext(patch(key,return_value=val))
        self.enterContext(patch('daily.perform',side_effect=AssertionError('foreground forbidden')))
        post=self.enterContext(patch('daily.background_input',return_value=True))
        return r,post

    def test_hotel_handoff_late_feedback_after_a_retry(self):
        tab,tile=(660,161),(375,455)
        r,post=self.handoff(['world',tab,tab,(),tile,True,daily.ObservationTimeout(),True])
        hotel_entry.travel(r)
        self.assertEqual([c.args[1] for c in post.call_args_list],['todo','click','click','click','F'])
        self.check('todo','sent','tab_visible')
        previous=[row for row in ui_operations() if row['step']=='hotel_tab' and row['phase']=='feedback']
        self.assertEqual(previous[0]['reason'],'same_page')
        self.assertEqual(previous[1]['retry_of'],previous[0]['op_id'])
        self.check('hotel_tab','sent','tile_visible')
        self.check('hotel_tile','sent','prompt_verified')
        self.assertEqual(self.check('enter_desk','sent','desk_verified')['rechecks'],1)
        self.assertFalse(any('point' in row or 'label' in row for row in ui_operations()))

    def test_hotel_handoff_partial_press_does_not_claim_a_receipt(self):
        r,post=self.handoff(['world'])
        def partial(h,move,seen,cfg,*_):
            cfg['attempt'].pressed=True
            return False
        post.side_effect=partial
        with self.assertRaises(RuntimeError):hotel_entry.travel(r)
        self.check('todo','unknown','unconfirmed')
        self.assertEqual(post.call_count,1)

    def test_hotel_handoff_background_receipt_uses_same_operation(self):
        r,post=self.handoff(['world',(661,158),(),(375,455),True,True])
        hotel_entry.travel(r)
        self.assertEqual([c.args[1] for c in post.call_args_list],['todo','click','click','F'])
        self.assertEqual(len(ui_operations()),12)
        self.check('enter_desk','sent','desk_verified')
