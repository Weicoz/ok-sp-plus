"""Synthetic OCR rows and installed HUD anchors, never game inputs."""
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

import daily_vision as dv
import game_text
from entry import classify, Cue, recognize
from tests.test_estate import draw


class EnglishControls(TestCase):
    def test_update_rejects_split_controls_charges_rewards_and_auth_in_either_pass(self):
        img=np.zeros((720,1280,3),np.uint8)
        reader=Mock()
        for rows in ([('Notice',640,261),('Update complete. Please restart the game.',640,355),('Confirm',642,475)],
                     [('提示',640,261),('更新已完成，请重新启动游戏',640,355),('确认',642,475)]):
            self.assertFalse(game_text.update_conflict(rows))
            for left,right in (('Con','firm'),('确','认'),('Cl','aim'),('Re','deem'),('Top','-up'),
                               ('消','費'),('奖','励'),('破','幕'),('使','用体力'),('選','擇'),
                               ('Sign','-in'),('SMS','Code'),('Enter','your name')):
                fragments=[(right,651,589),('Other',444,636),(left,551,590)]
                self.assertTrue(game_text.update_conflict(rows+fragments),(left,right))
                self.assertFalse(classify(rows+fragments).point)
                self.assertFalse(game_text.update_button(rows+fragments))
                for first,second in ((fragments,rows),(rows,rows+fragments)):
                    reader.words.side_effect=[first,second]
                    self.assertFalse(recognize(img,False,reader).point,(left,right))

    def test_restart_prompt_requires_exact_message_button_and_context(self):
        rows=[('Notice',640,261),('Update complete. Please restart the game.',640,355),('Confirm',642,475)]
        self.assertEqual(classify(rows),Cue('confirm',(642,475)))
        for extra in ('Select server','Privacy Policy','Consent Required','Password','Purchase',
                      'Cancel','Login','Choose account','充值','确认购买'):
            self.assertFalse(classify(rows+[(extra,708,308)]).point,extra)
        for other in (rows[1:],rows[:2],[*rows,rows[-1]],rows[:2]+[('Confirm',400,490)],
                      [rows[0],('Update completed. Please purchase the game.',640,355),rows[2]]):
            self.assertFalse(classify(other).point)
        self.assertFalse(classify(rows,launcher=True).point)

    def test_update_checks_the_rest_of_the_frame_for_risks_in_both_languages(self):
        img=np.zeros((720,1280,3),np.uint8)
        reader=Mock()
        for rows in ([('Notice',640,261),('Update complete. Please restart the game.',640,355),('Confirm',642,475)],
                     [('提示',640,261),('更新已完成，请重新启动游戏',640,355),('确认',642,475)]):
            reread=[(s,x+2,y-2) for s,x,y in rows]
            reader.words.side_effect=[rows,reread]
            self.assertEqual(recognize(img,False,reader),Cue('confirm',(642,475)))
            for warning in ('Privacy Policy','Select Server','Pay 50','Use 60','Purchase','Terms of Service',
                            'Confirm','Choose account','取消','确认','花费','用户协议','扣除体力',
                            '付款','领取奖励','续费','付费','订阅','账号','簽到','Claim Reward'):
                reader.words.side_effect=[rows,reread+[(warning,640,580)]]
                self.assertFalse(recognize(img,False,reader).point,warning)
            reader.words.side_effect=[[('Pay 50',640,335)],rows]
            self.assertFalse(recognize(img,False,reader).point)
            # Reject either scan's warnings, including boxes out of reading order.
            for fragments in ([('付',500,323),('其它',310,590),('款',523,323)],
                              [('除',523,315),('扣',500,315)]):
                self.assertFalse(classify(rows + fragments).point)
                reader.words.side_effect=[fragments,rows]
                self.assertFalse(recognize(img,False,reader).point)

    def test_account_server_and_terms_always_take_precedence(self):
        for text,kind in [('Select a Server','server'),('Choose Account','auth'),
                          ('Privacy Policy','review'),('Terms of Service','review')]:
            rows=[(text,612,391),('Start Game',1101,582)]
            self.assertEqual(classify(rows,launcher=True),Cue(kind))
            self.assertFalse(classify(rows).point)
        self.assertFalse(classify([('Confirm',642,475)]).point)
        self.assertFalse(classify([('CLICK TO START',640,509)]).point)

    def test_menu_uses_only_the_expected_label_on_a_bright_known_page(self):
        image=draw('menu_f2')
        reader=Mock()
        with patch.object(dv,'scene',return_value='menu'):
            for label in ('Agenda','To-Do List'):
                reader.words.return_value=[(label,373,321)]
                self.assertEqual(dv.menu_point(image,'f2',reader),(373,321))
            reader.words.return_value=[('Agenda',373,321),('Purchase',390,334)]
            self.assertIsNone(dv.menu_point(image,'f2',reader))
            reader.words.return_value=[('Agenda',373,321)]
            self.assertIsNone(dv.menu_point(np.zeros_like(image),'f2',reader))
        with patch.object(dv,'scene',return_value='world'):
            self.assertIsNone(dv.menu_point(image,'f2',reader))

    def test_training_does_not_translate_dungeon_names_or_costs(self):
        reader=Mock()
        with patch.object(dv,'scene',return_value='training'):
            reader.words.return_value=[('Daily Prep',230,325)]
            self.assertEqual(dv.category(reader,None,'日常筹备'),(230,325))
            reader.words.return_value=[('Daily Prep',230,325),('Daily Prep',229,442)]
            self.assertIsNone(dv.category(reader,None,'日常筹备'))
            reader.words.return_value=[('实战锻炼',561,208),('Go To',574,298)]
            self.assertEqual(dv.destination(reader,None,'实战锻炼'),(574,298))
            reader.words.return_value=[('Unknown Dungeon',561,208),('Go To',574,298)]
            self.assertIsNone(dv.destination(reader,None,'实战锻炼'))
        reader.words.return_value=[('Cost 30',1087,614)]
        self.assertIsNone(dv.map_cost(reader,None))
        reader.words.return_value=[('Training',456,159)]
        with patch.object(dv,'scene',return_value='todo'),patch.object(dv,'gray'),patch.object(dv,'has',return_value=False):
            self.assertEqual(dv.training_tab(reader,None),(456,159))
            for wide,expected in [('Training',(458,162)),('Train',None),('Daily Training',None),('历练',None)]:
                reader.words.side_effect=[[('rainin',458,160)],[(wide,458,162)]]
                self.assertEqual(dv.training_tab(reader,None),expected)
            reader.words.side_effect=[[('Pay 10',458,160)],[('Training',458,162)]]
            self.assertIsNone(dv.training_tab(reader,None))
        with patch.object(dv,'scene',return_value='world'):
            self.assertIsNone(dv.training_tab(reader,None))

    def test_english_estate_counter_needs_assistance_row_and_no_cost(self):
        img=draw('estate_title','estate_tab','home','estate_offer')
        img[87:111,44:72]=200
        reader=Mock()
        for cap,expected in [('Assist Limit: 0/1',('offer',1131,214)),('Assist Limit: 1/1',None),
                             ('Assist Limit: 0/10',None),('0/1',None)]:
            reader.words.side_effect=[[],[('Assist',1131,213)],[(cap,1179,100)]]
            self.assertEqual(dv.estate_action(img,reader),expected)
        self.assertIsNone(dv.estate_choice([('Assist',1131,213)]))
        self.assertIsNone(dv.estate_choice([('Claim',1131,213),('Spend 30',954,623)]))
        self.assertEqual(dv.estate_choice([('Claim',1131,213)])[0],'collect')

    def test_pass_receipt_rejects_purchases_and_choices(self):
        reader=Mock()
        for extra in ('Choose one','Select Reward','Unlock','Exchange','Cost 50','Purchase','Cancel','确认','Pay 10'):
            reader.words.side_effect=[[('Items Obtained',640,150)],[(extra,612,417)],[('Confirm',750,650)]]
            self.assertFalse(dv.pass_reward_dialog(None,reader),extra)
        reader.words.side_effect=[[('Items Obtained',640,150)],[],[('Other',502,650),('Confirm',750,650)]]
        self.assertEqual(dv.pass_reward_dialog(None,reader),())
        reader.words.side_effect=[[('Items Obtained - Special',640,150)]]
        self.assertEqual(dv.pass_reward_dialog(None,reader),())
        reader.words.side_effect=[[('Items Obtained',640,150)],[],[('Confirm',750,650)]]
        self.assertEqual(dv.pass_reward_dialog(None,reader),(750,650))
        reader.words.side_effect=[[],[('Weekly EXP Limit: 550/550',1024,174)]]
        self.assertTrue(dv.pass_weekly_cap(None,reader))
        reader.words.side_effect=[[],[('Weekly EXP Limit: 500/550',1024,174)]]
        self.assertFalse(dv.pass_weekly_cap(None,reader))

    def test_claim_all_requires_pass_tab_red_dot_and_matching_box(self):
        img=draw('pass_all')
        reader=Mock()
        reader.words.return_value=[('Claim All',936,659)]
        with patch.object(dv,'scene',return_value='pass_track'),patch.object(dv,'locate',return_value=None), \
             patch.object(dv,'red',return_value=True) as dot:
            self.assertEqual(dv.pass_reward(img,'pass_track',reader),(936,659))
            self.assertIsNone(dv.pass_reward(img,'pass_tasks',reader))
            reader.words.return_value=[('Claim All',1087,659)]
            self.assertIsNone(dv.pass_reward(img,'pass_track',reader))
            reader.words.return_value=[('Claim All',936,659),('Unlock',1132,659)]
            self.assertIsNone(dv.pass_reward(img,'pass_track',reader))
            dot.return_value=False
            self.assertEqual(dv.pass_reward(img,'pass_track',reader),())
