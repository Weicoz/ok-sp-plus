"""Offline catalog identity, inventory confirmation, card ranking and profile tests."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch

import cv2
import numpy as np
from PySide6.QtWidgets import QApplication

from combat_profiles import CombatProfiles,crop_portrait
from daily_vision import ALL_NAMES,Plan
from hotel_route import Route
from silver_match import (BY_ITEM,DATA,ITEMS,ROLES,TARGETS,_heads,card_choice,
                          portrait_hint,read_inventory,HotelBuild,read_offers)
from training_goals import TrainingGoals,TrainingGoal


class Catalog(unittest.TestCase):
    def test_material_families_and_character_requirements(self):
        self.assertEqual((len(ITEMS),len(TARGETS)),(63,18))
        self.assertEqual(len(ITEMS),sum(map(len,TARGETS.values())))
        self.assertTrue(set(TARGETS)<=set(ALL_NAMES))
        self.assertEqual(BY_ITEM['11300001'],'告别与焚毁')
        self.assertEqual(ITEMS['11300002'],'瓶中小人胚胎')
        self.assertEqual(set(ROLES['1501']['targets']),{'告别与焚毁','燃烧实验','凶手的执意'})
        for role in ROLES.values():
            self.assertEqual(len(role['targets']),3)
            self.assertTrue(set(role['targets'])<=set(TARGETS))
        with self.assertRaises(ValueError):
            TrainingGoal('重案回顾','永恒与瞬息',item='11300001')

    def test_stock_requires_bag_named_item_and_agreement(self):
        header=[('背包',86,34)]
        item=[('不灭的淬火链剑',1001,111),('×28',966,205)]
        v=Mock()
        v.words.side_effect=[header,item,item]
        self.assertEqual(read_inventory(v,None),('11300001',28))
        for other in ([item[0],('×23',950,202)],item+item,[('葡萄干',980,111),item[1]],
                      [item[0],('28',950,202)],[item[0],('×0',950,202)]):
            v.words.side_effect=[header,item,other]
            self.assertIsNone(read_inventory(v,None))
        v.words.side_effect=[[('商店',80,36)]]
        self.assertIsNone(read_inventory(v,None))

    def test_split_book_needs_same_tier_at_both_scales(self):
        reader=Mock()
        header=[('背包',85,31)]
        rows=[('精通篇',1061,108),('《万物研究》',992,108),('x62',957,207)]
        reader.words.side_effect=[header,rows,[('万物研究》精通篇',1020,108),rows[-1]]]
        self.assertEqual(read_inventory(reader,None),('11201004',62))
        for other in [('进阶篇',1061,108),('精通篇',1061,125)]:
            reader.words.side_effect=[header,rows,[other,*rows[1:]]]
            self.assertIsNone(read_inventory(reader,None))

    def test_verified_cards_pick_left_or_right_and_keep_custom_shortcut(self):
        titles=[('地窖陈酿',344,284),('延音踏板',643,285),('开幕鸣铳',942,285)]
        v=Mock()
        for bg in (False,True):
            for right in (False,True):
                v.words.return_value=titles if not right else [(titles[2-i][0],x,y) for i,(_,x,y) in enumerate(titles)]
                r=Route()
                r.background=bg
                with patch('hotel_route.card_row',return_value=True),patch('hotel_route.lit',return_value=False):
                    self.assertFalse(r.observe(None,None,'gift',1,v).action)
                    seen=r.observe(None,None,'gift',2,v)
                self.assertEqual(seen.action,'hotel_card')
                self.assertEqual(seen.point,(1876 if right else 684,444))
                self.assertIn('地窖陈酿',seen.label)
        with patch.dict('actions.VIRTUAL',hotel_card=ord('G')),patch('hotel_route.card_row',return_value=True),patch('hotel_route.lit',return_value=False):
            r=Route()
            r.background=True
            for t in (1,2):seen=r.observe(None,None,'gift',t,v)
            self.assertEqual(seen.point,(1280,444))
        for incomplete in (titles[:2],titles+titles,[*titles[:2],('未知',942,284)]):
            v.words.return_value=incomplete
            self.assertIsNone(card_choice('gift',v,None))
        self.assertIsNone(card_choice('shop',v,None))

    def test_exclusive_gift_requires_owner(self):
        v=Mock()
        v.words.return_value=[('火海流淌',344,285),('火中锻剑',643,285),('独舞之人',941,285)]
        b=HotelBuild()
        b.team=('1501',None,'1507',None)
        self.assertEqual(card_choice('gift',v,None,b),(342,'火海流淌'))
        b.team=('1507',None,None,None)
        self.assertIsNone(card_choice('gift',v,None,b))
        for bad in ('占位配置','猎鹿时节'):
            v.words.return_value[0]=(bad,344,285)
            self.assertIsNone(card_choice('gift',v,None,b))

    def test_gift_retry_must_agree_with_other_columns(self):
        rows=[('开幕鸣镜',344,285),('安神的草药',643,285),('奇袭的回声',942,285)]
        fixed=[('开幕鸣铳',344,284),*rows[1:]]
        v=Mock()
        v.words.side_effect=[rows,fixed]
        self.assertEqual(card_choice('gift',v,None),(342,'开幕鸣铳'))
        v.words.side_effect=[rows,[fixed[0],('地窖陈酿',643,285),fixed[-1]]]
        self.assertIsNone(card_choice('gift',v,None))

    def test_ambiguous_gem_does_not_reuse_gift_or_other_gem_id(self):
        self.assertEqual((len(DATA['gift']),len(DATA['cards'])),(185,269))
        reader=Mock()
        reader.words.return_value=[('紫金砂',332,266),('发烟硫',640,266),('翠玉铜',948,266)]
        self.assertIsNone(card_choice('cards',reader,None))

    def test_skin_features_are_complete_and_do_not_guess_from_blank(self):
        self.assertEqual(set(_heads()),{sid for role in ROLES.values() for sid in role['skins']})
        self.assertEqual(len(_heads()),23)
        self.assertIsNone(portrait_hint(np.zeros((43,42,3),np.uint8)))
        for sid in ROLES['1501']['skins']:
            crop=np.zeros((43,42,3),np.uint8)
            crop[6:36,6:36]=cv2.resize(_heads()[sid],(30,30),interpolation=cv2.INTER_NEAREST)
            self.assertEqual(portrait_hint(crop),('1501',sid))
        frame=np.zeros((720,1280,3),np.uint8)
        cv2.circle(frame,(196,589),25,(200,240,250),4)
        frame[589,196]=255
        self.assertEqual(int(crop_portrait(frame)[21,21,0]),255)


class HotelCards(unittest.TestCase):
    def test_mixed_glyph_in_difficulty_three_still_requires_matching_badges(self):
        self.levels=[('Lv1',x,281) for x in (332,640,948)]
        self.titles=[('发烟硫',332,304),('紫金砂',640,304),('煙黄晶',948,305)]
        self.tags=[('高频',284,444),('直伤',381,444),('协战',592,443),
                   ('直伤',690,443),('低频',901,444),('真伤',999,443)]
        offers=read_offers('cards',self.v,None)
        self.assertEqual([o.cid for o in offers],['10001','10034','10017'])
        self.tags[-1]=('直伤',999,443)
        self.assertIsNone(read_offers('cards',self.v,None))

    def setUp(self):
        self.build=HotelBuild()
        self.v=Mock()
        self.levels=[('Lv1>Lv2',331,281),('Lv1>Lv2',640,281),('Lv2>Lv3',949,281)]
        self.titles=[('沸腾矾',331,305),('透绿柱',640,304),('斜长晶',949,305)]
        self.tags=[('高频',901,443),('直伤',999,443),('低频',283,473),
                   ('直伤',381,473),('持续',592,473),('直伤',690,474)]
        self.gifts=[('落日海滩',344,284),('深夜舞厅',643,285),('午后秘话',942,285)]
        self.v.words.side_effect=lambda img,x,y,*args:{
            264:self.levels+self.titles,420:self.tags,265:self.gifts}[y]

    def test_actual_party_and_levels_change_pick_on_same_page(self):
        self.assertEqual([card.cid for card in read_offers('cards',self.v,None)],
                         ['10009','10027','10002'])
        for main,expected in (('1501',332),('1001',640),('1007',948),(None,948)):
            b=HotelBuild()
            if main:b.team=(main,)
            self.assertEqual(card_choice('cards',self.v,None,b)[0],expected)
        self.levels[0]=('Lv2>Lv3',331,281)
        self.levels[2]=('Lv1>Lv2',949,281)
        self.assertEqual(card_choice('cards',self.v,None)[0],332)
        self.levels[0]=('Lv1>Lv2',331,281)
        self.build.team=('1507',None,'1501',None)
        self.assertEqual(card_choice('cards',self.v,None,self.build)[0],332)

    def test_takeover_uses_current_not_offered_level_after_two_reads(self):
        b=self.build
        self.assertIsNone(card_choice('gift',self.v,None,b))
        card_choice('cards',self.v,None,b)
        self.assertFalse(b.buffs)
        card_choice('cards',self.v,None,b)
        self.assertEqual(b.buffs[('cards','10002')],2)
        self.assertEqual(card_choice('gift',self.v,None,b),(938,'午后秘话'))
        self.assertFalse(HotelBuild().buffs)

    def test_missing_or_disagreeing_badge_and_partial_level_fall_back(self):
        for collection,index,changed in ((self.tags,0,('低频',901,443)),
                                         (self.tags,1,('直伤',999,473)),
                                         (self.tags,1,('直伤',901,443)),
                                         (self.levels,0,('Lv1>Lv3',331,281)),
                                         (self.levels,0,('Lv1>Lv2',640,281)),
                                         (self.titles,2,('未知',949,305))):
            original=collection[index]
            collection[index]=changed
            self.assertIsNone(card_choice('cards',self.v,None))
            collection[index]=original
        self.tags.pop()
        self.assertIsNone(card_choice('cards',self.v,None))

    def test_two_matching_hud_samples_exclude_unknown_and_duplicate_faces(self):
        b=self.build
        frame=np.zeros((720,1280,3),np.uint8)
        main=('1501','101501000')
        partner=('1507','101507000')
        with patch('silver_match.portrait_hint',side_effect=[main,None,partner,None]*2+
                   [main,None,main,None]+[partner,None,None,None]*2):
            b.observe_party(frame,0)
            self.assertFalse(b.team)
            b.observe_party(frame,.3)
            self.assertEqual(b.team,('1501',None,'1507',None))
            b.observe_party(frame,6)
            b.observe_party(frame,6.3)
            self.assertFalse(b.team)
            b.observe_party(frame,6.6)
            self.assertEqual(b.team,('1507',None,None,None))

    def test_buff_requires_confirmed_pick_and_page_change(self):
        self.gifts=[('地窖陈酿',344,284),('延音踏板',643,285),('开幕鸣铳',942,285)]
        for interrupt in (False,True):
            r=Route()
            r.background=True
            with patch('hotel_route.card_row',return_value=True),patch('hotel_route.lit',return_value=False) as lit:
                for t in (1.,1.3):step=r.observe(None,None,'gift',t,self.v)
                self.assertEqual(step.point,(684,444))
                r.record(step.action,t)
                self.assertFalse(r.build.buffs)
                lit.return_value=True
                for t in (2.,2.3):step=r.observe(None,None,'gift',t,self.v)
                self.assertEqual(step.action,'F')
                r.record(step.action,t)
                self.assertFalse(r.build.buffs)
                if interrupt:r.interrupt()
                r.observe(None,None,'gift',2.5,self.v)
                self.assertFalse(r.build.buffs)
                r.observe(None,None,'cards',2.7,self.v)
                self.assertEqual(r.build.buffs,{} if interrupt else {('gift','11102'):1})

    def test_refresh_in_same_column_restarts_verification(self):
        r=Route()
        self.gifts=[('地窖陈酿',344,284),('延音踏板',643,285),('开幕鸣铳',942,285)]
        with patch('hotel_route.card_row',return_value=True),patch('hotel_route.lit',return_value=False):
            self.assertFalse(r.observe(None,None,'gift',0,self.v).action)
            self.gifts[0]=('矩阵乘法·Ⅰ',344,284)
            self.assertFalse(r.observe(None,None,'gift',.3,self.v).action)
            self.assertEqual(r.observe(None,None,'gift',.6,self.v).point,(684,444))

    def test_unknown_frame_drops_unconfirmed_pick_and_custom_binding_skips_ranking(self):
        b=self.build
        b.picked=read_offers('cards',self.v,None)[0]
        b.observe_page('')
        self.assertIsNone(b.picked)
        with patch.dict('actions.VIRTUAL',hotel_card=ord('G')),patch('hotel_route.card_row',return_value=True),\
                patch('hotel_route.match',return_value=False),patch('hotel_route.lit',return_value=False):
            route=Route(b)
            route.background=True
            self.v.words.reset_mock()
            for t in (1,1.3):step=route.observe(None,None,'cards',t,self.v)
            self.assertEqual((step.action,step.point),('hotel_card',(1280,444)))
            self.v.words.assert_not_called()


class CatalogUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def test_builtin_frames_and_specific_skin_rule_override(self):
        p=CombatProfiles(None,self.root)
        p.import_rules({'厄什栗':'guard','厄什栗 · 魔法一夜':'dodge'},save=True)
        frame=np.zeros((720,1280,3),np.uint8)
        for role,info in ROLES.items():
            for skin,title in info['skins'].items():
                with self.subTest(role=role,skin=skin):
                    frame[519:549,115:145]=cv2.resize(_heads()[skin],(30,30),interpolation=cv2.INTER_NEAREST)
                    self.assertEqual(portrait_hint(crop_portrait(frame),runtime=True),(role,skin))
                    p.enabled=False
                    self.assertEqual(p.filter(frame,True,True),(True,True))
                    p.enabled=True
                    expected=(True,True) if role!='1501' else (title!='魔法一夜',title=='魔法一夜')
                    self.assertEqual(p.filter(frame,True,True),expected)
                    self.assertEqual(p.filter(frame,False,True),(False,expected[1]))
        frame[519:549,115:145]=cv2.resize(_heads()['101501001'],(30,30),interpolation=cv2.INTER_NEAREST)
        with patch('silver_match._heads',side_effect=OSError):
            self.assertEqual(p.filter(frame,True,True),(True,True))
        p.save_template('自定义','guard',frame)
        self.assertEqual(p.filter(frame,True,True),(True,False))
        p.save_template('第二个','none',frame)
        self.assertEqual(p.filter(frame,True,True),(True,True))

    def test_share_named_rules_only_and_refresh_without_enabling(self):
        p=CombatProfiles(None,self.root)
        p.page
        p.save_template('我的模板','none',np.zeros((43,42,3),np.uint8))
        p.builtin.setCurrentIndex(p.builtin.findData('厄什栗'))
        p.policy.setCurrentIndex(p.policy.findData('guard'))
        p.save_rule.click()
        original={'厄什栗':'guard'}
        self.assertEqual(p.export_rules(),original)
        new={'厄什栗':'dodge'}
        self.assertEqual(p.import_rules(new),new)
        for bad in ([],{'image':'guard'},{'厄什栗':[]},{'厄什栗':'attack'}):
            with self.assertRaises(ValueError):p.import_rules(bad,save=True)
        with patch('combat_profiles.atomic_write_text',side_effect=OSError):
            with self.assertRaises(ValueError):p.import_rules(new,save=True)
        self.assertEqual(p.export_rules(),original)
        p.import_rules(new,save=True)
        self.assertEqual(p.policy.currentData(),'dodge')
        saved=CombatProfiles(None,self.root)
        self.assertEqual(saved.export_rules(),new)
        self.assertEqual(saved.profiles[0].name,'我的模板')
        self.assertFalse(saved.enabled)

    def test_role_sort_skip_completed_review_and_persistence(self):
        goals=TrainingGoals(None,self.root)
        goals.page
        goals.enabled=True
        goals.role_combo.setCurrentIndex(list(ROLES).index('1501')+1)
        goals.add_role.click()
        goals.add_role.click()
        self.assertEqual(len(goals.goals),3)
        self.assertTrue(all(not g.target for g in goals.goals))
        goals.add_goal('永恒与瞬息',target=99,remaining=2)
        goals.update_goal(0,target=1,remaining=2)
        goals.update_goal(1,target=6,remaining=2,item='11720001')
        self.assertEqual(goals.apply(Plan(budget=60)).name,'燃烧实验')
        goals.finish(30)
        goals.preview_inventory(('11720001',6))
        self.assertEqual(goals.goals[1].actual,0)
        goals.use_count.click()
        self.assertEqual(goals.goals[1].actual,6)
        self.assertEqual(goals.apply(Plan(budget=60)).budget,0)
        goals.confirm_inventory()
        saved=TrainingGoals(None,self.root)
        self.assertEqual(saved.role,'1501')
        self.assertEqual(saved.apply(Plan(budget=60)).name,'告别与焚毁')

    def test_different_tiers_never_share_quantity(self):
        g=TrainingGoals(None,self.root)
        g.page
        g.add_goal('燃烧实验',item='11720001',actual=3,target=8)
        g.preview_inventory(('11730001',17))
        g.use_count.click()
        self.assertEqual([(i.actual,i.target) for i in g.goals],[(3,8),(17,0)])
        g.update_goal(0,item='11740001')
        self.assertEqual((g.goals[0].actual,g.goals[0].target),(0,0))

    def test_profile_suggestion_does_not_change_combat_or_replace_typed_name(self):
        p=CombatProfiles(None,self.root)
        p.page
        img=np.zeros((720,1280,3),np.uint8)
        with patch('combat_profiles.portrait_hint',return_value=('1501','101501001')):
            p.preview(img)
            self.assertIn('魔法一夜',p.name_edit.text())
            p.name_edit.setText('自定义')
            p.preview(img)
        self.assertEqual(p.name_edit.text(),'自定义')
        self.assertFalse(p.profiles)
        self.assertEqual(p.filter(img,True,True),(True,True))
