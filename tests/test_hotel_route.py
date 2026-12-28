"""Offline tests use only the bundled anonymous UI patches. No Win32 input."""
import unittest
from unittest.mock import Mock, patch
import cv2
import numpy as np

from hotel_route import Route, T
from hotel import Hotel, Entry
from hotel_setup import TIERS, level_info, migrate_hotel, recommended_row, team_matches
from actions import DEFAULTS


def put(g,key,dx=0,dy=0):
    x,y=T['xy_'+key]
    h,w=T[key].shape
    g[y+dy:y+dy+h,x+dx:x+dx+w]=T[key]


def draw(*keys):
    g=np.zeros((720,1280),np.uint8)
    for key in keys:put(g,key)
    return g


class TestRoute(unittest.TestCase):
    def setUp(self):
        self.route=Route()
        self.clock=0.

    def action(self,g,stage=''):
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        result=[]
        for _ in range(2):
            self.clock+=.3
            step=self.route.observe(img,g,stage,self.clock)
            if step and step.action:
                self.route.record(step.action,self.clock)
                result.append((step.action,step.point))
        return result

    def test_hidden_title_needs_all_shortcuts_and_matching_viewer(self):
        from hotel import obscured_cards
        v=Mock()
        for stage,keys,label in (('cards',('one','two','three'),'查看催化剂'),
                                 ('gift',('gift1','gift2','gift3'),'查看礼宾卡')):
            g=draw(*keys)
            v.words.return_value=[(label,940,41),('简述',1012,40)]
            self.assertEqual(obscured_cards(v,g,g),stage)
            self.assertFalse(obscured_cards(v,g,draw(*keys[:2])))
            self.assertFalse(obscured_cards(v,g,draw('ok')))
            v.words.return_value=[('查看详情',940,41),('简述',1012,40)]
            self.assertFalse(obscured_cards(v,g,g))

    def test_door_objective_on_bright_wallpaper(self):
        from hotel import door_objective
        v=Mock()
        v.words.return_value=[('选择一扇进入下一房间',128,204)]
        with patch('hotel.score',return_value=.81):
            self.assertTrue(door_objective(v,None,None))
        with patch('hotel.score',return_value=.60):
            self.assertFalse(door_objective(v,None,None))

    def test_select_only_on_card_pages(self):
        # No blind clicks before the shortcut row is visible.
        g=draw()
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        for stage in ('shop','buy','result',''):
            route=Route()
            for t in (0.,.3):
                seen=route.observe(img,g,stage,t)
                self.assertFalse(seen and seen.action)
        for stage in ('cards','gift'):
            route=Route()
            route.observe(img,g,stage,0.)
            step=route.observe(img,g,stage,.3)
            self.assertFalse(step.action)

    def test_background_cards_require_hotkeys_then_lit_confirmation(self):
        self.route.background=True
        for stage,keys in [('cards',('one','two','three')),('gift',('gift1','gift2','gift3'))]:
            self.assertFalse(self.action(draw(),stage))
            self.assertEqual(self.action(draw(*keys),stage),[('hotel_card',(1280,444))])
            self.clock+=.6
            self.assertFalse(self.action(draw(),stage))
            g=draw(*keys,'ok')
            x,y=T['xy_ok']
            g[y:y+22,x-45:x-7]=225
            self.assertEqual(self.action(g,stage),[('F',(1280,444))])
            self.clock+=3.1

    def test_card_cycle_spans_both_pages_then_stops(self):
        # The counter resets only when leaving card pages.
        from hotel_route import CARD_ROUNDS
        route=Route()
        t=0.
        clicks=fs=0
        for _ in range(CARD_ROUNDS*40):
            g=draw('one','two','three') if fs%2==0 else draw('gift1','gift2','gift3')
            if clicks>fs:
                put(g,'ok')
                g[647:669,1067:1105]=225
            img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
            step=route.observe(img,g,'cards' if fs%2==0 else 'gift',t)
            if step.action=='hotel_card':clicks+=1;route.record(step.action,t)
            elif step.action=='F':fs+=1;route.record('F',t)
            elif '请手动处理' in step.label:break
            t+=.1
        self.assertEqual(clicks,CARD_ROUNDS)
        self.assertEqual(fs,CARD_ROUNDS)
        self.assertEqual(route.card_rounds,CARD_ROUNDS)
        self.assertFalse(route.observe(img,g,'cards',t).action)
        route.observe(img,g,'doors',t)
        self.assertEqual(route.card_rounds,0)

    def test_recast_needs_the_arrow_and_enabled_button(self):
        g=draw('recast','recast_hint')
        g[646:670,1066:1106]=220
        put(g,'recast_ok')
        self.assertFalse(self.action(g,'cards'))
        put(g,'recast_arrow')
        self.assertFalse(self.action(g,'shop'))
        self.assertEqual(self.action(g,'cards'),[('click',(2290,1318))])
        self.assertFalse(self.action(g,'cards'))

    def test_background_hotel_setup_and_room_actions(self):
        from worker import Worker
        from simple_combat import Step
        from vision import Seen
        pic=np.zeros((720,1280,3),np.uint8)
        for auto,bg in ((True,True),(False,True),(False,False)):
            worker=Worker()
            worker.configure(dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,
                                  auto_combat=auto,background=bg),True)
            counter=iter(range(4))
            with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
                  patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
                  patch('worker.read_only',return_value=False),patch('worker.perform') as foreground,
                  patch('worker.background_input') as send,patch('worker.Setup') as setup,
                  patch.object(worker.exit,'wait',side_effect=lambda _:next(counter,4)==4),
                  patch('worker.Guard.observe',return_value=None),
                  patch('worker.verified_this_run',return_value=False),
                  patch('worker.Hotel.observe',return_value=Seen('希尔伯特旅馆 · 开启战斗','F')),
                  patch('worker.Hotel.record')):
                win.GetForegroundWindow.return_value=2
                win.IsIconic.return_value=False
                cam.return_value.grab.return_value=pic
                setup.return_value.ready=False
                setup.return_value.observe.return_value=setup.return_value.propose.return_value=Step('打开游戏菜单','menu')
                worker.loop()
                foreground.assert_not_called()
                if bg:
                    self.assertEqual(send.call_args.args[1],'menu' if auto else 'F')
                    self.assertTrue(send.call_args.args[3]['background'])
                else:send.assert_not_called()

    def test_checked_state_survives_restart(self):
        # 简化模式核对只在切换窗口或重新开始后重做，暂停再恢复不重做。
        from worker import Worker
        w=Worker()
        cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,auto_combat=True)
        w.configure(cfg,True)
        w.checked=1
        w.configure(cfg,False)
        w.configure(cfg,True)
        self.assertEqual(w.checked,1)
        w.configure(dict(cfg,auto_combat=False),True)
        self.assertIsNone(w.checked)

    def test_click_delay_and_duplicate_suppression(self):
        # Normal clicks still honour click_ms; card actions use their own delays.
        from hotel_route import CARD_PICK_DELAY, CARD_F_DELAY
        g=draw()
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        route=Route()
        # Card actions force the fixed delay regardless of click_ms.
        route.pending='card_pick'
        route.record('click',1.0)
        self.assertAlmostEqual(route.until,1.0+CARD_PICK_DELAY)
        route.pending='card_f'
        route.record('F',2.0)
        self.assertAlmostEqual(route.until,2.0+CARD_F_DELAY)

    def test_recast_wait_also_times_out(self):
        g=draw('recast','recast_hint')
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        self.assertIn('等待重塑结束',self.route.observe(img,g,'cards',0).label)
        self.assertIn('已停滞，请手动处理',self.route.observe(img,g,'cards',3.0).label)

    def test_ignored_key_rechecks_then_clicks_card_not_refresh_or_disabled_confirm(self):
        for bg in (False,True):
            self.route=Route()
            self.route.background=bg
            g=draw('one','two','three')
            self.assertEqual(self.action(g,'cards'),[('hotel_card',(1280,444))])
            self.clock+=.6
            self.assertEqual(self.action(g,'cards'),[('click',(1280,444))])
            self.clock+=.6
            put(g,'ok')
            g[647:669,1067:1105]=225
            self.assertEqual(self.action(g,'cards'),[('F',(1280,444))])
            self.clock+=3.1
            self.assertEqual(self.action(g,'cards'),[('click',(2286,1318))])

    def test_card_recheck_cancels_on_manual_pick_refresh_or_lost_row(self):
        from hotel_route import same_card_view
        g=draw('one','two','three')
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        self.assertTrue(same_card_view(img,img,'cards',False))
        self.assertFalse(same_card_view(img,img,'gift',False))
        changed=img.copy()
        changed[280:320,570:710]=255
        self.assertFalse(same_card_view(img,changed,'cards',False))
        put(g,'ok')
        g[647:669,1067:1105]=225
        picked=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        self.assertFalse(same_card_view(img,picked,'cards',False))
        self.assertTrue(same_card_view(picked,picked,'cards',True))
        self.assertFalse(same_card_view(picked,img,'cards',True))

    def test_room_transition_and_focus(self):
        with patch('hotel_route.doorway',return_value=('normal',640,86)) as marker:
            g=draw('floor6')
            self.assertEqual(self.action(g,'doors'),[('walk',(1280,172))])
            marker.return_value=('final',640,98)
            self.assertFalse(self.action(g,'doors'))
            self.assertEqual(self.action(draw('floor7'),'doors'),[('walk',(1280,196))])
            self.route.interrupt()
            marker.return_value=None
            self.assertFalse(self.action(draw('floor7'),'doors'))
            self.assertFalse(self.action(draw(),'doors'))


class HotelGrapple(unittest.TestCase):
    def setUp(self):
        self.r=Route()
        self.r.grapple_enabled=True
        self.img=cv2.cvtColor(draw('floor5'),cv2.COLOR_GRAY2BGR)
        self.img[155:171,620:662]=T['grapple_key'][:,:,None]
        diamond=self.img[184:217,624:657]
        diamond[:]=T['grapple_target'][:,:,None]
        diamond[:]=cv2.add(diamond,(100,0,40,0))
        self.door=patch('hotel_route.doorway',return_value=('normal',610,250))
        self.find=self.door.start()
        self.addCleanup(self.door.stop)

    def see(self,t,stage='doors'):
        g=cv2.cvtColor(self.img,cv2.COLOR_BGR2GRAY)
        return self.r.observe(self.img,g,stage,t)

    def test_dispatch_checks_live_hook_against_original_point(self):
        from worker import same_grapple_view
        from unittest.mock import Mock
        target=self.find.return_value
        reader=Mock()
        reader.words.return_value=[]
        self.assertTrue(same_grapple_view(self.img,target,(1280,400),reader))
        self.assertFalse(same_grapple_view(self.img,None,(1280,400),reader))
        self.assertFalse(same_grapple_view(self.img,target,(1190,400),reader))
        self.assertFalse(same_grapple_view(self.img,target,(1280,400),None))
        for overlap in ('F',632,375),('恢复生命值',744,376):
            reader.words.return_value=[overlap]
            self.assertFalse(same_grapple_view(self.img,target,(1280,400),reader))
        reader.words.return_value=[]
        self.img[155:171,620:662]=0
        self.assertFalse(same_grapple_view(self.img,target,(1280,400),reader))

    def test_grapple_requires_active_key_and_no_other_interaction(self):
        from hotel import T as hud
        from hotel_route import grapple_prompt
        def detect(img):
            return grapple_prompt(img,cv2.cvtColor(img,cv2.COLOR_BGR2GRAY),self.find.return_value)
        self.assertEqual(detect(self.img),(640,200))
        with patch('hotel_route.interaction_label',return_value='G'):
            self.assertIsNone(detect(self.img))
        for box in ((155,171,620,662),(184,217,624,657),(155,171,620,635)):
            y,b,x,r=box
            partial=self.img.copy()
            partial[y:b,x:r]=0
            self.assertIsNone(detect(partial))
        x,y=hud['xy_key']
        h,w=hud['key'].shape
        self.img[y:y+h,x:x+w]=hud['key'][:,:,None]
        self.assertIsNone(detect(self.img))

    def test_grapple_vetoes_and_walking_fallback(self):
        for state in ('off','shop_exit','no_door','near'):
            self.r=Route()
            self.r.grapple_enabled=state!='off'
            self.find.return_value={'no_door':None,'near':('normal',610,128)}.get(state,('normal',610,250))
            for t in (0.,.3):
                step=self.see(t,'shop_exit' if state=='shop_exit' else 'doors')
                self.assertNotEqual(step.action,'F')
            if state=='off':self.assertEqual(step.action,'walk')

    def test_grapple_accepts_two_stable_observations_with_slow_ocr(self):
        self.assertFalse(self.see(0.).action)
        self.assertEqual(self.see(1.922).action,'F')

    def test_grapple_rechecks_target_and_does_not_spam_on_failed_send(self):
        self.assertFalse(self.see(0.).action)
        self.find.return_value=('normal',460,246)
        self.assertFalse(self.see(.2).action)
        self.assertFalse(self.see(3.).action)
        self.assertEqual(self.see(3.2).action,'F')
        self.assertEqual(self.r.pending,'grapple')
        # Worker discarded the action. No successful record() or landing.
        self.r.interrupt()
        with patch('hotel_route.floor_number',side_effect=[4,5,5]):
            for t in (3.4,3.6,3.8):
                step=self.see(t)
                self.assertNotEqual(step.action,'F')
        self.assertEqual(step.action,'turn_left')

    def test_landing_camera_drift_does_not_use_up_alignment_attempts(self):
        self.r.background=True
        self.see(0.)
        self.assertEqual(self.see(.2).action,'F')
        self.r.record('F',.2)
        for t,x,y in ((1.2,790,320),(1.7,693,297),(2.6,922,176),(2.8,961,151),(3.,977,140)):
            self.find.return_value=('normal',x,y)
            self.assertFalse(self.see(t).action)
        self.assertFalse(self.see(3.2).action)
        self.assertEqual(self.see(3.4).action,'right')
        self.assertEqual(self.r.stalls,0)

    def test_background_landing_offscreen_uses_only_bounded_strafes(self):
        self.r.background=True
        self.find.return_value=('normal',420,243)
        self.see(0.)
        self.assertEqual(self.see(.3).action,'F')
        self.r.record('F',.3)
        self.find.return_value=None
        for t in (2.8,3.6,4.4):
            self.assertFalse(self.see(t).action)
            self.assertEqual(self.see(t+.2).action,'left')
            self.r.record('left',t+.2)
        self.assertFalse(self.r.grapple_side)
        self.assertFalse(self.see(5.4).action)
        self.assertFalse(self.see(5.6).action)

    def test_grapple_reacquires_door_on_landing(self):
        for x,side in ((420,'left'),(870,'right')):
            self.r=Route()
            self.r.grapple_enabled=True
            self.find.return_value=('normal',x,243)
            self.assertFalse(self.see(0.).action)
            self.assertEqual(self.see(.3).action,'F')
            self.r.cross_until=8.
            self.r.record('F',.3)
            self.assertEqual(self.r.cross_until,0.)
            self.find.return_value=None
            self.assertFalse(self.see(1.).action)
            self.assertFalse(self.see(2.7).action)
            turn=self.see(2.9)
            self.assertEqual(turn.action,'turn_'+side)
            self.r.record(turn.action,2.9)
            self.assertFalse(self.see(3.2).action)
            self.find.return_value=('normal',610,250)
            self.assertFalse(self.see(3.4).action)
            self.assertFalse(self.see(3.6).action)
            self.assertEqual(self.see(3.8).action,'walk')


class HotelRecovery(unittest.TestCase):
    def test_failure_never_clicks_checkout_or_retry(self):
        from hotel import defeat_page
        img=np.zeros((720,1280,3),np.uint8)
        v=Mock()
        buttons=[('终止并结算',471,659),('重新挑战',809,659)]
        v.words.return_value=buttons+[('战斗失败',640,161)]
        h=Hotel()
        with patch('hotel.room_objective',return_value=''):
            result=h.observe(img,None,v,dict(hotel_start=True,hotel_route=True),10)
        self.assertTrue(h.checkout.halted)
        self.assertFalse(result.action)
        self.assertIn('未结算',result.label)
        v.words.return_value=buttons
        self.assertFalse(defeat_page(v,img))
        v.words.return_value=[('退出',530,659),('重新挑战',751,659),('战斗失败',640,161)]
        self.assertFalse(defeat_page(v,img))

    def setUp(self):
        from unittest.mock import Mock
        self.reader=Mock()
        self.reader.words.return_value=[]
        self.g=draw()
        self.img=cv2.cvtColor(self.g,cv2.COLOR_GRAY2BGR)
        self.hotel=Hotel()
        self.cfg=dict(DEFAULTS,hotel=True,hotel_route=True,hotel_start=True)

    def observe(self,now,battle=None):
        return self.hotel.observe(self.img,battle,self.reader,self.cfg,now)

    def test_floor_fraction_beats_first_digit(self):
        from hotel_route import floor_number
        for value,expect in [('9/12',9),('10/12',10),('11/12',11),('12/12',12),
                             ('8/8',8),('9/8',None),('0/12',None),('11/1',None)]:
            self.reader.words.return_value=[(value,56,110)]
            self.assertEqual(floor_number(draw('floor1'),self.img,self.reader),expect)

    def test_bar_light_and_chest_are_different(self):
        from hotel import door_objective
        with patch('hotel.score',return_value=.708):
            for title,expected in [('选择一扇门进入下房间',True),('选择一扇门进洁房间',True),
                                   ('选择房间',False),('领取奖励',False),('宝箱',False)]:
                self.reader.words.return_value=[(title,129,203)]
                self.assertEqual(door_objective(self.reader,self.img,self.g),expected)

    def test_shop_sign_obscures_door_objective_prefix(self):
        import hotel
        for key in ('doors','progress','level','exit','key'):
            x,y=hotel.T['xy_'+key]
            t=hotel.T[key]
            h,w=t.shape
            self.g[y:y+h,x:x+w]=t
        self.g[194:215,53:131]=80
        self.assertEqual(hotel.room(self.g),'lobby')
        self.reader.words.return_value=[('选舍店进入下一房间',124,206)]
        self.assertTrue(hotel.door_objective(self.reader,self.img,self.g))
        for key in ('level','exit'):
            g=self.g.copy()
            x,y=hotel.T['xy_'+key]
            h,w=hotel.T[key].shape
            g[y:y+h,x:x+w]=0
            self.assertFalse(hotel.door_objective(self.reader,self.img,g))
        with patch('hotel.timed_battle',return_value='battle'):
            self.assertFalse(hotel.door_objective(self.reader,self.img,self.g))
        self.reader.words.return_value=[('恢复生命值',124,206)]
        self.assertFalse(hotel.door_objective(self.reader,self.img,self.g))

    def test_background_healing_table_backoff_is_confirmed_and_bounded(self):
        for target in (None,('normal',362,216)):
            r=Route()
            r.background=True
            g=draw('floor3')
            g[230:430,820:1210]=95
            def observe(t,prompt='恢复生命值'):
                # Live avatar animation, static side walls. A duplicated WGC
                # frame cannot authorize a strafe or a backward correction.
                g[285:350,550:610]=40+int(t*100)%120
                self.reader.words.side_effect=lambda img,x,*_: (
                    [('10/12',61,111)] if x==19 else [(prompt,742,376)] if x==640 else [])
                return r.observe(self.img,g,'doors',t,self.reader).action
            with patch.object(r,'find_door',return_value=target):
                moves=('turn_left','turn_left','left','left') if target else (
                    'turn_right','turn_right','left','turn_right','turn_right')
                for i,move in enumerate(moves):
                    self.assertFalse(observe(i))
                    self.assertEqual(observe(i+.15),move)
                    r.record(move,i+.15)
                self.assertFalse(observe(6))
                self.assertFalse(observe(6.2,'购买'))
                self.assertFalse(observe(6.4))
                self.assertEqual(observe(6.6),'back')
                r.record('back',6.6)
                for i in range(8,22):
                    action=observe(i)
                    self.assertIn(action,('','turn_right','left'))
                    if action:r.record(action,i)
            with patch.object(r,'find_door',return_value=('normal',610,185)):
                self.assertFalse(observe(23))
                self.assertEqual(observe(23.2),'walk')

    def test_no_card_selection_on_roster_or_chest(self):
        for i,text in enumerate(('选择角色','选择办理入住的房间','领取奖励','选择宝箱')):
            self.reader.words.return_value=[(text,100,42)]
            for n in range(3):
                self.assertFalse(self.observe(i*4+n).action)

    def test_no_stale_f_after_card_page(self):
        r=self.hotel.route
        r.pending='card_pick'
        r.record('click',1)
        for stage in ('','lobby','buy','shop','result'):
            seen=r.observe(self.img,self.g,stage,2)
            self.assertFalse(seen and seen.action)
            self.assertFalse(r.card_action)

    def test_final_objective_stops_before_interaction(self):
        self.cfg['hotel_return']=False
        with patch('hotel.room',return_value='lobby'),patch('daily_vision.prompt',return_value=True):
            for progress in ('5/12','12/12','8/8'):
                self.reader.words.side_effect=lambda img,x,*a: [(progress if x==19 else '交互后结算本局',100,203)]
                for i in (1,2):
                    seen=self.observe(i*.2)
                    self.assertFalse(seen.action)
                    self.assertTrue(self.hotel.attack_blocked)
                    self.assertEqual(self.hotel.result_hits,0 if progress=='5/12' else i)
                self.hotel.interrupt()
                self.assertFalse(self.hotel.checkout.phase)
            self.reader.words.side_effect=lambda img,x,*a: [('12/12' if x==19 else '消耗精力换取奖励',120,223)]
            self.assertFalse(self.observe(.6).action)
            self.assertEqual(self.hotel.result_hits,0)

    def test_reward_page_preempts_card_and_entry(self):
        with patch('daily_vision.has',return_value=True):
            self.reader.words.return_value=[('催化剂选择',100,45)]
            for t in (0.,.3,.6):
                self.assertFalse(self.observe(t).action)
                self.assertTrue(self.hotel.reward_page)
                self.assertTrue(self.hotel.attack_blocked)

    def test_bonus_card_requires_title_and_close_hint(self):
        from hotel import card_notice
        close=[('点击空白处关闭',640,593)]
        for text,footer,result in [('获得礼宾卡',close,True),('获得纪念品',close,True),
                                   ('获得纪念品',[],False),('住宿激励',close,False),
                                   ('获得礼宾卡',[],False),('获得奖励',close,False)]:
            self.reader.words.side_effect=[[(text,652,41)],footer]
            self.assertEqual(card_notice(self.reader,self.img),result)
        r=self.hotel.route
        for i in range(3):
            for t in (i*2,i*2+.25):s=r.observe(self.img,self.g,'card_notice',t)
            self.assertEqual((s.action,s.point),('click',(1280,1186)))
            r.record('click',t)
        for t in (7.,8.):self.assertFalse(r.observe(self.img,self.g,'card_notice',t).action)

    def test_shop_and_chest_only_walk_towards_door(self):
        for stage in ('doors','shop_exit'):
            r=Route()
            with patch('hotel_route.doorway',return_value=('normal',610,155)):
                for t in (0,.4):s=r.observe(self.img,draw('floor5'),stage,t)
                self.assertEqual(s.action,'walk')
            self.assertIsNone(r.observe(self.img,self.g,'buy',1))

    def test_hook_over_supply_door_rechecks_caption_and_merchant(self):
        from hotel_route import doorway
        g=draw()
        g[174:196,543:565]=cv2.resize(T['supply'],(22,22))
        g[174:177,543:558]=245  # hook overlaps the crest
        g[200:220,526:582]=cv2.resize(T['supply_text'],(56,20))
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        self.assertEqual(doorway(img,g),('supply',554,184))
        for vendor in (False,True):
            r=Route()
            r.background=True
            self.reader.words.side_effect=[[('9/12',55,111)], [('钩索',544,130)],
                                           [('9/12',55,111)], [('购买',560,220)] if vendor else []]
            with patch('hotel_route.doorway',return_value=('supply',554,184)) as find:
                self.assertFalse(r.observe(img,g,'doors',0.,self.reader).action)
                pulse=g.copy()
                pulse[148:168,530:550]=240
                step=r.observe(cv2.cvtColor(pulse,cv2.COLOR_GRAY2BGR),pulse,'doors',.5,self.reader)
                find.assert_called_once()
                self.assertEqual(r.inside_shop,vendor)
                self.assertEqual(step.action,'' if vendor else 'walk')

    def test_supply_recheck_requires_fresh_same_scene(self):
        g=draw('floor5')
        g[174:196,543:565]=cv2.resize(T['supply'],(22,22))
        g[200:220,526:582]=cv2.resize(T['supply_text'],(56,20))
        for change in ('new door','missing caption','expired','interrupted'):
            r=Route()
            changed=g.copy()
            if change=='new door':changed[155:178,980:1003]=245
            if change=='missing caption':changed[200:220,526:582]=0
            with patch('hotel_route.doorway',side_effect=[('supply',554,184),('normal',990,165)]) as find:
                self.assertFalse(r.observe(self.img,g,'doors',0.).action)
                if change=='interrupted':r.interrupt()
                step=r.observe(self.img,changed,'doors',2. if change=='expired' else .5)
                self.assertFalse(step.action)
                self.assertEqual(find.call_count,2)
                self.assertIn('普通战斗',step.label)

    def test_vendor_is_not_a_door_until_next_room(self):
        r=self.hotel.route
        r.background=True
        rng=np.random.default_rng(10)
        frame=cv2.resize(rng.integers(12,160,(180,320),dtype=np.uint8),(1280,720))
        def see(t,shift=0):
            g=np.roll(frame,shift,axis=1)
            return r.observe(cv2.cvtColor(g,cv2.COLOR_GRAY2BGR),g,'doors',t,self.reader)
        self.reader.words.side_effect=lambda img,x,*_: ([('10/12',61,111)] if x==19 else [('恢复生命值',200,280)])
        with patch('hotel_route.doorway',return_value=('supply',610,160)) as marker:
            for t in (0.,.4):s=see(t)
            self.assertEqual(s.action,'turn_right')
            self.assertTrue(r.inside_shop)
            self.reader.words.side_effect=lambda img,x,*_: [('11/12',60,111)] if x==19 else []
            marker.return_value=('final',610,160)
            for t in (1.,1.4):self.assertFalse(see(t).action)
            self.assertTrue(r.inside_shop)
            self.assertEqual(r.confirmed_room,(10,12))
            self.reader.words.side_effect=lambda img,x,*_: [('10/12',60,111)] if x==19 else []
            marker.return_value=('normal',580,145)
            self.assertFalse(see(2.).action)
            self.assertEqual(see(2.4).action,'walk')
            self.assertTrue(r.record('walk',2.4))
            self.reader.words.side_effect=lambda img,x,*_: [('11/12',60,111)] if x==19 else []
            marker.return_value=('final',610,160)
            self.assertFalse(see(3.,60).action)
            self.assertTrue(r.inside_shop)
            s=see(3.4,78)
            self.assertEqual(s.action,'walk')
            self.assertFalse(r.inside_shop)
            self.assertEqual(r.confirmed_room,(11,12))

    def test_claim_prompt_vetoes_even_a_false_start_match(self):
        with patch('hotel.room',return_value='start'),patch('daily_vision.prompt',return_value=True):
            for t in (0,.3,.6):
                self.assertFalse(self.observe(t).action)
            self.assertEqual(self.hotel.start_hits,0)

    def test_both_sword_markers_survive_score_order(self):
        from hotel_route import marker_hits
        g=draw()
        t=T['normal_small']
        h,w=t.shape
        for x in (487,675):
            g[228:228+h,x:x+w]=t
        g[228:232,487:491]=0
        hits=list(marker_hits(g,[('normal',t)]))
        self.assertEqual({x for _,_,q,x,y in hits if q>.75},{487,675})

    def test_low_battle_door_after_elite_needs_its_own_caption(self):
        from hotel_route import doorway
        g=draw()
        t=T['normal_small']
        h,w=t.shape
        g[376:376+h,860:860+w]=t
        g[376+h:381+h,860:860+w]=230
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        self.assertIsNone(doorway(img,g))
        with patch('hotel_route.battle_caption',return_value='normal'):
            kind,x,y=doorway(img,g)
            self.assertEqual(kind,'normal')
            self.assertLess(abs(x-860-w//2),3)
            self.assertGreater(y,370)

    def test_occluded_threshold_requires_caption_and_two_bands(self):
        from hotel_route import threshold_center
        img=np.zeros((720,1280,3),np.uint8)
        img[467:496,359:411]=(100,170,220)
        img[458:487,521:565]=(100,170,220)
        self.assertIsNone(threshold_center(img))
        img[20:43,430:470]=cv2.resize(T['battle_text'],(40,23))[:,:,None]
        self.assertEqual(threshold_center(img),461)
        img[458:487,521:565]=0
        self.assertIsNone(threshold_center(img))

    def test_warm_shop_crest_requires_its_own_caption(self):
        from hotel_route import doorway
        g=draw()
        g[123:145,375:397]=cv2.resize(T['supply'],(22,22))
        g[148:167,560:613]=cv2.resize(T['supply_text'],(53,19))
        self.assertIsNone(doorway(cv2.cvtColor(g,cv2.COLOR_GRAY2BGR),g))
        g[148:167,360:413]=g[148:167,560:613]
        kind,x,y=doorway(cv2.cvtColor(g,cv2.COLOR_GRAY2BGR),g)
        self.assertEqual(kind,'supply')
        self.assertLessEqual(max(abs(x-386),abs(y-134)),2)

    def test_oblique_shop_caption_vetoes_sword_fallback_at_same_crest(self):
        # The blue shop crest also triggered the hard template at .737, two
        # pixels above the real crest. Do not apply colour priority first.
        from hotel_route import doorway, battle_caption, supply_caption
        g=draw()
        g[163:183,500:520]=cv2.resize(T['supply'],(20,20))
        g[186:203,486:534]=cv2.resize(T['supply_text'],(48,17))
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        img[163:183,500:520,2]//=2
        self.assertIsNone(battle_caption(g,510,171,22))
        self.assertTrue(supply_caption(g,510,171,22))
        sword=('hard',np.empty((22,22)),.737,484,160)
        shop=('supply',np.empty((20,20)),.730,485,163)
        with patch('hotel_route.marker_hits',side_effect=[[sword],[shop]]), \
                patch('hotel_route.distant_battle',return_value=None):
            self.assertEqual(doorway(img,g),('supply',510,173))
        # A veto alone must never create a doorway.
        with patch('hotel_route.marker_hits',side_effect=[[sword],[]]), \
                patch('hotel_route.distant_battle',return_value=None), \
                patch('hotel_route.supply_door',return_value=None):
            self.assertIsNone(doorway(img,g))

    def test_separate_sword_remains_available_beside_shop(self):
        from hotel_route import doorway
        g=draw()
        for x in (510,795):
            g[160:182,x-11:x+11]=230
            g[186:192,x-10:x+10]=245
        g[186:203,486:534]=cv2.resize(T['supply_text'],(48,17))
        img=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        img[160:182,:,2]//=2
        swords=[('hard',np.empty((22,22)),q,x-26,160) for x,q in ((510,.78),(795,.75))]
        shop=('supply',np.empty((22,22)),.82,484,160)
        others=[]
        with patch('hotel_route.marker_hits',side_effect=[swords,[shop]]):
            self.assertEqual(doorway(img,g,alternatives=others),('hard',795,171))
        self.assertEqual(others,[('supply',510,171)])

    def test_noisy_shop_text_needs_strong_crest_and_strict_alignment(self):
        from hotel_route import supply_caption
        text=cv2.resize(T['supply_text'],(56,20)).astype(float)
        noise=np.random.default_rng(74).normal(0,44,text.shape)
        g=draw()
        g[160:180,451:507]=np.clip(130+(text-text.mean())*32/text.std()+noise,0,255)
        self.assertTrue(supply_caption(g,479,146,24,.75))
        self.assertFalse(supply_caption(g,479,146,24,.71))
        self.assertFalse(supply_caption(g,484,146,24,.75))

    def test_distant_boss_crest_needs_battle_text(self):
        from hotel_route import doorway
        img=np.zeros_like(self.img)
        crown=cv2.resize(T['final'],(17,17))
        img[244:261,242:259]=cv2.merge([cv2.subtract(crown,12),crown,crown])
        self.assertIsNone(doorway(img,cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)))
        img[265:277,240:260]=240
        self.assertIsNone(doorway(img,cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)))
        caption=cv2.resize(T['battle_text'],(20,12))
        img[265:277,230:250]=img[265:277,250:270]=cv2.cvtColor(caption,cv2.COLOR_GRAY2BGR)
        self.assertEqual(doorway(img,cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)),('final',250,252))
        g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        self.assertEqual(doorway(img,g,hint=('normal',980,250)),('final',250,252))
        self.assertIsNone(doorway(np.zeros_like(img),np.zeros_like(g),hint=('normal',250,252)))

    def test_small_distant_door_requires_battle_caption(self):
        from hotel_route import distant_battle
        g=draw()
        g[252:264,820:832]=cv2.resize(T['hard'],(12,12))
        self.assertIsNone(distant_battle(g))
        g[267:277,817:835]=cv2.resize(T['battle_text'],(18,10))
        kind,x,y=distant_battle(g)
        self.assertEqual(kind,'normal')
        self.assertLessEqual(max(abs(x-826),abs(y-258)),2)

    def test_elite_suffix_disambiguates_warm_sword_icon(self):
        from hotel_route import battle_caption
        g=draw()
        g[115:130,587:613]=T['battle_text']
        self.assertEqual(battle_caption(g,600,100,22),'normal')
        g[115:130,587:613]=0
        g[115:130,600:626]=T['battle_text']
        self.assertIsNone(battle_caption(g,600,100,22))
        g[115:130:2,576:598:3]=235
        self.assertEqual(battle_caption(g,600,100,22),'hard')

    def test_caption_fallback_excludes_lodging_reward(self):
        from hotel_route import doorway
        g=draw()
        g[150:170,630:650]=230
        for text,kind in [('住宿激励',None),('领取奖励',None),('战斗','normal'),('精英战斗','hard')]:
            self.reader.words.return_value=[(text,640,183)]
            marker=doorway(self.img,g,self.reader)
            self.assertEqual(marker and marker[0],kind)

    def test_upgrade_hint_cancels_pending_selection(self):
        self.hotel.route.card_action='confirm'
        self.reader.words.return_value=[('点击空白处关闭',640,593)]
        with patch('hotel.room',return_value='cards'):
            self.assertFalse(self.observe(0).action)
            step=self.observe(.4)
            self.assertEqual((step.action,step.point),('click',(1280,1186)))
            self.assertFalse(self.hotel.route.card_action)

    def test_faded_start_objective_needs_hotel_hud_and_correct_interaction(self):
        from hotel import room_objective
        rows={20:[('1/12',56,111),('辉煌岁月层级难度III',103,170)],
              32:[('与目标交互后开启战斗',121,204)],
              596:[('开启战斗',733,375),('F',630,375)]}
        self.reader.words.side_effect=lambda img,x,*a:rows.get(x,[])
        with patch('hotel.room',return_value=''),patch('hotel.score',
                   side_effect=lambda g,k: .92 if k in ('progress','exit') else .61):
            self.assertFalse(self.observe(1.).action)
            self.assertEqual(self.observe(1.3).action,'F')
            rows[596][0]=('住宿激励',733,375)
            self.assertNotEqual(room_objective(self.g,self.reader,self.img),'start')
            rows[596][0]=('开启战斗',733,375)
            rows[20].pop()
            self.assertNotEqual(room_objective(self.g,self.reader,self.img),'start')

    def test_prompt_during_brief_timer_loss_in_verified_battle(self):
        h=self.hotel
        h.verified_until=20
        cue=('按键提示 · 右键化解',(1280,944),'guard')
        with patch('hotel.timed_battle',return_value=''):
            self.assertFalse(self.observe(1.,cue).action)
            h.last_valid=1.
            h.kind='normal'
            h.count=(0,6)
            self.assertEqual(self.observe(1.2,cue).action,'guard')
            self.cfg['guard']=False
            self.assertFalse(self.observe(1.3,cue).action)
            self.cfg['guard']=True
            h.count=(6,6)
            self.assertFalse(self.observe(1.4,cue).action)
            h.count=(0,6)
            self.assertFalse(self.observe(2.5,cue).action)

    def test_covered_elite_hourglass_caption_only_turns(self):
        self.reader.words.return_value=[('精英战斗',465,178)]
        with patch('hotel.room',return_value='approach'),patch('hotel.find_glass',return_value=None):
            self.assertFalse(self.observe(0).action)
            self.assertEqual(self.observe(.25).action,'turn_left')
            self.reader.words.return_value=[('住宿激励',465,178)]
            for t in (.5,.75):self.assertFalse(self.observe(t).action)

    def test_large_elite_hourglass_requires_empty_prompt_to_take_short_steps(self):
        from hotel import Approach
        path=Approach()
        rows={32:[('与目标交互后开启战斗',121,204)],596:[('住宿激励',722,375)]}
        self.reader.words.side_effect=lambda img,x,*a:rows.get(x,[])
        def see(t):return path.observe(self.img,self.g,t,self.reader)
        with patch('hotel.find_glass',return_value=(589,343,154)):
            self.assertFalse(see(0).action)
            self.assertFalse(see(.3).action)
            rows[596]=[]
            for i in range(1,4):
                see(i)
                self.assertEqual(see(i+.3).action,'near')
                path.record('near',i+.3)
            see(4)
            self.assertFalse(see(4.3).action)

    def test_ignored_turn_can_approach_verified_hourglass(self):
        from hotel import Approach
        for x,expected in ((500,'near'),(800,'right')):
            path=Approach()
            with patch('hotel.find_glass',return_value=(x,340,102)):
                for i in range(3):
                    self.assertFalse(path.observe(self.img,self.g,i).action)
                    step=path.observe(self.img,self.g,i+.3)
                    if i<2:self.assertTrue(step.action.startswith('turn_'))
                    else:self.assertEqual(step.action,expected)
                    path.record(step.action,i+.3)

    def test_retry_boss_hold_only_with_fresh_health_and_no_progress(self):
        h=self.hotel
        h.verified_until=20
        with patch('hotel.timed_battle',return_value='boss'),patch('hotel.boss_health',return_value=80) as hp:
            for t in range(1,14):
                self.observe(t,('战斗中',(),''))
                self.assertEqual(h.retry_hold(t),t==13)
            hp.return_value=None
            for t in range(14,24):
                self.observe(t,('战斗中',(),''))
                self.assertFalse(h.retry_hold(t))

    def test_boss_health_flash_does_not_lock_progress(self):
        self.hotel.verified_until=20
        readings=[81]*5+[72,80,81]+[79]*5
        with patch('hotel.timed_battle',return_value='boss'),patch('hotel.boss_health',side_effect=readings):
            for i in range(len(readings)):
                self.observe(1+i*.5,('战斗中',(),''))
                if i==7:self.assertEqual(self.hotel.boss_low,81)
            self.assertEqual(self.hotel.boss_low,79)
            self.assertEqual(self.hotel.changed,7)

    def test_one_bad_kill_count_cannot_freeze_progress(self):
        self.hotel.verified_until=20
        readings=[(n,24) for n in (0,0,9,0,1,1,2,2,3,3)]
        with patch('hotel.timed_battle',return_value='normal'),patch('hotel.read_count',side_effect=readings):
            for i in range(len(readings)):
                self.observe(1+i*.5,('战斗中',(),''))
                if i==2:self.assertEqual(self.hotel.count,(0,24))
            self.assertEqual(self.hotel.count,(3,24))
            self.assertEqual(self.hotel.changed,5.5)

    def test_no_kill_does_not_end_held_attack_in_a_verified_wave(self):
        h=self.hotel
        h.verified_until=20
        self.cfg.update(hotel_route=True,auto_combat=True)
        with patch('hotel.timed_battle',return_value='normal'),patch('hotel.read_count',return_value=(2,24)) as count:
            for i in range(1,48):
                s=self.observe(i,('战斗中',(),''))
                self.assertFalse(h.attack_blocked)
                self.assertEqual(h.retry_hold(i),i in (10,18,26,34,42))
                self.assertFalse(h.retry_hold(i))
            self.assertIn('继续普攻',s.label)
            count.return_value=(24,24)
            self.observe(48,('战斗中',(),''))
            self.assertTrue(h.attack_blocked)
            self.assertFalse(h.retry_hold(48))

    def test_elite_completion_stops_attack(self):
        self.hotel.verified_until=20
        with patch('hotel.timed_battle',return_value='normal'),patch('hotel.read_count',side_effect=[(0,1),(1,1)]):
            self.observe(1.,('战斗中',(),''))
            s=self.observe(1.5,('战斗中',(),''))
            self.assertIn('已完成',s.label)
            self.assertTrue(self.hotel.attack_blocked)

    def test_retry_start_once_only_on_verified_prompt(self):
        with patch('hotel.room',return_value='start'):
            self.assertFalse(self.observe(0).action)
            first=self.observe(.7)
            self.assertEqual(first.action,'F')
            self.hotel.record(first,.7)
            self.assertFalse(self.observe(1.5).action)
            self.assertFalse(self.observe(4.).action)
            second=self.observe(4.8)
            self.assertEqual(second.action,'F')
            self.hotel.record(second,4.8)
            for t in (9.,9.7,10.4):
                self.assertFalse(self.observe(t).action)

    def test_normal_door_hidden_by_avatar_allows_one_strafe_not_walk(self):
        r=self.hotel.route
        r.floor=1
        r.background=True
        r.focus_kind='normal'
        r.after=((396,249),'left')
        with patch('hotel_route.doorway',return_value=('event',810,250)):
            for t in (1.,1.2):s=r.observe(self.img,draw('floor1'),'doors',t)
            self.assertEqual(s.action,'left')
            r.record(s.action,1.2)
            for t in (2.,2.4):self.assertFalse(r.observe(self.img,draw('floor1'),'doors',t).action)

    def test_renewed_double_door_uses_partial_label_only_to_uncover(self):
        from hotel_route import covered_battle_label
        g=draw('floor2')
        text=cv2.resize(T['battle_text'],(24,14))
        g[285:299,385:409]=text
        self.assertFalse(covered_battle_label(g,274))
        g[285:299,397:409]=0
        self.assertTrue(covered_battle_label(g,274))
        self.assertFalse(covered_battle_label(g,220))
        for background in (False,True):
            r=Route()
            r.background=background
            with patch('hotel_route.doorway',return_value=('event',742,274)) as door:
                def observe(t,frame=g):
                    return r.observe(self.img,frame,'doors',t).action
                self.assertFalse(observe(0))
                self.assertEqual(observe(.2),'left')
                self.assertEqual(r.uncover_steps,0)  # stale, not delivered
                self.assertFalse(observe(.4,draw('floor2')))
                self.assertFalse(observe(.6))
                self.assertEqual(observe(.8),'left')
                r.record('left',.8)
                self.assertFalse(observe(1.))
                # The hat now covers both characters. Only the fresh shift
                # of the other door on the same row allows another step.
                door.return_value=('event',790,275)
                self.assertFalse(observe(1.5,draw('floor2')))
                self.assertEqual(observe(1.7,draw('floor2')),'left')
                r.record('left',1.7)
                door.return_value=('normal',490,274)
                self.assertFalse(observe(2.4))
                self.assertEqual(observe(2.6),'left')
                r.record('left',2.6)
                door.return_value=('normal',610,274)
                self.assertFalse(observe(3.3))
                self.assertEqual(observe(3.5),'walk')
                self.assertEqual(r.searches,0)
                self.assertFalse(observe(4.,draw('floor3')))
                self.assertEqual(r.uncover_steps,0)

    def test_still_covered_door_never_loops_or_interacts(self):
        from hotel_route import UNCOVER_LIMIT
        g=draw('floor2')
        g[285:299,385:397]=cv2.resize(T['battle_text'],(24,14))[:,:12]
        r=Route()
        with patch('hotel_route.doorway',return_value=('event',742,274)):
            for i in range(UNCOVER_LIMIT+5):
                self.assertFalse(r.observe(self.img,g,'doors',i).action)
                step=r.observe(self.img,g,'doors',i+.2)
                if i<UNCOVER_LIMIT:
                    self.assertEqual(step.action,'left')
                    r.record(step.action,i+.2)
                else:self.assertFalse(step.action)
        self.assertEqual(r.steps,UNCOVER_LIMIT)

    def test_uncover_does_not_follow_stale_or_unrelated_event(self):
        for x,y,t in ((742,274,1.),(710,274,1.),(780,320,1.),(780,274,4.)):
            r=Route()
            r.floor=2
            r.uncover_anchor=(742,274,.1)
            with patch('hotel_route.doorway',return_value=('event',x,y)):
                for now in (t,t+.2):
                    step=r.observe(self.img,draw('floor2'),'doors',now)
                    self.assertNotIn(step.action,('left','walk','F'))

    def test_foreground_search_does_not_reverse_again_after_avatar_hides_sword(self):
        g=draw('floor2')
        r=Route()
        with patch('hotel_route.doorway') as door:
            for i,(marker,action) in enumerate((
                    (('event',742,274),'turn_right'),
                    (('normal',252,274),'turn_left'),
                    (('event',742,274),'left'),
                    (('normal',465,274),'left'),
                    (('normal',610,274),'walk'))):
                door.return_value=marker
                self.assertFalse(r.observe(self.img,g,'doors',i).action)
                self.assertEqual(r.observe(self.img,g,'doors',i+.2).action,action)
                r.record(action,i+.2)

    def test_lost_target_does_not_carry_walk_into_chest(self):
        r=self.hotel.route
        g=draw('floor1')
        r.floor=1
        r.focus_kind='normal'
        r.steps=r.walks=3
        with patch('hotel_route.doorway',return_value=None):
            for t in (1.,2.,3.):
                self.assertFalse(r.observe(self.img,g,'doors',t).action)
            self.assertFalse(r.focus_kind)
            self.assertEqual(r.steps,3)
            self.assertIsNone(r.observe(self.img,g,'lobby',3.4))

    def test_near_door_needs_both_gold_edges_and_door_objective(self):
        from hotel_route import threshold_center
        hsv=np.zeros_like(self.img)
        hsv[510:590,400:650]=(18,120,217)
        self.assertIsNone(threshold_center(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)))
        hsv[75:88,400:650]=(16,140,126)
        img=cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)
        self.assertAlmostEqual(threshold_center(img),525,delta=2)
        r=self.hotel.route
        with patch('hotel_route.doorway',return_value=None):
            for stage in ('lobby','buy','shop','result'):
                self.assertIsNone(r.observe(img,draw('floor2'),stage,0))
            r.floor,r.focus_kind,r.approaching=2,'normal',True
            self.assertFalse(r.observe(img,draw('floor2'),'doors',.3).action)
            self.assertEqual(r.observe(img,draw('floor2'),'doors',.8).action,'walk')
            r.record('walk',1.)
            self.assertFalse(r.observe(img,draw('floor2'),'doors',1.5).action)

    def test_narrow_door_ignores_only_small_detached_floor_reflection(self):
        from hotel_route import threshold_center
        hsv=np.zeros_like(self.img)
        hsv[450:500,505:590]=(18,120,217)
        hsv[75:88,505:590]=(16,140,126)
        hsv[530:544,157:173]=(18,120,217)
        self.assertAlmostEqual(threshold_center(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)),548,delta=2)
        hsv[530:544,157:242]=(18,120,217)
        self.assertIsNone(threshold_center(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)))

    def test_angled_lintel_needs_dense_local_coverage(self):
        from hotel_route import threshold_center
        hsv=np.zeros_like(self.img)
        hsv[531:596,300:560]=(18,120,217)
        for x in range(300,560):
            y=80+(x-300)//16
            hsv[y:y+3,x]=(16,140,126)
            hsv[5+x%20:11+x%20,x]=(16,140,126)
        self.assertAlmostEqual(threshold_center(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)),430,delta=2)
        hsv[:60]=0
        self.assertIsNone(threshold_center(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)))

    def test_background_boss_door_does_not_oscillate_at_middle_distance(self):
        r=self.hotel.route
        r.background=True
        r.floor=7
        r.walks=3
        r.stale_turns=2
        with patch('hotel_route.doorway',return_value=('final',623,235)):
            for t in (1.,1.25):s=r.observe(self.img,draw('floor7'),'doors',t)
            self.assertEqual(s.action,'walk')

    def test_background_close_door_accepts_off_centre_walk(self):
        r=self.hotel.route
        r.background=True
        with patch('hotel_route.threshold_center',return_value=None):
            for kind,x in [('supply',460),('normal',453),('supply',606)]:
                with patch('hotel_route.doorway',return_value=(kind,x,70)):
                    r.last=None
                    for t in (1.,1.25):s=r.observe(self.img,draw('floor3'),'doors',t)
                    self.assertEqual(s.action,'walk')

    def test_large_shop_crest_and_occluded_sill_allow_entry(self):
        r=self.hotel.route
        r.background=True
        with patch('hotel_route.doorway',return_value=('supply',417,48)),patch('hotel_route.threshold_center',return_value=None):
            for t in (1.,1.25):s=r.observe(self.img,draw('floor3'),'doors',t)
            self.assertEqual(s.action,'walk')

    def test_background_offset_merchant_door_corrects_toward_opening(self):
        r=self.hotel.route
        r.background=True
        r.floor=3
        with patch('hotel_route.doorway',return_value=('supply',448,72)):
            for t in (1.,1.25):s=r.observe(self.img,draw('floor3'),'doors',t)
            self.assertEqual(s.action,'left')
        r.last=None
        r.recover_at=1.5
        r.approach_x=484
        r.back_steps=3
        for t in (2.,2.25):s=r.observe(self.img,draw('floor3'),'doors',t)
        self.assertEqual((s.action,r.pending),('left','bypass'))

    def test_background_door_crest_jitter_uses_one_lateral_lane(self):
        # In the same recording, takeover 250 ms later changed 512 to 495.
        # Both markers fall in the planner's centre lane.
        for x,expected in [(512,'right'),(495,'right'),(489,'right'),(561,'right'),
                           (484,'left'),(566,'right')]:
            with self.subTest(x=x),patch('hotel_route.threshold_center',return_value=None):
                r=Route()
                r.background=True
                r.floor=6
                r.recover_at=1.5
                r.approach_x=x
                r.back_steps=3
                for t in (2.,2.25):s=r.observe(self.img,draw('floor6'),'doors',t)
                self.assertEqual((s.action,r.pending),(expected,'bypass'))

    def test_reposition_budget_at_last_threshold_is_bounded(self):
        r=self.hotel.route
        r.floor=5
        r.focus_kind,r.approaching='normal',True
        r.steps=41
        for i,name in enumerate(('retreat',)*3+('bypass',)*2):
            r.pending=name
            r.record('back' if i<3 else 'left',i)
        with patch('hotel_route.doorway',return_value=None),patch('hotel_route.threshold_center',return_value=525):
            for t in (6.,6.3):s=r.observe(self.img,draw('floor5'),'doors',t)
            self.assertEqual(s.action,'walk')
            r.steps=51
            self.assertFalse(r.observe(self.img,draw('floor5'),'doors',7.).action)
            r.steps=56
            r.reposition_steps=12
            self.assertFalse(r.observe(self.img,draw('floor5'),'doors',8.).action)

    def test_search_budget_does_not_use_up_walk_budget(self):
        r=self.hotel.route
        r.floor=2
        r.steps=r.searches=60
        with patch('hotel_route.doorway',return_value=None) as door:
            for t in (0,.3):self.assertFalse(r.observe(self.img,draw('floor2'),'doors',t).action)
            door.return_value=('normal',610,210)
            r.observe(self.img,draw('floor2'),'doors',.6)
            self.assertEqual(r.observe(self.img,draw('floor2'),'doors',.9).action,'walk')

    def test_blocked_door_changes_approach_and_cancels_on_next_floor(self):
        r=self.hotel.route
        r.floor=6
        r.recover_at=.1
        with patch('hotel_route.doorway',return_value=None),patch('hotel_route.threshold_center',return_value=None):
            for i,move in enumerate(('back','back','back','left','left'),1):
                self.assertFalse(r.observe(self.img,draw('floor6'),'doors',i).action)
                action=r.observe(self.img,draw('floor6'),'doors',i+.2).action
                self.assertEqual(action,move)
                self.assertTrue(r.record(action,i+.2))
            self.assertFalse(r.observe(self.img,draw('floor7'),'doors',6).action)
            self.assertEqual((r.floor,r.recover_at,r.back_steps),(7,0,0))
            self.assertEqual(r.observe(self.img,draw('floor7'),'doors',6.2).action,'turn_right')

    def test_ballroom_trim_does_not_interrupt_search(self):
        r=self.hotel.route
        r.floor=3
        r.searches=r.steps=1
        with patch('hotel_route.doorway',return_value=None),patch('hotel_route.threshold_center',return_value=520):
            for t in (0,.4):s=r.observe(self.img,draw('floor3'),'doors',t)
            self.assertEqual(s.action,'turn_right')

    def test_chandelier_requires_two_other_anchors(self):
        from hotel import room
        scores=dict(progress=.60,exit=.85,level=.99,doors=.98)
        with patch('hotel.score',side_effect=lambda g,k:scores.get(k,0)):
            self.assertEqual(room(self.g),'doors')
            scores['exit']=.2
            self.assertFalse(room(self.g))

    def test_after_cards_check_doors_immediately_but_require_two_frames(self):
        r=self.hotel.route
        r.card_stage='cards'
        r.until=3.
        with patch('hotel_route.doorway',return_value=('normal',610,220)) as find:
            self.assertFalse(r.observe(self.img,draw('floor5'),'doors',.3).action)
            self.assertIsNone(find.call_args.kwargs['hint'])
            self.assertEqual(r.observe(self.img,draw('floor5'),'doors',.6).action,'walk')
            self.assertEqual(find.call_args.kwargs['hint'],('normal',610,220))
            self.assertFalse(r.observe(self.img,draw('floor6'),'doors',.9).action)
            self.assertIsNone(find.call_args.kwargs['hint'])

    def test_far_right_boss_door_strafes_if_yaw_ignored(self):
        r=self.hotel.route
        r.floor=7
        r.stale_turns=2
        with patch('hotel_route.doorway',return_value=('final',1040,220)):
            for t in (0,.3):s=r.observe(self.img,draw('floor7'),'doors',t)
            self.assertEqual(s.action,'right')
            r.align_steps=10
            for t in (1.,1.3):s=r.observe(self.img,draw('floor7'),'doors',t)
            self.assertNotEqual(s.action,'right')

    def test_repeated_overshoots_realign_only_after_confirmed_turns(self):
        r=self.hotel.route
        g=draw('floor3')
        def aim(x,t):
            with patch('hotel_route.doorway',return_value=('normal',x,185)):
                self.assertFalse(r.observe(self.img,g,'doors',t).action)
                seen=r.observe(self.img,g,'doors',t+.18)
                self.assertTrue(r.record(seen.action,t+.18))
                return seen.action
        for i,x in enumerate((820,430,800,470)):
            self.assertEqual(aim(x,i*.7),'turn_right' if i%2==0 else 'turn_left')
        self.assertEqual(aim(800,2.8),'back')
        self.assertEqual(r.realignments,1)
        self.assertEqual(aim(610,3.6),'walk')
        self.assertFalse(r.corrections)
        r.reset_door()
        self.assertEqual(r.realignments,0)

    def test_ignored_camera_turns_use_bounded_strafe(self):
        r=self.hotel.route
        with patch('hotel_route.doorway',return_value=('normal',770,175)):
            for i,expected in enumerate(('turn_right','turn_right','right','right')):
                for t in (i,i+.25):s=r.observe(self.img,draw('floor3'),'doors',t)
                self.assertEqual(s.action,expected)
                r.record(s.action,i+.4)
            for t in (5,5.25):self.assertFalse(r.observe(self.img,draw('floor3'),'doors',t).action)

    def test_shop_opening_requires_lamps_wood_sill_and_supply_floor(self):
        from hotel_route import supply_opening
        hsv=np.zeros_like(self.img)
        hsv[126:158,330:530]=(10,170,80)
        hsv[172:305,235:328]=(10,170,80)
        for x in (136,724):cv2.circle(hsv,(x,150),15,(20,80,250),-1)
        self.assertIsNone(supply_opening(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)))
        hsv[508:540,341:375]=(20,110,210)
        img=cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)
        self.assertEqual(supply_opening(img),430)
        r=self.hotel.route
        r.background=True
        for t in (1.,1.2):self.assertNotEqual(r.observe(img,draw('floor2'),'doors',t).action,'walk')
        self.assertFalse(r.observe(img,draw('floor3'),'doors',2.).action)
        self.assertEqual(r.observe(img,draw('floor3'),'doors',2.2).action,'walk')
        self.assertEqual(r.pending,'leaf_walk')

    def test_foreground_shop_crest_lost_after_close_approach(self):
        r=self.hotel.route
        g=draw('floor3')
        with patch('hotel_route.floor_number',return_value=(3,12)), \
             patch('hotel_route.doorway',return_value=('supply',558,104)) as door, \
             patch('hotel_route.supply_opening',return_value=519):
            for t in (1.,1.4):s=r.observe(self.img,g,'doors',t)
            self.assertEqual((s.action,r.pending),('walk','supply'))
            r.record(s.action,1.9)
            door.return_value=None
            # Walking changed the environment before the sign went offscreen.
            g[230:430,32:352]=85
            self.assertFalse(r.observe(self.img,g,'doors',3.).action)
            self.assertTrue(r.finishing_crossing(3.))
            s=r.observe(self.img,g,'doors',3.8)
            self.assertEqual((s.action,r.pending,s.point),('walk','leaf_walk',(1038,160)))
            # No record() if live revalidation found the camera moving.
            self.assertFalse(r.recent_approach(7.))
            s=r.observe(self.img,g,'doors',5.5)
            self.assertEqual((s.action,r.pending),('walk','leaf_walk'))
            r.record(s.action,6.4)
            self.assertTrue(r.finishing_crossing(6.8))
            self.assertFalse(r.finishing_crossing(7.6))

    def test_still_foreground_shop_does_not_extend_or_commit_to_crossing(self):
        r=self.hotel.route
        g=draw('floor3')
        with patch('hotel_route.floor_number',return_value=(3,12)), \
             patch('hotel_route.doorway',return_value=('supply',558,104)) as door, \
             patch('hotel_route.supply_opening',return_value=519):
            for t in (1.,1.4):s=r.observe(self.img,g,'doors',t)
            self.assertEqual((s.action,r.pending),('walk','supply'))
            r.record(s.action,1.9)
            door.return_value=None
            for t in (3.,3.8):
                r.observe(self.img,g,'doors',t)
                self.assertTrue(r.walk_still)
                self.assertFalse(r.finishing_crossing(t))
                self.assertNotEqual(r.pending,'leaf_walk')

    def test_foreground_lamps_do_not_choose_a_door_or_authorize_a_strafe(self):
        with patch('hotel_route.floor_number',return_value=(3,12)), \
             patch('hotel_route.doorway',return_value=None), \
             patch('hotel_route.supply_opening') as lamps:
            for target,approach,centre,stamp in (('',None,519,1.),('normal',558,519,1.),
                                                  ('supply',558,578,1.),('supply',558,420,1.),
                                                  ('supply',558,519,-5.)):
                r=Route()
                r.floor,r.total=3,12
                r.confirmed_room=(3,12)
                r.approaching=r.near_door=True
                r.focus_kind,r.approach_x,r.walk_at=target,approach,stamp
                lamps.return_value=centre
                for t in (1.8,2.4):
                    r.observe(self.img,draw('floor3'),'doors',t)
                    self.assertNotIn(r.pending,('leaf_walk','leaf_diagonal'))

    def test_slow_shop_progress_requires_prior_advance_and_a_walk_to_the_same_door(self):
        r=self.hotel.route
        r.floor,r.total,r.door_id=3,12,1
        r.confirmed_room=(3,12)
        def check(t,y,want,send=True):
            r.now,r.door_progress=t,False
            for _ in range(2):r.propose('supply','走向补给商店门',(610,y),'walk')
            self.assertEqual(r.door_progress,want,(t,y))
            if send:r.record('walk',t+.5)
        check(1,287,False)
        check(3,281,False)
        check(5,267,True)
        check(7,266,False)
        check(9,261,True)
        check(11,267,False)
        check(13,261,False)
        r.walk_still=True
        check(15,255,False)
        r.door_id=2
        check(17,230,False)
        r.door_id=1
        check(19,250,False)

    def test_interrupt_discards_slow_walk_reference_but_preserves_room_budget(self):
        r=self.hotel.route
        r.floor,r.total,r.door_id=3,12,1
        r.confirmed_room=(3,12)
        r.steps=34
        key=('supply',1)
        r.progress_door=r.walked_door=key
        r.best_y[key]=200
        r.reached_sill=r.door_progress=r.observed_marker=True
        r.interrupt()
        self.assertEqual((r.confirmed_room,r.steps),((3,12),34))
        self.assertFalse(r.reached_sill or r.door_progress or r.observed_marker)
        self.assertEqual((r.walked_door,r.progress_door,r.best_y),(None,None,{}))
        r.now,r.walk_at,r.walked_door=13.,12.,key
        for _ in range(2):r.propose('supply','走向补给商店门',(610,194),'walk')
        self.assertFalse(r.door_progress)

    def test_shop_close_offset_blends_forward_and_strafe_after_two_frames(self):
        r=self.hotel.route
        r.background=True
        with patch('hotel_route.supply_opening',return_value=575) as lamps:
            self.assertFalse(r.observe(self.img,draw('floor3'),'doors',1.).action)
            s=r.observe(self.img,draw('floor3'),'doors',1.2)
            self.assertEqual((s.action,s.point),('walk',(1150,160)))
            self.assertIn('向右斜穿',s.label)
            lamps.return_value=None
            with patch('hotel_route.doorway',return_value=('supply',413,106)):
                self.assertFalse(r.observe(self.img,draw('floor3'),'doors',2.).action)
                s=r.observe(self.img,draw('floor3'),'doors',2.3)
                self.assertEqual((s.action,s.point,r.pending),('walk',(826,920),'leaf_diagonal'))

    def test_continued_scan_requires_fresh_motion_and_never_skips_door_confirmation(self):
        r=self.hotel.route
        g=draw('floor2')
        with patch('hotel_route.doorway',return_value=None) as door:
            def observe(t):return r.observe(self.img,g,'doors',t).action
            self.assertFalse(observe(0))
            self.assertEqual(observe(.2),'turn_right')
            r.record('turn_right',.2)
            g[230:430,30:355]=120
            self.assertFalse(observe(.4))
            self.assertEqual(observe(.6),'turn_right')
            r.record('turn_right',.6)
            g[230:430]=80
            self.assertEqual(observe(.8),'turn_right')
            r.record('turn_right',.8)
            g[230:430]=150
            self.assertFalse(observe(2.))
            self.assertEqual(observe(2.2),'turn_right')
            r.record('turn_right',2.2)
            g[230:430]=60
            door.return_value=('normal',610,220)
            self.assertFalse(observe(2.4))
            self.assertEqual(observe(2.6),'walk')

    def test_background_still_camera_reframes_only_after_sent_turns(self):
        r=self.hotel.route
        r.background=True
        g=draw('floor3')
        g[230:430,820:1210]=95
        with patch('hotel_route.doorway',return_value=None),patch('hotel_route.threshold_center',return_value=None):
            for i,expected in enumerate(('turn_right','turn_right','left','turn_right','turn_right')):
                for t in (i*1.4,i*1.4+.15):s=r.observe(self.img,g,'doors',t)
                self.assertEqual(s.action,expected)
                self.assertEqual(r.pending,('search','search','reframe','search','search')[i])
                r.record(s.action,i*1.4+.2)
                if i!=2:
                    self.assertEqual(s.point,(1860,400))
                    self.assertAlmostEqual(r.until,i*1.4+.26)
                else:
                    self.assertAlmostEqual(r.until,i*1.4+.42)
            self.assertEqual(r.reframes,1)
            for t in (7.,7.2,7.4):
                self.assertFalse(r.observe(self.img,g,'doors',t).action)
            with patch('hotel_route.doorway',return_value=('normal',440,225)):
                self.assertFalse(r.observe(self.img,g,'doors',7.5).action)
                self.assertEqual(r.observe(self.img,g,'doors',7.7).action,'left')
            r.interrupt()
            for t in (8.,8.2):s=r.observe(self.img,g,'doors',t)
            self.assertEqual(s.action,'turn_right')

    def test_door_under_wall_lamp_needs_both_dim_hud_anchors(self):
        from hotel import room
        scores=dict(progress=.62,exit=.66,level=.93,doors=.94)
        with patch('hotel.score',side_effect=lambda g,k:scores.get(k,0)):
            self.assertEqual(room(self.g),'doors')
            scores['progress']=.2
            self.assertNotEqual(room(self.g),'doors')

    def test_background_corrects_hidden_crest_by_strafing_at_confirmed_sill(self):
        r=self.hotel.route
        r.floor,r.focus_kind,r.approaching=1,'normal',True
        r.background=True
        with patch('hotel_route.doorway',return_value=None),patch('hotel_route.threshold_center',return_value=310):
            self.assertFalse(r.observe(self.img,draw('floor1'),'doors',1).action)
            s=r.observe(self.img,draw('floor1'),'doors',1.3)
            self.assertEqual(s.action,'left')
            self.assertEqual(s.point,((640+310-525)*2,160))
            r.record(s.action,1.4)
            with patch('hotel_route.threshold_center',return_value=515),patch('hotel_route.doorway') as full:
                for t in (2.,2.3):s=r.observe(self.img,draw('floor1'),'doors',t)
                self.assertEqual(s.action,'walk')
                full.assert_not_called()

    def test_background_close_door_offsets_left_leaf(self):
        r=self.hotel.route
        r.background=True
        with patch('hotel_route.doorway',return_value=('normal',347,63)),patch('hotel_route.threshold_center',return_value=None):
            for i,expected in enumerate(('turn_left','turn_left','left')):
                for t in (i,i+.22):s=r.observe(self.img,draw('floor1'),'doors',t)
                self.assertEqual(s.action,expected)
                r.record(s.action,i+.3)
            self.assertEqual(s.point[0],2*(640+347-508))

    def test_background_open_leaf_requires_sill_jamb_and_gap(self):
        from hotel_route import open_leaf
        hsv=np.zeros_like(self.img)
        hsv[450:485,500:550]=(18,110,205)
        hsv[60:250,370:455]=(9,210,65)
        self.assertIsNone(open_leaf(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)))
        hsv[110:440,530:545]=(9,210,65)
        hsv[190:410,477:520]=(11,61,141)
        img=cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)
        self.assertEqual(open_leaf(img),525)
        r=self.hotel.route
        r.floor,r.focus_kind,r.approaching=1,'normal',True
        r.background=True
        self.assertFalse(r.observe(img,draw('floor1'),'doors',1).action)
        step=r.observe(img,draw('floor1'),'doors',1.2)
        self.assertEqual(step.action,'right')
        r.record(step.action,1.3)
        self.assertFalse(r.observe(img,draw('floor1'),'doors',1.5).action)
        self.assertFalse(r.observe(img,draw('floor1'),'doors',2.).action)
        self.assertEqual(r.observe(img,draw('floor1'),'doors',2.2).action,'walk')
        self.assertFalse(r.observe(img,draw('floor2'),'doors',3.).action)
        self.assertEqual(r.leaf_steps,0)

    def test_side_door_diagonal_only_in_background_with_verified_sill(self):
        r=self.hotel.route
        r.floor,r.focus_kind,r.approaching=1,'normal',True
        g=draw('floor1')
        with patch('hotel_route.door_handle',return_value=60),patch('hotel_route.threshold_center',return_value=210):
            for t in (0.,.25):step=r.observe(self.img,g,'doors',t)
            self.assertNotEqual(step.action,'walk')
            r.background=True
            for t in (1.,1.2):step=r.observe(self.img,g,'doors',t)
            self.assertEqual(step.action,'walk')
            self.assertEqual(r.pending,'leaf_diagonal')
            r.record(step.action,1.4)
            self.assertFalse(r.observe(self.img,g,'doors',1.9).action)

    def test_open_door_with_hidden_sill_and_no_crest(self):
        from hotel_route import front_opening
        hsv=np.zeros((720,1280,3),np.uint8)
        hsv[:]=(12,130,135)
        hsv[280:361,159:176]=(17,150,200)
        hsv[80:320,190:316]=(9,190,92)
        hsv[50:74,310:564]=(9,185,84)
        hsv[70:343,547:564]=(8,190,89)
        hsv[108:305,330:539]=(16,42,100)
        self.assertEqual(front_opening(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)),433)
        for y,b,x,r in [(280,361,159,176),(80,320,190,316),(50,74,310,564),
                        (70,343,547,564),(108,305,330,539)]:
            bad=hsv.copy()
            bad[y:b,x:r]=(12,130,135)
            self.assertIsNone(front_opening(cv2.cvtColor(bad,cv2.COLOR_HSV2BGR)))

    def test_dim_shop_exit_rechecks_lever_and_opening_before_walking(self):
        from hotel_route import front_opening
        hsv=np.zeros_like(self.img)
        hsv[:]=(12,180,58)
        hsv[280:381,197:210]=(17,110,121)
        hsv[328:335,210:239]=(17,110,121)
        hsv[90:205,345:558]=(16,42,100)
        img=cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)
        self.assertEqual(front_opening(img),449)
        r=self.hotel.route
        r.floor=3
        r.inside_shop=r.background=True
        for t in (0.,.3):s=r.observe(img,draw('floor3'),'doors',t)
        self.assertEqual((s.action,r.pending),('walk','leaf_walk'))
        for y,b,x,z in ((90,205,345,558),(328,335,210,239)):
            bad=hsv.copy()
            bad[y:b,x:z]=(12,180,58)
            self.assertIsNone(front_opening(cv2.cvtColor(bad,cv2.COLOR_HSV2BGR)))

    def test_short_step_into_aisle_reacquires_crest_instead_of_retreat(self):
        r=self.hotel.route
        r.floor=3
        r.background=True
        r.leaf_steps=1
        r.recover_at=.5
        r.focus_kind='normal'
        with patch('hotel_route.doorway',return_value=('normal',516,82)):
            self.assertFalse(r.observe(self.img,draw('floor3'),'doors',.7).action)
            for t in (1.,1.3):s=r.observe(self.img,draw('floor3'),'doors',t)
            self.assertEqual(s.action,'walk')
            self.assertEqual(r.back_steps,0)

    def test_only_verified_forward_approach_or_first_sill_is_progress(self):
        r=self.hotel.route
        g=draw('floor3')
        with patch('hotel_route.doorway') as detect:
            for t,x,y,expect in ((0,610,206,False),(2,593,171,True),(4,576,172,False)):
                detect.return_value=('normal',x,y)
                for dt in (0,.25):s=r.observe(self.img,g,'doors',t+dt)
                self.assertEqual(s.action,'walk')
                self.assertEqual(r.door_progress,expect)
                r.record(s.action,t+.3)
            detect.return_value=None
            with patch('hotel_route.threshold_center',return_value=520):
                for t in (6.,6.25):s=r.observe(self.img,g,'doors',t)
                self.assertTrue(r.door_progress)
                self.assertEqual(s.action,'walk')
                r.record(s.action,6.3)
                for t in (8.,8.25):s=r.observe(self.img,g,'doors',t)
                self.assertFalse(r.door_progress)

    def test_one_frame_sill_does_not_start_crossing_timer(self):
        from hotel_route import Route
        r=Route()
        self.assertFalse(r.align_threshold(510).action)
        self.assertFalse(r.observed_marker)
        self.assertEqual(r.align_threshold(510).action,'walk')
        self.assertTrue(r.observed_marker)

    def test_wide_lintel_avoids_overshooting_only_after_approach(self):
        for width,near,expected in ((380,True,'walk'),(250,True,'left'),(380,False,'left')):
            r=Route()
            r.floor,r.focus_kind=6,'normal'
            r.background=r.approaching=True
            r.near_door=near
            with patch('hotel_route.portal_lintel',return_value=(398,width)):
                for t in (0,.3):step=r.observe(self.img,draw('floor6'),'doors',t)
            self.assertEqual(step.action,expected)

    def test_portal_requires_mist_at_the_end_of_matching_lintel(self):
        from hotel_route import portal_lintel,low_sill
        hsv=np.zeros_like(self.img)
        hsv[129:139,252:514]=(18,136,140)
        hsv[515:557,356:411]=(18,136,210)
        self.assertIsNone(portal_lintel(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)))
        hsv[515:557,220:274]=(18,136,210)
        self.assertAlmostEqual(portal_lintel(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)),383,delta=2)
        hsv[:]=0
        hsv[15:40,214:614]=(18,136,140)
        hsv[691:,170:237]=(18,136,210)
        self.assertIsNone(portal_lintel(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)))
        hsv[691:,548:635]=(18,136,210)
        self.assertAlmostEqual(portal_lintel(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)),414,delta=2)
        hsv[:]=0
        hsv[570:660,170:330]=hsv[579:650,549:603]=(18,136,210)
        self.assertIsNone(low_sill(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR),draw()))
        hsv[44:63,232:592]=(18,130,135)
        self.assertEqual(low_sill(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR),draw()),386)

    def test_left_shop_sill_needs_matching_brass_handle(self):
        from hotel_route import low_sill
        hsv=np.zeros_like(self.img)
        hsv[550:630,:332]=(18,136,210)
        self.assertIsNone(low_sill(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR),draw()))
        hsv[255:368,333:340]=(18,136,205)
        self.assertEqual(low_sill(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR),draw()),166)

    def test_close_arch_needs_both_posts_and_gold_mist(self):
        from hotel_route import close_arch
        hsv=np.zeros_like(self.img)
        hsv[:200,100:301]=(10,166,80)
        hsv[:200,600:710]=(10,166,80)
        hsv[90:200,320:570]=(14,50,130)
        hsv[520:549,496:592]=(18,112,210)
        self.assertEqual(close_arch(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)),450)
        for y,b,l,x in ((0,200,100,301),(0,200,600,710),(520,549,496,592)):
            bad=hsv.copy()
            bad[y:b,l:x]=0
            self.assertIsNone(close_arch(cv2.cvtColor(bad,cv2.COLOR_HSV2BGR)))

    def test_clipped_crest_above_a_verified_threshold(self):
        r=self.hotel.route
        with (patch('hotel_route.doorway',return_value=('normal',486,56)),
              patch('hotel_route.threshold_center',return_value=536)):
            for t in (0,.3):s=r.observe(self.img,draw('floor3'),'doors',t)
            self.assertEqual(s.action,'walk')
            self.assertIn('穿过金色门框',s.label)

    def test_reject_event_infinite_and_unverified_sill_at_takeover(self):
        for kind in ('event','infinite','supply','final',None):
            r=Route()
            r.background=True
            target=(kind,674,60) if kind else None
            with patch('hotel_route.doorway',return_value=target),patch('hotel_route.front_opening',return_value=505),patch('hotel_route.threshold_center',return_value=520):
                for t in (0,.3):s=r.observe(self.img,draw('floor2'),'doors',t)
                self.assertEqual(s.action,'turn_right')
                self.assertFalse(r.observed_marker)

    def test_event_does_not_hide_battle_and_infinite_is_not_hard(self):
        from hotel_route import combat_target
        g=draw('floor2')
        g[140:162,309:329]=233
        self.reader.words.return_value=[('战斗',319,178),('随机事件',870,178)]
        self.assertEqual(combat_target(('event',870,150),self.img,g,self.reader,2),('normal',319,156))
        self.reader.words.return_value=[('无限战斗',319,178)]
        self.assertIsNone(combat_target(('hard',319,150),self.img,g,self.reader,2))
        self.reader.words.return_value=[('7/12',50,111)]
        self.assertIsNone(combat_target(('final',319,150),self.img,g,self.reader,7))

    def test_approaching_sword_beside_chest_outgrows_distant_templates(self):
        from hotel_route import combat_target
        self.reader.words.return_value=[('住宿激励',630,324)]
        g=draw('floor5')
        target=('normal',674,276)
        g[266:287,664:685]=cv2.resize(T['normal_small'],(21,21))
        with patch('hotel_route.distant_battle',return_value=None):
            self.assertIsNone(combat_target(target,self.img,g,self.reader,5))
            g[292:307,661:687]=T['battle_text']
            self.assertEqual(combat_target(target,self.img,g,self.reader,5),target)
            self.reader.words.return_value.append(('无限战斗',674,297))
            self.assertIsNone(combat_target(target,self.img,g,self.reader,5))

    def test_chest_text_requires_independent_sword_at_same_position(self):
        from hotel_route import combat_target
        self.reader.words.return_value=[('住宿激励',638,331)]
        target=('normal',667,287)
        with patch('hotel_route.distant_battle',return_value=None) as sword:
            self.assertIsNone(combat_target(target,self.img,self.g,self.reader,5))
            sword.return_value=('normal',580,287)
            self.assertIsNone(combat_target(target,self.img,self.g,self.reader,5))
            sword.return_value=('normal',667,288)
            self.assertEqual(combat_target(target,self.img,self.g,self.reader,5),target)

    def test_reacquire_clears_stale_motion_but_not_step_budget(self):
        r=Route()
        r.floor,r.focus_kind,r.background=5,'normal',True
        r.steps,r.stalls,r.stale_turns=17,2,1
        with patch('hotel_route.doorway',return_value=None),patch('hotel_route.threshold_center',return_value=None):
            for t in (1.,2.6):r.observe(self.img,draw('floor5'),'doors',t)
        self.assertEqual((r.focus_kind,r.steps,r.stalls,r.stale_turns),('',17,0,0))

    def test_background_close_battle_right_step_requires_sill_and_two_frames(self):
        r=self.hotel.route
        r.background=True
        frame=self.img.copy()
        frame[504:555,560:782]=(85,155,205)
        with patch('hotel_route.doorway',return_value=('normal',674,60)):
            for t in (0,.25):s=r.observe(self.img,draw('floor3'),'doors',t)
            self.assertNotEqual(s.action,'walk')
            self.assertFalse(r.observe(frame,draw('floor3'),'doors',.5).action)
            s=r.observe(frame,draw('floor3'),'doors',.75)
            self.assertEqual((s.action,s.point),('walk',(1342,160)))
            self.assertIn('向右斜穿',s.label)

    def test_background_close_door_keeps_alignment_budget_and_skips_slow_search(self):
        r=self.hotel.route
        r.floor=3
        r.background=r.approaching=True
        r.walks=7
        r.align_steps=10
        r.stale_turns=2
        with patch('hotel_route.doorway',return_value=('normal',483,116)) as find:
            for t in (0,.3):s=r.observe(self.img,draw('floor3'),'doors',t)
            self.assertEqual(s.action,'walk')
            r.record(s.action,.4)
            find.return_value=('normal',416,43)
            for t in (1.,1.3):s=r.observe(self.img,draw('floor3'),'doors',t)
            self.assertEqual(s.action,'left')
            find.reset_mock()
            with patch('hotel_route.threshold_center',return_value=510):
                for t in (2.,2.3):s=r.observe(self.img,draw('floor3'),'doors',t)
                self.assertEqual(s.action,'walk')
                find.assert_not_called()

    def test_side_sill_needs_gold_trim_and_lattice(self):
        from hotel_route import side_sill
        hsv=np.zeros_like(self.img)
        hsv[500:584,260:380]=(19,110,218)
        g=draw('floor3')
        g[155:445,220:325:5]=130
        self.assertIsNone(side_sill(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR),g))
        hsv[140:350,346:351]=(15,145,145)
        a=cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)
        self.assertIsNone(side_sill(a,draw('floor3')))
        self.assertEqual(side_sill(a,g),320)
        hsv[435:625,700:1080]=(12,155,130)
        self.assertIsNone(side_sill(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR),g))

    def test_side_step_only_at_a_blocked_distant_door(self):
        r=self.hotel.route
        r.floor=3
        r.focus_kind='normal'
        r.approaching=True
        r.stalls=4
        r.walks=4
        with patch('hotel_route.doorway',return_value=('normal',550,175)):
            for t in (0,.3):s=r.observe(self.img,draw('floor3'),'doors',t)
            self.assertEqual(s.action,'right')
            r.record('right',.6)
            self.assertEqual((r.stalls,r.sidesteps),(0,1))
            r.stalls=4
            r.sidesteps=3
            for t in (1,1.3):self.assertFalse(r.observe(self.img,draw('floor3'),'doors',t).action)

    def test_shop_heal_table_after_renewal(self):
        r=self.hotel.route
        r.floor=10
        r.focus_kind='normal'
        r.approaching=r.background=True
        r.stalls=r.walks=4
        v=Mock()
        v.words.return_value=[('恢复生命值',741,376)]
        with patch('hotel_route.floor_number',return_value=10), \
                patch.object(r,'find_door',return_value=('normal',610,194)):
            def step(t):
                return r.observe(self.img,draw(),'doors',t,v).action
            self.assertFalse(step(0))
            v.words.return_value=[('购买',741,376)]
            self.assertFalse(step(.2))
            v.words.return_value=[('恢复生命值',741,376)]
            self.assertFalse(step(.4))
            self.assertEqual(step(.6),'right')
            r.record('right',.6)
            self.assertEqual((r.stalls,r.sidesteps),(0,1))
            r.stalls=4
            r.sidesteps=3
            for t in (1.3,1.5):self.assertFalse(step(t))

    def test_renewal_keeps_candidate_for_slow_navigation_only(self):
        with patch.object(self.hotel.entry,'candidate',return_value=('续订客房',(1020,656))):
            self.assertFalse(self.observe(0).action)
            self.assertFalse(self.observe(2.1).action)
            self.assertEqual(self.observe(4.022).action,'click')

    def test_registration_never_repeated_after_interrupt(self):
        with patch.object(self.hotel.entry,'candidate',return_value=('登记入住',(1020,656))):
            self.assertFalse(self.observe(0).action)
            start=self.observe(.4)
            self.assertEqual(start.action,'click')
            self.hotel.record(start,.4)
            self.hotel.interrupt()
            for t in (1.,5.,30.,31.):self.assertFalse(self.observe(t).action)

    def test_same_room_target_recovers_after_ten_second_effect(self):
        h=self.hotel
        battle=('战斗中',(),'')
        h.verified_until=5
        with patch('hotel.timed_battle',return_value='normal'),patch('hotel.read_count',return_value=(8,12)) as count:
            self.observe(1,battle)
            self.observe(1.5,battle)
            count.return_value=(9,12)
            self.observe(11,battle)
            self.assertTrue(h.attack_blocked)
            self.observe(11.5,battle)
            self.assertFalse(h.attack_blocked)

    def test_recovery_rejects_different_completed_or_stale_objective(self):
        h=self.hotel
        battle=('战斗中',(),'')
        h.verified_until=5
        with patch('hotel.timed_battle',return_value='normal'),patch('hotel.read_count',return_value=(8,12)) as count:
            self.observe(1,battle)
            self.observe(1.5,battle)
            for t,pair in ((10,(8,13)),(11,(7,12)),(12,(12,12)),(18,(9,12))):
                count.return_value=pair
                for stamp in (t,t+.3):
                    self.observe(stamp,battle)
                    self.assertTrue(h.attack_blocked)

    def test_unknown_timed_fight_never_enables_hold(self):
        with patch('hotel.timed_battle',return_value='normal'):
            self.assertFalse(self.observe(1.,('战斗中',(),'')).action)
            self.assertTrue(self.hotel.attack_blocked)


class HotelSetupTests(unittest.TestCase):
    def test_hotel_tab_retry_is_bounded_and_rechecks_tile(self):
        from hotel_entry import open_tile,F2
        tab,tile=(700,80),(600,400)
        route=Mock()
        route.stable.side_effect=[tab,tab,(),tile,tile]
        with patch('hotel_entry.dv.navigation',side_effect=[next(iter(F2)),'world','world']):
            open_tile(route,next(iter(F2)))
        self.assertEqual([c.args[1] for c in route.send.call_args_list],[tab,tab,tile,tile])
        route.reset_mock()
        route.stable.side_effect=[(),tile,tile,tile,True]
        with patch('hotel_entry.dv.navigation',return_value=next(iter(F2))):
            open_tile(route,next(iter(F2)))
        self.assertIn('停止点击',route.stable.call_args.args[1])
        self.assertEqual(route.send.call_count,3)

    def test_desk_requires_both_key_and_correct_hotel(self):
        from hotel_entry import interaction
        img=np.zeros((720,1280,3),np.uint8)
        v=Mock()
        with (patch('hotel_entry.dv.navigation',return_value='world'),
              patch('hotel_entry.interaction_key',return_value=True) as key):
            v.words.side_effect=[[('希尔怕特旅馆',748,376)],[('希尔伯特旅馆',748,376)]]
            self.assertTrue(interaction(img,v))
            v.words.side_effect=None
            v.words.return_value=[('咖啡工坊',748,376)]
            self.assertIsNone(interaction(img,v))
            key.return_value=False
            v.words.return_value=[('希尔伯特旅馆',748,376)]
            self.assertIsNone(interaction(img,v))

    def setUp(self):
        self.entry=Entry()
        self.v=Mock()
        self.rows={20:[('希尔伯特旅馆',100,32),(TIERS[0],112,53)],
                   932:[(TIERS[0],1000,71),('难度IV',990,102)],
                   705:[('配置阵容',1093,659)],944:[('推荐搭档',1185,540)]}
        self.v.words.side_effect=lambda img,x,*args:self.rows.get(x,[])
        self.a=np.zeros((720,1280,3),np.uint8)
        self.a[640:660,70:140]=220
        self.a[640:660,650:700]=220
        for x in (993,1072,1137,1204):
            self.a[584:602,x-1:x+1]=245
            self.a[592:594,x-9:x+9]=245

    def frame(self,t=0,**cfg):
        g=cv2.cvtColor(self.a,cv2.COLOR_BGR2GRAY)
        return self.entry.observe(self.a,self.v,t,g,dict(DEFAULTS,**cfg))

    def start_stay(self,word):
        self.entry=Entry()
        self.rows[705]=[(word,1093,659)]
        self.assertFalse(self.frame().action)
        self.assertEqual(self.frame(.2).point,(2186,1318))
        self.entry.record(.2)

    def test_stay_retries_only_twice_and_rechecks_even_after_checkpoint(self):
        for word in ('登记入住','续订客房'):
            self.start_stay(word)
            for i,start in enumerate((.2,4.),1):
                for delta in (.35,1.,2.,2.65,3.2):
                    self.assertFalse(self.frame(start+delta,queue_resume_stay=True).action)
                seen=self.frame(start+3.8,queue_resume_stay=True)
                self.assertEqual(seen.point,(2186,1318))
                self.assertTrue(self.entry.still_valid(self.a,self.v,dict(DEFAULTS,queue_resume_stay=True)))
                self.entry.record(start+3.8)
                self.assertEqual(self.entry.retry.presses,i+1)
            for t in (11.,12.,18.,23.,34.):self.assertFalse(self.frame(t).action)
            self.assertTrue(self.entry.halted)

    def test_disappearance_change_or_interruption_invalidates_stay_retry(self):
        for rows in ([],[('终止并结算',1093,659)],[('续订客房',1093,659)],
                     [('登记入住',1080,659)],[('登记入住',1093,659),('配置阵容',985,660)]):
            self.start_stay('登记入住')
            self.rows[705]=rows
            self.assertFalse(self.frame(1.).action)
            self.rows[705]=[('登记入住',1093,659)]
            for t in (3.5,4.,5.):self.assertFalse(self.frame(t).action)
        self.start_stay('登记入住')
        self.entry.interrupt()
        for t in (3.5,4.):self.assertFalse(self.frame(t).action)
        self.start_stay('登记入住')
        self.rows[932][1]=('难度V',990,102)
        self.a[640:660,840:900]=220
        for t in (3.5,4.):self.assertFalse(self.frame(t).action)
        self.assertIsNone(self.entry.retry.point)

    def test_late_page_change_vetoes_stay_press(self):
        self.start_stay('登记入住')
        self.assertFalse(self.frame(3.5).action)
        self.assertEqual(self.frame(4.).action,'click')
        self.rows[705]=[('续订客房',1093,659)]
        self.assertFalse(self.entry.still_valid(self.a,self.v,DEFAULTS))
        self.assertIsNone(self.entry.retry.point)

    def test_preserve_ready_party_even_with_explicit_recommendation(self):
        self.a[580:606,980:1006]=50
        self.rows[705]=[('登记入住',1093,659)]
        self.assertFalse(self.frame(hotel_team=2).action)
        self.assertEqual(self.frame(.2,hotel_team=2).point,(2186,1318))
        self.assertEqual(self.entry.word,'登记入住')

    def test_one_assigned_partner_prevents_replacement(self):
        self.a[580:606,1060:1085]=60
        self.assertIn('保留已有角色',self.frame().label)
        self.assertFalse(self.frame(.8).action)
        self.assertTrue(self.entry.halted)

    def test_empty_requires_four_slots_and_two_observations(self):
        self.assertIn('手动编队',self.frame(hotel_team=4).label)
        self.assertFalse(self.frame(.8).action)
        self.assertEqual(self.frame(1).point,(2370,1080))
        self.entry.record(1)
        self.a[580:606,980:1006]=50
        self.assertIn('保留已有角色',self.frame(3).label)

    def test_skip_unavailable_only_in_automatic_mode(self):
        g=draw('preset','main_badge')
        put(g,'apply',0,102)
        self.rows[725]=[('缺少主控',803,264),('应用',803,366)]
        self.assertEqual(recommended_row(self.v,self.a,g,0),1)
        self.assertIsNone(recommended_row(self.v,self.a,g,1))
        self.assertEqual(recommended_row(self.v,self.a,g,2),1)
        self.entry.sent.add('打开推荐搭档')
        setup=self.entry.setup
        self.assertEqual(self.entry.candidate(self.a,self.v,g,DEFAULTS)[1],(803,366))
        self.rows[705]=[('登记入住',1093,659)]
        self.assertIn('不符',self.frame().label)
        self.assertFalse(team_matches(self.a,setup.faces))

    def test_switch_level_before_difficulty_and_block_locked(self):
        self.assertIn('返回旅馆大厅',self.frame(hotel_level=TIERS[1]).label)
        self.rows[20]=self.rows[20][:1]
        self.rows[682]=[(TIERS[1],1024,604)]
        self.assertFalse(self.frame(.2,hotel_level=TIERS[1]).action)
        self.assertEqual(self.frame(.4,hotel_level=TIERS[1]).point,(2048,1208))
        self.rows[20].append((TIERS[0],112,53))
        self.assertIn('选择难度 I',self.frame(.6,hotel_difficulty=1).label)
        self.assertIn('未解锁',self.frame(.8,hotel_difficulty=5).label)

    def test_level_title_recheck_requires_exact_title_and_same_tier(self):
        def words(img,x,y,r,b,confidence,scale):
            if x==20 and scale==2:return [('希尔怕特旅馆',100,32),(TIERS[0],112,53)]
            return self.rows.get(x,[])
        self.v.words.side_effect=words
        from hotel_setup import level_info
        self.assertEqual(level_info(self.v,self.a),(TIERS[0],4))
        self.rows[20][1]=(TIERS[1],112,53)
        self.assertIsNone(level_info(self.v,self.a))

    def test_select_difficulty_retries_only_on_unchanged_original_level(self):
        self.a[640:660,460:520]=220
        def step(t):return self.frame(t,hotel_difficulty=3)
        for t in (0,3.6,7.2):
            self.assertFalse(step(t).action)
            self.assertEqual(step(t+.5).point,(980,1308))
            self.entry.record(t+.5)
        self.assertFalse(step(11.).action)
        self.assertTrue(self.entry.halted)

    def test_no_tab_retry_after_original_rank_changes(self):
        self.a[640:660,460:520]=220
        self.frame(0,hotel_difficulty=3)
        self.assertEqual(self.frame(.2,hotel_difficulty=3).action,'click')
        self.entry.record(.2)
        self.rows[932][1]=('难度I',990,102)
        self.a[95:110,994]=230
        self.assertFalse(self.frame(4,hotel_difficulty=3).action)
        self.assertIsNone(self.entry.tab_retry.point)

    def test_difficulty_three_scaled_ocr_needs_three_bars_and_unique_tab(self):
        self.a[640:660,460:520]=220
        self.a[670:679,482:502]=170
        self.a[95:110,[994,1000,1006]]=230
        self.rows[705]=[('登记入住',1093,659)]
        for text in ('难度III','难度IIII','难度IIIII'):
            self.rows[932][1]=(text,996,102)
            self.assertEqual(level_info(self.v,self.a),(TIERS[0],3))
        self.assertFalse(self.frame(hotel_difficulty=3).action)
        self.assertEqual(self.frame(.25,hotel_difficulty=3).point,(2186,1318))
        self.a[670:679,292:312]=170
        self.assertIsNone(level_info(self.v,self.a))
        self.a[670:679,292:312]=0
        self.a[95:110,1006]=0
        self.assertIsNone(level_info(self.v,self.a))

    def test_changed_difficulty_aborts_registration(self):
        self.rows[705]=[('登记入住',1093,659)]
        self.assertFalse(self.frame().action)
        self.rows[932][1]=('难度III',990,102)
        self.a[95:110,[994,1000]]=230
        self.a[640:660,270:325]=220
        self.assertEqual(level_info(self.v,self.a),(TIERS[0],2))
        self.assertIn('已取消入住',self.frame(.2).label)
        self.a[670:679,670:700]=220
        self.assertIsNone(level_info(self.v,self.a))

    def test_legacy_glory_does_not_override_explicit_choice(self):
        cfg=dict(DEFAULTS)
        migrate_hotel(cfg,{'hotel_glory':True})
        self.assertEqual(cfg['hotel_level'],TIERS[0])
        cfg.update(hotel_level=TIERS[2],hotel_glory=True)
        migrate_hotel(cfg,cfg)
        self.assertEqual(cfg['hotel_level'],TIERS[2])


class HotelRewards(unittest.TestCase):
    def setUp(self):
        from unittest.mock import Mock
        self.v=Mock()
        self.img=np.zeros((720,1280,3),np.uint8)
        self.hotel=Hotel()
        self.cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,hotel_claim=True)
        self.words={23:[('消耗精力换取奖励',130,223)],19:[('5/12',61,110)],
                    300:[('住宿激励',363,193)],500:[('消耗精力获得住宿激励',640,365)],
                    305:[('放弃',411,507),('x60',577,507),('单倍领取',670,507),
                         ('x120',811,507),('双倍领取',904,507)],1136:[('73/240',1198,40)]}
        self.v.words.side_effect=lambda img,x,*a:self.words.get(x,[])

    def frame(self,stage,t,near=False):
        with patch('hotel.room',return_value=stage),patch('hotel_chest.chest_prompt',return_value=near):
            return self.hotel.observe(self.img,False,self.v,self.cfg,t)

    def open(self):
        self.assertFalse(self.frame('doors',0,True).action)
        seen=self.frame('doors',.3,True)
        self.assertEqual(seen.action,'F')
        self.hotel.record(seen,.3)

    def test_static_reward_marker_in_background_uses_strafe(self):
        self.cfg['background']=True
        with patch('hotel_chest.marker',return_value=(380,160)):
            for i,move in enumerate(('turn_left','turn_left','left')):
                self.assertFalse(self.frame('doors',i).action)
                seen=self.frame('doors',i+.3)
                self.assertEqual(seen.action,move)
                self.hotel.record(seen,i+.3)
        self.assertFalse(self.hotel.chest.spent)

    def test_missing_reward_marker_needs_confirmed_door_objective_to_resume(self):
        self.cfg['background']=True
        self.hotel.route.background=True
        with patch('hotel_chest.marker',return_value=None),patch('hotel.door_objective',return_value=True):
            for i in range(2):
                self.assertFalse(self.frame('doors',i).action)
                seen=self.frame('doors',i+.3)
                self.assertEqual(seen.action,'turn_right')
                self.hotel.record(seen,i+.3)
            self.frame('doors',2)
            self.frame('doors',13)
            self.assertFalse(self.frame('doors',13.3).action)
            self.img[295:359,490:555]=40
            self.assertEqual(self.frame('doors',13.6).action,'menu')
            self.assertNotEqual(self.frame('finish',14).action,'menu')

    def test_final_chest_marker_obscured_only_two_sidesteps_without_prompt(self):
        self.cfg['background']=True
        self.words[19]=[('12/12',61,110)]
        with patch('hotel_chest.marker',side_effect=[(390,140)]*2+[None]*6):
            for i,move in enumerate(('left','left','left','turn_right')):
                self.assertFalse(self.frame('finish',i).action)
                seen=self.frame('finish',i+.3)
                self.assertEqual(seen.action,move)
                self.hotel.record(seen,i+.3)
        self.assertEqual(self.hotel.chest.spent,0)

    def test_last_room_blind_scan_never_saves_or_interacts(self):
        self.cfg['background']=True
        self.words[19]=[('12/12',61,110)]
        with patch('hotel_chest.marker',return_value=None):
            for i,move in enumerate(['turn_right']*2+['back']*14+['left']*10+['right']*16):
                self.assertFalse(self.frame('finish',i).action)
                seen=self.frame('finish',i+.3)
                self.assertEqual(seen.action,move)
                self.hotel.record(seen,i+.3)
            self.assertIn('未退房',self.frame('finish',43).label)
            self.assertFalse(self.hotel.chest.spent)

    def test_default_single_and_no_retry_or_second_chest(self):
        self.open()
        self.assertFalse(self.frame('',1).action)
        click=self.frame('',1.3)
        self.assertEqual((click.action,click.point),('click',(1340,1012)))
        self.hotel.record(click,1.4)
        self.hotel.interrupt()
        self.assertFalse(self.frame('',4).action)
        self.assertEqual(self.hotel.chest.spent,60)
        self.words[19]=[('12/12',61,110)]
        self.words[23].append(('交互后结算本局',100,203))
        for t in (5,5.3):
            self.assertFalse(self.frame('lobby',t,True).action)
        self.assertEqual(self.hotel.result_hits,2)

    def test_balance_and_budget(self):
        from hotel_chest import offer
        self.cfg.update(hotel_double=True,hotel_budget=180)
        for spent,balance,expected in [(0,240,120),(0,119,60),(120,240,60),(180,240,0),(0,59,0),(0,None,0)]:
            self.assertEqual(offer(self.cfg,spent,balance),expected)
        self.cfg['hotel_claim']=False
        self.assertEqual(offer(self.cfg,0,240),0)
        self.assertFalse(self.frame('',0).action)
        self.assertTrue(self.hotel.reward_page)

    def test_unknown_prices_and_low_balance_never_pay(self):
        self.open()
        self.words[305][1]=('x80',577,507)
        for t in (1,2):self.assertFalse(self.frame('',t).action)
        self.words[305][1]=('×60',577,507)
        self.words[1136]=[('59/240',1198,40)]
        self.assertFalse(self.frame('',3).action)
        close=self.frame('',3.3)
        self.assertEqual(close.point,(1932,386))
        self.hotel.record(close,3.4)
        self.assertEqual(self.hotel.chest.spent,0)

    def test_final_chest_with_verified_double(self):
        self.cfg.update(hotel_double=True,hotel_budget=120)
        self.words[19]=[('12/12',61,110)]
        self.words[23].append(('交互后结算本局',100,203))
        self.words[1136]=[('145/240+',1198,40)]
        self.assertFalse(self.frame('lobby',0,True).action)
        seen=self.frame('lobby',.4,True)
        self.assertEqual(seen.action,'F')
        self.hotel.record(seen,.4)
        self.assertFalse(self.frame('',1).action)
        pay=self.frame('',1.3)
        self.assertEqual(pay.point,(1808,1012))
        self.hotel.record(pay,1.4)
        self.assertEqual(self.hotel.chest.spent,120)
        self.assertFalse(self.frame('',20).action)
        self.assertTrue(self.hotel.reward_page)

    def test_drop_plan_and_checked_count(self):
        from hotel_chest import choose_drops,DROP_PAIRS
        self.assertEqual(len(DROP_PAIRS),21)
        self.words[400]=[('取消',525,508),('确认',754,508)]
        for pair,(a,b) in DROP_PAIRS.items():
            self.img.fill(0)
            self.words[507]=[('选择数量',599,243),('0/2',666,243)]
            for count,i in enumerate((a,b)):
                self.assertEqual(choose_drops(self.v,self.img,pair)[1],(403+round(78.5*i),307))
                x=374+round(78.5*i)
                self.img[271:287,x-7:x+7]=240
                self.assertIsNone(choose_drops(self.v,self.img,pair))
                self.words[507][1]=(f'{count+1}/2',666,243)
            self.assertEqual(choose_drops(self.v,self.img,pair),('确认通关奖励',(754,508)))
            other=next(k for k in DROP_PAIRS if k!=pair)
            self.assertEqual(choose_drops(self.v,self.img,other)[1],(722,244))

    def test_mid_run_unverified_drops_never_open(self):
        self.cfg['hotel_drops']='莫戈街惨案 + 灰姑娘'
        self.assertFalse(self.frame('doors',0,True).action)
        self.assertTrue(self.hotel.reward_page)


class HotelReturn(unittest.TestCase):
    def setUp(self):
        self.cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True)
        self.hotel=Hotel()
        self.img=np.zeros((720,1280,3),np.uint8)
        self.v=Mock()
        self.words={19:[('12/12',62,111)],23:[('交互后结算本局',101,203)]}
        self.v.words.side_effect=lambda img,x,*a:self.words.get(x,[])
        self.now=0

    def frame(self,stage='lobby',world=False):
        self.now+=.3
        with patch('hotel.room',return_value=stage),patch('daily_vision.navigation',return_value='world' if world else ''):
            return self.hotel.observe(self.img,False,self.v,self.cfg,self.now)

    def confirmed(self,action,stage='lobby',point=None):
        self.assertFalse(self.frame(stage).action)
        step=self.frame(stage)
        self.assertEqual(step.action,action,step.label)
        if point:self.assertEqual(step.point,point)
        if action:self.hotel.record(step,self.now)
        return step

    def test_low_checkout_caption_next_to_incentive(self):
        self.confirmed('')
        self.words[0]=[('退房离店',157,350),('住宿激励',291,389)]
        self.confirmed('turn_left')

    def test_checkout_stalled_turn_uses_bounded_strafe_and_stops_for_chest(self):
        self.hotel.route.background=True
        self.confirmed('')
        self.words[0]=[('退房离店',840,216)]
        self.confirmed('turn_right')
        self.confirmed('turn_right')
        self.confirmed('right')
        self.words[594]=[('F',632,375),('住宿激励',718,375)]
        self.confirmed('back')
        self.assertEqual(self.hotel.chest.spent,0)

    def test_checkout_static_camera_widens_view_without_opening_chest(self):
        self.hotel.route.background=True
        self.confirmed('')
        self.words[0]=[('住宿激励',544,135)]
        self.confirmed('turn_left')
        self.confirmed('turn_left')
        for _ in range(6):self.confirmed('back')
        self.confirmed('left')
        self.words[0].append(('退房离店',527,196))
        self.confirmed('walk')
        self.assertEqual(self.hotel.chest.spent,0)

    def test_checkout_approaches_instead_of_reversing_strafe(self):
        self.hotel.route.background=True
        self.confirmed('')
        for x in (432,632,655):
            self.words[0]=[('退房',x,104),('住宿激励',1146,194)]
            self.confirmed('near')

    def test_high_checkout_door_next_to_chest_guides_movement_only(self):
        self.hotel.route.background=True
        self.confirmed('')
        self.img[165:250,750:870]=(230,182,172)
        self.img[40:360,470:593]=(230,182,172)
        self.confirmed('walk')
        self.words[594]=[('F',632,375),('住宿激励',718,375)]
        self.confirmed('back')

    def test_checkout_through_both_menus_never_registers(self):
        self.confirmed('')
        self.assertFalse(self.hotel.manual_finish)
        self.words[0]=[('退房离店',543,144)]
        self.confirmed('walk')
        self.words[642]=[('退房离店',718,375)]
        self.confirmed('F')
        self.now+=2
        self.confirmed('')
        self.words[440]=[('重新挑战',751,659)]
        self.confirmed('','result')
        self.words[440].append(('退出',530,659))
        self.confirmed('click','result',(1060,1318))
        self.hotel.interrupt()
        self.hotel=Hotel(self.hotel.chest,self.hotel.checkout)
        self.now+=12
        self.confirmed('','result')
        self.words[20]=[('希尔伯特旅馆',110,33),(TIERS[0],122,51)]
        self.confirmed('click','',(2472,82))
        self.now+=2
        self.confirmed('','')
        self.words[20].pop()
        self.confirmed('click','',(2472,82))
        self.now+=2
        self.words.clear()
        self.frame('',True)
        self.assertFalse(self.hotel.checkout.halted)
        self.assertIn('已退房并返回大世界',self.frame('',True).label)
        self.assertTrue(self.hotel.checkout.halted)
        self.assertFalse(self.hotel.entry.clicked)

    def test_chest_next_to_door_blocks_interaction(self):
        self.words[19]=[('8/8',62,111)]
        self.words[642]=[('退房离店',718,375)]
        self.words[594]=[('F',632,375),('住宿激励',718,375)]
        self.confirmed('')
        self.confirmed('back')
        self.words.clear()
        self.confirmed('','')
        self.now+=95
        self.assertFalse(self.frame('').action)
        self.assertTrue(self.hotel.checkout.halted)
        self.assertEqual(self.hotel.chest.spent,0)

    def test_no_checkout_while_chest_remaining_or_not_final(self):
        self.words[19]=[('5/12',62,111)]
        self.words[642]=[('退房离店',718,375)]
        self.confirmed('')
        self.assertFalse(self.hotel.checkout.phase)
        self.words[19]=[('12/12',62,111)]
        self.cfg['hotel_claim']=True
        self.words[23].append(('消耗精力换取奖励',130,223))
        self.words[594]=[('F',632,375),('住宿激励',718,375)]
        self.confirmed('F')
        self.assertEqual(self.hotel.chest.phase,'open')
        self.assertFalse(self.hotel.checkout.phase)

    def test_take_over_result_and_dismiss_only_after_exit(self):
        self.words[515]=[('点击空白区域关闭',640,660)]
        self.confirmed('','result')
        self.confirmed('','')
        self.words[440]=[('退出',530,659),('重新挑战',751,659)]
        self.confirmed('click','result',(1060,1318))
        self.now+=2
        self.confirmed('click','',(1280,1320))
        self.now+=2
        self.confirmed('','')


class HotelBattleHold(unittest.TestCase):
    """A live hotel fight must keep holding attack even when count/HP OCR fails."""

    def run_battle(self,hotel_seen,guard_seen):
        from unittest.mock import Mock
        from worker import Worker
        from vision import Seen

        worker=Worker()
        cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,
                 auto_combat=True,background=False,assume_combat=True)
        worker.configure(cfg,True)
        worker.attack=Mock()
        worker.attack.held=False
        worker.attack.posted=None
        worker.attack.update.return_value=True
        guard_frames=iter(list(guard_seen)+[None]*30)
        hotel_frames=iter(list(hotel_seen)+[Seen('希尔伯特旅馆 · 等待手动操作')]*30)
        waits={'n':0}
        def stop(_):
            waits['n']+=1
            return waits['n']>80
        with (patch('worker.Capture') as cam,patch('worker.Vision'),patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.perform') as perform,
              patch('worker.background_input') as background,patch('worker.Setup'),
              patch('worker.CLOCK',return_value=100.),patch.object(worker.exit,'wait',side_effect=stop),
              patch('worker.Guard.observe',side_effect=lambda *a,**k: next(guard_frames,None)),
              patch('worker.Hotel.observe',
                    side_effect=lambda *a,**k: next(hotel_frames,Seen('希尔伯特旅馆 · 等待手动操作'))),
              patch('worker.Hotel.record'),patch('worker.verified_this_run',return_value=False)):
            win.GetForegroundWindow.return_value=1
            win.IsIconic.return_value=False
            win.IsWindow.return_value=True
            cam.return_value.grab.return_value=np.zeros((720,1280,3),np.uint8)
            worker.loop()
        return worker.attack,perform,background

    def test_hold_attack_while_hotel_waits_for_count_or_hp(self):
        from vision import Seen
        attack,perform,background=self.run_battle(
            [Seen('希尔伯特旅馆 · 等待确认击败计数'),
             Seen('希尔伯特旅馆 · 等待确认首领血条'),
             Seen('希尔伯特旅馆 · 等待限时击败目标'),
             Seen('希尔伯特旅馆 · 按键提示 · 右键化解','guard',(10,20))],
            [('战斗中',(),''),('战斗中',(),''),('战斗中',(),''),
             ('按键提示 · 右键化解',(10,20),'guard')])
        self.assertEqual(attack.update.call_count,4)
        self.assertEqual(perform.call_args.args[1],'guard')
        self.assertTrue(attack.update.call_args.kwargs['reaction'])
        self.assertFalse(perform.call_args.args[3]['holding_attack'])
        background.assert_not_called()

    def test_hold_attack_stops_when_count_is_complete_or_room_proof_is_lost(self):
        from vision import Seen
        attack,perform,background=self.run_battle(
            [Seen('希尔伯特旅馆 · 等待确认击败计数'),
             Seen('希尔伯特旅馆 · 击败 3/3 · 已完成'),
             Seen('希尔伯特旅馆 · 请先显示旅馆房间进度')],
            [('战斗中',(),''),('战斗中',(),''),('战斗中',(),'')])
        self.assertEqual(attack.update.call_count,1)
        perform.assert_not_called()
        background.assert_not_called()
