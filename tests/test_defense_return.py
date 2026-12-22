"""Offline regressions for defense recovery, HUD loss, switching and Q chaining."""
import unittest
from unittest.mock import Mock, patch

from combat_planner import SkillState
from rotation_driver import Director
from rotation_trial import CINDERELLA, DETECTIVE, CinderellaRotation, DetectiveRotation
from team_workshop import preset


class _Journal:
    def __init__(self):
        self.rows = []

    def snapshot(self):
        return []

    def add(self, *args, **kwargs):
        self.rows.append((args, kwargs))


def _director(team):
    return Director(preset(team), _Journal(), Mock())


def _detective():
    return DetectiveRotation().configure(DETECTIVE, preset('detective'))


def _cinderella_director():
    d = _director('cinderella')
    r = CinderellaRotation(CINDERELLA).configure(CINDERELLA, preset('cinderella'))
    state = SkillState(CINDERELLA, {rid: 12.5 for rid in CINDERELLA})
    d.rotation, d.roster, d.skills = r, CINDERELLA, state
    d.verified, d.check_at, d.recheck_until, d.last_seen = 0.0, 0.0, None, 4.9
    return d, r, state


class DefenseReturnTests(unittest.TestCase):
    def test_defense_after_energy_empty_still_chains_q(self):
        r = _detective()

        def frame(t, energy, q=True):
            r.resources = (6, energy, energy == 100)
            return r.observe(t, 1, True, q)

        for t in (0, .1, .2):
            self.assertIsNone(frame(t, 100))
        self.assertEqual(frame(.3, 100), 'holdE')
        r.sent(.3, 'holdE')
        self.assertIsNone(frame(3.0, 0))  # only the first empty-confirmation frame
        r.defend(3.05)                     # defense preempts the second frame
        keys = [frame(t, 0, True) for t in (3.5, 3.6, 3.7, 3.8)]
        self.assertNotIn('E', keys, '势能已空，防御后不得先打 E')
        self.assertIn('Q', keys, '防御后仍应衔接终结技')

    def test_discharge_waits_for_q_instead_of_spending_e(self):
        r = _detective()

        def frame(t, energy, q=True):
            r.resources = (6, energy, energy == 100)
            return r.observe(t, 1, True, q)

        for t in (0, .1, .2):
            self.assertIsNone(frame(t, 100))
        self.assertEqual(frame(.3, 100), 'holdE')
        r.sent(.3, 'holdE')
        for t, fill in ((2.6, 100), (2.72, 100), (3.24, 0),
                        (3.3, 100), (3.55, 0), (3.61, 0)):
            self.assertNotEqual(frame(t, fill, False), 'E')
        self.assertNotEqual(frame(3.69, 0, False), 'E',
                            '势能清空后的 Q 窗口内，Q 未亮也不得先放 E')
        self.assertNotEqual(frame(3.8, 0, True), 'E')
        self.assertEqual(frame(3.9, 0, True), 'Q')


class FeedbackHudLossTests(unittest.TestCase):
    def test_focus_handoff_during_q_requires_new_roster_and_dim_pair(self):
        d, r, state = _cinderella_director()
        r.slot = r.candidate = 1
        r.entered = 4.
        d.feedback = (1, 'Q', 4.8, 1)
        d.check_at = 7.
        d.interrupt(5.)
        self.assertIsNone(d.verified)
        with patch('rotation_driver.read_team', side_effect=[None, CINDERELLA]), \
                patch('rotation_driver.active_slot', return_value=1), \
                patch('rotation_driver.lit_skill', return_value=False):
            self.assertIsNone(d.decide(None, 5.1, Mock()))
            self.assertIsNone(d.decide(None, 5.38, Mock()))
            self.assertFalse(state.buffs)
            self.assertNotEqual(d.decide(None, 5.49, Mock()), 'Q')
        self.assertEqual(state.buffs[1], 4.8 + 12.5)

    def test_hud_loss_breaks_single_dark_frame_streak(self):
        d, r, state = _cinderella_director()
        r.slot, r.candidate, r.entered, r.step = 1, 1, 4.0, 6
        r.tried, r.cast_slot, r.last_cast = {'Q'}, 1, 4.8
        r.burst_start, r.burst_end = 4.8, 17.3
        d.feedback = (1, 'Q', 4.8, 1)  # one dim frame already observed
        with patch('rotation_driver.read_team', return_value=None):
            self.assertIsNone(d.decide(None, 5.0, Mock()))
        with patch('rotation_driver.read_team', return_value=CINDERELLA), \
                patch('rotation_driver.active_slot', return_value=1), \
                patch('rotation_driver.lit_skill', return_value=False):
            # Roster checks are throttled to one per 250 ms.
            d.decide(None, 5.3, Mock())
            self.assertNotIn(1, state.buffs,
                             'HUD 消失前的单帧变暗不得在恢复后直接确认 Q')
            d.decide(None, 5.4, Mock())
        self.assertIn(1, state.buffs, '恢复后连续两帧变暗应确认 Q')

    def test_q_feedback_survives_hud_loss_during_animation(self):
        d, r, state = _cinderella_director()
        r.slot, r.candidate, r.entered, r.step = 1, 1, 3.0, 6
        r.tried, r.cast_slot, r.last_cast = {'Q'}, 1, 4.0
        r.burst_start, r.burst_end = 4.0, 16.5
        d.feedback = (1, 'Q', 4.0, 0)
        with patch('rotation_driver.read_team', return_value=None):
            self.assertIsNone(d.decide(None, 5.0, Mock()))
        with patch('rotation_driver.read_team', return_value=CINDERELLA), \
                patch('rotation_driver.active_slot', return_value=1), \
                patch('rotation_driver.lit_skill', return_value=False):
            d.decide(None, 5.7, Mock())
            d.decide(None, 5.8, Mock())
        self.assertIn(1, state.buffs,
                      '终极动画期间 HUD 消失不应在 1.5s 误判反馈超时')


if __name__ == '__main__':
    unittest.main()
