import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from combat_review import (compare_rounds, describe_record, filter_events, filter_records,
                           filter_timeline, format_time, round_summary, rounds, sort_records)

RECORDS = [
    {'seq': 3, 'time': 102.0, 'kind': 'rotation', 'round': 0, 'team': 'A', 'slot': 2, 'step': 5,
     'key': 'E', 'reason': '技能或连击', 'e': True, 'q': False, 'cd_e': 0.5, 'cd_q': 12, 'buff': {'atk': 1}},
    {'seq': 1, 'time': 100.0, 'kind': 'state', 'label': '战斗中', 'action': '', 'point': [1, 2]},
    {'seq': 5, 'time': 104.0, 'kind': 'rotation', 'round': 1, 'team': 'A', 'slot': 1, 'step': 2,
     'key': 'Q', 'reason': '输入未确认', 'e': False, 'q': True, 'cd_e': 0, 'cd_q': 15, 'buff': []},
    {'seq': 2, 'time': 101.0, 'kind': 'input', 'move': 'attack', 'label': '战斗中', 'result': 'sent', 'pressed': True},
    {'seq': 4, 'time': 103.0, 'kind': 'rotation', 'round': 0, 'team': 'A', 'slot': 1, 'step': 4,
     'key': 'tap', 'reason': '普攻衔接', 'e': False, 'q': False},
    {'seq': 6, 'time': 105.0, 'kind': 'skill_feedback', 'slot': 2, 'key': 'E',
     'reason': '图标已连续两帧变暗', 'elapsed_ms': 350},
    {'seq': 7, 'time': 106.0, 'kind': 'error', 'message': '测试错误'},
]
SEQ = [r['seq'] for r in RECORDS]


class CombatReviewPureTest(unittest.TestCase):
    def test_sort_records_by_time_then_seq_without_mutation(self):
        self.assertEqual([r['seq'] for r in sort_records(RECORDS)], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual([r['seq'] for r in RECORDS], SEQ)
        same = [{'seq': 2, 'time': 1}, {'seq': 1, 'time': 1}]
        self.assertEqual([r['seq'] for r in sort_records(same)], [1, 2])

    def test_filter_kind_team_round_and_zero_round(self):
        self.assertEqual([r['seq'] for r in filter_records(RECORDS)], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual([r['seq'] for r in filter_records(RECORDS, kind='rotation')], [3, 4, 5])
        self.assertEqual([r['seq'] for r in filter_records(RECORDS, kind=['input', 'error'])], [2, 7])
        self.assertEqual([r['seq'] for r in filter_records(RECORDS, team='A')], [3, 4, 5])
        self.assertEqual(filter_records(RECORDS, team='B'), [])
        self.assertEqual([r['seq'] for r in filter_records(RECORDS, round_no=0)], [3, 4])
        self.assertEqual([r['seq'] for r in filter_records(RECORDS, round=0)], [3, 4])
        self.assertEqual([r['seq'] for r in filter_records(RECORDS, round=1)], [5])
        self.assertEqual([r['seq'] for r in filter_records(RECORDS, kind='rotation', team='A', round_no=0)], [3, 4])
        self.assertEqual(filter_records(RECORDS, round_no=99), [])

    def test_filter_text_aliases_and_purity(self):
        self.assertEqual([r['seq'] for r in filter_records(RECORDS, text='技能 0.5')], [3])
        self.assertEqual([r['seq'] for r in filter_records(RECORDS, keyword='测试')], [7])
        self.assertEqual([r['seq'] for r in filter_records(RECORDS, query='战斗')], [1, 2])
        self.assertEqual([r['seq'] for r in filter_events(RECORDS, kind='input')], [2])
        self.assertEqual([r['seq'] for r in filter_timeline(RECORDS, kind='state')], [1])
        result = filter_records(RECORDS)
        result[0]['label'] = '已修改'
        self.assertEqual(next(r for r in RECORDS if r['seq'] == 1)['label'], '战斗中')
        self.assertEqual([r['seq'] for r in RECORDS], SEQ)

    def test_rounds_and_compare_rounds(self):
        self.assertEqual(rounds(RECORDS), [0, 1])
        summary = round_summary(RECORDS)
        self.assertEqual([s['round'] for s in summary], [0, 1])
        first, second = summary
        self.assertEqual((first['events'], first['e'], first['q']), (2, 1, 0))
        self.assertEqual(first['slots'], [1, 2])
        self.assertEqual(first['steps'], [4, 5])
        self.assertEqual(first['keys'], {'tap': 1, 'E': 1})
        self.assertEqual(first['cd_e'], [0.5])
        self.assertEqual(first['buff'], ['{"atk":1}'])
        self.assertEqual((second['events'], second['e'], second['q']), (1, 0, 1))
        self.assertEqual(second['buff'], [])
        diff = compare_rounds(RECORDS, 0, 1)
        self.assertEqual(diff['left'], first)
        self.assertEqual(diff['right'], second)
        self.assertEqual(diff['delta'], {'events': -1, 'e': -1, 'q': 1})
        self.assertEqual(compare_rounds(RECORDS, 1, 0)['delta'], {'events': 1, 'e': 1, 'q': -1})

    def test_round_stats_actual_sends_and_defense_intent(self):
        rows = [
            {'seq': 1, 'time': 1.0, 'kind': 'rotation', 'round': 0, 'key': 'E', 'sent': True, 'pressed': False, 'e': True, 'q': False},
            {'seq': 2, 'time': 2.0, 'kind': 'rotation', 'round': 0, 'key': 'E', 'sent': False, 'pressed': True, 'e': True, 'q': False},
            {'seq': 3, 'time': 3.0, 'kind': 'rotation', 'round': 0, 'key': 'Q', 'sent': False, 'pressed': False, 'e': False, 'q': True},
            {'seq': 4, 'time': 4.0, 'kind': 'rotation', 'round': 0, 'key': 'guard', 'sent': True, 'pressed': True, 'reason': '防御优先'},
            {'seq': 5, 'time': 5.0, 'kind': 'rotation', 'round': 0, 'key': 'dodge', 'sent': True, 'reason': '防御优先'},
            {'seq': 6, 'time': 6.0, 'kind': 'rotation', 'round': 0, 'key': 'E', 'sent': False, 'pressed': False, 'reason': '输入未确认'},
            {'seq': 7, 'time': 7.0, 'kind': 'rotation', 'round': 0, 'key': 'tap', 'sent': True, 'pressed': True},
            {'seq': 8, 'time': 8.0, 'kind': 'rotation', 'round': 0, 'key': 'pending', 'reason': '等待红光闪避'},
        ]
        info = round_summary(rows)[0]
        self.assertEqual((info['e'], info['q']), (2, 1))
        self.assertEqual(info['sends'], {'E': 2})
        self.assertEqual(info['defense'], 3)
        self.assertEqual(info['defense_keys'], {'guard': 1, 'dodge': 1, 'pending': 1})

    def test_format_time_local_hms_ms(self):
        from datetime import datetime
        ts = 1700000000.123
        local = datetime.fromtimestamp(ts)
        expected = local.strftime('%H:%M:%S.') + f'{local.microsecond // 1000:03d}'
        self.assertEqual(format_time(ts), expected)
        self.assertRegex(format_time(ts), r'^\d{2}:\d{2}:\d{2}\.\d{3}$')
        self.assertEqual(format_time(None), '—')

    def test_dialog_empty_hint_time_and_close_destroy(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from combat_review import CombatReviewDialog, OPEN_DIALOGS, show_review

        class Journal:
            def __init__(self, rows):
                self.rows = rows

            def snapshot(self):
                return [dict(r) for r in self.rows]

        empty = show_review(None, Journal([]))
        self.assertTrue(empty.testAttribute(Qt.WA_DeleteOnClose))
        self.assertIn('暂无', empty.diff.text())
        self.assertNotIn('rotation', empty.diff.text())
        self.assertNotIn('round', empty.diff.text())
        empty.close()
        app.processEvents()
        self.assertEqual(OPEN_DIALOGS, set())

        ts = 1700000000.123
        dialog = CombatReviewDialog([{'seq': 1, 'time': ts, 'kind': 'state', 'label': '战斗中'}], None)
        self.assertEqual(dialog.table.item(0, 0).text(), format_time(ts))
        dialog.close()
        app.processEvents()

    def test_describe_record_chinese_details(self):
        text = describe_record(RECORDS[0])
        for part in ('技能或连击', '按键 E', '槽位 2', '步骤 5', 'E 亮', 'Q 暗', 'E冷却 0.5', 'Q冷却 12', '增益 {"atk":1}'):
            self.assertIn(part, text)
        self.assertEqual(describe_record(RECORDS[3]), 'attack · 战斗中 · 已发送 · 已按下')
        self.assertEqual(describe_record(RECORDS[1]), '战斗中')
        self.assertEqual(describe_record(RECORDS[5]), '2号位 E 图标已连续两帧变暗 · 350 ms')
        self.assertEqual(describe_record(RECORDS[6]), '测试错误')
        self.assertEqual(describe_record({'kind': 'combat_focus', 'background': True, 'enabled': False}), '后台 · 自动战斗暂停')
        self.assertEqual(describe_record({'seq': 9, 'time': 1.0, 'kind': 'custom', 'value': 3}), 'value=3')
        self.assertEqual(describe_record({'kind': 'state'}), '—')


if __name__ == '__main__':
    unittest.main()
