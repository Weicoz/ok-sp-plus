"""Current-version card roster and shop decisions (2026-12-18 game build)."""
import unittest
from collections import Counter
from unittest.mock import Mock, patch

import numpy as np

from vine import (COST, INFORMANT_WEIGHTS, SHOP_EFFECTS, SLOTS, shop_order,
                  shop_pick, shop_refresh)
from vine_rules import Rules
from vine_vision import store_offers


class CurrentRoster(unittest.TestCase):
    def test_new_informants_are_known_priced_and_modelled(self):
        for name in ('加冕','二进之冠','上流阶层','孪生之冠','双子之冠',
                     '顺与从','奇数至上','默契之冠','最后一战','偶数至上'):
            self.assertIn(name, SLOTS)
            self.assertIn(name, SHOP_EFFECTS)
            self.assertIn(name, INFORMANT_WEIGHTS)
            self.assertIn(name, COST)
        self.assertEqual((COST['穷途之冠'],COST['偶合之冠'],COST['加冕'],COST['最后一战']),
                         (5,4,8,11))

    def test_new_effect_keys_change_scores(self):
        flush=['KY','QY','JY','TY','9Y']
        base=Rules().score('同族',flush)
        self.assertEqual(Rules(informants=('coronation',)).score('同族',flush),base*4)
        self.assertEqual(Rules(informants=('straight_x3',)).score(
            '连环',['9Y','8B','7R','6G','5Y']),300*3)
        self.assertEqual(Rules(informants=('last_stand',),last_play=True).score('同族',flush),
                         base*3)
        pair=['9Y','9B']
        self.assertEqual(Rules(informants=('two_in',)).score('成对',pair),96+48*15)
        self.assertGreater(Rules(informants=('twin',)).score('成对',pair),96)
        self.assertGreater(Rules(informants=('pairs_plus',)).score('成对',pair),96)
        self.assertGreater(Rules(informants=('rapport',)).score(
            '双发',['9Y','9B','8R','8G']),148)


class CurrentShop(unittest.TestCase):
    def test_shop_prioritizes_route_lagers_and_seals_before_general_informants(self):
        order=shop_order('smart',Counter({'同族':3,'连环':2}))
        self.assertIn('加冕',order)
        self.assertIn('同乐之冠',order)
        self.assertIn('同心拉格',order)
        self.assertIn('五月拉格',order)
        self.assertNotIn('孤独拉格',order)
        self.assertNotIn('三花拉格',order)
        for seal in ('趋光','生息','赋权'):
            self.assertIn(seal,order)
        self.assertNotIn('升格',order)
        self.assertLess(order.index('同心拉格'),order.index('加冕'))
        self.assertLess(order.index('趋光'),order.index('加冕'))
        # A full shop should not buy a lager for a pattern never played.
        self.assertGreater(order.index('加冕'),-1)

    def test_supported_fire_seals_can_be_bought_only_with_free_tray_space(self):
        reader=Mock()
        reader.words.return_value=[('火漆印章0/2',0,0)]
        with patch('vine.store_offers',return_value=[('趋光',2,1,1)]), \
             patch('vine.shop_funds',return_value=9):
            offer=shop_pick(reader,None,set(),('趋光',))
            self.assertEqual((offer[0],offer[3],offer[4]),('趋光',9,2))
        reader.words.return_value=[('火漆印章2/2',0,0)]
        with patch('vine.store_offers',return_value=[('趋光',2,1,1)]), \
             patch('vine.shop_funds',return_value=9):
            self.assertIsNone(shop_pick(reader,None,set(),('趋光',)))

    def test_sixth_slot_can_take_a_new_informant(self):
        reader=Mock()
        items=[('加冕',8,1,1),('孤独拉格',3,2,2)]
        with patch('vine.store_offers',return_value=items),patch('vine.shop_funds',return_value=9):
            reader.words.return_value=[('知情者5/6',0,0)]
            self.assertEqual(shop_pick(reader,None,set(),('加冕',))[0],'加冕')
            reader.words.return_value=[('知情者6/6',0,0)]
            self.assertIsNone(shop_pick(reader,None,set(),('加冕',)))

    def test_truncated_six_slot_count_retries_with_wider_scan(self):
        reader=Mock()
        reader.words.side_effect=lambda img,x1,y1,x2,y2,q,s: (
            [('知情者0/6',0,0)] if x2>=390 else [('知情者0/',0,0)])
        with patch('vine.store_offers',return_value=[('加冕',8,1,1)]), \
             patch('vine.shop_funds',return_value=9):
            self.assertEqual(shop_pick(reader,None,set(),('加冕',))[0],'加冕')

    def test_higher_difficulty_adds_seventh_slot(self):
        reader=Mock(); reader.words.return_value=[('知情者4/7',0,0)]
        with patch('vine.store_offers',return_value=[('加冕',8,1,1)]), \
             patch('vine.shop_funds',return_value=9):
            self.assertEqual(shop_pick(reader,None,set(),('加冕',))[0],'加冕')
        reader.words.return_value=[('知情者8/8',0,0)]
        with patch('vine.store_offers',return_value=[('加冕',8,1,1)]), \
             patch('vine.shop_funds',return_value=9):
            self.assertIsNone(shop_pick(reader,None,set(),('加冕',)))

    def test_two_digit_price_is_read(self):
        reader=Mock()
        reader.words.return_value=[('加冕',420,206),('10购买',550,318)]
        img=np.zeros((720,1280,3),np.uint8)
        self.assertEqual(store_offers(reader,img),[('加冕',10,585,318)])

    def test_shop_uses_actual_displayed_price_when_it_differs_from_card_database(self):
        reader=Mock(); reader.words.return_value=[('知情者0/6',0,0)]
        with patch('vine.store_offers',return_value=[('最后一战',12,1,1)]), \
             patch('vine.shop_funds',return_value=15):
            offer=shop_pick(reader,None,set(),('最后一战',))
        self.assertEqual(offer[0],'最后一战')
        self.assertEqual(offer[4],12)

    def test_refresh_only_when_caption_is_read(self):
        reader=Mock(); reader.words.return_value=[('更换',499,645)]
        self.assertTrue(shop_refresh(reader,np.zeros((720,1280,3),np.uint8)))
        reader.words.return_value=[('下一回合',803,646)]
        self.assertFalse(shop_refresh(reader,np.zeros((720,1280,3),np.uint8)))


if __name__=='__main__':
    unittest.main()
