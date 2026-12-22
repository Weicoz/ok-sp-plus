from pathlib import Path
import sys

import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from local_axis import LocalAxis, parse_axis
from rotation_trial import Rotation

ROSTER = ('r1', 'r2', 'r3', 'r4')


def step(role='r1', action='E', duration_ms=2000):
    return {'role': role, 'action': action, 'duration_ms': duration_ms}


def make(*steps, roster=ROSTER):
    return parse_axis({'version': 1, 'steps': list(steps)}, roster)


def plan(grace_ms=600, **roles):
    toggles = {rid: 'EQ' for rid in ROSTER}
    toggles.update(roles)
    return {'grace_ms': grace_ms, 'fast_support': False, 'roles': toggles}


def enter(axis, slot, now, e=False, q=False):
    assert axis.observe(now, slot, e, q) is None
    assert axis.observe(now + 0.1, slot, e, q) is None
    return now + 0.1


def test_parse_axis_validates_whitelist_and_bounds():
    axis = make(step())
    assert isinstance(axis, LocalAxis)
    assert isinstance(axis, Rotation)
    assert (axis.step, axis.rounds) == (0, 0)

    valid = {'version': 1, 'steps': [
        step(), step('r4', 'Q', 200), step('r2', 'tap', 8000),
        step('r3', 'basic', 200)]}
    assert isinstance(parse_axis(valid, ROSTER), LocalAxis)

    bad = [
        [],
        {'version': 1},
        {'version': 1, 'steps': [], 'extra': True},
        {'version': 1, 'steps': []},
        {'version': 1, 'steps': [step()] * 65},
        {'version': 1, 'steps': step()},
        {'version': True, 'steps': [step()]},
        {'version': 2, 'steps': [step()]},
        {'version': 1.0, 'steps': [step()]},
        {'version': 1, 'steps': [{**step(), 'extra': 1}]},
        {'version': 1, 'steps': [{'role': 'r1', 'action': 'E'}]},
        {'version': 1, 'steps': [step(role='r5')]},
        {'version': 1, 'steps': [step(role=1)]},
        {'version': 1, 'steps': [step(action='e')]},
        {'version': 1, 'steps': [step(action='attack')]},
        {'version': 1, 'steps': [step(action=1)]},
        {'version': 1, 'steps': [step(duration_ms=199)]},
        {'version': 1, 'steps': [step(duration_ms=8001)]},
        {'version': 1, 'steps': [step(duration_ms=200.0)]},
        {'version': 1, 'steps': [step(duration_ms=True)]},
        {'version': 1, 'steps': [step(duration_ms='200')]},
    ]
    for data in bad:
        with unittest.TestCase().assertRaises(ValueError):
            parse_axis(data, ROSTER)

    for roster in (list(ROSTER), ROSTER[:3], ROSTER + ('r5',),
                   ('r1', 'r1', 'r2', 'r3'), ('r1', 'r2', 'r3', 4),
                   ('r1', 'r2', 'r3', '')):
        with unittest.TestCase().assertRaises(ValueError):
            parse_axis(valid, roster)


def test_skill_needs_two_consecutive_frames_and_sent_commits_step():
    axis = make(step('r1', 'E', 1000), step('r1', 'Q', 1000))
    at = enter(axis, 1, 0.0, e=True, q=True)
    assert axis.observe(at + 0.1, 1, True, True) is None
    assert axis.observe(at + 0.2, 1, True, True) == 'E'
    assert (axis.step, axis.rounds) == (0, 0)
    assert axis.observe(at + 0.3, 1, True, True) == 'E'
    axis.sent(at + 0.3, 'Q')
    assert axis.step == 0
    axis.sent(at + 0.3, 'E')
    assert (axis.step, axis.rounds) == (1, 0)
    assert axis.observe(at + 0.4, 1, True, True) is None
    assert axis.observe(at + 0.5, 1, True, True) == 'Q'
    axis.sent(at + 0.5, 'Q')
    assert (axis.step, axis.rounds) == (0, 1)


def test_skill_confirmation_resets_after_gap_or_lost_hud():
    axis = make(step())
    at = enter(axis, 1, 0.0)
    assert axis.observe(at + 0.1, 1, True, False) is None
    assert axis.observe(at + 0.2, 1, False, False) is None
    assert axis.observe(at + 0.3, 1, True, False) is None
    assert axis.observe(at + 0.4, 1, True, False) == 'E'

    lost = make(step())
    at = enter(lost, 1, 0.0)
    assert lost.observe(at + 0.1, 1, True, False) is None
    assert lost.observe(at + 0.2, None, False, False) is None
    assert lost.observe(at + 0.3, 1, True, False) is None
    assert lost.observe(at + 0.4, 1, True, False) is None
    assert lost.observe(at + 0.5, 1, True, False) == 'E'


def test_configure_disables_skill_and_timeout_advances():
    axis = make(step('r1', 'E', 300), step('r1', 'Q', 2000))
    assert axis.configure(ROSTER, plan(r1='Q')) is axis
    at = enter(axis, 1, 0.0, e=True, q=True)
    assert axis.observe(at + 0.1, 1, True, True) is None
    assert axis.observe(at + 0.25, 1, True, True) is None
    assert axis.observe(at + 0.35, 1, True, True) is None
    assert (axis.step, axis.rounds) == (1, 0)
    assert axis.observe(at + 0.45, 1, True, True) is None
    assert axis.observe(at + 0.55, 1, True, True) == 'Q'


def test_basic_yields_and_loops_after_duration():
    axis = make(step('r1', 'basic', 200), step('r1', 'basic', 200))
    at = enter(axis, 1, 0.0)
    assert axis.observe(at + 0.1, 1, False, False) is None
    assert (axis.step, axis.rounds) == (0, 0)
    assert axis.observe(at + 0.25, 1, False, False) is None
    assert (axis.step, axis.rounds) == (1, 0)
    assert axis.observe(at + 0.5, 1, False, False) is None
    assert (axis.step, axis.rounds) == (0, 1)


def test_timeout_skips_to_next_target_and_switch_confirms():
    axis = make(step('r1', 'E', 200), step('r3', 'E', 2000))
    at = enter(axis, 1, 0.0)
    assert axis.observe(at + 0.25, 1, False, False) == '3'
    assert (axis.step, axis.rounds) == (1, 0)
    assert axis.target == 3
    assert axis.observe(at + 0.30, 3, False, False) is None
    assert axis.observe(at + 0.35, 3, False, False) is None
    assert axis.switches == 1 and axis.slot == 3 and axis.target is None


def test_tap_is_one_shot_and_skipped_without_replay():
    axis = make(step('r1', 'tap', 1000), step('r1', 'basic', 1000))
    at = enter(axis, 1, 0.0)
    assert axis.observe(at + 0.1, 1, False, False) == 'tap'
    assert axis.step == 0
    axis.sent(at + 0.1, 'tap')
    assert (axis.step, axis.rounds) == (1, 0)
    assert axis.observe(at + 0.2, 1, False, False) is None
    assert axis.observe(at + 0.3, 1, False, False) is None
    assert (axis.step, axis.rounds) == (1, 0)

    skipped = make(step('r1', 'tap', 200), step('r1', 'basic', 2000))
    at = enter(skipped, 1, 0.0)
    assert skipped.observe(at + 0.1, 1, False, False) == 'tap'
    assert skipped.observe(at + 0.25, 1, False, False) is None
    assert skipped.step == 1
    assert skipped.observe(at + 0.3, 1, False, False) is None


def test_defense_extends_deadline_only_by_bounded_grace():
    axis = make(step('r1', 'E', 1000), step('r1', 'basic', 1000))
    axis.configure(ROSTER, plan(grace_ms=600))
    at = enter(axis, 1, 0.0)
    axis.defend(0.5)
    assert axis.defended_at == 0.5
    assert axis.observe(1.2, 1, False, False) is None
    assert axis.observe(1.3, 1, False, False) is None
    assert (axis.step, axis.rounds) == (0, 0)
    assert axis.observe(1.75, 1, False, False) is None
    assert (axis.step, axis.rounds) == (1, 0)

    late = make(step('r1', 'E', 1000), step('r1', 'basic', 1000))
    late.configure(ROSTER, plan(grace_ms=600))
    enter(late, 1, 0.0)
    late.defend(1.75)
    assert late.observe(2.2, 1, False, False) is None
    assert late.observe(2.3, 1, False, False) is None
    assert late.step == 1


def test_switch_timeout_keeps_base_retry_and_fallback():
    axis = make(step('r1', 'E', 1000))
    assert axis.observe(0.0, 2, False, False) is None
    assert axis.observe(0.1, 2, False, False) is None
    assert axis.observe(0.2, 2, False, False) == '1'
    assert axis.observe(1.0, 2, False, False) is None
    for _ in range(2):
        assert axis.observe(axis.retry_at + 0.01, 2, False, False) == '1'
    assert axis.observe(axis.retry_at + 0.01, 2, False, False) is None
    assert axis.fallback and axis.retries == 2
    assert (axis.step, axis.rounds) == (0, 0)
    assert axis.observe(axis.retry_at + 10.0, 2, False, False) is None


def test_consecutive_same_skill_steps_need_dark_then_bright():
    axis = make(step('r1', 'E', 2000), step('r1', 'E', 2000))
    at = enter(axis, 1, 0.0)
    assert axis.observe(at + 0.1, 1, True, False) is None
    assert axis.observe(at + 0.2, 1, True, False) == 'E'
    axis.sent(at + 0.2, 'E')
    assert (axis.step, axis.rounds) == (1, 0)
    for now in (at + 0.3, at + 0.4, at + 0.5):
        assert axis.observe(now, 1, True, False) is None
    assert axis.observe(at + 0.6, 1, False, False) is None
    assert axis.observe(at + 0.7, 1, False, False) is None
    assert axis.observe(at + 0.8, 1, True, False) is None
    assert axis.observe(at + 0.9, 1, True, False) == 'E'
    axis.sent(at + 0.9, 'E')
    assert (axis.step, axis.rounds) == (0, 1)


def test_single_step_q_loop_needs_dark_then_bright_and_timeout_skips():
    axis = make(step('r1', 'Q', 1000))
    at = enter(axis, 1, 0.0)
    assert axis.observe(at + 0.1, 1, False, True) is None
    assert axis.observe(at + 0.2, 1, False, True) == 'Q'
    axis.sent(at + 0.2, 'Q')
    assert (axis.step, axis.rounds) == (0, 1)
    assert axis.observe(at + 0.3, 1, False, True) is None
    assert axis.observe(at + 0.4, 1, False, True) is None
    assert axis.observe(1.35, 1, False, True) is None
    assert axis.rounds == 2
    assert axis.observe(1.45, 1, False, True) is None
    assert axis.observe(1.5, 1, False, False) is None
    assert axis.observe(1.6, 1, False, False) is None
    assert axis.observe(1.7, 1, False, True) is None
    assert axis.observe(1.8, 1, False, True) == 'Q'


def test_same_skill_timeout_still_skips_while_lit():
    axis = make(step('r1', 'E', 300), step('r1', 'E', 200),
                step('r2', 'Q', 2000))
    at = enter(axis, 1, 0.0)
    assert axis.observe(at + 0.1, 1, True, False) is None
    assert axis.observe(at + 0.2, 1, True, False) == 'E'
    axis.sent(at + 0.2, 'E')
    assert axis.observe(at + 0.3, 1, True, False) is None
    assert axis.observe(at + 0.41, 1, True, False) == '2'
    assert (axis.step, axis.rounds) == (2, 0)


def test_switch_no_avatar_interrupt_and_disable_do_not_count_as_dark():
    def sent_q():
        axis = make(step('r1', 'Q', 5000))
        at = enter(axis, 1, 0.0)
        assert axis.observe(at + 0.1, 1, False, True) is None
        assert axis.observe(at + 0.2, 1, False, True) == 'Q'
        axis.sent(at + 0.2, 'Q')
        return axis

    axis = sent_q()
    assert axis.observe(0.4, 1, False, False) is None
    assert axis.observe(0.5, 2, False, False) is None
    assert axis.observe(0.6, 2, False, False) is None
    assert axis.observe(0.7, 1, False, False) is None
    assert axis.observe(0.8, 1, False, False) is None
    assert axis.observe(0.9, 1, False, True) is None
    assert axis.observe(1.0, 1, False, True) is None
    assert axis.observe(1.1, 1, False, True) is None

    axis = sent_q()
    assert axis.observe(0.4, 1, False, False) is None
    assert axis.observe(0.5, None, False, False) is None
    assert axis.observe(0.6, 1, False, False) is None
    assert axis.observe(0.7, 1, False, False) is None
    assert axis.observe(0.8, 1, False, True) is None
    assert axis.observe(0.9, 1, False, True) is None

    axis = sent_q()
    assert axis.observe(0.4, 1, False, False) is None
    axis.interrupt(0.45)
    assert axis.observe(0.5, 1, False, False) is None
    assert axis.observe(0.6, 1, False, False) is None
    assert axis.observe(0.9, 1, False, False) is None
    assert axis.observe(1.0, 1, False, True) is None
    assert axis.observe(1.1, 1, False, True) is None

    axis = sent_q()
    assert axis.observe(0.4, 1, False, False) is None
    axis.configure(ROSTER, plan(r1='E'))
    assert axis.observe(0.5, 1, False, False) is None
    assert axis.observe(0.6, 1, False, False) is None
    axis.configure(ROSTER, plan(r1='Q'))
    assert axis.observe(0.7, 1, False, True) is None
    assert axis.observe(0.8, 1, False, True) is None


def test_tap_single_step_loop_is_rate_limited_by_duration():
    axis = make(step('r1', 'tap', 1000))
    at = enter(axis, 1, 0.0)
    assert axis.observe(at + 0.1, 1, False, False) == 'tap'
    axis.sent(at + 0.1, 'tap')
    assert (axis.step, axis.rounds) == (0, 1)
    for now in (0.3, 0.4, 0.5, 0.9, 1.1):
        assert axis.observe(now, 1, False, False) is None
    assert axis.observe(1.2, 1, False, False) == 'tap'
    axis.sent(1.2, 'tap')
    assert (axis.step, axis.rounds) == (0, 2)
    assert axis.observe(1.3, 1, False, False) is None
    assert axis.observe(2.2, 1, False, False) == 'tap'


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(unittest.FunctionTestCase(test) for name,test in globals().items() if name.startswith("test_"))
