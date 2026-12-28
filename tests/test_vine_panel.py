"""Centred Red Vine rules sheet and bottom-anchored dismissal. Offline only."""
from unittest import TestCase
from unittest.mock import Mock,patch

import cv2
import numpy as np

from tests.test_vine_focus import WindowFixture
from tests.test_vine_takeover import Run,TimedRun,screen
from viewport import Viewport,task_frame
from vine import gray,stage,delayed_click_check
from vine_vision import levels,blank_prompt


def tall_sheet(*anchors):
    image=np.full((800,1280,3),45,np.uint8)
    image[40:760]=screen(*anchors)
    for i in range(9):
        y=round(236+36.8*i)+40
        image[y-7:y+7,560:600]=100+10*i
    image[700:]=screen('blanks')[620:]
    return image


class RulesGeometry(WindowFixture):
    def test_restore_rows_and_keep_click_on_footer(self):
        original=tall_sheet('board','rules')
        for w,h in [(1280,800),(1500,937),(1920,1200),(2560,1600)]:
            with self.subTest(size=(w,h)):
                client=cv2.resize(original,(w,h))
                view=Viewport.detect(client)
                hud=task_frame(view.frame(client))
                self.assertNotEqual(stage(gray(hud)),'rules')
                self.b.cam.grab.return_value=client
                self.b.dims=None
                result=task_frame(self.b.raw())
                self.assertEqual(stage(gray(result)),'rules')
                for i in range(9):
                    self.assertEqual(result[round(236+36.8*i),581,0],100+10*i)
                self.assertTrue(blank_prompt(gray(result)))
                np.testing.assert_array_equal(result[610:],hud[610:])
                self.assertEqual(delayed_click_check(task_frame(self.b.last_frame),result,(1278,1294)),('',False))
                self.assertAlmostEqual(self.b.dims.point(1278,1294)[1],h-73*w/1280,delta=1)

    def test_partial_anchors_and_non_vine_tasks_keep_hud(self):
        for labels,vine in [(('board',),True),(('rules',),True),(('rules','board'),False)]:
            with self.subTest(labels=labels,vine=vine):
                client=tall_sheet(*labels)
                self.b.cam.grab.return_value=client
                self.b.vine_report=Mock() if vine else None
                np.testing.assert_array_equal(self.b.raw(),Viewport.detect(client).frame(client))

    def test_unwarped_clients_do_not_need_correction(self):
        normal=screen('board','rules')
        bars=np.pad(normal,((40,40),(0,0),(0,0)))
        with patch('coffee.align_rules_panel') as align:
            for client in (normal,bars):
                self.b.dims=None
                self.b.cam.grab.return_value=client
                np.testing.assert_array_equal(self.b.raw(),normal)
            align.assert_not_called()


class RulesRecovery(TestCase):
    def test_missing_multiplier_must_be_confirmed_without_inventing_an_upgrade(self):
        v=Mock()
        v.words.return_value=[('60',581,309),('50',581,346)]
        v.read_digits.side_effect=['6','8']
        self.assertEqual(levels(v,screen('board','rules')),{'三二互证':(60,6)})

    def test_sheet_closed_during_ocr_does_not_click_table(self):
        b=Run(screen('table','hand8','empty'))
        b.close_rules(screen('rules','board'))
        self.assertFalse(b.read_levels)
        self.assertEqual(b.clicks,[])

    def test_advice_leaves_sheet_open(self):
        b=Run(screen('rules','board'),advice=True)
        b.run()
        self.assertEqual(b.clicks,[])

    def test_single_dismissal_for_takeover_and_slow_transition(self):
        table=screen('table','hand8','rules_icon','empty')
        sheet=screen('rules','board')

        class Resumed(Exception):
            pass

        class Game(TimedRun):
            def sample(self):
                if self.clicks and self.clicks[-1]==(639,647) and len(self.frames)>1:
                    return self.frames.pop(0)
                return super().sample()

            def play(self,img):
                if not self.read_levels:raise Resumed
                return super().play(img)

        for start in ([],[table]):
            with self.subTest(on_table=bool(start)):
                b=Game(*start,sheet,sheet,sheet,sheet,table)
                with patch('vine.read_hand',return_value=('AY',)*8), \
                     patch('vine.counters',return_value=(3,0,300,4,4,14)), \
                     self.assertRaises(Resumed):
                    b.run()
                self.assertEqual(b.clicks,([(96,38)] if start else [])+[(639,647)])
                self.assertEqual((b.started,b.spent),(1,0))
                self.assertIs(b.frames[0],table)
