"""Read-only OCR, receipt and persistence checks. No game window needed."""
import csv
from dataclasses import asdict,replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from hotel_stats import energy_meter,StayMeter,Receipt,SprintHistory,TIERS
from run_details import RunDetails


class Meter(unittest.TestCase):
    def setUp(self):
        self.img=object()
        self.rows=[]
        self.m=StayMeter()
        self.s=SimpleNamespace(mode='weekly',context=(TIERS[0],4),done=0,
                               before=(100,3000),registered_at=100.)

    def words(self,img,x,y,w,h,threshold,scale):
        self.assertIs(img,self.img)
        self.assertEqual((x,y,w,h),(991,16,1256,65))
        self.assertGreaterEqual(threshold,.90)
        return self.rows

    def read(self,text,now,page='hall',x=1151,y=40):
        self.rows=[(text,x,y)]
        self.m.sample(self,self.img,page,now)

    def pair(self,text,now,page='hall'):
        self.read(text,now,page)
        self.read(text,now+.5,page)

    def test_fraction_only_in_verified_region(self):
        for word,n in [('精力 ２４０／２４０',240),('体力 0/240+',0),('17/240',17)]:
            with self.subTest(word=word):
                self.rows=[(word,1142,33),('规则说明',1210,43)]
                self.assertEqual(energy_meter(self,self.img),(n,1142,33))
        for word in ['241/240','01/240','1/3000','6/12','40/350','150','-3/240',
                     '150/2400','145/240 +60','精力上限240/240','会员135/240','规则说明']:
            self.rows=[(word,1142,42)]
            self.assertIsNone(energy_meter(self,self.img),word)
        for x,y in [(600,40),(999,42),(1150,66)]:
            self.rows=[('200/240',x,y)]
            self.assertIsNone(energy_meter(self,self.img))
        self.rows=[('46/240',1142,42),('46/240',1144,43)]
        self.assertIsNone(energy_meter(self,self.img))
        self.assertIsNone(energy_meter(None,self.img))

    def test_ocr_failure_does_not_invent_a_zero(self):
        with patch.object(self,'words',side_effect=RuntimeError):
            self.m.sample(self,self.img,'tier',80)
        self.assertEqual(self.m.current,{})

    def test_requires_time_amount_position_and_page(self):
        self.read('5/240',91)
        self.read('5/240',91)
        self.read('5/240',94)
        self.read('6/240',95)
        self.read('6/240',96,x=1158)
        self.read('6/240',97,'tier')
        self.assertFalse(self.m.current)
        self.read('6/240',98,'tier')
        self.assertEqual(self.m.current['tier'],(6,98))
        self.read('规则说明',99,'tier')
        self.assertFalse(self.m.current)

    def test_page_mismatch_or_stale_not_used(self):
        for page,t1,t2 in [('tier',90,110),('hall',-5,110),('hall',90,105)]:
            with self.subTest(case=(page,t1,t2)):
                self.m=StayMeter()
                self.m.observe(True,80)
                self.pair('210/240',t1)
                self.m.registered(100)
                self.pair('150/240',t2,page)
                r=self.m.close(self.s,150,139)
                self.assertEqual((r.start_energy,r.end_energy,r.source),(None,None,''))
                self.assertFalse(r.decreased)

    def test_series_reset_does_not_reuse_previous_stay_as_end_reading(self):
        self.m.observe(True,90)
        self.pair('40/240',95,'tier')
        self.m.registered(100)
        self.pair('41/240',119,'tier')
        self.m.recoveries=2
        self.m.unstuck_attempts=1
        r=self.m.close(self.s,150,120)
        self.assertEqual((r.stay_ms,r.elapsed_ms,r.recoveries,r.display),(20000,30000,2,'background'))
        self.assertEqual(r.unstuck_attempts,1)
        self.assertEqual((r.source,r.start_energy,r.end_energy),('tier',40,41))
        self.m.observe(False,121)
        self.m.registered(131)
        self.s.registered_at=131
        self.s.before=(150,3000)
        self.s.done+=1
        r=self.m.close(self.s,200,140)
        self.assertEqual((r.stay_ms,r.elapsed_ms,r.recoveries,r.display),(9000,20000,0,'foreground'))
        self.assertEqual(r.unstuck_attempts,0)
        self.assertEqual((r.source,r.number,r.gained),('',2,50))


class History(unittest.TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(TemporaryDirectory()))
        self.r=Receipt(1798300000,'weekly','background',TIERS[0],4,1,100,150,3000,
                       60000,45000,1)
        self.h=SprintHistory(self.folder)

    def test_validation_rejects_inconsistent_fields_and_unsafe_csv(self):
        for kw in [dict(mode='full'),dict(display='stale'),dict(tier='=SUM(A1)'),
                   dict(number=True),dict(at=0),dict(before=170),dict(after=3500),
                   dict(stay_ms=-1),dict(elapsed_ms=44444),dict(recoveries=-1),
                   dict(unstuck_attempts=-1),dict(unstuck_attempts=True),
                   dict(unstuck_attempts=13),dict(unstuck_attempts='1'),
                   dict(source='hall'),dict(end_energy=0),
                   dict(source='tier',start_energy=0,end_energy=241)]:
            with self.assertRaises(ValueError,msg=kw):replace(self.r,**kw)

    def test_legacy_receipts_keep_unknown_attempts_separate_from_zero(self):
        old=asdict(self.r)
        old.pop('unstuck_attempts')
        self.h.path.write_text(json.dumps([old]),encoding='utf8')
        history=SprintHistory(self.folder)
        self.assertFalse(history.warning)
        self.assertEqual(history.rows,[self.r])
        self.assertIn('复位尝试未记录',history.summary())
        history.add(replace(self.r,number=2,unstuck_attempts=0))
        history.add(replace(self.r,number=3,unstuck_attempts=2,recoveries=0))
        saved=SprintHistory(self.folder)
        self.assertEqual([r.unstuck_attempts for r in saved.rows],[None,0,2])
        self.assertIn('复位尝试 2 次（已记录 2/3 局） · 卡门恢复 2 次（保留/续订）',saved.summary())
        path=self.folder/'history.csv'
        saved.export(path)
        with path.open(encoding='utf-8-sig',newline='') as output:
            rows=list(csv.DictReader(output))
        self.assertEqual([r['卡门恢复次数'] for r in rows],['1','1','0'])
        self.assertEqual([r['复位尝试次数'] for r in rows],['','0','2'])

    def test_totals_use_wall_time_include_no_gain_and_isolate_modes(self):
        d=RunDetails(self.folder)
        d.add(rooms={1:22},sprint=self.r)
        d.add(sprint=replace(self.r,number=2,after=100,elapsed_ms=90000))
        d.add(sprint=replace(self.r,mode='elite',display='foreground',after=300))
        d.add(sprint=replace(self.r,display='mixed',source='hall',start_energy=200,end_energy=140))
        check=RunDetails(self.folder)
        summary=check.summary()
        self.assertIn('第 1 间 1 次',summary)
        self.assertIn('首房周常 · 后台　2 局 · +50 · 20.0 功绩/分钟',summary)
        self.assertIn('四层速刷 · 前台　1 局 · +200 · 200.0 功绩/分钟',summary)
        self.assertIn('首房周常 · 中途切窗',summary)
        self.assertIn('精力已核实 1/1 局 · 下降 1 局',summary)
        self.assertEqual(check.sprints.rows,d.sprints.rows)

    def test_csv_distinguishes_zero_delta_missing_and_drop(self):
        self.h.add(self.r)
        self.h.add(replace(self.r,source='tier',start_energy=0,end_energy=0))
        self.h.add(replace(self.r,source='hall',start_energy=120,end_energy=60))
        path=self.folder/'out.csv'
        self.h.export(path)
        with path.open(encoding='utf-8-sig',newline='') as output:
            rows=list(csv.DictReader(output))
        self.assertEqual([r['精力净变化'] for r in rows],['','0','-60'])
        self.assertEqual([r['结算状态'] for r in rows],['已到账','已到账','精力下降'])
        self.assertEqual([r['精力来源'] for r in rows],['未核实','层级页','大厅'])
        self.assertEqual(rows[-1]['每分钟功绩'],'50.0')

    def test_corrupt_records_are_preserved(self):
        for content in ['[{"x":1}]','{','[null]','{}',' '*1048577]:
            self.h.path.write_text(content,encoding='utf8')
            h=SprintHistory(self.folder)
            self.assertTrue(h.warning)
            h.add(self.r)
            self.assertEqual(h.rows,[self.r])
            self.assertEqual(h.path.read_text(encoding='utf8'),content)

    def test_bounded_history_and_write_failure_do_not_break_reporting(self):
        self.h.limit=2
        for i in range(1,5):self.h.add(replace(self.r,number=i))
        self.assertEqual([x.number for x in SprintHistory(self.folder).rows],[3,4])
        with patch('hotel_stats.atomic_write_text',side_effect=OSError):
            self.h.add(replace(self.r,number=5))
        self.assertIn('保存失败',self.h.summary())
        self.assertEqual(self.h.rows[-1].number,5)
        self.assertEqual(SprintHistory(self.folder).rows[-1].number,4)
