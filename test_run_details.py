import csv
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from run_details import RoomTimer, RunDetails


class Rooms(unittest.TestCase):
    def test_combat_boundary_renewal_and_one_shot_finish(self):
        timer=RoomTimer()
        timer.observe(None,10,entered=True)
        for t in [35,36]:timer.observe(7,t,door=True)
        timer.observe(None,40,entered=True)
        timer.observe(7,45,door=True)
        timer.observe(None,50,entered=True)
        timer.observe(8,71,door=True)
        timer.observe(8,72,door=True)
        timer.observe(7,73)
        self.assertEqual(timer.finish(85),{7:40,8:35})
        self.assertFalse(timer.finish(90))

    def test_skip_unconfirmed_and_battle_does_not_call_ocr(self):
        timer=RoomTimer()
        hotel=SimpleNamespace(stage='',checkout=SimpleNamespace(phase=''),recovery=SimpleNamespace(phase=''))
        reader=Mock()
        timer.sample(hotel,object(),True,reader,1)
        reader.words.assert_not_called()
        timer.observe(9,2)
        self.assertEqual(timer.finish(4),{})

    def test_two_digit_finish(self):
        timer=RoomTimer()
        hotel=SimpleNamespace(stage='finish',checkout=SimpleNamespace(phase=''),recovery=SimpleNamespace(phase=''))
        reader=Mock()
        reader.words.return_value=[('12/12',0,0)]
        for t in [11,12]:timer.sample(hotel,object(),False,reader,t)
        self.assertEqual(timer.finish(24),{12:13})


class Reports(unittest.TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(TemporaryDirectory()))
        self.report=RunDetails(self.folder)

    def test_verified_only_round_trip_and_export(self):
        book=Mock()
        book.statistics.return_value=dict(dungeons={'副本一':2},seconds={'副本一':128,'副本二':21},
                                          materials={'材料甲':4,'材料乙':0},unknown_energy=30)
        self.report.add(book=book,rooms={7:34,8:60})
        saved=RunDetails(self.folder)
        self.assertEqual(self.report.rows,saved.rows)
        self.assertIn('副本二 0 份 · 0分21秒',saved.summary())
        self.assertNotIn('材料乙',saved.summary())
        file=self.folder/'check.csv'
        saved.export(file)
        with file.open(encoding='utf-8-sig',newline='') as f:
            rows=list(csv.reader(f))
        self.assertEqual(len(rows),7)
        self.assertEqual(rows[-1][1:],['旅馆','第 8 间','1','次','60'])

    def test_corrupt_records_cannot_block_or_overwrite(self):
        self.report.path.write_text('[{}]')
        report=RunDetails(self.folder)
        report.add(rooms={2:17})
        self.assertTrue(report.warning)
        self.assertIn('第 2 间',report.summary())
        self.assertEqual(self.report.path.read_text(),'[{}]')

    def test_bounded(self):
        self.report.limit=2
        self.report.add(rooms={5:14,6:22,7:19})
        self.assertEqual(len(self.report.rows),2)
        self.assertNotIn('第 5 间',self.report.summary())
