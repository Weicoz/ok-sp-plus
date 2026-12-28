"""Budget and daily route tests. No game input."""
import unittest
from unittest.mock import Mock, call, patch
from pathlib import Path
import daily_vision as dv
from daily import Daily, Ledger, Route, RewardApproach, start_stage
from daily_vision import Plan, Bill, GROUPS, ALL_NAMES, budget_limit


class DailyTakeover(unittest.TestCase):
    def test_defense_grace_does_not_extend_stale_basic_attacks(self):
        from tests.test_defense import hud
        for move,age,expected in [('guard',.18,True),('dodge',.18,True),
                                  ('guard',.21,False),('dodge',.21,False),('',.18,False)]:
            with self.subTest(move=move,age=age):
                r=Mock(plan=Plan(background=True,auto_combat=True),h=1,stamp=1,epoch=0,job=None)
                r.frame.side_effect=[hud(move,move),RuntimeError('end of clip')]
                with (patch('daily.clock',return_value=1+age),patch('daily.w.GetForegroundWindow',return_value=2),
                      patch('daily.background_input',return_value=True) as sent):
                    with self.assertRaisesRegex(RuntimeError,'end of clip'):
                        Route.battle(r)
                self.assertEqual(sent.called,expected)
                if expected:self.assertEqual(sent.call_args.args[1],move)
                self.assertEqual(r.attack.update.called,expected)

    def test_background_fight_uses_first_fresh_cue_and_retries_only_unpressed(self):
        from tests.test_defense import hud
        for pressed in (False,True):
            r=Mock(plan=Plan(background=True,auto_combat=True),h=1,stamp=1,epoch=0,job=None)
            frame=hud('dodge','dodge')
            r.frame.side_effect=[frame,frame,frame,RuntimeError('end of clip')]
            def back(h,move,seen,cfg,allowed,shape):
                cfg['attempt'].pressed=pressed
                return False
            with (patch('daily.clock',return_value=1),patch('daily.w.GetForegroundWindow',return_value=2),
                  patch('daily.background_input',side_effect=back) as sent,patch('daily.perform') as front):
                with self.assertRaisesRegex(RuntimeError,'end of clip'):
                    Route.battle(r)
            self.assertEqual(r.attack.update.call_count,3)
            self.assertTrue(all(c.args[1] for c in r.attack.update.call_args_list))
            self.assertEqual(sent.call_count,1 if pressed else 3)
            self.assertTrue(all(c.args[1]=='dodge' for c in sent.call_args_list))
            front.assert_not_called()

    def setUp(self):
        self.session=patch('daily.verified_this_run',return_value=False)
        self.session.start()
        self.addCleanup(self.session.stop)
        self.remember=patch('daily.remember_verified')
        self.remember.start()
        self.addCleanup(self.remember.stop)

    def route(self,**options):
        r=Route.__new__(Route)
        r.plan=Plan(**options)
        r.book=Ledger(r.plan)
        r.free=0
        r.reader=None
        for name in ('note','page','home','send','click','stable','attack','cam','battle',
                     'select','setup','enter','estate','gifts','battle_pass','stages'):
            setattr(r,name,Mock())
        r.select.return_value=False
        return r

    def test_recognized_pages_respect_enabled_tasks(self):
        with patch('daily.dv.navigation') as nav:
            for stage in ('plan','pass_tasks','pass_track','got','pass_up','events','settings','combat'):
                nav.return_value=stage
                self.assertEqual(start_stage(None,None,Plan()),stage)
            for stage in ('claim','detail','estate_report','estate_team'):
                nav.return_value=stage
                self.assertEqual(start_stage(None,None,Plan()),'')
                self.assertEqual(start_stage(None,None,Plan(budget=60,estate=True)),stage)

    def test_f2_direct_takeover_respects_budget_switch(self):
        for stage in ('roam','training','todo'):
            r=self.route(budget=210,estate=True)
            r.page.return_value=stage
            order=Mock()
            order.attach_mock(r.select,'select')
            order.attach_mock(r.estate,'estate')
            r.execute()
            r.home.assert_not_called()
            r.setup.assert_not_called()
            self.assertEqual([c[0] for c in order.method_calls],['select','estate'])
        r=self.route(budget=0)
        r.page.return_value='roam'
        r.execute()
        r.select.assert_not_called()
        r.gifts.assert_called_once()

    def test_weekly_trial_requires_exact_no_reward_dialog_and_plan(self):
        reader=Mock()
        line='可获得奖励次数已满，通过无法获得奖励，是否确认进入？'
        rows=[('提示',639,276),(line,636,352),('取消',525,427),('确认',754,426)]
        for bad in (rows[:-1],rows+[('购买',640,380)],rows[:-1]+[('确认',525,426)],
                    [rows[0],('是否购买精力？',636,352),*rows[2:]]):
            reader.words.return_value=bad
            self.assertIsNone(dv.weekly_no_reward(reader,None))
        reader.words.return_value=rows
        self.assertEqual(dv.weekly_no_reward(reader,None),(754,427))
        with patch('daily.dv.navigation',return_value=''),patch('daily.dv.weekly_complete',return_value=False), \
             patch('daily.active',return_value=False),patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.weekly_start',return_value=None),patch('daily.service_screen',return_value=''), \
             patch('daily.dv.gray'),patch('daily.dv.has',return_value=False):
            for name in GROUPS['重案回顾']:
                self.assertEqual(start_stage(None,reader,Plan(group='重案回顾',name=name,budget=60)),'party')
            self.assertEqual(start_stage(None,reader,Plan(budget=60)),'')
            self.assertEqual(start_stage(None,reader,Plan(group='重案回顾',name=name,budget=0)),'')

    def test_weekly_trial_does_not_repeat_or_charge(self):
        r=self.route(group='重案回顾',name='告别与焚毁',budget=180,rewards=False)
        r.wait=Mock()
        r.page.side_effect=['party','world','world']
        r.stable.side_effect=[(754,427),(1143,659),(127,657),(754,426),'world']
        with patch('daily.dv.bill') as bill:
            self.assertIn('本场无奖励',r.execute())
            bill.assert_not_called()
        self.assertEqual([c.args for c in r.click.call_args_list],[(754,427),(1143,659),(127,657),(754,426)])
        self.assertTrue(all(callable(c.kwargs.get('nav_check')) for c in r.click.call_args_list[-2:]))
        r.battle.assert_called_once()
        r.send.assert_called_once_with('menu',delay=1.2)
        r.select.assert_not_called()
        self.assertEqual((r.book.pending,r.book.confirmed,r.book.left),(0,0,0))

    def test_weekly_trial_retry_stops_if_dialog_persists(self):
        r=self.route(group='重案回顾',name='永恒与瞬息',budget=60)
        r.wait=Mock()
        r.stable.return_value=(754,427)
        with self.assertRaisesRegex(RuntimeError,'已停止重复确认'):r.weekly_party()
        self.assertEqual(r.click.call_args_list,[call(754,427)]*2)

    def test_weekly_trial_exit_requires_verified_text(self):
        v=Mock()
        menu=[('继续',112,597),('退出战斗',127,657)]
        v.words.side_effect=[menu,[('暂停中',117,63)]]
        self.assertEqual(dv.weekly_exit(v,None),(127,657))
        dialog=[('战斗暂停中',639,276),('将退出当前历练，是否确认？',636,352),
                ('返回战斗',525,427),('退出战斗',753,426)]
        v.words.side_effect=[[],dialog]
        self.assertEqual(dv.weekly_exit(v,None),(754,426))
        v.words.side_effect=[[],[dialog[0],('消耗60精力，是否确认？',636,352),*dialog[2:]]]
        self.assertIsNone(dv.weekly_exit(v,None))

    def test_weekly_trial_never_searches_or_interacts_after_completion(self):
        r=self.route(group='重案回顾',name='永恒与瞬息',budget=60)
        r.book.weekly_trial=True
        r.epoch=0
        r.h=1
        r.frame=Mock()
        r.wait=Mock()
        with patch('daily.w.GetForegroundWindow',return_value=1),patch('daily.Guard') as guard, \
             patch('daily.dv.weekly_complete',return_value=True),patch('daily.RewardApproach.step') as search:
            guard.return_value.observe.return_value=None
            Route.battle(r)
            Route.battle(r,resume='battle')
        self.assertEqual(r.stable.call_count,2)
        search.assert_not_called()
        r.send.assert_not_called()

    def test_dim_weekly_return_requires_correct_name_empty_quota_and_start(self):
        name='永恒与瞬息'
        v=Mock()
        quota=[('本周可收取奖励次数：0/3',90,83)]
        start=[('进入历练',1111,659)]
        with patch('daily.dv.detail_title',return_value=(name,3)):
            self.assertFalse(dv.weekly_returned_to_detail(v,None,'告别与焚毁'))
            v.words.side_effect=[[('本周可收取奖励次数：1/3',90,83)],quota,[],quota,start]
            self.assertFalse(dv.weekly_returned_to_detail(v,None,name))
            self.assertFalse(dv.weekly_returned_to_detail(v,None,name))
            self.assertTrue(dv.weekly_returned_to_detail(v,None,name))

    def test_training_label_requires_inactive_f2_tab(self):
        import daily_vision as dv
        import numpy as np
        img=np.zeros((720,1280,3),np.uint8)
        reader=Mock()
        point=('历练',458,159)
        with patch('daily_vision.scene',return_value='roam') as scene:
            for rows in ([],[point,point],[('领取',458,159)],[('历练',458,298)]):
                reader.words.return_value=rows
                self.assertIsNone(dv.training_tab(reader,img))
            reader.words.return_value=[point]
            self.assertEqual(dv.training_tab(reader,img),point[1:])
            scene.return_value='world'
            self.assertIsNone(dv.training_tab(reader,img))
            scene.return_value='training'
            self.assertEqual(dv.training_tab(reader,img),())
            scene.return_value='todo'
            x,y=dv.T['xy_training']
            h,w=dv.T['training'].shape
            img[y:y+h,x:x+w]=dv.T['training'][:,:,None]
            self.assertIsNone(dv.training_tab(reader,img))

    def test_training_respects_background_and_retries_only_same_tab(self):
        pt=(458,159)
        for frames,expected in (([()],0),([pt,()],1),([pt,pt,()],2)):
            r=self.route(budget=210)
            r.h=1
            r.valid=Mock(return_value=True)
            r.stable.side_effect=frames
            r.page.return_value='roam'
            r.wait=Mock()
            with patch('daily.w.GetForegroundWindow',return_value=2),patch('daily.focus') as focus:
                r.todo('training')
                focus.assert_not_called()
            self.assertEqual(r.send.call_count,expected)
            for c in r.send.call_args_list:
                self.assertEqual(c.args[:2],('click',pt))
                self.assertNotIn('foreground',c.kwargs)
                with patch.object(dv,'training_tab',side_effect=[pt,(),None]):
                    check=c.kwargs['nav_check']
                    self.assertEqual(check(None),pt)
                    self.assertFalse(check(None))
                    self.assertIsNone(check(None))
        for frames in ([pt,(465,159)],[pt,pt,pt]):
            r.stable.side_effect=frames
            r.send.reset_mock()
            with patch('daily.w.GetForegroundWindow',return_value=1),self.assertRaises(RuntimeError):
                r.open_training()
            self.assertEqual(r.send.call_count,len(frames)-1)

    def test_daily_navigation_never_steals_focus(self):
        for action,point in [('turn_left',(240,180)),('turn_right',(840,180)),('click',(237,76)),
                             ('F',()),('walk',()),('near',()),('settings_next',()),('todo',())]:
            r=Mock(plan=Plan(budget=210,cursor_sync=False),h=1,stamp=0)
            with (self.subTest(action=action),patch('daily.w') as win,patch('daily.focus') as focus,
                  patch('daily.clock',return_value=0),patch('daily.perform') as fg,
                  patch('daily.background_input') as bg):
                win.GetForegroundWindow.return_value=2
                Route.send(r,action,point)
                self.assertTrue(bg.call_args.args[3]['background'])
                self.assertFalse(bg.call_args.args[3]['cursor_sync'])
                self.assertEqual(bg.call_args.args[2].point,tuple(2*n for n in point))
                r.plan=Plan(background=False)
                with self.assertRaises(RuntimeError):Route.send(r,action,point)
                bg.assert_called_once()
                fg.assert_not_called()
                focus.assert_not_called()
                win.SwitchToThisWindow.assert_not_called()
                win.GetForegroundWindow.return_value=1
                Route.send(r,action,point)
                fg.assert_called_once()

    def test_background_observation_cannot_become_a_foreground_click(self):
        r=Route.__new__(Route)
        r.h,r.plan,r.stamp,r.last_background=1,Plan(budget=30),1.,True
        with patch('daily.w') as win,patch('daily.background_input') as bg,patch('daily.perform') as fg:
            win.GetForegroundWindow.return_value=1
            with self.assertRaisesRegex(RuntimeError,'识别后前后台切换'):
                r.send('click',(556,558))
            fg.assert_not_called()
            bg.assert_not_called()
            win.SetForegroundWindow.assert_not_called()

    def test_daily_click_traces_coverage_focus_and_explicit_sync_without_handles(self):
        from viewport import Viewport
        for sync in (True,False):
            r=Route.__new__(Route)
            r.h,r.plan,r.stamp,r.last_background=12345,Plan(budget=30,cursor_sync=sync),1.,True
            r.cam=Mock(method='WGC')
            r.run_identity=(12345,999,200.)
            r.shape=Viewport(1080,1920)
            r.wait=Mock()
            with self.subTest(sync=sync),patch('daily.w') as win,patch('daily.trace_ui') as trace, \
                 patch('daily.read_only',return_value=False),patch('daily.perform') as physical, \
                 patch('daily.background_input',return_value=True) as bg,patch('daily.clock',return_value=1.1):
                win.GetForegroundWindow.side_effect=[43,43,12345]
                win.WindowFromPoint.return_value=43
                r.send('click',(556,558))
                self.assertIs(bg.call_args.args[3]['cursor_sync'],sync)
                label='wgc_bg_covered_'+('sync' if sync else 'direct')
                self.assertEqual(trace.call_args_list,[call('daily',label,'sent'),call('daily',label,'game_foreground')])
                physical.assert_not_called()
                win.SetForegroundWindow.assert_not_called()
                win.SetCursorPos.assert_not_called()

    def test_background_settings_only_choose_a_verified_matching_option(self):
        from contextlib import nullcontext
        from simple_combat import Setup
        from tests.test_defense import settings
        for result in ('opened','closed','changed','other_row'):
            r=self.route(budget=60)
            r.h=10
            r.epoch=1
            r.last_background=True
            setup=Setup()
            closed=settings(795,'off')
            opened=settings(795,'off',opened=True,selected='off')
            step=setup.propose(closed)
            r.wait=Mock()
            def frame():
                if result=='changed':r.epoch+=1
                if result=='closed':return closed
                if result=='other_row':return settings(795,'on')
                return opened
            r.frame=frame
            with (self.subTest(result=result),patch('daily.clock',side_effect=lambda:.11*r.wait.call_count),
                  patch('daily.background_dropdown',return_value=nullcontext((22,33)))):
                r._background_setting('历练',setup,step)
                expected=[(1087,319)]
                if result=='opened':expected.append((1087,377))
                self.assertEqual([c.args[1] for c in r.send.call_args_list],expected)
                self.assertTrue(all(c.kwargs['dropdown_owner']==(22,33) for c in r.send.call_args_list))
                self.assertLessEqual(r.wait.call_count,16)

    def test_setup_esc_returns_directly_or_through_menu(self):
        from tests.test_defense import settings,exit_frame
        for via_menu in (True,False):
            r=self.route(budget=60)
            r.stable.return_value=False
            frames=[settings(795,'on')]
            if via_menu:frames.append(exit_frame('menu'))
            frames.append(exit_frame('world'))
            r.frame=lambda:frames[0]
            r.send.side_effect=lambda *args:frames.pop(0)
            r.wait=Mock()
            with patch('daily.clock',side_effect=lambda:float(r.wait.call_count)):
                Route.setup(r)
            self.assertEqual([c.args for c in r.send.call_args_list],[('menu',(),0)]*(1+via_menu))
            r.page.assert_called_once_with('world')

    def test_assume_combat_skips_daily_setup_including_settings_takeover(self):
        for stage in ('world','settings','combat'):
            r=self.route(budget=60,assume_combat=True)
            r.page.side_effect=[stage,'world']
            r.execute()
            r.setup.assert_not_called()
            r.select.assert_called_once()
            if stage!='world':r.click.assert_called_once_with(1230,42)
            self.assertTrue(r.plan.auto_combat)

    def test_setup_resumes_in_place_only_when_required(self):
        for stage in ('settings','combat'):
            r=self.route(budget=60)
            r.page.return_value=stage
            r.execute()
            r.click.assert_not_called()
            r.home.assert_not_called()
            r.setup.assert_called_once()
            r.select.assert_called_once()
            r=self.route(budget=60,auto_combat=False)
            r.page.side_effect=[stage,'world']
            r.execute()
            r.click.assert_called_once_with(1230,42)
            r.setup.assert_not_called()

    def test_take_over_fight_then_select_configured_target(self):
        for stage in ('battle','loot','weekly_loot','claim'):
            r=self.route(budget=90,estate=True)
            r.page.side_effect=[stage,'world']
            r.stable.side_effect=[Bill(176,30,2,2),(30,2)]
            r.execute()
            self.assertEqual(r.book.confirmed,60)
            self.assertEqual(r.book.left,30)
            self.assertEqual([c.args for c in r.click.call_args_list],[(754,510),(470,660)])
            if stage=='claim':r.battle.assert_not_called()
            else:r.battle.assert_called_once_with(resume=stage)
            r.select.assert_called_once()
            r.estate.assert_called_once_with('world')

    def test_claim_mismatch_and_last_budget_unit(self):
        r=self.route(budget=30)
        r.stable.return_value=Bill(120,60,1,2)
        r.page.return_value='claim'
        with self.assertRaisesRegex(RuntimeError,'费用不符'):r.execute()
        r.click.assert_not_called()
        r=self.route(budget=30)
        r.page.side_effect=['claim','world']
        r.stable.side_effect=[Bill(180,30,2,2),Bill(180,30,1,2),(30,1)]
        r.execute()
        self.assertEqual(r.book.confirmed,30)
        r.select.assert_not_called()
        self.assertEqual(r.click.call_args_list[-1].args,(470,660))

    def test_old_receipt_is_not_a_new_payment(self):
        r=self.route(budget=60)
        r.page.side_effect=['result','world']
        r.stable.return_value=(30,2)
        r.execute()
        r.click.assert_called_once_with(470,660)
        self.assertEqual(r.book.confirmed,0)
        r.select.assert_called_once()

    def test_intermediate_pages_and_dispatch_are_not_repeated(self):
        r=self.route(estate=True,budget=60)
        r.page.side_effect=['got','estate_report']
        r.execute()
        r.click.assert_called_once_with(640,661)
        r.estate.assert_called_once_with('estate_report')
        r.select.assert_called_once()
        r=self.route()
        r.page.side_effect=['pass_up','pass_track']
        r.execute()
        r.click.assert_called_once_with(640,555)
        r.home.assert_called_once()
        r.gifts.assert_called_once()

    def test_verified_detail_repeats_two_double_claims_without_reselect(self):
        for pages,retries in (([None],1),([(60,2),None],1),([(60,2),(60,2),None],2)):
            with self.subTest(pages=pages):
                r=self.route(group='手法积累',name='凶手的执意',budget=120,rewards=False)
                r.page.side_effect=['detail','world']
                r.frame=Mock()
                r.wait=Mock()
                r.stable.side_effect=[(r.plan.name,2,30,221),Bill(221,30,2,2),(60,2),
                                      Bill(161,30,2,2),(60,2)]
                with patch('daily.dv.receipt',side_effect=pages):
                    r.execute()
                self.assertEqual((r.book.confirmed,r.book.remaining,r.book.pending),(120,101,0))
                self.assertEqual(r.battle.call_count,2)
                self.assertEqual(sum(c.args==(810,660) for c in r.click.call_args_list),retries)
                self.assertEqual(sum(c.args==(754,510) for c in r.click.call_args_list),2)
                r.select.assert_not_called()

    def test_failed_retry_button_keeps_debit_and_recovers_through_list(self):
        r=self.route(group='手法积累',name='凶手的执意',budget=120,rewards=False)
        r.frame=Mock()
        r.wait=Mock()
        r.stable.side_effect=[Bill(221,30,2,2),(60,2)]
        with patch('daily.dv.receipt',return_value=(60,2)),self.assertRaisesRegex(RuntimeError,'再来一次'):
            r.payout()
        self.assertEqual([c.args for c in r.click.call_args_list],[(754,510),(810,660),(810,660)])
        self.assertEqual((r.book.confirmed,r.book.left,r.book.pending),(60,60,0))
        r.page.side_effect=['result','world','world']
        r.select.return_value=True
        r.stable.side_effect=[(60,2),Bill(161,30,2,2),(60,2)]
        r.execute()
        self.assertEqual((r.book.confirmed,r.book.remaining),(120,101))
        self.assertEqual(sum(c.args==(754,510) for c in r.click.call_args_list),2)

    def test_delayed_background_click_refreshes_only_the_same_target(self):
        for fresh in ((302,401),(360,400),None):
            r=self.route(budget=120)
            r.h=1
            r.epoch=r.stamp=0
            r.shape=(720,1280)
            r.valid=Mock(return_value=True)
            r.wait=Mock()
            now=[.95]
            def frame():
                r.stamp=now[0]
                return 'fresh'
            r.frame=Mock(side_effect=frame)
            clicks=[]
            def dispatch(h,move,seen,cfg,*args):
                now[0]+=.18
                if not cfg['refresh']():return False
                clicks.append(seen.point)
                return True
            with patch('daily.w.GetForegroundWindow',return_value=2),patch('daily.clock',side_effect=lambda:now[0]), \
                 patch('daily.background_input',side_effect=dispatch):
                if fresh==(302,401):
                    Route.send(r,'click',(300,400),nav_check=lambda img:fresh)
                    self.assertEqual(clicks,[(600,800)])
                else:
                    with self.assertRaisesRegex(RuntimeError,'未能复核原目标'):
                        Route.send(r,'click',(300,400),nav_check=lambda img:fresh)
                    self.assertEqual(clicks,[])

    def test_training_navigation_rechecks_after_wait_and_never_replays_a_press(self):
        for target,pressed,success in (((302,401),False,True),((309,400),False,False),
                                       (None,False,False),((300,400),True,False)):
            r=self.route(budget=120)
            r.h=1
            r.epoch=r.stamp=0
            r.shape=(720,1280)
            r.valid=Mock(return_value=True)
            r.wait=Mock()
            now=[0.]
            def frame():
                r.stamp=now[0]
                return 'new'
            r.frame=Mock(side_effect=frame)
            def dispatch(h,move,seen,cfg,*args):
                self.assertTrue(cfg['mouse_guard'])
                if not now[0]:
                    now[0]=2.
                    cfg['attempt'].pressed=pressed
                    return False
                return cfg['refresh']()
            with patch('daily.w.GetForegroundWindow',return_value=2),patch('daily.clock',side_effect=lambda:now[0]), \
                    patch('daily.background_input',side_effect=dispatch) as bg:
                check=Mock(return_value=target)
                if success:Route.send(r,'click',(300,400),nav_check=check)
                else:
                    with self.assertRaises(RuntimeError):Route.send(r,'click',(300,400),nav_check=check)
                self.assertEqual(bg.call_count,2 if success else 1)
                self.assertEqual(check.call_count,0 if pressed else 1)

    def test_estate_overview_retries_only_a_confirmed_refusal_before_down(self):
        from actions import InputAttempt
        point=(1225,110)
        for event in ('refused','pressed','switched','cursor_wait_timeout','different_page','twice'):
            with self.subTest(event=event):
                r=self.route()
                r.h=1
                r.epoch=r.stamp=0
                r.shape=(720,1280)
                r.valid=Mock(return_value=True)
                r.wait=Mock()
                r.frame=Mock(return_value='city')
                attempt=InputAttempt()
                check=Mock(return_value=point)
                def dispatch(h,move,seen,cfg,*args):
                    self.assertIs(cfg['attempt'],attempt)
                    self.assertTrue(attempt.before_press())
                    if event=='different_page':check.return_value=None
                    if event in ('pressed','switched','cursor_wait_timeout'):setattr(attempt,event,True)
                    return event=='refused' and bg.call_count==2
                with (patch('daily.w.GetForegroundWindow',return_value=2),patch('daily.clock',return_value=.05),
                      patch('daily.background_input',side_effect=dispatch) as bg):
                    def send():
                        Route.send(r,'click',point,nav_check=check,nav_label='一键派遣 · 打开右侧协助总览',
                                   page_check=check,click_attempt=attempt)
                    if event=='refused':send()
                    else:
                        with self.assertRaises(RuntimeError):send()
                    self.assertEqual(bg.call_count,2 if event in ('refused','twice') else 1)

    def test_claim_never_retries_locally_and_reports_whether_down_was_sent(self):
        for event,reason in (('stale','画面过期'),('pressed','已按下'),('cursor_moved','鼠标已移动'),
                             ('cursor_wait_timeout','等待超时'),('switched','前后台切换'),('none','未按下')):
            r=self.route()
            r.h=1
            r.epoch=r.stamp=0
            r.shape=(720,1280)
            r.valid=Mock(return_value=True)
            r.wait=Mock()
            def refused(h,move,seen,cfg,*args):
                if event!='none':setattr(cfg['attempt'],event,True)
                return False
            with (self.subTest(event=event),patch('daily.w.GetForegroundWindow',return_value=2),
                  patch('daily.clock',return_value=1.2 if event=='stale' else .15),
                  patch('daily.background_input',side_effect=refused) as bg):
                with self.assertRaisesRegex(RuntimeError,reason+'.*输入前帧龄'):
                    Route.send(r,'click',(754,510))
                self.assertEqual(bg.call_count,0 if event=='stale' else 1)

    def test_pass_tab_recheck_rejects_a_different_page(self):
        r=self.route()
        r.page.side_effect=['pass_track','pass_tasks','pass_tasks']
        r.wait=Mock()
        Route.pass_page(r,'pass_tasks')
        self.assertEqual(r.click.call_count,1)
        check=r.click.call_args.kwargs['nav_check']
        with patch.object(dv,'navigation',side_effect=['pass_track','pass_tasks','world',None]):
            self.assertEqual(check(None),(593,43))
            for _ in range(3):self.assertIsNone(check(None))

    def test_resumed_detail_checks_name_before_entering(self):
        r=self.route(budget=60)
        r.page.side_effect=['detail','world']
        r.stable.return_value=('其他副本',2,30,120)
        r.execute()
        r.send.assert_called_once_with('menu')
        r.enter.assert_not_called()
        r.select.assert_called_once()


class BattlePass(unittest.TestCase):
    def test_weekly_cap_toast_or_full_counter_only(self):
        for toast,counter,expected in (
                ('已达本周经验上限','',True),
                ('','本周经验上限：12000/12000',True),
                ('','本周经验上限:9800/12000',False),
                ('','本周经验上限:0/0',False),
                ('本周经验上限','',False),
                ('','12000/12000',False)):
            with self.subTest(toast=toast,counter=counter):
                reader=Mock()
                reader.words.side_effect=[[(toast,644,105)],[(counter,1026,176)]]
                self.assertEqual(dv.pass_weekly_cap(None,reader),expected)

    def route(self):
        r=Route.__new__(Route)
        r.plan=Plan()
        r.book=Ledger(r.plan)
        r.free=0
        for name in ('note','menu','page','home','click','reader','attack','cam','gifts','stages'):
            setattr(r,name,Mock())
        r.stable=lambda read,*args:read(None)
        return r

    def test_cap_before_or_after_click_exits_and_continues(self):
        for before in (True,False):
            r=self.route()
            r.page.side_effect=['world','pass_tasks','pass_tasks','pass_tasks']
            with patch('daily.dv.scene',return_value='pass_tasks'), \
                 patch('daily.dv.pass_weekly_cap',side_effect=[True] if before else [False,True]), \
                 patch('daily.dv.red',return_value=True),patch('daily.dv.gray'), \
                 patch('daily.dv.locate',return_value=(936,659)):
                r.execute()
            self.assertEqual(r.click.call_args_list,[] if before else [call(936,659)])
            r.home.assert_called_once()
            r.stages.assert_called_once()
            self.assertEqual(r.free,0)

    def test_cap_on_takeover_does_not_reopen_pass(self):
        r=self.route()
        r.page.return_value='pass_tasks'
        with patch('daily.dv.scene',return_value='pass_tasks'),patch('daily.dv.pass_weekly_cap',return_value=True):
            r.execute()
        r.home.assert_called_once()
        r.menu.assert_not_called()
        r.stages.assert_called_once()

    def test_normal_claim_still_checks_track(self):
        r=self.route()
        r.page.side_effect=['pass_tasks']*3+['pass_track']*2
        with patch('daily.dv.pass_reward',side_effect=[(936,659),(),()]):
            r.battle_pass()
        self.assertEqual(r.free,1)
        r.click.assert_called_once_with(936,659)
        r.home.assert_called_once()
        self.assertFalse(r.book.pass_capped)


    def test_receipt_requires_complete_header_and_one_free_confirmation(self):
        def read(title,buttons,body=()):
            reader=Mock()
            reader.words.side_effect=[title,body,buttons]
            return dv.pass_reward_dialog(None,reader)
        header=[('获 得',617,156),('道具',663,155)]
        good=[('确认',751,651)]
        self.assertEqual(read(header,good),(751,651))
        self.assertEqual(read(header,[('解锁「真理的信标',524,650),('确定',751,651)]),(751,651))
        for other in [('解锁',524,650),('确认领取',524,650),('解锁「真理的信标',750,650)]:
            self.assertEqual(read(header,good+[other]),())
        for bad in ('购买后获得道具','选择后获得道具','获得道具并领取','自选道具','获得道具消耗50'):
            self.assertFalse(read([(bad,640,156)],good),bad)
        for bad in ('消 耗50','购买','确认购买','选 择','是否继续','兑换','取消','充值','支付'):
            self.assertFalse(read(header,good+[(bad,550,650)]),bad)
            self.assertFalse(read(header,good,[(bad,648,340)]),bad)
        for left,right in [('消','耗50'),('购','买'),('选','择'),('Pur','chase'),('Ex','change')]:
            # A different row can split a warning in OCR order and in x order.
            body=[(left,535,410),('奖励',545,318),(right,552,408)]
            self.assertEqual(read(header,good,body),())
        for buttons in ([],good*2,[('确认',480,641)],[('确定',751,590)]):
            self.assertFalse(read(header,buttons))
        self.assertFalse(read([('获得',610,136),('道具',670,166)],good))
        self.assertFalse(read(header,good,[('确认',800,646)]))
        reader=Mock()
        reader.words.side_effect=RuntimeError('unavailable')
        self.assertFalse(dv.pass_reward_dialog(None,reader))

    def test_receipt_distinguishes_reward_names_from_costs_in_both_languages(self):
        for title,button in (('获得道具','确认'),('Items Obtained','Confirm')):
            def read(body):
                reader=Mock()
                reader.words.side_effect=[[(title,640,156)],body,[(button,751,651)]]
                return dv.pass_reward_dialog(None,reader)
            for item in ('体力 ×30','精力 +10','Stamina x30','Energy +10','Crystals ×50'):
                self.assertEqual(read([(item,640,395),(button,751,651)]),(751,651),item)
            for warning in ('付款10','扣费30','消費50','消费20','付費','金额30','購買','續費','使用体力',
                            '扣除精力','摧毁','Top-up','Use Stamina','Use your Energy','Charge',
                            'Billing','USD 10','30 EUR','20元','Redeem','Unlock','消 耗 30',
                            'Energy − 30','体力 -10','Use','Consumption'):
                self.assertEqual(read([(warning,640,395)]),(),(title,warning))
            for left,right in (('扣','費20'),('付','款10'),('Top-','up'),('Use','Stamina')):
                body=[(right,670,398),('Energy',625,290),(left,594,394)]
                self.assertEqual(read(body),(),(title,left,right))
            self.assertEqual(read([('Other',524,650)]),())
            self.assertEqual(read([('解锁「真理的信标',530,371)]),())
        reader=Mock()
        banner=('解锁「真理的信标」',524,650)
        reader.words.side_effect=[[('获得道具',640,156)],[banner,('体力',640,395)],[banner,('确认',751,651)]]
        self.assertEqual(dv.pass_reward_dialog(None,reader),(751,651))

    def test_receipt_late_cost_warning_disarms_click_and_reward_count(self):
        for warning in ('付款30','消費','Top-up','Use Stamina'):
            r=self.route()
            r.frame=Mock(return_value=object())
            r.shape=(1280,720)
            r.epoch=1
            r.page.return_value=('pass_receipt',(751,651))
            r.reader.words.side_effect=[[('获得道具',640,156)],[(warning,640,395)],[('确认',751,651)]]
            with self.assertRaisesRegex(RuntimeError,'行令回执已变化'):
                r.pass_finish('pass_track')
            r.click.assert_not_called()
            self.assertEqual(r.free,0)

    def test_pass_receipt_is_only_eligible_after_claim_and_requires_two_matching_points(self):
        r=self.route()
        values=[]
        def stable(read,*args,**kwargs):
            values.extend(read(None) for _ in range(5))
            return values[-1]
        r.stable=stable
        with patch('daily.dv.navigation',return_value='pass_track'), \
             patch('daily.dv.pass_reward_dialog',side_effect=[(751,651),(789,651),(),(751,651),(752,650)]) as dialog:
            self.assertEqual(Route.page(r,'pass_track'),'pass_track')
            dialog.assert_not_called()
            values.clear()
            result=Route.page(r,'pass_track','pass_receipt')
            self.assertNotEqual(values[0],values[1])
            self.assertIsNone(values[2])
            self.assertEqual(values[3],values[4])
            self.assertEqual(result,('pass_receipt',(751,651)))

    def test_pass_receipt_background_recheck_refuses_changed_or_repeated_dialog(self):
        receipt=('pass_receipt',(751,651))
        for fresh in ((),(799,651),(752,651)):
            r=self.route()
            r.frame=Mock(return_value=object())
            r.shape=(1280,720)
            r.epoch=1
            r.page.side_effect=[receipt,receipt]
            with patch('daily.dv.pass_reward_dialog',return_value=fresh),self.assertRaises(RuntimeError):
                r.pass_finish('pass_track')
            self.assertEqual(r.click.call_count,int(fresh==(752,651)))
            self.assertEqual(r.free,0)
        r.page.side_effect=[receipt,'pass_track']
        r.click.reset_mock()
        with patch('daily.dv.pass_reward_dialog',return_value=(751,651)), \
             patch('daily.dv.pass_reward',return_value=()):
            r.pass_finish('pass_track')
            self.assertEqual(r.free,1)
            self.assertEqual(r.click.call_args.args,(751,651))
            refresh=r.click.call_args.kwargs['nav_check']
            self.assertEqual(refresh(None),(751,651))
            r.epoch+=1
            self.assertFalse(refresh(None))


class Budgets(unittest.TestCase):
    def test_group_validation(self):
        self.assertEqual([len(t) for t in GROUPS.values()],[3,7,8,6,2])
        self.assertEqual(len(set(ALL_NAMES)),26)
        self.assertEqual(Plan().budget,0)
        for p in (dict(name='燃烧实验'),dict(tier=7),dict(budget=-1),dict(budget=270),
                  dict(budget=40),dict(budget=240),dict(launch=False,rewards=False),
                  dict(group='重案回顾',name='永恒与瞬息',budget=30)):
            with self.assertRaises(ValueError):Plan(**p)

    def test_auto_budget_by_initial_balance(self):
        for group,amounts in (('日常筹备',[(240,210),(211,210),(180,180),(150,150),(149,120),(120,120),(29,0)]),
                              ('重案回顾',[(240,180),(210,180),(150,120),(59,0)])):
            plan=Plan(group=group,name=GROUPS[group][0],budget=budget_limit(group))
            for balance,expected in amounts:
                with self.subTest(group=group,balance=balance):
                    book=Ledger(plan)
                    book.cap_to_balance(balance)
                    self.assertEqual(book.left,expected)
                    while book.left:
                        n=book.choice(Bill(balance,plan.unit,1,2))
                        book.reserve(Bill(balance,plan.unit,n,2))
                        balance-=n*plan.unit
                        again=book.settle((plan.unit,n))
                        self.assertEqual(again,book.confirmed<expected)
                    self.assertEqual(book.confirmed,expected)
                    self.assertEqual(book.choice(Bill(balance+1,plan.unit,1,2)),0)

    def test_low_balance_goes_home_without_travel(self):
        plan=Plan(budget=210)
        r=Mock(plan=plan,book=Ledger(plan))
        r.stable.side_effect=[False,((223,276),18)]
        self.assertFalse(Route.select(r))
        r.send.assert_not_called()
        r.click.assert_not_called()
        r.home.assert_called_once()
        r.click.assert_not_called()
        self.assertIn('不足一份',r.book.summary())

    def test_preparation_matches_named_card_above_its_own_link(self):
        from daily_vision import destination
        reader=Mock()
        names=('实战锻炼','动机分析','资金筹集')
        links=[('前往',582,298),('前往',835,298),('前往',1088,298)]
        titles=[(name,x,208) for name,x in zip(names,(567,819,1073))]
        with patch('daily_vision.scene',return_value='training'):
            for i,name in enumerate(names):
                reader.words.return_value=titles+links[::-1]
                self.assertEqual(destination(reader,None,name),links[i][1:])
                reader.words.return_value=titles+links[:i]+links[i+1:]
                self.assertIsNone(destination(reader,None,name))

    def test_map_recovers_split_title_and_single_rapid_button(self):
        import numpy as np
        from viewport import task_frame
        raw=np.zeros((2160,3840,3),np.uint8)
        raw[640*3:677*3,960*3:1210*3]=215
        frame=task_frame(raw)
        title=[('锻炼',1040,43),('实战',990,42)]
        button=[('快速移动',1088,660)]
        def read(head=title,fee=30,buttons=button,page='map'):
            v=Mock()
            v.words.side_effect=[head,[(f'消耗体力：{fee}',1080,614)],[],buttons]
            evidence={}
            with patch.object(dv,'scene',return_value=page),patch.object(dv,'has',return_value=False):
                result=dv.travel(v,frame,Plan(budget=120),evidence)
            return result,evidence.get('wait','')
        self.assertEqual(read(),((1087,658),''))
        self.assertEqual(read(buttons=[('快速',1064,659),('移动',1110,660)]),((1087,658),''))
        self.assertEqual(read(head=[('实战锻炼',998,42)]),((1087,658),''))
        for why,kwargs in [('名称',dict(head=[('动机分析',980,42)])),
                           ('名称',dict(head=[('实战',990,41),('锻炼',1040,62)])),
                           ('费用',dict(fee=60)),('地图',dict(page='world')),
                           ('按钮',dict(buttons=button*2)),('按钮',dict(buttons=[('追踪',1087,659)])),
                           ('按钮',dict(buttons=[('快速移动',993,659)]))]:
            result,reason=read(**kwargs)
            self.assertIsNone(result)
            self.assertIn(why,reason)
        frame[:]=70
        self.assertIsNone(read()[0])

    def test_prep_map_shift_and_missing_ocr_recover_before_travel(self):
        import numpy as np
        frame=np.zeros((720,1280,3),np.uint8)
        for key in ('map_reward','travel'):
            x,y=dv.T['xy_'+key]+(6,7)
            h,w=dv.T[key].shape
            frame[y:y+h,x:x+w]=dv.T[key][:,:,None]
        plan=Plan(budget=210)
        v=Mock()
        v.words.side_effect=[[],[('实战锻炼',998,49)],[],[('消耗精力：',1053,621),('30',1129,621)]]
        self.assertEqual(dv.travel(v,frame,plan),(1087,658))
        v.words.side_effect=[[(plan.name,998,49)],[('消耗体力：60',1087,621)],[]]
        self.assertIsNone(dv.travel(v,frame,plan))
        frame[:]=frame//3
        self.assertNotEqual(dv.scene(frame),'map')

    def test_map_cost_icon_requires_label_and_consistent_amount(self):
        label=[('消耗体力：',1057,614)]
        digits=[('30',1127,615)]
        def read(*rows):
            v=Mock()
            v.words.side_effect=rows
            return dv.map_cost(v,None)
        self.assertEqual(read(label,[],digits),30)
        self.assertEqual(read(digits,[('消耗体力：30',1082,614)]),30)
        self.assertIsNone(read(digits,[],[]))
        self.assertIsNone(read(digits,[('消耗体力：60',1082,614)]))
        self.assertIsNone(read(label,[],[('30',1092,615)]))
        self.assertIsNone(read(label,[],[('30',1127,630)]))
        self.assertIsNone(read(label,[],digits*2))
        self.assertIsNone(read(label+[('30',1129,625)],[],[]))
        self.assertIsNone(read([('消耗体力：130',1087,614)]))

    def test_map_cost_rechecks_separate_label_and_digits_without_guessing(self):
        label=[('消耗精力：',1058,614)]
        digits=[('30',1127,615)]
        split=[('消耗精力：',1058,610),('30',1128,618)]
        noisy=[('消耗精力：☆·30',1083,614)]
        def read(*rows):
            reader=Mock()
            reader.words.side_effect=rows
            evidence={}
            value=dv.map_cost(reader,None,evidence)
            return value,evidence['cost_ocr']
        for bad in (split,noisy,[]):
            value,detail=read(bad,bad,label,digits)
            self.assertEqual(value,30)
            self.assertIn('金额 30@1127,615',detail)
        self.assertEqual(read([],[],label,[('60',1127,615)])[0],60)
        self.assertIsNone(read(split,noisy,label,[('60',1127,615)])[0])
        self.assertIsNone(read(split,[('消耗精力：60',1083,614)])[0])
        self.assertIsNone(read(split,[],[('购买精力：',1057,614)])[0])
        self.assertIsNone(read([('消耗精力：30/60',1083,614)])[0])
        self.assertIsNone(read([],[],label,[])[0])

    def test_unverified_map_does_not_fall_through_to_login_wait(self):
        reader=Mock()
        reader.words.return_value=[]
        plan=Plan(budget=210)
        with patch.object(dv,'navigation',return_value='map'),patch.object(dv,'travel') as travel:
            travel.return_value=None
            self.assertEqual(start_stage(None,reader,plan),'return_ui')
            travel.return_value=(1087,658)
            self.assertEqual(start_stage(None,reader,plan),'map')

    def test_travel_requires_matching_dungeon_price_and_button_pair(self):
        import daily_vision as dv
        plan=Plan(group='行装整顿',name='狼王的狩猎',budget=210)
        titles=[(plan.name,998,42)]
        amounts=[('消耗精力：',1061,614),('30',1126,614)]
        buttons=[('前往',994,660),('追踪',1169,660)]
        def read(title=titles,cost=amounts,actions=buttons,single=False):
            v=Mock()
            v.words.side_effect=[title,cost,cost,actions]
            with patch.object(dv,'scene',return_value='map'),patch.object(dv,'gray'),patch.object(dv,'has',return_value=single):
                return dv.travel(v,None,plan)
        self.assertEqual(read(),(994,659))
        self.assertEqual(read(actions=[('前往',994,660),('取消追踪',1169,660)]),(994,659))
        self.assertIsNone(read(actions=[('前往',994,660),('取消追踪',1087,660)]))
        self.assertIsNone(read(actions=[('前往',994,660),('确认',1169,660)]))
        self.assertEqual(read(cost=[('消耗精力：30',1083,614)],single=True),(1087,658))
        self.assertIsNone(read(title=[('督察的管制',998,42)]))
        self.assertIsNone(read(cost=[('消耗精力：60',1083,614)]))
        self.assertIsNone(read(actions=buttons[:1]))
        self.assertIsNone(read(actions=[('追踪',994,660),('前往',1169,660)]))

    def test_detail_waits_for_price_and_balance(self):
        v=Mock()
        v.words.return_value=[('护卫的刚韧·四阶',1033,81)]
        with (patch.object(dv,'scene',return_value='detail'),
              patch.object(dv,'cost',side_effect=[None,30,30]),
              patch.object(dv,'energy',side_effect=[111,None,0])):
            self.assertIsNone(dv.detail(v,None))
            self.assertIsNone(dv.detail(v,None))
            self.assertEqual(dv.detail(v,None),('护卫的刚韧',4,30,0))

    def test_cafe_exit_requires_specific_dialog_and_buttons(self):
        v=Mock()
        rows=[('结束经营',640,276),('是否退出咖啡工坊？',636,352),('退出',754,426),('返回',526,426)]
        v.words.return_value=rows
        self.assertTrue(dv.cafe_exit_dialog(v,None))
        for i,bad in enumerate([('提示',640,276),('是否退出游戏？',636,352),('领取',754,426),('返回',754,426)]):
            v.words.return_value=rows[:i]+[bad]+rows[i+1:]
            self.assertFalse(dv.cafe_exit_dialog(v,None))

    def test_pin_prompt_must_only_confirm_travel(self):
        from daily_vision import pin_dialog
        prompt='是否快速移动到距离最近的思维图钉处并追踪目标'
        def check(text,action='确认'):
            v=Mock()
            v.words.side_effect=[[(text,636,352)],[('提示',640,276)],[('取消',526,427),(action,754,427)]]
            return pin_dialog(v,None)
        for suffix in ('？','?'):
            self.assertEqual(check(prompt+suffix),(754,427))
        self.assertIsNone(check('是否消耗30精力？'))
        self.assertIsNone(check(prompt+'？','购买'))

    def test_weekly_price_and_party_are_unambiguous(self):
        import daily_vision as dv
        reader=Mock()
        label=('消耗：',1092,622)
        value=('60',1143,622)
        for rows,expected in (([value,label],60),([value],None),([label,('60',1143,629)],None),
                              ([label,('600',1143,622)],None),([('补充',1092,622),value],None)):
            reader.words.return_value=rows
            self.assertEqual(dv.cost(reader,None),expected)
        quick=('快速编队',918,659)
        start=('开始战斗',1143,659)
        for buttons,title,expected in (([start,quick],'搭档',(1143,659)),([start],'搭档',None),
                ([quick,start],'确认',None),([quick,('购买',1143,659)],'搭档',None)):
            reader.words.side_effect=[buttons,[(title,90,44)]]
            self.assertEqual(dv.weekly_start(reader,None),expected)

    def test_split_detail_fee_tolerates_ocr_leading_marks(self):
        import daily_vision as dv
        reader=Mock()
        for fee,expected in (('.30',30),('：30',30),('·30',30),('.60',60)):
            reader.words.return_value=[('消耗：',1092,623),(fee,1136,621)]
            self.assertEqual(dv.cost(reader,None),expected)
        for fee in ('600','.30.0','.3060'):
            reader.words.return_value=[('消耗：',1092,623),(fee,1136,621)]
            self.assertIsNone(dv.cost(reader,None))

    def test_weekly_card_goes_straight_to_matching_detail(self):
        plan=Plan(group='重案回顾',name='永恒与瞬息',budget=60)
        r=Mock(plan=plan,book=Ledger(plan),at_detail=False)
        info=(plan.name,2,60,72)
        r.stable.side_effect=[False,((233,542),72),(448,558),('detail',info),(*info,1)]
        self.assertTrue(Route.select(r))
        self.assertTrue(r.at_detail)
        check=r.stable.call_args.args[0]
        with patch('daily.dv.scene',return_value='detail'),patch('daily.dv.detail') as detail:
            for candidate in (('告别与焚毁',2,60,72),(plan.name,2,30,72),(plan.name,2,60,None),info):
                detail.return_value=candidate
                self.assertEqual(check(None),('detail',info) if candidate==info else None)
        Route.enter(r)
        r.open_gate.assert_not_called()
        r.confirm_pin.assert_not_called()
        r.weekly_party.assert_called_once()
        self.assertEqual([c.args for c in r.click.call_args_list],[(233,542),(448,558),(1110,660)])
        r.stable.side_effect=[(plan.name,2,60,36)]
        with self.assertRaisesRegex(RuntimeError,'体力不足'):Route.enter(r)
        self.assertEqual(r.click.call_count,3)

    def test_training_strip_scrolls_toward_target_and_rechecks(self):
        for target,shown,move in [('逃犯的计谋','狼王的狩猎','scroll_down'),
                                  ('狼王的狩猎','逃犯的计谋','scroll_up')]:
            plan=Plan(group='行装整顿',name=target,budget=30)
            r=Mock(plan=plan,book=Ledger(plan),switching=True)
            r.reader.words.return_value=[(shown,565,215)]
            r.stable.side_effect=[((),180),(move,),(556,558),(1087,658)]
            with patch('daily.dv.scene',return_value='training'),patch('daily.dv.destination',return_value=None) as card:
                self.assertTrue(Route.select(r))
                self.assertEqual(r.send.call_args.args,(move,(935,411)))
                check=r.send.call_args.kwargs['nav_check']
                self.assertEqual(check(None),(935,411))
                r.reader.words.return_value=[(target,565,215)]
                card.return_value=(556,558)
                self.assertIsNone(check(None))
            self.assertEqual([c.args for c in r.click.call_args_list],[(556,558),(1087,658)])

    def test_start_at_gate_rechecks_dungeon_and_funds(self):
        plan=Plan(group='行装整顿',name='狼王的狩猎',budget=210)
        r=Mock(plan=plan,book=Ledger(plan))
        detail=(plan.name,2,30,127)
        r.stable.side_effect=['open',detail,detail]
        self.assertTrue(Route.select(r))
        self.assertEqual(r.book.limit,120)
        r.send.assert_called_once_with('F')
        r.todo.assert_not_called()
        Route.enter(r)
        r.open_gate.assert_not_called()
        self.assertEqual(r.click.call_count,1)
        self.assertEqual(r.click.call_args.args,(1110,660))
        check=r.click.call_args.kwargs['nav_check']
        with patch.object(dv,'detail',side_effect=[detail,(plan.name,3,30,127),(plan.name,2,30,97),None]):
            self.assertEqual(check(None),(1110,660))
            for _ in range(3):self.assertIsNone(check(None))
        r=Mock(plan=plan,book=Ledger(plan))
        r.stable.side_effect=['open',(plan.name,2,30,13)]
        self.assertFalse(Route.select(r))
        r.click.assert_not_called()
        self.assertEqual(r.book.limit,0)
        r=Mock(plan=plan,book=Ledger(plan))
        r.stable.side_effect=['open',('动机分析',2,30,240),((),0)]
        self.assertFalse(Route.select(r))
        r.todo.assert_called_once_with('training')
        r.click.assert_not_called()

    def test_start_near_clock_requires_open_prompt_and_checks_target(self):
        plan=Plan(group='行装整顿',name='狼王的狩猎',budget=210)
        r=Mock(plan=plan,book=Ledger(plan))
        r.stable.side_effect=['clock']*5+['open',(plan.name,2,30,121)]
        self.assertTrue(Route.select(r))
        self.assertEqual([c.args[0] for c in r.send.call_args_list],['near']*5+['F'])
        self.assertTrue(r.at_detail)
        r.todo.assert_not_called()
        r=Mock(plan=plan,book=Ledger(plan))
        r.stable.side_effect=['clock']*3+[False,((),0)]
        self.assertFalse(Route.select(r))
        self.assertEqual([c.args[0] for c in r.send.call_args_list],['near']*3)
        r.todo.assert_called_once_with('training')

    def test_gate_profiles_exclude_plain_blue_light_and_loot(self):
        import daily_vision as dv
        import numpy as np
        import cv2
        a=np.zeros((720,1280,3),np.uint8)
        a[140:540,574:706]=(255,232,201)
        self.assertIsNone(dv.clock_center(a))
        for profile in dv.T['gate_profiles']:
            a[:]=0
            mask=cv2.resize(profile,(144,400),interpolation=cv2.INTER_NEAREST)>.25
            a[140:540,568:712][mask]=(255,232,201)
            self.assertIsNone(dv.marker(a))
            self.assertFalse(dv.clock_in_front(a))
            with patch('daily_vision.navigation',return_value='world'):
                self.assertTrue(dv.clock_in_front(a))
                self.assertFalse(dv.clock_in_front(np.roll(a,284,axis=1)))

    def test_clock_alignment_only_relaxes_while_approaching(self):
        with patch.object(dv,'navigation',return_value='world'),patch.object(dv,'clock_center',return_value=509) as center:
            self.assertFalse(dv.clock_in_front(None))
            self.assertTrue(dv.clock_in_front(None,approaching=True))
            center.return_value=470
            self.assertFalse(dv.clock_in_front(None,approaching=True))

    def test_hourglass_entrance_with_crossing_light(self):
        import daily_vision as dv
        import numpy as np
        import cv2
        for scale in (1,2,3):
            img=np.zeros((720,1280,3),np.uint8)
            w,h=66*scale,100*scale
            mask=cv2.resize(dv.T['hourglass_profile'],(w,h))>.42
            light=(255,230,200)
            img[120:120+h,640-w//2:640+w//2][mask]=light
            img[120+h//2:122+h//2,350:930]=light
            self.assertIsNone(dv.marker(img))
            with patch('daily_vision.navigation',return_value='world'):
                self.assertTrue(dv.clock_in_front(img))
                self.assertTrue(dv.clock_in_front(cv2.flip(img,1)))
                self.assertFalse(dv.clock_in_front(np.roll(img,220,axis=1)))
            with patch('daily_vision.navigation',return_value='menu'):
                self.assertFalse(dv.clock_in_front(img))
        self.assertIsNone(dv.clock_center(np.maximum(img,np.roll(img,265,axis=1))))
        img[:]=0
        for y in (200,380):img[y:y+18,585:695]=light
        self.assertIsNone(dv.clock_center(img))
        img[290:293,350:930]=light
        self.assertIsNone(dv.clock_center(img))

    def test_wolf_badge_tracking(self):
        import daily_vision as dv
        import numpy as np
        img=np.zeros((720,1280,3),np.uint8)
        plan=Plan(group='行装整顿',name='狼王的狩猎',budget=210)
        with patch.object(dv,'navigation',return_value='world'):
            self.assertIsNone(dv.wolf_target(img,plan))
            for k in ('wolf','wolf_mini'):
                x,y=dv.T['xy_'+k]
                h,w=dv.T[k].shape
                img[y:y+h,x:x+w]=dv.T[k][:,:,None]
            self.assertEqual(dv.wolf_target(img,plan),((1100,367),(160,67)))
            self.assertIsNone(dv.wolf_target(img,Plan()))
        with patch.object(dv,'navigation',return_value='menu'):
            self.assertIsNone(dv.wolf_target(img,plan))
        reader=Mock()
        for s,expected in (('119m',119),('701m',None),('119',None)):
            reader.words.return_value=[(s,702,391)]
            self.assertEqual(dv.wolf_distance(reader,img,(698,369)),expected)

    def test_intent_gate_needs_both_rings_in_front(self):
        import cv2
        import numpy as np
        def rings(radii,center=(600,360),page='world',width=6,line=cv2.LINE_8):
            frame=np.zeros((720,1280,3),np.uint8)
            for r in radii:cv2.circle(frame,center,r,(240,200,164),width,line)
            with patch.object(dv,'navigation',return_value=page):
                return dv.intent_gate(frame)
        for radii in ([],[42],[80],[80,60]):
            self.assertIsNone(rings(radii))
        self.assertIsNone(rings([80,42],(476,360)))
        self.assertIsNone(rings([80,42],page='menu'))
        for r in (64,80,120):
            x,y,radius=rings([r,round(.52*r)])
            self.assertLessEqual(max(abs(x-600),abs(y-360),abs(radius-r)),4)
        # The isolated inner ring scores higher than the slightly blurred pair.
        x,y,radius=rings([130,68],(565,355),width=5,line=cv2.LINE_AA)
        self.assertLessEqual(max(abs(x-565),abs(y-355),abs(radius-130)),4)

    def test_witness_lit_spokes_allow_a_gap_but_not_a_solid_disc(self):
        import cv2
        import numpy as np
        frame=np.zeros((720,1280,3),np.uint8)
        center=(563,392)
        light=(240,200,164)
        for r in (56,29):cv2.circle(frame,center,r,light,5)
        for angle in np.arange(20)*np.pi/10:
            end=(563+round(56*np.cos(angle)),392+round(56*np.sin(angle)))
            cv2.line(frame,center,end,light,4)
        with patch.object(dv,'navigation',return_value='world'):
            x,y,r=dv.intent_gate(frame)
            self.assertLessEqual(max(abs(x-563),abs(y-392),abs(r-56)),4)
            cv2.circle(frame,center,56,light,-1)
            self.assertIsNone(dv.intent_gate(frame))

    def test_training_gate_follows_prompt_across_all_regular_groups(self):
        import numpy as np
        frame=np.zeros((720,1280,3),np.uint8)
        def approach(plan,points,*,pin=False,error=None):
            r=Mock(plan=plan,follow_pin=pin)
            frames=iter(points)
            point=None
            def stable(read,*args):
                nonlocal point
                previous=None
                for point in frames:
                    if isinstance(point,tuple):frame[200:590,520:1000]=point[2]
                    value=read(frame)
                    if value is not None and value==previous:return value
                    previous=value
                raise RuntimeError(args[0])
            r.stable.side_effect=stable
            with (patch.object(dv,'intent_gate',side_effect=lambda img:point) as ring,
                  patch.object(dv,'clock_in_front',return_value=False),
                  patch.object(dv,'gate_glow',return_value=False),
                  patch.object(dv,'scene',return_value='world'),patch.object(dv,'gate',return_value=None),
                  patch.object(dv,'open_prompt',side_effect=lambda *args:point if isinstance(point,str) else None)):
                if error:
                    with self.assertRaisesRegex(RuntimeError,error):
                        Route.open_gate(r)
                else:
                    Route.open_gate(r)
                return [c.args[0] for c in r.send.call_args_list],ring.call_count
        far=(590,355,60)
        near=(600,361,100)
        opened=['open']*2
        for group in ('日常筹备','潜质探索','行装整顿','手法积累'):
            for name in GROUPS[group]:
                plan=Plan(group=group,name=name,budget=60)
                self.assertEqual(approach(plan,opened),(['F'],0))
                self.assertEqual(approach(plan,[far]*2+opened)[0],['walk','F'])
                self.assertEqual(approach(plan,[near]*2+opened)[0],['near','F'])
                moving=[(590,355,r) for r in range(60,110,10) for _ in range(2)]
                self.assertEqual(approach(plan,moving+opened)[0],['walk']+['near']*4+['F'],name)
                self.assertEqual(approach(plan,[far]*2+opened,pin=True),(['F'],0))
        plan=Plan(budget=60)
        self.assertEqual(approach(plan,[far]*12,error='画面未变化')[0],['walk']+['near']*3)
        self.assertEqual(approach(plan,[far]*10+opened)[0],['walk']+['near']*3+['F'])
        self.assertEqual(approach(plan,[None]*4,error='没有找到')[0],[])
        self.assertEqual(approach(plan,[far]*2+[None]*4,error='入口丢失')[0],['walk'])
        self.assertEqual(approach(plan,[far,(660,360,60)]+opened)[0],['F'])
        self.assertEqual(approach(plan,['check_key']*2+opened)[0],['F'])
        self.assertEqual(approach(plan,['check_key']*4,error='交互键')[0],[])
        weekly=Plan(group='重案回顾',name='永恒与瞬息',budget=60)
        self.assertEqual(approach(weekly,[far]*2+opened),(['F'],0))

    def test_high_gate_and_last_steps_to_prompt(self):
        import daily_vision as dv
        import numpy as np
        img=np.zeros((720,1280,3),np.uint8)
        plan=Plan(group='行装整顿',name='狼王的狩猎',budget=210)
        reader=Mock()
        reader.words.return_value=[(plan.name,544,81)]
        self.assertIsNone(dv.gate(reader,img,plan))
        h,w=dv.T['wolf'].shape
        img[42:42+h,531:531+w]=dv.T['wolf'][:,:,None]
        self.assertEqual(dv.gate(reader,img,plan),(544,81))
        reader.words.return_value=[('狼王',544,81)]
        self.assertIsNone(dv.gate(reader,img,plan))
        r=Mock(plan=plan,follow_pin=False)
        r.stable.side_effect=[13,'clock','open']
        Route.open_gate(r)
        self.assertEqual([c.args[0] for c in r.send.call_args_list],['walk','near','F'])

    def test_first_visit_needs_a_manual_approach_from_the_pin(self):
        plan=Plan(group='潜质探索',name='腐化实验',budget=30)
        for pin in (True,False):
            r=Mock(plan=plan,follow_pin=pin)
            r.stable.return_value='open'
            Route.open_gate(r)
            message=r.note.call_args.args[0]
            reason=r.stable.call_args.args[1]
            self.assertEqual('手动跑到' in message,pin)
            self.assertEqual('解锁快速移动' in reason,pin)
            if pin:self.assertIn(plan.name,message)
            r.approach_wolf.assert_not_called()
            r.send.assert_called_once_with('F')

    def test_gate_warning_only_after_landing_once_per_target(self):
        job=Daily()
        notices=[]
        messages=[]
        job.gate_warning.connect(notices.append)
        job.progress.connect(messages.append)
        r=Mock(job=job,plan=Plan(group='潜质探索',name='电激实验',budget=30),follow_pin=True)
        with patch.object(dv,'navigation',return_value='world') as page,patch('daily.clock') as now:
            def tick(t,*,found=False):
                now.return_value=t
                Route.watch_gate(r,None,found=found)
            page.return_value='map'
            tick(0)
            tick(30)
            page.return_value='world'
            tick(32)
            tick(35)
            tick(36,found=True)
            tick(37)
            self.assertEqual(notices,[])
            tick(41)
            tick(46)
            self.assertEqual(len(notices),1)
            self.assertIn('电激实验',notices[0])
            self.assertIn('思维图钉',notices[0])
            self.assertIn('解锁快速移动',notices[0])
            self.assertEqual(messages,notices)
            r.follow_pin=False
            r.plan=Plan(budget=30)
            tick(52)
            self.assertEqual(len(notices),2)
            self.assertNotIn('思维图钉',notices[-1])
            job.stop.set()
            job.warn_gate('凝结实验',False)
            self.assertEqual(len(notices),2)
            with patch.object(job,'start'):
                job.begin(r.plan,None,None)
                self.assertFalse(job.warned_gates)
        r.send.assert_not_called()

    def test_wolf_stops_when_route_is_blocked(self):
        r=Mock()
        r.stable.return_value=((700,369),(131,51))
        with patch('daily.dv.wolf_distance',return_value=119),patch('daily.dv.wolf_target',return_value=r.stable.return_value),patch('daily.dv.prompt',return_value=False):
            with self.assertRaisesRegex(RuntimeError,'距离没有缩短'):
                Route.approach_wolf(r)
        self.assertEqual([c.args[0] for c in r.send.call_args_list].count('right'),33)
        r.click.assert_not_called()

    def test_budget_remainder_and_extra_one_point(self):
        l=Ledger(Plan(budget=90))
        l.reserve(Bill(179,30,2,2))
        self.assertEqual(l.left,30)
        with self.assertRaises(RuntimeError):l.reserve(Bill(179,30,2,2))
        with self.assertRaises(RuntimeError):l.settle((30,1))
        self.assertEqual(l.pending,60)
        self.assertTrue(l.settle((30,2)))
        with self.assertRaises(RuntimeError):l.choice(Bill(179,30,2,2))
        with self.assertRaises(RuntimeError):l.reserve(Bill(119,30,2,2))
        l.reserve(Bill(120,30,1,2))
        self.assertFalse(l.settle((30,1)))
        self.assertEqual((l.left,l.pending,l.confirmed),(0,0,90))
        with self.assertRaises(RuntimeError):l.settle((30,1))

    def test_low_balance_wrong_price_no_double(self):
        l=Ledger(Plan(budget=120,double=False))
        self.assertEqual(l.choice(Bill(140,30,2,2)),1)
        self.assertEqual(l.choice(Bill(29,30,2,2)),0)
        with self.assertRaises(RuntimeError):l.reserve(Bill(29,30,1,2))
        with self.assertRaises(RuntimeError):l.choice(Bill(140,60,1,2))
        l=Ledger(Plan(group='重案回顾',name='永恒与瞬息',budget=120))
        self.assertEqual(l.choice(Bill(121,60,1,2)),2)
        self.assertEqual(l.choice(Bill(90,60,2,2)),1)
        self.assertEqual(Ledger(Plan()).choice(Bill(240,30,2,2)),0)

    def test_no_retry_after_timeout(self):
        r=Route.__new__(Route)
        r.reader=None
        r.note=Mock()
        r.book=Ledger(Plan(budget=120))
        r.click=Mock()
        b=Bill(119,30,2,2)
        r.stable=Mock(side_effect=[b,RuntimeError('timeout'),b])
        for _ in range(2):
            with self.assertRaises(RuntimeError):r.payout()
        r.click.assert_called_once_with(754,510)
        self.assertIn('60 点待核对',r.book.summary())

    def test_matching_receipt_cost_ignores_false_x2_badge(self):
        r=Route.__new__(Route)
        r.reader=None
        r.note=Mock()
        r.plan=Plan(budget=30)
        r.book=Ledger(r.plan)
        r.click=Mock()
        r.stable=Mock(side_effect=[Bill(60,30,1,2),(30,2)])
        self.assertFalse(r.payout())
        self.assertEqual((r.book.confirmed,r.book.pending),(30,0))
        self.assertEqual(r.click.call_args_list,[call(754,510),call(470,660)])

    def test_result_fee_requires_whole_line_above_retry(self):
        import daily_vision as dv
        reader=Mock()
        retry=('再来一次',810,658)
        split=[('消耗：',789,625),('：30',825,624)]
        for rows,expected in (([retry,('消耗：30',810,624)],30),([('消耗：30',810,624)],None),
                              ([retry,('消耗：60',460,624)],None),([retry,*split],None)):
            reader.words.side_effect=[split,rows]
            self.assertEqual(dv.cost(reader,None,True),expected)

    def test_weekly_loop_requires_completed_arena_and_handles_different_distances(self):
        import cv2
        import numpy as np
        import daily_vision as dv
        img=np.zeros((720,1280,3),np.uint8)
        def show(key):
            x,y=dv.T['xy_'+key]
            t=dv.T[key]
            h,w=t.shape
            img[y:y+h,x:x+w]=t[:,:,None]
        show('weekly_esc')
        self.assertFalse(dv.weekly_complete(img))
        show('weekly_done')
        self.assertTrue(dv.weekly_complete(img))
        self.assertIsNone(dv.weekly_marker(img))
        for key,scale in (('weekly_light',1),('weekly_light',2),('weekly_light',4),('weekly_close',6)):
            img[100:]=0
            t=cv2.resize(dv.T[key],None,fx=scale,fy=scale)
            h,w=t.shape
            img[240:240+h,480:480+w]=t[:,:,None]
            x,y=dv.weekly_marker(img)
            self.assertAlmostEqual(x,480+w//2,delta=8)
            self.assertAlmostEqual(y,240+h//2,delta=8)

    def test_weekly_completion_releases_attack_before_scanning(self):
        r=Mock(plan=Plan(group='重案回顾',name='永恒与瞬息',budget=60),h=1,stamp=0)
        r.book=Ledger(r.plan)
        with patch('daily.clock',return_value=0),patch('daily.Guard') as guard, \
             patch('daily.dv.weekly_complete',return_value=True),patch('daily.dv.navigation',return_value=''), \
             patch('daily.dv.prompt',return_value=True),patch('daily.dv.marker') as world_marker:
            guard.return_value.observe.side_effect=[('战斗中',(),''),('战斗中',(),''),None,None]
            Route.battle(r)
        r.attack.sustain.assert_not_called()
        r.attack.release.assert_called()
        world_marker.assert_not_called()
        r.send.assert_called_once_with('F')

    def test_weekly_search_and_approach_stop_at_prompt(self):
        r=Mock()
        finder=RewardApproach(weekly=True)
        with patch('daily.dv.navigation',return_value='') as nav,patch('daily.dv.weekly_complete',return_value=False) as done, \
             patch('daily.dv.weekly_marker',return_value=None) as marker,patch('daily.dv.prompt',return_value=False) as prompt:
            finder.step(r,None,1)
            done.return_value=True
            nav.return_value='menu'
            finder.step(r,None,2)
            marker.assert_not_called()
            r.send.assert_not_called()
            nav.return_value=''
            for t in (3,4):finder.step(r,None,t)
            r.send.assert_called_once_with('turn_right',(1040,180),.19)
            marker.return_value=(330,215)
            for t in (4.5,4.7):finder.step(r,None,t)
            r.send.assert_called_with('turn_left',(330,215),.12)
            marker.return_value=None
            for t in (5,5.6):finder.step(r,None,t)
            r.send.assert_called_with('turn_left',(240,180),.19)
            marker.return_value=(642,255)
            for t in (6,6.3):finder.step(r,None,t)
            r.send.assert_called_with('walk',delay=.17)
            prompt.return_value=True
            self.assertFalse(finder.step(r,None,7))
            self.assertTrue(finder.step(r,None,7.2))
            self.assertEqual([c.args[0] for c in r.send.call_args_list],['turn_right','turn_left','turn_left','walk','F'])

    def test_reward_keeps_approaching_until_two_take_prompts(self):
        r=Mock()
        finder=RewardApproach()
        with patch('daily.dv.navigation',return_value='world'),patch('daily.dv.prompt') as prompt,patch('daily.dv.marker') as marker:
            prompt.return_value=False
            marker.return_value=(943,168)
            self.assertFalse(finder.step(r,None,1))
            r.send.assert_not_called()
            finder.step(r,None,1.2)
            r.send.assert_called_once_with('turn_right',(943,168),.12)
            marker.return_value=(697,119)
            finder.step(r,None,2)
            finder.step(r,None,2.2)
            r.send.assert_called_with('near',delay=.25)
            marker.return_value=None
            for t in (3,3.5,4,5):finder.step(r,None,t)
            self.assertEqual(r.send.call_count,2)
            marker.return_value=(659,117)
            for t in (5.2,5.4):finder.step(r,None,t)
            self.assertEqual(r.send.call_count,3)
            prompt.return_value=True
            self.assertFalse(finder.step(r,None,5.7))
            self.assertTrue(finder.step(r,None,5.9))
            self.assertEqual([c.args[0] for c in r.send.call_args_list],['turn_right','near','near','F'])

    def test_flickering_reward_prompt_brakes_before_confirming(self):
        r=Mock()
        finder=RewardApproach()
        with patch('daily.dv.navigation',return_value='world'),patch('daily.dv.marker',return_value=(708,119)), \
             patch('daily.dv.prompt',side_effect=[False,False,True,False,False,True,True]):
            for t in (1,1.1,1.6,1.7,1.8,1.9):self.assertFalse(finder.step(r,None,t))
            r.send.assert_called_once_with('near',delay=.25)
            self.assertTrue(finder.step(r,None,2))
            r.send.assert_called_with('F')

    def test_blocked_turn_checks_new_frames_before_next_step(self):
        from daily import MovementBlocked
        r=Mock()
        r.send.side_effect=[MovementBlocked(),None]
        finder=RewardApproach()
        with patch('daily.dv.navigation',return_value='world'),patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',side_effect=[(860,140),(860,140),(640,155),(640,155)]):
            for t in (1,1.2,2):self.assertFalse(finder.step(r,None,t))
            r.send.assert_called_once_with('turn_right',(860,140),.12)
            finder.step(r,None,2.2)
            r.send.assert_called_with('walk',delay=.17)

    def test_reward_ignores_non_game_scenes_and_stops_on_timeout(self):
        r=Mock()
        finder=RewardApproach()
        with patch('daily.dv.navigation',return_value='menu'),patch('daily.dv.prompt',return_value=False),patch('daily.dv.marker') as marker:
            for t in (4,6,8,12):finder.step(r,None,t)
            marker.assert_not_called()
            with self.assertRaises(RuntimeError):finder.step(r,None,66)
            r.send.assert_not_called()

    def test_daily_background_dispatch_and_stop(self):
        r=Mock(plan=Plan(),h=1,shape=(720,1280),stamp=0,identity=(1,10))
        r.stop.is_set.return_value=False
        with (patch('daily.w') as win,patch('daily.owner',return_value=r.identity),
              patch('daily.down',return_value=False),patch('daily.is_game',return_value=True),
              patch('daily.clock',return_value=0),patch('daily.perform') as fg,
              patch('daily.background_input') as bg):
            win.GetForegroundWindow.return_value=3
            win.IsIconic.return_value=False
            self.assertTrue(Route.valid(r))
            Route.send(r,'todo')
            self.assertTrue(bg.call_args.args[3]['daily_nav'])
            bg.return_value=False
            with self.assertRaises(RuntimeError):Route.send(r,'click',(223,125))
            fg.assert_not_called()
            r.plan=Plan(background=False)
            self.assertFalse(Route.valid(r))
            win.GetForegroundWindow.return_value=r.h
            self.assertTrue(Route.valid(r))
            Route.send(r,'menu')
            fg.assert_called_once()
            win.IsIconic.return_value=True
            self.assertFalse(Route.valid(r,True))
            win.IsIconic.return_value=False
            r.stop.is_set.return_value=True
            self.assertFalse(Route.valid(r,True))

    @patch('daily.w.GetForegroundWindow',return_value=1)
    def test_daily_auto_combat_default(self,foreground):
        r=Mock(plan=Plan(budget=60),h=1,shape=(720,1280),stamp=0)
        self.assertTrue(r.plan.auto_combat)
        r.attack.sustain.return_value=False
        with patch('daily.dv.navigation',return_value='world'),patch('daily.Guard') as guard,patch('daily.dv.prompt',return_value=True), \
             patch('daily.clock',return_value=0),patch('daily.perform') as dispatch:
            guard.return_value.observe.side_effect=[
                ('战斗中',(),''),('战斗中',(),''),('按键提示 · 右键化解',(),'guard'),('按键提示 · Shift 闪避',(),'dodge'),None,None]
            Route.battle(r)
        self.assertEqual(r.attack.update.call_count,4)
        self.assertEqual([c.kwargs['reaction'] for c in r.attack.update.call_args_list],[False,False,True,True])
        self.assertTrue(all(not c.args[3]['holding_attack'] for c in dispatch.call_args_list))
        self.assertEqual(r.attack.update.call_args.args[:4],(r.h,False,r.valid,r.shape))
        self.assertEqual([c[0] for c in r.attack.method_calls[:5]],['end_battle']+['update']*4)
        self.assertTrue(guard.return_value.observe.call_args.kwargs['prompts_only'])
        self.assertEqual([c.args[1] for c in dispatch.call_args_list],['guard','dodge'])
        r.send.assert_called_once_with('F')
        self.assertTrue(r.attack.release.called)

    def test_daily_background_combat_through_reward(self):
        self.assertTrue(Plan().background and Plan().combat_background)
        r=Mock(plan=Plan(budget=60,combat_background=True),h=1,shape=(720,1280),stamp=0)
        with patch('daily.dv.navigation',return_value='world'),patch('daily.Guard') as guard,patch('daily.dv.prompt',return_value=True) as prompt, \
             patch('daily.clock',return_value=0),patch('daily.w') as window,patch('daily.background_input') as bg:
            window.GetForegroundWindow.return_value=2
            guard.return_value.observe.side_effect=[
                ('战斗中',(),''),('战斗中',(),''),('按键提示 · 右键化解',(),'guard'),None,None,None]
            Route.battle(r)
        self.assertEqual(prompt.call_count,2)
        self.assertEqual(r.attack.update.call_count,3)
        self.assertTrue(all(c.args[1] for c in r.attack.update.call_args_list))
        self.assertEqual(bg.call_args.args[1],'guard')
        self.assertTrue(r.attack.update.call_args.kwargs['reaction'])
        self.assertFalse(bg.call_args.args[3]['holding_attack'])
        r.send.assert_called_once_with('F')

    def test_manual_combat_skips_setup_and_inputs(self):
        plan=Plan(budget=60,auto_combat=False)
        r=Mock(plan=plan,free=0,book=Ledger(plan))
        r.payout.return_value=False
        r.battle.side_effect=lambda:Route.battle(r)
        with patch('daily.Guard') as guard,patch('daily.active',side_effect=[True,True,False,False]), \
             patch('daily.dv.prompt',return_value=True):
            Route.execute(r)
        guard.assert_not_called()
        r.setup.assert_not_called()
        r.attack.update.assert_not_called()
        r.send.assert_called_once_with('F')
        r.payout.assert_called_once()
        r.gifts.assert_called_once()

    def test_no_spend_default_route(self):
        r=Mock(plan=Plan(),free=0,book=Ledger(Plan()))
        Route.execute(r)
        r.events.assert_not_called()
        r.stages.assert_called_once()
        r.gifts.assert_called_once()
        r.battle_pass.assert_called_once()
        r.setup.assert_not_called()
        r.select.assert_not_called()
        r.battle.assert_not_called()
        r.payout.assert_not_called()
        r.attack.release.assert_called_once()
        r.cam.close.assert_called_once()

    def test_order_and_cleanup(self):
        r=Mock(plan=Plan(budget=90),free=0,book=Ledger(Plan(budget=90)))
        r.payout.side_effect=[True,False]
        Route.execute(r)
        self.assertEqual([c[0] for c in r.mock_calls if c[0] not in ('home','page','book.summary')],
                         ['setup','select','enter','battle','payout','battle','payout',
                          'gifts','battle_pass','stages','attack.release','cam.close'])
        # As in Daily.begin(), a new task has its own retry checkpoints.
        r.book=Ledger(r.plan)
        r.payout.side_effect=[False]
        r.stages.side_effect=RuntimeError('unknown')
        with self.assertRaises(RuntimeError):Route.execute(r)
        self.assertEqual(r.attack.release.call_count,2)

    def test_free_receipts_survive_capture_restart_but_not_another_run(self):
        job=Daily()
        job.plan=Plan(budget=0,rewards=True,coffee=False,consumable=False)
        job.book=Ledger(job.plan)
        with patch('daily.owner',return_value=(3,4)),patch('daily.Vision'),patch('daily.Capture'):
            first=Route(job,17)
            first.page=Mock(return_value='world')
            first.click=Mock()
            first.gifts=lambda:first.received('world')
            first.battle_pass=Mock(side_effect=RuntimeError('capture unavailable'))
            with self.assertRaisesRegex(RuntimeError,'capture unavailable'):
                first.execute()
            self.assertEqual(first.free,1)
            self.assertIn('gifts',job.book.completed_steps)
            resumed=Route(job,17)
            resumed.page=Mock(return_value='world')
            resumed.gifts=Mock(side_effect=AssertionError('already claimed'))
            resumed.battle_pass=Mock()
            resumed.stages=Mock()
            self.assertIn('共领奖 1 次',resumed.execute())
            resumed.gifts.assert_not_called()
            job.book=Ledger(job.plan)
            self.assertEqual(Route(job,17).free,0)

    def test_launch_only(self):
        d=Daily()
        d.plan=Plan(rewards=False)
        self.assertTrue(d.plan.launch_only)
        with patch('entry.Entry.loop',return_value='已进入大世界 · 任务完成') as run,patch('daily.locate') as locate:
            self.assertIn('已进入大世界',d.loop('',None))
            run.assert_called_once()
            locate.assert_not_called()

    def test_pending_debit_blocks_even_entry_or_relaunch(self):
        from daily_roam import ReviewRequired
        job=Daily()
        with patch('entry.Entry.loop') as enter:
            job.book.pending=30
            with self.assertRaises(ReviewRequired):job.loop('',None)
            job.book.pending=0
            job.ledger=Mock(pending=('leisure',10))
            with self.assertRaises(ReviewRequired):job.loop('',None)
            enter.assert_not_called()

    def test_outer_task_retry_retains_window_and_account_until_job_finishes(self):
        from contextlib import ExitStack
        from entry import Cue
        import numpy as np
        for change in ('window','account','same'):
            with self.subTest(change=change),ExitStack() as stubs:
                job=Daily()
                job.plan=Plan(background=True,rewards=True,monthly_prompt=False)
                job.detect=Mock(return_value=Cue('resume',stage='menu'))
                job.stop.wait=Mock(side_effect=[False]*6+[True])
                finished=[]
                job.finished.connect(finished.append)
                live=[10,55,100.]
                def stub(name,**kwargs):
                    return stubs.enter_context(patch(name,**kwargs))
                for package in ('entry','daily'):
                    stub(package+'.locate',side_effect=lambda:live[0])
                    stub(package+'.game_identity',side_effect=lambda h:tuple(live))
                    stub(package+'.owner',side_effect=lambda h:tuple(live[:2]))
                    stub(package+'.read_only',return_value=False)
                stub('entry.game_channel',return_value='')
                stub('entry.binding',return_value=None)
                stub('entry.game_pids',return_value={55})
                stub('entry.is_game',return_value=True)
                stub('entry.w',IsIconic=lambda h:False,GetForegroundWindow=lambda:99)
                stub('entry.down',return_value=False)
                stub('entry.Vision')
                stub('entry.pythoncom.CoInitialize')
                stub('entry.pythoncom.CoUninitialize')
                stub('entry.Capture').return_value.grab.return_value=np.full((720,1280,3),56,np.uint8)
                uid=stub('entry.read_uid',return_value='1000000001')
                launch=stub('entry.subprocess.Popen')
                click=stub('entry.click')
                route=stub('daily.Route').return_value
                route.identity=tuple(live[:2])
                route.execute.side_effect=[RuntimeError('短暂采集失败'),'已恢复']
                def wake(stop,delay):
                    if change=='window':live[2]+=1
                    if change=='account':uid.return_value='1000000002'
                    return True
                retry=stub('entry.resilience.wait_for_retry',side_effect=wake)
                job.run('',None)
                retry.assert_called_once_with(job.stop,3.)
                self.assertEqual(route.execute.call_count,2 if change=='same' else 1)
                self.assertIn({'same':'已恢复','window':'窗口已变化','account':'账号已变化'}[change],finished[0])
                self.assertEqual(job.run_uid,'')
                click.assert_not_called()
                launch.assert_not_called()

    def test_same_handle_and_pid_reused_after_verified_entry(self):
        import entry
        job=Daily()
        job.plan=Plan(background=True,rewards=True)
        job.run_identity=(10,77,100.)
        job.ready_owner=job.run_identity[:2]
        with (patch('entry.Entry.loop',return_value=entry.READY),
              patch('daily.locate',return_value=10),patch('daily.owner',return_value=(10,77)),
              patch('daily.game_identity',return_value=(10,77,101.)),patch('daily.Route') as route):
            self.assertIn('窗口已变化',job.loop('',None))
            route.assert_not_called()

    def test_paid_navigation_rejects_window_reuse_and_latches_short_f8(self):
        from threading import Event
        r=Mock(plan=Plan(background=True),h=10,identity=(10,77),stop=Event())
        r.run_identity=(10,77,100.)
        with (patch('daily.binding',return_value=None),patch('daily.w.IsIconic',return_value=False),
              patch('daily.game_identity',return_value=(10,77,101.)) as identity,
              patch('daily.down',side_effect=[False,True,False])):
            self.assertFalse(Route.valid(r))
            identity.return_value=r.run_identity
            self.assertFalse(Route.valid(r))
            self.assertTrue(r.stop.is_set())
            self.assertFalse(Route.valid(r))

    def test_rewards_only_and_spend_only(self):
        for claim in (True,False):
            plan=Plan(launch=False,rewards=claim,budget=0 if claim else 30)
            r=Mock(plan=plan,free=0,book=Ledger(plan))
            r.select.return_value=False
            Route.execute(r)
            self.assertEqual([c[0] for c in r.method_calls if c[0] in ('events','stages','gifts','battle_pass')],
                             ['gifts','battle_pass','stages'] if claim else [])
            self.assertEqual(r.select.called,not claim)

    def test_no_fallthrough_login(self):
        d=Daily()
        with patch('entry.Entry.loop',return_value='验证'),patch('daily.locate') as locate:
            self.assertEqual(d.loop('',None),'验证')
            locate.assert_not_called()

    def test_reward_badge_on_arc_including_left_edge_and_behind(self):
        import numpy as np
        for x,y in ((181,294),(1102,320),(753,542),(180,94),(270,606)):
            img=np.zeros((720,1280,3),np.uint8)
            img[y-9:y+9,x-12:x+13]=dv.T['loot'][:,:,None]
            self.assertEqual(dv.marker(img),(x,y) if (x,y) not in ((180,94),(270,606)) else None)

    def test_background_reward_stalled_camera_uses_strafe_and_stops_on_prompt(self):
        import numpy as np
        img=np.zeros((720,1280,3),np.uint8)
        r=Mock(plan=Plan(budget=30),h=10)
        finder=RewardApproach()
        with patch('daily.w.GetForegroundWindow',return_value=11),patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False) as prompt,patch('daily.dv.marker',return_value=(181,294)) as marker:
            for i in range(8):finder.step(r,img,1+i*.2)
            self.assertEqual([c.args[0] for c in r.send.call_args_list],['turn_left']*3+['left'])
            marker.return_value=(753,542)
            for i in range(2):finder.step(r,img,4+i*.2)
            self.assertEqual(r.send.call_args.args[0],'back')
            finder.detour=['near']
            prompt.return_value=True
            self.assertFalse(finder.step(r,img,5))
            self.assertTrue(finder.step(r,img,5.2))
            self.assertEqual([c.args[0] for c in r.send.call_args_list][-2:],['back','F'])

    def test_background_top_marker_uses_visible_loop_for_direction(self):
        import numpy as np
        img=np.zeros((720,1280,3),np.uint8)
        with patch('daily.w.GetForegroundWindow',return_value=11),patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False),patch('daily.dv.marker',return_value=(640,117)), \
             patch('daily.dv.weekly_marker') as loop:
            for orb,move in ((None,'back'),((1050,200),'back'),((625,210),'near')):
                loop.return_value=orb
                r=Mock(plan=Plan(budget=30),h=10)
                finder=RewardApproach()
                for i in range(4):finder.step(r,img,1+i*.2)
                self.assertEqual([c.args[0] for c in r.send.call_args_list],[move,move])
                r.note.assert_called_once()

    def test_stuck_reverse_steps_detour_stops_on_missing_marker(self):
        import numpy as np
        img=np.zeros((720,1280,3),np.uint8)
        r=Mock(plan=Plan(budget=30),h=10)
        finder=RewardApproach()
        with patch('daily.w.GetForegroundWindow',return_value=11),patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False),patch('daily.dv.marker',return_value=(753,542)) as marker:
            for i in range(10):finder.step(r,img,1+i*.2)
            self.assertEqual([c.args[0] for c in r.send.call_args_list],['back']*4+['near'])
            marker.return_value=None
            finder.step(r,img,3.1)
            self.assertFalse(finder.detour)
            self.assertEqual(r.send.call_count,5)

    def test_reward_marker_handles_jitter_without_freezing(self):
        r=Mock(); finder=RewardApproach()
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',side_effect=[(900,150),(690,160)]):
            finder.step(r,None,1)
            finder.step(r,None,1.2)
        r.send.assert_called_once_with('walk',delay=.17)

    def test_reward_marker_found_resets_search_budget_and_direction(self):
        r=Mock(); finder=RewardApproach()
        finder.scans=42; finder.scan_right=True
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',side_effect=[(330,215),(330,215)]):
            finder.step(r,None,1)
            finder.step(r,None,1.2)
        self.assertEqual((finder.scans,finder.scan_right),(0,False))
        r.send.assert_called_once_with('turn_left',(330,215),.12)

    def test_reward_marker_followed_even_when_world_hud_is_unrecognized(self):
        r=Mock(); finder=RewardApproach()
        with patch('daily.dv.navigation',return_value=''), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',side_effect=[(943,168),(943,168)]):
            finder.step(r,None,1)
            finder.step(r,None,1.2)
        r.send.assert_called_once_with('turn_right',(943,168),.12)

    def test_reward_marker_flicker_still_advances(self):
        r=Mock(); finder=RewardApproach()
        with patch('daily.dv.navigation',return_value='world'), \
             patch('daily.dv.prompt',return_value=False), \
             patch('daily.dv.marker',side_effect=[(900,150),None,(690,160)]):
            for t in (1,1.2,1.4):finder.step(r,None,t)
        r.send.assert_called_once_with('walk',delay=.17)


class RewardSearchFeedback(unittest.TestCase):
    def setUp(self):
        import numpy as np
        self.img=np.zeros((720,1280,3),np.uint8)
        self.img.reshape(720,32,40,3)[:,::2]=90
        self.route=Mock()
        self.finder=RewardApproach(weekly=True)
        for name,value in [('navigation',''),('weekly_complete',True),('prompt',False),
                           ('weekly_marker',None),('marker',None)]:
            p=patch('daily.dv.'+name,return_value=value)
            setattr(self,name,p.start())
            self.addCleanup(p.stop)

    def moves(self):
        return [c.args[0] for c in self.route.send.call_args_list]

    def test_static_arena_ignores_avatar_and_fire_then_stops_without_retry(self):
        from daily import RewardSearchStopped
        from resilience import should_retry
        for t in range(3,11):
            self.img[:,320:750]=self.img[340:]=255*(t%2)
            self.finder.step(self.route,self.img,t)
        self.assertEqual(self.moves(),['turn_right']*2+['turn_left']*2+['back','left'])
        self.assertIn('手动对准',self.route.note.call_args.args[0])
        self.finder.step(self.route,255-self.img,19)
        with self.assertRaises(RewardSearchStopped) as stopped:
            self.finder.step(self.route,self.img,20)
        self.assertFalse(should_retry(stopped.exception))
        self.assertEqual(len(self.moves()),6)

    def test_visible_marker_resumes_from_manual_wait_and_prompt_needs_two_frames(self):
        for t in range(3,11):self.finder.step(self.route,self.img,t)
        self.weekly_marker.return_value=(640,196)
        for t in (11,12):self.finder.step(self.route,self.img,t)
        self.assertEqual(self.moves()[-1],'walk')
        self.prompt.return_value=True
        self.assertFalse(self.finder.step(self.route,self.img,13))
        self.assertNotIn('F',self.moves())
        self.assertTrue(self.finder.step(self.route,self.img,14))
        self.assertEqual(self.moves().count('F'),1)

    def test_weekly_alt_tab_during_capture_does_not_restart_manual_search(self):
        from daily import RewardSearchStopped
        r=self.route
        r.plan=Plan(group='重案回顾',name='告别与焚毁',budget=60)
        r.book=Ledger(r.plan)
        r.epoch=0
        r.h=1
        now=0
        def frame(permit):
            nonlocal now
            now+=1
            if now in (11,14):r.epoch+=1
            return self.img
        r.frame=frame
        with (patch('daily.clock',side_effect=lambda:now),
              patch('daily.w.GetForegroundWindow',side_effect=lambda:1 if 11<=now<14 else 2),
              patch('daily.Guard') as guard,patch('daily.dv.scene',return_value='')):
            guard.return_value.observe.return_value=None
            with self.assertRaises(RewardSearchStopped):
                Route.battle(r,resume='weekly_loot')
        self.assertEqual(now,20)
        self.assertEqual(self.moves(),['turn_right']*2+['turn_left']*2+['right','right'])
        self.assertTrue(all(c.kwargs['weekly_reframe'] for c in r.send.call_args_list[-2:]))
        self.assertEqual(sum('手动对准' in c.args[0] for c in r.note.call_args_list),1)

    def test_late_manual_alignment_allows_both_prompt_frames(self):
        for t in range(57,65):self.finder.step(self.route,self.img,t)
        self.assertEqual(self.finder.manual_since,64)
        self.prompt.return_value=True
        self.assertFalse(self.finder.step(self.route,self.img,73))
        self.assertTrue(self.finder.step(self.route,self.img,73.2))
        self.assertEqual(self.moves().count('F'),1)

    def test_panning_camera_keeps_searching_until_budget(self):
        from daily import RewardSearchStopped
        for t in range(3,48):
            self.finder.step(self.route,self.img if t%2 else 255-self.img,t)
        self.assertEqual(self.moves(),['turn_right']*42)
        with self.assertRaises(RewardSearchStopped):
            self.finder.step(self.route,self.img,56)

    def test_failed_input_does_not_count_as_camera_failure(self):
        from daily import MovementBlocked
        self.route.send.side_effect=MovementBlocked()
        for t in range(3,11):self.finder.step(self.route,self.img,t)
        self.assertEqual(self.finder.scans,0)
        self.assertEqual(self.finder.still_scans,0)
        self.assertEqual(set(self.moves()),{'turn_right'})

    def test_no_blind_steps_on_dark_transition_or_normal_map(self):
        for weekly in (True,False):
            finder=RewardApproach(weekly)
            self.route.reset_mock()
            img=self.img*0 if weekly else self.img
            for t in range(3,13):finder.step(self.route,img,t)
            self.assertEqual(self.moves(),['turn_right']*2+['turn_left']*2)

    def test_completion_must_still_be_visible_before_backing_up(self):
        for t in range(3,8):self.finder.step(self.route,self.img,t)
        self.weekly_complete.return_value=False
        self.finder.step(self.route,self.img,8)
        self.weekly_complete.return_value=True
        self.navigation.return_value='menu'
        self.finder.step(self.route,self.img,9)
        self.assertEqual(len(self.moves()),4)
        self.assertEqual(self.finder.still_scans,0)


class ClaimMultiplier(unittest.TestCase):
    def read(self,first,second,selected=1):
        import numpy as np
        img=np.zeros((720,1280,3),np.uint8)
        reader=Mock()
        reader.words.return_value=[(first,536,319),(second,546,409)]
        def radio(g,key,box,q):
            if key=='radio' and (box[1]<350)==(selected==1):return (876,box[1]+18)
        with patch.object(dv,'scene',return_value='claim'),patch.object(dv,'energy',return_value=240), \
             patch.object(dv,'has',return_value=True),patch.object(dv,'locate',side_effect=radio):
            return dv.bill(reader,img)

    def test_live_1440p_bill_recognizes_both_checked_rows(self):
        for selected in (1,2):
            for prefix in ('×','X','x','：x',''):
                with self.subTest(selected=selected,prefix=prefix):
                    bill=self.read(f'消耗{prefix}30获取奖励','消耗×60获取2倍奖励',selected)
                    self.assertEqual(bill,Bill(240,30,selected,2))

    def test_multiplier_does_not_hide_conflicting_or_missing_fees(self):
        for amount in ('xx30','X030','￥X30','-x30','支付x30','Z30','30x','x3','x60','x'):
            with self.subTest(amount=amount):
                self.assertIsNone(self.read(f'消耗{amount}获取奖励','消耗×60获取2倍奖励'))
        for amount in ('x30','X90','X+60','USDx60','×'):
            with self.subTest(amount=amount):
                self.assertIsNone(self.read('消耗X30获取奖励',f'消耗{amount}获取2倍奖励'))


class WeeklyClaim(unittest.TestCase):
    def test_weekly_bill_accepts_single_60_tier_without_a_second_row(self):
        import numpy as np
        import daily_vision as dv
        reader=Mock()
        reader.words.return_value=[('消耗60获取奖励',540,320)]
        img=np.zeros((720,1280,3),np.uint8)
        def locate(g,key,box,q=.73):
            if key=='radio' and 300<=box[1]<=340:return (872,314)
        with patch('daily_vision.scene',return_value='claim'), \
             patch('daily_vision.energy',return_value=124), \
             patch('daily_vision.has',side_effect=lambda g,k,q=.77,box=None:False), \
             patch('daily_vision.locate',side_effect=locate):
            bill=dv.bill(reader,img)
        self.assertEqual(bill,Bill(124,60,1,1))
        self.assertEqual(Ledger(Plan(group='重案回顾',name='永恒与瞬息',budget=120)).choice(bill),1)

    def test_weekly_receipt_reads_the_single_confirm_button(self):
        import numpy as np
        import daily_vision as dv
        reader=Mock(); reader.words.return_value=[('确认',640,580)]
        img=np.zeros((720,1280,3),np.uint8)
        with patch('daily_vision.scene',return_value=''):
            self.assertEqual(dv.weekly_receipt(reader,img),(640,580))
        reader.words.return_value=[]
        with patch('daily_vision.scene',return_value=''):
            self.assertIsNone(dv.weekly_receipt(reader,img))

    def test_weekly_payout_uses_single_tier_button_then_confirms_to_detail(self):
        from daily_vision import Bill
        r=Route.__new__(Route)
        r.reader=None
        r.note=Mock()
        r.plan=Plan(group='重案回顾',name='永恒与瞬息',budget=120)
        r.book=Ledger(r.plan)
        r.click=Mock()
        r.leave_detail=Mock()
        r.stable=Mock(side_effect=[Bill(124,60,1,1),(643,650),'detail'])
        self.assertTrue(r.payout())
        self.assertEqual(r.click.call_args_list,[call(754,502),call(643,650)])
        self.assertEqual((r.book.confirmed,r.book.pending,r.book.remaining),(60,0,64))
        r.leave_detail.assert_not_called()
        # A second claim is still possible; it starts and ends on the detail page.
        r.stable=Mock(side_effect=[Bill(64,60,1,1),(643,650),'detail'])
        self.assertFalse(r.payout())
        self.assertEqual(r.click.call_args_list[-2:],[call(754,502),call(643,650)])
        self.assertEqual((r.book.confirmed,r.book.pending),(120,0))
        r.leave_detail.assert_called_once()

    def test_weekly_world_return_reselects_only_for_another_paid_round(self):
        for budget,resumed,selected in ((120,False,True),(120,False,False),(60,False,False),(120,True,False)):
            with self.subTest(budget=budget,resumed=resumed,selected=selected):
                r=Route.__new__(Route)
                r.plan=Plan(group='重案回顾',name='永恒与瞬息',budget=budget)
                r.book=Ledger(r.plan)
                r.at_detail=True
                r.reader=None
                r.note=Mock()
                r.click=Mock()
                r.leave_detail=Mock()
                r.stable=Mock(side_effect=[Bill(124,60,1,1),(643,650),'world'])
                r.select=Mock(return_value=selected)
                self.assertEqual(r.payout(resumed=resumed),selected)
                self.assertFalse(r.at_detail)
                self.assertEqual(r.select.call_count,int(budget==120 and not resumed))
                r.leave_detail.assert_not_called()
                self.assertEqual((r.book.confirmed,r.book.pending,r.book.remaining),(60,0,64))

    def test_weekly_marker_rejects_bright_patches_and_finds_crossing_trails(self):
        import cv2
        import numpy as np
        img=np.zeros((720,1280,3),np.uint8)
        white=(255,255,255)
        cv2.ellipse(img,(955,210),(180,95),0,0,360,white,-1)
        cv2.rectangle(img,(220,375),(600,480),white,-1)
        cv2.circle(img,(650,250),68,white,-1)
        cv2.ellipse(img,(400,210),(180,65),0,0,360,white,12)
        self.assertIsNone(dv.weekly_marker(img))
        img[120:300,180:600]=0
        t=np.arange(0,2*np.pi,.01)
        loop=np.column_stack((400+180*np.sin(t),210+48*np.sin(2*t))).astype(np.int32)
        cv2.polylines(img,[loop],True,white,10)
        lava=img.copy()
        lava[120:300,180:600,0]=0
        self.assertIsNone(dv.weekly_marker(lava))
        self.assertIsNotNone(dv._weekly_blob(dv.gray(img)[:592]))
        point=dv.weekly_marker(img)
        self.assertIsNotNone(point)
        self.assertAlmostEqual(point[0],400,delta=12)
        self.assertAlmostEqual(point[1],210,delta=12)
        tiny=np.zeros((720,1280,3),np.uint8)
        cv2.circle(tiny,(400,200),10,(255,255,255),-1)
        self.assertIsNone(dv.weekly_marker(tiny))

    def test_weekly_execute_reenters_detail_between_budgeted_claims(self):
        r=Route.__new__(Route)
        r.plan=Plan(group='重案回顾',name='永恒与瞬息',budget=120)
        r.book=Ledger(r.plan); r.free=0; r.reader=None
        for name in ('note','page','home','send','click','stable','attack','cam','battle',
                     'select','setup','enter','estate','gifts','battle_pass','stages','payout'):
            setattr(r,name,Mock())
        r.page.return_value='world'
        r.select.return_value=True
        r.payout.side_effect=[True,False]
        order=Mock()
        for name in ('enter','battle','payout'):
            order.attach_mock(getattr(r,name),name)
        r.execute()
        calls=[c[0] for c in order.method_calls]
        self.assertEqual(calls,['enter','battle','payout','enter','battle','payout'])

    def test_leave_detail_backs_out_to_world(self):
        r=Route.__new__(Route)
        r.frame=Mock(return_value=None); r.send=Mock(); r.wait=Mock(); r.home=Mock()
        r.page=Mock(return_value='world')
        with patch('daily.dv.navigation',side_effect=['detail','training','world']):
            r.leave_detail()
        self.assertEqual(r.send.call_args_list,[call('menu'),call('menu')])
        r.home.assert_not_called()

    def test_leave_detail_refreshes_dark_capture_before_any_more_keys(self):
        r=Route.__new__(Route)
        r.book=Mock(weekly_trial=True)
        r.reader=Mock()
        r.plan=Plan(group='重案回顾',name='告别与焚毁',budget=60)
        r.cam=Mock(method='WGC HDR')
        r.epoch=0
        r.shape=(720,1280)
        r.stamp=0
        r.valid=Mock(return_value=True)
        r.send=Mock()
        r.wait=Mock()
        r.frame=Mock(side_effect=['dim_detail','dim_world','world','world'])
        with patch('daily.clock',return_value=0), \
             patch('daily.dv.navigation',side_effect=lambda a:'world' if a=='world' else ''), \
             patch('daily.dv.weekly_returned_to_detail',side_effect=lambda v,a,name:a=='dim_detail'):
            r.leave_detail()
        r.cam.close.assert_called_once()
        r.send.assert_called_once_with('menu')
        self.assertEqual(r.frame.call_count,4)

    def test_leave_detail_does_not_press_escape_on_unknown_page(self):
        r=Route.__new__(Route)
        r.book=Mock(weekly_trial=False)
        r.cam=Mock(method='WGC')
        r.frame=Mock()
        r.send=Mock()
        r.stable=Mock(side_effect=RuntimeError('unknown'))
        with patch('daily.dv.navigation',return_value=''),self.assertRaisesRegex(RuntimeError,'unknown'):
            r.leave_detail()
        r.cam.close.assert_not_called()
        r.send.assert_not_called()
