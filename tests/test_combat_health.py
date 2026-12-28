"""Offline combat checks: only generated frames and mock dispatch."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import cv2
import numpy as np

from actions import DEFAULTS
from combat import Guard
from combat_health import CombatHealth, HoldWatch, IncidentBuffer
from diagnostics import build_diagnostics
from focus_review import focus_summary
from replay import Journal
from tests.test_defense import hud
from worker import Worker


class ReviewTests(unittest.TestCase):
    def test_focus_routes_use_actual_input_and_exclude_failed_and_legacy_duplicates(self):
        rows = [
            dict(kind='defense', time=1, sent=True),
            dict(kind='input', time=2, move='guard', background=True, result='sent'),
            dict(kind='input', time=3, move='dodge', background=True, result='unknown', pressed=True),
            dict(kind='combat_focus', time=4, background=False),
            dict(kind='input', time=5, move='dodge', background=False, result='sent'),
            dict(kind='input', time=6, move='click', background=False, result='sent'),
            dict(kind='input', time=7, move='guard', background=False, result='not_sent'),
        ]
        parts = focus_summary(rows)
        self.assertEqual([(p['background'],p['defense_sent']) for p in parts],[(True,1),(False,1)])

    def setUp(self):
        self.journal = Journal()
        self.buf = IncidentBuffer()
        self.events = []
        self.health = CombatHealth(self.journal,self.buf,self.events.append)
        self.img = hud('guard','guard')

    def press(self, t, decision='first', result='sent'):
        self.health.observe(self.img,t,True,'guard',decision)
        row = self.journal.add('input',move='guard',result=result,background=True)
        self.health.dispatched(row,t,decision)

    def feedback(self):
        return [r for r in self.journal.snapshot() if r['kind']=='defense_feedback']

    def test_persistent_warns_once_and_tracks_late_clear(self):
        self.press(0)
        self.press(.2,'repeat')
        for n in range(3,48):
            self.health.observe(self.img,n/10,True,'guard','latched')
        self.assertEqual(len(self.events),1)
        self.assertEqual(self.feedback()[0]['attempts'],2)
        self.assertEqual(self.feedback()[0]['input_seq'],1)
        self.health.observe(hud(),4.8,True,'',None)
        self.assertEqual(len(self.feedback()),1)
        self.health.observe(hud(),4.9,True,'',None)
        self.assertEqual([r['reason'] for r in self.feedback()],['persistent','cleared'])
        self.assertIsNone(self.buf.snapshot())
        self.assertFalse(self.buf.history)

    def test_handoff_or_latency_cancels_pending_without_confirming(self):
        self.press(1)
        self.health.observe(self.img,1.1,False,'guard','latched')
        self.assertIsNone(self.health.pending)
        self.press(2)
        self.health.observe(self.img,2.8,True,'guard','latched')
        self.assertEqual([r['reason'] for r in self.feedback()],['interrupted','interrupted'])
        self.press(3,result='unknown')
        self.assertIsNone(self.health.pending)

    def test_short_stall_does_not_rearm_but_two_clear_frames_do(self):
        guard = Guard()
        def fire(image, t):
            return guard.observe(image,t,prompts_only=True)[2]
        self.assertEqual(fire(self.img,1),'guard')
        self.assertEqual(fire(self.img,1.37),'')
        self.assertEqual(fire(hud(),1.42),'')
        self.assertEqual(fire(hud(),1.46),'')
        self.assertEqual(fire(self.img,1.51),'guard')

    def test_opt_in_bounded_clip_export_redaction_and_disable(self):
        self.buf.enable(True)
        self.img[645:720] = 255
        self.img[:, :130] = 255
        for n in range(70):
            self.health.observe(self.img,n/10,True,'',None)
        self.assertIsNone(self.buf.snapshot())
        self.press(7)
        for n in range(71,110):
            self.health.observe(self.img,n/10,True,'guard','latched')
        incident = self.buf.snapshot()
        self.assertIsNotNone(incident)
        with tempfile.TemporaryDirectory() as tmp:
            for on in (True,False):
                path = build_diagnostics(Path(tmp)/'case.zip',logs_dir=tmp,cfg={'combat_replay':on},
                    combat_status=self.health.snapshot(),incident=incident,replay=self.journal.snapshot())
                with zipfile.ZipFile(path) as archive:
                    names = archive.namelist()
                    report=json.loads(archive.read('input-health.json'))
                    self.assertEqual(report['defense_sent']['background'],1)
                    self.assertEqual(json.loads(archive.read('combat-feedback.json'))[0]['reason'],'persistent')
                    self.assertEqual(json.loads(archive.read('manifest.json'))['privacy']['combat_images'],on)
                    self.assertEqual(any(f.startswith('combat-replay/') for f in names),on)
                    if not on:continue
                    frames=json.loads(archive.read('combat-replay/index.json'))['frames']
                    self.assertTrue(15 <= len(frames) <= 56)
                    self.assertTrue(-5000 <= frames[0]['offset_ms'] < -4000)
                    self.assertTrue(1600 <= frames[-1]['offset_ms'] <= 2000)
                    img = cv2.imdecode(np.frombuffer(archive.read(frames[0]['file']),np.uint8),1)
                    self.assertEqual(img.shape,(270,480,3))
                    self.assertEqual(img[:40,:40].max(),0)
                    self.assertEqual(img[-30:,:].max(),0)
        self.buf.enable(False)
        self.assertFalse(self.buf.history or self.buf.frames or self.buf.snapshot())

    def test_capture_loss_saves_only_prior_verified_frames(self):
        self.buf.enable(True)
        self.press(1)
        self.health.lost_capture(1.2)
        self.health.observe(hud(),1.4,True,'',None)
        meta,frames=self.buf.snapshot()
        self.assertEqual(meta['reason'],'capture_lost')
        self.assertEqual(len(frames),1)
        self.assertIsNone(self.health.pending)

    def test_hold_requires_motion_outside_player_and_verified_mode(self):
        for mode,motion,expected in ((True,False,'scene_still'),(None,True,'hold_uncertain'),
                                     (False,True,'hold_uncertain'),(True,True,'retry_hold')):
            watch=HoldWatch()
            image=hud()
            reports=[]
            with patch('combat_health.simple_hud_state',return_value=mode):
                for i in range(70):
                    if motion:image[120:520,240:400]=80*(i%2)
                    reason=watch.observe(image,i*.2)
                    if reason:reports.append(reason)
            self.assertEqual(reports,[expected] * (2 if expected=='retry_hold' else 1))

    def test_quiet_warning_and_missing_mode_do_not_disable_later_checks(self):
        for still in (True,False):
            watch=HoldWatch()
            image=hud()
            reports=[]
            with patch('combat_health.simple_hud_state') as mode:
                for i in range(80):
                    mode.return_value=True if i>=25 else None
                    if not still or i>=25:image[120:520,240:400]=80*(i%2)
                    reason=watch.observe(image,i/5)
                    if reason:reports.append((reason,i/5))
            self.assertEqual([r for r,t in reports],
                             ['scene_still' if still else 'hold_uncertain','retry_hold','retry_hold'])
            self.assertGreaterEqual(reports[1][1],5.)
            self.assertGreaterEqual(reports[2][1]-reports[1][1],8.)

    def test_each_retry_needs_motion_on_the_current_frame(self):
        for freeze_at in (12,52):
            watch=HoldWatch()
            image=hud()
            retries=[]
            with patch('combat_health.simple_hud_state',return_value=True):
                for i in range(150):
                    # Freeze immediately before a possible first or second retry.
                    if i<freeze_at:image[120:520,240:400]=80*(i%2)
                    if watch.observe(image,i/5)=='retry_hold':retries.append(i)
            self.assertEqual(retries,[] if freeze_at==12 else [12])

    def test_defense_and_capture_loss_require_new_evidence_and_preserve_cooldown(self):
        image=hud()
        retries=[]
        with patch('combat_health.simple_hud_state',return_value=True):
            for i in range(80):
                t=i/5
                image[120:520,240:400]=80*(i%2)
                if i==15:self.health.lost_capture(t)
                if i==50:self.press(t)
                elif self.health.observe(image,t,True,'',None,check_hold=True):
                    retries.append(t)
                    self.health.held(True,True)
        self.assertEqual(len(retries),2)
        self.assertAlmostEqual(retries[0],2.4)
        self.assertGreaterEqual(retries[1],12.8)
        self.assertEqual(self.feedback()[-1]['reason'],'cleared')

    def test_moving_player_never_triggers_recovery(self):
        image=hud()
        watch=HoldWatch()
        for i in range(45):
            image[190:450,400:900,2]=20*(i%2)
            self.assertIsNone(watch.observe(image,i*.2))
        self.assertIn('有变化',watch.status)

    def test_worker_replays_timing_without_interleaving_mouse_down(self):
        # The 125 ms gap is long enough to resume attack, but too short for
        # Guard's 160 ms repeat. No mouse input is sent to the desktop.
        worker=Worker()
        worker.configure(dict(DEFAULTS,auto_combat=True,assume_combat=True,background=True),True)
        times=[1.,1.05,1.2,1.325,1.37,1.50,1.56]
        calls=[]
        def wait(_):
            if capture.call_count>=len(times):return True
            clock.return_value=times[capture.call_count]
            return False
        def grab(_):
            n=capture.call_count
            img=hud('guard','guard') if 3<=n<=5 else hud()
            img[190:420,400:850]=n*10
            return img
        def update(h,bg,allowed,shape,cfg,retry=False,reaction=False):
            if reaction:
                worker.attack.defend_until=clock.return_value+.12
                return False
            if cfg.get('wait_repeat'):
                calls.append('wait')
                return False
            worker.attack.posted=(1,2,3)
            worker.attack.defend_until=0.
            calls.append('hold')
            return True
        with (patch('worker.Capture') as cam, patch('worker.Vision'), patch('worker.w') as win,
              patch('worker.is_game',return_value=True), patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False), patch('worker.CLOCK') as clock,
              patch('worker.perform') as front,
              patch('worker.background_input',side_effect=lambda *a: calls.append(a[1]) or True),
              patch.object(worker.attack,'update',side_effect=update),
              patch.object(worker.attack,'release'), patch.object(worker.exit,'wait',side_effect=wait)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            capture=cam.return_value.grab
            capture.side_effect=grab
            worker.loop()
        self.assertEqual(calls,['hold','hold','guard','wait','guard','hold','hold'])
        front.assert_not_called()
        win.SetForegroundWindow.assert_not_called()
        results=[r for r in worker.journal.snapshot() if r['kind']=='defense_feedback']
        self.assertEqual([(r['reason'],r['attempts']) for r in results],[('cleared',2)])
