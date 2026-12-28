"""Replay continuous paired defense prompts without capturing or sending real input."""
import unittest
from unittest.mock import Mock,patch

import numpy as np

from actions import DEFAULTS
from combat import Guard
from combat_review import describe_record
from daily import Route
from daily_vision import Plan
from tests.test_defense import hud
from worker import Worker


def frame(move,i):
    img=hud(move,move)
    img[196:418,448:832]=40+30*(i%2)
    return img


class PersistentPromptTests(unittest.TestCase):
    def feed(self,g,move,i,*,bg=True,sent=True,stamp=None):
        result=g.observe(frame(move,i),i/20 if stamp is None else stamp,
                         prompts_only=True,background=bg)
        if result and result[2]:
            self.assertEqual(result[2],move)
            g.prompt_result(move,bg,sent)
            return g.details.get('persistent_retry',0)
        return None

    def test_two_late_retries_only_in_background(self):
        for move,quick in [('guard',4),('dodge',5)]:
            for bg in (False,True):
                with self.subTest(move=move,bg=bg):
                    g=Guard()
                    fired=[(i,n) for i in range(100)
                           if (n:=self.feed(g,move,i,bg=bg)) is not None]
                    self.assertEqual(fired,[(0,0),(quick,0)]+([(18,1),(36,2)] if bg else []))

    def test_sparse_background_frames_do_not_rearm_or_catch_up(self):
        g=Guard()
        hits=[i for i in range(20) if self.feed(g,'guard',i,stamp=.266*i) is not None]
        self.assertEqual(hits,[0,4,8])
        g=Guard()
        self.feed(g,'dodge',0)
        for i in range(1,10):
            self.assertIsNone(self.feed(g,'dodge',i,stamp=i*.70))

    def test_frozen_scene_and_key_animation_do_not_authorize_late_input(self):
        for move in ('guard','dodge'):
            g=Guard()
            self.feed(g,move,0)
            for i in range(1,68):
                img=hud(move,move,i%3) if i<63 else frame(move,i)
                self.assertFalse(g.observe(img,i/20,prompts_only=True,background=True)[2])

    def test_interruption_cancels_both_scheduled_actions(self):
        for interrupt in ('focus','hud','missing','lag','failed','stale'):
            with self.subTest(interrupt=interrupt):
                g=Guard()
                for i in range(17):self.feed(g,'guard',i,sent=interrupt!='failed')
                if interrupt=='focus':g.switch_focus()
                if interrupt=='hud':g.observe(np.zeros_like(hud()),.85,prompts_only=True,background=True)
                if interrupt=='missing':self.feed(g,'',17)
                if interrupt=='stale':g.unsent_prompt('')
                for i in range(18 if interrupt!='lag' else 28,62):
                    self.assertIsNone(self.feed(g,'guard',i))

    def test_changed_key_and_new_prompt_start_fresh(self):
        g=Guard()
        for i in range(18):self.feed(g,'guard',i)
        self.assertEqual(self.feed(g,'dodge',18),0)
        self.assertEqual(g.details['decision'],'first')
        for i in range(19,35):self.assertIn(self.feed(g,'dodge',i),(None,0))
        self.feed(g,'',35)
        self.feed(g,'',36)
        self.feed(g,'',37)
        self.assertEqual(self.feed(g,'guard',38),0)
        self.assertEqual(g.details['decision'],'first')

    def test_refused_late_input_cannot_restart_the_budget(self):
        g=Guard()
        for i in range(18):self.feed(g,'dodge',i)
        self.assertEqual(self.feed(g,'dodge',18,sent=False),1)
        g.unsent_prompt('dodge')
        for i in range(19,70):self.assertIsNone(self.feed(g,'dodge',i))


class BackgroundDispatchTests(unittest.TestCase):
    def worker_replay(self,move,enabled):
        worker=Worker()
        cfg=dict(DEFAULTS,auto_combat=True,assume_combat=True,background=True)
        cfg[move]=enabled
        worker.configure(cfg,True)
        calls=[]
        def wait(_):
            if capture.call_count>=51:return True
            clock.return_value=1+capture.call_count/20
            return False
        def grab(_):
            n=capture.call_count
            return frame(move,n) if n<=49 else hud()
        def update(*a,**kw):
            if kw.get('reaction'):calls.append('release')
            return False
        with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.CLOCK') as clock,
              patch('worker.perform') as front,
              patch('worker.background_input',side_effect=lambda *a:calls.append(a[1]) or True),
              patch.object(worker.attack,'update',side_effect=update),
              patch.object(worker.attack,'release'),patch.object(worker.exit,'wait',side_effect=wait)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            capture=cam.return_value.grab
            capture.side_effect=grab
            worker.loop()
        front.assert_not_called()
        win.SetForegroundWindow.assert_not_called()
        return calls,worker.journal.snapshot()

    def test_worker_checks_switches_releases_attack_and_tracks_attempts(self):
        for move in ('guard','dodge'):
            with self.subTest(move=move):
                self.assertEqual(self.worker_replay(move,False)[0],[])
                calls,rows=self.worker_replay(move,True)
                self.assertEqual(calls,['release',move]*4)
                late=[r for r in rows if r.get('persistent_retry')]
                self.assertEqual([r['persistent_retry'] for r in late],[1,2])
                self.assertIn('后台补按第 2 次',describe_record(late[1]))
                feedback=[r for r in rows if r['kind']=='defense_feedback']
                self.assertEqual([r['reason'] for r in feedback],['persistent','cleared'])
                self.assertEqual(feedback[-1]['attempts'],4)

    def test_daily_fight_repeats_only_the_visible_key(self):
        for move in ('guard','dodge'):
            route=Mock(plan=Plan(auto_combat=True,assume_combat=True,background=True),
                       h=1,stamp=1,epoch=0,job=None)
            def get_frame(*_):
                i=route.frame.call_count
                if i>51:raise RuntimeError('end of clip')
                clock.return_value=route.stamp=1+i/20
                return frame(move,i)
            route.frame.side_effect=get_frame
            with (patch('daily.clock',return_value=1) as clock,
                  patch('daily.w.GetForegroundWindow',return_value=2),
                  patch('daily.background_input',return_value=True) as back,
                  patch('daily.perform') as front):
                with self.assertRaisesRegex(RuntimeError,'end of clip'):
                    Route.battle(route)
            front.assert_not_called()
            self.assertEqual([c.args[1] for c in back.call_args_list],[move]*4)
            self.assertTrue(any(c.args[4].get('wait_repeat') for c in route.attack.update.call_args_list))
            self.assertTrue(any('后台补按 2/2' in c.args[0] for c in route.note.call_args_list))
