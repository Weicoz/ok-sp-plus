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


class SprintRooms(unittest.TestCase):
    def setUp(self):
        self.timer=RoomTimer()
        self.sprint=SimpleNamespace(phase='room',done=0,owned=True,assigned=(1,12),fought=False)
        self.hotel=SimpleNamespace(stage='',sprint=self.sprint,
             route=SimpleNamespace(background=True,confirmed_room=None,observed_floor=None),
             recovery=SimpleNamespace(phase=''),checkout=SimpleNamespace(phase=''))
        self.reader=Mock()

    def sample(self,t,phase='room',stage='',battle=False):
        self.sprint.phase=phase
        self.hotel.stage=stage
        self.timer.sample(self.hotel,object(),battle,self.reader,t)
        self.reader.words.assert_not_called()

    def test_two_weekly_runs_accumulate_without_hall_or_summary_time(self):
        for i,start in enumerate((10,150)):
            self.sprint.done=i
            self.sprint.fought=False
            self.sample(start-3,'entry','lobby')
            self.sample(start-2,stage='start')
            self.sprint.fought=True
            self.sample(start,battle=True)
            self.sample(start+10,battle=True)
            self.sample(start+13,stage='cards')
            self.sample(start+15,stage='sprint')
            self.sample(start+22,'paused','sprint')
            self.sample(start+90,'score','lobby')
        rooms=self.timer.finish(9999)
        self.assertEqual(rooms,{1:30})
        self.assertEqual(rooms.visits,{1:2})
        self.assertFalse(self.timer.finish(10000))
        with TemporaryDirectory() as folder:
            report=RunDetails(Path(folder))
            report.add(rooms=rooms)
            self.assertEqual(report.rows[0][1:],['旅馆','第 1 间',2,30])

    def test_new_receipt_cuts_gap_even_if_hall_frames_missed(self):
        self.sprint.fought=True
        for i in range(2):
            self.sprint.done=i
            self.sample(100*i+1,battle=True)
            self.sample(100*i+4,battle=True)
        self.assertEqual(self.timer.finish(500),{1:6})

    def test_renewal_and_same_number_in_new_stay(self):
        for i,start in enumerate((1,200)):
            self.sprint.done=i
            self.sprint.fought=True
            self.sprint.assigned=(1,12)
            self.sample(start,battle=True)
            self.sample(start+6,battle=True)
            self.hotel.recovery.phase='renew'
            self.sample(start+8)
            self.hotel.recovery.phase=''
            self.sample(start+70,battle=True)
            self.sample(start+73,battle=True)
            self.sprint.assigned=None
            self.sprint.fought=False
            self.sample(start+75,battle=True)
            self.sprint.assigned=(5,12)
            self.sprint.fought=True
            self.sample(start+76,battle=True)
            self.sample(start+85,stage='sprint')
        rooms=self.timer.finish(555)
        self.assertEqual(rooms,{1:18,5:20})
        self.assertEqual(rooms.visits,{1:2,5:2})

    def test_entry_without_combat_is_not_a_completed_visit(self):
        self.sample(0,stage='approach')
        self.sample(2,stage='start')
        self.sample(3,battle=True)  # A single unconfirmed HUD is insufficient.
        self.sample(5,'entry','lobby')
        self.assertEqual(self.timer.finish(50),{})

    def test_door_shop_and_immediate_elite_battle_are_separate(self):
        self.hotel.route.confirmed_room=(4,12)
        self.hotel.route.observed_floor=4
        self.sample(4,stage='shop_exit')
        self.sample(7,stage='shop_exit')
        self.sprint.assigned=None
        self.sample(10,battle=True)
        self.sprint.assigned=(5,12)
        self.sprint.fought=True
        self.sample(11,battle=True)
        self.sample(28,stage='sprint')
        self.assertEqual(self.timer.finish(900),{4:3,5:18})

    def test_mock_sprint_preserves_full_mode(self):
        self.hotel.sprint=Mock()
        self.hotel.stage='doors'
        self.hotel.route.observed_floor=4
        for t in (1,2):self.timer.sample(self.hotel,object(),False,self.reader,t)
        self.assertEqual(self.timer.finish(31),{4:30})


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
