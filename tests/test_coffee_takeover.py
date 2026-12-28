"""Offline coffee handoff and settlement tests. The bridge never sends desktop input."""
from itertools import count
from unittest import TestCase
from unittest.mock import Mock,call,patch

import cv2
import numpy as np

from affairs import Affairs,Bill,LeisureLedgerError,Plan,CafeBot,T,core,coffee_skip_prompt,order_progressed
from coffee import CONFIG
from screen import StaleFrame
from tests.test_coffee_entry import scene,counter
from tests.test_vine_entry import canvas,paste


def reward():
    image=scene('complete','claim','chest','skip_exit')
    paste(image,T['retry'],582,645)
    return image


def dialog():
    return reward()//2


class Takeover(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg=core.load_config(CONFIG)

    def setUp(self):
        self.b=Mock()
        self.b.stop.wait.return_value=False
        self.b.config.baseline=(1280,720)
        self.start=self.b.config.entry.click=(1112,621)
        self.b.config.wait_for_first_step_seconds=60
        self.bot=Mock()
        self.bot.analyzer.analyze.return_value.step='step1'
        self.bot.analyzer.detect_entry.return_value.is_menu=True
        self.v=Mock()
        self.v.words.return_value=[('确定要放弃本次奖励吗',630,298),('确认',762,478)]
        self.task=Affairs(self.b,self.bot,Mock(),Plan('daily',1,0,retry_cursor=True),self.v)
        self.daily=scene('cafe','daily','start','lesson')
        self.peak=scene('cafe','peak','peak_start')
        self.paid=scene('complete','exit','obtained','retry')

    def route(self,*frames):
        self.b.grab.side_effect=lambda:frames[self.b.click.call_count+self.b.interact.call_count]

    def clicks(self):
        return [c.args[0] for c in self.b.click.call_args_list]

    def test_failed_score_requires_complete_set_of_labels(self):
        from affairs import service_screen
        keys=('failed','score_label','score_orders','score_continue')
        self.assertEqual(service_screen(scene(*keys)),'failed_score')
        for missing in keys:
            self.assertNotEqual(service_screen(scene(*(key for key in keys if key!=missing))),'failed_score')

    def test_score_requires_labels_and_continue_prompt_not_just_complete(self):
        from affairs import service_screen
        labels=('complete','score_label','score_orders','score_continue')
        self.assertEqual(service_screen(scene(*labels)),'score')
        for missing in labels:
            self.assertNotEqual(service_screen(scene(*(k for k in labels if k!=missing))),'score')
        self.assertNotEqual(service_screen(scene(*labels)//2),'score')
        self.assertEqual(service_screen(scene(*labels,'claim','chest')),'claim')

    def test_peak_four_rounds_verified_misses_and_no_last_replay(self):
        self.task.plan=Plan('peak',4,0,retry_cursor=True)
        score=scene('complete','score_label','score_orders','score_continue')
        frames=[self.peak,canvas()]
        for i in range(3):
            frames.extend([score,score,reward(),reward(),dialog(),dialog(),canvas()])
        # Advancing a round is driven by the game, not an extra click.
        self.b.grab.side_effect=lambda:frames[0]
        def advance(*args,**kwargs):
            frames.pop(0)
        self.b.click.side_effect=advance
        def finish():
            self.assertTrue(np.array_equal(frames[0],canvas()))
            frames.pop(0)
            if not frames:frames.extend([score,reward()])
        self.bot._run_session.side_effect=finish
        self.task.run()
        self.assertEqual(self.clicks(),[self.start]+
                         [(640,554),(640,554),(640,659),(640,659),(762,478),(762,478)]*3+[(640,554)])
        for i,c in enumerate(self.b.click.call_args_list[1:-1]):
            self.assertEqual('retry_check' in c.kwargs,i%2==1)
        self.assertEqual((self.task.done,self.task.spent,self.task.failures),(4,0,0))
        self.assertEqual(self.bot._run_session.call_count,4)

    def test_score_after_ambiguous_material_stops_only_at_reward(self):
        bot,order=self.missed_cup()
        alt=bot._card_click(order.target_matches[1].candidate)
        bot.analyzer.analyze.return_value=order
        bot.analyzer.pending_selection.return_value=None
        score=scene('complete','score_label','score_orders','score_continue')
        self.b.grab.side_effect=lambda:reward() if self.b.click.call_count==2 else (
            score if bot.analyzer.pending_selection.call_count>=8 else canvas())
        self.assertEqual(self.task.finish_session()[0],'claim')
        self.assertEqual(self.clicks(),[alt,(640,554)])
        self.b.press.assert_not_called()

    def test_score_replaces_order_during_live_marker_read(self):
        from affairs import CafeAnalyzer
        bot,order=self.missed_cup()
        bot.analyzer=CafeAnalyzer.__new__(CafeAnalyzer)
        bot.analyzer._detect_step=Mock(return_value=(None,{}))
        bot._run_session=lambda:bot._confirm_selection(order,order.target_matches)
        score=scene('complete','score_label','score_orders','score_continue')
        self.route(cv2.cvtColor(score,cv2.COLOR_GRAY2BGR),reward())
        self.assertEqual(self.task.finish_session()[0],'claim')
        self.assertEqual(self.clicks(),[(640,554)])
        self.b.press.assert_not_called()

    def test_score_retry_cancelled_by_stale_frame_or_f8(self):
        score=scene('complete','score_label','score_orders','score_continue')
        self.b.grab.side_effect=[score,score,StaleFrame(),score,StaleFrame(),reward(),reward()]
        self.assertEqual(self.task.finish_session()[0],'claim')
        self.assertEqual(self.clicks(),[(640,554)])
        self.b.grab.side_effect=None
        self.b.grab.return_value=score
        self.b.click.reset_mock()
        self.b.stop.wait.side_effect=lambda delay:delay==.30
        with self.assertRaises(core.AbortRequested):self.task.finish_session()
        self.assertEqual(self.clicks(),[(640,554)])

    def test_score_already_advanced_does_not_click_reward(self):
        score=scene('complete','score_label','score_orders','score_continue')
        self.b.grab.side_effect=[score,score,reward(),reward(),reward()]
        self.assertEqual(self.task.finish_session()[0],'claim')
        self.b.click.assert_not_called()

    def test_score_changes_at_the_direct_press_boundary(self):
        from coffee import Bridge
        score=scene('complete','score_label','score_orders','score_continue')
        claim=reward()
        for bg,sync in ((False,False),(False,True),(True,False)):
            for changed in (False,True):
                with (self.subTest(background=bg,sync=sync,changed=changed),
                      patch('coffee.Capture'),patch('coffee.is_game',return_value=True),
                      patch('coffee.win32process.GetWindowThreadProcessId',return_value=(1,2)),
                      patch('coffee.perform',return_value=True) as send,
                      patch('coffee.background_input',return_value=True) as post):
                    b=Bridge(1,self.b.config,self.b.stop,True,Mock(),cursor_sync=sync)
                    b.check=Mock(return_value=bg)
                    b.dims=(720,1280)
                    b.coffee_click=True
                    b.grab=Mock(side_effect=[score,claim if changed else score,claim,claim,claim])
                    self.task.bridge=b
                    self.assertEqual(self.task.continue_score()[0],'claim')
                    self.assertEqual(send.call_count+post.call_count,0 if changed else 1)
                    if not changed:
                        self.assertEqual((post if bg else send).call_args.args[2].point,(1280,1108))

    def test_score_on_start_skips_old_reward_then_reopens_selected_mode(self):
        score=scene('complete','score_label','score_orders','score_continue')
        self.task.plan=Plan('peak',1,0,retry_cursor=True)
        self.route(score,reward(),dialog(),self.daily,self.peak,canvas())
        self.assertEqual(self.task.enter(),'peak')
        self.assertEqual(self.clicks(),[(640,554),(414,659),(762,478),(278,82),self.start])
        self.assertEqual((self.task.done,self.task.spent),(0,0))

    def test_score_no_cursor_without_opt_in_and_no_second_retry(self):
        score=scene('complete','score_label','score_orders','score_continue')
        self.task.plan=Plan('peak',1,0)
        self.b.grab.return_value=score
        self.b.stop.wait.side_effect=lambda delay:delay==3
        with patch('affairs.time.monotonic',side_effect=count(0,1)):
            with self.assertRaises(core.AbortRequested):self.task.finish_session()
        self.assertIn('未进入奖励页',self.task.report.call_args.args[0])
        self.assertEqual(self.clicks(),[(640,554)]*2)
        for c in self.b.click.call_args_list:self.assertFalse(c.kwargs.get('retry_check'))

    def test_background_daily_retries_score_but_never_clicks_claim(self):
        self.task.plan=Plan('peak',1,10,daily_activity=True)
        score=scene('complete','score_label','score_orders','score_continue')
        self.b.last_background=True
        self.b.grab.return_value=score
        self.task.result_click('score',(640,554))
        self.assertEqual(self.clicks(),[(640,554)]*2)
        self.b.click.reset_mock()
        self.b.grab.return_value=reward()
        self.task.result_click('score',(640,554))
        self.b.click.assert_not_called()

    def test_no_skip_retry_if_prompt_becomes_a_charge(self):
        self.task.plan=Plan('peak',2,0,retry_cursor=True)
        self.route(reward(),dialog(),dialog())
        self.v.words.side_effect=[self.v.words.return_value]*3+[
            [('是否消耗20点跳过奖励',630,298),('确认',762,478)]]*60
        with patch('affairs.time.monotonic',side_effect=count(0,1)):
            with self.assertRaisesRegex(core.BotError,'下一局'):self.task.replay(reward())
        self.assertEqual(self.clicks(),[(640,659),(762,478)])
        self.assertEqual(self.task.spent,0)

    def test_result_retry_guard_cancels_after_target_change(self):
        self.task.plan=Plan('peak',2,0,retry_cursor=True)
        score=scene('complete','score_label','score_orders','score_continue')
        for action,point,source in [('score',(640,554),score),('replay',(640,659),reward()),
                                    ('skip_exit',(414,659),reward()),('skip_pending',(762,478),dialog())]:
            self.b.click.reset_mock()
            self.b.grab.return_value=source
            self.task.result_click(action,point)
            self.assertEqual(self.clicks(),[point,point])
            verify=self.b.click.call_args.kwargs['retry_check']
            self.assertTrue(verify())
            self.b.grab.return_value=self.paid
            self.assertFalse(verify())

    def test_no_replay_from_final_round_or_paid_plan(self):
        for budget,done in [(0,2),(20,1)]:
            self.task.plan=Plan('peak',2,budget,retry_cursor=True)
            self.task.done=done
            with self.assertRaisesRegex(core.BotError,'重新挑战'):self.task.replay(reward())
        self.b.click.assert_not_called()

    def test_unpaid_previous_reward_uses_only_left_then_selected_mode(self):
        self.task.plan=Plan('peak',1,0,retry_cursor=True)
        self.route(reward(),self.daily,self.peak,canvas())
        self.assertEqual(self.task.enter(),'peak')
        self.assertEqual(self.clicks(),[(414,659),(278,82),self.start])
        self.assertIn('entry_check',self.b.click.call_args_list[0].kwargs)
        self.assertNotIn('retry_check',self.b.click.call_args_list[0].kwargs)
        self.assertEqual((self.task.done,self.task.spent),(0,0))
        self.bot.analyzer.clear_recorded_order_row.assert_called_once()

    def test_skip_exit_with_dialog_retains_new_final_reward(self):
        self.route(reward(),dialog(),self.daily,canvas())
        self.bot._run_session.side_effect=lambda:setattr(self.b.grab,'side_effect',lambda:reward())
        self.task.run()
        self.assertEqual(self.clicks(),[(414,659),(762,478),self.start])
        confirm=self.b.click.call_args_list[1]
        self.assertEqual(confirm.args,((762,478),))
        self.assertIn('entry_check',confirm.kwargs)
        self.assertNotIn('retry_check',confirm.kwargs)
        self.bot._run_session.assert_called_once()
        self.assertEqual((self.task.done,self.task.spent,self.task.failures),(1,0,0))

    def test_start_on_confirm_dialog_with_minor_ocr_jitter(self):
        self.route(dialog(),counter(),self.daily,canvas())
        self.v.words.side_effect=[[('跳过奖励',600,300),('确认',x,478)] for x in (760,761,762)]
        self.assertEqual(self.task.enter(),'daily')
        self.assertEqual(self.clicks(),[(762,478),self.start])
        self.b.interact.assert_called_once_with()

    def test_pending_dialog_does_not_conflict_with_paid_settings(self):
        self.task.plan=Plan('peak',1,10)
        self.route(dialog())
        with self.assertRaisesRegex(core.BotError,'冲突'):
            self.task.run()
        self.b.click.assert_not_called()

    def test_unrelated_or_charge_dialog_and_faded_labels_do_not_authorize_skip(self):
        self.assertFalse(coffee_skip_prompt(canvas(),canvas(),self.v))
        self.assertFalse(coffee_skip_prompt(reward(),reward(),self.v))
        self.v.words.assert_not_called()
        self.v.words.return_value=[('是否消耗20点跳过奖励',630,298),('确认',762,478)]
        self.assertFalse(coffee_skip_prompt(dialog(),dialog(),self.v))
        self.route(dialog())
        with patch('affairs.time.monotonic',side_effect=count(0,3)):
            with self.assertRaises(core.BotError):
                self.task.enter()
        self.b.click.assert_not_called()

    def test_skip_prompt_rejects_competing_dialog_fragments_below_the_question(self):
        from vine import skip_dialog
        clean=[('是否放弃本次奖励？',640,306),('取消',492,478),('确认',762,478)]
        self.assertEqual(skip_dialog(clean),('skip',762,478))
        for risk in ('付款','使用精力','确认交易','更换账号','同意协议','获得道具','重新挑战',
                     'Purchase','Use Energy','Confirm Order','Exit Game','Sign In'):
            with self.subTest(risk=risk):
                mid=len(risk)//2
                rows=clean+[(risk[:mid],423,420),(risk[mid:],566,420)]
                self.v.words.return_value=rows
                self.assertIsNone(skip_dialog(rows))
                self.assertIsNone(coffee_skip_prompt(dialog(),dialog(),self.v))

    def test_changed_skip_or_confirm_page_stops_before_press(self):
        for initial in (dialog(),reward()):
            with self.subTest(dialog=initial.max()<150):
                self.b.grab.side_effect=[initial,initial,self.paid]
                with self.assertRaises(core.BotError):self.task.enter()
                self.b.click.assert_not_called()

    def test_slow_skip_retries_only_once_on_same_page(self):
        self.route(reward(),reward(),reward())
        with patch('affairs.time.monotonic',side_effect=count(0,1)):
            with self.assertRaisesRegex(core.BotError,'未确认跳过并退出'):
                self.task.enter()
        self.assertEqual(self.clicks(),[(414,659)]*2)
        self.assertIn('retry_check',self.b.click.call_args.kwargs)

    def test_receipt_does_not_repeat_claim_or_count_old_round(self):
        self.task.plan=Plan('daily',1,20,retry_cursor=True)
        self.route(self.paid,self.peak,self.daily,canvas())
        with patch('affairs.balance',return_value=42):
            self.assertEqual(self.task.enter(),'daily')
        self.assertEqual(self.clicks(),[(470,659),(118,82),self.start])
        self.assertEqual((self.task.done,self.task.spent),(0,0))

    def test_paid_existing_claim_checks_bill_and_counts_once(self):
        self.task.plan=Plan('daily',1,20)
        self.route(reward(),self.paid)
        from affairs import Bill
        self.task.read_bill=Mock(return_value=Bill(42,1,1,20,20000,False))
        with patch('affairs.balance',return_value=22),patch('affairs.digits',return_value='20000'):
            self.task.run()
        self.task.read_bill.assert_called_once()
        self.assertEqual(self.clicks(),[(864,660),(469,660)])
        self.assertEqual((self.task.done,self.task.spent),(1,20))
        self.bot._run_session.assert_not_called()

    def test_no_old_reward_actions_in_daily_task(self):
        self.task.plan=Plan('peak',1,10,daily_activity=True)
        for page in (reward(),self.paid,dialog()):
            self.route(page)
            with patch('affairs.time.monotonic',side_effect=count(0,1)):
                with self.assertRaises(core.BotError):self.task.run()
        self.b.click.assert_not_called()

    def pending_payment(self):
        self.task.plan=Plan('daily',1,20)
        self.b.background=True
        self.b.payment_check=None
        self.task.ledger=Mock()
        self.b.grab.return_value=reward()
        self.charge=Bill(42,1,1,20,20000,False)
        self.bill=self.enterContext(patch('affairs.bill',return_value=self.charge))
        self.enterContext(patch('affairs.digits',return_value='20000'))
        self.after=self.enterContext(patch('affairs.balance',return_value=22))
        self.uid=self.enterContext(patch('account_vision.read_uid',return_value='first'))
        self.enterContext(patch('affairs.time.monotonic',side_effect=count(0,1)))
        def send(point,*,entry_check):
            if point==(864,660):
                self.assertTrue(self.b.payment_check(self.b.grab()))
                self.assertTrue(entry_check())
                self.b.grab.side_effect=StaleFrame()
        self.b.click.side_effect=send

    def test_stale_payment_receipt_waits_read_only_then_commits_original_once(self):
        self.pending_payment()
        delays=[]
        def wait(delay):
            if delay>=3:
                delays.append(delay)
                self.task.ledger.commit.assert_not_called()
                if delay==8:
                    self.b.grab.side_effect=None
                    self.b.grab.return_value=self.paid
            return len(delays)>3
        self.b.stop.wait.side_effect=wait
        self.assertEqual(self.task.collect(),22)
        self.assertEqual(delays,[3,5,8])
        self.assertEqual(self.clicks(),[(864,660),(469,660)])
        self.assertIsNone(self.b.payment_check)
        self.task.ledger.reserve.assert_called_once_with('leisure',20)
        self.task.ledger.commit.assert_called_once_with('leisure',20)
        self.assertEqual((self.task.spent,self.task.done,self.task.coins),(20,1,20000))

    def test_changed_payment_context_or_f8_keeps_pending_and_never_replays(self):
        for reason in ('account','window','order','receipt','menu','F8'):
            with self.subTest(reason=reason):
                self.setUp()
                self.pending_payment()
                def wait(delay):
                    if delay==3:
                        self.b.grab.side_effect=None
                        self.b.grab.return_value=self.paid
                        if reason=='account':self.uid.return_value='second'
                        if reason=='window':self.b.owner=(7,9)
                        if reason=='order':
                            self.b.grab.return_value=reward()
                            self.bill.return_value=Bill(52,1,1,20,20000,False)
                        if reason=='receipt':self.after.return_value=31
                        if reason=='menu':self.b.grab.return_value=self.daily
                        if reason=='F8':return True
                    return delay>=5
                self.b.stop.wait.side_effect=wait
                with self.assertRaises(LeisureLedgerError) as failure:self.task.collect()
                self.assertTrue(failure.exception.final)
                self.assertEqual(self.clicks(),[(864,660)])
                self.assertIsNone(self.b.payment_check)
                self.task.ledger.commit.assert_not_called()
                self.assertEqual((self.task.spent,self.task.done),(0,0))

    def test_mid_order_counts_and_next_round_goes_through_selected_menu(self):
        self.task.plan=Plan('peak',2,0)
        def frame():
            if self.bot._run_session.call_count==0:return canvas()
            if self.bot._run_session.call_count==2:return reward()
            return (reward(),self.daily,self.peak,canvas())[self.b.click.call_count]
        self.b.grab.side_effect=frame
        self.task.run()
        self.assertEqual(self.clicks(),[(414,659),(278,82),self.start])
        self.assertEqual((self.task.done,self.task.spent),(2,0))
        self.assertEqual(self.bot._run_session.call_count,2)

    def test_delayed_loading_requires_same_step_twice(self):
        from types import SimpleNamespace
        self.b.grab.side_effect=[canvas(),StaleFrame(),canvas(),canvas(),canvas(),canvas()]
        self.bot.analyzer.analyze.side_effect=[SimpleNamespace(step=s) for s in (None,'step1','step2','step3','step3')]
        self.assertEqual(self.task.enter(),'playing')
        self.assertEqual(self.b.grab.call_count,6)
        self.b.click.assert_not_called()
        self.b.interact.assert_not_called()

    def selection(self,step,indices,checked):
        targets=tuple(core.TargetMatch(i,index,step.candidates[index],60,1) for i,index in enumerate(indices))
        return core.Observation(step,{},0,False,targets,tuple(i in checked for i in range(len(step.candidates))))

    def test_partial_and_complete_selections_advance_only_missing_targets(self):
        for num,indices in ((0,(0,5)),(1,(4,6))):
            for checked in (indices[:1],indices):
                with self.subTest(num=num,checked=checked):
                    bot=CafeBot.__new__(CafeBot)
                    bot.config=self.cfg
                    bot.screen=bot.input=Mock()
                    bot.screen.stop.wait.return_value=False
                    bot.screen.grab.side_effect=[canvas()]*3+[reward()]*3
                    bot.retry_cursor=False
                    bot.analyzer=Mock()
                    step=self.cfg.steps[num]
                    order=self.selection(step,indices,checked)
                    bot.analyzer.analyze.side_effect=[order]*3+[core.Observation(None,{},200,True)]
                    bot._wait_for_target_markers=Mock(return_value=True)
                    task=Affairs(bot.input,bot,Mock(),Plan('daily',1,0),self.v)
                    with patch.object(core,'esc_pressed',return_value=False):
                        task.run()
                    self.assertEqual(bot.input.click.call_args_list,
                                     [call(bot._card_click(step.candidates[i])) for i in indices if i not in checked])
                    bot.input.press.assert_called_once_with('space')
                    self.assertEqual((task.done,task.spent),(1,0))

    def test_inconsistent_selected_item_blocks_advance(self):
        self.b.grab.return_value=canvas()
        self.bot.analyzer.analyze.return_value=self.selection(self.cfg.steps[0],(0,4),(1,))
        with self.assertRaisesRegex(core.BotError,'材料与当前订单不符'):self.task.run()
        self.b.click.assert_not_called()
        self.bot._run_session.assert_not_called()

    def test_running_fire_bar_is_not_started_again(self):
        bot=CafeBot.__new__(CafeBot)
        bot.retry_cursor=True
        bot.screen=bot.input=Mock()
        bot.analyzer=Mock()
        bot.analyzer.detect_fire_fill_top.return_value=800
        bot.analyzer.detect_fire_target_y.return_value=800
        f=np.zeros((1536,2730,3),np.uint8)
        self.assertTrue(bot._run_hold_step(self.cfg.steps[2],f))
        bot.input.key_down.assert_not_called()
        bot.input.key_up.assert_not_called()

    def test_partially_filled_fire_bar_continues_holding(self):
        bot=CafeBot.__new__(CafeBot)
        bot.screen=bot.input=Mock()
        bot.analyzer=Mock()
        bot.analyzer.detect_fire_fill_top.return_value=980
        bot.analyzer.detect_fire_target_y.return_value=900
        f=np.zeros((1536,2730,3),np.uint8)
        with patch.object(core.CoffeeBot,'_run_hold_step',return_value=True) as hold:
            self.assertTrue(bot._run_hold_step(self.cfg.steps[2],f))
        hold.assert_called_once()

    def missed_cup(self):
        bot=CafeBot.__new__(CafeBot)
        bot.config=self.cfg
        bot.screen=bot.input=self.b
        bot.retry_cursor=True
        bot.analyzer=Mock()
        bot._wait_for_target_markers=Mock(return_value=False)
        order=self.selection(self.cfg.steps[0],(1,5),(1,))
        bot.analyzer.pending_selection.return_value={5}
        self.task.bot=bot
        self.b.grab.return_value=canvas()
        self.enterContext(patch.object(core,'esc_pressed',return_value=False))
        return bot,order

    def test_no_progress_after_retries_never_rearms_the_same_order(self):
        bot,order=self.missed_cup()
        alt=bot._card_click(order.target_matches[1].candidate)
        bot.analyzer.analyze.return_value=order
        self.b.stop.wait.side_effect=lambda delay:delay==8
        with patch('affairs.time.monotonic',side_effect=count(0,1)):
            with self.assertRaises(core.AbortRequested):
                self.task.finish_session()
        self.assertEqual([c.args[0] for c in self.b.stop.wait.call_args_list if c.args[0]>=3],[3,5,8])
        self.assertIn('未确认进展',self.task.report.call_args.args[0])
        self.assertEqual(self.clicks(),[alt,alt,alt])
        self.b.press.assert_not_called()
        self.assertEqual((self.task.done,self.task.spent),(0,0))

    def test_material_timeout_waits_for_late_settlement_in_original_session(self):
        bot,order=self.missed_cup()
        bot.analyzer.analyze.return_value=order
        def wait(delay):
            if delay==3:self.b.grab.return_value=reward()
            return delay==5
        self.b.stop.wait.side_effect=wait
        with patch('affairs.time.monotonic',side_effect=count(0,1)):
            self.assertEqual(self.task.finish_session()[0],'claim')
        self.assertEqual(self.clicks(),[bot._card_click(order.target_matches[1].candidate)]*3)
        self.b.press.assert_not_called()
        self.b.interact.assert_not_called()

    def test_daily_material_timeout_then_late_score_retries_only_blank_space(self):
        bot,order=self.missed_cup()
        self.task.plan=Plan('peak',1,30,daily_activity=True)
        self.b.last_background=True
        score=scene('complete','score_label','score_orders','score_continue')
        bot.analyzer.analyze.return_value=order
        bot.analyzer.pending_selection.return_value=None
        pauses=[]
        def wait(delay):
            if delay>=3:
                pauses.append(delay)
                self.b.grab.return_value=score
            return len(pauses)>1
        self.b.stop.wait.side_effect=wait
        def dropped(*args,**kwargs):
            if self.b.click.call_count==3:self.b.grab.return_value=reward()
        self.b.click.side_effect=dropped
        with patch('affairs.time.monotonic',side_effect=count(0,.25)):
            self.assertEqual(self.task.finish_session()[0],'claim')
        self.assertEqual(pauses,[3])
        self.assertEqual(self.clicks(),[bot._card_click(order.target_matches[1].candidate)]+[(640,554)]*2)
        self.assertEqual((self.task.done,self.task.spent),(0,0))
        self.b.press.assert_not_called()
        self.b.interact.assert_not_called()

    def test_unknown_entry_waits_until_stop_without_any_input(self):
        from affairs import CafePageTimeout
        self.task.wait=Mock(side_effect=CafePageTimeout('unknown'))
        self.b.stop.wait.side_effect=lambda delay:delay==8
        with self.assertRaises(core.AbortRequested):self.task.enter()
        self.assertEqual(self.b.stop.wait.call_args_list,[call(3),call(5),call(8)])
        self.b.click.assert_not_called()
        self.b.interact.assert_not_called()

    def test_permission_change_during_unknown_entry_wait_stops_before_login_or_input(self):
        from affairs import CafePageTimeout
        self.b.h=42
        task=Affairs(self.b,self.bot,Mock(),self.task.plan,self.v)
        task.wait=Mock(side_effect=CafePageTimeout('unknown'))
        with patch('screen.read_only',return_value=True) as permission:
            with self.assertRaisesRegex(core.AbortRequested,'权限'):task.enter()
        permission.assert_called_once_with(42)
        task.wait.assert_called_once()
        self.b.interact.assert_not_called()
        self.b.click.assert_not_called()

    def test_bill_change_across_capture_gap_never_authorizes_payment(self):
        self.task.plan=Plan('daily',1,20)
        self.b.grab.side_effect=[reward(),StaleFrame(),reward()]
        with patch('affairs.bill',side_effect=[Bill(42,1,1,20,20000,False),Bill(72,1,1,20,20000,False)]):
            with self.assertRaisesRegex(LeisureLedgerError,'账单已变化'):self.task.collect()
        self.b.click.assert_not_called()

    def test_reconnect_keeps_consecutive_failure_cutoff(self):
        self.task.plan=Plan('peak',None,100)
        self.task.consecutive_failures=1
        self.task.enter=Mock(return_value='peak')
        self.task.finish_session=Mock(return_value=('failed',None))
        self.task.run()
        self.task.enter.assert_called_once()
        self.task.finish_session.assert_called_once()
        self.assertEqual(self.task.consecutive_failures,2)
        self.b.click.assert_not_called()

    def test_late_success_resumes_session_without_clicking_again(self):
        bot,order=self.missed_cup()
        alt=bot._card_click(order.target_matches[1].candidate)
        complete=self.selection(self.cfg.steps[0],(1,5),(1,5))
        bot.analyzer.analyze.side_effect=[order,order,complete,complete,complete,core.Observation(None,{},180,True)]
        self.b.grab.side_effect=lambda:reward() if self.b.press.called else canvas()
        self.assertEqual(self.task.finish_session()[0],'claim')
        self.assertEqual(self.clicks(),[alt,alt,alt])
        self.b.press.assert_called_once_with('space')
        self.assertEqual(self.task.spent,0)

    def test_same_bean_with_new_cup_after_row_transition(self):
        step=self.cfg.steps[0]
        old=self.selection(step,(0,),())
        for lit in ((),(0,)):
            current=self.selection(step,(0,4),lit)
            self.assertTrue(order_progressed(old,current))
            self.assertFalse(order_progressed(current,old))
        self.assertFalse(order_progressed(old,self.selection(step,(0,4),(1,))))
        self.assertFalse(order_progressed(old,old))

    def test_recheck_adds_only_new_cup_to_selected_bean(self):
        bot,_=self.missed_cup()
        step=self.cfg.steps[0]
        old=self.selection(step,(0,),())
        new=self.selection(step,(0,4),(0,))
        bot.analyzer.pending_selection.return_value=None
        bot.analyzer.analyze.side_effect=[old,new,new,new,core.Observation(None,{},180,True)]
        self.b.grab.side_effect=lambda:reward() if self.b.press.called else canvas()
        bot._wait_for_target_markers.side_effect=[False,True]
        self.assertEqual(self.task.finish_session()[0],'claim')
        self.assertEqual(self.clicks(),[bot._card_click(step.candidates[i]) for i in (0,4)])
        self.b.press.assert_called_once_with('space')

    def test_changed_order_after_missed_cup_restarts_recognition_not_the_game(self):
        bot,order=self.missed_cup()
        alt=bot._card_click(order.target_matches[1].candidate)
        new=self.selection(self.cfg.steps[0],(2,),())
        new_click=bot._card_click(new.target_matches[0].candidate)
        partial=self.selection(self.cfg.steps[0],(1,),(1,))
        bot.analyzer.analyze.side_effect=[order,partial,partial,new,new,new,core.Observation(None,{},180,True)]
        self.b.grab.side_effect=lambda:reward() if self.b.press.called else canvas()
        bot._wait_for_target_markers.side_effect=[False,False,False,True]
        self.assertEqual(self.task.finish_session()[0],'claim')
        self.assertEqual(self.clicks(),[alt,alt,alt,new_click])
        self.b.press.assert_called_once_with('space')
        self.b.interact.assert_not_called()

    def test_busy_material_then_settlement_or_f8(self):
        from affairs import CoffeeInputBusy
        bot,order=self.missed_cup()
        alt=bot._card_click(order.target_matches[1].candidate)
        bot.analyzer.analyze.return_value=order
        self.b.click.side_effect=[None,CoffeeInputBusy('busy')]
        self.b.grab.side_effect=lambda:reward() if self.b.click.call_count==2 else canvas()
        self.assertEqual(self.task.finish_session()[0],'claim')
        self.assertEqual(self.clicks(),[alt,alt])
        self.b.press.assert_not_called()
        self.b.click.side_effect=[None,core.AbortRequested('F8')]
        with self.assertRaisesRegex(core.AbortRequested,'F8'):
            self.task.finish_session()

    def test_f8_during_passive_recovery_prevents_more_input(self):
        bot,order=self.missed_cup()
        alt=bot._card_click(order.target_matches[1].candidate)
        bot.analyzer.analyze.return_value=order
        self.b.stop.wait.side_effect=lambda delay:delay==.08
        with self.assertRaises(core.AbortRequested):
            self.task.finish_session()
        self.assertEqual(self.clicks(),[alt,alt,alt])
        self.b.press.assert_not_called()

    def test_settlement_while_waiting_after_last_retry_counts_failure_once(self):
        bot,order=self.missed_cup()
        alt=bot._card_click(order.target_matches[1].candidate)
        bot.analyzer.analyze.return_value=order
        failed=scene('failed','failure_note','obtained','exit','retry')
        self.b.grab.side_effect=lambda:failed if bot.analyzer.pending_selection.call_count>=8 else canvas()
        self.assertEqual(self.task.finish_session()[0],'failed')
        self.assertEqual(self.clicks(),[alt,alt,alt])
        self.b.press.assert_not_called()
        self.assertEqual((self.task.done,self.task.failures,self.task.spent),(1,1,0))

    def test_timer_expires_during_material_check(self):
        from affairs import CafeAnalyzer
        bot=CafeBot.__new__(CafeBot)
        bot.retry_cursor=True
        bot.config=self.cfg
        bot.screen=bot.input=self.b
        bot.analyzer=CafeAnalyzer.__new__(CafeAnalyzer)
        bot.analyzer.config=self.cfg
        bot.analyzer._detect_step=Mock(return_value=(None,{}))
        bot._wait_for_target_markers=Mock(return_value=False)
        order=self.selection(self.cfg.steps[0],(0,),())
        bot._run_session=lambda:bot._confirm_selection(order,order.target_matches)
        end=scene('failed','failure_note','obtained','exit','retry')
        self.b.grab.side_effect=[cv2.cvtColor(end,cv2.COLOR_GRAY2BGR),end,end]
        self.task.bot=bot
        self.assertEqual(self.task.finish_session()[0],'failed')
        self.assertEqual((self.task.done,self.task.failures,self.task.spent),(1,1,0))
        self.b.click.assert_not_called()
        self.b.press.assert_not_called()
