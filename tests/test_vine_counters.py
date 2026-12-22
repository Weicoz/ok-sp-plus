"""Red-vine table counter OCR variants seen in late rounds."""
from unittest import TestCase
from unittest.mock import Mock

import numpy as np

from vine_vision import counters


RECTS={
    'score':(1009,89,1253,124),
    'discard':(410,440,536,482),
    'play':(755,440,887,482),
    'step':(1075,39,1181,75),
}


class CounterParsing(TestCase):
    def parse(self,score,discard,play,step,*,enhance=None):
        values={'score':score,'discard':discard,'play':play,'step':step}
        def words(img,x,y,r,b,threshold=.83,scale=1.):
            for key,rect in RECTS.items():
                if (x,y,r,b)==rect:
                    text=values[key]
                    if not text and enhance and key in enhance and threshold==.68:
                        text=enhance[key]
                    return [(text,0,0)] if text else []
            return []
        reader=Mock()
        reader.words.side_effect=words
        return counters(reader,np.zeros((720,1280,3),np.uint8))

    def test_normal_counters(self):
        self.assertEqual(self.parse('我方:92对方:150','弃牌(4)','出牌(3)','回合1/8'),
                         (1,92,150,4,3,8))

    def test_disabled_zero_discard_with_missing_close_survives(self):
        self.assertEqual(self.parse('我方：0对方：1650','弃牌（0','出牌（4','回合5/14'),
                         (5,0,1650,0,4,14))

    def test_winning_score_above_target_is_valid(self):
        self.assertEqual(self.parse('我方：963对方：300','弃牌(3)','出牌(2)','回合3/12'),
                         (3,963,300,3,2,12))

    def test_zero_plays_and_zero_discards_are_parseable(self):
        self.assertEqual(self.parse('我方:5000对方:7000','弃牌（0','出牌（0','回合9/14'),
                         (9,5000,7000,0,0,14))

    def test_grey_button_can_be_read_with_contrast_retry(self):
        self.assertEqual(self.parse('我方:5000对方:7000','弃牌（0','','回合9/14',
                                    enhance={'play':'出牌(4)'}),
                         (9,5000,7000,0,4,14))

    def test_incomplete_or_inconsistent_lines_are_rejected(self):
        for values in (
            ('','弃牌(0)','出牌(4)','回合5/14'),
            ('我方:0对方:1650','弃牌','出牌(4)','回合5/14'),
            ('我方:0对方:0','弃牌(0)','出牌(4)','回合5/14'),
            ('我方:0对方:1650','弃牌(0)','出牌(4)','回合9/8'),
        ):
            with self.subTest(values=values):
                self.assertIsNone(self.parse(*values))
