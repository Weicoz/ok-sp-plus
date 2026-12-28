"""Screen-only regression checks for in-game combat settings and cues."""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from combat import ANCHORS, Guard, defense_prompt, defense_keys, defense_strip
from viewport import Viewport,task_frame
from simple_combat import T, VERIFIED, Setup, Step


def paste(g,t,x,y):
    h,w=t.shape[:2]
    g[y-h//2:y-h//2+h,x-w//2:x-w//2+w]=t


def hud(icon='',caption='',stage=1):
    g=np.zeros((720,1280),np.uint8)
    for name,x,y in (('guard',1210,395),('dash',1197,424),('hp',548,667),('e',1200,600)):
        paste(g,ANCHORS[name],x,y)
    if icon:paste(g,ANCHORS['key_'+icon][stage],640,470)
    if caption:paste(g,ANCHORS['text_'+caption][stage],640,489)
    return cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)


class CombatPrompts(unittest.TestCase):
    def test_red_cross_not_cinderella_fire(self):
        guard = Guard()
        guard.audio_hint = 'dodge'
        for color, expected in (((155,85,248), 'dodge'), ((80,139,250), '')):
            img = np.zeros((720,1280,3), np.uint8)
            cv2.line(img,(440,300),(840,300),color,4)
            cv2.line(img,(640,120),(640,480),color,4)
            self.assertEqual(guard.cue(img)[0], expected)

    def test_bright_boss_arena_requires_timer_bar_health_and_aligned_legends(self):
        from combat import active,SIMPLE_HUD
        from hotel import T as hotel
        g=np.full((720,1280),90,np.uint8)
        x,y=hotel['xy_clock']
        for u,v,t in ((x,y,hotel['clock']),(1209,332,SIMPLE_HUD),(1207,415,ANCHORS['dash'])):
            h,w=t.shape
            g[v:v+h,u:u+w]=t
        g[[48,57],470:810]=180
        scores=(.35,.41,.33,.31,.76,.30)
        with patch('combat.hud_scores',return_value=scores) as hud_match:
            def recognized(frame):return active(cv2.cvtColor(frame,cv2.COLOR_GRAY2BGR))
            self.assertTrue(recognized(g))
            for top,bottom in ((100,140),(40,70),(320,360),(410,440)):
                hidden=g.copy()
                hidden[top:bottom]=90
                self.assertFalse(recognized(hidden))
            hud_match.return_value=(*scores[:4],.3,.3)
            self.assertFalse(recognized(g))

    def test_bottom_aligned_cues_are_local_to_native_16x10(self):
        for move in ('guard','dodge'):
            raw=np.full((800,1280,3),32,np.uint8)
            raw[80:]=hud(move,move)
            layout=Viewport.detect(raw)
            band=defense_strip(raw,layout)
            self.assertIsNotNone(band)
            image=task_frame(layout.frame(raw))
            self.assertEqual(Guard().observe(image,1,prompts_only=True,strip_override=band)[2],move)
            scene=np.maximum(hud(move,move),32)
            for frame in (scene,np.pad(scene,((40,40),(0,0),(0,0)))):
                self.assertIsNone(defense_strip(frame,Viewport.detect(frame)))

    def test_bright_gradient_requires_two_matching_details(self):
        for move,slope in [('guard',5),('dodge',3)]:
            for text in ('',move):
                image=hud(move,text)
                area=image[430:520,600:680]
                area[:]=area*.42+np.clip((np.arange(80)-30)*slope,0,145)[None,:,None]
                stats={}
                self.assertEqual(defense_prompt(image,stats=stats)[0],text)
                if text:self.assertTrue(stats['enhanced'])

    def test_continuous_prompt_retries_once_on_changing_battle_only(self):
        for move,delay in [('guard',.16),('dodge',.24)]:
            for frozen in (True,False):
                g=Guard()
                img=hud(move,move)
                fired=[]
                for i in range(20):
                    if not frozen:img[190:420,400:850]=10*i
                    t=i*.04
                    if g.observe(img,t,prompts_only=True)[2]:fired.append(t)
                self.assertEqual(fired,[0.] if frozen else [0.,delay])

    def test_no_delayed_repeat_after_hud_loss_or_handoff(self):
        for interrupt in ('focus','missing','unsent_repeat'):
            g=Guard()
            img=hud('guard','guard')
            self.assertEqual(g.observe(img,0,prompts_only=True)[2],'guard')
            if interrupt=='focus':g.switch_focus()
            if interrupt=='missing':g.observe(np.zeros_like(img),.04,prompts_only=True)
            for i in range(1,10):
                img[190:420,400:850]=10*i
                action=g.observe(img,i*.05,prompts_only=True)[2]
                if interrupt=='unsent_repeat' and i==4:
                    self.assertEqual(action,'guard')
                    g.unsent_prompt(action)
                else:self.assertFalse(action)

    def test_faded_caption_and_offset_key_still_agree(self):
        for move in ('guard','dodge'):
            for x,y in ((620,444),(660,490)):
                img=hud()
                paste(img,ANCHORS['key_'+move][1,:,:,None],x,y)
                label=cv2.GaussianBlur(ANCHORS['text_'+move][1],(9,9),2)
                paste(img,label[:,:,None],x,y+19)
                self.assertEqual(defense_prompt(img),(move,(x,y)))
            self.assertEqual(defense_prompt(hud(move,'')),('',()))

    def test_mismatched_prompts_at_every_animation_scale_are_ignored(self):
        for move,other in (('guard','dodge'),('dodge','guard')):
            for stage in range(3):
                for caption in ANCHORS['text_'+other]:
                    img=hud(move,'',stage)
                    paste(img,caption[:,:,None],640,489)
                    self.assertEqual(defense_prompt(img),('',()))

    def test_consecutive_hits_rearm_on_clear_battle_frames_only(self):
        for move in ('guard','dodge'):
            g=Guard()
            img=hud(move,move)
            empty=hud()
            for stamp,frame,expected in (
                    (1,img,move),(1.05,empty,''),(1.09,empty,''),(1.14,img,move),
                    (1.19,img,''),(1.25,empty,''),(1.34,img,''),
                    (1.45,empty,''),(1.56,img,move),(1.71,img,''),(1.93,img,'')):
                self.assertEqual(g.observe(frame,stamp,prompts_only=True)[2],expected)
            for now in (1.97,2.01):
                self.assertIsNone(g.observe(np.zeros_like(img),now,prompts_only=True))
            self.assertFalse(g.observe(img,2.11,prompts_only=True)[2])

    def test_alternating_prompts_fire_immediately_in_auto_combat(self):
        g=Guard()
        for i,move in enumerate(('guard','dodge','guard')):
            self.assertEqual(g.observe(hud(move,move),1+i*.10,prompts_only=True)[2],move)

    def test_shifted_airborne_prompt_keeps_caption_and_latch_across_focus_switch(self):
        for move in ('guard','dodge'):
            img=hud()
            paste(img,ANCHORS['key_'+move][1,:,:,None],654,482)
            paste(img,ANCHORS['text_'+move][1,:,:,None],654,501)
            guard=Guard()
            with patch('combat.hud_scores',return_value=(.35,.52,.42,.42,.91,.33)):
                self.assertEqual(guard.observe(img,10,prompts_only=True)[2],move)
                guard.switch_focus()
                self.assertFalse(guard.observe(img,10.47,prompts_only=True)[2])
                guard.switch_focus()
                self.assertEqual(guard.observe(img,11.5,prompts_only=True)[2],move)
                guard.unsent_prompt(move)
                guard.switch_focus()
                self.assertEqual(guard.observe(img,11.55,prompts_only=True)[2],move)

    def test_legend_and_color_alone_do_not_trigger_auto(self):
        img=hud()
        self.assertEqual(defense_keys(img),{'guard':'鼠标右键','dodge':'Shift'})
        guard=Guard()
        with patch.object(guard,'cue',return_value=('guard',(320,120))) as flash:
            self.assertEqual(guard.observe(img,1,prompts_only=True),('战斗中',(),''))
            flash.assert_not_called()

    def test_key_and_label_must_match(self):
        for key,text in [('guard',''),('','guard'),('dodge','guard'),('guard','dodge'),('dodge','')]:
            with self.subTest(icon=key,caption=text):
                self.assertEqual(defense_prompt(hud(key,text)),('',()))
        a=hud('guard','guard')
        a[325:480,1110:]=0
        self.assertIsNone(Guard().observe(a,1,prompts_only=True))

    def test_faded_boss_hud_requires_matching_prompt_hp_legend_and_skill(self):
        # Airborne harpy, 19 s. The normal battle gate fails throughout the QTE.
        faded=(.35,.52,.42,.42,.91,.33)
        for move in ('guard','dodge'):
            g=Guard()
            img=hud(move,move)
            with patch('combat.hud_scores',return_value=faded):
                self.assertIsNone(g.observe(hud(),18.6,prompts_only=True))
                self.assertIsNone(g.observe(hud(move,''),18.65,prompts_only=True))
                self.assertEqual(g.observe(img,18.71,prompts_only=True)[2],move)
                with patch('combat.hud_scores',return_value=(.29,.28,.48,.45,.91,.41)):
                    for t in (18.8,19.,19.2):
                        self.assertIsNone(g.observe(img,t,prompts_only=True))
                for t in np.arange(19.4,23.7,.1):
                    self.assertEqual(g.observe(img,t,prompts_only=True)[2],'')
                self.assertEqual(g.observe(img,24.27,prompts_only=True)[2],move)
            for missing in ((0,1),(2,3),(4,)):
                scores=list(faded)
                for index in missing:scores[index]=0
                with patch('combat.hud_scores',return_value=scores):
                    self.assertIsNone(g.observe(img,25,prompts_only=True))

    def test_prompt_fires_immediately_once_then_rearms(self):
        guard=Guard()
        def react(move,now,stage=1):
            return guard.observe(hud(move,move,stage),now,600,prompts_only=True)[2]
        for move in ('guard','dodge'):
            guard.reset()
            self.assertEqual(react(move,0,0),move)
            self.assertEqual(react(move,.06,1),'')
            self.assertEqual(react(move,.22,2),'')
            self.assertEqual(react('',.32),'')
            self.assertEqual(react(move,.39),'')
            self.assertEqual(react('',.61),'')
            self.assertEqual(react(move,.75),move)

    def test_dropped_prompt_requires_fresh_visual_confirmation(self):
        g=Guard()
        img=hud('guard','guard')
        self.assertEqual(g.observe(img,1,prompts_only=True)[2],'guard')
        g.unsent_prompt('guard')
        self.assertFalse(g.observe(hud(),1.06,prompts_only=True)[2])
        self.assertEqual(g.observe(img,1.1,prompts_only=True)[2],'guard')
        self.assertFalse(g.observe(img,1.16,prompts_only=True)[2])

    def test_new_prompt_overrides_delayed_flash(self):
        g=Guard()
        g.pending=(1.1,(400,230))
        self.assertEqual(g.observe(hud('guard','guard'),1)[2],'guard')
        self.assertIsNone(g.pending)
        self.assertEqual(g.observe(hud('dodge','dodge'),1.15)[2],'dodge')


def settings(tab,choice,*,top=False,opened=False,selected=''):
    g=np.zeros((720,1280),np.uint8)
    for name,x,y in [('config',50,43),('close',1230,42),('combat',91,51),('tab_on',tab,43)]:
        paste(g,T[name],x,y)
    first=364 if top else 254
    for i in range(5 if top else 6):
        y=first+65*i
        paste(g,T['label'+str(i)],80 if i<3 else 96,y)
        paste(g,T['simple' if i==0 else choice if i==1 else 'on'],1087,y)
        paste(g,T['open' if opened and i==1 else 'shut'],1221,y)
    if opened:
        up=first+65+58
        paste(g,T['on'],1087,up)
        paste(g,T['off'],1087,up+49)
        if selected:paste(g,T['selected'],1220,up if selected=='on' else up+49)
    return cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)


def exit_frame(state):
    g=np.zeros((720,1280),np.uint8)
    if state=='menu':
        paste(g,T['menu'],238,202)
        paste(g,T['gear'],1039,217)
    if state=='world':
        paste(g,T['esc'],1225,69)
        paste(g,T['f1'],889,69)
    return cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)


class DefenseSetup(unittest.TestCase):
    def test_esc_retries_only_on_confirmed_layer(self):
        s=Setup()
        top=settings(795,'on',top=True)
        self.assertEqual(s.propose(top).action,'scroll_down')
        step=s.propose(settings(795,'on'))
        self.assertEqual(step,Step(VERIFIED,'menu'))
        self.assertFalse(step.seen().point)
        s.record(step,1)
        for img in (settings(795,'off',top=True),settings(795,'on',opened=True,selected='on'),
                    exit_frame('unknown')):
            self.assertIsNone(s.propose(img))
        self.assertIsNone(s.observe(top,2))
        self.assertIsNone(s.observe(top,3))
        self.assertEqual(s.observe(top,3.5),step)
        s.record(step,3.5)
        for t in (6,6.2):self.assertIsNone(s.observe(top,t))
        menu=exit_frame('menu')
        self.assertIsNone(s.observe(menu,7))
        back=s.observe(menu,7.2)
        self.assertEqual(back.action,'menu')
        s.record(back,7.2)
        self.assertIsNone(s.propose(top))
        self.assertIsNone(s.observe(menu,10))
        self.assertEqual(s.observe(menu,10.2),back)
        s.record(back,10.2)
        for t in (13,13.2):self.assertIsNone(s.observe(menu,t))
        world=exit_frame('world')
        self.assertIsNone(s.observe(world,13.4))
        self.assertFalse(s.observe(world,13.6).action)
        self.assertTrue(s.ready)

    def test_exit_timeout_distinguishes_completed_check(self):
        s=Setup()
        s.record(s.propose(settings(795,'on')),1)
        with self.assertRaisesRegex(RuntimeError,'退出后未识别到大世界'):
            s.observe(exit_frame('unknown'),16)
        self.assertFalse(s.ready)

    def test_final_menu_esc_does_not_wait_for_world_recognition(self):
        s=Setup()
        s.record(s.propose(settings(795,'on')),1)
        menu=exit_frame('menu')
        self.assertIsNone(s.observe(menu,7))
        back=s.observe(menu,7.2)
        self.assertEqual(back.action,'menu')
        s.record(back,7.2)
        # The folded HUD can be unrecognized after Esc; do not timeout here.
        unknown=exit_frame('unknown')
        self.assertIsNone(s.observe(unknown,8))
        self.assertEqual(s.observe(unknown,8.2),Step('自动战斗就绪'))
        self.assertTrue(s.ready)

    def test_sword_center_and_tab_transition(self):
        s=Setup()
        for x in (726,795,817):
            g=np.zeros((720,1280),np.uint8)
            paste(g,T['config'],50,43)
            paste(g,T['close'],1230,42)
            paste(g,T['tab'],795,43)
            def propose():return s.propose(cv2.cvtColor(g,cv2.COLOR_GRAY2BGR))
            self.assertIsNone(propose())  # a partial edge alone is not a tab
            paste(g,T['tab_on'][11:39,12:40],x,43)
            self.assertIsNone(propose())  # wait for the active ring
            ring=T['tab_on'].copy()
            ring[10:40,11:41]=0
            paste(g,ring,x-60,43)
            self.assertEqual(propose(),Step('切换战斗设置 · E 键 · 相距 1 页','settings_next'))
            paste(g,T['tab_on'][11:39,12:40],880,43)
            self.assertIsNone(propose())
            g[:,860:900]=0
            paste(g,T['combat'],91,51)
            self.assertIsNone(propose())
            paste(g,T['combat']*0,91,51)
            paste(g,T['tab_on'],x,43)
            self.assertIsNone(propose())
            self.assertEqual(s.propose(settings(x,'on')).label,VERIFIED)

    def test_keyboard_tabs_follow_the_selection_until_combat(self):
        def frame(current,target,extra=0):
            g=np.zeros((720,1280),np.uint8)
            paste(g,T['config'],50,43)
            paste(g,T['close'],1230,42)
            ring=T['tab_on'].copy()
            ring[10:40,11:41]=0
            paste(g,ring,current,43)
            if extra:paste(g,ring,extra,43)
            paste(g,T['tab_on'][11:39,12:40],target,43)
            return cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        s=Setup()
        for i in range(7):
            x=817 if i<5 else 795
            img=frame(x-60*(7-i),x)
            self.assertIsNone(s.observe(img,i))
            step=s.observe(img,i+.15)
            self.assertEqual(step.action,'settings_next')
            self.assertEqual(step.seen().point,())
            s.record(step,i+.2)
        img=settings(795,'on')
        self.assertIsNone(s.observe(img,7))
        self.assertEqual(s.observe(img,7.15).label,VERIFIED)
        self.assertEqual(s.propose(frame(786,726)).action,'settings_prev')
        self.assertIsNone(s.propose(frame(390,810,450)))
        self.assertIsNone(s.propose(frame(420,810)))
        self.assertIsNone(s.propose(frame(810,810)))

    def test_tab_retry_is_bounded_and_dropdown_is_not_retried(self):
        s=Setup()
        step=Step('切换战斗设置 · E 键 · 相距 7 页','settings_next')
        with patch.object(s,'propose',return_value=step):
            s.record(Step('打开游戏设置'),0)
            s.record(step,1)
            for now in (2,2.9):self.assertIsNone(s.observe(None,now))
            self.assertEqual(s.observe(None,3.5),step)
            s.record(step,3.5)
            self.assertIsNone(s.observe(None,6))
            with self.assertRaisesRegex(RuntimeError,'切换战斗设置'):s.observe(None,6.5)
        img=settings(817,'on',top=True)
        paste(img,cv2.cvtColor(T['open'],cv2.COLOR_GRAY2BGR),1221,364)
        step=s.propose(img)
        self.assertEqual(step,Step('收起操作模式','click',1087,364))
        s.record(step,7)
        self.assertIsNone(s.observe(img,10))
        with self.assertRaisesRegex(RuntimeError,'收起操作模式'):s.observe(img,11)

    def test_closed_dropdown_waits_for_same_row_then_tries_arrow_once(self):
        from simple_combat import SettingsUnchanged
        from resilience import recoverable
        s=Setup()
        closed=settings(795,'off')
        first=s.propose(closed)
        self.assertEqual(first,Step('展开辅助化解','click',1087,319))
        s.record(first,0)
        self.assertIsNone(s.observe(closed,.8))
        self.assertIsNone(s.observe(closed,1.6))
        retry=s.observe(closed,1.9)
        self.assertEqual(retry,Step('展开辅助化解','click',1221,319))
        self.assertEqual(s.propose(closed),retry)
        s.record(retry,2)
        self.assertIsNone(s.observe(closed,3.9))
        with self.assertRaises(SettingsUnchanged) as error:s.observe(closed,4.1)
        self.assertFalse(recoverable(error.exception))

    def test_dropdown_requires_matching_option_before_next_action(self):
        s=Setup()
        s.record(s.propose(settings(795,'off')),0)
        # A scroll, page change, missing selection mark or false 'all on'
        # reading must not advance the settings sequence.
        for img in (settings(795,'on'),settings(795,'off',top=True),exit_frame('menu'),
                    settings(795,'off',opened=True,selected='on'),
                    settings(795,'off',opened=True)):
            self.assertIsNone(s.propose(img))
        opened=settings(795,'off',opened=True,selected='off')
        self.assertIsNone(s.observe(opened,.7))
        selected=s.observe(opened,1)
        self.assertEqual(selected,Step('开启辅助化解','click',1087,377))
        s.record(selected,1)
        self.assertEqual(s.propose(settings(795,'on')).label,VERIFIED)

    def test_classic_dropdown_replays_original_y_without_switching_rows(self):
        s=Setup()
        img=settings(795,'off',top=True)
        def stamp(name,x,y):paste(img,cv2.cvtColor(T[name],cv2.COLOR_GRAY2BGR),x,y)
        stamp('classic',1087,364)
        first=s.propose(img)
        self.assertEqual(first,Step('展开操作模式','click',1087,364))
        s.record(first,0)
        self.assertEqual(s.propose(img),Step('展开操作模式','click',1221,364))
        stamp('open',1221,364)
        stamp('classic',1087,422)
        stamp('simple',1087,471)
        self.assertIsNone(s.propose(img))
        stamp('selected',1220,422)
        self.assertEqual(s.propose(img),Step('选择简化模式','click',1087,471))

    def test_off_to_on_and_never_turn_off(self):
        for tab in (726,795):
            s=Setup()
            self.assertEqual(s.propose(settings(tab,'off')),Step('展开辅助化解','click',1087,319))
            self.assertEqual(s.propose(settings(tab,'off',top=True,opened=True,selected='off')),
                             Step('开启辅助化解','click',1087,487))
            self.assertEqual(s.propose(settings(tab,'on',opened=True,selected='on')),
                             Step('收起辅助化解','click',1087,319))
            self.assertEqual(s.propose(settings(tab,'on')).label,VERIFIED)
            for selected in ('','on'):
                self.assertIsNone(s.propose(settings(tab,'off',opened=True,selected=selected)))
