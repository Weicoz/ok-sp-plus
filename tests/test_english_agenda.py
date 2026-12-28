"""English Agenda OCR at 720p. Synthetic controls only, no account or game input."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

import daily_vision as dv
import gauntlet_text as titles
import game_text
import i18n


def hud(*keys):
    img=np.zeros((720,1280,3),np.uint8)
    for key in keys:
        x,y=dv.T['xy_'+key]
        glyph=dv.T[key]
        h,w=glyph.shape
        img[y:y+h,x:x+w]=glyph[:,:,None]
    return img


def agenda():
    return hud('en_agenda','home','en_gauntlets','en_routine','en_method')


class EnglishAgenda(unittest.TestCase):
    def test_explicit_character_naming_requires_manual_input(self):
        for prompt in ('Character Name','Enter a Name','Enter Character Name','Name your character'):
            self.assertEqual(game_text.identity_prompt([(prompt,640,300)]),'auth')
        self.assertEqual(game_text.identity_prompt([('Name',664,303),('Character',544,302)]),'auth')
        self.assertFalse(game_text.identity_prompt([('Character EXP',435,380)]))

    def test_detail_complete_and_split_prices_must_agree(self):
        v=Mock()
        for label in ('Cost:', '消耗：'):
            for other,want in (('30',30),('60',None),('USD30',None),('−30',None),('₩30',None)):
                v.words.side_effect=[[(label+'30',1113,623)],[(label,1094,622),(other,1143,622)]]
                self.assertEqual(dv.detail_cost(v,None),want,(label,other))

    def test_currency_in_either_claim_option_invalidates_the_whole_bill(self):
        v=Mock()
        img=np.zeros((720,1280,3),np.uint8)
        with patch.object(dv,'scene',return_value='claim'),patch.object(dv,'energy',return_value=180), \
             patch.object(dv,'has',return_value=True), \
             patch.object(dv,'locate',side_effect=lambda g,k,box,q:(877,319) if box[1]<350 else None):
            for mark in ('','¥','-','+','USD','€','支付'):
                v.words.return_value=[('消耗：30获取奖励',570,320),
                                      ('消耗：'+mark+'60获取2倍奖励',570,408)]
                self.assertEqual(dv.bill(v,img) is not None,not mark,mark)

    def test_blank_sidebar_is_not_a_loaded_agenda(self):
        for extra in ([],['en_routine']):
            self.assertEqual(dv.scene(hud('en_agenda','home','en_gauntlets',*extra)),'todo')
        self.assertEqual(dv.scene(agenda()),'training')
        self.assertNotEqual(dv.scene(hud('en_property','home')),'estate_city')
        self.assertEqual(dv.scene(hud('en_property','home','estate_icon')),'estate_city')
        self.assertEqual(dv.scene(hud('en_agenda','home','en_roaming','levels')),'roam')

    def test_scope_and_sidebar(self):
        img=agenda()
        v=Mock()
        for text,group in [('Daily Routine','日常筹备'),('Potential Exploration','潜质探索'),
                           ('Implement Overhaul','行装整顿'),('Method Mastery','手法积累'),
                           ('Case Review','重案回顾')]:
            v.words.return_value=[(text,250,284)]
            self.assertEqual(dv.category(v,img,group),(250,284))
            v.words.return_value.append(('Purchase',200,400))
            self.assertIsNone(dv.category(v,img,group))
        self.assertEqual(game_text.label('training','Detective’s Gauntlets'),'历练')
        self.assertEqual(game_text.label('menu','Detective’s Gauntlets'),'Detective’s Gauntlets')
        self.assertEqual(game_text.label('menu','Truthfinder’s Warrant'),'侦探行令')
        self.assertEqual(set(titles.NAMES.values()),set(dv.ALL_NAMES))
        self.assertEqual(len(titles.NAMES),26)

    def test_selector_shows_game_names_and_keeps_internal_ids(self):
        self.addCleanup(i18n.set_language,i18n.get_language())
        i18n.set_language('en_US')
        for group,names in dv.GROUPS.items():
            category=i18n.t(group)
            self.assertNotEqual(category,group)
            self.assertEqual(game_text.label('training',category),group)
            for name in names:
                label=i18n.t(dv.target_label(name)).split(' · ')[-1]
                self.assertEqual(titles.title(label),name,label)
                self.assertEqual(i18n.t(name),label)
        for detail,expected in [('地图未确认英文副本名「实战锻炼」','map title'),
                                ('未确认 Fast Travel 按钮','Fast Travel')]:
            event=i18n.translate_event('历练导航未通过核对 · 实战锻炼 · '+detail)
            self.assertIn('Combat Training',event)
            self.assertIn(expected,event)
            self.assertNotIn('实战锻炼',event)

    def test_go_is_on_same_card_and_unambiguous(self):
        img=agenda()
        v=Mock()
        name=('Combat Training',540,218)
        go=('Go',588,309)
        for rows,want in [([name,go],(588,309)),([name,go,name],None),
                          ([name,go,('Go',590,310)],None),([name,('Go',840,308)],None),
                          ([name,('Go',1094,218)],None),([name,('G0',588,309)],None),
                          ([name,go,('Pay',590,309)],None),([('Combat',540,218),go],None)]:
            v.words.return_value=rows
            self.assertEqual(dv.destination(v,img,'实战锻炼'),want,rows)

    def test_faded_g0_needs_bright_footer_and_exact_second_read(self):
        img=agenda()
        rows=[('CombatTraining',540,218),('G0',588,309)]
        for light,word,want in ((230,'GO',(588,309)),(230,'G0',None),(60,'Go',None)):
            img[300:320,570:605]=light
            v=Mock()
            v.words.side_effect=lambda a,x,*args:rows if x==354 else [(word,588,309)]
            self.assertEqual(dv.destination(v,img,'实战锻炼'),want)

    def test_wide_cards_and_title_wrapping(self):
        img=agenda()
        v=Mock()
        v.words.return_value=[('The Eternal and the',414,212),('Ephemeral',394,227),
                              ('Farewells and Cinders60',638,214),('Go',638,558),('Go',448,559)]
        self.assertEqual(dv.destination(v,img,'永恒与瞬息'),(448,559))
        self.assertEqual(dv.destination(v,img,'告别与焚毁'),(638,558))
        v.words.return_value[1]=('Ephemeral',638,227)
        self.assertIsNone(dv.destination(v,img,'永恒与瞬息'))
        v.words.return_value=[('Outlaw’s',1043,216),('Determination',1058,236),('Go',1092,308)]
        self.assertEqual(dv.destination(v,img,'凶手的执意'),(1092,308))
        self.assertEqual(dv.strip_titles([('Wolf King’s Hunt30',449,214)]),['狼王的狩猎'])
        for s in ('CombatTraining30','Wolf King’s Hunt60','Farewells and Cinders30'):
            self.assertFalse(dv.strip_titles([(s,449,214)]))

    def test_map_matches_full_title_fee_and_fast_travel(self):
        img=hud('en_map_reward','en_map_cost','en_fast_travel')
        img[650:666,1041:1052]=235
        img[650:666,1116:1134]=235
        v=Mock()
        plan=SimpleNamespace(name='实战锻炼',unit=30)
        def read(a,x,*args):
            if x in (915,922):return [(name,1016,43)]
            if x==910:return [(button,1084,659)]
            if x in (973,993):return [(price,1083,614)]
            return []
        v.words.side_effect=read
        good=('Combat Training','Vitality Cost: 30','Fast Travel')
        for name,price,button in (good,('Motive Analysis',*good[1:]),
                                  (good[0],good[1],'Track'),(good[0],good[1],'Fast Travel Now'),
                                  *((good[0],bad,good[2]) for bad in
                                    ('30','Cost: 30','Vitality Cost: 60','Vitality Cost: .30',
                                     'Vitality Cost: -30','Purchase: 30','Vitality Cost: 30/60'))):
            expected=(1084,659) if (name,price,button)==good else None
            self.assertEqual(dv.travel(v,img,plan),expected,(name,price,button))
        name,price,button=good
        self.assertIsNone(dv.travel(v,img//2,plan))

    def test_english_detail_needs_both_rank_and_single_bright_row(self):
        img=hud('en_detail','en_cost')
        v=Mock()
        v.words.return_value=[('The Eternal and the Ephemeral III',1095,82)]
        self.assertIsNone(dv.detail_title(v,img))
        img[212:237,64:231]=242
        self.assertEqual(dv.detail_title(v,img),('永恒与瞬息',3))
        img[266:291,64:231]=242
        self.assertIsNone(dv.detail_title(v,img))
        img[212:237,64:231]=0
        self.assertIsNone(dv.detail_title(v,img))
        self.assertIsNone(titles.detail('Experimentum Glaciei',1))
        self.assertEqual(titles.detail('Experimentum Glaciei IV',4),('凝结实验',4))
        self.assertIsNone(titles.detail('Experimentum Glaciei IV',5))

    def test_weekly_remaining_including_zero_and_detail_fee(self):
        img=hud('en_detail','en_cost')
        v=Mock()
        for suffix,want in [('0/3',0),('2/3',2),('3/3',3),('4/3',None),('1/2',None)]:
            v.words.return_value=[('Weekly Reward Chances Left:',101,79),(suffix,214,79)]
            self.assertEqual(dv.weekly_remaining(v,img),want)
        for amount,want in [('60',60),('30',30),('-60',None),('60.0',None),('$60',None)]:
            v.words.return_value=[('Cost:',1094,622),(amount,1143,623)]
            self.assertEqual(dv.detail_cost(v,img),want)
