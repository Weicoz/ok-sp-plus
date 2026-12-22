"""Offline checks for dynamic role scheduling without a live game."""
import unittest

from combat_planner import AdaptiveRotation, SkillState
from rotation_trial import CINDERELLA


def make_plan(roles=None):
    return dict(grace_ms=600, fast_support=False,
                roles=roles or {rid: 'EQ' for rid in CINDERELLA})


class Rank2Planner(unittest.TestCase):
    def test_record_icons_separates_unread_dark_from_lit(self):
        state = SkillState(CINDERELLA, {})
        state.record_icons(1, 1.0, False, False)
        self.assertFalse(state.ready(1, 'E', 1.1))
        self.assertFalse(state.ready(1, 'Q', 1.1))
        state.record_icons(1, 1.2, True, False)
        self.assertTrue(state.ready(1, 'E', 1.3))
        self.assertFalse(state.ready(1, 'Q', 1.3))
        state.ends[(1, 'E')] = 5.0
        self.assertFalse(state.ready(1, 'E', 2.0))

    def test_best_action_only_and_support_before_main(self):
        roles = {CINDERELLA[0]: 'EQ', CINDERELLA[1]: 'Q',
                 CINDERELLA[2]: 'EQ', CINDERELLA[3]: 'Q'}
        state = SkillState(CINDERELLA, {CINDERELLA[3]: 10})
        r = AdaptiveRotation(state).configure(CINDERELLA, make_plan(roles))
        r.slot, r.entered = 1, 0.0
        # Slot 4's single Q (4) beats slot 3's E+Q sum if summing were used.
        self.assertEqual(r.decide(3.0, 1, False, False), '4')

        state = SkillState(CINDERELLA, {CINDERELLA[0]: 10})
        r = AdaptiveRotation(state).configure(CINDERELLA, make_plan())
        r.slot, r.entered = 2, 0.0
        self.assertEqual(r.decide(3.0, 2, False, False), '3')
        self.assertIn('辅助', r.reason)

    def test_switch_debounce_and_no_forced_traversal(self):
        state = SkillState(CINDERELLA, {})
        r = AdaptiveRotation(state).configure(CINDERELLA, make_plan())
        r.slot, r.entered = 1, 0.0
        self.assertEqual(r.decide(3.0, 1, False, False), '2')
        self.assertEqual(r.decide(3.1, 1, False, False), 'idle')
        self.assertIn('防抖', r.reason)
        # Still returns to the best target instead of forcing slot 3 next.
        self.assertEqual(r.decide(4.0, 1, False, False), '2')
        self.assertFalse(str(r.decide(4.9, 1, False, False)).isdigit())

    def test_all_dark_stays_for_basic_attacks_with_limited_probes(self):
        state = SkillState(CINDERELLA, {})
        for slot in range(1, 5):
            state.record_icons(slot, 0.0, False, False)
        r = AdaptiveRotation(state).configure(CINDERELLA, make_plan())
        r.slot, r.entered = 1, 0.0
        keys = []
        for i in range(5):
            now = 1.0 + i * .3
            key = r.decide(now, 1, False, False)
            keys.append(key)
            if key == 'tap':
                r.sent(now, key)
        self.assertFalse(any(str(k).isdigit() for k in keys))
        self.assertEqual(keys.count('tap'), 2)
        self.assertIn('全暗', r.reason)

    def test_skip_exhausted(self):
        state = SkillState(CINDERELLA, {})
        r = AdaptiveRotation(state).configure(CINDERELLA, make_plan())
        r.slot, r.step, r.target = 4, 2, 2
        r.skip_exhausted(1.0)
        self.assertIn(2, r.exhausted)
        self.assertIsNone(r.target)
        self.assertFalse(r.fallback)
        self.assertEqual(r.step, 3)
        self.assertIn('力竭', r.reason)
        self.assertEqual(r.decide(3.0, 4, False, False), '3')

    def test_carry_is_not_starved_by_always_lit_supports(self):
        state = SkillState(CINDERELLA, {})
        r = AdaptiveRotation(state).configure(CINDERELLA, make_plan())
        slot = 2
        route = []
        for i in range(8):
            now = i * 4. + 3.
            state.record_icons(slot, now, True, False)
            r.slot, r.entered = slot, now - 3.
            r.tried = {'E'}
            slot = int(r.decide(now, slot, True, False))
            route.append(slot)
        self.assertIn(1, route[:3])
        self.assertIn(1, route[3:])
        self.assertTrue(set(route).issuperset({2, 3, 4}))

    def test_stale_all_dark_can_recover(self):
        state = SkillState(CINDERELLA, {})
        for slot in range(1, 5):
            state.record_icons(slot, 0., False, False)
        r = AdaptiveRotation(state).configure(CINDERELLA, make_plan())
        r.slot = 1
        state.record_icons(1, 6., False, False)
        self.assertTrue(r.decide(6., 1, False, False).isdigit())

    def test_carry_opens_with_e_then_shield_then_burst_on_return(self):
        roster=CINDERELLA[::-1]
        r=AdaptiveRotation(SkillState(roster, {'1501':12})).configure(roster, make_plan())
        r.slot,r.entered=4,10.
        self.assertEqual(r.decide(10.1,4,True,True),'idle')
        self.assertEqual(r.decide(10.2,4,True,True),'E')
        r.sent(10.2,'E')
        self.assertEqual(r.decide(11.4,4,True,True),'1')
        r.tried.clear()
        r.entered=23.
        self.assertEqual(r.decide(23.1,4,True,True),'idle')
        self.assertEqual(r.decide(23.2,4,True,True),'Q')

    def test_burst_taps_are_protected(self):
        state = SkillState(CINDERELLA, {})
        r = AdaptiveRotation(state).configure(CINDERELLA, make_plan())
        r.slot, r.entered = 1, 0.0
        r.sent(1.0, 'Q')
        self.assertEqual(r.decide(3.2, 1, True, True), 'tap')
        self.assertIn('爆发', r.reason)
        self.assertIsNone(r.decide(5.0, 1, True, False))


if __name__ == '__main__':
    unittest.main()
