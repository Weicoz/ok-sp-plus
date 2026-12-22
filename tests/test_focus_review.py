import copy
import json
import unittest

from focus_review import focus_summary


def focus(seq, time, background=False, **fields):
    row = {'seq': seq, 'time': time, 'kind': 'combat_focus', 'background': background}
    row.update(fields)
    return row


def rotation(seq, time, slot, key='', reason='', **fields):
    row = {'seq': seq, 'time': time, 'kind': 'rotation', 'slot': slot,
           'key': key, 'reason': reason}
    row.update(fields)
    return row


def feedback(seq, time, slot, key, reason, **fields):
    row = {'seq': seq, 'time': time, 'kind': 'skill_feedback', 'slot': slot,
           'key': key, 'reason': reason}
    row.update(fields)
    return row


def defense(seq, time, key='guard', **fields):
    row = {'seq': seq, 'time': time, 'kind': 'defense', 'key': key}
    row.update(fields)
    return row


class FocusReviewTest(unittest.TestCase):
    def test_segment_durations_include_entry_and_all_metrics(self):
        rows = [
            rotation(1, 0.0, 1, 'E', '技能或连击', sent=True),
            focus(2, 2.0, False),
            rotation(3, 3.0, 1, 'Q', '技能或连击', sent=True, pressed=True),
            rotation(4, 4.0, 2, '', '切人已确认'),
            defense(5, 5.0, 'guard', sent=True),
            defense(6, 6.0, 'dodge', sent=False, pressed=True),
            rotation(7, 6.5, 1, 'guard', '防御优先', sent=True),
            feedback(8, 7.0, 1, 'E', '图标已连续两帧变暗', elapsed_ms=300),
            feedback(9, 7.5, 1, 'E', '资源条连续下降', elapsed_ms=400),
            feedback(10, 8.0, 1, 'Q', '未确认图标变化', elapsed_ms=100),
            focus(11, 10.0, True),
            rotation(12, 12.0, 2, 'Q', '技能或连击', sent=False, pressed=True),
            rotation(13, 13.0, 2, '2', '目标切换', sent=True),
            rotation(14, 14.0, 2, '', '切人未确认，改用普攻'),
            defense(15, 15.0, 'guard', sent=True),
            rotation(16, 16.0, 2, 'E', '技能或连击', sent=False, pressed=False),
            {'seq': 17, 'time': 20.0, 'kind': 'trial_end', 'completed': True},
        ]
        original = copy.deepcopy(rows)
        result = focus_summary(rows)
        self.assertEqual(rows, original)
        self.assertEqual(len(result), 2)
        first, second = result
        self.assertEqual((first['background'], first['start'], first['end'], first['seconds']),
                         (False, 0.0, 10.0, 10.0))
        self.assertEqual(first['first_skill_delay'], 0.0)
        self.assertEqual(first['confirmed_switches'], 1)
        self.assertEqual(first['switch_delays'], [4.0])
        self.assertEqual(first['skill_feedback'], {'total': 3, 'dim': 1, 'drops': 1, 'other': 1})
        self.assertEqual(first['defense_sent'], 1)
        self.assertEqual((second['background'], second['start'], second['end'], second['seconds']),
                         (True, 10.0, 20.0, 10.0))
        self.assertEqual(second['first_skill_delay'], 2.0)
        self.assertEqual(second['confirmed_switches'], 0)
        self.assertEqual(second['switch_delays'], [])
        self.assertEqual(second['skill_feedback'], {'total': 0, 'dim': 0, 'drops': 0, 'other': 0})
        self.assertEqual(second['defense_sent'], 1)
        json.dumps(result, ensure_ascii=False, allow_nan=False)

    def test_missing_time_keeps_latency_unknown_without_falling_through(self):
        rows = [
            focus(1, 10.0, False),
            focus(2, 15.0, True),
            rotation(3, None, 1, 'E', '技能或连击', sent=True),
            rotation(4, 17.0, 1, 'Q', '技能或连击', sent=True),
            rotation(5, None, 2, '', '切人已确认'),
            defense(6, 17.5, 'guard', sent=False, pressed=True),
            focus(7, 20.0, False),
        ]
        result = focus_summary(rows)
        self.assertEqual(len(result), 3)
        self.assertEqual(result[0]['seconds'], 5.0)
        middle = result[1]
        self.assertEqual((middle['background'], middle['start'], middle['seconds']),
                         (True, 15.0, 5.0))
        self.assertIsNone(middle['first_skill_delay'])
        self.assertEqual(middle['confirmed_switches'], 1)
        self.assertEqual(middle['switch_delays'], [None])
        self.assertEqual(middle['defense_sent'], 0)
        last = result[2]
        self.assertEqual((last['start'], last['end'], last['seconds']), (20.0, None, None))
        json.dumps(result, ensure_ascii=False, allow_nan=False)

    def test_single_focus_without_later_evidence_has_unknown_duration(self):
        result = focus_summary([focus(1, 5.0, False)])
        self.assertEqual(len(result), 1)
        row = result[0]
        self.assertEqual((row['background'], row['start'], row['end'], row['seconds']),
                         (False, 5.0, None, None))
        self.assertIsNone(row['first_skill_delay'])
        self.assertEqual((row['confirmed_switches'], row['switch_delays'], row['defense_sent']),
                         (0, [], 0))
        self.assertEqual(row['skill_feedback'], {'total': 0, 'dim': 0, 'drops': 0, 'other': 0})

    def test_no_focus_rows_keeps_background_unknown_and_empty_is_empty(self):
        rows = [
            rotation(1, 1.0, 1, 'E', '技能或连击', sent=True),
            defense(2, 3.0, 'guard', sent=True),
        ]
        result = focus_summary(rows)
        self.assertEqual(len(result), 1)
        row = result[0]
        self.assertIsNone(row['background'])
        self.assertEqual((row['start'], row['end'], row['seconds']), (1.0, 3.0, 2.0))
        self.assertEqual(row['first_skill_delay'], 0.0)
        self.assertEqual(row['defense_sent'], 1)
        self.assertEqual(focus_summary([]), [])
        self.assertEqual(focus_summary([None, 'bad', {'kind': 'rotation', 'time': 'bad'}]), [])

    def test_malformed_focus_background_is_unknown_not_guessed(self):
        rows = [
            {'seq': 1, 'time': 1.0, 'kind': 'combat_focus'},
            rotation(2, 2.0, 1, 'E', '技能或连击', sent=True),
            focus(3, 3.0, True),
            {'seq': 4, 'time': 5.0, 'kind': 'trial_end'},
        ]
        result = focus_summary(rows)
        self.assertEqual(len(result), 2)
        self.assertIsNone(result[0]['background'])
        self.assertEqual((result[0]['start'], result[0]['end'], result[0]['seconds']),
                         (1.0, 3.0, 2.0))
        self.assertEqual(result[0]['first_skill_delay'], 1.0)
        self.assertEqual((result[1]['background'], result[1]['seconds']), (True, 2.0))

    def test_first_skill_ignores_unconfirmed_and_defense_rows_but_hold_e_counts(self):
        rows = [
            focus(1, 0.0, False),
            rotation(2, 1.0, 1, 'E', '输入未确认', sent=False, pressed=False),
            rotation(3, 2.0, 1, 'E', '防御闪避', sent=True),
            rotation(4, 4.0, 1, 'holdE', '势能已满，开始蓄力', sent=True),
            rotation(5, 5.0, 1, 'Q', '技能或连击', sent=True),
            defense(6, 6.0, 'guard', sent=True),
        ]
        result = focus_summary(rows)
        self.assertEqual(result[0]['first_skill_delay'], 4.0)
        self.assertEqual(result[0]['confirmed_switches'], 0)
        self.assertEqual(result[0]['defense_sent'], 1)

    def test_skill_feedback_never_uses_sent_skills_and_filters_overclaim(self):
        rows = [
            focus(1, 0.0, False),
            rotation(2, 1.0, 1, 'E', '技能或连击', sent=True),
            rotation(3, 2.0, 1, 'Q', '技能或连击', sent=True),
            feedback(4, 3.0, 1, 'E', '图标已连续两帧变暗', elapsed_ms=350),
            feedback(5, 4.0, 1, 'E', '图标已连续两帧变暗', elapsed_ms=1600),
            feedback(6, 5.0, 1, 'Q', '图标已连续两帧变暗', elapsed_ms=4800),
            feedback(7, 6.0, 1, 'holdE', '图标已连续两帧变暗', elapsed_ms=200),
            feedback(8, 7.0, 1, 'E', '资源条连续下降', elapsed_ms=350),
            feedback(9, 8.0, 1, 'E', '资源条连续下降'),
            feedback(10, 9.0, 1, 'E', '图标已连续两帧变暗', elapsed_ms='bad'),
            feedback(11, 10.0, 1, 'Q', '切人，停止复核', elapsed_ms=100),
            {'seq': 12, 'time': 11.0, 'kind': 'trial_end'},
        ]
        result = focus_summary(rows)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['skill_feedback'],
                         {'total': 8, 'dim': 2, 'drops': 1, 'other': 5})
        self.assertEqual(result[0]['first_skill_delay'], 1.0)

    def test_switches_only_count_confirmed_events_with_valid_slot(self):
        rows = [
            focus(1, 1.0, False),
            rotation(2, 2.0, 1, '2', '目标切换', sent=True),
            rotation(3, 3.0, 2, '', '切人未确认，改用普攻', sent=True),
            rotation(4, 6.0, 2, '', '切人已确认'),
            rotation(5, 8.0, None, '', '切人已确认'),
            rotation(6, 9.0, 3, '', '切人已确认'),
            {'seq': 7, 'time': 10.0, 'kind': 'trial_end'},
        ]
        result = focus_summary(rows)
        self.assertEqual(result[0]['confirmed_switches'], 2)
        self.assertEqual(result[0]['switch_delays'], [5.0, 8.0])

    def test_rows_without_seq_are_sorted_by_time_and_defense_sent_is_strict(self):
        rows = [
            defense(3, 8.0, 'guard', sent=True),
            defense(4, 9.0, 'dodge', sent=False, pressed=True),
            rotation(2, 4.0, 1, 'E', '技能或连击', sent=True),
            focus(1, 2.0, False),
        ]
        for row in rows:
            row.pop('seq')
        result = focus_summary(rows)
        self.assertEqual(len(result), 1)
        self.assertEqual((result[0]['start'], result[0]['end'], result[0]['seconds']),
                         (2.0, 9.0, 7.0))
        self.assertEqual(result[0]['first_skill_delay'], 2.0)
        self.assertEqual(result[0]['defense_sent'], 1)
        self.assertEqual(result[0]['confirmed_switches'], 0)


if __name__ == '__main__':
    unittest.main()
