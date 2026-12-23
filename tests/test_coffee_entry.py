"""Replay coffee navigation, interaction and no-claim boundaries without desktop input."""
import unittest
from unittest.mock import Mock,call,patch

import cv2
from affairs import Affairs,T,counter_ahead,screen_name,core
from simple_combat import T as SIMPLE
from tests.test_vine_entry import canvas,world_frame,paste
from vine_entry import UI
from vision import ANCHORS


def scene(*keys,world=False):
    g=world_frame() if world else canvas()
    for k in keys:
        paste(g,T[k],*T['xy_'+k])
    return g


def approach():
    return scene('cup_sign','sign',world=True)


def counter():
    g=scene('counter','cup_sign','sign',world=True)
    paste(g,cv2.resize(ANCHORS['f'],(19,19),interpolation=cv2.INTER_AREA),621,366)
    return g


class CoffeeEntry(unittest.TestCase):
    def setUp(self):
        self.b=Mock()
        self.b.stop.wait.return_value=False
        self.b.config.baseline=(1280,720)
        self.b.config.entry.click=(1112,621)
        self.b.config.wait_for_first_step_seconds=60
        self.bot=Mock()
        self.bot.analyzer.analyze.return_value.step=None
        self.bot.analyzer.detect_entry.return_value.is_menu=False
        self.task=Affairs(self.b,self.bot,Mock(),None,None)

    def feed(self,*frames):
        self.b.grab.side_effect=[g for g in frames for _ in range(2)]

    def route(self,*frames):
        def current():
            return frames[self.b.interact.call_count+self.b.click.call_count]
        self.b.grab.side_effect=current

    def test_expanded_world_at_vine_table_enters_coffee_by_menu(self):
        from daily_vision import T as hud, _KEYCAPS
        from tests.test_vine_entry import TABLE_TEXT,TABLE_ICON
        g=canvas()
        paste(g,hud['mini_h'],*hud['xy_mini_h'])
        paste(g,_KEYCAPS['mini_tab'],*_KEYCAPS['xy_mini_tab'])
        for key,x in [('esc',1225),('f1',889)]:
            h,w=SIMPLE[key].shape
            paste(g,SIMPLE[key],x-w//2,69-h//2)
        paste(g,cv2.resize(ANCHORS['f'],(19,19),interpolation=cv2.INTER_AREA),621,366)
        paste(g,TABLE_TEXT,706,367)
        paste(g,TABLE_ICON,675,367)
        self.feed(g)
        self.b.interact.side_effect=core.BotError('menu authorized')
        with self.assertRaisesRegex(core.BotError,'menu authorized'):
            self.task.enter()
        self.b.interact.assert_called_once_with('menu')
        self.b.click.assert_not_called()

    def test_daily_hub_requires_home_and_recognized_destination(self):
        import daily,daily_vision as dv
        city=canvas()
        paste(city,UI['affairs'],609,259)
        paste(city,UI['city_title'],68,30)
        for frame,expected in [(city,'city_activity'),(scene('heading','card'),'city_affairs')]:
            self.assertFalse(daily.coffee_hub(cv2.cvtColor(frame,cv2.COLOR_GRAY2BGR),None))
            paste(frame,dv.T['home'],*dv.T['xy_home'])
            img=cv2.cvtColor(frame,cv2.COLOR_GRAY2BGR)
            self.assertEqual(daily.start_stage(img,None,dv.Plan()),expected)

    def test_daily_only_skips_when_city_is_still_verified(self):
        from affairs import Plan,CafePageTimeout,CafeHubBlocked
        self.task.plan=Plan('peak',1,10,daily_activity=True)
        self.task.entry_point=(641,268)
        self.task.wait=Mock(side_effect=[('city',None),CafePageTimeout('万能事务')])
        self.task.entry_target=Mock(return_value=self.task.entry_point)
        with self.assertRaises(CafeHubBlocked):self.task.enter()
        self.assertEqual(self.b.click.call_count,2)
        self.assertFalse(self.task.spent)

    def test_unknown_start_closes_only_then_rechecks_coffee_route(self):
        from tests.test_return_navigation import screen
        menu=canvas()
        for k,x,y in (('menu',238,202),('gear',1039,217)):
            h,w=SIMPLE[k].shape
            paste(menu,SIMPLE[k],x-w//2,y-h//2)
        paste(menu,UI['city_icon'],205,362)
        paste(menu,UI['city_menu'],271,389)
        # The menu itself is recognized but its destination changes. No
        # progress is inferred from the success of the close click.
        self.route(screen('close'),menu,scene('cafe','peak','peak_start'))
        with patch('vine_entry.activate_entry',side_effect=core.BotError('stop after recheck')) as activate:
            with self.assertRaisesRegex(core.BotError,'stop after recheck'):self.task.enter()
        self.assertEqual(activate.call_args.args[0],'城中动向')
        self.assertEqual(self.b.click.call_args.args,((1233,45),))
        self.assertFalse(self.b.click.call_args.kwargs['entry_check']())
        self.b.interact.assert_not_called()

    def test_full_route_with_one_short_step(self):
        menu=canvas()
        for k,x,y in (('menu',238,202),('gear',1039,217)):
            h,w=SIMPLE[k].shape
            paste(menu,SIMPLE[k],x-w//2,y-h//2)
        paste(menu,UI['city_icon'],205,362)
        paste(menu,UI['city_menu'],271,389)
        city=canvas()
        paste(city,UI['affairs'],609,259)
        paste(city,UI['city_title'],68,30)
        self.route(world_frame(),menu,city,scene('heading','card'),scene('map','travel'),
                   approach(),counter(),scene('cafe','peak','peak_start'))
        self.assertIn('未领取',self.task.run())
        self.assertEqual(self.b.interact.call_args_list,[call('menu'),call('near'),call()])
        self.assertEqual(self.b.click.call_count,4)
        self.assertEqual(self.b.click.call_args_list[-2:],[call((123,522)),call((1078,658))])
        self.bot._enter_from_menu.assert_called_once()
        self.bot._run_session.assert_called_once()
        self.assertEqual(self.task.spent,0)

    def test_coffee_click_uses_verified_text_location_after_animation(self):
        shifted=scene('heading')
        shifted[480:497,99:147:2]=239
        reader=self.task.v=Mock()
        reader.words.side_effect=[[('咖啡工坊',115,487)]]+[[('咖啡工坊',122,488)]]*3
        ready=scene('cafe','peak','peak_start')
        self.route(shifted,ready)
        self.task.enter()
        self.b.click.assert_called_once_with((122,488))

    def test_folded_hud_after_hotel_requires_three_shortcuts(self):
        blank=canvas()
        self.b.grab.side_effect=[blank]*6
        with patch('vine_entry.world',return_value=False),patch('affairs.active',return_value=False), \
             patch('daily_vision.world_key',side_effect=[True,True,False]*2+[True]*6):
            self.assertEqual(self.task.wait({'world'},2,'未识别折叠快捷栏')[0],'world')
        self.assertEqual(self.b.grab.call_count,4)
        self.b.interact.assert_not_called()

    def test_sign_and_cup_require_each_other_and_world_hud(self):
        self.assertTrue(counter_ahead(approach()))
        for g in (scene('sign',world=True),scene('cup_sign',world=True),
                  scene('sign','cup_sign'),world_frame()):
            self.assertFalse(counter_ahead(g))
        self.assertEqual(screen_name(counter()),'counter')

    def test_small_keycap_is_ready_even_when_hat_hides_the_floating_title(self):
        for size in (16,17,18,19,20):
            g=scene('counter',world=True)
            key=cv2.resize(ANCHORS['f'],(size,size),interpolation=cv2.INTER_AREA)
            paste(g,key,630-size//2,376-size//2)
            self.assertEqual(screen_name(g),'counter')
            self.assertFalse(counter_ahead(g))
            if size==17:small=g
            with patch('affairs.active',return_value=True):
                self.assertFalse(screen_name(g))
        self.route(approach(),small,scene('cafe','daily','start'))
        self.task.enter()
        self.assertEqual(self.b.interact.call_args_list,[call('near'),call()])
        self.b.click.assert_not_called()

    def test_wait_for_keycap_without_walking_or_opening_menu(self):
        name_only=scene('counter','sign','cup_sign',world=True)
        self.assertFalse(screen_name(name_only))
        self.assertFalse(counter_ahead(name_only))
        self.b.grab.side_effect=[name_only]*3+[counter()]*3+[scene('cafe','daily','start')]*3
        self.task.enter()
        self.b.interact.assert_called_once_with()
        self.b.click.assert_not_called()

    def test_partial_sign_needs_matching_cup_and_never_authorizes_f(self):
        g=world_frame()
        def large(k):return cv2.resize(T[k],None,fx=1.45,fy=1.45)
        t=large('sign')
        paste(g,t[:,t.shape[1]//2:],498,209)
        self.assertFalse(counter_ahead(g))
        paste(g,large('cup_sign'),472,147)
        self.assertTrue(counter_ahead(g))
        self.assertFalse(screen_name(g))
        g[140:200,465:530]=45
        paste(g,large('cup_sign'),555,147)
        self.assertFalse(counter_ahead(g))

    def test_no_extra_step_at_counter(self):
        self.route(counter(),scene('cafe','daily','start'))
        self.task.run()
        self.b.interact.assert_called_once_with()
        self.b.click.assert_not_called()

    def test_slow_character_walks_until_counter_and_stops(self):
        steps=[]
        for i in range(7):
            g=world_frame()
            paste(g,T['sign'],518,270-9*i)
            paste(g,T['cup_sign'],543,227-9*i)
            steps.append(g)
        self.route(*steps,counter(),scene('cafe','daily','start'))
        self.task.enter()
        self.assertEqual(self.b.interact.call_args_list,[call('near')]*7+[call()])
        self.b.click.assert_not_called()

    def test_other_prompt_prevents_step_and_f(self):
        from tests.test_vine_entry import table_prompt
        g=table_prompt()
        for k in ('sign','cup_sign'):
            paste(g,T[k],*T['xy_'+k])
        self.assertFalse(counter_ahead(g))
        self.assertFalse(screen_name(g))

    def test_coffee_click_missed_then_changes_page(self):
        card=scene('heading','card')
        self.route(card,card,scene('cafe','daily','start'))
        self.task.enter()
        self.assertEqual(self.b.click.call_args_list,[call((123,522))]*2)
        self.b.interact.assert_not_called()

    def test_menu_label_jitter_retries_inside_tile_with_live_guard(self):
        from affairs import Plan
        self.task.plan=Plan('daily',1,0,retry_cursor=True)
        self.task.entry_point=(300,400)
        self.task.wait=Mock(side_effect=[('game_menu',None),core.BotError('next page')])
        self.task.entry_target=Mock(side_effect=[(300,400),(300,399),(300,400),(300,399),
                                                  (300,399),None])
        with self.assertRaisesRegex(core.BotError,'next page'):
            self.task.enter()
        first,retry=self.b.click.call_args_list
        self.assertEqual(first.args,((300,400),))
        self.assertIn('entry_check',first.kwargs)
        self.assertNotIn('retry_check',first.kwargs)
        self.assertEqual(retry.args,((262,383),))
        guard=retry.kwargs['retry_check']
        self.assertTrue(guard())
        self.assertFalse(guard())
        self.b.interact.assert_not_called()

    def test_no_cursor_sync_on_daily_or_when_disabled(self):
        from affairs import Plan
        for plan in (Plan('daily',1,0),Plan('peak',1,10,daily_activity=True)):
            self.task.plan=plan
            self.task.click_entry('game_menu','城中动向',(300,400),retry=True)
            self.assertEqual(self.b.click.call_args.args,((262,383),))
            self.assertNotIn('retry_check',self.b.click.call_args.kwargs)
            self.assertIn('entry_check',self.b.click.call_args.kwargs)

    def test_f8_during_pre_click_delay(self):
        self.route(scene('heading','card'))
        self.b.stop.wait.side_effect=lambda seconds:seconds>=.5
        with self.assertRaises(core.AbortRequested):
            self.task.enter()
        self.b.click.assert_not_called()

    def test_steps_capped(self):
        self.feed(*([approach()]*5))
        with self.assertRaisesRegex(core.BotError,'已停止前进'):
            self.task.run()
        self.assertEqual(self.b.interact.call_args_list,[call('near')]*4)
        self.bot._run_session.assert_not_called()

    def test_lost_marker_does_not_reopen_menu_or_send_f(self):
        self.feed(approach(),world_frame())
        with patch('affairs.time.monotonic',side_effect=[0,0,1,2,3,4,5,9]):
            with self.assertRaisesRegex(core.BotError,'未找到柜台标记'):
                self.task.run()
        self.b.interact.assert_called_once_with('near')

    def test_resume_order_and_never_touch_settlement(self):
        self.feed(canvas())
        self.bot.analyzer.analyze.return_value.step='step2'
        self.task.run()
        self.bot._enter_from_menu.assert_not_called()
        for end in (scene('complete','chest','claim'),scene('complete','exit','retry','obtained')):
            self.feed(end)
            self.task.run()
        self.bot._run_session.assert_called_once()
        self.b.interact.assert_not_called()
        self.b.click.assert_not_called()

    def prepare_start(self,restore=True,rounds=1):
        from affairs import Plan
        self.task.plan=Plan('daily',rounds,0,retry_cursor=restore)
        self.bot.analyzer.detect_entry.return_value.is_menu=True
        self.bot.analyzer.analyze.return_value.step='step1'
        return scene('cafe','daily','start','lesson')

    def test_missed_start_rechecks_stage_before_cursor_retry(self):
        menu=self.prepare_start(rounds=3)
        self.route(menu,menu,canvas())
        self.task.enter()
        first,retry=self.b.click.call_args_list
        self.assertEqual(first.args,retry.args)
        self.assertEqual(first.args,(self.b.config.entry.click,))
        self.assertNotIn('retry_check',first.kwargs)
        guard=retry.kwargs['retry_check']
        self.b.grab.side_effect=[menu,scene('cafe','daily','start'),scene('cafe','peak','peak_start'),
                                 scene('complete','claim','chest'),canvas(),menu]
        self.assertTrue(guard())
        for _ in range(4):self.assertFalse(guard())
        self.bot.analyzer.detect_entry.return_value.is_menu=False
        self.assertFalse(guard())

    def test_failed_start_does_not_announce_first_round_or_click_a_third_time(self):
        self.b.grab.return_value=self.prepare_start(restore=False,rounds=3)
        with patch('affairs.time.monotonic',side_effect=range(30)):
            with self.assertRaisesRegex(core.BotError,'仍停在营业菜单'):
                self.task.run()
        self.assertEqual(self.b.click.call_count,2)
        for sent in self.b.click.call_args_list:self.assertNotIn('retry_check',sent.kwargs)
        self.assertFalse(any('第 1/3 局' in c.args[0] for c in self.task.report.call_args_list))
        self.bot._run_session.assert_not_called()
        self.assertEqual((self.task.done,self.task.spent),(0,0))

    def test_loading_or_uncertain_start_never_replays(self):
        from screen import CaptureUnavailable,StaleFrame
        for changed in (canvas(),scene('cafe','daily','start'),scene('cafe','peak','peak_start'),
                        StaleFrame(),CaptureUnavailable()):
            with self.subTest(frame=type(changed)):
                menu=self.prepare_start()
                self.b.click.reset_mock()
                self.b.grab.side_effect=[menu]*4+[changed,menu,canvas(),StaleFrame(),canvas(),canvas()]
                self.task.enter()
                self.b.click.assert_called_once()
                self.assertNotIn('retry_check',self.b.click.call_args.kwargs)

    def test_interrupted_press_and_stop_do_not_retry_start(self):
        self.b.grab.return_value=self.prepare_start()
        self.b.click.return_value=False
        with patch('affairs.time.monotonic',side_effect=range(30)):
            with self.assertRaisesRegex(core.BotError,'仍停在营业菜单'):
                self.task.enter()
        self.b.click.assert_called_once()
        self.b.click.reset_mock()
        self.b.click.return_value=None
        self.b.stop.wait.side_effect=lambda s:s==.75
        with self.assertRaises(core.AbortRequested):
            self.task.enter()
        self.b.click.assert_called_once()
        self.bot._run_session.assert_not_called()

    def test_manual_paid_start_preserves_balance_guard(self):
        from affairs import Plan
        menu=self.prepare_start()
        self.task.plan=Plan('daily',1,20,retry_cursor=True)
        self.b.grab.return_value=menu
        with patch('affairs.balance',side_effect=[97,97,19]), \
                patch('affairs.time.monotonic',side_effect=range(30)):
            with self.assertRaisesRegex(core.BotError,'仍停在营业菜单'):
                self.task.run()
        self.b.click.assert_called_once()
        self.assertNotIn('retry_check',self.b.click.call_args.kwargs)
        self.assertEqual((self.task.done,self.task.spent),(0,0))

    def test_daily_roam_start_stays_single_press(self):
        from affairs import Plan
        self.task.plan=Plan('peak',1,10,daily_activity=True)
        self.bot.analyzer.detect_entry.return_value.is_menu=True
        self.route(scene('cafe','peak','peak_start'),canvas())
        self.bot.analyzer.analyze.return_value.step='step1'
        with patch('affairs.balance',return_value=10):
            self.assertEqual(self.task.enter(),'peak')
        self.b.click.assert_called_once()
        self.assertIn('entry_check',self.b.click.call_args.kwargs)

    def test_daily_roam_missed_start_verifies_then_retries_once(self):
        from affairs import Plan
        self.task.plan=Plan('peak',1,30,daily_activity=True,retry_cursor=True)
        self.bot.analyzer.detect_entry.return_value.is_menu=True
        menu=scene('cafe','peak','peak_start')
        self.route(menu,menu,canvas())
        self.bot.analyzer.analyze.return_value.step='step1'
        with patch('affairs.balance',return_value=12):
            self.assertEqual(self.task.enter(),'peak')
        self.assertEqual(self.b.click.call_count,2)
        self.assertIn('retry_check',self.b.click.call_args.kwargs)
        self.assertEqual((self.task.done,self.task.spent),(0,0))

    def test_failure_is_distinct_from_paid_receipt(self):
        labels=('failed','failure_note','obtained','exit','retry')
        self.assertEqual(screen_name(scene(*labels)),'failed')
        for missing in labels:
            with self.subTest(missing=missing):
                self.assertNotEqual(screen_name(scene(*(k for k in labels if k!=missing))),'failed')
        self.assertNotEqual(screen_name(scene(*labels,'claim')),'failed')
        self.assertEqual(screen_name(scene('complete','exit','retry','obtained')),'receipt')
        self.assertEqual(screen_name(scene('complete','chest','claim')),'claim')

    def test_old_failure_exits_left_and_opens_requested_peak_mode(self):
        from affairs import Plan
        menu=self.prepare_start()
        self.task.plan=Plan('peak',1,0,retry_cursor=True)
        failed=scene('failed','failure_note','obtained','exit','retry')
        peak=scene('cafe','peak','peak_start')
        self.route(failed,menu,peak,canvas())
        self.assertEqual(self.task.enter(),'peak')
        self.assertEqual([c.args[0] for c in self.b.click.call_args_list],
                         [(470,659),(278,82),self.b.config.entry.click])
        self.assertEqual((self.task.done,self.task.failures,self.task.spent),(0,0,0))
        self.bot.analyzer.clear_recorded_order_row.assert_called_once()

    def test_failed_exit_and_lesson_retry_only_while_source_is_visible(self):
        ready=self.prepare_start()
        failed=scene('failed','failure_note','obtained','exit','retry')
        other=scene('cafe','daily','last_row','start')
        self.route(failed,failed,scene('cafe','peak','peak_start'),other,other,ready,canvas())
        self.task.enter()
        clicks=self.b.click.call_args_list
        self.assertEqual([c.args[0] for c in clicks],
                         [(470,659)]*2+[(118,82)]+[(131,592)]*2+[self.b.config.entry.click])
        self.assertNotIn('retry_check',clicks[0].kwargs)
        self.b.grab.side_effect=[failed,scene('complete','obtained','exit','retry'),other,ready]
        for retry in (clicks[1],clicks[4]):
            self.assertTrue(retry.kwargs['retry_check']())
            self.assertFalse(retry.kwargs['retry_check']())

    def test_changed_failure_page_and_stop_prevent_exit(self):
        ready=self.prepare_start()
        failed=scene('failed','failure_note','obtained','exit','retry')
        self.b.grab.side_effect=[failed]*2+[ready]*5
        with self.assertRaisesRegex(core.BotError,'入口已变化'):
            self.task.enter()
        self.b.grab.side_effect=[failed]*2
        self.b.stop.wait.side_effect=lambda delay:delay>=.5
        with self.assertRaises(core.AbortRequested):
            self.task.enter()
        self.b.click.assert_not_called()

    def test_in_session_failures_use_round_limit_without_claim_or_retry_button(self):
        from affairs import Plan
        for budget in (0,20):
            with self.subTest(budget=budget):
                ready=scene('cafe','daily','start','lesson')
                failed=scene('failed','failure_note','obtained','exit','retry')
                task=Affairs(self.b,self.bot,Mock(),Plan('daily',2,budget),None)
                task.collect=Mock(side_effect=AssertionError('failed order was charged'))
                self.b.click.reset_mock()
                self.bot._run_session.reset_mock()
                self.bot.analyzer.detect_entry.return_value.is_menu=True
                self.bot.analyzer.analyze.return_value.step='step1'
                def frame():
                    n=self.bot._run_session.call_count
                    clicks=self.b.click.call_count
                    if clicks==1:return ready
                    if n==0 or (n==1 and clicks==2):return canvas()
                    return failed
                self.b.grab.side_effect=frame
                with patch('affairs.balance',return_value=98):
                    summary=task.run()
                self.assertIn('营业失败 2 局',summary)
                self.assertEqual((task.done,task.failures,task.spent,task.coins),(2,2,0,0))
                self.assertEqual(self.bot._run_session.call_count,2)
                self.assertEqual([c.args[0] for c in self.b.click.call_args_list],
                                 [(470,659),self.b.config.entry.click])
                task.collect.assert_not_called()

    def test_paid_resume_checks_menu_balance_before_start(self):
        from affairs import Plan
        ready=self.prepare_start()
        self.task.plan=Plan('daily',1,20,retry_cursor=True)
        self.route(scene('failed','failure_note','obtained','exit','retry'),ready)
        with patch('affairs.balance',return_value=19):
            with self.assertRaisesRegex(core.BotError,'未开局'):
                self.task.run()
        self.assertEqual(self.b.click.call_count,1)
        self.assertEqual(self.b.click.call_args.args,((470,659),))
        self.bot._run_session.assert_not_called()

    def test_daily_roam_and_unconfigured_session_keep_failure_page(self):
        from affairs import Plan
        for plan in (None,Plan('peak',1,10,daily_activity=True)):
            self.task.plan=plan
            self.feed(scene('failed','failure_note','obtained','exit','retry'))
            with self.assertRaisesRegex(core.BotError,'营业失败'):
                self.task.run()
        self.b.click.assert_not_called()
        self.bot._run_session.assert_not_called()

    def test_three_unpaid_rounds_with_missed_start_and_return_to_menu(self):
        menu=self.prepare_start(rounds=3)
        end=scene('complete','chest','claim')
        paste(end,T['retry'],582,645)
        order=canvas()
        # Missed opening click, back to the menu once, then direct replay.
        self.b.grab.side_effect=([menu]*6+[order]*2+[end]*3+
                                 [menu]*4+[order]*3+[end]*3+[order]*3+[end]*2)
        with patch('affairs.balance',side_effect=AssertionError('unpaid balance check')):
            self.task.run()
        first,retry,replay,start,again=self.b.click.call_args_list
        self.assertEqual(first.args,retry.args)
        self.assertEqual(first.args,start.args)
        self.assertIn('retry_check',retry.kwargs)
        for c in (first,start):self.assertNotIn('retry_check',c.kwargs)
        for c in (replay,again):
            self.assertEqual(c.args,((640,659),))
            self.assertIn('entry_check',c.kwargs)
            self.assertNotIn('retry_check',c.kwargs)
        self.assertEqual((self.task.done,self.task.spent),(3,0))
        self.assertEqual(self.bot._run_session.call_count,3)
        notes=[c.args[0] for c in self.task.report.call_args_list]
        self.assertLess(notes.index('入口复核 · 已进入咖啡制作'),notes.index('第 1/3 局 · 不领取奖励'))

    def test_two_unpaid_rounds(self):
        from affairs import Plan
        self.task.plan=Plan('daily',2,0)
        self.bot.analyzer.detect_entry.return_value.is_menu=True
        self.bot.analyzer.analyze.return_value.step='step1'
        end=scene('complete','chest','claim')
        paste(end,T['retry'],582,645)
        menu=scene('cafe','daily','start','lesson')
        self.b.grab.side_effect=[menu]*3+[canvas()]*3+[end]*3+[canvas()]*3+[end]*2
        with patch('affairs.balance',side_effect=AssertionError('unpaid run checked balance')):
            self.task.run()
        self.assertEqual((self.task.done,self.task.spent),(2,0))
        self.assertEqual(self.bot._run_session.call_count,2)
        start,replay=self.b.click.call_args_list
        self.assertEqual(start.args,(self.b.config.entry.click,))
        self.assertNotIn('retry_check',start.kwargs)
        self.assertEqual(replay.args,((640,659),))
        self.assertIn('entry_check',replay.kwargs)
        self.assertNotIn('retry_check',replay.kwargs)
        self.bot.analyzer.clear_recorded_order_row.assert_called_once()
        with self.assertRaises(core.BotError):
            self.task.collect()

    def test_unpaid_switches_mode_and_preserves_last_reward(self):
        from affairs import Plan
        self.task.plan=Plan('peak',1,0)
        self.bot.analyzer.detect_entry.return_value.is_menu=True
        self.bot.analyzer.analyze.return_value.step='step1'
        self.b.grab.side_effect=([scene('cafe','daily','start')]*3+
                                 [scene('cafe','peak','peak_start')]*4+[canvas()]*3+
                                 [scene('complete','chest','claim')]*2)
        self.task.run()
        tab,start=self.b.click.call_args_list
        self.assertEqual(tab.args,((278,82),))
        self.assertNotIn('retry_check',tab.kwargs)
        self.assertEqual(start.args,(self.b.config.entry.click,))
        self.assertNotIn('retry_check',start.kwargs)
        self.bot._run_session.assert_called_once()

    def test_never_retry_unrelated_or_unverified_settlement(self):
        from affairs import Plan
        self.task.plan=Plan('daily',2,0)
        end=scene('complete','chest','claim')
        self.feed(end)
        self.task.run()
        self.bot._run_session.assert_not_called()
        with self.assertRaisesRegex(core.BotError,'重新挑战'):
            self.task.replay(end)
        self.b.click.assert_not_called()

    def test_settlement_diagnostics_keeps_last_frame_after_stop(self):
        frame=scene('complete','claim','chest')
        self.task.last_frame=frame
        self.task.v=Mock()
        self.task.v.words.return_value=[('营业完成',600,300)]
        self.b.grab.side_effect=core.AbortRequested('事务已停止')
        with patch('affairs.core.log.error') as error:
            self.task.settlement_diagnostics()
        messages=[' '.join(map(str,call.args)) for call in error.call_args_list]
        self.assertTrue(any('改用最后一张已读画面' in message for message in messages))
        self.assertTrue(any('画面分类=' in message for message in messages))
