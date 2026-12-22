import unittest

from combat_review import (DIM_REASON, SWITCH_REASON, character_summary, defense_summary,
                           describe_record, describe_summary, field_segments, review_summary, switch_summary)


def rotation(seq, time, slot, key='', reason='', **fields):
    row = {'seq': seq, 'time': time, 'kind': 'rotation', 'round': 1,
           'team': 'A', 'slot': slot, 'key': key, 'reason': reason}
    row.update(fields)
    return row


def feedback(seq, time, slot, key, reason=DIM_REASON, **fields):
    row = {'seq': seq, 'time': time, 'kind': 'skill_feedback', 'round': 1,
           'team': 'A', 'slot': slot, 'key': key, 'reason': reason}
    row.update(fields)
    return row


class Review2PureTest(unittest.TestCase):
    def test_trial_summary_labels_distinguish_estimates_and_input_evidence(self):
        self.assertIn('增益预计剩余 1号位 8.5 秒', describe_record(rotation(1, 0, 1, buff={'1':8.5})))
        row = dict(kind='defense', key='dodge', sent=False, age_ms=16)
        self.assertIn('发送未确认 · 取帧后 16 ms', describe_record(row))
        self.assertEqual(describe_record(dict(kind='trial_end', completed=True)), '历练完成')
        self.assertIn('战斗 40.36 秒', describe_record(dict(kind='trial_stats', seconds=40.36)))

    def test_field_segments_estimates_slot_time_and_drops_stale_or_missing(self):
        rows = [
            rotation(1, 0.0, 1, 'E', sent=True),
            rotation(2, 2.0, 1, '', '普攻衔接'),
            rotation(3, 3.0, 2, 'Q', sent=True),
            rotation(4, 6.0, 2, '', '普攻衔接'),
            rotation(5, 20.0, 3, '', '普攻衔接'),  # 14 秒间隔视为过期，不计入 2 号位
            rotation(6, None, 1, '', '缺失时间'),
            rotation(7, 22.0, 3, '', '普攻衔接'),
        ]
        segments = field_segments(rows)
        self.assertEqual([(s['slot'], s['seconds']) for s in segments],
                         [(1, 3.0), (2, 3.0), (3, 2.0)])
        chars = {c['slot']: c for c in character_summary(rows)}
        self.assertEqual(chars[1]['on_field_seconds'], 3.0)
        self.assertEqual(chars[2]['on_field_seconds'], 3.0)
        self.assertEqual(chars[3]['on_field_seconds'], 2.0)
        self.assertEqual(chars[3]['on_field_segments'], 1)

    def test_character_inputs_reviews_and_defense_do_not_overclaim(self):
        rows = [
            rotation(1, 0.0, 1, 'E', '技能或连击', sent=True, pressed=False),
            rotation(2, 1.0, 1, 'E', '输入未确认', sent=False, pressed=False),
            rotation(3, 2.0, 1, 'Q', '技能或连击', sent=False, pressed=True),
            rotation(4, 3.0, 1, 'holdE', '势能已满，开始蓄力', sent=True),
            rotation(5, 4.0, 1, 'guard', '防御优先', sent=True, pressed=True),
            rotation(6, 5.0, 1, 'E', '防御闪避', sent=True, pressed=True),
            feedback(7, 6.0, 1, 'E', elapsed_ms=350),
            feedback(8, 7.0, 1, 'E', '切人，停止复核', elapsed_ms=100),
            feedback(9, 8.0, 1, 'E', elapsed_ms=1600),
            feedback(10, 9.0, 1, 'Q', elapsed_ms=6000),
            feedback(11, 10.0, 2, 'Q', elapsed_ms=4800),
            feedback(12, 11.0, None, 'E', elapsed_ms=200),
            feedback(13, 12.0, 2, 'holdE', elapsed_ms=200),
        ]
        chars = {c['slot']: c for c in character_summary(rows)}
        self.assertEqual((chars[1]['e_inputs'], chars[1]['q_inputs']), (2, 1))
        self.assertEqual(chars[1]['hold_e_inputs'], 1)
        self.assertEqual((chars[1]['dim_reviews'], chars[1]['dim_e'], chars[1]['dim_q']), (1, 1, 0))
        self.assertEqual(chars[1]['defense_interrupts'], 2)
        self.assertEqual((chars[2]['dim_reviews'], chars[2]['dim_e'], chars[2]['dim_q']), (1, 0, 1))
        self.assertNotIn(None, chars)

    def test_burst_bridges_switch_interval_but_recording_gap_does_not(self):
        rows = [rotation(1, 0, 1, '', SWITCH_REASON),
                rotation(2, 3, 1, 'tap', sent=True),
                rotation(3, 6, 2, '', SWITCH_REASON),
                rotation(4, 12, 3, '', SWITCH_REASON)]
        self.assertEqual(switch_summary(rows)['intervals'], [6.0])

    def test_switch_summary_confirmed_repeats_and_stale_intervals(self):
        rows = [
            rotation(1, 1.0, 1, '', SWITCH_REASON),
            rotation(2, 2.0, 2, '', SWITCH_REASON),
            rotation(3, 3.0, 2, '', SWITCH_REASON),
            rotation(4, 10.0, 1, '', SWITCH_REASON),
            rotation(5, 11.0, 1, '', SWITCH_REASON),
            rotation(6, 12.0, None, '', SWITCH_REASON),
            rotation(7, 13.0, 2, '', '切人未确认，改用普攻'),
        ]
        info = switch_summary(rows)
        self.assertEqual(info['confirmed'], 5)
        self.assertEqual(info['repeats'], 2)
        self.assertEqual(info['intervals'], [1.0, 1.0, 1.0])
        self.assertEqual((info['min_interval'], info['max_interval'], info['avg_interval']), (1.0, 1.0, 1.0))

    def test_switch_summary_missing_time_is_conservative(self):
        rows = [
            rotation(1, 1.0, 1, '', SWITCH_REASON),
            rotation(2, None, 2, '', SWITCH_REASON),
            rotation(3, 3.0, 2, '', SWITCH_REASON),
            rotation(4, 4.0, 1, '', SWITCH_REASON),
        ]
        info = switch_summary(rows)
        self.assertEqual(info['confirmed'], 4)
        self.assertEqual(info['repeats'], 0)
        self.assertEqual(info['intervals'], [1.0])

    def test_defense_summary_and_review_text(self):
        rows = [
            rotation(1, 1.0, 1, 'guard', '防御优先', sent=True),
            rotation(2, 2.0, 2, 'dodge', '防御优先', sent=True),
            rotation(3, 3.0, 2, 'pending', '等待红光闪避'),
            rotation(4, 4.0, None, 'guard', '防御优先'),
            rotation(5, 5.0, 1, 'E', '技能或连击', sent=True),
        ]
        info = defense_summary(rows)
        self.assertEqual(info['total'], 3)
        self.assertEqual(info['keys'], {'guard': 2, 'dodge': 1, 'pending': 1})
        self.assertEqual(info['by_slot'], {1: 1, 2: 1})
        self.assertEqual(info['pending'], 1)
        summary = review_summary(rows)
        self.assertEqual(set(summary), {'characters', 'switches', 'defense'})
        text = describe_summary(summary)
        for part in ('1号位', '站场', 'E 输入 1', '图标变暗复核', '确认切人间隔', '防御中断：3 次'):
            self.assertIn(part, text)
        self.assertNotIn('命中', text)

    def test_summary_handles_empty_and_malformed_rows(self):
        rows = [
            None,
            {'kind': 'rotation'},
            {'kind': 'rotation', 'time': 'bad', 'slot': 'x', 'key': 'E', 'sent': True},
            {'kind': 'skill_feedback', 'slot': 1, 'key': 'E', 'reason': DIM_REASON, 'elapsed_ms': 'bad'},
            {'kind': 'rotation', 'time': float('nan'), 'slot': 1, 'reason': SWITCH_REASON},
        ]
        self.assertEqual(field_segments(rows), [])
        self.assertEqual(character_summary(rows), [])
        info = switch_summary(rows)
        self.assertEqual((info['confirmed'], info['intervals']), (1, []))
        self.assertEqual(switch_summary([])['avg_interval'], None)
        empty = describe_summary(review_summary([]))
        self.assertIn('暂无站场记录', empty)
        self.assertIn('确认切人间隔 —', empty)


if __name__ == '__main__':
    unittest.main()
