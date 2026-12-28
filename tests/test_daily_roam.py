"""Offline route and spending limits. No desktop capture or input."""
import unittest
from unittest.mock import Mock,patch,call
import numpy as np
import daily_roam as roam
import daily_vision as dv
from daily import Route,Ledger,ObservationTimeout
from affairs import Affairs,Plan,Bill,core


class Roam(unittest.TestCase):
    def test_empty_score_crop_requires_five_aligned_tiers_and_one_distinct_score(self):
        tiers=[('城中漫游',262,159),('100',270,227),('80',269,285),('60',269,344),('40',269,401),('20',269,458)]
        reader=Mock()
        with patch.object(dv,'scene',return_value='roam'),patch.object(dv,'collected',return_value=False) as collected:
            for score in (0,20,100):
                reader.words.side_effect=[[],[(str(score),249,543)]+tiers,[]]
                self.assertEqual(roam.tasks(None,reader).score,score)
            for column in (tiers,tiers+[('0',249,543)]*2,tiers+[('0',269,458)],
                           tiers+[('O',249,543)],tiers+[('10',200,543)],
                           tiers[:-1]+[('0',249,543)],tiers[:-1]+[('80',269,458),('0',249,543)],
                           [('历练',262,159)]+tiers[1:]+[('0',249,543)]):
                reader.words.side_effect=[[],column]
                self.assertEqual(roam.tasks(None,reader).score,-1)
            reader.words.side_effect=[[('0',249,543),('20',269,531)]]
            self.assertEqual(roam.tasks(None,reader).score,-1)
            collected.side_effect=lambda frame,tier:tier==20
            reader.words.side_effect=[[],tiers+[('0',249,543)]]
            self.assertEqual(roam.tasks(None,reader).score,-1)

    def test_scrolling_can_ignore_unrelated_text_noise_but_not_progress_or_movement(self):
        a=roam.parse_rows(20,[('登录游戏',413,224),('累计消耗150点精力',433,335),('进度30/150',417,383)],[])
        b=roam.parse_rows(20,[('登录游',413,225),('累计消耗150点精力',434,338),('进度30/150',417,385)],[])
        self.assertNotEqual(a,b)
        self.assertTrue(roam.same_tasks(a,b))
        for page in (roam.Tasks(40,b.entries,(),b.position),
                     roam.Tasks(20,(('energy',60),),(),b.position),
                     roam.Tasks(20,b.entries,(1028,340),b.position),
                     roam.Tasks(20,b.entries,(),tuple((s,y+6) for s,y in b.position)),
                     roam.Tasks(20,b.entries,(),())):
            self.assertFalse(roam.same_tasks(a,page))

    def test_unstable_optional_list_cannot_restart_or_spend(self):
        r=Mock(plan=dv.Plan(),book=Ledger(dv.Plan()))
        r.collect_tiers.return_value=False
        r.stable.side_effect=ObservationTimeout('城中漫游任务列表未稳定')
        with patch.object(roam,'run_coffee') as coffee,patch.object(roam,'use_food') as food:
            self.assertFalse(Route.gifts(r))
            coffee.assert_not_called()
            food.assert_not_called()
            r.home.assert_called_once()
            r.todo.assert_called_once_with('roam')
            r.click.assert_not_called()
            r.send.assert_not_called()
            self.assertIn('不追加消耗',str(r.note.call_args_list))
            self.assertEqual((r.book.confirmed,r.book.leisure,r.book.item_used),(0,0,False))
            r.stable.side_effect=roam.ReviewRequired('窗口已变化')
            with self.assertRaises(roam.ReviewRequired):Route.gifts(r)

    def test_daily_coffee_preserves_background_and_cursor_options(self):
        route=Mock(plan=dv.Plan(background=True,cursor_sync=False))
        with (patch('coffee.core.load_config'),patch('coffee.Bridge') as bridge,
              patch('affairs.CafeBot'),patch('affairs.Affairs') as affairs):
            affairs.return_value.wait.return_value=('world',None)
            affairs.return_value.spent=0
            roam.run_coffee(route)
            self.assertIs(affairs.call_args.kwargs['capture_hud'],bridge.return_value.raw)
            self.assertTrue(bridge.call_args.args[3])
            self.assertFalse(bridge.call_args.kwargs['cursor_sync'])
            bridge.return_value.close.assert_called_once()

    def test_daily_coffee_rechecks_menu_before_closing_and_after_cursor_wait(self):
        from tests.test_coffee_entry import scene
        menu=scene('cafe','daily','start','lesson')
        changed=scene('complete','claim','chest')
        for current in (menu,changed):
            with self.subTest(changed=current is changed),patch('coffee.core.load_config'), \
                 patch('coffee.Bridge') as bridge,patch('affairs.CafeBot'),patch('affairs.Affairs') as task:
                route=Mock(plan=dv.Plan(background=True,cursor_sync=True))
                task.return_value.wait.return_value=('daily',menu)
                task.return_value.spent=0
                b=bridge.return_value
                b.config.baseline=(1280,720)
                b.grab.side_effect=[current,changed]
                if current is changed:
                    with self.assertRaisesRegex(RuntimeError,'营业菜单状态变化'):
                        roam.run_coffee(route)
                    b.click.assert_not_called()
                else:
                    def click(point,*,entry_check):
                        self.assertEqual(point,(1230,42))
                        self.assertFalse(entry_check())
                    b.click.side_effect=click
                    roam.run_coffee(route)
                    b.click.assert_called_once()

    def test_rows_do_not_mix_progress(self):
        rows=[('累计消耗150点精力',434,225),('进度0/150',410,273),
              ('使用任意1个消耗品',435,337),('进度0/1',410,385),
              ('累计消耗10点空闲行程',445,445),('进度10/10',415,493)]
        a=roam.parse_rows(80,rows,[('前往',1028,245),('前往',1028,358)])
        self.assertEqual(dict(a.entries),dict(energy=0,item=0,leisure=10))
        self.assertEqual(a.go,(1028,360))
        for bad in ([('前往',1028,245)],[('领取',1028,358)],[('前往',937,358)]):
            self.assertFalse(roam.parse_rows(80,rows,bad).go)
        rows[3]=('进度1/1',410,385)
        self.assertFalse(roam.parse_rows(80,rows,[('前往',1028,358)]).go)
        self.assertFalse(roam.parse_rows(80,rows[:3]+rows[4:],[]).go)

    def test_collect_only_ready_activity_rows(self):
        a=np.zeros((720,1280,3),np.uint8)
        for key in ('roam','todo','levels','roam_pts','roam_claim'):
            x,y=dv.T['xy_'+key]
            t=dv.T[key]
            h,w=t.shape
            a[y:y+h,x:x+w]=t[:,:,None]
        reader=Mock()
        reader.words.return_value=[('登录游戏',397,223),('进度1/1',408,271)]
        self.assertEqual(roam.finished_task(a,reader),('登录游戏',1028,244))
        for val in ('进度0/1','进度120/150','1/1'):
            reader.words.return_value=[('登录游戏',397,223),(val,408,271)]
            self.assertIsNone(roam.finished_task(a,reader))
        a[224:270,990:1066]=0
        self.assertEqual(roam.finished_task(a,reader),())

    def test_collect_completed_tasks_before_gifts(self):
        r=Mock()
        r.stable.side_effect=[('登录游戏',1028,244),(),(20,219,459),True,'complete']
        self.assertTrue(Route.collect_tiers(r))
        self.assertEqual(r.click.call_args_list,[call(1028,244),call(219,459)])

    def test_guard_conditions(self):
        for score,energy,leisure,expected in ((0,0,0,True),(99,149,9,True),(100,0,0,False),
                (240,0,0,False),(80,150,0,False),(60,0,10,False),(-1,0,0,False)):
            self.assertEqual(roam.needs_coffee(score,dict(energy=energy,leisure=leisure)),expected)
        self.assertFalse(roam.needs_coffee(80,dict(energy=60)))

    def test_scrolled_tasks(self):
        r=Mock()
        r.stable.side_effect=[roam.Tasks(60,(('energy',90),),(),('a',)),
                              roam.Tasks(60,(('leisure',0),),(),('b',))]
        self.assertEqual(roam.next_task(r,True,True),'coffee')
        r.send.assert_called_once()
        r.click.assert_not_called()

    def test_priority_and_finish_even_below_100(self):
        plan=dv.Plan(estate=True,budget=60)
        r=Mock(plan=plan,free=0,book=Ledger(plan))
        r.page.return_value='world'
        r.select.return_value=False
        Route.execute(r)
        self.assertEqual([c[0] for c in r.method_calls if c[0] not in ('page','setup')],
                         ['select','estate','gifts','battle_pass','stages','attack.release','cam.close'])
        r.gifts.assert_called_once_with()

    def test_no_optional_spending_after_training_target(self):
        for spent in (150,180,210):
            plan=dv.Plan(budget=210)
            r=Mock(plan=plan,book=Ledger(plan))
            r.book.confirmed=spent
            r.collect_tiers.return_value=False
            with patch.object(roam,'next_task') as optional:
                Route.gifts(r)
                optional.assert_not_called()
            r.collect_tiers.assert_called_once()
            r.home.assert_called_once()

    def test_food_also_requires_verified_energy_shortfall(self):
        for energy,expect in ((150,''),(None,''),(120,'item')):
            entries=(('item',0),) if energy is None else (('item',0),('energy',energy))
            r=Mock()
            r.stable.return_value=roam.Tasks(80,entries,(1028,360),('a',))
            self.assertEqual(roam.next_task(r,True,True),expect)
            self.assertEqual(r.click.called,expect=='item')

    def test_checked_100_no_extra(self):
        r=Mock(plan=dv.Plan(),book=Ledger(dv.Plan()))
        r.collect_tiers.return_value=True
        with patch('daily_roam.run_coffee') as coffee,patch('daily_roam.use_food') as food:
            self.assertTrue(Route.gifts(r))
            coffee.assert_not_called()
            food.assert_not_called()
            r.todo.assert_called_once_with('roam')

    def test_blocked_optional_cafe_goes_home_without_resetting_daily(self):
        from affairs import CafeHubBlocked
        r=Mock(plan=dv.Plan(),book=Ledger(dv.Plan()))
        r.collect_tiers.return_value=False
        with patch('daily_roam.next_task',side_effect=['coffee','']) as next_task, \
             patch('daily_roam.run_coffee',side_effect=CafeHubBlocked('万能事务')) as coffee:
            self.assertFalse(Route.gifts(r))
            r.takeover.assert_called_once_with('city_activity')
            coffee.assert_called_once()
            self.assertEqual(next_task.call_args_list,[call(r,True,True),call(r,False,True)])
            self.assertEqual(r.book.leisure,0)

    def test_oscillating_rows_end_early(self):
        r=Mock()
        r.stable.side_effect=[roam.Tasks(50,(),(),(i,)) for i in (1,2,1,2,1)]
        self.assertEqual(roam.next_task(r,True,True),'')
        self.assertEqual(r.send.call_count,4)

    def test_once_each_and_recheck(self):
        r=Mock(plan=dv.Plan(),book=Ledger(dv.Plan()))
        r.collect_tiers.return_value=False
        with patch('daily_roam.next_task',side_effect=['coffee','item']) as next_task, \
             patch('daily_roam.run_coffee',return_value=10) as coffee,patch('daily_roam.use_food') as food:
            self.assertFalse(Route.gifts(r))
            coffee.assert_called_once()
            food.assert_called_once()
            self.assertEqual(next_task.call_args_list,[call(r,True,True),call(r,False,True)])
            self.assertEqual(r.collect_tiers.call_count,3)
            self.assertEqual((r.book.leisure,r.book.confirmed),(10,0))

    def test_green_rarity_ignores_badge(self):
        img=np.zeros((720,1280,3),np.uint8)
        for x,bgr in [(76,(142,79,135)),(172,(134,100,68)),(268,(71,92,49)),(364,(71,92,49))]:
            img[159:168,x-35:x+27]=bgr
        img[87:106,36:55]=(16,190,30)
        self.assertEqual(list(roam.green_food(img)),[(268,135),(364,135)])
        with patch.object(roam,'in_bag',return_value=True),patch.object(roam,'stack_size',side_effect=[3,9,3,None]):
            self.assertEqual(roam.choose_food(img,None)[:3],(364,135,9))
            self.assertFalse(roam.choose_food(img,None))

    def test_confirm_once_then_cancel(self):
        r=Mock()
        r.stable.side_effect=[(364,245,9,False,6),'粗糙燕麦棒',((524,480),(752,480)),(524,480),True,True]
        roam.use_food(r)
        self.assertEqual(r.click.call_args_list,[call(364,245),call(1108,659),call(752,480),call(524,480)])
        r.home.assert_called_once_with()
        r.reset_mock()
        r.stable.side_effect=[(364,245,9,True,6),'粗糙燕麦棒',((524,480),(752,480)),RuntimeError('unknown')]
        with self.assertRaises(RuntimeError):roam.use_food(r)
        self.assertEqual(r.click.call_args_list,[call(1108,659),call(752,480)])

    def test_daily_peak_accepts_full_six_shares_and_caps_sixteen(self):
        for count,cost in ((6,12),(11,22),(15,30),(16,30)):
            t=Affairs(Mock(),Mock(),Mock(),Plan('peak',1,30,daily_activity=True),Mock())
            t.bridge.stop.wait.return_value=False
            t.read_bill=Mock(side_effect=[Bill(300,n,count,2*n,n*2000,True) for n in range(count,0,-1)])
            t.pay_and_verify=Mock(return_value=300-cost)
            with patch('affairs.click720') as click:
                self.assertEqual(t.collect(),300-cost)
                self.assertEqual(t.spent,cost)
                self.assertEqual(click.call_count,1+max(count-15,0))
                self.assertEqual(t.pay_and_verify.call_args.args[0].cost,cost)

    def test_peak_adjustment_honors_stop_before_any_debit(self):
        t=Affairs(Mock(),Mock(),Mock(),Plan('peak',1,10,True),Mock())
        t.bridge.stop.wait.return_value=True
        t.read_bill=Mock(return_value=Bill(80,6,8,12,12000,True))
        t.pay_and_verify=Mock()
        with patch('affairs.click720') as click,self.assertRaises(core.AbortRequested):
            t.collect()
        self.assertEqual([c.args[1:] for c in click.call_args_list],[(530,350)])
        t.pay_and_verify.assert_not_called()

    def test_exact_peak_bill(self):
        for mode,n,b in [('peak',2,10),('daily',1,10),('peak',1,20)]:
            with self.assertRaises(ValueError):Plan(mode,n,b,True)
        t=Affairs(Mock(),Mock(),Mock(),Plan('peak',1,10,True),Mock())
        t.bridge.stop.wait.return_value=False
        self.assertEqual(t.minimum,10)
        t.read_bill=Mock(side_effect=[Bill(80,n,8,2*n,n*2000,True) for n in (8,7,6,5)])
        with patch('affairs.click720') as click,patch('affairs.color720'),patch('affairs.gray720'), \
             patch('affairs.screen_name',return_value='receipt'),patch('affairs.digits',return_value='10000'), \
             patch('affairs.balance',return_value=70):
            self.assertEqual(t.collect(),70)
        self.assertEqual([c.args[1:] for c in click.call_args_list],[(530,350)]*3+[(864,660),(469,660)])
        self.assertEqual((t.spent,t.done),(10,1))

    def test_never_underpay_or_reuse_existing_claim(self):
        t=Affairs(Mock(),Mock(),Mock(),Plan('peak',1,10,True),Mock())
        for b in (Bill(80,4,4,8,8000,True),Bill(9,5,5,10,10000,True),Bill(80,5,5,10,12000,True)):
            t.read_bill=Mock(return_value=b)
            with self.assertRaises(core.BotError):t.collect()
        t.enter=Mock(return_value='claim')
        with self.assertRaises(core.BotError):t.run()
        t.bridge.click.assert_not_called()
