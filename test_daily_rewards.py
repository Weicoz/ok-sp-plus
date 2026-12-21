"""Offline checks for pass recognition, capture recovery and claim details."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import numpy as np

import daily_vision as dv
import screen
from daily import Ledger, PageRecognitionError, Route
from daily_vision import Plan
from screen import Capture, CaptureHealth, CaptureUnavailable


def pass_canvas(*keys):
    img=np.zeros((720,1280,3),np.uint8)
    for key in keys:
        x,y=dv.T['xy_'+key]
        t=dv.T[key]
        h,w=t.shape
        img[y:y+h,x:x+w]=t[:,:,None]
    return img


class PassRecognition(unittest.TestCase):
    def test_template_pairs_and_title_fallback(self):
        self.assertEqual(dv.scene(pass_canvas('pass_tasks','task_tab')),'pass_tasks')
        self.assertEqual(dv.scene(pass_canvas('pass_track','track_tab')),'pass_track')
        # Tab icons can fade or change skin during the page-opening animation.
        self.assertEqual(dv.scene(pass_canvas('pass_tasks')),'pass_tasks')
        self.assertEqual(dv.scene(pass_canvas('pass_track')),'pass_track')

    def test_title_fallback_rejects_ambiguous_frames(self):
        with patch.object(dv,'has',return_value=True):
            self.assertEqual(dv.pass_title_fallback(None),'')
        with patch.object(dv,'has',side_effect=lambda g,key,*a:key=='pass_track'):
            self.assertEqual(dv.pass_title_fallback(None),'pass_track')

    def test_ocr_fallback_matches_only_unambiguous_pass_title(self):
        reader=Mock()
        reader.words.return_value=[('侦探行令',90,28),('纪事',80,58)]
        self.assertEqual(dv.pass_ocr(np.zeros((720,1280,3),np.uint8),reader),'pass_tasks')
        reader.words.return_value=[('侦探行令',90,28),('行录',80,58)]
        self.assertEqual(dv.pass_ocr(np.zeros((720,1280,3),np.uint8),reader),'pass_track')
        for rows in ([],[('纪事',80,58)],
                     [('侦探行令',90,28),('纪事',80,58),('行录',90,75)],
                     [('其他标题',80,30),('纪事',80,58)]):
            reader.words.return_value=rows
            self.assertEqual(dv.pass_ocr(np.zeros((720,1280,3),np.uint8),reader),'')
        self.assertEqual(dv.pass_ocr(None,reader),'')

    def test_ocr_fallback_can_confirm_claim_dot_anchor(self):
        img=np.zeros((720,1280,3),np.uint8)
        img[9:27,606:625]=(20,20,220)  # BGR red dot
        with patch.object(dv,'scene',return_value=''), \
             patch.object(dv,'pass_ocr',return_value='pass_tasks'), \
             patch.object(dv,'pass_weekly_cap',return_value=False), \
             patch.object(dv,'locate',return_value=(936,659)) as locate:
            self.assertEqual(dv.pass_reward(img,'pass_tasks',Mock()),(936,659))
            locate.assert_called_once()
            self.assertEqual(dv.pass_reward(img,'pass_track',Mock()),None)
        with patch.object(dv,'scene',return_value=''), \
             patch.object(dv,'pass_ocr',return_value='pass_tasks'), \
             patch.object(dv,'pass_weekly_cap',return_value=False):
            self.assertEqual(dv.pass_reward(np.zeros((720,1280,3),np.uint8),'pass_tasks',Mock()),())


class PassRouteRecovery(unittest.TestCase):
    def route(self):
        r=Route.__new__(Route)
        r.plan=Plan()
        r.book=Ledger(r.plan)
        r.free=0
        r.reader=Mock()
        for name in ('note','menu','page','home','click','stable','wait','refresh_capture'):
            setattr(r,name,Mock())
        return r

    def test_pass_page_recovers_unknown_transition_frame(self):
        r=self.route()
        r.page.side_effect=[PageRecognitionError('未识别到预期页面'),'pass_track','pass_tasks']
        r.stable.return_value=(936,659)
        self.assertEqual(r.pass_page('pass_tasks'),(936,659))
        r.refresh_capture.assert_called_once()
        self.assertEqual(r.click.call_args_list,[call(593,43)])
        self.assertEqual(r.page.call_args_list,[
            call('pass_tasks','pass_track',timeout=10),
            call('pass_tasks','pass_track',timeout=8),
            call('pass_tasks',timeout=6)])

    def test_battle_pass_bounded_retry_records_failure(self):
        r=self.route()
        r.pass_page=Mock(side_effect=PageRecognitionError('未识别到预期页面，已停止操作'))
        r.page=Mock(side_effect=PageRecognitionError('未识别到预期页面，已停止操作'))
        with self.assertRaises(PageRecognitionError):
            r.battle_pass()
        self.assertEqual(r.menu.call_count,2)
        self.assertEqual(r.pass_page.call_count,2)
        self.assertEqual(r.refresh_capture.call_count,1)
        self.assertEqual(r.book.rewards['侦探行令·纪事']['status'],'failed')
        self.assertIn('侦探行令·纪事=失败',r.book.summary())

    def test_battle_pass_records_claim_and_no_red_dot(self):
        r=self.route()
        r.pass_page=Mock(side_effect=[(936,659),()])
        r.pass_finish=Mock(return_value=None)
        r.battle_pass()
        self.assertEqual(r.click.call_args_list,[call(936,659)])
        self.assertEqual(r.book.rewards['侦探行令·纪事']['status'],'claimed')
        self.assertEqual(r.book.rewards['侦探行令·行录']['status'],'no_red_dot')
        self.assertIn('侦探行令·纪事=已领',r.book.summary())
        self.assertIn('侦探行令·行录=无红点',r.book.summary())

    def test_battle_pass_cap_marks_track_skipped(self):
        r=self.route()
        r.pass_page=Mock(return_value=dv.PASS_CAPPED)
        r.battle_pass()
        self.assertEqual(r.book.rewards['侦探行令·纪事']['status'],'capped')
        self.assertEqual(r.book.rewards['侦探行令·行录']['status'],'skipped')
        self.assertIn('纪事=本周经验已满',r.book.summary())

    def test_collect_tiers_records_activity_and_tasks(self):
        r=self.route()
        r.stable.side_effect=[('登录游戏',1028,244),(),(20,219,459),True,()]
        r.received=Mock(side_effect=lambda source:setattr(r,'free',r.free+1))
        self.assertFalse(Route.collect_tiers(r))
        self.assertEqual(r.free,1)
        detail=r.book.rewards['城中漫游']
        self.assertEqual(detail['status'],'claimed')
        self.assertIn('活跃 20 点',detail['detail'])
        self.assertIn('任务 登录游戏',detail['detail'])

    def test_collect_tiers_without_claimable_item_is_no_red_dot(self):
        r=self.route()
        r.stable.side_effect=[(),()]
        self.assertFalse(Route.collect_tiers(r))
        self.assertEqual(r.book.rewards['城中漫游']['status'],'no_red_dot')
        self.assertIn('城中漫游=无红点',r.book.summary())


class RewardSummary(unittest.TestCase):
    def test_summary_lists_each_item_outcome(self):
        book=Ledger(Plan(launch=False))
        book.reward('城中漫游','claimed','活跃 20 点；任务 登录游戏')
        book.reward('侦探行令·纪事','no_red_dot')
        book.reward('侦探行令·行录','no_red_dot')
        book.reward('阶段计划','failed','页面未识别')
        book.reward('小月卡','no_red_dot','未检测到小月卡提示')
        text=book.summary()
        self.assertIn('未勾选清体力',text)
        for expected in ('领奖明细[','城中漫游=已领(活跃 20 点；任务 登录游戏)',
                         '侦探行令·纪事=无红点','侦探行令·行录=无红点',
                         '阶段计划=失败(页面未识别)','小月卡=无红点(未检测到小月卡提示)'):
            self.assertIn(expected,text)

    def test_route_copies_entry_monthly_card_status(self):
        plan=Plan()
        book=Ledger(plan)
        job=SimpleNamespace(plan=plan,book=book,stop=Mock(),attack=Mock(),
                            monthly_card_status=('claimed','已点「点击领取」'),
                            progress=Mock())
        with patch('daily.owner',return_value=(1,2,3)), \
             patch('daily.Vision'),patch('daily.Capture'):
            route=Route(job,123)
        self.assertIs(route.book,book)
        self.assertEqual(book.rewards['小月卡'],{'status':'claimed','detail':'已点「点击领取」'})
        self.assertIn('小月卡=已领(已点「点击领取」)',book.summary())


class FakeCam:
    def __init__(self,results):
        self.results=list(results)
        self.calls=0
        self.closed=False
    def get_frame_for_probe(self,timeout):
        self.calls+=1
        return self.results.pop(0) if self.results else None
    def close(self):
        self.closed=True


def fake_backend(behaviors):
    created=[]
    def ctor(window):
        results=behaviors.pop(0) if behaviors else [None]
        cam=FakeCam(results)
        created.append(cam)
        return cam
    ctor.created=created
    return ctor


class CaptureRecovery(unittest.TestCase):
    def setUp(self):
        self.frame=np.full((720,1280,3),40,np.uint8)
        self.clock=[100.]
        self.sleep=patch('screen.time.sleep')
        self.clock_patch=patch('screen.time.monotonic',side_effect=lambda:self.clock[0])
        self.rect=patch('screen.w.GetClientRect',return_value=(0,0,1280,720))
        self.pid=patch('screen.win32process.GetWindowThreadProcessId',return_value=(1,2))
        self.sleep=self.sleep.start()
        self.clock_patch=self.clock_patch.start()
        self.rect.start()
        self.pid.start()
        self.addCleanup(patch.stopall)

    def test_empty_frames_are_retried_before_backend_failure(self):
        wgc=fake_backend([[None,None,self.frame]])
        cam=Capture(validator=lambda h:True,health=CaptureHealth())
        cam.backends=(('WGC',wgc),)
        out=cam.grab(1)
        np.testing.assert_array_equal(out,self.frame)
        self.assertEqual(wgc.created[0].calls,3)
        self.assertEqual(cam.method,'WGC')
        self.assertEqual(cam.failures,{})
        self.assertEqual(cam.health.snapshot(now=100.)['probe_retries'],{'WGC':2})
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list],[.12,.5])
        self.assertFalse(cam.degraded)

    def test_fallback_and_steady_recovery_to_preferred_backend(self):
        wgc=fake_backend([[None]*8,[self.frame]])
        hdr=fake_backend([[self.frame]*6])
        gdi=fake_backend([[self.frame]])
        cam=Capture(validator=lambda h:True,health=CaptureHealth())
        cam.backends=(('WGC',wgc),('WGC HDR',hdr),('窗口 RenderFull',gdi))
        np.testing.assert_array_equal(cam.grab(1),self.frame)
        self.assertEqual(cam.method,'WGC HDR')
        self.assertEqual(wgc.created[0].calls,3)  # bounded retries only
        health=cam.health.snapshot(now=100.)
        self.assertEqual((health['fallbacks'],health['recoveries']),(1,0))
        self.assertEqual(health['probe_retries'],{'WGC':2})
        self.assertTrue(wgc.created[0].closed)
        # The fallback session is kept while the recovery interval has not elapsed.
        self.clock[0]=100.5
        cam.grab(1)
        self.assertEqual(cam.method,'WGC HDR')
        self.assertEqual(len(wgc.created),1)
        # After the interval, WGC is probed again and takes over on success.
        self.clock[0]=110.
        cam.grab(1)
        self.assertEqual(cam.method,'WGC')
        self.assertEqual(len(wgc.created),2)
        health=cam.health.snapshot(now=110.)
        self.assertEqual((health['fallbacks'],health['recoveries']),(1,1))
        self.assertIn('recovered',[e['kind'] for e in health['events']])
        self.assertFalse(cam.degraded)


class EmptyFrameInRoute(unittest.TestCase):
    def route(self):
        r=Route.__new__(Route)
        r.plan=Plan()
        r.epoch=0
        r.shape=None
        r.h=1
        r.identity=(1,2,3)
        r.stamp=0
        r.attack=Mock()
        r.note=Mock()
        r.wait=Mock()
        r.valid=Mock(return_value=True)
        r.cam=Mock()
        return r

    def test_capture_unavailable_waits_then_returns_fresh_frame(self):
        r=self.route()
        raw=np.full((720,1280,3),30,np.uint8)
        r.cam.grab.side_effect=[CaptureUnavailable('窗口画面不可用，等待游戏恢复'),raw]
        layout=SimpleNamespace(frame=lambda img:img)
        with patch('daily.w.GetForegroundWindow',return_value=1), \
             patch('daily.Viewport.detect',return_value=layout), \
             patch('daily.task_frame',side_effect=lambda img:img), \
             patch('daily.clock',side_effect=[0.,0.,.5]) as clock:
            out=Route.frame(r)
        self.assertIs(out,raw)
        self.assertEqual(r.cam.grab.call_count,2)
        r.note.assert_called_once_with('采集画面暂时不可用 · 等待新画面')
        r.wait.assert_called_once_with(.15)
        self.assertEqual(clock.call_count,3)

    def test_persistent_capture_unavailable_is_not_a_page_error(self):
        r=self.route()
        r.cam.grab.side_effect=[CaptureUnavailable('窗口画面不可用，等待游戏恢复')]*2
        with patch('daily.w.GetForegroundWindow',return_value=1), \
             patch('daily.clock',side_effect=[0.,0.,7.]):
            with self.assertRaises(CaptureUnavailable):
                Route.frame(r)
        self.assertEqual(r.cam.grab.call_count,2)

    def test_page_timeout_reports_expected_page_and_backend(self):
        r=self.route()
        r.reader=Mock()
        r.cam=Mock(method='WGC HDR')
        r.stable=Mock(side_effect=RuntimeError('未识别到预期页面，已停止操作'))
        with self.assertRaises(PageRecognitionError) as ctx:
            Route.page(r,'pass_tasks','pass_track',timeout=1)
        message=str(ctx.exception)
        self.assertIn('未识别到预期页面，已停止操作',message)
        self.assertIn('期望 pass_tasks / pass_track',message)
        self.assertIn('采集 WGC HDR',message)


if __name__=='__main__':
    unittest.main()
