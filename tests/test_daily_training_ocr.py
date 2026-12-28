"""Training-list OCR fallbacks for the new Agenda layout."""
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

import daily_vision as dv
from daily import Ledger, Route


class TrainingOCR(TestCase):
    def test_virtual_desktop_diagnostic_crops_recover_only_a_verified_sidebar(self):
        # #27 recorded a readable 194/240+ and sidebar in diagnostics,
        # but an incomplete card name. Positions are synthetic 720p centres.
        img=np.full((720,1280,3),28,np.uint8)
        reader=Mock()
        groups=[('城中漫游',259,159),('培养目标',153,202),('日常筹备',152,256),
                ('实战银',421,267),('潜质探索',153,341),('行装整顿',151,431)]
        funds=[('194/240+',1088,41)]
        def words(frame,x,y,right,bottom,threshold,scale):
            if (x,y,right,bottom,threshold,scale)==(950,10,1210,82,.70,3):return funds
            if (x,y,right,bottom,threshold,scale)==(80,130,450,690,.62,2.5):return groups
            return []
        reader.words.side_effect=words
        with patch.object(dv,'scene',return_value='training'):
            self.assertEqual(dv.training_choice(reader,img,'日常筹备','实战锻炼',30),((152,256),194))
            self.assertIsNone(dv.destination(reader,img,'实战锻炼'))
            self.assertIsNone(dv.energy(reader,img,'detail'))
            self.assertIsNone(dv.energy(reader,img,'claim'))
            for bad in ('194/240','194/241+','194/0+','194/240+购买'):
                funds[:]=[(bad,1088,41)]
                self.assertIsNone(dv.energy(reader,img,'training'),bad)
            funds[:]=[('194/240C',1088,41),('+',1120,41)]
            self.assertIsNone(dv.energy(reader,img,'training'))
            funds[:]=[('194/240+',1088,41)]
            for candidate in ([('日常筹备',152,256)],groups+[('日常筹备',152,328)],
                              groups+[('购',172,362),('买',196,360)],
                              [('日常筹备',152,256),('潜质探索',392,344)]):
                groups=candidate
                self.assertIsNone(dv.training_choice(reader,img,'日常筹备','实战锻炼',30))

    def test_empty_hud_crops_only_allow_a_matching_diagnostic_in_training(self):
        frame=self._frame()
        with patch.object(dv,'scene',return_value='training'):
            for x,expected in ((1088,194),(993,None),(1157,None)):
                reader=Mock()
                reader.words.side_effect=[[],[],[],[('194/240+',x,41)]]
                self.assertEqual(dv.energy(reader,frame,'training'),expected)
            for area in ('detail','claim'):
                reader=Mock()
                reader.words.side_effect=[[],[],[],[('194/240+',1088,41)]]
                self.assertIsNone(dv.energy(reader,frame,area))
                self.assertEqual(reader.words.call_count,3)
            reader=Mock()
            reader.words.side_effect=[[('194/240C',1088,41)],[('194/240+',1088,41)]]
            self.assertIsNone(dv.energy(reader,frame,'training'))
            self.assertEqual(reader.words.call_count,1)

    def test_header_can_complete_a_truncated_card_but_never_guess_from_it(self):
        reader=Mock()
        partial=[('实战银',567,208),('前往',582,298)]
        title=[('实战锻炼',567,208)]
        with patch.object(dv,'scene',return_value='training'):
            for grid,cards,expected in [
                    (partial,title,(582,298)),(partial,[],None),(partial,[('动机分析',567,208)],None),
                    ([('动机分析',567,208),partial[1]],title,None),
                    (partial+[('前往',583,300)],title,None),
                    (partial+[('购买',850,399)],title,None),(partial,title*2,None)]:
                reader.words.side_effect=[grid,cards,[]]
                self.assertEqual(dv.destination(reader,None,'实战锻炼'),expected)

    def test_training_jitter_requires_the_same_balance_epoch_and_fresh_point(self):
        self.assertFalse(dv.same_training_choice(((244,319),194),((245,320),193)))
        self.assertFalse(dv.same_training_choice(((244,319),194),((249,320),194)))
        self.assertFalse(dv.same_training_point(('scroll_up',),('scroll_down',)))
        self.assertFalse(dv.same_training_point((),(242,320)))
        r=Route.__new__(Route)
        r.epoch,r.shape,r.stamp=0,(720,1280),10.
        r.valid,r.wait=Mock(return_value=True),Mock()
        frames=iter([(0,((244,319),194)),(0,((245,321),193)),(1,((245,321),193)),
                     (1,((247,319),193))])
        def frame():
            r.epoch,value=next(frames)
            return value
        r.frame=Mock(side_effect=frame)
        with patch('daily.clock',return_value=10.2):
            result=r.stable(lambda img:img,'waiting',same=dv.same_training_choice)
            self.assertEqual(result,((247,319),193))
            self.assertEqual(r.frame.call_count,4)
            with self.assertRaises(ValueError):
                r.stable(lambda img:img,'bill',same=dv.same_training_choice,still=dv.claim_balance)

    def test_split_stamina_never_joins_digit_runs_and_never_raises_budget(self):
        reader=Mock()
        frame=self._frame()
        for rows,expected in [
                ([('35',1063,41),('／60',1086,42)],35),
                ([('60',1097,40),('120/',1068,42)],120),
                ([('300',1060,40),('/',1073,40),('240',1089,41),('＋',1104,40)],300),
                ([('19',1060,40),('4/240',1091,40)],None),
                ([('35/',1062,40),('60',1094,55)],None),
                ([('30/',1063,41),('60',1170,41)],None),
                ([('35/60',1075,41),('消耗',1106,41)],None)]:
            reader.words.return_value=rows
            self.assertEqual(dv.energy(reader,frame,'training'),expected,rows)
            for area in ('claim','detail'):
                self.assertIsNone(dv.energy(reader,frame,area),rows)
            if expected is None:continue
            for budget in (0,30,210):
                ledger=Ledger(dv.Plan(budget=budget))
                ledger.cap_to_balance(expected)
                self.assertEqual(ledger.left,min(budget,expected//30*30))
                self.assertEqual((ledger.confirmed,ledger.pending),(0,0))

    def test_category_accepts_one_visible_group_in_shifted_sidebar(self):
        reader=Mock()
        reader.words.side_effect=[
            [],
            [('培养目标',250,200),('日常筹备',245,320),('潜质探索',245,390)],
        ]
        with patch('daily_vision.scene',return_value='training'):
            self.assertEqual(dv.category(reader,None,'日常筹备'),(245,320))

    def test_category_accepts_single_group_when_only_one_is_readable(self):
        reader=Mock()
        reader.words.return_value=[('日常筹备',152,256)]
        with patch('daily_vision.scene',return_value='training'):
            self.assertEqual(dv.category(reader,None,'日常筹备'),(152,256))

    def test_category_ignores_same_text_in_right_panel(self):
        reader=Mock()
        reader.words.return_value=[('日常筹备',700,300)]
        with patch('daily_vision.scene',return_value='training'):
            self.assertIsNone(dv.category(reader,None,'日常筹备'))

    def test_energy_accepts_trailing_plus_and_fullwidth_slash(self):
        for text,expected in (('240/240+',240),('60／240＋',60),(' 60 / 240 ',60)):
            reader=Mock()
            reader.words.return_value=[(text,1582,52)]
            self.assertEqual(dv.energy(reader,None,'training'),expected)

    def test_energy_retries_wide_top_right_box(self):
        reader=Mock()
        reader.words.side_effect=[[],[('60/240',1582,52)]]
        self.assertEqual(dv.energy(reader,None,'training'),60)

    def test_energy_accepts_above_cap_and_low_caps(self):
        # A stamina potion leaves the current value above the cap; the cap
        # itself grows with the account level and can start very low.
        for text,expected in (('300/240',300),('999/240',999),('120/180',120),('35/60',35)):
            reader=Mock()
            reader.words.return_value=[(text,1582,52)]
            self.assertEqual(dv.energy(reader,None,'training'),expected)

    def test_energy_rejects_out_of_range_value(self):
        for text in ('1000/240','35/241','35/0','35/1000'):
            reader=Mock()
            reader.words.return_value=[(text,1582,52)]
            self.assertIsNone(dv.energy(reader,None,'training'))

    # --- anchored read: the diamond and the buy button must both be present ---
    def _frame(self,icon_at=(1024,26),plus_at=(1113,33)):
        """Blank 720p frame with the two real HUD templates pasted in."""
        img=np.zeros((720,1280,3),np.uint8)
        for key,at in (('energy',icon_at),('plus',plus_at)):
            t=dv.T[key]
            x,y=at
            for c in range(3):img[y:y+t.shape[0],x:x+t.shape[1],c]=t
        return img

    def _reader(self,text,icon_at=(1024,26),plus_at=(1113,33)):
        """Only answer inside the window between the two templates."""
        r=Mock()
        def words(img,x,y,right,bottom,threshold=.83,scale=1.):
            if icon_at[0]+20<=x<=plus_at[0]:return [(text,1100,41)] if text else []
            return []
        r.words.side_effect=words
        return r

    def test_energy_anchored_read_accepts_above_cap(self):
        for text,expected in (('35/240',35),('300/240',300),('120/60',120)):
            self.assertEqual(dv.energy(self._reader(text),self._frame(),'training'),expected)

    def test_energy_anchored_read_requires_both_templates(self):
        # The buy button alone also matches unrelated screens, so a missing
        # or displaced one must fall back rather than trust the diamond.
        self.assertIsNone(dv.energy(self._reader('35/240'),
                                    self._frame(plus_at=(1024,400)),'training'))
        self.assertIsNone(dv.energy(self._reader('35/240'),
                                    self._frame(plus_at=(1240,33)),'training'))

    def test_energy_anchored_read_requires_one_token(self):
        r=Mock()
        def words(img,x,y,right,bottom,threshold=.83,scale=1.):
            return [('35/240',1100,41),('99/240',1100,60)]
        r.words.side_effect=words
        self.assertIsNone(dv.energy(r,self._frame(),'training'))

    def test_duplicate_pairs_and_ambiguous_reads_fail_closed(self):
        image=self._frame() | self._frame((1152,26),(1241,33))
        reader=Mock()
        self.assertIsNone(dv.energy(reader,image,'claim'))
        reader.words.assert_not_called()
        for bad in ('消耗30/60','35/0','2/4/240','35/240 60/240','35/120购买'):
            reader=Mock()
            reader.words.side_effect=[[(bad,1100,41)],[('240/240',1100,41)]]
            self.assertIsNone(dv.energy(reader,self._frame(),'detail'))
            self.assertEqual(reader.words.call_count,1)

    def test_overflow_does_not_raise_authorized_budget(self):
        balance=dv.energy(self._reader('300/240'),self._frame(),'claim')
        self.assertEqual(balance,300)
        self.assertEqual(dv.MAX_BUDGET,210)
        self.assertEqual(dv.DEFAULT_BUDGET,210)
        bill=dv.Bill(balance,30,1,2)
        self.assertEqual([bill.choose(left,True) for left in (0,30,60)],[0,1,2])

    def test_training_diagnostics_reports_scene_stamina_and_groups(self):
        reader=Mock()
        reader.words.side_effect=[[('240/240',1582,52)],
                                  [('日常筹备',245,320),('潜质探索',245,390)]]
        with patch('daily_vision.scene',return_value='training'):
            text=dv.training_diagnostics(reader,None)
        self.assertIn('场景=\'training\'',text)
        self.assertIn('体力=240/240',text)
        self.assertIn('日常筹备',text)

    def test_training_choice_uses_category_when_readable(self):
        with patch('daily_vision.scene',return_value='training'), \
             patch('daily_vision.energy',return_value=240), \
             patch('daily_vision.category',return_value=(245,320)), \
             patch('daily_vision.destination') as destination:
            self.assertEqual(dv.training_choice(None,None,'日常筹备','实战锻炼',30),
                             ((245,320),240))
        destination.assert_not_called()

    def test_training_choice_can_bypass_category_when_target_is_already_visible(self):
        with patch('daily_vision.scene',return_value='training'), \
             patch('daily_vision.energy',return_value=240), \
             patch('daily_vision.category',return_value=None), \
             patch('daily_vision.destination',return_value=(582,298)):
            self.assertEqual(dv.training_choice(None,None,'日常筹备','实战锻炼',30),
                             ((),240))

    def test_training_choice_requires_category_or_visible_target(self):
        with patch('daily_vision.scene',return_value='training'), \
             patch('daily_vision.energy',return_value=240), \
             patch('daily_vision.category',return_value=None), \
             patch('daily_vision.destination',return_value=None):
            self.assertIsNone(dv.training_choice(None,None,'日常筹备','实战锻炼',30))

    def test_training_choice_returns_low_balance_without_category_lookup(self):
        with patch('daily_vision.scene',return_value='training'), \
             patch('daily_vision.energy',return_value=29), \
             patch('daily_vision.category') as category:
            self.assertEqual(dv.training_choice(None,None,'日常筹备','实战锻炼',30),((),29))
        category.assert_not_called()
