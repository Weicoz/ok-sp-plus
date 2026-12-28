"""Check leisure counters against the HUD rather than an enumerated capacity."""
from unittest import TestCase
from unittest.mock import Mock

import numpy as np

import affairs


def frame(info_at=(1031,29),icon_at=(1069,26),plus_at=(1151,33)):
    """720p frame carrying the three real HUD markers at the given corners."""
    img=np.zeros((720,1280,3),np.uint8)
    for key,at in (('info',info_at),('leisure',icon_at),('plus',plus_at)):
        t=affairs.T[key]
        x,y=at
        for c in range(3):img[y:y+t.shape[0],x:x+t.shape[1],c]=t
    return img


def reader(text):
    """Only answer inside the window between the markers, as the OCR would."""
    r=Mock()
    def words(img,x,y,right,bottom,threshold=.83,scale=1.):
        return [(text,1110,41)] if text and 1090<=x<=1110 else []
    r.words.side_effect=words
    return r


class LeisureHUD(TestCase):
    def test_current_and_maximum_are_independent_of_setting(self):
        for value,want in [('172/350',172),('23/450',23),('937/1250',937),('600／450',600),('1/0',None)]:
            with self.subTest(value=value):
                self.assertEqual(affairs.balance(reader(value),frame()),want)

    def test_ambiguous_or_conflicting_reads_cannot_fall_back(self):
        r=Mock()
        r.words.side_effect=[[('23/350',1103,41)],[('3/350',1103,41)]]
        self.assertIsNone(affairs.balance(r,frame()))
        r.words.side_effect=None
        r.words.return_value=[('3/350',1103,41),('123/350',1110,42)]
        self.assertIsNone(affairs.balance(r,frame()))
        r=reader('23/350')
        self.assertIsNone(affairs.balance(r,frame(plus_at=(1151,21),icon_at=(1069,35))))
        r.words.assert_not_called()

    def test_two_plus_signs_block_read(self):
        img=frame()
        t=affairs.T['plus']
        img[33:33+t.shape[0],1180:1180+t.shape[1]]=t[:,:,None]
        self.assertIsNone(affairs.balance(reader('2/350'),img))

    def test_reward_add_button_read_as_x_needs_distinct_icons_and_matching_full_numbers(self):
        img=frame((1084,28),(1126,24),(1227,32))
        def read(image=img,*,value='172/350',extra=('X',1235,38),menu=False,reads=None):
            r=Mock()
            r.words.side_effect=[[(value,1187,41),extra]]+[
                [(s,1187,41)] if s else [] for s in (reads or [value]*3)]
            return affairs.balance(r,image,menu)
        self.assertEqual(read(),172)
        self.assertEqual(read(value='405/450'),405)
        self.assertIsNone(read(menu=True))
        self.assertEqual(read(value='401/350'),401)
        self.assertIsNone(read(value='401/350',reads=['401/350','401/350','401/35']))
        for value in ('172/350X','172/350+','172/0','17X/350'):
            with self.subTest(value=value):self.assertIsNone(read(value=value))
        for extra in (('X',1216,39),('X',1235,29),('1',1235,38),('?',1235,38)):
            with self.subTest(extra=extra):self.assertIsNone(read(extra=extra))
        for idx in range(3):
            for wrong in ('','72/350','172/35','0172/350'):
                values=['172/350']*3
                values[idx]=wrong
                with self.subTest(idx=idx,wrong=wrong):self.assertIsNone(read(reads=values))
        for key,x,y,x2 in (('plus',1227,32,1190),('leisure',1126,24,1056)):
            h,w=affairs.T[key].shape
            missing=img.copy()
            missing[y:y+h,x:x+w]=0
            duplicate=img.copy()
            duplicate[y:y+h,x2:x2+w]=affairs.T[key][:,:,None]
            with self.subTest(key=key):
                self.assertIsNone(read(missing))
                self.assertIsNone(read(duplicate))
