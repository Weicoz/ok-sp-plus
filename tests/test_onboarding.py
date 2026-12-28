"""Offline client templates and injected OCR rows. No actual account or game."""
import contextlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from actions import DEFAULTS, VIRTUAL
import game_text
import onboarding
from quest import Quest,T
from tests.test_story import pointer_frame,dialog
from vision import Vision,Seen,ANCHORS
from worker import Worker


CFG=dict(DEFAULTS,onboarding=True,quest=True,navigate=True,background=True,talk=True,
         auto_combat=False,quest_fight=False)
OBJECTIVE=[('主线任务',117,170),('调查案发现场(2/3)',156,198),('9米',80,216)]
ENGLISH=[('Main Quest',117,170),('Investigate the scene (2/3)',174,198),('9 m',80,216)]
SUMMARY=[('Story Summary',635,268),('Continue Watching',435,560),('Skip Story',830,560)]
QUESTION=[('Skip the current story?',640,258),('Cancel',472,456),('Confirm',830,456)]


def put(frame,template,x,y):
    h,w=template.shape
    frame[y:y+h,x:x+w]=template[:,:,None]


def tracking(*,prompt=False):
    image=np.full((720,1280,3),31,np.uint8)
    for name,x,y in (('track',31,163),('j',39,112),('alt',1211,54),('target',628,288)):
        put(image,T[name],x,y)
    if prompt:put(image,cv2.resize(ANCHORS['f'],(19,19)),623,367)
    return image


def story(*,branch=False):
    frame=pointer_frame()
    put(frame,cv2.resize(ANCHORS['arrows'],(30,24)),1210,50)
    if branch:
        put(frame,T['more'],800,512)
        put(frame,T['speech'],811,344)
    return frame


class Reader(Vision):
    def __init__(self,rows=()):
        self.rows=rows
        self.checks=0

    def words(self,img,x,y,r,b,*a,**kw):
        if (x,y,r,b)==(0,0,1280,680):self.checks+=1
        scale=img.shape[1]//1280
        return [(t,u*scale,v*scale) for t,u,v in self.rows if x<=u*scale<r and y<=v*scale<b]


class Guide(unittest.TestCase):
    def test_opt_in_never_yields_to_hotel_or_managed_queue(self):
        self.assertFalse(onboarding.enabled(DEFAULTS))
        self.assertTrue(onboarding.enabled(CFG))
        for options in (dict(onboarding=1),dict(quest=False),dict(hotel=True),dict(managed_task=True)):
            self.assertFalse(onboarding.enabled(dict(CFG,**options)))

    def test_opening_quest_uses_new_marker_distance_and_remaining_progress(self):
        reader=Reader(OBJECTIVE)
        img=tracking()
        q=Quest()
        seen=q.scan(img,reader,CFG,1.,True)
        self.assertEqual(seen.action,'walk')
        self.assertTrue(onboarding.safe_quest(seen,q,reader,img,1.))
        self.assertFalse(onboarding.safe_quest(seen,q,reader,img,2.))
        self.assertTrue(onboarding.recheck_quest(img,img,reader,CFG,seen,q.scene,2.,True))
        for change in ([],OBJECTIVE[:2],OBJECTIVE[:2]+[('5米',80,216)],
                       OBJECTIVE+[('破幕',350,100)],
                       [('主线任务',117,170),('调查案发现场(3/3)',156,198),('9米',80,216)]):
            reader.rows=change
            self.assertFalse(onboarding.recheck_quest(img,img,reader,CFG,seen,q.scene,2.,True))

    def test_english_route_requires_a_named_unfinished_main_quest(self):
        img=tracking()
        for title,text,kind in [('Main Quest','Investigate the scene (2/3)','inspect'),
                                ('Main Story','Head to the station','walk'),
                                ('Story Quest','Follow the detective','walk'),
                                ('Main Mission','Speak with Alice','talk'),
                                ('Prologue: First Case','Find the witness','walk')]:
            with self.subTest(title=title,text=text):
                self.assertEqual(game_text.opening_goal(title,text),kind)
                v=Reader([(title,113,170),(text,164,198),('9m',80,216)])
                q=Quest()
                seen=q.scan(img,v,CFG,1.,True)
                self.assertEqual(seen.action,'walk')
                self.assertTrue(onboarding.safe_quest(seen,q,v,img,1.))
                self.assertTrue(onboarding.recheck_quest(img,img,v,CFG,seen,q.scene,2.,True))
                for options in (dict(navigate=False),dict(onboarding=False),dict(managed_task=True),dict(hotel=True)):
                    self.assertFalse(Quest().scan(img,v,dict(CFG,**options),1.,True).action)
        for text in ('Investigate the scene (3/3)','Talk to','Reach the','Follow the detective (3/?)',
                     'Talk to Alice and collect the reward','Talk to Alice and unlock the shop',
                     'Find the chest','Go to the daily challenge','Select a character','Claim all',
                     'Investigate the scene (0/0)','Examine the desk (1/2) (2/2)'):
            self.assertFalse(game_text.opening_goal('Main Quest',text),text)
        for title in ('Unknown','Side Quest','Daily Quest','Main Quest Reward',''):
            self.assertFalse(game_text.opening_goal(title,'Talk to Alice'),title)

    def test_guided_quest_rejects_second_marker_and_conflicting_distances(self):
        img=tracking()
        v=Reader(ENGLISH)
        q=Quest()
        seen=q.scan(img,v,CFG,1.,True)
        self.assertEqual(seen.action,'walk')
        other=img.copy()
        put(other,T['target'],781,288)
        self.assertFalse(onboarding.recheck_quest(other,other,v,CFG,seen,q.scene,2.,True))
        v.rows=ENGLISH+[('15 m',87,216)]
        self.assertFalse(onboarding.recheck_quest(img,img,v,CFG,seen,q.scene,2.,True))
        self.assertFalse(Quest().scan(img,v,CFG,2.,True).action)

    def test_english_interaction_matches_keycap_objective_and_current_frame(self):
        img=tracking(prompt=True)
        for goal,prompt in (('Talk to Alice','Talk'),('Examine the desk','Inspect')):
            rows=[ENGLISH[0],(goal,156,198),('3m',80,216)]
            v=Reader(rows+[(prompt,742,375)])
            q=Quest()
            seen=q.scan(img,v,CFG,1.,True)
            self.assertEqual(seen.action,'F')
            self.assertTrue(onboarding.safe_quest(seen,q,v,img,1.))
            self.assertFalse(onboarding.safe_quest(seen,q,v,img,1.3))
            self.assertTrue(onboarding.recheck_quest(img,img,v,CFG,seen,q.scene,1.3,True))
            for labels in ([],[('Claim',742,375)],[('Open',742,375)],[(prompt,742,396)],
                           [('Talk' if prompt=='Inspect' else 'Investigate',742,375)],
                           [(prompt,742,375),('Other',809,391)]):
                v.rows=rows+labels
                self.assertFalse(onboarding.recheck_quest(img,img,v,CFG,seen,q.scene,1.3,True))
            with patch.dict(VIRTUAL,F=ord('G')):
                for key,ok in [('G',True),('F',False),('H',False)]:
                    v.rows=rows+[(prompt,742,375),(key,632,375)]
                    proposal=Quest().scan(img,v,CFG,1.,True)
                    self.assertEqual(proposal.action=='F',ok)
        q=Quest()
        for stamp,name in ((1.,'Alice'),(1.2,'Betty'),(1.4,'Betty')):
            v=Reader([ENGLISH[0],('Talk to '+name,155,198),('3m',80,216),('Talk',742,375)])
            seen=q.scan(img,v,CFG,stamp,True)
            self.assertEqual(q.choose(seen,stamp),'F' if stamp==1.4 else None)

    def test_english_story_requires_opt_in_and_specific_controls(self):
        img=pointer_frame()
        for rows,pending,expected in [
                ([('Skip Story',1130,62)],False,'skip'),
                ([('Dialogue History',130,50),('Skip',1120,62)],False,'skip'),
                ([('Dialogue History',130,50),('Click to Continue',650,644)],False,'next'),
                (SUMMARY,False,'skip'),(QUESTION,True,'confirm')]:
            v=Reader(rows)
            g=onboarding.OpeningGuide()
            self.assertFalse(g.before(v,img,1.))
            seen=v.scan(img,CFG,pending)
            self.assertEqual(seen.action,expected)
            self.assertFalse(g.review(v,img,seen,None,1.,pending=pending))
            for options in (dict(onboarding=False),dict(talk=False,skip=True),dict(hotel=True),dict(managed_task=True)):
                self.assertFalse(v.scan(img,dict(CFG,**options),pending).action)
        for rows in ([('Skip',1120,62)],[('Skip Story',600,380)],[('Auto',130,50),('Skip',1120,62)],
                     SUMMARY[1:],SUMMARY[:-1],SUMMARY+[('OK',610,560)],
                     SUMMARY[:2]+[('Skip Story',370,560)],SUMMARY+[('支付',600,319)]):
            self.assertFalse(Reader(rows).scan(img,CFG).action,rows)

    def test_skip_confirmation_needs_the_same_dialog_and_an_own_skip(self):
        img=pointer_frame()
        original=Reader(QUESTION).scan(img,CFG,True)
        self.assertFalse(onboarding.safe_story(original,False,False))
        self.assertFalse(Reader(QUESTION).scan(img,CFG,False).action)
        self.assertTrue(original.same_dialog(Reader(QUESTION).scan(img,CFG,True)))
        for rows in (QUESTION[1:],QUESTION[:-1],[('Continue?',640,258),*QUESTION[1:]],
                     QUESTION+[('选择',605,350)],QUESTION+[('Charge 10',512,589)],
                     QUESTION+[('Confirm',784,411)],QUESTION[:2]+[('Confirm',458,456)],
                     QUESTION[:2]+[('Confirm',829,478)]):
            self.assertFalse(Reader(rows).scan(img,CFG,True).action,rows)
        changed=Reader([('Skip the current cutscene?',640,258),*QUESTION[1:]]).scan(img,CFG,True)
        self.assertFalse(original.same_dialog(changed))

    def test_english_manual_and_hard_stops_include_reordered_ocr_boxes(self):
        img=story()
        for wanted,labels in {
                'account':['Sign-in','Verify Now','Password','E-mail','Create Your Character',
                           'Choose a Server','OTP','Privacy Policy','Terms of Service','Enter your name'],
                'payment':['Top-up','Use 60','Collect All','Claim','Spend 20','Use Stamina','Redeem',
                           'Purchase','Buy Now','Subscription','Delete','Reward','領取','扣費',
                           'Confirm Order','Billing','Charge'],
                'draw':['10x Draw','Pull x10','Recruit','Summon','Revelation','Repertoire'],
                'choice':['Choose a response','Select an option','Cancel','Confirm','This cannot be undone']
        }.items():
            for label in labels:
                with self.subTest(label=label):
                    self.assertEqual(onboarding.screen_check(Reader([(label,582,366)]),img)[0],wanted)
        for first,last,wanted in [('Cl','aim','payment'),('Sign','In','account'),('抽','取','draw'),
                                  ('Choose','an option','choice'),('购','买','payment'),
                                  ('Con','firm','choice'),('Can','cel','choice'),('取','消','choice')]:
            v=Reader([(last,595,354),('Other',110,599),(first,547,355)])
            self.assertEqual(onboarding.screen_check(v,img)[0],wanted)

    def test_nearby_interaction_requires_investigation_row_and_objective(self):
        v=Reader(OBJECTIVE[:2]+[('3米',80,216),('调查',740,375)])
        img=tracking(prompt=True)
        q=Quest()
        seen=q.scan(img,v,CFG,1.,True)
        self.assertEqual(seen.action,'F')
        self.assertTrue(onboarding.safe_quest(seen,q,v,img,1.))
        for other in (Seen('单句对话 · 好','F',(1540,930)),Seen('任务交互 · 领取','F',seen.point),
                      Seen('任务交互 · 对话','F',seen.point),Seen('询问标记人物','F',seen.point),
                      Seen('任务列表 · 追踪当前选中任务','click',(1520,1052))):
            self.assertFalse(onboarding.safe_quest(other,q,v,img,1.))
        q.pos=()
        self.assertFalse(onboarding.safe_quest(seen,q,v,img,1.))

    def test_unknown_screen_rechecks_without_reusing_old_control(self):
        g=onboarding.OpeningGuide()
        v=Reader()
        img=story()
        unknown=Seen('等待剧情控件')
        self.assertFalse(g.before(v,img,1.))
        self.assertFalse(g.review(v,img,unknown,None,1.))
        t=3.
        for delay in (3,5,8,8):
            self.assertFalse(g.before(v,img,t))
            self.assertIn(f'{delay} 秒',g.review(v,img,unknown,None,t))
            old=v.checks
            self.assertTrue(g.before(v,img,t+delay-.01))
            self.assertEqual(v.checks,old)
            t+=delay
        self.assertFalse(g.before(v,img,t))
        self.assertFalse(g.review(v,img,v.scan(img,CFG),None,t))
        self.assertEqual(g.pauses.count,0)
        self.assertFalse(g.halted)

    def test_generic_confirmation_and_branches_cannot_confirm(self):
        g=onboarding.OpeningGuide()
        v=Reader([('取消',455,465),('确定',777,465)])
        self.assertIn('手动',g.before(v,story(),1.))
        self.assertFalse(g.halted)
        self.assertTrue(g.bind((11,(1280,720))))
        self.assertFalse(g.before(Reader(),story(),1.1))
        self.assertIn('手动',g.review(v,story(),dialog(),None,1.1,pending=False))
        self.assertFalse(onboarding.safe_story(Seen('普通确认','confirm',(1500,900)),True,False))
        self.assertTrue(onboarding.safe_story(dialog(),True,False))
        self.assertTrue(onboarding.multiple_choices(story(branch=True)))

    def test_stops_are_localized_and_do_not_include_recognized_account_text(self):
        for text in ('破幕','限时剧目','首演劇目','十连抽取','演绎弹','REVELATIONS','Repertoire',
                     '点击招募','购买','支付','消耗','领取','切换账号','登录','注册','创建角色'):
            with self.subTest(text=text):
                g=onboarding.OpeningGuide()
                v=Reader([(text+' Alice',712,440)])
                message=g.before(v,story(),1.)
                self.assertTrue(g.halted)
                self.assertNotIn('Alice',message)
                self.assertEqual(g.before(Reader(),story(),100.),message)


class BackgroundWorker(unittest.TestCase):
    def drive(self,frames,*,cfg=CFG,preparing=False,down=False,observing=False,battle=None,
              ocr_time=(),capture_time=0.,initial_capture_time=0.,change=''):
        w=Worker()
        w.configure(dict(cfg),not preparing,prepare=preparing)
        emitted=[]
        stopped=[]
        w.halted.connect(stopped.append)
        clock=[1.]
        remaining=list(frames)
        reader=Reader()
        original=reader.words
        def timed_words(img,x,y,r,b,*args,**kwargs):
            rows=original(img,x,y,r,b,*args,**kwargs)
            if (x,y,r,b)==(0,0,1280,680) and reader.checks<=len(ocr_time):
                clock[0]+=ocr_time[reader.checks-1]
                if reader.checks==2 and change=='ocr_focus':win.GetForegroundWindow.return_value=3
            return rows
        reader.words=timed_words
        def wait(seconds):
            if seconds==.025:clock[0]+=.22
            return not remaining or bool(stopped)
        def grab(h):
            frame,reader.rows=remaining.pop(0)
            if remaining:clock[0]+=initial_capture_time
            if not remaining:
                clock[0]+=capture_time
                if change=='focus':win.GetForegroundWindow.return_value=3
                if change=='process':game.return_value=(91,7,4.)
                if change=='permission':permission.return_value=True
                if change=='capture':camera.return_value.method='GDI'
            return frame.copy()
        def send(h,move,seen,opts,allowed,layout):
            if not allowed():return False
            if 'story_deadline' in opts:self.assertGreater(opts['story_deadline'],clock[0])
            emitted.append((move,seen.action))
            return True
        with (patch('worker.Capture') as camera,patch('worker.Vision',return_value=reader),
              patch('worker.w') as win,patch('worker.is_game',return_value=(91,7,3.)) as game,
              patch('worker.read_only',return_value=observing) as permission,patch('worker.locate',return_value=91),
              patch('worker.verified_this_run',return_value=False),patch('worker.Setup') as setup,
              patch('worker.Guard.observe',return_value=battle),patch('worker.down',return_value=down),
              patch('worker.perform') as front,patch('worker.background_input',side_effect=send),
              patch('worker.CLOCK',side_effect=lambda:clock[0]),patch.object(w.exit,'wait',side_effect=wait)):
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            camera.return_value.method='WGC'
            camera.return_value.grab.side_effect=grab
            setup.return_value.propose.return_value=None
            setup.return_value.verified=False
            w.loop()
            front.assert_not_called()
        return emitted,stopped

    def test_guided_age_limit_applies_to_each_capture_and_its_own_ocr(self):
        for scene,words,expected in ((story(),[],('click','skip')),(tracking(),ENGLISH,('walk','walk'))):
            rows=[(scene,words)]*3
            self.assertEqual(self.drive(rows,ocr_time=(.1,.33,.35)),([expected],[]))
            self.assertFalse(self.drive(rows[:2],ocr_time=(.1,.61))[0])
            self.assertFalse(self.drive(rows,ocr_time=(.1,.1,.61))[0])
            # Timing begins before each grab, including the initial observation.
            self.assertFalse(self.drive(rows,ocr_time=(.1,.1,.3),capture_time=.31)[0])
            self.assertFalse(self.drive(rows,ocr_time=(.1,.3,.1),initial_capture_time=.31)[0])
            for change in ('focus','ocr_focus','process','permission','capture'):
                self.assertFalse(self.drive(rows,ocr_time=(.1,.33,.35),change=change)[0],change)

    def test_story_and_tracked_task_resume_on_fresh_frames(self):
        rows=[(story(),[])]*3
        self.assertEqual(self.drive(rows),([('click','skip')],[]))
        self.assertEqual(self.drive(rows,cfg=dict(CFG,talk=False,skip=True)),([],[]))
        rows=[(tracking(),OBJECTIVE)]*3
        self.assertEqual(self.drive(rows),([('walk','walk')],[]))
        self.assertEqual(self.drive(rows,cfg=dict(CFG,navigate=False)),([],[]))
        rows=[(tracking(prompt=True),OBJECTIVE[:2]+[('3米',80,216),('调查',740,375)])]*3
        self.assertEqual(self.drive(rows),([('F','F')],[]))

    def test_english_story_handoff_reset_and_recheck(self):
        frame=pointer_frame()
        skip=[(frame,[('Skip Story',1150,49)])]*3
        self.assertEqual(self.drive(skip+[(frame,QUESTION)]*3),([('click','skip'),('click','confirm')],[]))
        self.assertEqual(self.drive([(frame,QUESTION)]*4),([],[]))
        self.assertEqual(self.drive([(frame,SUMMARY)]*3),([('click','skip')],[]))
        self.assertEqual(self.drive([(frame,SUMMARY)]*3,cfg=dict(CFG,talk=False,skip=True)),([],[]))
        for warning in ('Verify Now','Purchase','Choose an option','10x Draw','Claim'):
            self.assertFalse(self.drive(skip[:2]+[(frame,[(warning,550,410)])])[0])
            self.assertEqual(self.drive(skip+[(frame,QUESTION)]*2+[(frame,QUESTION+[(warning,513,351)])])[0],
                             [('click','skip')])

    def test_english_quest_rechecks_target_and_risks_before_dispatch(self):
        rows=[(tracking(),ENGLISH)]*3
        self.assertEqual(self.drive(rows),([('walk','walk')],[]))
        talk=[ENGLISH[0],('Speak with Alice',150,198),('3m',80,216),('Talk',740,375)]
        frame=tracking(prompt=True)
        self.assertEqual(self.drive([(frame,talk)]*3),([('F','F')],[]))
        for label in ('Choose an option','Login','Use 60','Purchase','Reward','Gacha','Choose a Server'):
            self.assertFalse(self.drive([(frame,talk)]*2+[(frame,talk+[(label,630,499)])])[0])
        other=[ENGLISH[0],('Speak with Betty',150,198),*talk[2:]]
        self.assertFalse(self.drive([(frame,talk)]*2+[(frame,other)])[0])

    def test_recheck_refuses_new_overlay_changed_size_read_only_or_f8(self):
        for image,words in ((story(),[]),(tracking(),OBJECTIVE)):
            rows=[(image,words)]*2
            for last in ((image,[('十连抽取',848,590)]),
                         (cv2.resize(image,(1920,1080)),words),(story(branch=True),words)):
                self.assertFalse(self.drive(rows+[last])[0])
            self.assertFalse(self.drive(rows+rows,observing=True)[0])
            self.assertFalse(self.drive(rows+rows,down=True)[0])

    def test_account_draw_and_checkout_stop_without_dispatch(self):
        for t in ('登录账号','演绎弹','确认消费'):
            sent,halted=self.drive([(story(),[(t,1100,445)])]*3)
            self.assertFalse(sent)
            self.assertEqual(len(halted),1)

    def test_preparing_and_transition_to_battle_still_block_risky_overlay(self):
        cfg=dict(CFG,auto_combat=True)
        rows=[(story(),[('首演剧目',879,567)])]*3
        for options in (dict(preparing=True),dict(battle=('战斗中',(),''))):
            sent,halted=self.drive(rows,cfg=cfg,**options)
            self.assertFalse(sent)
            self.assertEqual(len(halted),1)

    def test_no_automatic_choice_or_combat_and_no_quest_during_preparation(self):
        self.assertFalse(self.drive([(story(branch=True),[])]*3)[0])
        self.assertFalse(self.drive([(tracking(),OBJECTIVE)]*3,battle=('战斗中',(),'guard'))[0])
        cfg=dict(CFG,onboarding=False,auto_combat=True)
        self.assertFalse(self.drive([(tracking(),OBJECTIVE)]*4,cfg=cfg,preparing=True)[0])

    def test_non_guide_arrow_cannot_skip_over_a_fresh_multi_choice_dialog(self):
        cfg=dict(CFG,onboarding=False,quest=False)
        rows=[(story(),[])]*2+[(story(branch=True),[])]
        self.assertFalse(self.drive(rows,cfg=cfg)[0])
        self.assertEqual(self.drive([(story(),[])]*3,cfg=cfg),([('click','skip')],[]))


@unittest.skipUnless(os.environ.get('OKSP_OPENING_OCR')=='1','optional local OCR and Chinese font')
class LocalOCR(unittest.TestCase):
    def test_rendered_labels_and_project_templates_with_installed_reader(self):
        from PIL import Image,ImageDraw,ImageFont
        font=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts/msyh.ttc'
        if not font.is_file():self.skipTest('requires Microsoft YaHei')
        def rendered(img,lines):
            canvas=Image.fromarray(img)
            paint=ImageDraw.Draw(canvas)
            for pos,text,size in lines:
                paint.text(pos,text,font=ImageFont.truetype(str(font),size),fill=(245,245,245))
            return np.asarray(canvas)
        with tempfile.TemporaryDirectory() as d,contextlib.chdir(d),patch.dict(os.environ,{'LOCALAPPDATA':d}):
            reader=Vision()
            for label,reason in (('破幕','draw'),('是否购买','payment'),('切换账号','account')):
                img=rendered(story(),[((550,300),label,32)])
                self.assertEqual(onboarding.screen_check(reader,img)[0],reason)
            for label,reason in (('10x Draw','draw'),('Claim Rewards','payment'),('Verification Code','account'),
                                 ('Select a Server','account'),('Choose an option','choice'),('TOP-UP','payment')):
                img=rendered(story(),[((460,280),label,27)])
                self.assertEqual(onboarding.screen_check(reader,img)[0],reason,label)
            img=rendered(tracking(),[((60,157),'主线任务',17),((60,185),'调查案发现场(2/3)',16),
                                     ((63,204),'9米',15)])
            q=Quest()
            seen=q.scan(img,reader,CFG,1.,True)
            self.assertEqual(seen.action,'walk')
            self.assertTrue(onboarding.recheck_quest(img,img,reader,CFG,seen,q.scene,1.3,True))
            for goal,distance,button in [('Investigate the scene (2/3)',9,''),('Talk to Alice',3,'Talk'),
                                         ('Examine the desk',3,'Inspect'),('Follow the detective',18,'')]:
                lines=[((60,157),'Main Quest',17),((60,185),goal,16),((63,204),f'{distance} m',15)]
                if button:lines.append(((720,364),button,18))
                img=rendered(tracking(prompt=bool(button)),lines)
                q=Quest()
                seen=q.scan(img,reader,CFG,1.,True)
                self.assertEqual(seen.action,'F' if button else 'walk',goal)
                self.assertTrue(onboarding.safe_quest(seen,q,reader,img,1.))
                self.assertTrue(onboarding.recheck_quest(img,img,reader,CFG,seen,q.scene,1.3,True))
            for lines,action in (
                    ([((560,250),'剧情梗概',23),((380,542),'继续观看',23),((775,542),'跳过剧情',23)],'skip'),
                    ([((490,240),'是否跳过当前剧情',25),((420,438),'取消',27),((780,438),'确定',27)],'confirm'),
                    ([((547,250),'Story Summary',23),((330,542),'Continue Watching',23),((775,542),'Skip Story',23)],'skip'),
                    ([((490,240),'Skip the current story?',25),((420,438),'Cancel',27),((780,438),'Confirm',27)],'confirm')):
                img=rendered(pointer_frame(),lines)
                g=onboarding.OpeningGuide()
                self.assertFalse(g.before(reader,img,1.))
                seen=reader.scan(img,CFG,True)
                self.assertEqual(seen.action,action)
                self.assertFalse(g.review(reader,img,seen,None,1.,pending=True))
            from entry import recognize
            labels=[((1181,169),'Notices',17),((1178,236),'Settings',17),((1180,302),'Log Out',17),
                    ((1190,369),'Repair',17),((1200,654),'Exit',17),((44,670),'Version 1.0.0.36',17)]
            for text,kind in (('','idle'),('CLICK TO START','enter'),('Verification Code','auth'),('Select a Server','server')):
                img=rendered(np.full((720,1280,3),25,np.uint8),labels+[((530,492),text,24)])
                cue=recognize(img,False,reader)
                self.assertEqual(cue.kind,kind,text)
                self.assertEqual(bool(cue.point),kind=='enter')
                if not text:self.assertEqual(cue.stage,'title_hint')
