import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from combat_planner import AdaptiveRotation, SkillState
from rotation_driver import Director
from rotation_trial import (CINDERELLA, DETECTIVE, CinderellaRotation,
                            DetectiveRotation)
from team_workshop import preset


class _Journal:
    def __init__(self):
        self.rows = []

    def snapshot(self):
        return []

    def add(self, *args, **kwargs):
        self.rows.append((args, kwargs))


class _Charge:
    def __init__(self, alive=True):
        self.sent = True
        self.attempt = SimpleNamespace(pressed=True)
        self.released = 0
        self.worker = SimpleNamespace(is_alive=lambda: alive)

    def release(self):
        self.released += 1
        self.worker = None


def _director(team):
    return Director(preset(team), _Journal(), Mock())


class DynamicAxisTests(unittest.TestCase):
    def test_adaptive_keeps_cinderella_burst_window_after_q(self):
        plan = preset('cinderella')
        plan['buffs'] = {rid: 12.5 for rid in CINDERELLA}
        state = SkillState(CINDERELLA, plan['buffs'])
        r = AdaptiveRotation(state).configure(CINDERELLA, plan)
        r.slot, r.entered = 1, 0.0

        cast_at = None
        for i in range(8):
            now = 5.0 + i * .1
            key = r.observe(now, 1, False, True)
            if key == 'Q':
                cast_at = now
                break
        self.assertIsNotNone(cast_at)

        r.sent(cast_at, 'Q')
        state.confirm_q(1, cast_at)
        self.assertGreater(state.buffs[1], cast_at + 12)

        after = r.observe(cast_at + 1.0, 1, False, False)
        self.assertFalse(
            isinstance(after, str) and after.isdigit(),
            f'Q 后 1s 即请求切人，跳过大招窗口: {after!r}')


class ExhaustionTests(unittest.TestCase):
    def test_exhausted_target_is_skipped_when_hud_slot_is_unknown(self):
        d = _director('cinderella')
        r = CinderellaRotation(CINDERELLA)
        r.slot, r.step, r.target = 4, 2, 2
        d.rotation, d.roster, d.last_seen = r, CINDERELLA, 0.0

        with patch.object(d, 'match', return_value=True), \
                patch('rotation_driver.active_slot', return_value=None), \
                patch('rotation_driver.exhausted_slot', return_value=True):
            d.decide(None, 1.0, Mock())

        self.assertIsNone(r.target)
        self.assertIn(2, r.exhausted)

    def test_exhausted_target_is_skipped_during_switch_fallback(self):
        d = _director('cinderella')
        r = CinderellaRotation(CINDERELLA)
        r.slot, r.step, r.target, r.fallback = 1, 5, 2, True
        d.rotation, d.roster, d.last_seen = r, CINDERELLA, 0.0

        with patch.object(d, 'match', return_value=True), \
                patch('rotation_driver.active_slot', return_value=1), \
                patch('rotation_driver.exhausted_slot', return_value=True):
            d.decide(None, 1.0, Mock())

        self.assertIsNone(r.target)
        self.assertIn(2, r.exhausted)


class DetectiveChargeTests(unittest.TestCase):
    def test_long_animation_does_not_recast_before_two_empty_frames(self):
        r = DetectiveRotation().configure(DETECTIVE, preset('detective'))
        def frame(t, energy):
            r.resources = (6, energy, energy == 100)
            return r.observe(t, 1, True, True)
        for t in (0, .1, .2):
            self.assertIsNone(frame(t, 100))
        self.assertEqual(frame(.3, 100), 'holdE')
        r.sent(.3, 'holdE')
        for t, fill in ((2.6, 100), (2.72, 100), (3.24, 0), (3.3, 100),
                        (3.55, 0), (3.61, 0)):
            self.assertIsNone(frame(t, fill))
        self.assertEqual(frame(3.69, 0), 'Q')
        self.assertEqual(r.discharges, 1)

    def test_charge_does_not_cancel_its_own_key(self):
        d = _director('detective')
        d.charge = _Charge()
        with patch.object(d, 'decide', return_value='idle'), \
                patch('rotation_driver.down', side_effect=lambda key: key == 69), \
                patch('rotation_driver.time.monotonic', return_value=1.0):
            self.assertTrue(d.tick(None, 1., None, Mock(), Mock(), 0,
                                   {}, lambda: True, None))
        self.assertEqual(d.charge.released, 0)

    def test_manual_key_cancels_active_hold(self):
        d = _director('detective')
        r = SimpleNamespace(fallback=False, slot=1, step=0, rounds=0,
                            reason='', switches=0,
                            observe=Mock(return_value=None),
                            interrupt=Mock())
        charge = _Charge(alive=True)
        d.rotation, d.roster, d.skills = r, DETECTIVE, None
        d.last_seen, d.charge = 0.0, charge

        with patch.object(d, 'match', return_value=True), \
                patch('rotation_driver.active_slot', return_value=1), \
                patch('rotation_driver.down', return_value=True), \
                patch('rotation_driver.time.monotonic', return_value=1.0):
            self.assertTrue(d.tick(None, 1.0, None, Mock(), Mock(), 0,
                                   {}, lambda: True, None))

        self.assertGreaterEqual(charge.released, 1)

    def test_unknown_slot_breaks_charge_confirmation(self):
        d = _director('detective')
        r = DetectiveRotation()
        r.slot, r.candidate, r.entered, r.origin = 1, 1, 0.0, 0.0
        r.resources, r.hold_until, r.lit = (6, 100, True), 2.3, (1, 'holdE')
        charge = _Charge(alive=True)
        d.rotation, d.roster, d.skills = r, DETECTIVE, None
        d.last_seen, d.charge = 0.0, charge

        with patch.object(d, 'match', return_value=True), \
                patch('rotation_driver.active_slot', return_value=None):
            d.decide(None, 1.0, Mock())

        self.assertIsNone(r.lit)
        self.assertIsNone(r.candidate)

    def test_unknown_slot_clears_stale_resources(self):
        d = _director('detective')
        r = DetectiveRotation()
        r.slot, r.resources = 1, (6, 100, True)
        d.rotation, d.roster, d.skills = r, DETECTIVE, None
        d.last_seen = 0.0
        d.charge = SimpleNamespace(worker=None, release=Mock())

        with patch.object(d, 'match', return_value=True), \
                patch('rotation_driver.active_slot', return_value=None):
            d.decide(None, 1.0, Mock())

        self.assertIsNone(r.resources)

    def test_focus_switch_clears_cancelled_hold_deadline(self):
        d = _director('detective')
        r = DetectiveRotation()
        r.slot, r.candidate, r.entered, r.origin = 1, 1, 0.0, 0.0
        r.resources = (6, 100, True)
        r.sent(0.1, 'holdE')
        self.assertGreater(r.hold_until, 1.0)
        charge = _Charge(alive=True)
        d.rotation, d.roster, d.skills = r, DETECTIVE, None
        d.last_seen, d.charge = 0.0, charge

        with patch.object(d, 'match', return_value=True), \
                patch('rotation_driver.active_slot', return_value=2), \
                patch('rotation_driver.lit_skill', return_value=False):
            d.decide(None, 1.0, Mock())

        self.assertEqual(charge.released, 1)
        self.assertEqual(r.hold_until, 0.0)


if __name__ == '__main__':
    unittest.main()
