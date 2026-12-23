"""Scale-tolerant F keycap matching for daily reward/gate prompts.

Newer game HUDs show a larger gold F keycap (and matching prompt text) than
the original 18 px daily templates.  Matching only the native template made
``daily_vision.prompt('take')`` miss the reward prompt and the training route
kept walking.  The prompt/keycap matchers now try the observed HUD scales.
"""
from unittest import TestCase
from unittest.mock import Mock

import cv2
import numpy as np

from affairs import interaction_key
from daily_vision import T, open_prompt, prompt
from tests.test_vine_entry import canvas, paste
from vision import ANCHORS


def _frame(*, key='key', key_size=18, take_scale=1.0, word='take'):
    g=canvas()
    t0=T[word]
    if take_scale==1:
        paste(g,t0,*T['xy_'+word])
    else:
        t=cv2.resize(t0,None,fx=take_scale,fy=take_scale,interpolation=cv2.INTER_AREA)
        x,y=T['xy_'+word]
        cx,cy=x+t0.shape[1]/2,y+t0.shape[0]/2
        paste(g,t,round(cx-t.shape[1]/2),round(cy-t.shape[0]/2))
    k=cv2.resize(T[key],(key_size,key_size),interpolation=cv2.INTER_AREA)
    paste(g,k,round(631-key_size/2),round(375-key_size/2))
    return np.repeat(g[:,:,None],3,axis=2)


class DailyTakeKeycapScale(TestCase):
    def test_large_gold_keycap_is_accepted(self):
        for key in ('key','key_dim'):
            for size in (15,17,21,22,23,24,25,28,34,39,40):
                with self.subTest(key=key,size=size):
                    self.assertTrue(prompt(_frame(key=key,key_size=size),'take'))

    def test_scaled_prompt_text_and_keycap_are_accepted(self):
        # A HUD-scale change grows the prompt bar too, not just the keycap.
        for scale in (1.15,1.25,1.35,1.5,1.65,1.8,2.0):
            with self.subTest(scale=scale):
                self.assertTrue(prompt(_frame(key_size=23,take_scale=scale),'take'))

    def test_original_18px_prompt_still_works(self):
        self.assertTrue(prompt(_frame(),'take'))

    def test_empty_frame_is_not_a_prompt(self):
        self.assertFalse(prompt(np.repeat(canvas()[:,:,None],3,axis=2),'take'))

    def test_blurred_take_caption_uses_looser_threshold(self):
        # 1-3 px of capture resampling can lower the 领取奖励 score below the
        # old .69 cutoff while the F keycap is still clear.
        img=_frame()
        img[350:405,685:815]=cv2.GaussianBlur(img[350:405,685:815],(0,0),2.0)
        self.assertTrue(prompt(img,'take'))

    def test_take_prompt_ocr_fallback_when_caption_misses(self):
        g=canvas()
        paste(g,cv2.resize(T['key'],(18,18),interpolation=cv2.INTER_AREA),622,366)
        img=np.repeat(g[:,:,None],3,axis=2)
        reader=Mock()
        reader.words.return_value=[('领取奖励',736,380)]
        self.assertTrue(prompt(img,'take',reader))
        self.assertFalse(prompt(img,'take'))
        reader.words.return_value=[('开启历练',736,380)]
        self.assertFalse(prompt(img,'take',reader))

    def test_take_ocr_fallback_requires_f_keycap(self):
        reader=Mock()
        reader.words.return_value=[('领取奖励',736,380)]
        self.assertFalse(prompt(np.repeat(canvas()[:,:,None],3,axis=2),'take',reader))


class DailyOpenKeycapScale(TestCase):
    def test_open_prompt_accepts_larger_keycap(self):
        for size in (17,21,22,23,30,39,40):
            with self.subTest(size=size):
                self.assertEqual(open_prompt(_frame(key_size=size,word='open')),'open')

    def test_open_prompt_accepts_scaled_text(self):
        for scale in (1.15,1.25,1.35,1.5,1.65,1.8,2.0):
            with self.subTest(scale=scale):
                self.assertEqual(open_prompt(_frame(key_size=23,take_scale=scale,word='open')),'open')


class SharedInteractionKeyScale(TestCase):
    def test_enlarged_gold_f_is_accepted(self):
        for size in (21,22,23,24,25,26,29,30,33,37,39,41):
            with self.subTest(size=size):
                g=canvas()
                k=cv2.resize(ANCHORS['f'],(size,size),interpolation=cv2.INTER_AREA)
                paste(g,k,round(631-size/2),round(375-size/2))
                self.assertTrue(interaction_key(g))

    def test_original_size_still_works(self):
        g=canvas()
        k=cv2.resize(ANCHORS['f'],(18,18),interpolation=cv2.INTER_AREA)
        paste(g,k,round(631-9),round(375-9))
        self.assertTrue(interaction_key(g))

    def test_blank_frame_is_rejected(self):
        self.assertFalse(interaction_key(canvas()))
