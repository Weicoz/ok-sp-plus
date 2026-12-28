"""Offline recovery checks for hotel route and battle state handling."""
import unittest
from unittest.mock import Mock, patch
import cv2
import numpy as np

from hotel import Hotel, timed_battle
from actions import DEFAULTS


class HotelOcclusion(unittest.TestCase):
    def test_slow_crossing_requires_sent_walk_and_matching_fresh_counts(self):
        from vision import Seen
        h=self.hotel
        h.session_seen=True
        h.verified_until=15
        battle=('战斗中',(),'')
        with patch('hotel.timed_battle',return_value='normal'),patch('hotel.read_count') as count:
            count.return_value=(0,12)
            self.observe(16,battle)
            self.assertTrue(h.attack_blocked)
            h.route.pending='cross'
            h.record(Seen('穿过金色门框','walk'),17)
            count.return_value=(0,1)
            self.observe(31,battle)
            self.observe(32,battle)
            self.assertTrue(h.attack_blocked)
            count.return_value=(0,12)
            self.observe(33,battle)
            self.observe(41,battle)
            self.assertTrue(h.attack_blocked)
            self.observe(43,battle)
            self.assertFalse(h.attack_blocked)
            self.assertEqual(h.count,(0,12))
            self.observe(80,battle)
            self.observe(81,battle)
            self.assertTrue(h.attack_blocked)

    def setUp(self):
        self.hotel=Hotel()
        self.img=np.zeros((720,1280,3),np.uint8)
        self.reader=Mock()
        self.reader.words.return_value=[]
        self.cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True)

    def observe(self,now,battle=None):
        return self.hotel.observe(self.img,battle,self.reader,self.cfg,now)

    def test_dim_enemy_icon_needs_strong_room_anchors(self):
        base=dict(clock=.79,enemy=.513,exit=.98,objective=.959,boss_title=.25)
        for changes in ({},{'clock':.75},{'enemy':.47},{'exit':.83},{'objective':.88},{'boss_title':.8}):
            with patch('hotel.score',side_effect=lambda g,k:dict(base,**changes)[k]):
                self.assertEqual(timed_battle(None),'' if changes else 'normal')

    def test_obscured_battle_keeps_progress_and_recovers_same_count(self):
        h=self.hotel
        battle=('战斗中',(),'')
        h.verified_until=5
        with patch('hotel.timed_battle',return_value='normal'),\
                patch('hotel.read_count',return_value=(8,12)) as count:
            self.observe(1.,battle)
            self.observe(1.5,battle)
            self.assertEqual(h.count,(8,12))
            with patch('hotel.room',return_value='doors'),\
                    patch('hotel_route.doorway',return_value=('normal',610,220)):
                for t in (2.,2.3):
                    seen=self.observe(t)
                    self.assertIn('遮挡',seen.label)
                    self.assertFalse(seen.action)
            self.assertEqual((h.kind,h.count),('normal',(8,12)))
            self.assertEqual(h.route.steps,0)
            count.return_value=(9,12)
            first=self.observe(11.,battle)
            self.assertIn('重新核对',first.label)
            self.assertTrue(h.attack_blocked)
            second=self.observe(11.5,battle)
            self.assertFalse(second.action)
            self.assertFalse(h.attack_blocked)
            self.assertEqual(h.count,(9,12))

    def test_capture_gap_rechecks_only_same_unfinished_wave(self):
        h=self.hotel
        battle=('战斗中',(),'')
        h.verified_until=5
        with patch('hotel.timed_battle',return_value='normal'), \
                patch('hotel.read_count',return_value=(22,24)) as read:
            self.observe(1,battle)
            self.observe(1.5,battle)
            h.interrupt()
            for t,count in [(19,(22,24)),(20,(21,24)),(21,(23,24)),(22,(22,23)),
                            (23,(24,24)),(24,(22,24)),(24.05,(22,24)),(31,(22,24))]:
                read.return_value=count
                self.assertFalse(self.observe(t,battle).action)
                self.assertTrue(h.attack_blocked)
            self.assertFalse(self.observe(34,battle).action)
            self.assertFalse(h.attack_blocked)
            self.assertEqual(self.observe(34.3,battle).action,'attack')
            for t in (96,96.5):
                self.observe(t,battle)
                self.assertTrue(h.attack_blocked)

    def test_explicit_result_is_not_blocked_by_battle_grace(self):
        h=self.hotel
        h.verified_until=5
        with patch('hotel.timed_battle',return_value='normal'),\
                patch('hotel.read_count',return_value=(8,12)):
            self.observe(1.,('战斗中',(),''))
            self.observe(1.5,('战斗中',(),''))
        with patch('hotel.room',return_value='result'):
            seen=self.observe(2.)
        self.assertNotIn('遮挡',seen.label)
        self.assertFalse(seen.action)


class PhoneTests(unittest.TestCase):
    def setUp(self):
        from hotel_route import PhoneEvent
        self.event=PhoneEvent()
        self.room='7/12'
        self.rows=[('随机事件',546,256),('地狱厨神',440,567),('哈哈，我会为您准备双份的肉汁，请尽情享用！',558,595)]
        self.choices=[]
        self.reader=Mock()
        self.reader.words.side_effect=lambda img,x,*a:{
            19:[(self.room,56,113)],477:self.rows[:1],330:self.rows,775:self.choices}[x]

    def see(self,now):
        return self.event.observe(object(),None,self.reader,now)

    def test_friend_three_choices_need_exact_line_no_cost_and_separate_read(self):
        self.choices=[('低风险的债券',914,325),('中风险的指数',913,371),('高风险的期货',914,416)]
        self.rows[1:]=self.choices+[('希尔伯特旅馆',454,567),(self.event.FRIEND_LINE,638,595)]
        self.assertFalse(self.see(1.).action)
        self.assertEqual(self.see(1.3).point,(1828,650))
        self.assertTrue(self.event.still_valid(object(),self.reader))
        self.rows.append(('消耗',945,355))
        self.assertFalse(self.event.still_valid(object(),self.reader))
        self.rows.pop()
        self.choices.reverse()
        self.assertFalse(self.event.still_valid(object(),self.reader))
        self.choices.reverse()
        self.event.record(1.5)
        self.assertTrue(self.event.chosen)
        self.assertFalse(self.see(3.).action)

    def test_luggage_requires_exact_choices_prompt_and_speaker(self):
        self.choices=[('华贵行李箱',907,347),('破旧行李箱',907,393)]
        text='一件是镶嵌着家徽浮雕的华贵行李箱，-件是用厚重牛皮包裹的破旧行李箱。请问您丢的是哪一件？'
        self.rows[1:]=self.choices+[('行李寄存处',441,567),(text,619,595)]
        self.assertFalse(self.see(1.).action)
        self.rows[-1]=(text[1:].replace('-','一').replace('？','?'),620,595)
        self.assertEqual(self.see(1.3).point,(1814,694))
        self.rows[-1]=(text+'消耗精力',620,595)
        self.assertFalse(self.event.still_valid(object(),self.reader))
        self.rows[-1]=(text,619,595)
        self.choices.reverse()
        self.assertFalse(self.event.still_valid(object(),self.reader))
        self.choices.reverse()
        self.event.record(1.4)
        self.assertFalse(self.see(3.).action)

    def test_two_stable_lines_only_and_no_choices(self):
        e,rows,see=self.event,self.rows,self.see
        self.assertFalse(see(1).action)
        self.assertEqual(see(1.3).action,'click')
        e.record(1.3)
        self.assertFalse(see(1.6).action)
        self.assertFalse(see(2.5).action)
        rows[2]=('一盘香气扑鼻的烤肉被端上了桌。',657,596)
        rows.append(('选第一项',920,379))
        self.assertFalse(see(3).action)
        self.assertFalse(see(3.4).action)
        rows.pop()
        self.assertFalse(see(4).action)
        self.assertEqual(see(4.4).point,(1282,1338))
        rows.append(('消耗精力',610,675))
        self.assertFalse(see(5).action)
        rows.clear()
        self.assertIsNone(see(6))

    def test_guest_requires_shifted_hud_continue_indicator_and_no_choices(self):
        img=np.zeros((720,1280,3),np.uint8)
        rows={19:[('7/12',50,103)],380:[('迷路的客人',446,567)],
              330:[('迷路的客人',446,567),('喂、喂，你也是从外面来的，是吧？',526,595)]}
        self.reader.words.side_effect=lambda img,x,*args:rows.get(x,[])
        def check(t):return self.event.observe(img,None,self.reader,t)
        self.assertIsNone(check(1))
        img[666:672,637:643]=(108,174,203)
        self.assertFalse(check(2).action)
        self.assertEqual(check(2.4).action,'click')
        self.assertTrue(self.event.still_valid(img,self.reader))
        rows[775]=[('支付',935,397)]
        self.assertFalse(self.event.still_valid(img,self.reader))
        self.assertFalse(check(2.8).action)
        rows[775]=[]
        rows[330]=[('Player',437,567),('是吗？是吧。',457,595)]
        self.assertFalse(check(3.1).action)
        rows[380]=[('Player',438,568)]
        self.assertFalse(check(3.5).action)
        self.assertEqual(check(3.9).action,'click')
        rows[19]=[('7/12',50,111)]
        self.assertIsNone(check(4.3))

    def test_quiz_intro_is_not_a_reward_button(self):
        img=np.zeros((720,1280,3),np.uint8)
        img[666:672,637:643]=(108,174,203)
        rows={19:[('3/12',49,102)],380:[('主持人',433,567)],
              330:[('主持人',433,567),(self.event.QUIZ_INTRO,592,595)]}
        self.reader.words.side_effect=lambda img,x,*args:rows.get(x,[])
        self.assertFalse(self.event.observe(img,None,self.reader,1).action)
        self.assertEqual(self.event.observe(img,None,self.reader,1.5).action,'click')
        rows[775]=[('领取奖励',912,350)]
        self.assertFalse(self.event.still_valid(img,self.reader))
        rows[775]=[('参与竞答',900,347),('反向竞答',900,393)]
        rows[330][:0]=rows[775]
        self.assertFalse(self.event.observe(img,None,self.reader,1.8).action)
        self.assertEqual(self.event.observe(img,None,self.reader,2.2).point,(1800,786))
        rows[330]=rows[330][2:]
        rows[775]=[]
        rows[330][-1]=(self.event.QUIZ_INTRO+'领取奖励',592,595)
        self.assertFalse(self.event.observe(img,None,self.reader,2.6).action)

    def test_lost_guest_checks_both_options_and_only_suggests_staying_once(self):
        img=np.zeros((720,1280,3),np.uint8)
        img[666:672,637:643]=(108,174,203)
        options=[('无能为力',900,347),('建议住下',901,393)]
        rows={19:[('7/12',50,103)],380:[('迷路的客人',446,567)],775:options[:],
              330:options+[('迷路的客人',446,567),(self.event.GUEST_LINE,552,595)]}
        self.reader.words.side_effect=lambda img,x,*args:rows.get(x,[])
        def check(t):return self.event.observe(img,None,self.reader,t)
        self.assertFalse(check(1).action)
        self.assertEqual(check(1.4).point,(1802,786))
        self.assertTrue(self.event.still_valid(img,self.reader))
        rows[775].append(('100',989,392))
        self.assertFalse(self.event.still_valid(img,self.reader))
        rows[775].pop()
        self.event.record(1.5)
        for t in (3,3.4):self.assertFalse(check(t).action)

    def test_obscured_phone_title_requires_shifted_room_hud_and_safe_dialogue(self):
        img=np.zeros((720,1280,3),np.uint8)
        def read(img,x,*args):
            if x==477:return []
            if x==19:return [('3/12',50,hud_y)]
            if x==330:return rows
            return []
        self.reader.words.side_effect=read
        rows=[('件',507,223),('希尔伯特旅馆',453,567),('客房的座机响起，你接起听筒。',619,595)]
        def check(t):return self.event.observe(img,None,self.reader,t)
        with patch('hotel_route.PhoneEvent.phone_crest',return_value=(467,216)):
            hud_y=111
            self.assertIsNone(check(1.0))
            hud_y=103
            self.assertFalse(check(1.4).action)
            self.assertEqual(check(1.8).action,'click')
            self.assertTrue(self.event.still_valid(img,self.reader))
            rows.append(('花费500',930,347))
            self.assertFalse(self.event.still_valid(img,self.reader))
            self.assertFalse(check(2.2).action)

    def test_missed_dialogue_advance_allows_only_one_delayed_retry(self):
        self.assertFalse(self.see(1).action)
        self.assertEqual(self.see(1.3).action,'click')
        self.event.record(1.3)
        for t in (2.5,2.9,3.2):self.assertFalse(self.see(t).action)
        self.assertEqual(self.see(3.6).point,(1282,1338))
        self.event.record(3.6)
        for t in (5,6,6.4,7):self.assertFalse(self.see(t).action)
        self.rows[1:]=[('希尔伯特旅馆',449,567),('一盘香气扑鼻的烤肉被端上了桌。',657,596),
                       ('你，瞬间解开了你脑海中困扰多日的谜团。',539,613)]
        self.assertFalse(self.see(7.4).action)
        self.assertEqual(self.see(7.8).action,'click')

    def test_single_exit_requires_stable_location_and_only_one_click_per_floor(self):
        self.rows.append(('挂断电话',965,411))
        self.choices=[self.rows[-1]]
        self.assertFalse(self.see(1).action)
        self.rows[-1]=self.choices[0]=('挂断电话',975,412)
        self.assertFalse(self.see(1.3).action)
        result=self.see(1.7)
        self.assertEqual((result.action,result.point),('click',(1950,824)))
        self.event.record(1.7)
        for t in (3,3.4,4,5):self.assertFalse(self.see(t).action)
        self.room='8/12'
        self.assertFalse(self.see(5.4).action)
        self.assertEqual(self.see(5.8).action,'click')

    def test_unknown_cost_choice_or_uncertain_exit_stays_manual(self):
        exit_row=('免费离开',930,385)
        self.rows.append(exit_row)
        self.choices=[exit_row]
        t=1
        for extra in [('再考虑一下',914,337),('领取奖励',730,346),('100',1100,385),
                      ('消耗精力',643,611),('结束通话',873,457),('100',650,614)]:
            with self.subTest(extra=extra):
                self.rows.append(extra)
                self.assertFalse(self.see(t).action)
                self.assertFalse(self.see(t+.4).action)
                self.rows.pop()
                t+=1
        for check in ([],[exit_row,('购买',919,333)],[('离开',930,385)],[('免费离开',880,392)]):
            self.choices=check
            self.assertFalse(self.see(t).action)
            self.assertFalse(self.see(t+.4).action)
            t+=1
        self.choices=[exit_row]
        self.assertFalse(self.see(t).action)
        self.assertEqual(self.see(t+.4).point,(1860,770))

    def test_stale_or_missing_dialogue_cannot_authorize_exit(self):
        self.rows.append(('挂断电话',965,411))
        self.choices=[self.rows[-1]]
        self.assertFalse(self.see(1).action)
        self.assertFalse(self.see(3).action)
        self.rows.pop(1)
        self.assertFalse(self.see(3.4).action)
        self.assertFalse(self.see(3.8).action)

    def test_only_recorded_meal_pair_with_full_free_dialogue_once(self):
        self.choices=[('食肉者狂欢',908,347),('减脂沙拉',901,393)]
        self.rows[1:]=self.choices+[('地狱厨神',435,567),
            ('第一种是肉香四溢，能让您的灵魂都颤抖的“食肉者狂欢”套餐！第二种是清爽',652,596),
            ('利落，能让头脑保持清醒的“减脂沙拉”套餐。您的选择是？',594,613)]
        t=1
        for extra in [('支付',1100,347),('100',980,347),('挂断电话',910,440),('领取奖励',750,575)]:
            self.rows.append(extra)
            for now in (t,t+.4):self.assertFalse(self.see(now).action)
            self.rows.pop()
            t+=1
        self.choices.append(('购买',980,345))
        for now in (t,t+.4):self.assertFalse(self.see(now).action)
        self.choices.pop()
        exact=self.rows[-1]
        self.rows[-1]=('利落。您的选择是？',594,613)
        for now in (t+1,t+1.4):self.assertFalse(self.see(now).action)
        self.rows[-1]=exact
        self.assertFalse(self.see(t+2).action)
        step=self.see(t+2.4)
        self.assertEqual((step.action,step.point),('click',(1816,694)))
        self.assertTrue(self.event.still_valid(object(),self.reader))
        self.room='8/12'
        self.assertFalse(self.event.still_valid(object(),self.reader))
        self.room='7/12'
        self.choices.append(('购买',980,345))
        self.assertFalse(self.event.still_valid(object(),self.reader))
        self.choices.pop()
        self.assertTrue(any(call.args[1:5]==(19,87,106,128) for call in self.reader.words.call_args_list))
        self.event.record(t+2.4)
        for now in (t+4,t+4.4):self.assertFalse(self.see(now).action)
        self.rows[1:]=[('地狱厨神',440,567),('哈哈，我会为您准备双份的肉汁，请尽情享用！',558,595)]
        self.assertFalse(self.see(t+5).action)
        self.assertEqual(self.see(t+5.4).point,(1282,1338))


class RoomHandoff(unittest.TestCase):
    def setUp(self):
        self.img=np.zeros((720,1280,3),np.uint8)
        self.h=Hotel()
        self.cfg=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True)
        self.reader=Mock()
        self.words={19:[('7/12',52,111)],32:[('与目标交互后进行随机事件',134,203)],
                    477:[('随机事件',546,256)],100:[('随机事件',1002,252)]}
        self.reader.words.side_effect=lambda img,x,*a:self.words.get(x,[])

    def see(self,now):
        return self.h.observe(self.img,None,self.reader,self.cfg,now)

    def test_event_room_lamp_covers_esc_but_not_hotel_header(self):
        from hotel import room_objective
        scores={'progress':.99,'level':.99,'exit':.58}
        self.words[20]=[('3/12',55,111),('辉煌岁月层级难度Ⅲ',104,171)]
        with patch('hotel.score',side_effect=lambda g,k:scores.get(k,0)):
            g=cv2.cvtColor(self.img,cv2.COLOR_BGR2GRAY)
            self.assertEqual(room_objective(g,self.reader,self.img),'event')
            self.words[20]=self.words[20][:1]
            self.assertFalse(room_objective(g,self.reader,self.img))

    def test_event_marker_and_key_belong_to_distinct_stages(self):
        from hotel_route import T
        crest=cv2.cvtColor(cv2.resize(T['event'],(39,39)),cv2.COLOR_GRAY2BGR)
        with patch('hotel.room',return_value='lobby'):
            for t in (0,.3):self.assertFalse(self.see(t).action)
            self.img[187:226,982:1021]=crest
            self.assertFalse(self.see(.6).action)
            turn=self.see(.9)
            self.assertEqual(turn.action,'turn_right')
            self.h.record(turn,.9)
            self.words[100]=[('随机事件',546,256)]
            self.img[187:226,526:565]=crest
            self.assertFalse(self.see(1.3).action)
            near=self.see(1.6)
            self.assertEqual(near.action,'near')
            self.h.record(near,1.6)
            for text,key in [('购买','F'),('领取奖励','F'),('开启事件','E')]:
                self.words[596]=[(text,734,375),(key,630,375)]
                for t in (self.h.last_frame+.3,self.h.last_frame+.6):self.assertFalse(self.see(t).action)
            self.words[596]=[('开启事件',734,375),('F',630,375)]
            for t in (4,6):
                self.assertFalse(self.see(t).action)
                step=self.see(t+.3)
                self.assertEqual(step.action,'F')
                self.h.record(step,t+.3)
            for t in (8,8.4):self.assertFalse(self.see(t).action)
            self.assertEqual(self.h.chest.spent,0)

    def test_event_overrun_can_only_step_back_twice_and_never_interact_blindly(self):
        from hotel_route import PhoneEvent
        phone=PhoneEvent()
        g=cv2.cvtColor(self.img,cv2.COLOR_BGR2GRAY)
        self.words[100]=[]
        def approach(t):
            return phone.approach(self.img,g,self.reader,t,0.,background=True)
        self.words[596]=[('领取奖励',734,375)]
        for t in (0,.2):self.assertFalse(approach(t).action)
        self.words[596]=[]
        for t in (1.,2.):
            self.assertFalse(approach(t).action)
            self.assertEqual(approach(t+.25).action,'back')
            phone.record_approach(t+.25)
        for t in (3.,3.3):self.assertFalse(approach(t).action)
        self.words[596]=[('开启事件',734,375),('F',630,375)]
        self.assertFalse(approach(4).action)
        self.assertEqual(approach(4.25).action,'F')

    def test_event_npc_crest_at_top_of_screen(self):
        from hotel_route import PhoneEvent,T
        phone=PhoneEvent()
        self.words[100]=[('随机事件',537,76)]
        self.img[2:49,514:561]=cv2.resize(T['event'],(47,47))[:,:,None]
        for t in (1.,1.3):
            s=phone.approach(self.img,cv2.cvtColor(self.img,6),self.reader,t,0.,background=True)
        self.assertEqual(s.action,'near')

    def test_unknown_event_and_disabled_route_never_press(self):
        self.words[596]=[('开启事件',734,375),('F',630,375)]
        with patch('hotel.room',return_value='lobby'):
            self.cfg['hotel_route']=False
            for t in (1.,1.4):self.assertFalse(self.see(t).action)
            self.cfg['hotel_route']=True
            self.words[32]=[('异常事件',134,203)]
            for t in (2.,2.4):self.assertFalse(self.see(t).action)

    def test_faded_hourglass_both_templates_missing_still_checks_prompt(self):
        self.words[32]=[('与目标交互后开启战斗',121,203)]
        with patch('hotel.room',return_value='approach'):
            for t,text in enumerate(('购买','领取奖励','开启事件','开启战斗'),1):
                self.words[596]=[(text,734,375),('F',630,375)]
                self.assertFalse(self.see(t).action)
                self.assertEqual(self.see(t+.3).action,'F' if text=='开启战斗' else '')

    def test_shop_transition_masks_merchant_until_next_floor(self):
        r=self.h.route
        self.cfg['background']=r.background=True
        rng=np.random.default_rng(7)
        self.img[:]=cv2.resize(rng.integers(16,170,(180,320),dtype=np.uint8),(1280,720))[:,:,None]
        r.floor=6
        r.focus_kind='supply'
        r.approaching=True
        with patch('hotel.room',return_value='doors'),patch('hotel.score',return_value=.96), \
                patch('hotel_route.doorway',return_value=('supply',610,180)) as marker:
            self.assertFalse(self.see(1).action)
            self.assertTrue(r.inside_shop)
            self.assertFalse(r.observed_marker)
            self.assertEqual(self.see(1.4).action,'turn_right')
            marker.return_value=('normal',610,180)
            self.assertFalse(self.see(2).action)
            self.assertEqual(self.see(2.4).action,'walk')
            self.words[19]=[('8/12',55,111)]
            self.assertFalse(self.see(3.).action)
            self.assertTrue(r.inside_shop)
            self.words[19]=[('7/12',55,111)]
            marker.return_value=('normal',580,140)
            self.assertFalse(self.see(3.4).action)
            step=self.see(3.8)
            self.assertEqual(step.action,'walk')
            self.h.record(step,3.8)
            self.words[19]=[('8/12',55,111)]
            marker.return_value=('hard',610,180)
            self.img=np.roll(self.img,68,axis=1)
            self.assertFalse(self.see(4.4).action)
            self.assertTrue(r.inside_shop)
            self.img=np.roll(self.img,16,axis=1)
            self.assertEqual(self.see(4.8).action,'walk')
            self.assertEqual(r.confirmed_room,(8,12))
            self.assertFalse(r.inside_shop)

    def test_supply_room_timeout_requires_explicit_door_objective(self):
        self.words.clear()
        self.words[19]=[('9/12',55,111)]
        with patch('hotel.room',return_value='buy'),patch('hotel.score',return_value=.96), \
                patch('hotel.timed_battle',return_value=''),patch('hotel_route.doorway',return_value=None):
            for t in range(13):self.assertNotEqual(self.see(t).action,'menu')
            self.words[33]=[('选择一扇门进入下一房间',125,204)]
            for t in range(13,24):self.assertNotEqual(self.see(t).action,'menu')
            self.assertFalse(self.see(23.5).action)
            self.img[295:359,490:555]=40
            self.assertEqual(self.see(23.8).action,'menu')

    def test_recovery_only_extends_search_for_an_actual_marker(self):
        with patch('hotel.room',return_value='doors'),patch('hotel.score',return_value=.96), \
                patch('hotel_route.doorway',return_value=None) as marker:
            self.h.route.searches=60
            self.h.route.floor=7
            self.see(1)
            self.assertFalse(self.h.recovery.crossing)
            marker.return_value=('normal',610,170)
            self.see(1.4)
            self.assertTrue(self.h.recovery.crossing)


class HotelChestDoor(unittest.TestCase):
    def setUp(self):
        self.hotel=Hotel()
        self.img=np.zeros((720,1280,3),np.uint8)
        self.reader=Mock()
        self.words={19:[('8/12',62,110)],
                    23:[('消耗精力换取奖励',130,223)],
                    0:[('住宿激励',585,200)],594:[]}
        self.reader.words.side_effect=lambda img,x,*a:self.words.get(x,[])
        self.cfg=dict(DEFAULTS,hotel=True,hotel_start=True,
                      hotel_route=True,hotel_claim=True)

    def test_chest_in_lobby_stage_is_not_left_idle_with_door(self):
        h=self.hotel
        with patch('hotel.room',return_value='lobby'):
            self.assertFalse(h.observe(self.img,False,self.reader,self.cfg,0).action)
            seen=h.observe(self.img,False,self.reader,self.cfg,.3)
        self.assertEqual((seen.action,seen.point),('near',(1170,400)))
        self.assertEqual(h.stage,'chest')
        self.assertEqual(h.chest.spent,0)

    def test_lodging_label_vetoes_false_event_door_marker(self):
        from hotel_route import doorway
        img=np.zeros((720,1280,3),np.uint8)
        g=np.zeros((720,1280),np.uint8)
        g[0:22,0:22]=200
        img[0:22,15:37]=(200,100,50)
        img[11:44,11:42]=(200,200,200)
        fake=lambda roi,templates: [('event',np.ones((22,22),np.uint8),.95,0,0)]
        self.reader.words.side_effect=None
        self.reader.words.return_value=[]
        with patch('hotel_route.marker_hits',side_effect=fake):
            self.assertEqual(doorway(img,g,self.reader),('event',26,11))
            self.reader.words.return_value=[('住宿激励',26,25)]
            self.assertIsNone(doorway(img,g,self.reader))


if __name__=='__main__':
    unittest.main()
