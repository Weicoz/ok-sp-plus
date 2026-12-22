"""Integration boundaries for local combat. Never dispatch to a desktop."""
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np
from actions import rotation_allowed
from combat_planner import AdaptiveRotation, SkillState, read_seconds
from replay import Journal
from rotation_driver import Director
from rotation_trial import CINDERELLA, DETECTIVE, CinderellaRotation
from team_workshop import Workshop, preset, validate


class LocalCombat(unittest.TestCase):
    def test_opt_in_and_rematch(self):
        with TemporaryDirectory() as folder:
            panel=Workshop(folder)
            panel.save(preset('detective'),True)
            self.assertIsNone(panel.runtime(instance=True))
            panel.save(dict(preset('cinderella'),adaptive=True),True,instances=True,auto_match=True)
            data=Workshop(folder).runtime(instance=True)
            controller=Director(data,Journal(),Mock())
            with patch('rotation_driver.read_team',side_effect=[DETECTIVE]*2+[CINDERELLA]*2):
                for now,ok in ((0,False),(.3,True),(3,False),(3.3,True)):
                    self.assertEqual(controller.match(None,now),ok)
            self.assertIsInstance(controller.rotation,AdaptiveRotation)

    def test_no_roulette_on_unknown_team(self):
        controller=Director(preset('detective'),Journal(),Mock())
        with patch('rotation_driver.read_team',return_value=CINDERELLA):
            self.assertIsNone(controller.decide(None,0,None))
            self.assertIsNone(controller.rotation)

    def test_config_rejects_mixed_modes_or_invalid_duration(self):
        for settings in ({'buffs':{'1501':True}},{'buffs':{'1501':61}},
                         {'buffs':{'1001':2}}, {'adaptive':1},
                         {'adaptive':True,'axis':{'version':1,'steps':[
                             dict(role='1501',action='Q',duration_ms=500)]}}):
            with self.assertRaises(ValueError):
                validate(dict(preset('cinderella'),**settings))

    def test_shifted_countdown_keeps_leading_digit(self):
        from combat_planner import _digits
        labels, bank = _digits()
        for starts, expected in (((5, 12, 24), 18.), ((2, 9, 21), 18.), ((9, 20), 8.)):
            patch = np.zeros((18, 36, 3), np.uint8)
            for x, digit in zip(starts, (1, 8, 0)[-len(starts):]):
                glyph = bank[labels == digit][0].reshape(11, 8)
                patch[3:14, x:x+8] = ((glyph - glyph.min()) * 255 / np.ptp(glyph))[:, :, None]
            dot = starts[-1] - 3
            patch[11:13, dot:dot+2] = 245
            self.assertEqual(read_seconds(patch), expected)

    def test_dark_hud_and_one_frame_cannot_block_skill(self):
        img=np.zeros((720,1280,3),np.uint8)
        self.assertIsNone(read_seconds(img[:18,:36]))
        state=SkillState(CINDERELLA,{})
        with patch('combat_planner.read_seconds',side_effect=[None,6.1,None,6.0]):
            state.observe(img,1,1)
            self.assertTrue(state.ready(1,'Q',1))
            state.observe(img,1,1.1)
            self.assertFalse(state.ready(1,'Q',2))
            self.assertTrue(state.ready(2,'Q',2))
            self.assertTrue(state.ready(1,'Q',7.2))

    def test_priority_requires_visible_skill_and_rechecks_buff(self):
        state=SkillState(CINDERELLA,{'1011':10})
        r=AdaptiveRotation(state).configure(CINDERELLA,preset('cinderella'))
        self.assertEqual(r.decide(3,1,False,False),'2')
        state.confirm_q(2,3)
        self.assertEqual(r.decide(4,1,False,False),'3')
        self.assertEqual(r.decide(5,2,True,True),'idle')
        self.assertEqual(r.decide(5.1,2,True,True),'E')
        self.assertEqual(r.decide(14,2,True,True),'idle')
        self.assertEqual(r.decide(14.1,2,True,True),'Q')

    def test_exhaustion_does_not_retry_slot_two(self):
        controller=Director(preset('cinderella'),Journal(),Mock())
        with patch('rotation_driver.read_team',return_value=CINDERELLA):
            controller.match(None,0)
            controller.match(None,.25)
        r=controller.rotation
        r.slot,r.step,r.target=4,2,2
        with patch('rotation_driver.active_slot',return_value=4),patch('rotation_driver.exhausted_slot',return_value=True):
            self.assertEqual(controller.decide(None,1,Mock()),'idle')
        self.assertIn(2,r.exhausted)
        self.assertFalse(r.fallback)
        self.assertEqual(r.step,3)
        self.assertEqual(r.advance(3),'3')
        r.slot=3
        self.assertEqual(r.advance(5),'1')

    def test_protected_late_e_after_defense(self):
        r=CinderellaRotation(CINDERELLA)
        r.slot=1
        r.step=6
        r.entered=0
        r.defend(6.95)
        r.observe(7.1,1,True,False)
        self.assertEqual(r.observe(7.4,1,True,False),'idle')
        self.assertEqual(r.observe(7.5,1,True,False),'E')

    def test_hotel_forbids_rotation_even_with_verified_room(self):
        cfg=dict(hotel=True,auto_combat=True,verified_battle=True,verified_rotation_room=True,
                 assume_combat=True,team_rotation={'instances':True})
        self.assertFalse(rotation_allowed('trial_Q',cfg))
        for extra in ({'team_rotation':{}},{'verified_battle':False},{'assume_combat':False},
                      {'verified_rotation_room':False},{'managed_task':True},{'daily_nav':True}):
            self.assertFalse(rotation_allowed('trial_Q',dict(cfg,**extra)))

    def test_pending_defense_preempts_dispatch(self):
        controller=Director(preset('detective'),Journal(),Mock())
        dispatch,attack=Mock(),Mock()
        args=(None,1,None,attack,dispatch,0,{'guard':True,'dodge':True},lambda:True,None,Mock(pending=True))
        self.assertTrue(controller.control(*args,''))
        attack.release.assert_called_once()
        self.assertFalse(controller.control(*args,'guard'))
        dispatch.assert_not_called()
