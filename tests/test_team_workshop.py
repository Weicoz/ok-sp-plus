import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from actions import DEFAULTS,rotation_allowed
from replay import Journal
from rotation_driver import Director
from rotation_trial import CINDERELLA,DETECTIVE,CinderellaRotation,DetectiveRotation
from team_workshop import Workshop,preset,validate


class Recovery(unittest.TestCase):
    def simulate(self,fps,*,grace=600,lit_until=10,policy='EQ',defense=True):
        plan=preset('cinderella')
        plan['grace_ms']=grace
        plan['roles'][CINDERELLA[0]]=policy
        r=CinderellaRotation(CINDERELLA).configure(CINDERELLA,plan)
        r.step=6
        actions=[]
        for i in range(fps*5+1):
            t=i/fps
            if i in [round(fps*(.9+.4*k)) for k in range(6)]:
                (r.defend if defense else r.interrupt)(t)
                continue
            key=r.observe(t,1,True,t<lit_until)
            if key and key!='idle':
                actions.append(key)
                r.sent(t,key)
        return actions

    def test_recheck_across_frame_rates(self):
        for fps in (10,15,20,30,40,60):
            with self.subTest(fps=fps):
                self.assertEqual(self.simulate(fps).count('Q'),1)
                self.assertNotIn('Q',self.simulate(fps,policy='E'))
        self.assertEqual(self.simulate(20),['Q']+['tap']*4)
        self.assertEqual(self.simulate(20,grace=0),[])
        self.assertEqual(self.simulate(20,lit_until=3),[])
        self.assertEqual(self.simulate(20,defense=False),[])

    def test_defense_does_not_extend_real_burst_or_recount_animation(self):
        r=CinderellaRotation(CINDERELLA)
        r.step=6
        r.slot=1
        r.sent(1,'Q')
        r.hud_lost(1.5)
        r.hud_lost(1.8)
        r.hud_returned(4.5)
        r.defend(4.5)
        r.defend(6.5)
        r.hud_returned(7)
        self.assertEqual(r.paused,3)
        self.assertEqual(r.burst_end,16.5)

    def test_detective_defense_retains_pending_resource_check(self):
        r=DetectiveRotation()
        r.resources=(5,20,False)
        for t in (0,.1,.5,.6):key=r.observe(t,1,True,False)
        self.assertEqual(key,'E')
        r.sent(.6,key)
        r.defend(.7)
        self.assertIsNone(r.resources)
        self.assertEqual(r.pending_shot,(5,20,False))
        for t in (1,1.12,1.22):
            r.resources=(4,35,False)
            r.observe(t,1,True,False)
        self.assertEqual(r.shots,1)

    def test_dynamic_support_switch_needs_opt_in_and_still_checks_portrait(self):
        for fast in (True,False):
            r=CinderellaRotation(CINDERELLA)
            r.step=2
            r.fast_support=fast
            for t in (0,.1,.4,.5):key=r.observe(t,2,True,True)
            self.assertEqual(key,'Q')
            r.sent(.5,'Q')
            self.assertEqual(r.observe(2.,2,True,False),'4' if fast else None)
            self.assertEqual(r.switches,0)
            if fast:
                r.observe(2.1,4,True,True)
                r.observe(2.2,4,True,True)
                self.assertEqual(r.switches,1)


class Scheduling(unittest.TestCase):
    def setUp(self):
        self.journal=Journal()
        self.d=Director(preset('cinderella'),self.journal,Mock())

    def test_team_must_match_twice_and_expires(self):
        with patch('rotation_driver.read_team',side_effect=[CINDERELLA,CINDERELLA,None,None,DETECTIVE]):
            self.assertFalse(self.d.match(None,0))
            self.assertFalse(self.d.match(None,.1))
            self.assertTrue(self.d.match(None,.25))
            self.assertTrue(self.d.match(None,2.5))
            self.assertFalse(self.d.match(None,4.5))
            self.assertFalse(self.d.match(None,5.0))
            self.assertIsNone(self.d.rotation)

    def test_focus_recheck_without_replaying_burst(self):
        with patch('rotation_driver.read_team',side_effect=[CINDERELLA,CINDERELLA,None,CINDERELLA]):
            self.d.match(None,0)
            self.d.match(None,.3)
            r=self.d.rotation
            self.d.interrupt(.4)
            self.assertFalse(self.d.match(None,.5))
            self.assertFalse(self.d.match(None,.6))
            self.assertTrue(self.d.match(None,.9))
            self.assertIs(r,self.d.rotation)

    def test_stale_or_occupied_never_dispatches(self):
        send=Mock()
        self.d.rotation=CinderellaRotation(CINDERELLA)
        with (patch.object(self.d,'decide',return_value='Q'),
              patch('rotation_driver.time.monotonic',return_value=1.),
              patch('rotation_driver.down',return_value=True)):
            for stamp in (.5,1.):
                self.assertTrue(self.d.tick(None,stamp,None,Mock(),send,1,{},lambda:True,None))
        send.assert_not_called()

    def test_flash_mode_keeps_single_prompt_retry(self):
        from combat import Guard
        from tests.test_defense import hud
        for frozen in (True,False):
            guard=Guard()
            guard.repeat_prompts=True
            image=hud('guard','guard')
            actions=[]
            for i in range(15):
                if not frozen:image[190:420,400:850]=10*i
                if guard.observe(image,i*.04,prompts_only=False)[2]:actions.append(i)
            self.assertEqual(actions,[0] if frozen else [0,4])

    def test_feedback_needs_two_dark_frames(self):
        self.d.feedback=(1,'Q',0.,0)
        for i,q in enumerate((False,True,False,False)):
            self.d.skill_feedback(i/10,1,True,q)
            self.assertEqual(len(self.journal.snapshot()),int(i==3))
        self.assertIsNone(self.d.feedback)

    def test_dispatch_restricted_to_verified_rotation(self):
        cfg=dict(auto_combat=True,verified_battle=True,team_rotation=preset('detective'))
        self.assertTrue(rotation_allowed('trial_E',cfg))
        for blocked in (dict(verified_battle=False),dict(hotel=True),dict(managed_task=True),dict(daily_nav=True),dict(team_rotation=None)):
            self.assertFalse(rotation_allowed('trial_E',dict(cfg,**blocked)))

    def test_real_worker_prioritizes_defense_then_rechecks_e(self):
        from worker import Worker
        from tests.test_defense import hud
        for bg in (False,True):
            worker=Worker()
            worker.configure(dict(DEFAULTS,auto_combat=True,assume_combat=True,
                                  team_rotation=preset('cinderella')),True)
            def wait(_):
                clock.return_value=1+capture.call_count*.1
                return capture.call_count>=14
            with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
                  patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
                  patch('worker.read_only',return_value=False),patch('worker.CLOCK') as clock,
                  patch('worker.perform',return_value=True) as fg_send,
                  patch('worker.background_input',return_value=True) as bg_send,
                  patch('rotation_driver.time.monotonic',side_effect=lambda:clock.return_value),
                  patch('rotation_driver.down',return_value=False),
                  patch('rotation_driver.read_team',return_value=CINDERELLA),
                  patch('rotation_driver.active_slot',return_value=1),
                  patch('rotation_driver.lit_skill',return_value=True),
                  patch.object(worker.attack,'update'),patch.object(worker.attack,'release'),
                  patch.object(worker.exit,'wait',side_effect=wait)):
                win.GetForegroundWindow.return_value=2 if bg else 1
                win.IsWindow.return_value=True
                win.IsIconic.return_value=False
                capture=cam.return_value.grab
                capture.side_effect=[hud()]*6+[hud('guard','guard')]+[hud()]*7
                worker.loop()
            dispatched=bg_send if bg else fg_send
            self.assertEqual([call.args[1] for call in dispatched.call_args_list],['guard','trial_E'])
            (fg_send if bg else bg_send).assert_not_called()


class Sharing(unittest.TestCase):
    def test_first_run_without_automation_folder(self):
        with TemporaryDirectory() as d:
            folder=Path(d)/'runtime'/'automation'
            w=Workshop(folder)
            w.save(preset('cinderella'),True)
            self.assertEqual(Workshop(folder).active,'cinderella')

    def test_schema_and_persistence(self):
        with TemporaryDirectory() as d:
            w=Workshop(d)
            self.assertIsNone(w.selected())
            plan=preset('detective')
            plan['roles']['1001']='E'
            w.save(plan,True)
            self.assertEqual(Workshop(d).selected(),plan)
            plan['roles']['1001']=''
            self.assertNotEqual(w.selected(),plan)
            for extra in (dict(grace_ms=True),dict(grace_ms=1201),dict(command='x'),dict(roles={}),dict(team='none')):
                with self.assertRaises(ValueError):validate(dict(plan,**extra))
            w.path.write_text('{',encoding='utf-8')
            self.assertIsNone(Workshop(d).selected())

    def test_ui_import_preview_persistence_and_export(self):
        from PySide6.QtWidgets import QApplication
        from combat_profiles import CombatProfiles
        app=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as d:
            p=CombatProfiles(SimpleNamespace(worker=SimpleNamespace(probe=False)),Path(d))
            page=p.page
            w=p.workshop
            self.assertFalse(hasattr(w,'enable'))
            w.build(page.widget().layout())
            w.enable.setChecked(True)
            w.save_button.click()
            self.assertEqual(Workshop(d).active,'cinderella')
            plan=preset('longwind')
            plan['grace_ms']=450
            path=Path(d)/'share.json'
            path.write_text(json.dumps(plan),encoding='utf-8')
            def click(text):
                from panel_kit import Button
                next(b for b in page.findChildren(Button) if b.text()==text).click()
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName',return_value=(str(path),'')):
                click('导入')
            self.assertFalse(w.enable.isChecked())
            self.assertEqual(w.grace.value(),450)
            self.assertEqual(Workshop(d).active,'cinderella')
            w.enable.setChecked(True)
            w.save_button.click()
            dest=Path(d)/'out.json'
            with patch('PySide6.QtWidgets.QFileDialog.getSaveFileName',return_value=(str(dest),'')):
                click('导出')
            self.assertEqual(json.loads(dest.read_text(encoding='utf-8')),plan)
            self.assertEqual(Workshop(d).selected(),plan)
            page.close()
            app.processEvents()
