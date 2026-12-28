import unittest
from unittest.mock import Mock

import numpy as np

from combat_resources import gauge, lance
from rotation_driver import Director
from rotation_trial import CINDERELLA, CinderellaRotation
from team_workshop import preset, validate
from replay import Journal


def bar(fill, sword=False):
    frame = np.zeros((720,1280,3), np.uint8)
    frame[648:650,566:747] = (24,90,164)
    frame[650:654,566:566+round(fill*1.81)] = (63,172,238)
    if sword:
        frame[619:637,644:649] = (55,201,245)
    return frame


class MeterTests(unittest.TestCase):
    def test_hud_and_role_required(self):
        for rid in ('1501','1502','1001'):
            self.assertIsNone(gauge(np.zeros((720,1280,3),np.uint8), rid))
            self.assertIsNone(gauge(np.full((720,1280,3),255,np.uint8), rid))
        self.assertIsNone(gauge(bar(99), '1502'))
        self.assertEqual(gauge(bar(24), '1501'), (24,False))
        self.assertEqual(gauge(bar(100,True), '1501'), (100,True))
        image=bar(90)
        image[650:654,599:630]=0
        self.assertIsNone(gauge(image, '1501'))

    def test_knight_resource(self):
        frame=np.zeros((720,1280,3),np.uint8)
        frame[659,559:736]=(140,145,148)
        frame[654:658,554:646]=(168,157,102)
        self.assertEqual(gauge(frame,'1502'), (50,False))

    def test_lance_cartridges(self):
        """汀思黎's three cartridges: a charged one has a pale cyan core."""
        def frame(charged):
            image = np.zeros((720, 1280, 3), np.uint8)
            image[639:654, 520:662] = (140, 95, 50)   # dark-blue empty track
            for index in charged:
                x0, x1 = ((520, 572), (574, 616), (618, 662))[index]
                image[641:652, x0 + 4:x1 - 4] = (230, 215, 190)  # pale core
            return image
        self.assertIsNone(lance(np.zeros((720, 1280, 3), np.uint8), '1509'))
        self.assertIsNone(lance(frame((0, 1, 2)), '1502'))
        self.assertEqual(lance(frame(()), '1509'), 0)
        self.assertEqual(lance(frame((0,)), '1509'), 33)
        self.assertEqual(lance(frame((0, 1, 2)), '1509'), 100)

    def test_meter_change_needs_confirmation_on_same_slot(self):
        d=Director(preset('cinderella'), Journal(), Mock())
        d.roster=CINDERELLA
        d.rotation=CinderellaRotation(CINDERELLA)
        d.rotation.slot=1
        d.read_meter(bar(90),1,1.)
        self.assertIsNone(d.meter)
        d.read_meter(bar(90),1,1.1)
        d.meter_at_cast=d.meter
        d.feedback=(1,'E',1.1,0)
        for t,fill in ((1.2,20),(1.3,90),(1.4,65),(1.5,64)):
            d.read_meter(bar(fill),1,t)
            d.skill_feedback(t,1,True,False)
            self.assertIsNotNone(d.feedback)
        d.read_meter(bar(63),1,1.6)
        d.skill_feedback(1.6,1,True,False)
        row=d.journal.snapshot()[-1]
        self.assertEqual((row['before'],row['after']),(90,63))
        d.read_meter(bar(63),2,1.7)
        self.assertIsNone(d.meter)

    def test_new_buff_does_not_override_old_plan(self):
        plan=preset('cinderella')
        self.assertEqual(plan.pop('buffs'), {'1501':12})
        self.assertNotIn('buffs',validate(plan))
        plan['buffs']={'1501':0}
        self.assertEqual(validate(plan)['buffs'],plan['buffs'])
