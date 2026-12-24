"""Offline startup routes. No desktop interaction, subprocesses or real mouse events."""
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,Mock

import numpy as np
import entry
from entry import Cue,Entry,Flow,classify,cv2

UPDATE=[('提示',641,263),('更新已完成，请重新启动游戏',639,357),('确认',642,474)]
TITLE=[('服务器',640,500),('点击进入游戏',642,575)]
LAUNCH=[('开始游戏',1100,575)]
SAVED=[('138****0000',530,325),('一键登录',640,454),('登录其他账号',640,494)]


class TestEntry(unittest.TestCase):
    def test_launcher_information_dialog(self):
        data=[('获取配置异常',104,39),('请稍后重试或联系客服。(-25)',277,176),('好的',277,301)]
        self.assertEqual(entry.config_error(data,555,363),(639,597))
        for altered in (data[:-1],data+[('登录',200,260)],data[:1]+[('其他提示',277,176)]+data[-1:],
                        data[:2]+[('好的',12,50)],data[:2]+[('购买',277,301)]):
            self.assertIsNone(entry.config_error(altered,555,363))

    def test_confirm_requires_three_anchors(self):
        self.assertEqual(classify(UPDATE),Cue('confirm',(642,474)))
        for i in range(3):
            self.assertFalse(classify(UPDATE[:i]+UPDATE[i+1:]).point)
        for more in ([('确认',647,474)],[('请输入密码',360,225)],[('隐私政策',335,550)]):
            self.assertFalse(classify(UPDATE+more).point)
        self.assertFalse(classify([('确认',640,474),('是否花费体力',630,350)]).point)
        self.assertFalse(classify(UPDATE[:-1]+[('确认',340,215)]).point)
        self.assertFalse(classify(UPDATE,True).point)

    def test_context(self):
        self.assertEqual(classify(TITLE),Cue('enter',(642,575)))
        self.assertEqual(classify(LAUNCH,True),Cue('start',(1100,575)))
        self.assertFalse(classify(LAUNCH).point)
        self.assertEqual(classify([('点击任意处进入游戏',643,570)]).kind,'enter')
        self.assertFalse(classify([('白银之城',646,130),('继续',641,573)]).point)
        self.assertFalse(classify([('游戏运行中',1100,577)],True).point)
        for s in ('短信验证码','+86','登录','账号密码','二维码','手机登录'):
            self.assertEqual(classify(TITLE+[(s,640,300)]).kind,'auth')
        self.assertFalse(classify([('确认',600,500),*TITLE]).point)
        self.assertEqual(classify([('正在加载',640,500)]).kind,'loading')

    def test_english_title(self):
        menu=[('适龄提示',1230,78),('公告',1238,180),('设置',1238,247),('登出',1238,314)]
        parts=[('CLICK',554,508),('TO',634,508),('START',724,508)]
        for tokens in (parts,[('CLICK TO START',640,509)],[('CLICKTO',578,508),parts[2]]):
            self.assertEqual(classify(menu+tokens),Cue('enter',(640,509)))
            self.assertFalse(classify(menu+tokens+[('提示',640,280)]).point)
            self.assertFalse(classify(menu+tokens+[('验证码',640,387)]).point)
        for rows in (parts,menu,menu+parts[1:],menu[:-1]+parts):self.assertFalse(classify(rows).point)

    def test_title_without_caption_requires_unobstructed_full_layout(self):
        rows=[('适龄提示',1232,76),('公告',1237,181),('设置',1238,248),('白银之城',632,330),
              ('登出',1238,314),('修复',1238,380),('退出',1238,664),('版本号：1.0.0.36',84,682)]
        self.assertEqual(classify(rows),Cue('enter',(640,509)))
        for i in range(1,len(rows)):
            self.assertFalse(classify(rows[:i]+rows[i+1:]).point)
            self.assertFalse(classify(rows[:i]+[(rows[i][0],1,1)]+rows[i+1:]).point)
        for label in ('退出登录','保留登录记录','网络连接失败','一键登录','请选择','点击重试','正在加载','CLICK START'):
            self.assertFalse(classify(rows+[(label,640,509)]).point,label)
        self.assertFalse(classify(rows,launcher=True).point)

    def test_title_rechecks_logo_after_full_frame_miss(self):
        menu=[('公告',1237,181),('设置',1238,248),('登出',1238,314),('修复',1238,380),
              ('退出',1238,664),('版本号:1.0.0.36',84,682)]
        img=np.zeros((720,1280,3),np.uint8)
        reader=Mock()
        for logo,kind in [([], 'idle'),([('白银之城',630,330)],'enter'),([('白银城',630,330)],'idle')]:
            reader.words.side_effect=[[],menu,[],[],logo]
            self.assertEqual(entry.recognize(img,False,reader).kind,kind)
        local=Mock(return_value=True)
        self.assertFalse(classify(menu,read_title=lambda:[('START',728,508)],read_logo=local).point)
        local.assert_not_called()
        misread=menu+[('门银之城',631,332)]
        self.assertFalse(classify(misread).point)
        self.assertEqual(classify(misread,read_logo=local),Cue('enter',(640,509)))
        local.assert_called_once_with()

    def test_local_caption_retry_requires_menu_and_complete_text(self):
        rows=[('公告',1237,181),('设置',1238,248),('登出',1238,314),('CLICK',554,508),('START',728,508)]
        local=Mock(return_value=[('CLICKTOSTART',640,509)])
        for extra in ('确认','登录','用户协议','正在检查资源完整性'):
            self.assertFalse(classify(rows+[(extra,640,310)],read_title=local).point)
        self.assertFalse(classify(rows[1:],read_title=local).point)
        local.assert_not_called()
        self.assertEqual(classify(rows,read_title=local),Cue('enter',(640,509)))
        local.return_value=[('CLICK',554,508),('START',728,508)]
        self.assertFalse(classify(rows,read_title=local).point)

    def test_dim_title_is_reread_without_accepting_partial_caption(self):
        img=np.zeros((720,1280,3),np.uint8)
        menu=[('公告',1237,181),('设置',1238,248),('登出',1238,314)]
        reader=Mock()
        for caption,kind in [('CLICK TO START','enter'),('CLICK START','idle')]:
            reader.words.side_effect=[[],menu,[('CLL',533,508),('TOSTART',686,508)],[(caption,640,509)]]
            self.assertEqual(entry.recognize(img,False,reader).kind,kind)

    def test_new_loading_labels(self):
        for text in ('资源下载并解压中.', '校验资源完整性','正在检查资源完整性·'):
            self.assertEqual(classify([('适龄提示',1232,76),(text,634,612)]),Cue('resources'))
        self.assertEqual(classify([('重归白银城',80,630)]),Cue('loading'))
        self.assertFalse(classify([('剩余时间：61天23小时',94,658)]).point)

    def test_collapsed_world_controls(self):
        from daily_vision import T
        reader=Mock()
        reader.words.return_value=[('Alt',1225,69)]
        img=np.zeros((720,1280,3),np.uint8)
        for key in ('mini_h','mini_tab','mini_alt'):
            x,y=T['xy_'+key]
            h,w=T[key].shape
            img[y:y+h,x:x+w]=T[key][:,:,None]
            cue=entry.recognize(img,False,reader)
            self.assertEqual(cue.kind,'idle' if key=='mini_h' else 'world')
            self.assertFalse(cue.point)
            from simple_combat import Setup
            step=Setup().propose(img)
            if key=='mini_alt':self.assertEqual(step.action,'menu')
            else:self.assertIsNone(step)

    def test_folded_world_on_bright_paving(self):
        import daily_vision as dv
        from simple_combat import Setup
        img=np.full((720,1280,3),233,np.uint8)
        reader=Mock()
        reader.words.return_value=[]
        for k,(l,t,r,b) in [('mini_h',(40,5,53,19)),('mini_alt',(5,4,37,15)),('mini_tab',(58,4,84,16))]:
            x,y=dv.T['xy_'+k]
            img[y+t:y+b,x+l:x+r]=dv.T[k][t:b,l:r,None]
            expected=k=='mini_tab'
            self.assertEqual(entry.recognize(img,False,reader).kind=='world',expected)
            self.assertEqual(dv.navigation(img)=='world',expected)
        self.assertFalse(dv.has(dv.gray(img),'mini_tab',.70))
        self.assertEqual(Setup().propose(img).action,'menu')
        self.assertFalse(dv.compact(img//3))
        with patch('entry.reward_label',return_value=((650,600),.92)):
            self.assertEqual(entry.recognize(img,False,reader).kind,'reward')

    def test_folded_world_tab_keycap_around_080_is_still_world(self):
        import daily_vision as dv
        from simple_combat import Setup
        img=np.full((720,1280,3),233,np.uint8)
        for k in ('mini_h','mini_alt'):
            x,y=dv.T['xy_'+k]
            t=dv.T[k]
            img[y:y+t.shape[0],x:x+t.shape[1]]=t[:,:,None]
        kt=dv._KEYCAPS['mini_tab']
        kx,ky=map(int,dv._KEYCAPS['xy_mini_tab'])
        h,w=kt.shape
        # The real folded-HUD screenshot measured about 0.81 for Tab. Reproduce
        # that score: it must fail the old 0.87 cut yet still be recognized.
        rng=np.random.default_rng(1)
        noisy=np.clip(kt.astype(np.float32)+rng.normal(0,40,(h,w)),0,255).astype(np.uint8)
        img[ky:ky+h,kx:kx+w]=noisy[:,:,None]
        g=dv.gray(img)
        self.assertFalse(dv.page(g))
        self.assertFalse(dv.visible(g,'mini_tab',.87,bank=dv._KEYCAPS))
        self.assertTrue(dv.visible(g,'mini_tab',.78,bank=dv._KEYCAPS))
        self.assertTrue(dv.compact(img))
        self.assertEqual(dv.navigation(img),'world')
        reader=Mock()
        reader.words.return_value=[]
        self.assertEqual(entry.recognize(img,False,reader).kind,'world')
        self.assertEqual(Setup().propose(img).action,'menu')

    def test_folded_world_accepts_noisier_tab_keycap_with_alt_and_h(self):
        import daily_vision as dv
        img=np.full((720,1280,3),233,np.uint8)
        for k in ('mini_h','mini_alt'):
            x,y=dv.T['xy_'+k]
            t=dv.T[k]
            img[y:y+t.shape[0],x:x+t.shape[1]]=t[:,:,None]
        kt=dv._KEYCAPS['mini_tab']; kx,ky=map(int,dv._KEYCAPS['xy_mini_tab']); h,w=kt.shape
        rng=np.random.default_rng(1)
        noisy=np.clip(kt.astype(np.float32)+rng.normal(0,50,(h,w)),0,255).astype(np.uint8)
        img[ky:ky+h,kx:kx+w]=noisy[:,:,None]
        g=dv.gray(img)
        # Score is below the old .78 cut, but Alt+H are intact and the new
        # .68 Tab threshold still recognizes the folded world.
        self.assertFalse(dv.visible(g,'mini_tab',.78,bank=dv._KEYCAPS))
        self.assertTrue(dv.visible(g,'mini_tab',.68,bank=dv._KEYCAPS))
        self.assertTrue(dv.compact(img))
        self.assertEqual(entry.recognize(img,False,Mock()).kind,'world')

    def test_monthly_overlay(self):
        hint=[('点击空白处继续',640,632)]
        cue=Cue('reward',(640,632))
        self.assertEqual(classify(hint),cue)
        self.assertFalse(classify(hint,True).point)
        for other in ('账号登录','验证码','用户协议','支付','购买','确认','充值','选择奖励','营业完成','经营评分','营业失败'):
            self.assertFalse(classify(hint+[(other,640,357)],reward=cue.point).point)
        self.assertFalse(classify([('点击空白处关闭',640,632)]).point)
        self.assertFalse(classify(hint,reward=(640,514)).point)
        rows=[(10,classify(TITLE))]*3+[(10,Cue('world'))]+[(10,cue)]*2+[(10,Cue('world'))]*2
        self.assertEqual(self.replay(rows),(entry.READY,[(10,(642,575)),(10,(640,632))],0))
        result,events,_=self.replay([(10,cue)]*12)
        self.assertIn('需要手动',result)
        self.assertEqual(events,[(10,(640,632))]*2)

    def test_monthly_font(self):
        img=np.full((720,1280,3),34,np.uint8)
        label=entry.REWARD_LABELS[0]
        h,w=label.shape
        img[600:600+h,580:580+w]=label[:,:,None]
        reader=Mock()
        reader.words.return_value=[]
        self.assertEqual(entry.recognize(img,False,reader),Cue('reward',(580+w//2,600+h//2)))
        reader.words.return_value=[('密码',640,260)]
        self.assertEqual(entry.recognize(img,False,reader).kind,'auth')

    def test_wake_requires_hidden_cursor_and_idle_foreground(self):
        for case in ('ready','visible','switched','busy','held','stopped','changed'):
            with self.subTest(case=case), ExitStack() as stack:
                w=stack.enter_context(patch('entry.w'))
                api=stack.enter_context(patch('entry.win32api'))
                stack.enter_context(patch('entry.owner',return_value=(10,11 if case=='changed' else 10)))
                stack.enter_context(patch('entry.is_game',return_value=True))
                stack.enter_context(patch('entry.read_only',return_value=False))
                stack.enter_context(patch('entry.pressed',return_value=case=='held'))
                stop=Mock()
                stop.is_set.return_value=False
                stop.wait.return_value=case=='stopped'
                w.GetForegroundWindow.side_effect=[10,99 if case=='switched' else 10]
                w.IsIconic.return_value=False
                w.IsWindowEnabled.return_value=True
                w.GetCursorInfo.return_value=(int(case=='visible'),0,(1,1))
                api.GetLastInputInfo.side_effect=[1,2 if case=='busy' else 1]
                self.assertEqual(bool(entry.wake_login_cursor((10,10),stop)),case=='ready')
                if case=='ready':api.mouse_event.assert_called_once_with(entry.wc.MOUSEEVENTF_MOVE,3,0,0,0)
                else:api.mouse_event.assert_not_called()

    def test_title_wake_is_bounded_and_requires_fresh_authorization(self):
        hints=[('公告',1237,181),('设置',1238,248),('登出',1238,314),('修复',1238,380),
               ('退出',1238,664),('版本号:1.0.0.36',84,682)]
        with patch('entry.wake_login_cursor',return_value=True) as wake:
            self.assertEqual(self.replay([(10,classify(hints))]*8)[1],[])
            wake.assert_called_once()
            wake.reset_mock()
            for rows in ([],hints+[('提示',640,258)],SAVED[1:]):
                self.assertEqual(self.replay([(10,classify(rows))]*6)[1],[])
            self.replay([(10,classify(TITLE))]*6,background=True)
            wake.assert_not_called()
            # Focus, two stable frames, wake, then only one new frame.
            self.assertEqual(self.replay([(10,classify(TITLE))]*4)[1],[])
            wake.assert_called_once()
            self.assertEqual(self.replay([(10,classify(TITLE))]*5)[1],[(10,(642,575))])
            other=classify([('139****0000',530,325)]+SAVED[1:])
            self.assertEqual(self.replay([(10,classify(SAVED))]*4+[(10,other)])[1],[])

    def test_repeat_and_freshness(self):
        f=Flow()
        s=classify(UPDATE)
        self.assertFalse(f.stable((1,2),s))
        self.assertFalse(f.stable((1,3),s))
        self.assertTrue(f.stable((1,3),s))
        self.assertFalse(f.stable((1,3),Cue('confirm',(600,475))))
        f.mark((1,3),'confirm',6)
        self.assertFalse(f.can_send((1,3),s))
        self.assertFalse(f.can_send((6,4),s))

    def replay(self,sequence,folder=None,denied=False,overlap=0,multiple=False,step=1.3,background=None,
               launch=True,starting=0,sole=None,monthly=True,uid='',valid_path=True,profile=entry.DEFAULT_SERVER,
               channel=None,bound=False,grab_error=None,progress=None,diagnosis=None,
               clock_log=None,click_ticks=None):
        # One entry per iteration. The first frame of a new window is used to focus it.
        task=Entry()
        if progress is not None:task.progress.connect(progress.append)
        task.server_profile=profile
        task.plan=Mock(background=bool(background),launch=launch,monthly_prompt=monthly)
        tick=[-1]
        launches=[]
        events=[]
        def advance(_):
            tick[0]+=1
            return tick[0]>=len(sequence)
        def state():return sequence[tick[0]]
        def clock():
            if clock_log is not None:clock_log.append(tick[0])
            return tick[0]*step+100
        def game():return state()[0] if state()[0]>=10 else 0
        def detect(*args):return state()[1]
        def dispatch(who,p,*args,mouse_guard=False):
            events.append((who[0],p))
            if click_ticks is not None:click_ticks.append(tick[0])
            return True
        def retry(who,cue,layout,stop,refresh,*,cursor_sync,mouse_guard=False):
            if not refresh():return 'changed'
            dispatch(who,cue.point)
            return 'sent'
        with ExitStack() as stack:
            def stub(name,**kwargs):
                return stack.enter_context(patch('entry.'+name,**kwargs))
            stub('time',monotonic=clock,time=entry.monthly_ledger.time.time)
            if isinstance(uid,list):stub('read_uid',side_effect=uid)
            else:stub('read_uid',return_value=uid)
            stub('down',return_value=False)
            stub('game_channel',return_value=channel)
            stub('game_pids',side_effect=lambda:{21,22} if tick[0]<overlap else
                 ({10} if tick[0]<starting else ({game()} if game() else set())))
            stub('multiple_game_windows',return_value=multiple)
            stub('sole_current_game',return_value=sole)
            stub('locate',side_effect=game)
            stub('launcher_window',side_effect=lambda _:state()[0])
            stub('is_launcher',return_value=True)
            stub('is_game',return_value=True)
            stub('official',return_value=valid_path)
            stub('subprocess.Popen',side_effect=lambda *a,**k:launches.append(a))
            stub('owner',side_effect=lambda h:(h,h))
            stub('read_only',return_value=denied)
            stub('binding',return_value=(10,10) if bound else None)
            focus=stub('focus')
            stub('w',GetForegroundWindow=lambda:state()[0] if background is None else 99,IsIconic=lambda h:False)
            capture=stub('Capture').return_value
            if grab_error is not None:capture.grab.side_effect=grab_error
            else:capture.grab.return_value=np.full((720,1280,3),56,np.uint8)
            if diagnosis is not None:stub('window_diagnosis',return_value=diagnosis)
            stub('Vision')
            stub('recognize',side_effect=detect)
            stub('click',side_effect=dispatch)
            stub('retry_monthly',side_effect=retry)
            stub('retry_title',side_effect=retry)
            stack.enter_context(patch.object(task.stop,'wait',side_effect=advance))
            result=task.loop('Launcher.exe',folder)
            if background:focus.assert_not_called()
        return result,events,len(launches)

    def test_capture_wait_phases_keep_hub_marker_and_fields(self):
        for launcher,bound,expected in ((True,False,'启动器窗口'),(False,False,'游戏主窗口'),
                                        (False,True,'已绑定窗口无有效帧')):
            text=entry.capture_wait_text(launcher,bound)
            self.assertIn('等待有效窗口画面',text)
            self.assertIn(expected,text)
        diag={'launcher':False,'bound':True,
              'window':{'hwnd_valid':True,'width':1280,'height':720,'dpi':96,
                        'foreground':False,'visible':True,'minimized':False,'cloaked':False,
                        'pid_matches_window':True,'process_exists':True,'process_exiting':False,
                        'session_ok':True,'class_ok':True,'title_ok':True,'issue':''},
              'attempts':{'WGC':3,'WGC HDR':2},'failures':{'WGC':3},
              'last_errors':{'WGC':'未返回有效帧'},'preferred':'WGC','method':''}
        text=entry.capture_wait_text(False,True,diag)
        for field in ('已绑定窗口无有效帧','等待有效窗口画面','hwnd有效=是','尺寸=1280×720',
                      '前台=否','可见=是','最小化=否','进程=存在','后端尝试=WGC×3、WGC HDR×2'):
            self.assertIn(field,text)
        self.assertNotIn('private',text)

    def test_persistent_capture_failure_emits_phase_diagnostic(self):
        diag={'launcher':True,'bound':False,
              'window':{'hwnd_valid':True,'width':1280,'height':720,'dpi':96,
                        'foreground':False,'visible':True,'minimized':False,'cloaked':False,
                        'pid_matches_window':False,'process_exists':True,'process_exiting':False,
                        'session_ok':True,'class_ok':None,'title_ok':None,'issue':''},
              'attempts':{'WGC':3,'WGC HDR':2},'failures':{'WGC':3},
              'last_errors':{'WGC':'未返回有效帧'},'preferred':'WGC','method':''}
        lines=[]
        with self.assertLogs(level='WARNING') as logs:
            result,events,count=self.replay(
                [(1,classify(LAUNCH,True))]*7,grab_error=RuntimeError('采集不可用'),
                progress=lines,diagnosis=diag)
        detailed=[line for line in lines if line.startswith('等待有效窗口画面 · 启动器窗口 · ')]
        self.assertTrue(detailed)
        for field in ('类型=启动器窗口','hwnd有效=是','尺寸=1280×720','前台=否','可见=是',
                      '最小化=否','进程=存在','后端尝试=WGC×3、WGC HDR×2'):
            self.assertIn(field,detailed[0])
        self.assertTrue(any('采集持续无有效帧[launcher]' in line for line in logs.output))
        self.assertEqual((events,count),([],0))
        for bound,label in ((False,'等待有效窗口画面 · 游戏主窗口'),
                            (True,'已绑定窗口无有效帧 · 等待有效窗口画面')):
            lines=[]
            diag_copy=dict(diag,launcher=False,bound=bound)
            self.replay([(10,Cue('world'))]*6,bound=bound,
                        grab_error=RuntimeError('采集不可用'),progress=lines,
                        diagnosis=diag_copy)
            self.assertIn(label,lines)
            self.assertTrue(any(line.startswith(label+' · ') for line in lines))

    def test_bound_session_fails_closed_immediately_after_old_client_exits(self):
        # Real process exit: the bound old client disappears after the update
        # confirmation, so the loop must fail closed on the next frame instead
        # of waiting out RESTART_GRACE on the binding pid.
        trace=[(10,classify(UPDATE))]*3+[(0,None)]*20
        progress=[];stamps=[];clicks=[]
        step=5
        result,events,count=self.replay(trace,bound=True,starting=0,step=step,progress=progress,
                                        clock_log=stamps,click_ticks=clicks)
        self.assertEqual(result,'当前会话的游戏窗口不可用，已停止')
        self.assertEqual(events,[(10,(642,474))])
        self.assertEqual(count,0)
        self.assertEqual(len(clicks),1)
        self.assertIn('已确认更新 · 等待游戏重启',progress)
        self.assertNotIn('已点击更新确认，但旧客户端没有退出',progress)
        self.assertNotIn('已确认更新 · 等待旧客户端退出',progress)
        self.assertEqual(max(stamps),clicks[0]+1)
        elapsed=(max(stamps)-clicks[0])*step
        self.assertLess(elapsed,entry.RESTART_GRACE/10)

    def test_bound_session_waits_while_bound_window_is_rebuilt_without_exit(self):
        # The bound window closes and reappears while the old process is still
        # alive: keep waiting for the update exit and never misreport it as
        # closed, unavailable or exited.
        trace=([(10,classify(UPDATE))]*3+[(0,None)]*2+[(10,classify(UPDATE))]*2+
               [(0,None)]*3)
        progress=[]
        result,events,count=self.replay(trace,bound=True,starting=100,step=5,progress=progress)
        self.assertEqual(result,entry.STOP)
        self.assertEqual(events,[(10,(642,474))])
        self.assertEqual(count,0)
        self.assertIn('已确认更新 · 等待旧客户端退出',progress)
        self.assertNotIn('绑定窗口已关闭',result)
        self.assertNotIn('当前会话的游戏窗口不可用',result)
        self.assertNotIn('旧客户端没有退出',result)

    def test_cold_start_update_to_world(self):
        trace=[(0,None)]+[(1,classify(LAUNCH,True))]*4+[(10,classify(UPDATE))]*4+[(0,None)]*9
        trace+=[(1,classify(LAUNCH,True))]*3+[(12,classify(TITLE))]*5+[(12,Cue('loading'))]*2+[(12,Cue('world'))]*9
        with tempfile.TemporaryDirectory() as d:
            result,events,count=self.replay(trace,Path(d))
            self.assertIn('已进入大世界',result)
            # The launcher is absent for over 10 seconds after the old game exits.
            self.assertEqual(count,2)
            self.assertEqual(events,[(1,(1100,575)),(10,(642,474)),(1,(1100,575)),(12,(642,575))])
            self.assertEqual({p.name for p in Path(d).iterdir()},{'confirm.jpg','loading.jpg'})

    def test_global_waits_for_manual_server_and_saved_login_then_resumes(self):
        from server_profile import ServerProfile
        profile=ServerProfile('global','EU')
        for text in ('选择服务器','切换区服','Select Server','Switch Server'):
            cue=classify([(text,600,300),('Start Game',1100,575)],True)
            self.assertEqual(cue,Cue('server'))
        self.assertEqual(classify([('Sign In',555,244)]),Cue('auth'))
        frames=[(10,classify(SAVED))]*5+[(10,cue)]*4+[(10,Cue('world'))]*12
        self.assertEqual(self.replay(frames,profile=profile),(entry.READY,[],0))

    def test_pinned_daily_requires_two_uid_reads_before_resume_or_world(self):
        from server_profile import ServerProfile
        uid='1000000001'
        other='1000000002'
        profile=ServerProfile('global','Asia',uid=uid)
        for kind in ('world','resume','monthly'):
            frames=[(10,Cue(kind))]*12
            for bad in ('',other,[uid,other]):
                msg,events,count=self.replay(frames,uid=bad,profile=profile)
                self.assertIn('UID',msg)
                self.assertEqual((events,count),([],0))
        for kind in ('world','resume'):
            self.assertEqual(self.replay([(10,Cue(kind))]*12,uid=uid,profile=profile,monthly=False),
                             (entry.READY,[],0))

    def test_global_monthly_receipt_requires_verified_uid_and_is_scoped(self):
        from server_profile import ServerProfile
        profile=ServerProfile('global','EU')
        uid='1000000001'
        frames=[(11,Cue('monthly',(640,565),'28'))]*3+[(11,Cue('world'))]*4
        ledger=entry.monthly_ledger
        with tempfile.TemporaryDirectory() as d,patch.object(ledger,'ACCOUNTS',Path(d)):
            self.assertEqual(self.replay(frames,profile=profile)[1],[])
            self.assertEqual(self.replay(frames,uid=uid,profile=profile),(entry.READY,[(11,(640,565))],0))
            self.assertFalse(ledger.needs_check(uid,profile))
            self.assertTrue(ledger.needs_check(uid))

    def test_running_wrong_channel_never_clicks(self):
        trace=[(11,Cue('monthly',(640,565),'28'))]*3
        msg,events,count=self.replay(trace,channel=entry.GLOBAL_LAUNCHER)
        self.assertIn('客户端与区服配置不符',msg)
        self.assertEqual((events,count),([],0))

    def test_stale_setting_never_silently_launches_another_channel(self):
        with patch('entry.discover') as discover:
            result,events,count=self.replay([(0,None)]*4,valid_path=False)
            self.assertIn('启动器无效',result)
            self.assertEqual((events,count),([],0))
            discover.assert_not_called()
            self.assertEqual(self.replay([(10,Cue('world'))]*12,valid_path=False),(entry.READY,[],0))

    def test_visible_launcher_is_reused(self):
        trace=[(10,classify(UPDATE))]*4+[(1,classify(LAUNCH,True))]*14+[(12,Cue('world'))]*10
        result,events,count=self.replay(trace)
        self.assertIn('已进入大世界',result)
        self.assertEqual(events,[(10,(642,474)),(1,(1100,575))])
        self.assertEqual(count,0)

    def test_pending_monthly_after_several_seconds_of_world(self):
        title=(11,classify(TITLE))
        world=(11,Cue('world'))
        reward=(11,classify([('点击空白处继续',640,667)]))
        trace=[title]*3+[(11,Cue('loading'))]*2+[world]*4
        self.assertEqual(self.replay(trace+[reward]*2+[world]*2),
                         (entry.READY,[(11,(642,575)),(11,(640,667))],0))
        self.assertEqual(self.replay(trace+[(11,Cue('idle'))]+[world]*4)[0],entry.STOP)
        self.assertEqual(self.replay(trace+[world]*5),(entry.READY,[(11,(642,575))],0))
        self.assertEqual(self.replay(trace+[reward]*2+[world]*2,monthly=False),
                         (entry.READY,[(11,(642,575)),(11,(640,667))],0))
        self.assertEqual(self.replay([(11,Cue('resume'))]*3),(entry.READY,[],0))

    def test_wait_for_closed_clients_and_update_restart(self):
        overlap=[(0,None)]*6
        launch=[(1,classify(LAUNCH,True))]*3
        trace=overlap+launch+[(10,Cue('resources'))]*25+[(10,classify(UPDATE))]*3
        trace+=[(0,None)]+[(11,Cue('loading'))]*3+[(11,classify(TITLE))]*2+[(11,Cue('world'))]*4
        self.assertEqual(self.replay(trace,overlap=6,step=12),
                         (entry.READY,[(1,(1100,575)),(10,(642,474)),(11,(642,575))],0))
        result,events,count=self.replay(trace,overlap=6,multiple=True)
        self.assertIn('多个游戏窗口',result)
        self.assertEqual((events,count),([],0))
        result,events,count=self.replay(trace,overlap=12,step=12)
        self.assertIn('未退出',result)
        self.assertEqual((events,count),([],0))

    def test_sole_game_rejects_newer_client_and_minimized_window(self):
        with patch('entry.locate',return_value=22),patch('entry.owner',side_effect=lambda h:(h,h)), \
                patch('entry.psutil.Process') as process,patch('entry.w') as windows:
            times={21:50,22:60}
            windows.error=OSError
            process.side_effect=lambda pid:Mock(create_time=lambda:times[pid])
            windows.EnumWindows.side_effect=lambda add,_:[add(h,None) for h in (21,22)]
            windows.GetClassName.return_value='UnrealWindow'
            self.assertIsNone(entry.sole_current_game({21,22}))
            windows.GetClassName.return_value='HiddenHelper'
            self.assertEqual(entry.sole_current_game({21,22}),(22,22,60))
            times[21]=70
            self.assertIsNone(entry.sole_current_game({21,22}))
            process.side_effect=entry.psutil.AccessDenied(21)
            self.assertIsNone(entry.sole_current_game({21,22}))

    def test_windowless_old_process_allows_only_verified_world(self):
        self.assertEqual(self.replay([(22,Cue('world'))]*12,overlap=12,sole=(22,22,50)),
                         (entry.READY,[],0))
        for cue,sole in ((classify(TITLE),(22,22,50)),(Cue('world'),None),(Cue('world'),(21,21,50))):
            result,events,n=self.replay([(22,cue)]*12,overlap=12,sole=sole,step=10)
            self.assertIn('未退出',result)
            self.assertEqual((events,n),([],0))

    def test_long_loading_has_a_limit(self):
        trace=[(10,classify(TITLE))]*3+[(10,Cue('loading'))]*15
        self.assertEqual(self.replay(trace+[(10,Cue('world'))]*2,step=22)[0],entry.READY)
        result,events,_=self.replay(trace+[(10,Cue('loading'))]*48,step=22)
        self.assertIn('超时',result)
        self.assertEqual(events,[(10,(642,575))])

    def test_auto_restart_and_auth(self):
        trace=[(10,classify(UPDATE))]*4+[(0,None)]*2+[(11,Cue('auth'))]*2
        result,events,count=self.replay(trace)
        self.assertEqual(result,entry.STOP)  # trace ended while waiting for manual login
        self.assertEqual(events,[(10,(642,474))])
        self.assertEqual(count,0)
        self.assertEqual(self.replay(trace,denied=True),(entry.PERMISSION,[],0))
        result,events,count=self.replay(trace[:6]+[(11,classify(UPDATE))]*4)
        self.assertIn('重复重启',result)
        self.assertEqual(len(events),1)
        self.assertEqual(count,0)

    def test_unverified_saved_login_has_no_action(self):
        for label in ('一键登录','键登录'):
            rows=[(label,640,454),('登录其他账号',640,494)]
            self.assertEqual(classify(rows+TITLE),Cue('saved_login'))
            self.assertEqual(classify(rows+[('短信验证码',640,315)]),Cue('auth'))
            self.assertFalse(classify(rows+[('用户协议',640,319)]).point)
        self.assertEqual(classify([('连接中',644,104)]+TITLE),Cue('connecting'))

    def test_running_or_starting_game_never_needs_launcher(self):
        with patch('entry.official',side_effect=AssertionError('unexpected launcher lookup')):
            for delay in (0,5):
                frames=[(0,None)]*delay+[(10,Cue('world'))]*12
                self.assertEqual(self.replay(frames,starting=delay,background=True),(entry.READY,[],0))

    def test_saved_login_only_for_same_verified_account(self):
        login=classify(SAVED)
        self.assertEqual((login.kind,login.point),('saved_login',(640,454)))
        self.assertNotIn(SAVED[0][0],repr(login))
        self.assertFalse(classify(SAVED,True).point)
        for rows in (SAVED[:-1],SAVED[1:],SAVED+[SAVED[0]],[(SAVED[0][0],350,331)]+SAVED[1:]):
            self.assertFalse(classify(rows).point)
        for label in ('账号密码','验证码','同意协议','用户协议','注册','取消','确认','提示','是否切换账号'):
            self.assertFalse(classify(SAVED+[(label,639,560)]).point)
        other=classify([('139****0000',530,325)]+SAVED[1:])
        self.assertFalse(login.matches(other))
        for frames in ([(10,login),(10,other)],[(10,login),(11,login)]):
            self.assertEqual(self.replay(frames,background=True)[1],[])
        self.assertEqual(self.replay([(10,login)]*8,background=True,launch=False)[1],[])

    def test_saved_login_verification_outside_panel(self):
        img=np.zeros((720,1280,3),np.uint8)
        reader=Mock()
        for y in (380,576):
            reader.words.side_effect=[SAVED,SAVED+[('短信验证码',640,y)]]
            self.assertEqual(entry.recognize(img,False,reader),Cue('auth'))
        reader.words.side_effect=[SAVED,[('139****0000',530,325)]+SAVED[1:]]
        self.assertFalse(entry.recognize(img,False,reader).point)

    def test_cold_start_saved_login_and_enter_once(self):
        trace=[(0,None)]+[(1,classify(LAUNCH,True))]*3+[(10,classify(SAVED))]*5
        trace+=[(10,classify(TITLE))]*2+[(10,Cue('loading'))]*3+[(10,Cue('world'))]*12
        with patch('entry.Entry.login_required') as signal:
            self.assertEqual(self.replay(trace,background=True),
                             (entry.READY,[(1,(1100,575)),(10,(640,454)),(10,(642,575))],1))
            signal.emit.assert_not_called()

    def test_stuck_login_alerts_once_then_resumes_after_manual_action(self):
        login=(10,classify(SAVED))
        trace=[login]*14+[(10,Cue('auth'))]*10+[login]*3
        trace+=[(10,classify(TITLE))]*3+[(10,Cue('world'))]*12
        with patch('entry.Entry.login_required') as signal:
            self.assertEqual(self.replay(trace,background=True),
                             (entry.READY,[(10,(640,454)),(10,(642,575))],0))
            signal.emit.assert_called_once()

    def test_monthly_disabled_stops_only_on_blocking_cards(self):
        for kind in entry.CARDS:
            frames=[(11,Cue(kind,(640,566),'28'))]*3
            result,events,_=self.replay(frames,monthly=False)
            self.assertEqual(result,entry.MONTHLY_DISABLED)
            self.assertFalse(events)
        world=[(11,Cue('world'))]*3
        self.assertEqual(self.replay(world,monthly=False),(entry.READY,[],0))
        reward=[(11,Cue('reward',(640,667)))]*3
        self.assertEqual(self.replay(reward+world,monthly=False),(entry.READY,[(11,(640,667))],0))
        manual=[(11,Cue('auth'))]*3+world+reward+world
        self.assertEqual(self.replay(manual,monthly=False),(entry.READY,[(11,(640,667))],0))

    def test_monthly_receipt_is_per_uid_and_requires_world(self):
        card=[(11,Cue('monthly',(640,565),'28'))]*3
        close=[(11,Cue('monthly_close',(640,566),'28'))]*3
        world=[(11,Cue('world'))]*3
        a,b='1000000001','1000000002'
        ledger=entry.monthly_ledger
        with tempfile.TemporaryDirectory() as d,patch.object(ledger,'ACCOUNTS',Path(d)):
            self.replay(card,uid=a)
            self.assertTrue(ledger.needs_check(a))
            self.assertEqual(self.replay(card+close+world,uid=a),
                             (entry.READY,[(11,(640,565)),(11,(640,566))],0))
            self.assertFalse(ledger.needs_check(a))
            self.assertTrue(ledger.needs_check(b))
            self.assertEqual(self.replay(world,uid=a)[0],entry.READY)
            self.assertEqual(self.replay(world,uid=b)[0],entry.STOP)
            self.assertEqual(self.replay(card,uid=a),(entry.MONTHLY_RECORDED,[],0))
            self.assertEqual(self.replay(close+world,uid=a)[0],entry.READY)
            self.assertEqual(self.replay(card+world,uid=b)[1],[(11,(640,565))])
            # The post-login grace still covers a delayed non-card reward.
            trace=[(11,Cue('loading'))]*3+world+[(11,Cue('reward',(640,667)))]*2+world
            self.assertEqual(self.replay(trace,uid=a),(entry.READY,[(11,(640,667))],0))

    def test_unknown_or_changed_account_does_not_seed_receipt(self):
        card=[(11,Cue('monthly',(640,565),'28'))]*3
        world=[(11,Cue('world'))]*3
        ledger=entry.monthly_ledger
        with tempfile.TemporaryDirectory() as d,patch.object(ledger,'ACCOUNTS',Path(d)):
            self.assertEqual(self.replay(card+world)[0],entry.READY)
            self.assertEqual(self.replay(world)[0],entry.STOP)
            self.assertIn('未记账',self.replay(card+world,uid=['1000000001']*2+['1000000002']*2)[0])
            self.assertFalse(list(Path(d).iterdir()))

    def test_monthly_claim_needs_both_anchors(self):
        claim=('点击领取',641,566)
        for days,value in [('剩余天数：28','28'),('剩余天数:1','1'),('剩余天数：115天','115')]:
            title=(days,656,202)
            self.assertEqual(classify([title,claim]),Cue('monthly',(641,566),value))
            for bad in ('支付','订阅','是否','确认','用户协议','验证码','购买','充值','点击空白处继续','点击领取'):
                self.assertFalse(classify([title,claim,(bad,600,310)]).point)
            self.assertFalse(classify([title]).point)
            self.assertFalse(classify([title,('点击领取',890,567)]).point)
        self.assertFalse(classify([claim]).point)
        self.assertFalse(classify([('剩余天数:28',100,650),claim]).point)

    def test_wait_for_account_then_monthly_before_world(self):
        title=(10,classify(TITLE))
        card=(10,classify([('剩余天数：28',656,202),('点击领取',640,565)]))
        # Manual input takes longer than both the click (150 s) and launch (300 s) timeouts.
        frames=[title]*2+[(10,Cue('saved_login'))]*165+[(10,Cue('auth'))]*2
        frames+=[(10,Cue('idle'))]*2+[title]*2+[(10,Cue('connecting'))]*2
        frames+=[(10,Cue('loading'))]*2+[card]*2+[(10,Cue('reward',(640,665)))]*2+[(10,Cue('world'))]*2
        with patch('entry.Entry.login_required') as signal:
            result,events,_=self.replay(frames,background=True,step=2)
            signal.emit.assert_called_once()
        self.assertEqual(result,entry.READY)
        self.assertEqual(events,[(10,(642,575))]*2+[(10,(640,565)),(10,(640,665))])
        result,events,_=self.replay([card]*18,background=True)
        self.assertIn('小月卡领取页仍在',result)
        self.assertEqual(events,[(10,(640,565))]*2)
        for change in [(10,Cue('idle')),(10,Cue('world')),(10,Cue('saved_login')),
                       (11,card[1]),(10,Cue('monthly',(640,565),'27'))]:
            trace=[card]*2+[change]+[card]*12
            self.assertEqual(self.replay(trace,background=True)[1],[(10,(640,565))])
        self.assertEqual(self.replay([card]*14)[1],[(10,(640,565))])
        self.assertEqual(self.replay([card]+[(10,Cue('world'))]*10,background=True)[1],[])

    def test_monthly_reward_card_needs_its_own_click(self):
        days=('剩余天数:28',658,202)
        footer=('点击空白区域关闭',640,566)
        claim=classify([days,('点击领取',640,565)])
        close=classify([days,footer])
        self.assertEqual(close,Cue('monthly_close',(640,566),'28'))
        world=[(10,Cue('world'))]*3
        display=[(10,close)]*2
        for start in ([],[(10,claim)]*2):
            result,events,_=self.replay(start+display+world,background=True)
            self.assertEqual(result,entry.READY)
            self.assertEqual(events,([(10,claim.point)] if start else [])+[(10,close.point)])
        # Stable card, same days, same button area. Never click just for an
        # isolated close string, a paid prompt, or a changing overlay.
        self.assertFalse(claim.matches(close))
        self.assertFalse(close.matches(Cue('monthly_close',close.point,'29')))
        for rows in ([footer],[days,('点击空白区域关闭',100,120)],[days,footer,('购买',700,380)],
                     [days,footer,('点击领取',640,565)],[days,footer,footer]):
            self.assertFalse(classify(rows).point)
        result,events,_=self.replay(display*10,background=True)
        self.assertIn('小月卡关闭页仍在',result)
        self.assertEqual(events,[(10,close.point)]*2)
        result,events,_=self.replay([(10,claim)]*4+display*9,background=True)
        self.assertEqual(events,[(10,claim.point)]*2+[(10,close.point)]*2)

    def test_monthly_claim_retry_does_not_block_the_close_retry(self):
        days=('剩余天数:28',658,202)
        claim=classify([days,('点击领取',640,565)])
        close=classify([days,('点击空白区域关闭',640,566)])
        trace=[(10,claim)]*4+[(10,close)]*6+[(10,Cue('world'))]*3
        result,events,_=self.replay(trace,background=True,step=1.3)
        self.assertEqual(result,entry.READY)
        self.assertEqual(events,[(10,claim.point)]*2+[(10,close.point)]*2)

    def test_background_launcher_title_and_monthly(self):
        frames=[(1,classify(LAUNCH,True))]*3+[(10,classify(TITLE))]*3
        frames+=[(10,Cue('loading'))]*2+[(10,Cue('reward',(640,632)))]*2+[(10,Cue('world'))]*3
        result,events,_=self.replay(frames,background=True)
        self.assertEqual(result,entry.READY)
        self.assertEqual(events,[(1,(1100,575)),(10,(642,575)),(10,(640,632))])
        self.assertEqual(self.replay(frames,background=False)[1],[])

    def test_title_retry_only_while_unchanged(self):
        title=[(10,classify(TITLE))]
        world=[(10,Cue('world'))]*10
        connecting=[(10,Cue('connecting'))]*6
        for trace,count in [(title*14,2),(title*4,1),(title*3+[(10,Cue('loading'))]*2+title*8,1),
                            (title*3+connecting+title*3,1),(title*3+connecting+title*14,2),
                            (title*3+connecting+[(10,Cue('resources'))]*2+title*8,1),
                            (title*3+[(10,Cue('enter',(670,606)))]*9,1)]:
            result,events,_=self.replay(trace+world,background=True)
            self.assertEqual(result,entry.READY)
            self.assertEqual(events,[(10,(642,575))]*count)

    def test_background_login_messages(self):
        with (patch('entry.w') as win,patch('entry.owner',return_value=(1,11)),
              patch('entry.read_only',return_value=False),patch('entry.down',return_value=False),
              patch('entry.send') as physical,patch('entry.win32api.SetCursorPos') as move):
            win.GetForegroundWindow.return_value=9
            win.GetClientRect.return_value=(0,0,1920,1080)
            win.IsIconic.return_value=False
            args=((1,11),(640,510),(1080,1920),Mock(is_set=lambda:False,wait=lambda _:False),lambda h:True,True)
            self.assertTrue(entry.click(*args))
            self.assertEqual([c.args for c in win.PostMessage.call_args_list],
                             [(1,m,b,765<<16|960) for m,b in [(512,0),(513,1),(514,0)]])
            win.IsIconic.return_value=True
            self.assertFalse(entry.click(*args))
            win.IsIconic.return_value=False
            win.GetForegroundWindow.side_effect=[9,1]
            self.assertFalse(entry.click(*args))
            self.assertEqual(win.PostMessage.call_count,4)
            physical.assert_not_called()
            move.assert_not_called()

    def test_title_retry_scopes_app_state_to_verified_click(self):
        cue=Cue('enter',(640,509))
        with (patch('entry.w') as win,patch('entry.owner',return_value=(1,11)),
              patch('entry.is_game',return_value=True),patch('entry.read_only',return_value=False),
              patch('entry.win32process.GetWindowThreadProcessId',return_value=(55,11)),
              patch('entry._attack_app_state',return_value=True) as state,
              patch('entry.click',return_value=True) as click):
            win.GetForegroundWindow.return_value=9
            win.IsIconic.return_value=False
            win.GetClientRect.return_value=(0,0,1920,1080)
            stop=Mock(is_set=lambda:False,wait=lambda _:False)
            def retry(ok):
                return entry.retry_title((1,11),cue,entry.Viewport(1080,1920),stop,lambda:ok,cursor_sync=False)
            self.assertEqual(retry(False),'changed')
            state.assert_not_called()
            self.assertEqual(retry(True),'sent')
            click.assert_called_once()
            self.assertEqual([c.args[2] for c in state.call_args_list],[True,False])
            click.side_effect=OSError
            with self.assertRaises(OSError):retry(True)
            self.assertFalse(state.call_args.args[2])
            win.SetForegroundWindow.assert_not_called()

    def test_monthly_retry_rechecks_then_restores_cursor(self):
        card=Cue('monthly',(640,566),'28')
        for case in ('ok','busy','focus','changed','stop','no_cursor','user_mouse','protected_move'):
            with self.subTest(case=case),ExitStack() as stack:
                def stub(name,**args):return stack.enter_context(patch('entry.'+name,**args))
                win=stub('w')
                stub('owner',side_effect=lambda h:(h,10+h))
                stub('is_game',side_effect=lambda h:h==1)
                stub('read_only',return_value=False)
                stub('down',return_value=False)
                stub('win32api.GetLastInputInfo',side_effect=[5,6] if case=='busy' else None,return_value=5)
                physical=stub('send')
                current=[9]
                old,target=(45,88),(960,849)
                mouse=[old]
                move=stub('win32api.SetCursorPos',side_effect=lambda p:mouse.__setitem__(0,p))
                win.GetCursorPos.side_effect=lambda:mouse[0]
                win.GetForegroundWindow.side_effect=lambda:current[0]
                win.GetClientRect.return_value=(0,0,1920,1080)
                win.IsIconic.return_value=False
                win.ClientToScreen.return_value=target
                stop=Mock(is_set=lambda:False,wait=lambda delay:case=='stop' and delay==.07)
                guard=stack.enter_context(patch('mouse_guard.protect'))
                guard.return_value.__enter__.return_value=lambda:True
                def refresh():
                    guard.assert_not_called()
                    self.assertEqual(current[0],9)
                    if case=='focus':current[0]=1
                    if case in ('user_mouse','protected_move'):mouse[0]=(800,400)
                    return case!='changed'
                result=entry.retry_monthly((1,11),card,entry.Viewport(1080,1920),stop,refresh,
                                           cursor_sync=case!='no_cursor',mouse_guard=case=='protected_move')
                self.assertEqual(result,{'ok':'sent','no_cursor':'sent','protected_move':'sent','busy':'busy'}.get(case,'changed'))
                physical.assert_not_called()
                win.SetForegroundWindow.assert_not_called()
                buttons=[c.args[1] for c in win.PostMessage.call_args_list if c.args[1] in (513,514)]
                self.assertEqual(buttons,[513,514] if case in ('ok','no_cursor','protected_move') else [])
                if case=='ok':
                    self.assertEqual([c.args[0] for c in move.call_args_list],[target,old])
                if case=='no_cursor':move.assert_not_called()
                if case=='protected_move':guard.assert_called_once_with(1)
                self.assertEqual(mouse[0],(800,400) if case in ('user_mouse','protected_move') else old)

    def test_only_launcher_owned_config_error_can_be_dismissed_in_background(self):
        with (patch('entry.w') as win,patch('entry.owner',side_effect=lambda h:(h,10)),
              patch('entry.is_launcher',return_value=True),patch('entry.read_only',return_value=False),
              patch('entry.Capture') as capture,patch('entry.Vision') as vision,patch('entry.click') as click):
            win.GetForegroundWindow.return_value=9
            win.IsWindowEnabled.return_value=False
            win.GetWindow.side_effect=lambda h,k:2 if k==entry.wc.GW_ENABLEDPOPUP else 1 if h==2 else 0
            capture.return_value.grab.return_value=np.zeros((360,550,3),np.uint8)
            reader=vision.return_value
            call=lambda:entry.dismiss_config_error(1,'Launcher.exe',Mock(wait=lambda _:False),True)
            reader.words.return_value=SAVED
            self.assertFalse(call())
            click.assert_not_called()
            reader.words.return_value=[('获取配置异常',1,1),('请稍后重试或联系客服(-25)',2,2),('好的',275,300)]
            self.assertTrue(call())
            self.assertEqual(click.call_args.args[0],(2,10))
            self.assertTrue(click.call_args.args[-1])
            win.SetForegroundWindow.assert_not_called()

    def test_no_click_on_lost_focus(self):
        with patch('entry.w') as win,patch('entry.owner',return_value=(1,11)),patch('entry.read_only',return_value=False), \
             patch('entry.send') as send,patch('entry.win32api.SetCursorPos') as move:
            win.GetForegroundWindow.return_value=9
            self.assertFalse(entry.click((1,11),(1100,580),(720,1280),Mock(is_set=lambda:False),lambda h:True))
            move.assert_not_called()
            send.assert_not_called()
