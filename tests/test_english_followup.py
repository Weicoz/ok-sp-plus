"""Known English OCR follow-ups. Synthetic rows only; no game input or capture."""
from unittest import TestCase
from unittest.mock import Mock

import numpy as np

import entry
import game_text


LAUNCH=[('Start Game',1100,575)]
TITLE=[('Notices',1221,181),('Settings',1218,248),('Log Out',1228,314),
       ('Repair',1230,380),('Exit',1236,664),('Version 1.0.0.36',109,682)]
COSTS=('Use your Energy','Use Ticket','Use Stamina','Use Energy','Use 60',
       'Consumption','Checkout','Charge','Billing','Redeem','Unlock',
       'USD 10','30 EUR','20元','Energy − 30','Energy - 30','体力 -10',
       'Delete','Exit Game','Top-up','Purchase','Confirm Order','Spend 20')
SPEND_TEXT=tuple(x for x in COSTS if x not in ('Energy - 30','体力 -10','Exit Game'))
POSITIVE=('Stamina x30','Energy +10','Crystals ×50','Energy','30',
          '体力 ×30','精力 +10','门票 ×2','金币 ×10','Claim','Claim All','Reward')


class EnglishFollowup(TestCase):
    def test_known_english_costs_still_veto_launcher_start(self):
        img=np.zeros((720,1280,3),np.uint8)
        for label in COSTS:
            with self.subTest(label=label):
                self.assertFalse(entry.classify(LAUNCH+[(label,220,540)],True).point)
                reader=Mock()
                reader.words.return_value=list(LAUNCH+[(label,220,540)])
                self.assertFalse(entry.recognize(img,True,reader).point)

    def test_known_costs_match_risk_and_spending_but_positive_items_do_not(self):
        for label in COSTS:
            with self.subTest(label=label):
                self.assertTrue(game_text.risk([(label,640,400)]))
        for label in SPEND_TEXT:
            with self.subTest(label=label):
                rows=[(label,640,400)]
                self.assertTrue(game_text.SPENDING.search(game_text.warning_text(rows)))
        for label in POSITIVE:
            with self.subTest(label=label):
                rows=[(label,640,400)]
                self.assertFalse(game_text.risk(rows))
                self.assertFalse(game_text.SPENDING.search(game_text.warning_text(rows)))

    def test_reordered_or_split_cost_boxes_remain_negative(self):
        for left,right in (('Use your','Energy'),('Use','Ticket'),('USD','10'),
                           ('30','EUR'),('Energy −','30'),('Top','-up'),
                           ('Con','sumption'),('Delete','Character')):
            with self.subTest(left=left,right=right):
                rows=[(right,606,354),('Other',642,580),(left,547,355)]
                self.assertTrue(game_text.risk(rows))
                self.assertFalse(entry.classify(LAUNCH+rows,True).point)

    def test_english_title_labels_and_opening_samples_are_not_charges(self):
        self.assertFalse(game_text.risk(TITLE))
        self.assertEqual(game_text.identity_prompt(TITLE),'')
        self.assertEqual(game_text.opening_goal('Main Quest','Investigate the scene (2/3)'),'inspect')
        self.assertEqual(game_text.opening_goal('Main Story','Head to the station'),'walk')
        self.assertEqual(game_text.opening_goal('Main Mission','Speak with Alice'),'talk')
        self.assertTrue(game_text.skip_question('Skip the current story?'))
        self.assertEqual(game_text.identity_prompt([('Choose a Server',640,300)]),'server')
        self.assertEqual(game_text.identity_prompt([('E-mail',640,300)]),'auth')
