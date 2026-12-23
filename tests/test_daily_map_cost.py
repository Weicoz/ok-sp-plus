"""Offline OCR cases for the training map sidebar (#23)."""
from unittest import TestCase
from unittest.mock import Mock, patch

import daily_vision as dv


class MapFeeFragments(TestCase):
    label=[('消耗精力：',1055,614)]
    split=[('0',1133,615),('3',1123,614)]

    def read(self,wide,crop):
        reader=Mock()
        reader.words.side_effect=[wide,[],crop]
        return dv.map_cost(reader,None)

    def test_only_adjacent_digits_in_the_amount_crop_form_a_fee(self):
        self.assertEqual(self.read(self.label,self.split),30)
        self.assertEqual(self.read(self.label,[('6',1123,614),('0',1133,615)]),60)
        for crop in ([],[('3',1123,614)],[('3',1115,614),('0',1144,614)],
                     [('3',1123,609),('0',1133,619)],self.split*2):
            with self.subTest(crop=crop):
                self.assertIsNone(self.read(self.label,crop))

    def test_wide_fragments_need_confirmation_and_never_override_conflict(self):
        wide=self.label+[('3',1090,614),('0',1133,615)]
        self.assertIsNone(self.read(wide,[]))
        self.assertIsNone(self.read(wide,[('60',1128,614)]))
        self.assertEqual(self.read(self.label+self.split,self.split),30)

    def test_wrong_fee_blocks_travel_even_with_a_visible_button(self):
        reader=Mock()
        reader.words.side_effect=[[('实战锻炼',976,41)],self.label,[],
                                  [('6',1123,614),('0',1133,615)]]
        evidence={}
        with patch.object(dv,'scene',return_value='map'),patch.object(dv,'has',return_value=True):
            self.assertIsNone(dv.travel(reader,None,dv.Plan(budget=210),evidence))
        self.assertIn('60 点',evidence['wait'])
        self.assertIn('金额 6@1123,614 0@1133,615',evidence['cost_ocr'])
