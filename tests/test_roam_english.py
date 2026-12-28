"""English City Roaming parsing only; synthetic OCR and HUD assets, no input."""
import unittest
from unittest.mock import Mock,patch
import numpy as np
import daily_roam as roam
import daily_vision as dv


OTHER=('Login','Unleash your Ultimate 3 times.','Give 1 gifts to any character.',
       "Clear Hilbert's Hotel 1 time.")


class EnglishRoam(unittest.TestCase):
    def test_fragmented_claim_stocks_needs_new_complete_read_and_vertical_progress(self):
        fragments=[('Claim',384,485),('Stocks',426,485),('times.',477,485)]
        with (patch.object(dv,'scene',return_value='roam'),
              patch.object(dv,'collected',return_value=False),
              patch.object(roam,'_activity_score',return_value=0)):
            for text,y,expected in [('ClaimStocks1times.',532,{'estate':0}),
                                    ('ClaimStocks1times.',540,{}),
                                    ('ClaimStockstimes.',532,{}),
                                    ('ClaimStocks2times.',532,{})]:
                reader=Mock()
                reader.words.side_effect=[fragments+[('Progress0/1',423,y)],[(text,430,484)]]
                self.assertEqual(dict(roam.tasks(None,reader).entries),expected)

    def test_only_measured_english_task_phrases_map_to_roam_targets(self):
        rows=[('Spend a total of 150 Vitality.',433,335),('Progress 0/150',417,383),
              ('Claim Stocks 1 times.',435,445),('Progress 0/1',410,493)]
        y=563
        for name in OTHER:
            rows.extend([(name,425,y),('Progress 0/1',410,y+48)])
            y+=110
        page=roam.parse_rows(80,rows,[])
        self.assertEqual(dict(page.entries),dict(energy=0,estate=0))
        for name in OTHER:
            self.assertIsNone(roam._target(name))
        self.assertEqual(roam._target('Spend a total of 150 Vitality.')[0],'energy')
        self.assertEqual(roam._target('Claim Stocks 1 times.'),('estate',1))

    def test_english_progress_is_exact_and_cannot_borrow_another_total(self):
        base=[('Spend a total of 150 Vitality.',433,335),
              ('Claim Stocks 1 times.',435,445)]
        for progress,expected in (
                (('Progress 0/150',417,383),dict(energy=0)),
                (('progress 0 / 150',417,383),dict(energy=0)),
                (('Progress 151/150',417,383),dict()),
                (('Progress 150/151',417,383),dict()),
                (('Progress 0/150 extra',417,383),dict()),
                (('Progress',417,383),dict())):
            rows=base[:1]+[progress]
            self.assertEqual(dict(roam.parse_rows(0,rows,[]).entries),expected,progress)
        # Wrong totals and fragments must not join into a progress row.
        rows=base+[('Progress 0/150',417,493),('Progress 0/1',417,383)]
        self.assertFalse(dict(roam.parse_rows(0,rows,[]).entries))
        rows=[base[0],('Progress 0/1',417,383)]
        self.assertFalse(dict(roam.parse_rows(0,rows,[]).entries))
        rows=[base[0],('Progress',417,383),('0/150',417,384)]
        self.assertFalse(dict(roam.parse_rows(0,rows,[]).entries))

    def test_english_claim_and_in_progress_are_not_go_buttons(self):
        rows=[('使用任意1个消耗品',435,445),('进度0/1',417,493)]
        page=roam.parse_rows(80,rows,[('Go',1028,460)])
        self.assertEqual(page.go,(1028,460))
        for label in ('Claim','In Progress','Claim All','Go To','前往中',''):
            self.assertFalse(roam.parse_rows(80,rows,[(label,1028,460)]).go,label)
        rows=[('Spend a total of 150 Vitality.',433,335),('Progress 0/150',417,383),
              ('Claim Stocks 1 times.',435,445),('Progress 0/1',410,493)]
        page=roam.parse_rows(80,rows,[('Claim',1028,358),('Go',1028,358)])
        self.assertEqual(dict(page.entries),dict(energy=0,estate=0))
        self.assertFalse(page.go)
        # Unmeasured English 'item' phrases must never create the item target.
        rows=[('Spend a total of 150 Vitality.',433,225),('Progress 0/150',417,273),
              ('Use any 1 consumable',435,335),('Progress 0/1',417,383)]
        page=roam.parse_rows(80,rows,[('Go',1028,358)])
        self.assertEqual(dict(page.entries),dict(energy=0))
        self.assertFalse(page.go)

    def test_english_task_list_parses_without_extra_button_read(self):
        rows=[('Claim Stocks 1 times.',435,335),('Progress 0/1',410,383),
              ('Unleash your Ultimate 3 times.',430,445),('Progress 0/1',410,493),
              ('Spend a total of 150 Vitality.',433,555)]
        reader=Mock()
        reader.words.side_effect=[[('80',255,543)],rows]
        with patch.object(dv,'scene',return_value='roam'),patch.object(dv,'collected',return_value=False):
            page=roam.tasks(None,reader)
        self.assertEqual(page.score,80)
        self.assertEqual(dict(page.entries),dict(estate=0))
        self.assertFalse(page.go)
        self.assertEqual(reader.words.call_count,2)

    def test_city_roaming_title_fallback_accepts_exact_english_only(self):
        tiers=[('City Roaming',262,159),('100',270,227),('80',269,285),
               ('60',269,344),('40',269,401),('20',269,458)]
        reader=Mock()
        with patch.object(dv,'scene',return_value='roam'),patch.object(dv,'collected',return_value=False):
            reader.words.side_effect=[[],tiers+[('0',249,543)],[]]
            self.assertEqual(roam.tasks(None,reader).score,0)
            for title in ('City Roam','City','Roaming'):
                bad=[(title,262,159)]+tiers[1:]+[('0',249,543)]
                reader.words.side_effect=[[],bad]
                self.assertEqual(roam.tasks(None,reader).score,-1,title)

    def test_english_finished_claim_requires_equal_positive_progress(self):
        a=np.zeros((720,1280,3),np.uint8)
        for key in ('roam','todo','levels','roam_pts','roam_claim'):
            x,y=dv.T['xy_'+key]
            t=dv.T[key]
            h,w=t.shape
            a[y:y+h,x:x+w]=t[:,:,None]
        reader=Mock()
        reader.words.return_value=[('Login',397,223),('Progress 1/1',408,271)]
        self.assertEqual(roam.finished_task(a,reader),('Login',1028,244))
        reader.words.return_value=[('Claim Stocks 1 times.',435,223),('Progress 1/1',408,271)]
        self.assertEqual(roam.finished_task(a,reader),('Claim Stocks 1 times.',1028,244))
        for value in ('Progress 0/1','Progress 1/150','Progress 120/150','Progress 1/1 extra','1/1'):
            reader.words.return_value=[('Login',397,223),(value,408,271)]
            self.assertIsNone(roam.finished_task(a,reader),value)

    def test_english_rows_keep_noise_tolerance_but_detect_task_changes(self):
        a=roam.parse_rows(20,[('Login',413,224),('Spend a total of 150 Vitality.',433,335),
                              ('Progress 30/150',417,383)],[])
        b=roam.parse_rows(20,[('Logi',413,225),('spend a total of 150 vitality.',434,338),
                              ('Progress 30/150',417,385)],[])
        self.assertTrue(roam.same_tasks(a,b))
        self.assertFalse(roam.same_tasks(a,roam.Tasks(40,b.entries,(),b.position)))
        self.assertFalse(roam.same_tasks(a,roam.Tasks(20,(('energy',60),),(),b.position)))
        self.assertFalse(roam.same_tasks(a,roam.Tasks(20,b.entries,(),tuple(
            (s,y+6) for s,y in b.position))))

    def test_unmeasured_english_tasks_cannot_trigger_optional_spending(self):
        for found in ({'energy':0},{'energy':0,'estate':0},{'estate':0}):
            self.assertFalse(roam.needs_coffee(80,found),found)
        r=Mock()
        r.stable.return_value=roam.Tasks(80,(('energy',0),('estate',0)),(),('a',))
        self.assertEqual(roam.next_task(r,True,True),'')
        r.click.assert_not_called()
        r=Mock()
        r.stable.return_value=roam.Tasks(80,(('energy',150),('estate',0)),(1028,360),('a',))
        self.assertEqual(roam.next_task(r,True,True),'')
        r.send.assert_not_called()
        r.click.assert_not_called()


if __name__=='__main__':unittest.main()
