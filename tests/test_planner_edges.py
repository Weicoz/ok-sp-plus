"""Offline regression edges for local axis, adaptive planner and gates.

No capture, file, clock or input API is called; all external inputs are mocked.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from replay import Journal
from actions import rotation_allowed
from combat_planner import AdaptiveRotation, SkillState
from local_axis import LocalAxis, parse_axis
from rotation_driver import Director
from rotation_trial import CINDERELLA
from team_workshop import preset, validate


def axis_plan(roster):
    return dict(grace_ms=600, fast_support=False,
                roles={rid: 'EQ' for rid in roster})


class LocalAxisEdges(unittest.TestCase):
    def test_repeated_skill_casts_again_after_previous_visit(self):
        roster = ('r1', 'r2', 'r3', 'r4')
        steps = [('r1', 'E', 2000), ('r2', 'E', 2000)]
        r = LocalAxis(roster, steps).configure(roster, axis_plan(roster))
        slot, actions, t = 1, [], 0.0
        for _ in range(80):
            key = r.observe(t, slot, True, True)
            if key in ('E', 'Q', 'tap'):
                actions.append(key)
                r.sent(t, key)
            elif key and key.isdigit():
                slot = int(key)
            t += .05
        self.assertEqual(actions[:2], ['E', 'E'])
        self.assertGreaterEqual(len(actions), 3)

    def test_q_can_rearm_during_basic_step(self):
        roster = ('r1', 'r2', 'r3', 'r4')
        r = LocalAxis(roster, [('r1','Q',900), ('r1','basic',350)])
        r.configure(roster, axis_plan(roster))
        for t in (0., .05, .10):
            self.assertIsNone(r.observe(t, 1, True, True))
        self.assertEqual(r.observe(.15, 1, True, True), 'Q')
        r.sent(.15, 'Q')
        for t in (.2, .25, .52):
            self.assertIsNone(r.observe(t, 1, True, False))
        self.assertIsNone(r.observe(.6, 1, True, True))
        self.assertEqual(r.observe(.7, 1, True, True), 'Q')

    def test_first_skill_needs_two_bright_frames(self):
        roster = ('r1', 'r2', 'r3', 'r4')
        r = LocalAxis(roster, [('r1', 'E', 1200)])
        r.configure(roster, axis_plan(roster))
        r.observe(0.0, 1, True, True)
        r.observe(0.05, 1, True, True)
        self.assertIsNone(r.observe(0.10, 1, True, True))
        self.assertEqual(r.observe(0.15, 1, True, True), 'E')


class AdaptiveEdges(unittest.TestCase):
    def test_still_lit_q_is_not_replayed_after_switch(self):
        plan = preset('cinderella')
        plan['adaptive'] = True
        plan['buffs'] = {rid: 12 for rid in CINDERELLA}
        d = Director(plan, Journal(), Mock())
        state = SkillState(CINDERELLA, plan['buffs'])
        r = AdaptiveRotation(state).configure(CINDERELLA, plan)
        r.slot, r.entered = 1, 0.0
        r.sent(.2, 'Q')
        r.tried.add('Q')
        d.rotation, d.skills, d.roster = r, state, CINDERELLA
        d.feedback = (1, 'Q', .2, 0)
        for i in range(19):
            d.skill_feedback(.3 + i * .1, 1, False, True)
        self.assertIsNone(d.feedback)
        self.assertEqual(state.buffs, {})
        keys = []
        for t, slot, e, q in ((2.2, 2, False, False), (2.3, 2, False, False),
                              (2.4, 1, False, False), (2.5, 1, False, False),
                              (2.6, 1, False, True), (2.7, 1, False, True)):
            keys.append(r.observe(t, slot, e, q))
        self.assertNotIn('Q', keys)

    def test_hold_e_waits_when_slot_is_unknown(self):
        plan = preset('detective')
        d = Director(plan, Journal(), Mock())
        r = SimpleNamespace(fallback=False, slot=1, step=0, rounds=0, reason='',
                            switches=0, observe=Mock(return_value=None))
        d.rotation = r
        d.roster = ('r1', 'r2', 'r3', 'r4')
        d.last_seen = 0.0
        worker = SimpleNamespace(is_alive=Mock(return_value=True))
        release = Mock()
        d.charge = SimpleNamespace(worker=worker, release=release, sent=True,
                                   attempt=SimpleNamespace(pressed=True))
        with patch.object(d, 'match', return_value=True), \
                patch('rotation_driver.active_slot', return_value=None):
            self.assertEqual(d.decide(None, 1.0, None), 'idle')
        release.assert_not_called()

        d.rotation = r
        d.charge.worker = worker
        d.charge.release = release
        with patch.object(d, 'match', return_value=True), \
                patch('rotation_driver.active_slot', return_value=2), \
                patch('rotation_driver.lit_skill', return_value=False):
            d.decide(None, 1.0, None)
        release.assert_called_once()


    def test_adaptive_burst_follows_role_and_survives_defense(self):
        roster = CINDERELLA[::-1]
        r = AdaptiveRotation(SkillState(roster, {})).configure(roster, preset('cinderella'))
        r.slot = 4
        r.sent(1., 'Q')
        r.hud_lost(1.1)
        r.hud_returned(4.4)
        r.hud_lost(4.6)
        r.hud_returned(4.9)
        self.assertAlmostEqual(r.burst_start,4.)
        self.assertIsNone(r.decide(4.5, 4, True, True))
        self.assertEqual(r.decide(5.1, 4, True, True), 'tap')
        r.sent(5.1, 'tap')
        self.assertEqual(r.decide(5.2, 4, True, True), 'idle')
        r.defend(6.)
        self.assertEqual(r.decide(10.3, 4, True, True), 'tap')
        self.assertEqual(r.taps, 4)
        self.assertIsNone(r.decide(15., 4, False, True))
        self.assertTrue(r.decide(17.6, 4, False, True).isdigit())

    def test_cutscene_rechecks_roster_without_restarting_rotation(self):
        d = Director(preset('cinderella'), Journal(), Mock())
        with patch('rotation_driver.read_team', side_effect=[CINDERELLA, CINDERELLA, None, CINDERELLA]):
            d.match(None, 0)
            d.match(None, .25)
            r = d.rotation
            r.step, r.slot = 2, 2
            d.feedback = (2, 'Q', 1., 0)
            d.interrupt(1.4, lost=True)
            self.assertFalse(d.match(None, 4.75))
            self.assertFalse(d.match(None, 4.9))
            self.assertTrue(d.match(None, 5.05))
            self.assertIs(r, d.rotation)
            self.assertEqual(r.step, 2)
            d.skill_feedback(5.05, 2, True, False)
            d.skill_feedback(5.13, 2, True, False)
            self.assertEqual(d.journal.snapshot()[-1]['reason'], '图标已连续两帧变暗')

    def test_late_reacquisition_requires_a_new_match(self):
        d = Director(preset('cinderella'), Journal(), Mock())
        with patch('rotation_driver.read_team', side_effect=[CINDERELLA, CINDERELLA, None, CINDERELLA]):
            d.match(None, 0)
            d.match(None, .25)
            self.assertFalse(d.match(None, 4.75))
            self.assertFalse(d.match(None, 5.8))
            self.assertIsNone(d.rotation)

    def test_failed_input_backs_off_without_delaying_defense(self):
        d = Director(preset('cinderella'), Journal(), Mock())
        d.rotation = LocalAxis(CINDERELLA, [(CINDERELLA[0], 'E', 1000)])
        args = (None, 1., None, Mock(), Mock(return_value=False), 0,
                {'guard': True}, lambda: True, None, Mock(pending=False))
        with patch.object(d, 'decide', return_value='E'), \
                patch('rotation_driver.down', return_value=False), \
                patch('rotation_driver.time.monotonic', return_value=1.):
            self.assertTrue(d.control(*args, ''))
            self.assertTrue(d.control(*args, ''))
            self.assertFalse(d.control(*args, 'guard'))
        args[4].assert_called_once()
        self.assertEqual(d.rotation.rounds, 0)


class GateEdges(unittest.TestCase):
    def test_assume_combat_skips_setup(self):
        from daily_vision import Plan
        self.assertFalse(Plan(auto_combat=True, assume_combat=True).verify_combat)
        self.assertTrue(Plan(auto_combat=True, assume_combat=False).verify_combat)

    def test_hotel_and_daily_rotation_gate_matrix(self):
        team = dict(preset('cinderella'), instances=True)
        base = dict(auto_combat=True, verified_battle=True,
                    team_rotation=team, assume_combat=True,
                    verified_rotation_room=True)
        self.assertTrue(rotation_allowed('trial_E', base))
        self.assertFalse(rotation_allowed('trial_E', dict(base, hotel=True)))
        blocked = (
            dict(base, hotel=True, verified_rotation_room=False),
            dict(base, hotel=True, assume_combat=False),
            dict(base, hotel=True, team_rotation=dict(team, instances=False)),
            dict(base, daily_nav=True),
            dict(base, prepare_combat=True),
            dict(base, managed_task=True),
        )
        for cfg in blocked:
            with self.subTest(cfg=cfg.keys()):
                self.assertFalse(rotation_allowed('trial_E', cfg))
        self.assertTrue(rotation_allowed('click', {}))

    def test_axis_and_adaptive_are_exclusive_and_whitelisted(self):
        axis = {'version': 1, 'steps': [
            {'role': CINDERELLA[0], 'action': 'E', 'duration_ms': 500}]}
        plan = preset('cinderella')
        self.assertEqual(validate(dict(plan, axis=axis))['axis'], axis)
        with self.assertRaises(ValueError):
            validate(dict(plan, axis=axis, adaptive=True))
        bad = {'version': 1, 'steps': [
            {'role': CINDERELLA[0], 'action': 'F', 'duration_ms': 500}]}
        with self.assertRaises(ValueError):
            parse_axis(bad, CINDERELLA)
        with self.assertRaises(ValueError):
            parse_axis(axis, ('a', 'a', 'b', 'c'))


if __name__ == '__main__':
    unittest.main()
