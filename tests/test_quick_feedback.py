"""Regression checks for one-click task entries and pending queue feedback."""
import gc
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent

import app


class QuickFeedback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = app.QApplication.instance() or app.QApplication([])

    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('app.CONFIG', folder))
        self.enterContext(patch('app.Worker.loop'))
        self.enterContext(patch('app.locate', return_value=0))
        self.enterContext(patch('app.read_only', return_value=False))
        self.enterContext(patch('automation_ui.locate', return_value=0))
        gc.collect()
        self.p = p = app.Panel()
        def dispose():
            p.close()
            p.deleteLater()
            QCoreApplication.sendPostedEvents(p, QEvent.Type.DeferredDelete)
        self.addCleanup(dispose)
        p.timer.stop()
        p.window_monitor.stop()
        self.q = p.suite
        self.daily = self.enterContext(patch.object(p.daily, 'begin', return_value=True))
        self.coffee = self.enterContext(patch.object(p.coffee, 'start'))

    def boundary(self, order):
        j = self.q.j
        j.order = list(order)
        j.begin()
        j.dispatch()
        j.advance()
        self.assertEqual(j.active, '')
        self.assertEqual(j.pending, list(order[1:]))
        return j.path.read_bytes()

    def test_paid_quick_daily_without_queue_stays_manual(self):
        p = self.p
        p.tasks.select('daily')
        self.assertTrue(p.daily_uses_items())
        path = self.q.j.path
        with patch.object(p, 'switchTo') as switch:
            p.tasks.quick['daily'].click()
            self.qt.processEvents()
            switch.assert_not_called()
        self.daily.assert_not_called()
        self.assertFalse(p.entering)
        self.assertIn('核对预算', p.daily_status.text())
        self.assertIs(p.content.currentWidget(), p.tasks)
        self.assertFalse(path.exists())

    def test_free_quick_daily_without_queue_still_starts(self):
        p = self.p
        p.daily_rewards.setChecked(False)
        p.daily_spend.setChecked(False)
        p.daily_exit.setChecked(False)
        self.assertFalse(p.daily_uses_items())
        p.tasks.quick['daily'].click()
        self.qt.processEvents()
        self.daily.assert_called_once()
        self.assertTrue(p.entering)
        p.entry_done('模拟结束')
        self.assertFalse(p.entering)

    def test_pending_queue_blocks_quick_and_detail_daily_without_navigation(self):
        p, q = self.p, self.q
        original = self.boundary(['coffee', 'daily'])
        p.tasks.select('daily')
        with patch.object(p, 'switchTo') as switch:
            p.tasks.quick['daily'].click()
            self.qt.processEvents()
            switch.assert_not_called()
        self.daily.assert_not_called()
        self.assertFalse(p.entering)
        self.assertIn('运行与恢复', p.daily_status.text())
        self.assertIn('运行与恢复', p.status.text())
        self.assertIs(p.content.currentWidget(), p.tasks)
        self.assertEqual(q.j.pending, ['daily'])
        self.assertEqual(q.j.path.read_bytes(), original)
        self.assertIsNone(q.j.accounts.pending)

        # A free daily detail action follows the same blocked path.
        p.daily_rewards.setChecked(False)
        p.daily_spend.setChecked(False)
        p.daily_exit.setChecked(False)
        self.assertFalse(p.daily_uses_items())
        with patch.object(p, 'switchTo') as switch:
            p.daily_go.click()
            self.qt.processEvents()
            switch.assert_not_called()
        self.daily.assert_not_called()
        self.assertIn('运行与恢复', p.daily_status.text())
        self.assertEqual(q.j.path.read_bytes(), original)

    def test_pending_queue_active_other_task_blocks_manual_entry(self):
        p, q = self.p, self.q
        q.j.order = ['coffee', 'daily']
        q.j.begin()
        q.j.dispatch()
        original = q.j.path.read_bytes()
        p.tasks.select('daily')
        with patch.object(p, 'switchTo') as switch:
            p.tasks.quick['daily'].click()
            self.qt.processEvents()
            switch.assert_not_called()
        self.daily.assert_not_called()
        self.assertFalse(p.entering)
        self.assertIn('运行与恢复', p.daily_status.text())
        self.assertEqual(q.j.pending, ['coffee', 'daily'])
        self.assertEqual(q.j.active, 'coffee')
        self.assertEqual(q.j.path.read_bytes(), original)

    def test_pending_queue_vine_quick_explains_without_leaving_page(self):
        p, q = self.p, self.q
        q.j.order = ['vine', 'coffee']
        q.j.begin()
        q.j.dispatch()
        original = q.j.path.read_bytes()
        p.vine_claim.setChecked(True)
        with patch.object(p, 'switchTo') as switch:
            p.tasks.quick['vine'].click()
            self.qt.processEvents()
            switch.assert_not_called()
        self.coffee.assert_not_called()
        self.assertFalse(p.brewing or p.vine_active)
        self.assertIn('运行与恢复', p.vine_status.text())
        self.assertIn('红藤秘弈未启动', p.status.text())
        self.assertNotIn('已开启领奖', p.vine_status.text())
        self.assertEqual(q.j.path.read_bytes(), original)

    def test_pending_queue_coffee_quick_with_claim_explains_reason(self):
        p, q = self.p, self.q
        q.j.order = ['coffee', 'daily']
        q.j.begin()
        q.j.dispatch()
        original = q.j.path.read_bytes()
        p.cafe_claim.setChecked(True)
        with patch.object(p, 'switchTo') as switch:
            p.tasks.quick['coffee'].click()
            self.qt.processEvents()
            switch.assert_not_called()
        self.coffee.assert_not_called()
        self.assertFalse(p.brewing)
        self.assertIn('运行与恢复', p.fee_hint.text())
        self.assertIn('运行与恢复', p.status.text())
        self.assertEqual(q.j.path.read_bytes(), original)

    def test_pending_queue_hotel_quick_does_not_start_other_task(self):
        p, q = self.p, self.q
        original = self.boundary(['coffee', 'hotel'])
        with patch.object(p, 'switchTo') as switch:
            p.tasks.quick['hotel'].click()
            self.qt.processEvents()
            switch.assert_not_called()
        self.assertFalse(p.hotel_active or p.running)
        self.assertFalse(p.worker.cfg['hotel'])
        self.assertIn('运行与恢复', p.hotel_status.text())
        self.assertIn('希尔伯特旅馆未启动', p.status.text())
        self.assertEqual(q.j.path.read_bytes(), original)

    def test_other_pending_task_does_not_mask_normal_budget_hint(self):
        p, q = self.p, self.q
        original = self.boundary(['coffee', 'hotel'])
        self.assertEqual(q.j.pending, ['hotel'])
        p.tasks.select('daily')
        with patch.object(p, 'switchTo') as switch:
            p.tasks.quick['daily'].click()
            self.qt.processEvents()
            switch.assert_not_called()
        self.daily.assert_not_called()
        self.assertFalse(p.entering)
        self.assertIn('核对预算', p.daily_status.text())
        self.assertEqual(q.j.path.read_bytes(), original)

    def test_pending_spend_or_broken_queue_reason_precedes_budget_hint(self):
        p, q = self.p, self.q
        q.j.order = ['daily']
        q.j.begin()
        q.j.dispatch()
        ledger = q.j.accounts.open('daily', {'energy': 30})
        ledger.reserve('energy', 30)
        original = q.j.path.read_bytes()
        p.tasks.select('daily')
        with patch.object(p, 'switchTo') as switch:
            p.tasks.quick['daily'].click()
            self.qt.processEvents()
            switch.assert_not_called()
        self.daily.assert_not_called()
        self.assertIn('资源与账单', p.daily_status.text())
        self.assertNotIn('核对预算', p.daily_status.text())
        self.assertEqual(q.j.accounts.pending, ('daily', 'energy', 30))
        self.assertEqual(q.j.path.read_bytes(), original)
        self.assertIs(p.content.currentWidget(), p.tasks)

        q.j.blocked = True
        with patch.object(p, 'switchTo') as switch:
            p.tasks.quick['daily'].click()
            self.qt.processEvents()
            switch.assert_not_called()
        self.daily.assert_not_called()
        self.assertIn('queue.json', p.daily_status.text())
        self.assertEqual(q.j.accounts.pending, ('daily', 'energy', 30))
        self.assertIs(p.content.currentWidget(), p.tasks)


if __name__ == '__main__':
    unittest.main()
