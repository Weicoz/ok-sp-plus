"""Protected above-cap leisure balance reads shared by coffee and Red Vine."""
import unittest
from unittest.mock import Mock

import affairs
import vine
from affairs import balance, fraction


from tests.test_leisure_hud import frame, reader


class BalanceOverflow(unittest.TestCase):
    def test_full_and_over_cap_on_both_coffee_and_vine_views(self):
        for menu, img in ((True, frame()), (False, frame((1084,28),(1126,24),(1227,32)))):
            for value in (300, 320):
                for read in (affairs.balance, vine.balance):
                    with self.subTest(menu=menu, value=value):
                        self.assertEqual(read(reader_overflow(value), img, menu), value)

    def test_pr37_menu_reward_and_missing_markers_share_the_same_balance(self):
        # The original example from #37 must also work beyond the menu.
        for menu, img in ((True,frame()), (False,frame((1084,28),(1126,24),(1227,32))),
                          (True,None), (False,None)):
            with self.subTest(menu=menu,anchored=img is not None):
                r=reader_overflow(320)
                self.assertEqual(balance(r,img,menu),320)
                self.assertGreaterEqual(r.words.call_count,2)

    def test_ticket_edge_cannot_insert_a_digit_on_the_reward_hud(self):
        img=frame((1084,28),(1126,24),(1227,32))
        r=Mock()
        def read(img,x,y,right,bottom,*args):
            return [('1320/300' if x<1126+affairs.T['leisure'].shape[1]-1 else '320/300',1187,41)]
        r.words.side_effect=read
        self.assertEqual(balance(r,img),320)

    def test_verified_overflow_is_read_as_the_actual_value(self):
        for menu in (True,False):
            for text,want in (('301/300',301),('450/300',450),('1050/300',1050)):
                with self.subTest(menu=menu,text=text):
                    r=Mock()
                    r.words.return_value=[(text,0,0)]
                    self.assertEqual(balance(r,None,menu),want)

    def test_anchored_overflow_keeps_both_readings_and_the_actual_value(self):
        for text,want in (('301/300',301),('450/300',450),('1050/300',1050)):
            with self.subTest(text=text):
                self.assertEqual(balance(reader(text),frame()),want)

    def test_anchored_overflow_rejects_conflicts_missing_and_bad_reads(self):
        r=Mock()
        r.words.side_effect=[[('301/300',1110,41)],[('450/300',1110,41)]]
        self.assertIsNone(balance(r,frame()))
        r=Mock()
        r.words.side_effect=[[('301/300',1110,41)],[],[]]
        self.assertIsNone(balance(r,frame()))
        r=Mock()
        r.words.return_value=[('301/300',1110,41),('301/300',1110,42)]
        self.assertIsNone(balance(r,frame()))
        for bad in ('301/0','0/0','301/3O0','0301/300','050/300','6/9/300'):
            with self.subTest(bad=bad):
                self.assertIsNone(balance(reader(bad),frame()))

    def test_fallback_overflow_requires_two_matching_crops(self):
        for menu in (True,False):
            def clipped(img,x,y,right,bottom,*args):
                return [('1050/300' if right-x>100 else '050/300',0,0)]
            r=Mock()
            r.words.side_effect=clipped
            with self.subTest(menu=menu):
                self.assertIsNone(balance(r,None,menu))
        r=Mock()
        r.words.side_effect=[[('301/300',0,0)],[('304/300',0,0)]]
        self.assertIsNone(balance(r,None))
        r=Mock()
        r.words.side_effect=[[('301/300',0,0)],[]]
        self.assertIsNone(balance(r,None))
        r=Mock()
        r.words.side_effect=[[('301/300',0,0)],[('301/300',0,0)]]
        self.assertEqual(balance(r,None),301)

    def test_narrow_only_overflow_needs_wide_confirmation(self):
        r=Mock()
        r.words.side_effect=[[],[('301/300',0,0)],[('301/300',0,0)]]
        self.assertEqual(balance(r,None),301)
        r=Mock()
        r.words.side_effect=[[],[('301/300',0,0)],[('450/300',0,0)]]
        self.assertIsNone(balance(r,None))
        r=Mock()
        r.words.side_effect=[[],[('301/300',0,0)],[]]
        self.assertIsNone(balance(r,None))

    def test_plus_and_reward_overflow_need_every_confirmation(self):
        r=Mock()
        r.words.side_effect=[[('351/350+',0,0)],[('351/350',0,0)]]
        self.assertEqual(balance(r,None),351)
        r=Mock()
        r.words.side_effect=[[('1050/300+',0,0)],[('050/300',0,0)]]
        self.assertIsNone(balance(r,None))

        img=frame((1084,28),(1126,24),(1227,32))
        def read(value='351/350',extra=('X',1235,38),menu=False,reads=None):
            r=Mock()
            r.words.side_effect=[[(value,1187,41),extra]]+[
                [(s,1187,41)] if s else [] for s in (reads or [value]*3)]
            return balance(r,img,menu)
        self.assertEqual(read(),351)
        for idx in range(3):
            values=['351/350']*3
            values[idx]='351/30' if idx==0 else ''
            with self.subTest(idx=idx,values=values):
                self.assertIsNone(read(reads=values))
        self.assertIsNone(read(value='050/300'))

    def test_zero_cap_typos_and_share_fractions_stay_rejected(self):
        for menu in (True,False):
            for bad in ('301/0','0/0','301/3O0','0301/300','-301/300',
                        '301/','6/9/300','未识别'):
                with self.subTest(menu=menu,bad=bad):
                    r=Mock()
                    r.words.return_value=[(bad,0,0)]
                    self.assertIsNone(balance(r,None,menu))
        for text in ('4/3','1000/1200'):
            with self.subTest(text=text):
                self.assertIsNone(fraction(text))
        self.assertEqual(fraction('3/4'),(3,4))
        self.assertEqual(fraction('4/5'),(4,5))

    def test_red_vine_reuses_the_guarded_balance_and_share_parser(self):
        self.assertIs(vine.balance,affairs.balance)
        self.assertIs(vine.fraction,affairs.fraction)
        self.assertEqual(vine.balance(reader_overflow(301),None,menu=True),301)


def reader_overflow(value):
    r=Mock()
    r.words.return_value=[(f'{value}/300',0,0)]
    return r


if __name__=='__main__':
    unittest.main()
