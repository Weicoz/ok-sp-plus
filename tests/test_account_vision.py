"""Synthetic panels and OCR tokens only. Do not retain account screenshots."""
from unittest import TestCase
from unittest.mock import Mock

import cv2
import numpy as np

from account_vision import LoginView, detect


def read(panel,words):
    reader = Mock()
    reader.words.return_value = words
    return detect(panel,reader)


def login(expanded=False):
    img = np.full((675,900,3),21,np.uint8)
    img[226:310,58:842] = 27
    tip,ends = (259,276) if expanded else (276,259)
    for x in (774,808):
        cv2.line(img,(791,tip),(x,ends),(120,205,225),4)
    img[485:565,265:640] = 230
    words = [('登录其他账号',450,605),('一键登录',450,523),('123****4567',226,266)]
    if expanded:
        img[326:570,58:842] = 27
        img[340:516,823:827] = 186
        for y,text in ((383,'123****4567'),(476,'134****5678'),(569,'145****6789')):
            cv2.circle(img,(106,y),18,(255,255,255),-1)
            words.append((text,226,y-15))
    return img,words


def logout(keep=True,remove=False):
    img = np.full((770,900,3),21,np.uint8)
    img[203:333,51:849] = img[389:569,51:849] = 27
    img[638:710,490:780] = 225
    for y,on in ((279,remove),(494,keep)):
        cv2.circle(img,(86,y),16,(235,)*3 if on else (70,)*3,2)
        if on:
            cv2.circle(img,(86,y),7,(250,)*3,-1)
    words = [('退出登录',440,66),('退出并清除登录记录',272,250),
             ('退出并保留登录记录',272,444),('取消',248,674),('退出',640,674)]
    return img,words


class AccountVisionTests(TestCase):
    def test_exit_requires_keep_selected_and_clear_unselected(self):
        self.assertEqual(read(*logout()),LoginView('logout_ready',(640,674)))
        self.assertEqual(read(*logout(False,True)),LoginView('logout_unselected',(86,494)))
        for state in (True,False):
            self.assertEqual(read(*logout(state,state)),LoginView())

    def test_missing_keep_text_or_covered_radio_cannot_exit(self):
        img,words = logout()
        self.assertEqual(read(img,words[:2]+words[3:]),LoginView())
        img[470:516,62:110] = 26
        self.assertEqual(read(img,words),LoginView())

    def test_coordinates_follow_the_field_in_resized_game(self):
        img,words = login()
        frame = np.zeros((720,1280,3),np.uint8)
        frame[200:538,405:855] = cv2.resize(img,(450,338))
        view = read(frame,words)
        self.assertEqual(view.kind,'login')
        self.assertEqual(view.account,'123****4567')
        self.assertEqual(view.point,(630,462))
        self.assertEqual(view.expand,(800,334))

    def test_list_ignores_clipped_number_and_never_offers_login(self):
        img,words = login(True)
        view = read(img,words)
        self.assertEqual(view.kind,'list')
        self.assertIsNone(view.point)
        self.assertEqual(view.rows,(('123****4567',(226,383)),('134****5678',(226,476))))
        self.assertFalse(view.at_bottom)
        self.assertFalse(view.incomplete)
        img[340:382,823:827] = 27
        img[516:558,823:827] = 186
        self.assertTrue(read(img,words).at_bottom)

    def test_missing_ocr_row_is_incomplete(self):
        img,words = login(True)
        view = read(img,words[:-2])
        self.assertTrue(view.incomplete)
        self.assertEqual(len(view.rows),1)

    def test_never_returns_unmasked_or_ambiguous_numbers(self):
        img,words = login()
        self.assertEqual(read(img,words[:-1]+[('12345678901',226,266)]),LoginView())
        self.assertEqual(read(img,words+[('156****9999',226,266)]),LoginView())

    def test_verification_blocks_even_with_underlying_login(self):
        img,words = login()
        for text in ('请输入验证码','密码登录','请拖动滑块'):
            self.assertEqual(read(img,words+[(text,450,330)]),LoginView('blocked'))
        img[:] = 0
        self.assertEqual(read(img,words),LoginView())
        self.assertEqual(read(img,[('安全验证',100,100)]),LoginView('blocked'))
