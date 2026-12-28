"""Offline checks for pass recognition, capture recovery and claim details."""
import time as _time
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import ANY, Mock, call, patch

import cv2
import numpy as np

import daily_vision as dv
import entry
import resilience
import return_navigation
import screen
from daily import Ledger, PageRecognitionError, Route, reward_failure
from daily_vision import Plan
from screen import Capture, CaptureHealth, CaptureUnavailable, StaleFrame


FORBIDDEN=('需要手动','请手动','一键登录','手动登录','账号登录','验证码',
           '月卡自动处理已关闭','协议','仅可识别','权限较高','权限不足','相同权限',
           '请先打开游戏','请先进入游戏大世界','未找到可见','发现多个游戏窗口',
           '多个游戏进程','窗口已变化','至少 1280','客户端已关闭','未找到官方启动器',
           '连续重试','已暂停','中止')


def pass_canvas(*keys,home=True):
    img=np.zeros((720,1280,3),np.uint8)
    for key in keys:
        x,y=dv.T['xy_'+key]
        t=dv.T[key]
        h,w=t.shape
        img[y:y+h,x:x+w]=t[:,:,None]
    if home and 'home' not in keys:
        x,y=dv.T['xy_home']
        t=dv.T['home']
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
        # A single title template without the home anchor is not enough.
        self.assertEqual(dv.scene(pass_canvas('pass_tasks',home=False)),'')
        self.assertEqual(dv.scene(pass_canvas('pass_track',home=False)),'')

    def test_title_fallback_is_lowest_priority(self):
        self.assertEqual(dv.scene(pass_canvas('pass_tasks','got','dismiss')),'got')
        self.assertEqual(dv.scene(pass_canvas('pass_track','pass_up')),'pass_up')

    def test_title_fallback_rejects_ambiguous_frames(self):
        with patch.object(dv,'has',return_value=True):
            self.assertEqual(dv.pass_title_fallback(None),'')
        with patch.object(dv,'has',side_effect=lambda g,key,*a:key in ('home','pass_track')):
            self.assertEqual(dv.pass_title_fallback(None),'pass_track')
        with patch.object(dv,'has',side_effect=lambda g,key,*a:key=='pass_track'):
            self.assertEqual(dv.pass_title_fallback(None),'')

    def test_ocr_fallback_matches_only_unambiguous_pass_title(self):
        img=pass_canvas('pass_tasks')
        reader=Mock()
        reader.words.return_value=[('侦探行令',90,28),('纪事',80,58)]
        self.assertEqual(dv.pass_ocr(img,reader),'pass_tasks')
        reader.words.return_value=[('侦探行令',90,28),('行录',80,58)]
        self.assertEqual(dv.pass_ocr(img,reader),'pass_track')
        for rows in ([],[('纪事',80,58)],
                     [('侦探行令',90,28),('纪事',80,58),('行录',90,75)],
                     [('其他标题',80,30),('纪事',80,58)]):
            reader.words.return_value=rows
            self.assertEqual(dv.pass_ocr(img,reader),'')
        self.assertEqual(dv.pass_ocr(None,reader),'')

    def test_ocr_fallback_rejects_sensitive_words_and_dim_or_unanchored_frames(self):
        rows=[('侦探行令',90,28),('纪事',80,58)]
        reader=Mock()
        for bad in ('解锁','购买等级','支付','充值','确认','取消','提示','协议','隐私',
                    '账号登录','验证码','月卡','退出','提升','前往','领取','收取','一键'):
            reader.words.return_value=rows+[(bad,150,75)]
            self.assertEqual(dv.pass_ocr(pass_canvas('pass_tasks'),reader),'',bad)
        reader.words.return_value=rows
        self.assertEqual(dv.pass_ocr(pass_canvas('pass_tasks',home=False),reader),'')
        self.assertEqual(dv.pass_ocr(pass_canvas('home'),reader),'')  # dim/empty title area

    def test_pass_state_never_replaces_known_scene(self):
        with patch.object(dv,'scene',return_value='got'), \
             patch.object(dv,'pass_ocr') as ocr:
            self.assertEqual(dv.pass_state(None,Mock(),'got'),'')
            self.assertEqual(dv.pass_state(None,Mock(),'pass_tasks'),'pass_tasks')
            ocr.assert_not_called()
        with patch.object(dv,'pass_ocr',return_value='pass_track') as ocr:
            self.assertEqual(dv.pass_state(None,Mock(),''),'pass_track')
            ocr.assert_called_once()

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

    def test_pass_reward_does_not_use_ocr_over_known_scene(self):
        with patch.object(dv,'scene',return_value='got'), \
             patch.object(dv,'pass_ocr') as ocr:
            self.assertIsNone(dv.pass_reward(pass_canvas('pass_tasks'),'pass_tasks',Mock()))
            ocr.assert_not_called()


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

    def test_page_does_not_override_recognized_scene_with_ocr(self):
        r=self.route()
        r.cam=Mock(method='WGC')
        def stable(check,reason,timeout):
            value=check(np.zeros((720,1280,3),np.uint8))
            if value is None:raise RuntimeError(reason)
            return value
        r.stable=Mock(side_effect=stable)
        with patch('daily.dv.navigation',return_value='got'), \
             patch('daily.dv.pass_ocr') as ocr:
            with self.assertRaises(PageRecognitionError) as ctx:
                Route.page(r,'pass_tasks','pass_track',timeout=1)
        ocr.assert_not_called()
        self.assertIn('最近识别 got',str(ctx.exception))

    def test_page_uses_pass_state_only_for_unknown_scene(self):
        r=self.route()
        r.cam=Mock(method='WGC')
        def stable(check,reason,timeout):
            value=check(np.zeros((720,1280,3),np.uint8))
            if value is None:raise RuntimeError(reason)
            return value
        r.stable=Mock(side_effect=stable)
        with patch('daily.dv.navigation',return_value=''), \
             patch('daily.dv.pass_state',return_value='pass_tasks') as fallback:
            self.assertEqual(Route.page(r,'pass_tasks','pass_track',timeout=1),'pass_tasks')
        fallback.assert_called_once_with(ANY,r.reader,'')

    def test_home_and_start_stage_share_pass_fallback(self):
        r=self.route()
        img=pass_canvas('home')
        # A faded pass page: title templates are absent, only OCR text remains.
        img[8:58,28:340]=100
        img[58:110,28:340]=230
        reader=Mock()
        reader.words.return_value=[('侦探行令纪事',120,50)]
        r.reader=reader
        from tests.test_vine_entry import world_frame
        world=cv2.cvtColor(world_frame(),cv2.COLOR_GRAY2BGR)
        r.frame=Mock(side_effect=[img,img,world,world])
        r.send=Mock()
        Route.home(r,timeout=1)
        # The real recover path observed the pass page via OCR and clicked home.
        self.assertTrue(any(call.args[1:]==(48,14,230,86,.78,2.2)
                            for call in reader.words.call_args_list))
        self.assertEqual(return_navigation.observe(img,reader=reader)[0],'home')
        self.assertEqual(r.send.call_args.args,('click',return_navigation.observe(img,reader=reader)[1]))
        self.assertIsNone(r.send.call_args.kwargs['hotel_button'](world))
        with patch('daily.dv.navigation',return_value=''), \
             patch('daily.dv.pass_state',return_value='pass_tasks') as fallback:
            from daily import start_stage
            self.assertEqual(start_stage(None,None,Plan()),'pass_tasks')
        fallback.assert_called_once_with(None,None,'')

    def test_takeover_cap_check_uses_pass_fallback(self):
        r=self.route()
        r.stable=Mock(side_effect=lambda read,reason,*args:read(None))
        r.close_capped_pass=Mock()
        with patch('daily.dv.scene',return_value=''), \
             patch('daily.dv.pass_state',return_value='pass_tasks') as fallback, \
             patch('daily.dv.pass_weekly_cap',return_value=True):
            self.assertEqual(Route.takeover(r,'pass_tasks'),('world',False))
        fallback.assert_called_once_with(None,r.reader,'')
        r.close_capped_pass.assert_called_once()

    def test_pass_page_switches_tab_and_raises_without_inner_retry(self):
        r=self.route()
        r.page.side_effect=['pass_track','pass_tasks','pass_tasks']
        r.stable.return_value=(936,659)
        self.assertEqual(r.pass_page('pass_tasks'),(936,659))
        self.assertEqual(len(r.click.call_args_list),1)
        self.assertEqual(r.click.call_args.args,(593,43))
        self.assertEqual(r.click.call_args.kwargs['nav_label'],'侦探行令 · 切换页签')
        self.assertEqual(r.wait.call_args_list,[call(.40)])
        self.assertEqual(r.page.call_args_list,[
            call('pass_tasks','pass_track',timeout=8),
            call('pass_tasks','pass_track',timeout=8),
            call('pass_tasks',timeout=6)])
        r.refresh_capture.assert_not_called()
        r=self.route()
        r.page.side_effect=PageRecognitionError('未识别到预期页面')
        with self.assertRaises(PageRecognitionError):r.pass_page('pass_tasks')
        r.refresh_capture.assert_not_called()
        self.assertEqual(r.page.call_args_list,[call('pass_tasks','pass_track',timeout=8)])

    def test_battle_pass_single_layer_recovery_succeeds(self):
        r=self.route()
        r.pass_page=Mock(side_effect=[PageRecognitionError('未识别到预期页面'),(),()])
        r.page=Mock(return_value='pass_tasks')
        r.battle_pass()
        self.assertEqual(r.menu.call_count,2)
        self.assertEqual(r.pass_page.call_count,3)
        r.refresh_capture.assert_called_once()
        r.page.assert_called_once_with('pass_tasks','pass_track',timeout=4)
        self.assertEqual(r.home.call_args_list,[call(timeout=5),call()])
        self.assertEqual(r.book.rewards['侦探行令·纪事']['status'],'no_red_dot')
        self.assertEqual(r.book.rewards['侦探行令·行录']['status'],'no_red_dot')
        self.assertNotIn('侦探行令',r.book.rewards)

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
        self.assertIn('侦探行令·纪事=失败(页面未识别)',r.book.summary())

    def test_battle_pass_retry_survives_return_blocked_home(self):
        r=self.route()
        r.pass_page=Mock(side_effect=[PageRecognitionError('未识别到预期页面'),(),()])
        r.page=Mock(return_value='pass_tasks')
        r.home=Mock(side_effect=[
            return_navigation.ReturnBlocked('未确认返回大世界或游戏菜单，已停止回退，请检查当前页面'),
            None])
        r.battle_pass()
        self.assertEqual(r.menu.call_count,2)
        self.assertEqual(r.pass_page.call_count,3)
        r.refresh_capture.assert_called_once()
        self.assertEqual(r.home.call_args_list,[call(timeout=5),call()])
        self.assertEqual(r.book.rewards['侦探行令·纪事']['status'],'no_red_dot')
        self.assertEqual(r.book.rewards['侦探行令·行录']['status'],'no_red_dot')
        self.assertNotIn('侦探行令',r.book.rewards)

    def test_battle_pass_return_blocked_home_does_not_block_task_retry(self):
        r=self.route()
        r.pass_page=Mock(side_effect=PageRecognitionError('未识别到预期页面，已停止操作'))
        r.page=Mock(return_value='pass_tasks')
        r.home=Mock(side_effect=return_navigation.ReturnBlocked('未确认返回大世界或游戏菜单'))
        attempts=[]
        def task():
            attempts.append(1)
            r.battle_pass()
        with self.assertRaises(resilience.RetryExhausted) as ctx:
            resilience.run_with_retry(task,label='测试',delay=0,max_attempts=2)
        self.assertEqual(len(attempts),2)
        self.assertIsInstance(ctx.exception.last_error,PageRecognitionError)
        self.assertTrue(resilience.should_retry(ctx.exception.last_error))
        self.assertEqual(r.menu.call_count,4)
        self.assertEqual(r.pass_page.call_count,4)
        self.assertEqual(r.book.rewards['侦探行令·纪事']['status'],'failed')
        self.assertNotIn('侦探行令·行录',r.book.rewards)
        self.assertIn('侦探行令·纪事=失败(页面未识别)',r.book.summary())

    def test_battle_pass_never_clicks_twice_after_claim_click(self):
        r=self.route()
        r.pass_page=Mock(return_value=(936,659))
        r.pass_finish=Mock(side_effect=PageRecognitionError('未识别到预期页面，已停止操作'))
        with self.assertRaises(PageRecognitionError):r.battle_pass()
        self.assertEqual(r.click.call_args_list,[call(936,659)])
        self.assertEqual((r.menu.call_count,r.pass_page.call_count), (1,1))
        r.refresh_capture.assert_not_called()
        self.assertEqual(r.book.pass_clicked,{'pass_tasks'})
        self.assertEqual(r.book.rewards['侦探行令·纪事']['status'],'failed')
        with self.assertRaises(RuntimeError):
            r.battle_pass()
        self.assertEqual(r.click.call_count,1)
        self.assertEqual(r.pass_page.call_count,2)
        self.assertIn('领取状态未确认',r.book.summary())

    def test_battle_pass_capped_home_failure_does_not_reenter_loop(self):
        r=self.route()
        r.pass_page=Mock(return_value=dv.PASS_CAPPED)
        r.home=Mock(side_effect=PageRecognitionError('未识别到预期页面，已停止操作'))
        with self.assertRaises(PageRecognitionError):r.battle_pass()
        self.assertEqual((r.menu.call_count,r.pass_page.call_count),(1,1))
        self.assertTrue(r.book.pass_capped)
        self.assertEqual(r.book.rewards['侦探行令·纪事']['status'],'capped')
        self.assertEqual(r.book.rewards['侦探行令·行录']['status'],'skipped')
        self.assertEqual(r.book.rewards['侦探行令']['status'],'failed')
        r.battle_pass()
        self.assertEqual((r.menu.call_count,r.pass_page.call_count),(1,1))
        self.assertNotIn('侦探行令',r.book.rewards)

    def test_battle_pass_records_track_failure_after_tasks_no_red_dot(self):
        r=self.route()
        r.pass_page=Mock(side_effect=[
            (),RuntimeError('侦探行令有红点，但未确认「一键收取」，请手动查看')])
        with self.assertRaises(RuntimeError):r.battle_pass()
        self.assertEqual(r.book.rewards['侦探行令·纪事']['status'],'no_red_dot')
        self.assertEqual(r.book.rewards['侦探行令·行录']['status'],'failed')
        self.assertIn('未确认一键收取',r.book.rewards['侦探行令·行录']['detail'])
        self.assertNotIn('侦探行令',r.book.rewards)
        for word in FORBIDDEN:
            self.assertNotIn(word,r.book.summary())

    def test_battle_pass_records_claim_and_no_red_dot(self):
        r=self.route()
        r.pass_page=Mock(side_effect=[(936,659),()])
        r.pass_finish=Mock(return_value=None)
        r.battle_pass()
        self.assertEqual(r.click.call_args_list,[call(936,659)])
        self.assertEqual(r.book.pass_clicked,{'pass_tasks'})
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

    def test_battle_pass_clears_stale_parent_failure_on_success(self):
        r=self.route()
        r.book.rewards['侦探行令']={'status':'failed','detail':'旧失败'}
        r.pass_page=Mock(side_effect=[(),()])
        r.battle_pass()
        self.assertNotIn('侦探行令',r.book.rewards)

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

    def test_execute_records_battle_pass_failure_without_leaking_cli_words(self):
        plan=Plan(launch=False)
        r=Mock(plan=plan,free=0,book=Ledger(plan))
        r.page.return_value='world'
        r.battle_pass.side_effect=RuntimeError('侦探行令有红点，但未确认「一键收取」，请手动查看')
        with self.assertRaises(RuntimeError):Route.execute(r)
        self.assertEqual(r.book.rewards['侦探行令']['status'],'failed')
        self.assertIn('未确认一键收取',r.book.rewards['侦探行令']['detail'])
        for word in FORBIDDEN:
            self.assertNotIn(word,r.book.summary())

    def test_execute_does_not_add_parent_when_subitem_failed_recorded(self):
        plan=Plan(launch=False)
        r=Mock(plan=plan,free=0,book=Ledger(plan))
        r.page.return_value='world'
        def fail():
            r.book.reward('侦探行令·纪事','no_red_dot')
            r.book.reward('侦探行令·行录','failed','页面未识别')
            raise RuntimeError('请手动查看')
        r.battle_pass.side_effect=fail
        with self.assertRaises(RuntimeError):Route.execute(r)
        self.assertNotIn('侦探行令',r.book.rewards)
        self.assertEqual(r.book.rewards['侦探行令·行录']['status'],'failed')
        for word in FORBIDDEN:
            self.assertNotIn(word,r.book.summary())


class RewardSummary(unittest.TestCase):
    def test_summary_lists_each_item_outcome(self):
        book=Ledger(Plan(launch=False))
        book.reward('城中漫游','claimed','活跃 20 点；任务 登录游戏')
        book.reward('侦探行令·纪事','no_red_dot')
        book.reward('侦探行令·行录','no_red_dot')
        book.reward('阶段计划','failed','页面未识别')
        book.reward('小月卡','no_red_dot','未检测到小月卡提示')
        text=book.summary()
        self.assertIn('本次未分配历练预算',text)
        for expected in ('领奖明细[','城中漫游=已领(活跃 20 点；任务 登录游戏)',
                         '侦探行令·纪事=无红点','侦探行令·行录=无红点',
                         '阶段计划=失败(页面未识别)','小月卡=无红点(未检测到小月卡提示)'):
            self.assertIn(expected,text)

    def test_reward_does_not_downgrade_claimed_or_capped(self):
        book=Ledger(Plan())
        book.reward('侦探行令·纪事','claimed','已点「一键收取」')
        book.reward('侦探行令·纪事','no_red_dot')
        self.assertEqual(book.rewards['侦探行令·纪事']['status'],'claimed')
        book.reward('阶段计划','capped','已达本周经验上限')
        book.reward('阶段计划','no_red_dot')
        book.reward('阶段计划','skipped','跳过')
        self.assertEqual(book.rewards['阶段计划']['status'],'capped')
        book.reward('侦探行令·行录','skipped','纪事已达本周上限')
        book.reward('侦探行令·行录','no_red_dot')
        self.assertEqual(book.rewards['侦探行令·行录']['status'],'skipped')

    def test_reward_merges_repeated_claims(self):
        book=Ledger(Plan())
        book.reward('城中漫游','claimed','活跃 20 点；任务 登录游戏')
        book.reward('城中漫游','claimed','活跃 40 点；任务 登录游戏')
        detail=book.rewards['城中漫游']['detail']
        self.assertIn('活跃 20 点',detail)
        self.assertIn('活跃 40 点',detail)
        self.assertEqual(detail.count('任务 登录游戏'),1)

    def test_failure_preserves_partial_detail_and_sanitizes_cli_words(self):
        book=Ledger(Plan())
        book.reward('阶段计划','claimed','已领 1 项')
        raw='请手动查看 权限不足 窗口已变化 中止 协议 验证码 至少 1280 已暂停'
        book.reward('阶段计划','failed',raw)
        self.assertEqual(book.rewards['阶段计划']['status'],'failed')
        self.assertIn('已领 1 项',book.rewards['阶段计划']['detail'])
        for text in (book.summary(),'日常结束 · 共领奖 0 次 · '+book.summary(),
                     '日常已停止 · '+book.summary()):
            for word in FORBIDDEN:
                self.assertNotIn(word,text)

    def test_reward_failure_codes_are_controlled_and_safe(self):
        cases=[(PageRecognitionError('未识别到预期页面，已停止操作'),'页面未识别'),
               (StaleFrame('等待游戏画面变化'),'画面等待超时'),
               (CaptureUnavailable('窗口画面不可用，等待游戏恢复'),'画面等待超时'),
               (RuntimeError('侦探行令有红点，但未确认「一键收取」，请手动查看'),'未确认一键收取'),
               (RuntimeError('结算费用或倍率不符，请手动核对'),'结算未确认'),
               (RuntimeError('活跃奖励状态未刷新'),'活跃状态未确认'),
               (RuntimeError('权限不足'),'画面状态异常'),
               (RuntimeError('未知错误'),'步骤异常')]
        for exc,expected in cases:
            code=reward_failure(exc)
            self.assertEqual(code,expected)
            for word in FORBIDDEN:
                self.assertNotIn(word,code)

    def test_route_copies_entry_monthly_card_status(self):
        for status,detail,expected in (
                ('claimed','已点「点击领取」','小月卡=已领(已点「点击领取」)'),
                ('closed','已关闭小月卡提示页','小月卡=已关闭(已关闭小月卡提示页)')):
            plan=Plan()
            book=Ledger(plan)
            job=SimpleNamespace(plan=plan,book=book,stop=Mock(),attack=Mock(),
                                monthly_card_status=(status,detail),progress=Mock())
            with patch('daily.owner',return_value=(1,2,3)), \
                 patch('daily.Vision'),patch('daily.Capture'):
                route=Route(job,123)
            self.assertIs(route.book,book)
            self.assertEqual(book.rewards['小月卡'],{'status':status,'detail':detail})
            self.assertIn(expected,book.summary())


class EntryMonthlyStatus(unittest.TestCase):
    def replay(self,sequence,step=1.3,uid='',marks=None):
        task=entry.Entry()
        tick=[-1]
        events=[]
        marks=[] if marks is None else marks
        def mark(who,when,profile=None):
            marks.append((who,when))
        def advance(_):
            tick[0]+=1
            return tick[0]>=len(sequence)
        def state():return sequence[tick[0]]
        def clock():return tick[0]*step+100
        def detect(*args):return state()[1]
        def dispatch(who,p,*args,**kwargs):
            events.append((who[0],p))
            return True
        def retry(who,cue,layout,stop,refresh,*,cursor_sync,**kwargs):return 'changed'
        with ExitStack() as stack:
            def stub(name,**kwargs):return stack.enter_context(patch('entry.'+name,**kwargs))
            stub('time',monotonic=clock,time=_time.time)
            stub('read_uid',return_value=uid)
            stub('monthly_ledger.needs_check',return_value=True)
            stub('monthly_ledger.mark',side_effect=mark)
            stub('down',return_value=False)
            stub('game_pids',return_value={10})
            stub('multiple_game_windows',return_value=False)
            stub('locate',side_effect=lambda:10)
            stub('game_identity',side_effect=lambda h:(h,h,100.))
            stub('is_game',return_value=True)
            stub('owner',side_effect=lambda h:(h,h))
            stub('read_only',return_value=False)
            stub('focus')
            stub('w',GetForegroundWindow=lambda:10,IsIconic=lambda h:False)
            stub('Capture').return_value.grab.return_value=np.full((720,1280,3),40,np.uint8)
            stub('Vision')
            stub('recognize',side_effect=detect)
            stub('click',side_effect=dispatch)
            stub('retry_monthly',side_effect=retry)
            stack.enter_context(patch.object(task.stop,'wait',side_effect=advance))
            result=task.loop('Launcher.exe',None)
        return result,events,task

    def test_monthly_claim_marks_claimed(self):
        cue=entry.Cue('monthly',(640,562),'5')
        result,events,task=self.replay([(10,cue)]*3+[(10,entry.Cue('world'))]*4)
        self.assertEqual(result,entry.READY)
        self.assertEqual(events,[(10,(640,562))])
        self.assertEqual(task.monthly_card_status,('claimed','已点「点击领取」'))

    def test_monthly_close_only_marks_closed(self):
        cue=entry.Cue('monthly_close',(640,562))
        result,events,task=self.replay([(10,cue)]*3+[(10,entry.Cue('world'))]*4)
        self.assertEqual(result,entry.READY)
        self.assertEqual(events,[(10,(640,562))])
        self.assertEqual(task.monthly_card_status,('closed','已关闭小月卡提示页'))

    def test_no_monthly_prompt_marks_no_red_dot(self):
        result,events,task=self.replay([(10,entry.Cue('world'))]*12)
        self.assertEqual(result,entry.READY)
        self.assertEqual(events,[])
        self.assertEqual(task.monthly_card_status,('no_red_dot','未检测到小月卡提示'))

    def test_monthly_ledger_receives_real_numeric_time(self):
        cue=entry.Cue('monthly',(640,562),'5')
        marks=[]
        result,events,task=self.replay([(10,cue)]*3+[(10,entry.Cue('world'))]*4,
                                       uid='1234567890',marks=marks)
        self.assertEqual(result,entry.READY)
        self.assertEqual(len(marks),1)
        self.assertEqual(marks[0][0],'1234567890')
        self.assertIsInstance(marks[0][1],float)


class FakeCam:
    def __init__(self,results):
        self.results=list(results)
        self.calls=0
        self.timeouts=[]
        self.closed=False
    def get_frame_for_probe(self,timeout):
        self.calls+=1
        self.timeouts.append(timeout)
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
        self.assertEqual(wgc.created[0].timeouts,[1.5,.5,.5])
        self.assertEqual(cam.method,'WGC')
        self.assertEqual(cam.failures,{})
        self.assertEqual(cam.health.snapshot(now=100.)['probe_retries'],{'WGC':2})
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list],[.12,.5])
        self.assertFalse(cam.degraded)

    def test_established_session_keeps_upstream_three_second_tolerance(self):
        wgc=fake_backend([[self.frame]])
        cam=Capture(validator=lambda h:True,health=CaptureHealth())
        cam.backends=(('WGC',wgc),)
        np.testing.assert_array_equal(cam.grab(1),self.frame)
        with self.assertRaises(StaleFrame):cam.grab(1)
        with self.assertRaises(CaptureUnavailable):cam.grab(1)
        self.assertEqual(wgc.created[0].calls,3)
        self.assertEqual(wgc.created[0].timeouts,[1.5,1.5,1.5])
        self.assertEqual(sum(wgc.created[0].timeouts[1:]),3.)
        self.sleep.assert_not_called()

    def test_render_full_probe_is_not_retried(self):
        gdi=fake_backend([[None]*5])
        cam=Capture(validator=lambda h:True,health=CaptureHealth())
        cam.backends=(('窗口 RenderFull',gdi),)
        with self.assertRaises(CaptureUnavailable):cam.grab(1)
        self.assertEqual(gdi.created[0].calls,1)
        self.assertEqual(gdi.created[0].timeouts,[1.5])
        self.assertEqual(cam.health.snapshot(now=100.)['probe_retries'],{})
        self.sleep.assert_not_called()

    def test_fallback_and_steady_recovery_to_preferred_backend(self):
        wgc=fake_backend([[None]*8,[self.frame]])
        hdr=fake_backend([[self.frame]*6])
        gdi=fake_backend([[self.frame]])
        cam=Capture(validator=lambda h:True,health=CaptureHealth())
        cam.backends=(('WGC',wgc),('WGC HDR',hdr),('窗口 RenderFull',gdi))
        np.testing.assert_array_equal(cam.grab(1),self.frame)
        self.assertEqual(cam.method,'WGC HDR')
        self.assertEqual(wgc.created[0].calls,3)  # bounded retries only
        self.assertEqual(cam.retry_after,104.)  # upstream early retry after 1 failure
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

    def test_fallback_session_not_destroyed_during_preferred_backoff(self):
        frames=[np.full((720,1280,3),40+i,np.uint8) for i in range(1,9)]
        wgc=fake_backend([[None]*8,[self.frame]])
        hdr=fake_backend([frames])
        cam=Capture(validator=lambda h:True,health=CaptureHealth())
        cam.failures['WGC']=5  # next failure enters a 32 s backoff
        cam.backends=(('WGC',wgc),('WGC HDR',hdr))
        np.testing.assert_array_equal(cam.grab(1),frames[0])
        self.assertEqual(cam.method,'WGC HDR')
        self.assertEqual(cam.backoff['WGC'],132.)
        self.assertEqual(cam.retry_after,145.)  # early retry, backed off and capped at 45 s
        # 8 s/12 s markers are inside the preferred backend backoff window.
        for now in (108.5,120.):
            self.clock[0]=now
            np.testing.assert_array_equal(cam.grab(1),frames[1 if now==108.5 else 2])
            self.assertEqual(cam.method,'WGC HDR')
            self.assertEqual(len(hdr.created),1)
            self.assertFalse(hdr.created[0].closed)
        self.clock[0]=146.
        np.testing.assert_array_equal(cam.grab(1),self.frame)
        self.assertEqual(cam.method,'WGC')
        self.assertTrue(hdr.created[0].closed)
        self.assertEqual(len(wgc.created),2)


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
        layout=SimpleNamespace(frame=lambda img:img,logical=())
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

    def test_stable_hard_cap_with_repeated_epoch_changes(self):
        r=Route.__new__(Route)
        r.epoch=0
        r.shape=None
        r.stamp=0
        r.valid=Mock(return_value=True)
        now=[0.]
        def clock():return now[0]
        def wait(seconds):now[0]+=seconds
        r.wait=Mock(side_effect=wait)
        def frame():
            r.epoch+=1
            r.stamp=now[0]
            return object()
        r.frame=frame
        with patch('daily.clock',side_effect=clock):
            with self.assertRaisesRegex(RuntimeError,'timeout'):
                Route.stable(r,lambda img:None,'timeout',timeout=7)
        self.assertGreaterEqual(now[0],7)
        self.assertLess(now[0],10)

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
