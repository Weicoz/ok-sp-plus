"""Standalone Win32 test. Messages are restricted to an invisible local test window."""
import time,unittest
from unittest.mock import patch
from screen import w,win32api,win32con as wc
from actions import background_input, DEFAULTS, perform, BasicAttack, InputAttempt
from vision import Seen

class Background(unittest.TestCase):
    def test_foreground_shop_crossing_releases_w_on_focus_loss(self):
        from actions import duration
        cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,hotel_cross=True)
        self.assertEqual(duration('walk',cfg,0),1.08)
        for option in ('hotel','hotel_route','hotel_cross'):
            self.assertEqual(duration('walk',dict(cfg,**{option:False}),0),.46)
        with (patch('actions.w') as win,patch('actions.down',return_value=False),
              patch('actions.is_game',return_value=True),patch('actions.send') as send,
              patch('actions.time.sleep') as wait):
            win.GetForegroundWindow.return_value=10
            win.GetClientRect.return_value=(0,0,1280,720)
            wait.side_effect=lambda _:setattr(win.GetForegroundWindow,'return_value',12)
            seen=Seen('希尔伯特旅馆 · 直穿补给商店门槛','walk',(1038,160))
            self.assertFalse(perform(10,'walk',seen,cfg,lambda:True,(720,1280)))
            self.assertEqual([c.args for c in send.call_args_list],[('walk',False),('walk',True)])

    def test_foreground_hotel_card_uses_the_selected_number_without_mouse_motion(self):
        import actions
        cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True)
        with (patch('actions.w') as win,patch('actions.down',return_value=False),
              patch('actions.is_game',return_value=True),patch('actions.send') as send,
              patch('actions.win32api.SetCursorPos') as cursor,patch('actions.duration',return_value=0)):
            win.GetForegroundWindow.return_value=10
            win.GetClientRect.return_value=(0,0,1280,720)
            for vk,x,expected in [('2',664,'1'),('2',1280,'2'),('2',1876,'3'),('G',664,'G')]:
                send.reset_mock()
                seen=Seen('希尔伯特旅馆 · 选卡','hotel_card',(x,444))
                with patch.dict(actions.VIRTUAL,hotel_card=ord(vk)):
                    self.assertTrue(perform(10,'hotel_card',seen,cfg,lambda:True,(720,1280)))
                self.assertEqual([(c.args,c.kwargs) for c in send.call_args_list],
                                 [(('hotel_card',up),dict(vk=ord(expected))) for up in (False,True)])
            cursor.assert_not_called()

    def test_hotel_search_widens_only_the_scan_without_moving_the_cursor(self):
        from actions import post_turn
        with (patch('actions.w') as win,patch('actions.win32api.SetCursorPos') as cursor):
            for width in (1280,2560):
                for search,x,expected in ((True,1860,522*width//1280),(False,1860,width*29//100),
                                          (False,1360,72*width//1280)):
                    win.PostMessage.reset_mock()
                    seen=Seen('门标','turn_right',(x,400))
                    cfg=dict(hotel=True,hotel_route=True,hotel_search=search)
                    self.assertTrue(post_turn(10,'turn_right',seen,(width*9//16,width),cfg,lambda:True))
                    moves=[call.args[3]&65535 for call in win.PostMessage.call_args_list]
                    self.assertEqual(moves,[width//2,width//2+expected])
            cursor.assert_not_called()

    def test_hotel_recenter_balances_middle_button_on_cancel_without_desktop(self):
        with (patch('actions.w') as win,patch('actions.u') as user,patch('actions.time.sleep'),
              patch('actions.is_game',return_value=True),patch('actions.down',return_value=False),
              patch('actions.win32api.SetCursorPos') as cursor,
              patch('actions.win32process.GetWindowThreadProcessId',return_value=(123,456))):
            win.GetForegroundWindow.return_value=20
            win.IsIconic.return_value=False
            win.GetClientRect.return_value=(0,0,1280,720)
            cfg=dict(background=True,hotel=True,hotel_start=True,hotel_route=True,hotel_reframe=True)
            for cancel in (None,wc.WM_KEYDOWN,wc.WM_MBUTTONDOWN):
                win.PostMessage.reset_mock()
                def allowed():return all(c.args[1]!=cancel for c in win.PostMessage.call_args_list)
                seen=Seen('希尔伯特旅馆 · 侧移寻找门标','left',(1280,720))
                self.assertEqual(background_input(10,'left',seen,cfg,allowed,(720,1280)),not cancel)
                middle=[] if cancel==wc.WM_KEYDOWN else [wc.WM_MBUTTONDOWN,wc.WM_MBUTTONUP]
                self.assertEqual([c.args[1] for c in win.PostMessage.call_args_list],
                                 [wc.WM_ACTIVATEAPP,wc.WM_KEYDOWN,*middle,wc.WM_KEYUP,wc.WM_ACTIVATEAPP])
            win.SetForegroundWindow.assert_not_called()
            cursor.assert_not_called()
            user.SendInput.assert_not_called()

    def test_scoped_yaw_releases_client_state_on_cancel_without_desktop_input(self):
        from actions import post_turn
        with (patch('actions.w') as win,patch('actions.u') as user,patch('actions.time.sleep'),
              patch('actions.win32api.SetCursorPos') as cursor,
              patch('actions.win32process.GetWindowThreadProcessId',return_value=(123,456))):
            win.GetForegroundWindow.return_value=20
            for cfg in (dict(hotel=True,hotel_route=True),dict(daily_nav=True,weekly_nav=True)):
                for cancelled in (False,True):
                    win.PostMessage.reset_mock()
                    seen=Seen('转向','turn_left',(800,360))
                    checks=iter([True,True,not cancelled,True])
                    self.assertEqual(post_turn(10,'turn_left',seen,(720,1280),cfg,
                                               checks.__next__,owner=(123,456)),not cancelled)
                    messages=[c.args for c in win.PostMessage.call_args_list]
                    self.assertEqual(messages[0],(10,wc.WM_ACTIVATEAPP,1,123))
                    self.assertEqual(messages[-1],(10,wc.WM_ACTIVATEAPP,0,123))
                    self.assertEqual([m[1] for m in messages[1:-1]],[wc.WM_MOUSEMOVE]*(1 if cancelled else 2))
                    if not cancelled:self.assertLess(messages[2][3]&0xffff,640)
            win.SetForegroundWindow.assert_not_called()
            cursor.assert_not_called()
            user.SendInput.assert_not_called()

    def test_weekly_trial_revalidates_and_retries_only_before_press(self):
        with (patch('actions.w') as win,patch('actions.is_game',return_value=True),
              patch('actions.win32process.GetWindowThreadProcessId',return_value=(123,456)),
              patch('actions.down',return_value=False),patch('actions.time.sleep'),
              patch('actions._attack_app_state',return_value=True) as state,
              patch('actions.cursor_message') as gesture):
            win.GetForegroundWindow.return_value=20
            win.IsIconic.return_value=False
            win.GetClientRect.return_value=(0,0,1280,720)
            cfg=dict(background=True,daily_nav=True,prepare_combat=True,weekly_nav=True,
                     cursor_sync=True,weekly_confirm=lambda:True,attempt=InputAttempt())
            def run():
                return background_input(10,'click',Seen('每日任务','click',(1508,854)),cfg,
                                        lambda:True,(720,1280))
            def busy(*args,attempt,**kw):
                self.assertIs(args[6],cfg['weekly_confirm'])
                attempt.cursor_busy='鼠标移动'
                attempt.pressed=gesture.call_count==2
                return False
            gesture.side_effect=busy
            self.assertFalse(run())
            self.assertEqual(gesture.call_count,2)
            self.assertTrue(cfg['attempt'].pressed)
            self.assertEqual([c.args[2] for c in state.call_args_list],[True,False,True,False])
            win.SetForegroundWindow.assert_not_called()
            cfg.update(cursor_sync=False,weekly_confirm=lambda:False)
            self.assertFalse(run())
            win.PostMessage.assert_not_called()

    def test_overlay_turn_needs_foreground_capture_for_physical_motion(self):
        with (patch('actions.w') as win, patch('actions.u') as user,
              patch('actions.is_game',return_value=True),patch('actions.down',return_value=False)):
            win.GetForegroundWindow.return_value=10
            win.IsIconic.return_value=False
            win.GetClientRect.return_value=(0,0,1280,720)
            win.GetCursorPos.return_value=(640,360)
            win.WindowFromPoint.return_value=20
            win.ClientToScreen.side_effect=lambda h,p:p
            user.SendInput.return_value=1
            cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,allow_covered_input=True)
            def turn():
                return perform(10,'turn_right',Seen('门','turn_right',(1500,340)),cfg,lambda:True,(720,1280))
            def clip(ref):
                ref._obj[:]=(1,1,1279,719)
                return True
            user.GetClipCursor.return_value=False
            self.assertTrue(turn())
            user.SendInput.assert_not_called()
            user.GetClipCursor.side_effect=clip
            self.assertTrue(turn())
            win.GetCursorPos.return_value=(1278,360)
            with patch('actions.win32api.SetCursorPos') as move:
                move.side_effect=lambda point:setattr(win.GetCursorPos,'return_value',point)
                cfg['cursor_sync']=False
                self.assertTrue(turn())
                move.assert_not_called()
                cfg['cursor_sync']=True
                self.assertTrue(turn())
                move.assert_called_once_with((640,360))
            win.GetForegroundWindow.return_value=20
            self.assertFalse(turn())
            self.assertEqual(user.SendInput.call_count,2)

    def test_guard_over_overlay_uses_only_game_messages_during_auto_combat(self):
        with (patch('actions.w') as win,patch('actions.is_game',return_value=True),
              patch('actions.win32process.GetWindowThreadProcessId',return_value=(8,88)),
              patch('actions.down',return_value=False),patch('actions.send') as physical):
            win.GetForegroundWindow.return_value=10
            win.GetClientRect.return_value=(0,0,1280,720)
            win.WindowFromPoint.return_value=20
            win.IsIconic.return_value=False
            opts=dict(DEFAULTS,auto_combat=True,holding_attack=True,background=True)
            def guard():
                return perform(10,'guard',Seen('提示','guard'),opts,lambda:True,(720,1280))
            self.assertTrue(guard())
            pos=360<<16|640
            self.assertEqual([c.args for c in win.PostMessage.call_args_list],
                             [(10,wc.WM_RBUTTONDOWN,wc.MK_RBUTTON|wc.MK_LBUTTON,pos),
                              (10,wc.WM_RBUTTONUP,wc.MK_LBUTTON,pos)])
            for key in ('guard','background','combat_background','auto_combat'):
                opts[key]=False
                self.assertFalse(guard())
                opts[key]=True
            self.assertEqual(win.PostMessage.call_count,2)
            physical.assert_not_called()

    def test_background_quest_turn_is_bounded(self):
        from quest import Quest,Objective
        q=Quest()
        obj=Objective('目标','前往目标',25)
        self.assertEqual(q.navigation(obj,(1090,300),True).action,'turn_right')
        self.assertEqual(q.navigation(obj,(173,300),True).action,'turn_left')
        self.assertEqual(q.navigation(obj,(404,300),True).action,'left')
        q.turns=8
        self.assertFalse(q.navigation(obj,(173,300),True).action)

    def test_messages(self):
        events=[]
        def listener(h,msg,wp,lp):
            if msg in (wc.WM_MOUSEWHEEL,wc.WM_ACTIVATE,wc.WM_MOUSEMOVE,wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP,wc.WM_KEYDOWN,wc.WM_KEYUP,
                       wc.WM_RBUTTONDOWN,wc.WM_RBUTTONUP,wc.WM_MBUTTONDOWN,wc.WM_MBUTTONUP):
                events.append((msg,wp,lp & 0xffffffff))
                return 0
            return w.DefWindowProc(h,msg,wp,lp)
        window=w.WNDCLASS()
        window.lpfnWndProc=listener
        window.lpszClassName='OKSP_Offline_Message_Test'
        window.hInstance=win32api.GetModuleHandle(None)
        atom=w.RegisterClass(window)
        h=w.CreateWindow(atom,'OK-SP test',wc.WS_POPUP,0,0,1280,720,0,0,window.hInstance,None)
        try:
            with patch('actions.is_game',side_effect=lambda handle:handle==h),patch('actions.send') as physical,patch('actions.win32api.SetCursorPos') as cursor:
                def op(move,cfg=DEFAULTS,allowed=lambda:True):
                    ok=background_input(h,move,Seen("test","next",(1200,750)),cfg,allowed,(720,1280))
                    w.PumpWaitingMessages()
                    return ok
                self.assertFalse(op('F',dict(DEFAULTS,background=False)))
                # This test asserts the pure message sequence. Cursor syncing is
                # covered separately in test_cursor_click_default_on.
                for key in ('F','Space','click','hold'):
                    self.assertTrue(op(key,dict(DEFAULTS,hold=60,cursor_sync=False)))
                self.assertEqual([m for m,_,_ in events],[256,257,256,257,512,513,514,513,514])
                self.assertEqual([v for _,v,_ in events[:4]],[70,70,32,32])
                self.assertTrue(events[1][2]&0xc0000000==0xc0000000)
                self.assertEqual(events[5][2],375<<16|600)
                self.assertEqual(events[7][2],360<<16|640)
                self.assertFalse(op('hold',allowed=iter([True,True,True,False]).__next__))
                self.assertEqual([m for m,_,_ in events[-2:]],[513,514])
                n=len(events)
                for key in ('guard','dodge','attack','hotel_e','hotel_q'):
                    self.assertFalse(op(key,dict(DEFAULTS,hotel=True,hotel_e=True,hotel_q=True)))
                self.assertEqual(len(events),n)
                for key,vk in [('walk',87),('near',87),('left',65),('right',68),('back',83)]:
                    self.assertTrue(op(key,dict(DEFAULTS,quest=True)))
                    self.assertEqual([(m,v) for m,v,_ in events[-2:]],[(256,vk),(257,vk)])
                self.assertFalse(op('turn_right',dict(DEFAULTS,quest=True)))
                turn=Seen('任务转向','turn_left',(200,720))
                for enabled in (False,True):
                    opts=dict(DEFAULTS,quest=True,navigate=enabled)
                    self.assertEqual(background_input(h,'turn_left',turn,opts,lambda:True,(720,1280)),enabled)
                    w.PumpWaitingMessages()
                self.assertEqual([m for m,_,_ in events[-2:]],[wc.WM_MOUSEMOVE]*2)
                self.assertFalse(op('attack',dict(DEFAULTS,quest=True,quest_fight=True)))
                daily=dict(DEFAULTS,prepare_combat=True,daily_nav=True)
                for key in ('menu','todo','scroll_down','turn_left'):
                    self.assertFalse(op(key))
                    self.assertTrue(op(key,daily))
                self.assertEqual([m for m,_,_ in events[-8:]],[256,257,256,257,512,522,512,512])
                self.assertEqual(events[-5][1],wc.VK_F2)
                self.assertFalse(op('turn_right',daily))
                self.assertTrue(DEFAULTS['background'] and DEFAULTS['combat_background'])
                setup=dict(DEFAULTS,auto_combat=True,prepare_combat=True,cursor_sync=False)
                for key in ('menu','scroll_up','click'):
                    self.assertTrue(op(key,setup))
                    self.assertFalse(op(key,dict(setup,background=False)))
                self.assertFalse(op('todo',setup))
                for key,vk in [('settings_next',ord('E')),('settings_prev',ord('Q'))]:
                    self.assertFalse(op(key))
                    self.assertFalse(op(key,dict(DEFAULTS,auto_combat=True)))
                    for opts in (daily,setup):
                        start=len(events)
                        self.assertTrue(op(key,opts))
                        self.assertEqual([(m,v) for m,v,_ in events[start:]],
                                         [(wc.WM_KEYDOWN,vk),(wc.WM_KEYUP,vk)])
                        self.assertTrue(events[-1][2]&0xc0000000==0xc0000000)
                        self.assertFalse(op(key,opts,allowed=lambda:False))
                physical.assert_not_called()
                cursor.assert_not_called()
                self.assertTrue(op('attack',dict(DEFAULTS,quest=True,quest_fight=True,verified_battle=True)))
                self.assertTrue(op('guard',dict(DEFAULTS,verified_battle=True)))
                hotel=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,cursor_sync=False)
                def room(move,options=hotel):
                    seen=Seen('希尔伯特旅馆 · 测试',move,(1200,750))
                    ok=background_input(h,move,seen,options,lambda:True,(720,1280))
                    w.PumpWaitingMessages()
                    return ok
                for key in ('walk','turn_left','F','back','left','right','click','hotel_card'):
                    self.assertFalse(room(key,dict(hotel,hotel_start=False)))
                    start=len(events)
                    self.assertTrue(room(key))
                    self.assertNotIn(wc.WM_ACTIVATE,[m for m,_,_ in events[start:]])
                self.assertEqual(events[-2][1],ord('2'))
                for x,key in ((684,'1'),(1280,'2'),(1876,'3'),(664,'1'),(1896,'3')):
                    card=Seen('希尔伯特旅馆 · 按快捷键选卡','hotel_card',(x,444))
                    self.assertTrue(background_input(h,'hotel_card',card,hotel,lambda:True,(720,1280)))
                    w.PumpWaitingMessages()
                    self.assertEqual([(m,k) for m,k,_ in events[-2:]],[(256,ord(key)),(257,ord(key))])
                from hotel_resume import PAUSE_LABEL
                self.assertFalse(room('menu'))
                self.assertTrue(background_input(h,'menu',Seen(PAUSE_LABEL,'menu'),hotel,lambda:True,(720,1280)))
                w.PumpWaitingMessages()
                self.assertEqual([(m,k) for m,k,_ in events[-2:]],[(256,27),(257,27)])
                start=len(events)
                self.assertTrue(background_input(h,'walk',Seen('希尔伯特旅馆 · 斜穿金色门槛','walk',(385,920)),
                                 dict(hotel,hotel_diagonal=True),lambda:True,(720,1280)))
                w.PumpWaitingMessages()
                self.assertEqual([(m,k) for m,k,_ in events[start:]],
                                 [(256,87),(256,65),(257,65),(257,87)])
                for label,point,side in [('向右斜穿金色门槛',(1342,160),68),
                                         ('向右斜穿金色门槛',(1150,160),68),
                                         ('向左斜穿补给商店门槛',(826,920),65)]:
                    start=len(events)
                    self.assertTrue(background_input(h,'walk',Seen('希尔伯特旅馆 · '+label,'walk',point),
                                     dict(hotel,hotel_diagonal=side==65),lambda:True,(720,1280)))
                    w.PumpWaitingMessages()
                    self.assertEqual([(m,k) for m,k,_ in events[start:]],
                                     [(256,87),(256,side),(257,side),(257,87)])
                self.assertFalse(room('hotel_card',dict(hotel,hotel_route=False)))
                self.assertFalse(room('attack'))
                self.assertTrue(room('attack',dict(hotel,verified_battle=True)))
                # Drive the actual daily dispatcher against the same hidden window.
                from daily import Route
                from daily_vision import Plan
                from unittest.mock import Mock
                route=Mock(plan=Plan(cursor_sync=False),h=h,stamp=0,shape=(720,1280))
                route.valid.return_value=True
                with patch('daily.clock',return_value=0),patch('daily.focus') as focus:
                    start=len(events)
                    Route.send(route,'click',(458,159))
                    Route.send(route,'turn_right',(848,180))
                    Route.send(route,'F')
                    w.PumpWaitingMessages()
                    focus.assert_not_called()
                    physical.assert_not_called()
                    cursor.assert_not_called()
                    self.assertEqual([event[0] for event in events[start:]],
                                     [512,513,514,512,512,256,257])
                    self.assertEqual(events[start+1][2],159<<16|458)
                # Background combat never uses the physical input route.
                cfg=dict(DEFAULTS,auto_combat=True,combat_background=True)
                attack=BasicAttack()
                def hold(opts):
                    return attack.update(h,True,lambda:True,(720,1280),opts)
                with patch('actions.down',return_value=False):
                    for disabled in ('background','auto_combat','combat_background'):
                        off=dict(cfg,**{disabled:False})
                        self.assertFalse(hold(off))
                        self.assertFalse(hold(off))
                        self.assertFalse(op('guard',off))
                        self.assertFalse(op('dodge',off))
                    n=len(events)
                    self.assertFalse(hold(cfg))
                    self.assertTrue(hold(cfg))
                    self.assertTrue(hold(cfg))
                    attack.last-=1
                    attack.watch()
                    self.assertTrue(op('guard',cfg))
                    self.assertTrue(op('dodge',cfg))
                    self.assertEqual([m for m,_,_ in events[n:]],
                                     [wc.WM_MBUTTONDOWN,wc.WM_MBUTTONUP,wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP,wc.WM_RBUTTONDOWN,
                                      wc.WM_RBUTTONUP,wc.WM_KEYDOWN,wc.WM_KEYUP])
                    self.assertEqual(events[-2][1],wc.VK_SHIFT)
                    self.assertIsNone(attack.posted)
                    self.assertFalse(op('dodge',dict(cfg,dodge=False)))
                    self.assertFalse(op('guard',dict(cfg,hotel=True)))
                physical.assert_not_called()
                cursor.assert_not_called()
        finally:
            w.DestroyWindow(h)
            w.UnregisterClass(atom,window.hInstance)

    def test_covered_combat_uses_messages_and_releases_on_focus_change(self):
        with (patch('actions.w') as win,patch('actions.send') as physical,
              patch('actions.is_game',return_value=True),patch('actions.down',return_value=False),
              patch('actions.win32process.GetWindowThreadProcessId',return_value=(2,3))):
            win.GetForegroundWindow.return_value=10
            win.WindowFromPoint.return_value=30
            win.IsIconic.return_value=False
            win.GetClientRect.return_value=(0,0,1280,720)
            attack=BasicAttack()
            cfg=dict(DEFAULTS,auto_combat=True,combat_background=True)
            def hold():return attack.update(10,False,lambda:True,(720,1280),cfg)
            self.assertFalse(hold())
            self.assertTrue(hold())
            attack.watch()
            self.assertTrue(attack.posted)
            win.GetForegroundWindow.return_value=30
            attack.watch()
            self.assertIsNone(attack.posted)
            self.assertEqual([c.args[1] for c in win.PostMessage.call_args_list],[519,520,513,514])
            physical.assert_not_called()

    def test_background_release_and_no_foreground_fallback(self):
        cfg=dict(DEFAULTS,auto_combat=True,combat_background=True)
        with patch('actions.w') as win,patch('actions.send') as physical,patch('actions.is_game',return_value=True), \
             patch('actions.win32process.GetWindowThreadProcessId',return_value=(2,3)) as pid, \
             patch('actions.down',return_value=False) as key:
            win.IsWindow.return_value=True
            win.GetForegroundWindow.return_value=30
            win.IsIconic.return_value=False
            win.GetClientRect.return_value=(0,0,1280,720)
            attack=BasicAttack()
            def hold():return attack.update(10,True,lambda:True,(720,1280),cfg)
            for stop in ('focus','minimized','F8','new owner'):
                attack.end_battle()
                self.assertFalse(hold())
                self.assertTrue(hold())
                if stop=='focus':win.GetForegroundWindow.return_value=10
                if stop=='minimized':win.IsIconic.return_value=True
                if stop=='F8':key.return_value=True
                if stop=='new owner':pid.return_value=(2,5)
                attack.watch()
                self.assertIsNone(attack.posted)
                if stop!='new owner':self.assertFalse(hold())
                expected=[wc.WM_ACTIVATEAPP,519,520,513]
                if stop!='new owner':expected.append(514)
                if stop in ('minimized','F8'):expected.append(wc.WM_ACTIVATEAPP)
                self.assertEqual([c.args[1] for c in win.PostMessage.call_args_list],expected)
                win.PostMessage.reset_mock()
                key.return_value=False
                win.GetForegroundWindow.return_value=30
                win.IsIconic.return_value=False
            physical.assert_not_called()

    def test_lock_once_per_fight_and_keep_hold_through_prompts(self):
        with (patch('actions.w') as win,patch('actions.send') as send,
              patch('actions.is_game',return_value=True),patch('actions.down',return_value=False),
              patch('actions.win32process.GetWindowThreadProcessId',return_value=(1,2))):
            win.GetForegroundWindow.return_value=win.WindowFromPoint.return_value=10
            win.IsIconic.return_value=False
            win.GetClientRect.return_value=(0,0,1280,720)
            attack=BasicAttack()
            def frame():return attack.update(10,False,lambda:True,(720,1280))
            self.assertFalse(frame())
            send.assert_not_called()
            self.assertTrue(frame())
            with patch.object(win,'GetCursorInfo',return_value=(0,0,(0,0))):
                def sustain():return attack.sustain(10,False,lambda:True,(720,1280),{})
                self.assertTrue(sustain())
                attack.last_combat-=6
                self.assertFalse(sustain())
            for move in ('guard','dodge'):
                self.assertTrue(frame())
                self.assertTrue(perform(10,move,Seen('提示',move,()),{},lambda:True,(720,1280)))
            self.assertEqual([c.args for c in send.call_args_list],
                [('lock_on',False),('lock_on',True),('attack',False),('guard',False),
                 ('guard',True),('dodge',False),('dodge',True)])
            win.GetForegroundWindow.return_value=20
            attack.watch()
            send.assert_called_with('attack',True)
            win.GetForegroundWindow.return_value=10
            frame()
            frame()
            self.assertEqual(sum(c.args==('lock_on',False) for c in send.call_args_list),1)
            attack.end_battle()
            frame()
            frame()
            attack.end_battle()
            self.assertEqual(sum(c.args==('lock_on',False) for c in send.call_args_list),2)
            send.assert_called_with('attack',True)

    def test_cursor_returns_to_original_location(self):
        from actions import cursor_message
        old,goal=(20,31),(803,218)
        with patch('actions.w') as win,patch('actions.win32api.SetCursorPos') as move, \
                patch('actions.down',side_effect=lambda vk:vk==27),patch('actions.time.sleep') as sleep:
            win.ClientToScreen.return_value=goal
            # The cursor moves, then stops for three 0.1 s samples before the
            # click is allowed to continue. Restore goes to the quiet position.
            win.GetCursorPos.side_effect=[old,(22,31),(22,31),(25,31),(25,31),
                                          (26,31),(26,31),(26,31),(26,31),(26,31),goal,goal]
            self.assertTrue(cursor_message(10,780,180,123,lambda:True,lambda:True,None))
            self.assertEqual([c.args[0] for c in move.call_args_list],[goal,(26,31)])
            self.assertEqual([c.args[1] for c in win.PostMessage.call_args_list],
                             [wc.WM_MOUSEMOVE,wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
            self.assertEqual([c.args[0] for c in sleep.call_args_list],[.03,.1,.1,.1,.025,.025,.02])
            self.assertTrue(all(c.args[0]==10 for c in win.PostMessage.call_args_list))
            win.GetCursorPos.side_effect=[old,old,old,goal,(107,114)]
            move.reset_mock()
            self.assertTrue(cursor_message(10,780,180,123,lambda:True,lambda:True,None))
            # The game moved the cursor after the click. The guarded path never
            # drags it back over whatever the game or user did meanwhile.
            move.assert_called_once_with(goal)
            win.GetCursorPos.side_effect=[old,old]
            win.PostMessage.reset_mock()
            self.assertFalse(cursor_message(10,780,180,123,lambda:True,lambda:True,lambda:False))
            win.PostMessage.assert_not_called()

    def test_cursor_pause_timeout_after_ten_seconds(self):
        from actions import cursor_message, InputAttempt
        goal=(803,218)
        tick=[0]
        def moving():
            tick[0]+=1
            return (tick[0]%2,7)
        attempt=InputAttempt()
        with patch('actions.w') as win,patch('actions.win32api.SetCursorPos') as move, \
                patch('actions.down',return_value=False),patch('actions.time.sleep') as sleep:
            win.ClientToScreen.return_value=goal
            win.GetCursorPos.side_effect=lambda:moving()
            self.assertFalse(cursor_message(10,780,180,123,lambda:True,lambda:True,None,
                                            attempt=attempt))
            self.assertTrue(attempt.cursor_wait_timeout)
            move.assert_not_called()
            win.PostMessage.assert_not_called()
            waits=[c.args[0] for c in sleep.call_args_list]
            self.assertEqual(waits[0],.03)
            self.assertEqual(sum(w==.1 for w in waits),100)
            self.assertAlmostEqual(sum(waits),10.03,places=6)

    def test_cursor_timing_and_stop_during_refresh(self):
        from actions import cursor_message
        old,goal=(21,31),(803,218)
        with patch('actions.w') as win,patch('actions.win32api.SetCursorPos') as move, \
                patch('actions.down',return_value=False),patch('actions.time.sleep') as delay:
            win.ClientToScreen.return_value=goal
            win.GetCursorPos.side_effect=[old,old,old,goal,goal]
            self.assertTrue(cursor_message(10,780,180,123,lambda:True,lambda:True,None))
            waits=[call.args[0] for call in delay.call_args_list]
            self.assertAlmostEqual(waits[0],.03)
            self.assertAlmostEqual(sum(waits),.10)
            self.assertEqual([c.args[0] for c in move.call_args_list],[goal,old])
            move.reset_mock()
            delay.reset_mock()
            win.GetCursorPos.side_effect=[old,old,old,goal,goal]
            self.assertTrue(cursor_message(10,780,180,123,lambda:True,lambda:True,None,card_retry=True))
            self.assertAlmostEqual(sum(c.args[0] for c in delay.call_args_list),.18)
            self.assertEqual([c.args[0] for c in move.call_args_list],[goal,old])
            win.GetCursorPos.side_effect=[old,old]
            move.reset_mock()
            win.PostMessage.reset_mock()
            allowed=True
            def changed():
                nonlocal allowed
                allowed=False
                return True
            self.assertFalse(cursor_message(10,780,180,123,lambda:allowed,lambda:True,changed))
            move.assert_not_called()
            win.PostMessage.assert_not_called()

    def test_dropdown_balances_one_app_notification_even_on_abort(self):
        from actions import background_dropdown
        with (patch('actions.w') as win,patch('actions.down',return_value=False),
              patch('actions.is_game',return_value=True),
              patch('actions.win32process.GetWindowThreadProcessId',return_value=(22,33)),
              patch('actions._attack_app_state',return_value=True) as state,
              patch('actions.cursor_message',return_value=True) as gesture,patch('actions.time.sleep')):
            win.GetForegroundWindow.return_value=20
            win.IsIconic.return_value=False
            win.GetClientRect.return_value=(0,0,1280,720)
            with self.assertRaisesRegex(RuntimeError,'stop'):
                with background_dropdown(10,lambda:True) as owner:
                    cfg=dict(background=True,daily_nav=True,prepare_combat=True,cursor_sync=True,
                             daily_button=True,stay_click=True,dropdown_owner=owner,refresh=lambda:True)
                    for point in [(2174,728),(2174,942)]:
                        self.assertTrue(background_input(10,'click',Seen('每日任务','click',point),cfg,
                                                         lambda:True,(720,1280)))
                    cfg['dropdown_owner']=(44,55)
                    self.assertFalse(background_input(10,'click',Seen('每日任务','click',point),cfg,
                                                      lambda:True,(720,1280)))
                    state.assert_called_once_with(10,(22,33),True)
                    raise RuntimeError('stop')
            self.assertEqual([c.args[2] for c in state.call_args_list],[True,False])
            self.assertEqual(gesture.call_count,2)
            win.SetForegroundWindow.assert_not_called()

    def test_background_menu_keeps_pointer_through_button_release(self):
        from contextlib import nullcontext
        from actions import cursor_message
        old,goal=(11,12),(1087,364)
        for foreground,stay in ((False,.1),(False,0.),(True,.1)):
            elapsed=0.
            trace=[]
            def tick(delay):
                nonlocal elapsed
                elapsed+=delay
            def stamp(action):trace.append((action,round(elapsed,3)))
            def move(pt):
                win.GetCursorPos.return_value=pt
                stamp('restore' if pt==old else 'align')
            with (self.subTest(foreground=foreground,stay=stay),
                  patch('actions.w') as win,patch('actions.down',return_value=False),
                  patch('actions.time.sleep',side_effect=tick),
                  patch('actions.mouse_gesture',return_value=nullcontext(lambda:True)),
                  patch('actions.win32api.SetCursorPos',side_effect=move)):
                win.GetCursorPos.return_value=old
                win.ClientToScreen.return_value=goal
                win.GetForegroundWindow.return_value=10 if foreground else 99
                win.PostMessage.side_effect=lambda h,msg,*args:stamp(msg)
                self.assertTrue(cursor_message(10,*goal,0,lambda:True,lambda:True,lambda:True,
                                               mouse_guard=True,stay_wait=stay,foreground=foreground))
                self.assertEqual([step for step,_ in trace],
                                 ['align',wc.WM_MOUSEMOVE,wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP,'restore'])
                _,_,down,up,restore=[t for _,t in trace]
                if stay and not foreground:
                    self.assertGreaterEqual(round(up-down,3),.096)
                    self.assertGreaterEqual(round(restore-up,3),.050)
                    self.assertLess(restore,.20)
                    self.assertAlmostEqual(elapsed-up,stay)
                else:self.assertAlmostEqual(up-down,.040)
                win.SetForegroundWindow.assert_not_called()

    def test_hotel_stay_delay_and_pointer_recheck(self):
        from actions import InputAttempt
        with (patch('actions.w') as win,patch('actions.win32api.SetCursorPos') as move,
              patch('actions.win32process.GetWindowThreadProcessId',return_value=(1,2)),
              patch('actions.is_game',return_value=True),patch('actions.down',return_value=False),
              patch('actions.time.sleep') as sleep,patch('actions.send') as desktop):
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            win.GetForegroundWindow.return_value=99
            win.GetClientRect.return_value=(0,0,1280,720)
            win.ClientToScreen.side_effect=lambda h,p:p
            old,goal=(43,56),(1093,659)
            def position(point):win.GetCursorPos.return_value=point
            def run(delay,refresh=lambda:True):
                nonlocal attempt
                position(old)
                for m in (win.PostMessage,move,sleep):m.reset_mock()
                attempt=InputAttempt()
                cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,background=True,
                         stay_click=True,hotel_click_ms=delay,refresh=refresh,attempt=attempt)
                seen=Seen('希尔伯特旅馆 · 登记入住','click',(2186,1318))
                return background_input(10,'click',seen,cfg,lambda:True,(720,1280))
            attempt=None
            move.side_effect=position
            for ms in (40,100,400):
                self.assertTrue(run(ms))
                self.assertEqual([c.args[0] for c in sleep.call_args_list][-2:],[.096,max(ms,50)/1000])
                self.assertEqual([c.args[0] for c in move.call_args_list],[goal,old])
                self.assertTrue(attempt.pressed and attempt.cursor_restored)
            self.assertFalse(run(100,lambda:False))
            move.assert_not_called()
            self.assertEqual([c.args[1:3] for c in win.PostMessage.call_args_list],
                             [(wc.WM_ACTIVATEAPP,1),(wc.WM_ACTIVATEAPP,0)])
            move.side_effect=lambda _:position((640,360))
            self.assertFalse(run(100))
            self.assertEqual(move.call_count,3)
            self.assertFalse(attempt.pressed)
            self.assertTrue(attempt.cursor_busy)
            self.assertEqual([c.args[1] for c in win.PostMessage.call_args_list],
                             [wc.WM_ACTIVATEAPP]+[wc.WM_MOUSEMOVE]*3+[wc.WM_ACTIVATEAPP])
            move.side_effect=position
            sleep.side_effect=lambda t:position((55,66)) if t==.096 else None
            self.assertTrue(run(100))
            self.assertFalse(attempt.cursor_restored)
            move.assert_called_once_with(goal)
            self.assertEqual(win.GetCursorPos(),(55,66))
            desktop.assert_not_called()
            win.SetForegroundWindow.assert_not_called()

    def test_cursor_click_moves_clicks_and_restores(self):
        from actions import cursor_click
        old,goal=(11,12),(803,218)
        with patch('actions.down',return_value=False),patch('actions.w') as win,patch('actions.win32api.SetCursorPos') as move, \
                patch('actions.time.sleep') as sleep:
            win.ClientToScreen.return_value=goal
            win.GetCursorPos.return_value=old
            self.assertTrue(cursor_click(10,780,180,123,lambda:True,lambda:True))
            self.assertEqual([c.args[0] for c in move.call_args_list],[goal,old])
            self.assertEqual([c.args[1] for c in win.PostMessage.call_args_list],
                             [wc.WM_MOUSEMOVE,wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
            self.assertTrue(all(c.args[0]==10 for c in win.PostMessage.call_args_list))
            self.assertEqual([c.args[0] for c in sleep.call_args_list],[.001,.025,.020,.020])

    def test_cursor_click_restores_even_when_the_game_grabs_the_cursor(self):
        from actions import cursor_click
        goal=(803,218)
        with patch('actions.down',return_value=False),patch('actions.w') as win,patch('actions.win32api.SetCursorPos') as move, \
                patch('actions.time.sleep'):
            win.ClientToScreen.return_value=goal
            # The game keeps pulling the cursor away from where we put it.
            win.GetCursorPos.return_value=(640,360)
            cursor_click(10,780,180,123,lambda:True,lambda:True)
            # A grabbed cursor must never turn into an endless retry loop. The
            # click is sent exactly once and the position is restored once.
            self.assertEqual([c.args[0] for c in move.call_args_list],[goal,(640,360)])
            self.assertEqual([c.args[1] for c in win.PostMessage.call_args_list],
                             [wc.WM_MOUSEMOVE,wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])

    def test_cursor_click_releases_mouse_to_user_when_button_held(self):
        from actions import cursor_click
        with patch('actions.down',return_value=True),patch('actions.w') as win, \
                patch('actions.win32api.SetCursorPos') as move,patch('actions.time.sleep'):
            win.ClientToScreen.return_value=(803,218)
            win.GetCursorPos.side_effect=[(11,12),(803,218)]
            self.assertTrue(cursor_click(10,780,180,123,lambda:True,lambda:True))
            move.assert_called_once_with((803,218))

    def test_cursor_click_default_on_for_background_click(self):
        from actions import DEFAULTS
        self.assertTrue(DEFAULTS['cursor_sync'])
        with patch('actions.w') as win,patch('actions.win32api.SetCursorPos') as move, \
                patch('actions.win32process.GetWindowThreadProcessId',return_value=(1,2)), \
                patch('actions.is_game',return_value=True),patch('actions.down',return_value=False), \
                patch('actions.time.sleep'):
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            win.GetForegroundWindow.return_value=99
            win.WindowFromPoint.return_value=10
            win.GetClientRect.return_value=(0,0,1280,720)
            win.GetCursorPos.return_value=(40,50)
            win.ClientToScreen.side_effect=lambda h,p:p
            cfg=dict(DEFAULTS,background=True)
            cfg.pop('cursor_sync')
            self.assertTrue(background_input(10,'click',Seen('测试','click',(600,400)),
                                             cfg,lambda:True,(720,1280)))
            # Missing key still syncs, so hand-built configs behave the same.
            self.assertEqual([c.args[0] for c in move.call_args_list],[(300,200),(40,50)])

    def test_daily_covered_button_uses_only_game_messages(self):
        with (patch('actions.w') as win,patch('actions.win32api.SetCursorPos'),
              patch('actions.win32process.GetWindowThreadProcessId',return_value=(11,12)),
              patch('actions.is_game',return_value=True),patch('actions.down',return_value=False),
              patch('actions.send') as send):
            win.GetForegroundWindow.return_value=10
            win.WindowFromPoint.return_value=22
            win.GetClientRect.return_value=(0,0,1280,720)
            win.IsIconic.return_value=False
            cfg=dict(daily_nav=True,cursor_sync=True,allow_covered_input=True,prepare_combat=True)
            def click():
                return perform(10,'click',Seen('每日任务','click',(1508,854)),cfg,lambda:True,(720,1280))
            self.assertTrue(click())
            self.assertEqual([c.args[0] for c in win.PostMessage.call_args_list],[10,10,10])
            win.ClientToScreen.return_value=(754,427)
            self.assertTrue(perform(10,'scroll_down',Seen('每日任务','scroll_down',(1508,854)),cfg,lambda:True,(720,1280)))
            cfg['allow_covered_input']=False
            self.assertFalse(click())
            self.assertEqual(win.PostMessage.call_count,5)
            send.assert_not_called()

    def test_foreground_click(self):
        with patch('actions.w') as win,patch('actions.win32api.SetCursorPos') as move,patch('actions.is_game',return_value=True),patch('actions.down',return_value=False),patch('actions.send') as send:
            win.GetForegroundWindow.return_value=win.WindowFromPoint.return_value=10
            win.GetClientRect.return_value=(0,0,1280,720)
            win.ClientToScreen.return_value=win.GetCursorPos.return_value=(301,202)
            self.assertTrue(perform(10,'click',Seen("test","skip",(600,400)),DEFAULTS,lambda:True,(720,1280)))
            move.assert_called_once_with((301,202))
            self.assertEqual(send.call_count,2)

if __name__=='__main__':unittest.main()
