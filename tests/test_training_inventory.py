"""Offline bag, receipt and weekly rollover tests. No client or input required."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch

import numpy as np

from daily import Ledger
from daily_vision import Bill,Plan,reward_amounts
from silver_match import ITEMS
from training_goals import TrainingGoals
import training_inventory as bag
from tests import test_training_batch

ITEM='11720001'
OTHER='11730001'


class Bag(TestCase):
    def setUp(self):
        self.img=np.zeros((720,1280,3),np.uint8)
        self.img[174:180,72:78]=220
        self.img[92:179,29:35]=self.img[92:179,117:123]=220
        self.reader=Mock()
        self.count=10
        self.label='养成材料'
        def words(img,x,y,*args):
            if x==0:return [('背包',85,32),(self.label,106,52)]
            if x==22:return [('10',76,178),('10',172,177),('999',76,640)]
            if x==133:return [('1',172,178)]
            if x==925:return [(ITEMS[ITEM],1020,107),('×10',956,207)]
            return [(str(self.count),76,177)]
        self.reader.words.side_effect=words
        self.enterContext(patch('training_inventory.dv.has',return_value=True))

    def test_grid_detail_and_stack_must_match(self):
        self.assertEqual(bag.slots(self.img,self.reader),((76,135),))
        self.assertEqual(bag.selected(self.img,self.reader,(76,135)),(ITEM,10))
        self.count=12
        self.assertEqual(bag.selected(self.img,self.reader,(76,135)),())
        self.assertIsNone(bag.selected(self.img,self.reader,(172,135)))
        for self.label in ('贵重物','消耗品','合成','出售'):
            self.assertIsNone(bag.slots(self.img,self.reader))
            self.assertIsNone(bag.selected(self.img,self.reader,(76,135)))

    def test_only_select_known_slots_stop_when_done(self):
        route=Mock(reader=self.reader)
        route.frame.return_value=self.img
        route.stable.side_effect=[((76,135),(172,135),(268,135)),(ITEM,10),(OTHER,20)]
        result=bag.scan_inventory(route,[ITEM,OTHER])
        self.assertEqual(result,{ITEM:10,OTHER:20})
        route.send.assert_called_once()
        self.assertEqual(route.send.call_args.args,('click',(172,135)))
        verify=route.send.call_args.kwargs['hotel_button']
        self.assertEqual(verify(self.img),(172,135))
        moved=self.img.copy()
        moved[114:156,151:193]=150
        self.assertIsNone(verify(moved))
        self.label='消耗品'
        self.assertIsNone(verify(self.img))
        route.click.assert_not_called()

    def test_uid_mismatch_never_opens_menu(self):
        route=Mock()
        def stable(read,reason):
            if not read(self.img):raise RuntimeError(reason)
        route.stable.side_effect=stable
        with patch('daily_vision.navigation',return_value='world'),patch('account_switch.read_uid',return_value='1000000002'):
            with self.assertRaises(RuntimeError):bag.world_scan(route,[ITEM],'1000000001')
        route.menu.assert_not_called()

    def test_cancelled_probe_cannot_start_capture(self):
        from worker import Worker
        worker=Worker()
        worker.inventory_scanning=True
        version=worker.version
        worker.cancel_setup()
        with patch('daily.Route') as route,patch('screen.locate') as locate:
            self.assertEqual(bag.probe(worker,42,(ITEM,),version),{})
        route.assert_not_called()
        locate.assert_not_called()

    def test_worker_releases_scan_flag_and_reports_failure_once(self):
        from worker import Worker
        worker=Worker()
        worker.inventory_scanning=True
        worker.inventory_items=(ITEM,)
        worker.probe='inventory_scan'
        reports=[]
        worker.inventory.connect(reports.append)
        with (patch('worker.Capture'),patch('worker.w') as win,patch('worker.is_game',return_value=True),
              patch('worker.read_only',return_value=False),patch('worker.locate',return_value=42),
              patch.object(bag,'probe',side_effect=RuntimeError('中止')) as scan,
              patch.object(worker.exit,'wait',side_effect=lambda _:bool(reports))):
            win.IsIconic.return_value=False
            worker.loop()
        self.assertEqual(reports,[{}])
        self.assertFalse(worker.inventory_scanning)
        scan.assert_called_once_with(worker,42,(ITEM,),0)

    def test_receipt_split_names_and_adjacent_counts(self):
        self.reader.words.side_effect=None
        self.reader.words.return_value=[(ITEMS[ITEM],370,330),('×6',447,330),('×2',410,227)]
        self.assertEqual(reward_amounts(self.reader,self.img,[ITEM]),{ITEM:6})
        self.reader.words.return_value.append(('×4',482,330))
        self.assertEqual(reward_amounts(self.reader,self.img,[ITEM]),{})


class Training(TestCase):
    setUp=test_training_batch.Materials.setUp
    route=test_training_batch.Materials.route
    save=test_training_batch.Materials.save

    def test_automatic_inventory_shrinks_plan_and_checks_real_gain(self):
        self.goals.auto_scan=True
        self.add('燃烧实验',target=10,drop=1,remaining=7,item=ITEM)
        r=self.route()
        with patch.object(bag,'world_scan',side_effect=[{ITEM:8},{ITEM:12}]) as scan:
            r.execute()
        self.assertEqual(scan.call_count,2)
        self.assertEqual(self.claims,[('燃烧实验',2)])
        self.assertEqual(r.book.statistics()['materials'],{ITEMS[ITEM]:4})
        saved=self.save(r)
        self.assertTrue(saved.auto_scan)
        self.assertEqual(saved.goals[0].actual,12)
        self.assertFalse(saved.needs_recheck)
        self.assertIn('库存变化 +4',saved.drop_report)

    def test_incomplete_bag_never_assumes_zero_or_adds_spending(self):
        self.goals.auto_scan=True
        self.add('燃烧实验',target=10,actual=3,remaining=7,item=ITEM)
        r=self.route()
        with patch.object(bag,'world_scan',return_value={}):r.execute()
        self.assertFalse(self.claims)
        self.assertEqual(self.save(r).goals[0].actual,3)

    def test_disagreement_with_receipt_requires_review(self):
        self.goals.auto_scan=True
        self.add('燃烧实验',target=10,remaining=7,item=ITEM)
        r=self.route()
        p=r.book.training
        p.before={ITEM:8}
        r.book.reserve(Bill(240,30,2,2))
        r.book.settle((30,2),amounts={ITEM:7})
        p.after={ITEM:11}
        self.assertEqual(r.book.statistics()['materials'],{})
        saved=self.save(r)
        self.assertTrue(saved.needs_recheck)
        self.assertIn('不一致',saved.drop_report)
        self.assertEqual(saved.goals[0].actual,11)

    def test_new_week_probes_game_before_restoring_shared_quota(self):
        self.add('告别与焚毁',target=3,remaining=0)
        self.add('永恒与瞬息',target=2)
        self.goals.quota_week='2023-05-01'
        self.goals.save()
        r=self.route()
        self.assertTrue(r.plan.training.refresh_weekly)
        with self.assertRaisesRegex(RuntimeError,'跨周'):r.book.reserve(Bill(240,60,1,1))
        self.assertEqual(TrainingGoals(None,self.folder).goals[0].remaining,0)
        r.book.check_weekly(2)
        r.book.reserve(Bill(240,60,1,1))
        r.book.settle((60,1))
        saved=self.save(r)
        self.assertEqual([g.remaining for g in saved.goals],[1,1])
        self.assertFalse(saved._batch(180).refresh_weekly)

    def test_rollover_without_reading_preserves_zero(self):
        self.add('告别与焚毁',target=2,remaining=0)
        self.goals.quota_week='2023-05-01'
        saved=self.save(self.route())
        self.assertEqual(saved.goals[0].remaining,0)
        self.assertTrue(saved._batch(180).refresh_weekly)

    def test_stats_are_per_run_only_and_do_not_include_unknown_fights(self):
        plan=Plan(group='潜质探索',name='燃烧实验',budget=120)
        b=Ledger(plan)
        with patch('daily.time.monotonic',side_effect=[10.,14.5,25.,31.8]):
            with b.timing():
                b.reserve(Bill(240,30,2,2))
                b.settle((30,2),amounts={ITEM:5,OTHER:-1})
            with b.timing():pass
        b.reserve(Bill(180,30,1,1))
        b.settle((30,1),amounts={ITEM:99},verified=False)
        self.assertEqual(b.statistics(),dict(dungeons={'燃烧实验':2},materials={ITEMS[ITEM]:5},
                                             seconds={'燃烧实验':11},unknown_energy=30))
        b.statistics()['dungeons'].clear()
        self.assertEqual(b.statistics()['dungeons'],{'燃烧实验':2})
        self.assertEqual(Ledger(plan).statistics()['dungeons'],{})


class InventoryUI(TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt=QApplication.instance() or QApplication([])

    def test_batch_review_does_not_import_other_accounts_or_clear_pending(self):
        worker=SimpleNamespace(live=False,preparing=False,probe=False)
        g=TrainingGoals(SimpleNamespace(worker=worker),Path(self.enterContext(TemporaryDirectory())))
        g.add_goal('燃烧实验',item=ITEM,actual=3,target=10)
        g.page
        g.needs_recheck=True
        g.read_all.click()
        self.assertEqual(worker.probe,'inventory_scan')
        g.page.setEnabled(False)
        g.preview_inventory({ITEM:7,OTHER:42})
        g.page.setEnabled(True)
        self.assertEqual(g.goals[0].actual,3)
        g.use_count.click()
        self.assertEqual([goal.actual for goal in g.goals],[7])
        self.assertTrue(g.needs_recheck)
        g.account_uid='1000000001'
        self.assertTrue(all(not button.isEnabled() for button in (g.read_one,g.read_all,g.read_weekly)))
        g.preview_inventory({ITEM:8})
        g._use_count()
        self.assertEqual(g.goals[0].actual,7)
