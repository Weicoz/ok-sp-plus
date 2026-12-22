"""Observe gesture boundaries without installing a real mouse hook."""
from contextlib import contextmanager
import unittest
from unittest.mock import patch

import actions
import mouse_guard as mg
from vision import Seen


class Gestures(unittest.TestCase):
    def setUp(self):
        self.scopes=[]
        self.locked=False
        self.edges=[]
        self.cfg=dict(actions.DEFAULTS,mouse_guard=True,auto_combat=True)
        self.shape=(720,1280)
        def mock(name,**kwargs):
            p=patch(name,**kwargs)
            self.addCleanup(p.stop)
            return p.start()
        @contextmanager
        def protect(h,*,foreground=False):
            self.assertFalse(self.locked)
            self.scopes.append((h,foreground))
            self.locked=True
            try:yield lambda:True
            finally:self.locked=False
        mock('mouse_guard.protect',side_effect=protect)
        self.win=mock('actions.w')
        self.win.GetForegroundWindow.return_value=self.win.WindowFromPoint.return_value=10
        self.win.GetClientRect.return_value=(0,0,1280,720)
        self.win.IsIconic.return_value=False
        self.win.GetCursorPos.return_value=self.win.ClientToScreen.return_value=(120,100)
        mock('actions.win32api.SetCursorPos',side_effect=lambda pos:self.assertTrue(self.locked))
        mock('actions.win32process.GetWindowThreadProcessId',return_value=(1,2))
        mock('actions.down',return_value=False)
        mock('actions.is_game',return_value=True)
        mock('actions.duration',return_value=0)
        mock('actions.time.sleep')
        mock('actions.send',side_effect=lambda key,up:self.edges.append((key,up,self.locked)))

    def dispatch(self,move,**options):
        f=actions.perform if self.win.GetForegroundWindow()==10 else actions.background_input
        return f(10,move,Seen('test',move,(1600,600)),dict(self.cfg,**options),lambda:True,self.shape)

    def test_foreground_click_guard_hold_and_keyboard(self):
        for move in ('click','guard','hold','F'):
            self.assertTrue(self.dispatch(move))
        self.assertEqual(self.scopes,[(10,True)]*3)
        self.assertEqual(self.edges,[
            ('click',False,True),('click',True,True),('guard',False,True),('guard',True,True),
            ('hold',False,True),('hold',True,False),('F',False,False),('F',True,False)])
        self.assertTrue(self.dispatch('guard',mouse_guard=False))
        self.assertEqual(self.edges[-2:],[('guard',False,False),('guard',True,False)])

    def test_background_motion_wheel_and_button(self):
        self.win.GetForegroundWindow.return_value=20
        def post(h,msg,*args):
            if msg!=actions.wc.WM_ACTIVATEAPP:self.assertTrue(self.locked)
        self.win.PostMessage.side_effect=post
        for move in ('turn_right','scroll_down','click'):
            self.assertTrue(self.dispatch(move,daily_nav=True,prepare_combat=True,auto_combat=False,cursor_sync=False))
        self.assertEqual(self.scopes,[(10,False)]*3)
        self.assertFalse(self.locked)

    def test_exception_after_press_still_releases(self):
        with patch('actions.duration',side_effect=RuntimeError('cancel')):
            with self.assertRaises(RuntimeError):self.dispatch('click')
        self.assertFalse(self.locked)
        self.assertEqual(self.edges,[('click',False,True),('click',True,True)])

    def test_held_attack_has_no_per_frame_lock(self):
        for bg in (False,True):
            self.win.GetForegroundWindow.return_value=20 if bg else 10
            attack=actions.BasicAttack()
            self.scopes.clear()
            for expected in (False,True,True,True):
                self.assertEqual(attack.update(10,bg,lambda:True,self.shape,self.cfg),expected)
                self.assertFalse(self.locked)
            attack.release()
            self.assertEqual(self.scopes,[(10,not bg)])
        self.assertEqual(self.edges[-2:],[('attack',False,True),('attack',True,False)])

    def test_foreground_focus_loss_is_final(self):
        g=mg._Guard(10,foreground=True)
        g.end=2
        with patch('mouse_guard.time.monotonic',return_value=1), \
                patch('mouse_guard.win32gui.GetForegroundWindow',side_effect=[10,20,10]):
            self.assertTrue(g.active())
            self.assertFalse(g.active())
            self.assertFalse(g.active())
            self.assertTrue(g.stop.is_set())

    def test_f8_unhooks_even_before_deadline(self):
        g=mg._Guard()
        with patch('mouse_guard._install',return_value=123),patch('mouse_guard._remove') as remove, \
                patch('mouse_guard._user') as user,patch('mouse_guard.win32gui.PumpWaitingMessages',return_value=0):
            user.GetAsyncKeyState.return_value=0x8000
            g.pump()
            user.GetAsyncKeyState.assert_called_once_with(actions.wc.VK_F8)
            remove.assert_called_once_with(123)
            self.assertFalse(g.active())
