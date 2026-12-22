"""Offline story skip and auto-combat setup deferral tests."""
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

from actions import DEFAULTS, Gate, InputAttempt, perform, background_input, normalize_story_settings
import vision
from vision import ANCHORS, Vision, Seen, story_summary
from worker import Worker, story_pointer, story_recheck
from viewport import Viewport


def story_frame():
    frame=np.random.default_rng(1).integers(0,50,(1440,2560,3),dtype=np.uint8)
    return frame


def pointer_frame():
    frame=np.zeros((720,1280,3),np.uint8)
    pointer=ANCHORS['story_cursor']
    frame[330:352,610:632]=pointer[:,:,None]
    frame[330:352,610:632,0]=(pointer*.88).astype('uint8')
    return frame


class CursorGate(unittest.TestCase):
    def test_background_ignores_desktop_cursor_and_arrow_alone(self):
        visible=pointer_frame()
        hidden=np.zeros_like(visible)
        with patch('worker.w') as win:
            win.GetForegroundWindow.return_value=2
            win.GetCursorInfo.return_value=(1,3,(320,200))
            self.assertFalse(story_pointer(1,True,hidden))
            self.assertTrue(story_pointer(1,True,visible))
            self.assertFalse(story_pointer(1,True,visible[:,:,::-1].copy()))
            win.GetCursorInfo.assert_not_called()
            win.GetForegroundWindow.return_value=1
            win.WindowFromPoint.return_value=2
            self.assertFalse(story_pointer(1,False,hidden))
            win.WindowFromPoint.return_value=1
            win.ScreenToClient.return_value=(320,200)
            win.GetClientRect.return_value=(0,0,1280,720)
            self.assertTrue(story_pointer(1,False,hidden))
            win.GetCursorInfo.return_value=(0,3,(320,200))
            self.assertFalse(story_pointer(1,False,hidden))

    def test_cursor_must_still_be_visible_before_input(self):
        prior=pointer_frame()
        cam=Mock()
        layout=Viewport.detect(prior)
        seen=Seen('跳过剧情','skip',(2450,104))
        with patch('worker.w.GetForegroundWindow',return_value=2):
            cam.grab.return_value=prior.copy()
            self.assertTrue(story_recheck(cam,1,True,layout,prior,seen))
            cam.grab.return_value[38:70,1200:1250]=255
            self.assertFalse(story_recheck(cam,1,True,layout,prior,seen))
            cam.grab.return_value=np.zeros_like(prior)
            self.assertFalse(story_recheck(cam,1,True,layout,prior,seen))
            from screen import StaleFrame
            cam.grab.side_effect=StaleFrame('waiting')
            self.assertFalse(story_recheck(cam,1,True,layout,prior,seen))

    def test_all_story_actions_need_two_visible_observations(self):
        for action in ('skip','next','space','confirm'):
            gate=Gate()
            seen=Seen('剧情',action,() if action=='space' else (2400,120))
            for i,visible in enumerate([False,False,True,False,True]):
                self.assertIsNone(gate.choose(seen,DEFAULTS,i*.05,cursor_visible=visible))
            self.assertEqual(gate.choose(seen,DEFAULTS,.25,cursor_visible=True),
                             'Space' if action=='space' else 'click')

    def test_summary_can_advance_before_same_button_retry(self):
        gate=Gate()
        arrow=Seen('跳过剧情','skip',(2450,104))
        summary=Seen('剧情梗概 · 跳过剧情','skip',(1670,1125))
        gate.record(arrow,'click',1.)
        for now in [1.06,1.18,1.25]:
            self.assertIsNone(gate.choose(arrow,DEFAULTS,now,cursor_visible=True))
        self.assertIsNone(gate.choose(summary,DEFAULTS,1.30,cursor_visible=True))
        self.assertEqual(gate.choose(summary,DEFAULTS,1.35,cursor_visible=True),'click')

    def test_new_control_can_run_at_80ms_but_unchanged_skip_backs_off(self):
        gate=Gate()
        arrow=Seen('跳过剧情','skip',(2450,104))
        summary=Seen('剧情梗概 · 跳过剧情','skip',(1670,1125))
        gate.record(arrow,'click',1.)
        gate.record(arrow,'click',1.5)
        for t in (1.7,2.1,2.3):
            self.assertIsNone(gate.choose(arrow,DEFAULTS,t,cursor_visible=True))
        gate.record(arrow,'click',2.5)
        self.assertIsNone(gate.choose(summary,DEFAULTS,2.56,cursor_visible=True))
        self.assertEqual(gate.choose(summary,DEFAULTS,2.59,cursor_visible=True),'click')


class StoryInput(unittest.TestCase):
    def setUp(self):
        def stub(name,**kw):
            p=patch(name,**kw)
            self.addCleanup(p.stop)
            return p.start()
        self.events=[]
        self.clock=0.
        self.old=self.pos=(31,42)
        self.goal=(1225,52)
        self.win=stub('actions.w')
        self.win.GetClientRect.return_value=(0,0,1280,720)
        self.win.GetCursorPos.side_effect=lambda:self.pos
        self.win.WindowFromPoint.return_value=1
        self.win.ClientToScreen.return_value=self.goal
        self.win.IsIconic.return_value=False
        self.win.PostMessage.side_effect=lambda h,m,*a:self.record({512:'move',513:'down',514:'up'}[m])
        stub('actions.is_game',return_value=True)
        stub('actions.win32process.GetWindowThreadProcessId',return_value=(10,20))
        self.down=stub('actions.down',return_value=False)
        stub('actions.send',side_effect=lambda k,up:self.record('up' if up else 'down'))
        self.guard=stub('mouse_guard.protect')
        self.guard.return_value.__enter__.return_value=lambda:True
        self.timer=stub('actions.time')
        self.timer.monotonic.side_effect=lambda:self.clock
        self.timer.sleep.side_effect=self.wait
        self.cursor=stub('actions.win32api.SetCursorPos',side_effect=self.position)

    def wait(self,t):
        self.clock+=t

    def record(self,key):
        self.events.append((key,self.clock))

    def position(self,pos):
        self.pos=pos
        self.record('aim' if pos==self.goal else 'restore')

    def click(self,bg,**opts):
        self.win.GetForegroundWindow.return_value=2 if bg else 1
        self.attempt=InputAttempt()
        cfg=dict(DEFAULTS,story_deadline=.55,attempt=self.attempt,mouse_guard=True)
        cfg.update(opts)
        return (background_input if bg else perform)(
            1,'click',Seen('跳过剧情','skip',(2450,104)),cfg,lambda:True,(720,1280))

    def test_press_immediately_after_aim_and_restore(self):
        for bg in (False,True):
            self.events.clear()
            self.clock=0.
            self.assertTrue(self.click(bg))
            self.assertEqual([k for k,t in self.events],
                             ['aim']+(['move'] if bg else [])+['down','up','restore'])
            self.assertEqual(dict(self.events)['down'],dict(self.events)['aim'])
            self.assertLess(self.clock,.04)
            self.assertTrue(self.attempt.cursor_restored)
            self.assertEqual(self.pos,self.old)

    def test_message_only_does_not_move_desktop_cursor(self):
        self.assertTrue(self.click(True,cursor_sync=False))
        self.assertEqual([k for k,t in self.events],['move','down','up'])
        self.cursor.assert_not_called()

    def test_busy_or_expired_frame_never_aims(self):
        self.down.side_effect=lambda k:k==1
        self.assertFalse(self.click(True))
        self.down.side_effect=None
        self.clock=.56
        self.assertFalse(self.click(False))
        self.assertFalse(self.events)

    def test_motion_without_protection_yields_before_aim(self):
        self.timer.sleep.side_effect=lambda _:setattr(self,'pos',(51,52))
        self.assertFalse(self.click(True,mouse_guard=False))
        self.guard.assert_not_called()
        self.assertFalse(self.events)

    def test_takeover_during_aim_never_chases_or_presses(self):
        self.cursor.side_effect=lambda _:setattr(self,'pos',(71,72))
        self.assertFalse(self.click(True))
        self.cursor.assert_called_once_with(self.goal)
        self.assertFalse(self.attempt.pressed)
        self.assertEqual(self.pos,(71,72))

    def test_focus_change_after_down_releases_without_restoring(self):
        self.timer.sleep.side_effect=lambda _:setattr(self.win.GetForegroundWindow,'return_value',3)
        for bg in (False,True):
            self.events.clear()
            self.pos=self.old
            self.assertFalse(self.click(bg))
            self.assertEqual([e for e,t in self.events][-2:],['down','up'])
            self.assertTrue(self.attempt.switched)
            self.assertFalse(self.attempt.cursor_restored)


class StorySkip(unittest.TestCase):
    def test_arrows_alone_are_enough_for_skip(self):
        frame=story_frame()
        arrow=ANCHORS['arrows']
        h,w=arrow.shape
        x,y=2420,100
        frame[y:y+h,x:x+w]=arrow[:,:,None]
        v=Vision.__new__(Vision)
        v.words=Mock(return_value=[])
        seen=v.scan(frame,dict(DEFAULTS,skip=True,talk=False))
        self.assertEqual(seen.action,'skip')
        self.assertEqual(seen.point,(x+w//2,y+h//2))

    def test_summary_requires_title_and_both_buttons(self):
        words=[('剧情梗概',1280,620),('继续观看',890,1125),('跳过剧情',1670,1125)]
        for cfg in ({'skip':True},{'skip':False}):
            self.assertEqual(story_summary(words,cfg),(1670,1125) if cfg['skip'] else None)
        for bad in (words[:2],words[::2],words[:1]+words[2:],
                    [words[0],('继续观看',890,1125),('跳过剧情',1670,1200)],
                    [words[0],('继续观看',1250,1125),('跳过剧情',1670,1125)],
                    words+[('消耗',500,500)]):
            self.assertIsNone(story_summary(bad,{'skip':True}))

    def test_pending_skip_recovers_on_summary_page(self):
        v=Vision.__new__(Vision)
        v.words=Mock(return_value=[('剧情梗概',1280,620),('继续观看',890,1125),('跳过剧情',1670,1125)])
        seen=v.scan(story_frame(),dict(DEFAULTS,skip=True,talk=False),pending=True)
        self.assertEqual((seen.action,seen.point),('skip',(1670,1125)))


class FastForwardTalk(unittest.TestCase):
    """跳过剧情 uses the top-right fast-forward arrow and confirms its skip prompt."""

    def arrow_frame(self):
        frame=story_frame()
        arrow=ANCHORS['arrows']
        h,w=arrow.shape
        x,y=2428,80
        frame[y:y+h,x:x+w]=arrow[:,:,None]
        return frame,(x+w//2,y+h//2)

    def test_talk_clicks_top_right_arrow_without_requiring_tip(self):
        frame,point=self.arrow_frame()
        v=Vision.__new__(Vision)
        v.words=Mock(return_value=[])
        seen=v.scan(frame,dict(DEFAULTS,talk=True,skip=False))
        self.assertEqual((seen.action,seen.point),('skip',point))
        self.assertIn('跳过剧情',seen.label)

    def test_pending_arrow_can_retry_without_waiting_for_ocr(self):
        frame,point=self.arrow_frame()
        v=Vision.__new__(Vision)
        v.words=Mock(return_value=[])
        self.assertEqual(v.scan(frame,DEFAULTS,True).point,point)
        v.words.assert_not_called()

    def test_weaker_arrow_is_enough_when_pause_icon_corroborates(self):
        frame,point=self.arrow_frame()
        real=vision.match
        def weak(g,k):
            score,pos=real(g,k)
            if k=='arrows':return .64,pos
            if k=='pause':return .74,pos
            return score,pos
        v=Vision.__new__(Vision)
        v.words=Mock(return_value=[])
        with patch('vision.match',side_effect=weak):
            seen=v.scan(frame,dict(DEFAULTS,talk=True,skip=False))
        self.assertEqual((seen.action,seen.point),('skip',point))
        self.assertIn('跳过剧情',seen.label)

    def test_weak_arrow_without_corroboration_does_not_click(self):
        frame,point=self.arrow_frame()
        real=vision.match
        def weak(g,k):
            score,pos=real(g,k)
            if k=='arrows':return .64,pos
            if k=='pause':return .40,pos
            return score,pos
        v=Vision.__new__(Vision)
        v.words=Mock(return_value=[])
        with patch('vision.match',side_effect=weak):
            seen=v.scan(frame,dict(DEFAULTS,talk=True,skip=False))
        self.assertNotEqual(seen.action,'skip')

    def test_talk_arrow_can_confirm_and_finish_summary(self):
        summary=[('剧情梗概',1280,620),('继续观看',890,1125),('跳过剧情',1670,1125)]
        v=Vision.__new__(Vision)
        v.words=Mock(return_value=[('是否跳过当前剧情',1200,600),('取消',1000,900),('确定',1500,900)])
        seen=v.scan(story_frame(),dict(DEFAULTS,talk=True,skip=False),pending=True)
        self.assertEqual((seen.action,seen.point),('confirm',(1500,900)))

        def words(img,x,y,r,b,*a,**k):
            return summary if (x,y)==(380,250) else []
        v.words=Mock(side_effect=words)
        seen=v.scan(story_frame(),dict(DEFAULTS,talk=True,skip=False),pending=True)
        self.assertEqual((seen.action,seen.point),('skip',(1670,1125)))
        seen=v.scan(story_frame(),dict(DEFAULTS,talk=True,skip=False))
        self.assertEqual((seen.action,seen.point),('skip',(1670,1125)))

    def test_talk_alone_clicks_a_top_skip_label_too(self):
        from vision import story
        cfg=dict(DEFAULTS,talk=True,skip=False)
        seen=story([('跳过剧情',100,100)],[],[],cfg,False)
        self.assertEqual((seen.action,seen.label),('skip','跳过剧情'))

    def test_legacy_skip_switch_merges_into_new_story_task(self):
        for before,after in [
            ({'talk':False,'skip':True},{'talk':True,'skip':False}),
            ({'talk':True,'skip':True},{'talk':True,'skip':False}),
            ({'talk':False,'skip':False},{'talk':False,'skip':False}),
            ({'talk':True,'skip':False},{'talk':True,'skip':False})]:
            cfg=dict(before)
            self.assertEqual(normalize_story_settings(cfg),after)


class SetupDeferral(unittest.TestCase):
    def setUp(self):
        self.session=patch('worker.verified_this_run',return_value=False)
        self.session.start()
        self.addCleanup(self.session.stop)

    def test_assume_current_combat_settings_skips_setup(self):
        self.assertFalse(DEFAULTS['assume_combat'])
        w=Worker()
        w.configure(dict(DEFAULTS,auto_combat=True,assume_combat=True,background=True),
                    False,prepare=True)
        self.assertFalse(w.preparing)

        w=Worker()
        w.configure(dict(DEFAULTS,auto_combat=True,assume_combat=True,background=True),True)
        counter=iter(range(4))
        with (patch('worker.Capture') as cam,patch('worker.Vision') as vis,patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.Setup') as setup,
              patch('worker.Guard.observe',return_value=None),
              patch.object(w,'check_combat') as check,
              patch.object(w.exit,'wait',side_effect=lambda _:next(counter,4)==4)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            cam.return_value.grab.return_value=np.zeros((720,1280,3),np.uint8)
            vis.return_value.scan.return_value=Seen('等待剧情控件')
            w.loop()
        check.assert_not_called()
        vis.return_value.scan.assert_called()

    def test_preparing_setup_does_not_block_story_skip(self):
        w=Worker()
        w.configure(dict(DEFAULTS,auto_combat=True,skip=True,talk=True,background=True),
                    False,prepare=True)
        clicked=threading.Event()
        def finish(_):return clicked.is_set() or cam.return_value.grab.call_count>8
        with (patch('worker.Capture') as cam,patch('worker.Vision') as vis,patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.Setup') as setup,
              patch('worker.Guard.observe',return_value=None),
              patch('worker.background_input') as send,patch.object(w.exit,'wait',side_effect=finish)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            # No cursor for two frames. It then disappears at the first
            # pre-click recheck; only the final three frames authorize input.
            hidden=np.zeros((720,1280,3),np.uint8)
            visible=pointer_frame()
            cam.return_value.grab.side_effect=[hidden,hidden,visible,visible,hidden,visible,visible,visible]
            setup.return_value.observe.return_value=None
            setup.return_value.propose.return_value=None
            setup.return_value.verified=False
            vis.return_value.scan.return_value=Seen('跳过剧情','skip',(2390,54))
            send.side_effect=lambda *a,**k:clicked.set() or True
            w.loop()
        self.assertEqual(send.call_args.args[1],'click')
        self.assertIn('story_deadline',send.call_args.args[3])
        self.assertEqual(cam.return_value.grab.call_count,8)
        vis.return_value.scan.assert_called()

    def _setup_wait_worker(self, seen, threshold, stop_after):
        w=Worker()
        w.configure(dict(DEFAULTS,auto_combat=True,background=True,talk=True,skip=True),True)
        halted=[]
        events=[]
        w.halted.connect(halted.append)
        w.event.connect(events.append)
        counter=iter(range(stop_after))
        with (patch('worker.Capture') as cam,patch('worker.Vision') as vis,patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.Setup') as setup,
              patch('worker.Guard.observe',return_value=None),
              patch('worker.SETUP_WAIT',threshold),
              patch('worker.pythoncom.CoInitializeEx'),patch('worker.pythoncom.CoUninitialize'),
              patch.object(w.exit,'wait',side_effect=lambda _:next(counter,stop_after)>=stop_after-4)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            cam.return_value.grab.return_value=np.zeros((720,1280,3),np.uint8)
            setup.return_value.verified=False
            setup.return_value.propose.return_value=None
            vis.return_value.scan.return_value=seen
            w.run()
        return w,halted,setup,vis,events

    def test_unknown_page_times_out_setup_check(self):
        w,halted,setup,vis,events=self._setup_wait_worker(Seen('无法识别的页面'),0.,24)
        # Five consecutive failures now pause the worker with a clear message.
        self.assertFalse(w.live)
        self.assertTrue(any('连续重试 5 次仍失败，已暂停' in text for text in halted))
        self.assertTrue(any('5 秒后自动继续' in text for text in events))
        self.assertTrue(any('未能识别简化模式设置页' in text for text in events))
        setup.return_value.preempt.assert_called()
        setup.return_value.observe.assert_not_called()

    def test_story_preempts_setup_timeout(self):
        w,halted,setup,vis,events=self._setup_wait_worker(Seen('等待剧情控件'),0.,20)
        self.assertTrue(w.live)
        self.assertFalse(halted)
        self.assertGreaterEqual(vis.return_value.scan.call_count,4)
        setup.return_value.preempt.assert_called()


if __name__=='__main__':
    unittest.main()
