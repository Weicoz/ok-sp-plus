"""Offline OCR cases for the training map sidebar (#23)."""
from unittest import TestCase
from unittest.mock import Mock, patch

import daily_vision as dv
from daily_roam import ReviewRequired
from daily import Ledger,Route,ObservationTimeout
from types import SimpleNamespace as NS


class MapFeeFragments(TestCase):
    def test_complete_first_read_does_not_mask_mismatched_price_or_payment(self):
        for label in ('Vitality Cost: ', '消耗精力：'):
            for second in ('60','¥30','30/60','USD30','+30','30',''):
                reader=Mock()
                reader.words.side_effect=[[(label+'30',1083,614)],
                                          [(label+second,1083,614)] if second else []]
                evidence={}
                accept=second in ('30','')
                self.assertEqual(dv.map_cost(reader,None,evidence),30 if accept else None)
                self.assertEqual(bool(evidence.get('conflict')),not accept)
                self.assertEqual(len(evidence['cost_ocr']),2)

    def test_unrelated_number_far_from_label_cannot_complete_the_fee(self):
        for wide in ([('消耗体力：',1054,614),('30',1188,614)],[('消耗体力：30',985,614)]):
            reader=Mock()
            reader.words.side_effect=[wide,[],[],[]]
            self.assertIsNone(dv.map_cost(reader,None))
        for text in ('消耗体力：$30','消耗体力：60/30','Pay 30','Recharge 30','Buy 30'):
            reader=Mock()
            reader.words.return_value=[(text,1083,614)]
            evidence={}
            self.assertIsNone(dv.map_cost(reader,None,evidence))
            self.assertTrue(evidence['conflict'])

    label=[('消耗精力：',1055,614)]
    split=[('0',1133,615),('3',1123,614)]

    def read(self,wide,crop):
        reader=Mock()
        reader.words.side_effect=[wide,[],crop]
        return dv.map_cost(reader,None)

    def test_only_adjacent_digits_in_the_amount_crop_form_a_fee(self):
        self.assertEqual(self.read(self.label,self.split),30)
        self.assertEqual(self.read(self.label,[('6',1123,614),('0',1133,615)]),60)
        for crop in ([],[('3',1123,614)],[('3',1115,614),('0',1144,614)],
                     [('3',1123,609),('0',1133,619)],self.split*2):
            with self.subTest(crop=crop):
                self.assertIsNone(self.read(self.label,crop))

    def test_wide_fragments_need_confirmation_and_never_override_conflict(self):
        wide=self.label+[('3',1090,614),('0',1133,615)]
        self.assertIsNone(self.read(wide,[]))
        self.assertIsNone(self.read(wide,[('60',1128,614)]))
        self.assertEqual(self.read(self.label+self.split,self.split),30)

    def test_wrong_fee_blocks_travel_even_with_a_visible_button(self):
        reader=Mock()
        reader.words.side_effect=[[('实战锻炼',976,41)],self.label,[],
                                  [('6',1123,614),('0',1133,615)]]
        evidence={}
        with patch.object(dv,'scene',return_value='map'),patch.object(dv,'has',return_value=True):
            self.assertIsNone(dv.travel(reader,None,dv.Plan(budget=210),evidence))
        self.assertIn('60 点',evidence['wait'])
        self.assertIn('金额 6@1123,614 0@1133,615',evidence['cost_ocr'])

    def test_currency_or_signed_values_cannot_stand_in_for_an_energy_icon(self):
        for mark in ('￥','¥','$','€','+','－','-','负'):
            reader=Mock()
            reader.words.side_effect=[[('消耗精力：'+mark+'30',1060,614)],[('消耗精力：30',1060,614)]]
            self.assertIsNone(dv.map_cost(reader,None),mark)
            self.assertEqual(reader.words.call_count,1)


class MapRecovery(TestCase):
    def test_fee_rechecks_are_bounded_and_conflicts_stop_without_a_retry(self):
        for conflict in (False,True):
            r=Route.__new__(Route)
            r.plan=dv.Plan(budget=30)
            r.book=Ledger(r.plan)
            r.h,r.identity,r.run_identity=1,(1,2),(1,2,300.)
            r.switching=True
            r.job=NS()
            r.stop=Mock(is_set=lambda:False)
            r.reader,r.note,r.todo,r.click,r.wait=Mock(),Mock(),Mock(),Mock(),Mock()
            steps=iter([((),120),(481,372)])
            def travel(reader,img,plan,evidence):
                evidence.update(cost_ocr=['omitted'],wait='费用不明确',conflict=conflict)
            def stable(read,reason,*args,**kw):
                result=next(steps,None)
                if result:return result
                read(None)
                raise ObservationTimeout(reason)
            r.stable=stable
            with patch('daily.dv.travel',side_effect=travel) as inspect,patch('daily.locate',return_value=1), \
                    patch('daily.owner',return_value=r.identity),patch('daily.read_only',return_value=False), \
                    patch('daily.game_identity',return_value=r.run_identity):
                with self.assertRaisesRegex(ReviewRequired,'手动核对地图费用') as blocked:r.select()
                self.assertTrue(blocked.exception.final)
            self.assertEqual(inspect.call_count,1 if conflict else 4)
            self.assertEqual(r.wait.call_count,0 if conflict else (3+5+8)*5)
            self.assertNotIn('omitted',str(r.note.call_args_list))
            r.click.assert_called_once()
            self.assertEqual(r.click.call_args.args,(481,372))
            self.assertEqual((r.book.confirmed,r.book.pending),(0,0))

    def test_waits_on_original_map_no_replay_and_rechecks_process(self):
        for replaced in (False,True):
            with self.subTest(replaced=replaced):
                r=Route.__new__(Route)
                r.plan=dv.Plan(budget=30)
                r.book=Ledger(r.plan)
                r.h=1
                r.identity=(1,2)
                r.run_identity=(1,2,300.)
                r.switching=True
                r.job=NS()
                r.stop=Mock(is_set=lambda:False)
                r.reader,r.note,r.todo,r.click,r.wait=Mock(),Mock(),Mock(),Mock(),Mock()
                steps=iter([((),120),(481,372),None,None,None,(1087,658)])
                def travel(reader,img,plan,evidence):
                    evidence.update(cost_ocr=['private'],wait='地图费用未确认')
                def stable(read,reason,*args,**kwargs):
                    result=next(steps)
                    if result:return result
                    read(None)
                    raise ObservationTimeout(reason)
                r.stable=stable
                with patch('daily.dv.travel',side_effect=travel),patch('daily.locate',return_value=1), \
                        patch('daily.owner',return_value=r.identity),patch('daily.read_only',return_value=False), \
                        patch('daily.game_identity',return_value=(1,2,301.) if replaced else r.run_identity):
                    if replaced:
                        with self.assertRaisesRegex(RuntimeError,'窗口或权限变化'):r.select()
                    else:
                        self.assertTrue(r.select())
                        self.assertEqual(r.wait.call_count,(3+5+8)*5)
                self.assertNotIn('private',str(r.note.call_args_list))
                clicks=[c.args for c in r.click.call_args_list]
                self.assertEqual(clicks,[(481,372)]+([] if replaced else [(1087,658)]))
                self.assertFalse(r.book.pending)

    def test_stale_map_target_rejected_even_before_normal_age_threshold(self):
        r=Mock(h=1,shape=(720,1280),epoch=1,stamp=10.,plan=dv.Plan(budget=30))
        r.valid.return_value=True
        with patch('daily.clock',return_value=10.1),patch('daily.w.GetForegroundWindow',return_value=2), \
                patch('daily.background_input') as post,patch('daily.perform') as physical:
            for point in ((1087,658),(994,659)):
                with self.assertRaisesRegex(RuntimeError,'复核原目标'):
                    Route.send(r,'click',point,nav_check=lambda img:None)
            self.assertEqual(r.frame.call_count,2)
            post.assert_not_called()
            physical.assert_not_called()
