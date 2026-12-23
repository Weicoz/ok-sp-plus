"""Offline regression for the difficulty screen and the weekly F2 shortcut."""
from unittest import TestCase
from unittest.mock import Mock, patch, call
import daily_vision as dv
from daily import Route,stable_detail
import numpy as np
import hotel


class Details(TestCase):
    def test_reported_weekly_cost_missing_at_3x(self):
        v=Mock()
        def words(img,x,y,r,b,threshold,scale):
            if x==952:return [('告别与焚毁·三阶',1034,81)]
            if x==1056:return [('180/240',1122,41)]
            self.assertEqual((x,y,r,b),(1030,595,1190,650))
            return [('消耗：',1093,622)] if scale==3 else [('消耗：',1097,621),('60',1144,621)]
        v.words.side_effect=words
        with patch.object(dv,'scene',return_value='detail'):
            for _ in range(12):
                self.assertEqual(dv.detail(v,None),('告别与焚毁',3,60,180))
        self.assertEqual(v.words.call_count,48)

    def test_price_needs_correct_label_and_coherent_digits(self):
        v=Mock()
        v.words.side_effect=[[('消耗：',1093,622)],[('消耗：',1093,622)],[('30',1143,622)]]
        self.assertEqual(dv.detail_cost(v,None),30)
        for text in ('600','30.0','60/240','购买'):
            v.words.side_effect=[[('消耗：',1093,622),(text,1143,622)]]
            self.assertIsNone(dv.detail_cost(v,None))
        v.words.side_effect=[[('领取',1093,622)]]
        self.assertIsNone(dv.detail_cost(v,None))

    def test_tier_recovery_never_guesses(self):
        v=Mock()
        v.words.side_effect=[[('永恒与瞬息·阶',1033,81)],[('永恒与瞬息',1010,81),('·二阶',1085,82)]]
        self.assertEqual(dv.detail_title(v,None),('永恒与瞬息',2))
        v.words.side_effect=None
        v.words.return_value=[('永恒与瞬息·阶',1033,81)]
        self.assertIsNone(dv.detail_title(v,None))

    def test_dropped_title_glyph_is_recovered(self):
        # The live v0.2.21 OCR reads 凶手的执意 as 凶的执意 (the stylised 手 is dropped).
        v=Mock()
        v.words.return_value=[('凶的执意·二阶',1033,81)]
        self.assertEqual(dv.detail_title(v,None),('凶手的执意',2))

    def test_ocr_tier_aliases_and_separators(self):
        for raw,expected in (('凶的执意-仁阶',('凶手的执意',2)),
                             ('凶的执意▪二阶',('凶手的执意',2)),
                             ('凶的执意·二阶',('凶手的执意',2)),
                             ('凶手的执意·二阶',('凶手的执意',2))):
            with self.subTest(raw=raw):
                v=Mock()
                v.words.return_value=[(raw,1033,81)]
                self.assertEqual(dv.detail_title(v,None),expected)

    def test_lone_dash_cannot_supply_missing_tier(self):
        for dash in ('—','–'):
            self.assertIsNone(dv._parse_detail_title('凶的执意'+dash+'阶'))
            self.assertEqual(dv._parse_detail_title('凶的执意·'+dash+'阶'),('凶手的执意',1))

    def test_ambiguous_low_similarity_title_is_rejected(self):
        for raw in ('凶的意·二阶','狼的执意·二阶','实验·二阶'):
            with self.subTest(raw=raw):
                v=Mock()
                v.words.return_value=[(raw,1033,81)]
                self.assertIsNone(dv.detail_title(v,None))

    def test_contrast_enhancement_recovers_missing_tier(self):
        v=Mock()
        def words(img,x,y,r,b,threshold,scale):
            if x==0:return [('凶手的执意·二阶',210,42)]
            return [('凶的执意·阶',1033,81)]
        v.words.side_effect=words
        img=np.zeros((720,1280,3),np.uint8)
        self.assertEqual(dv.detail_title(v,img),('凶手的执意',2))

    def test_switch_waits_for_new_target_and_rechecks_cost(self):
        plan=dv.Plan(group='重案回顾',name='告别与焚毁',budget=60,tier=3)
        from daily import Ledger
        r=Mock(plan=plan,at_detail=True,book=Ledger(plan))
        old=(plan.name,2,60,180)
        def stable(read,reason):
            # The first check re-reads weekly quota even when the caller already
            # verified the title. After switching, reject a stale difficulty.
            if r.click.called:self.assertIsNone(read(None))
            return read(None)
        r.stable.side_effect=stable
        with patch.object(dv,'detail',side_effect=[old,old,(plan.name,3,60,180)]), \
                patch.object(dv,'weekly_remaining',side_effect=[3,2]):
            Route.enter(r,old)
        self.assertEqual(r.book.weekly_remaining,2)
        self.assertEqual(r.click.call_args_list,[call(106,224),call(1110,660)])
        r.click.reset_mock()
        with patch.object(dv,'detail',side_effect=[old,old,(plan.name,3,30,180)]), \
                patch.object(dv,'weekly_remaining',return_value=2):
            with self.assertRaisesRegex(RuntimeError,'消耗不符'):Route.enter(r,old)
        r.click.assert_called_once_with(106,224)

    def test_missing_fee_explained(self):
        r=Mock()
        def stable(read,reason):
            read(None)
            raise RuntimeError(reason)
        r.stable.side_effect=stable
        with patch.object(dv,'scene',return_value='detail'),patch.object(dv,'cost',return_value=None),patch.object(dv,'detail_title',return_value=('实战锻炼',3)),patch.object(dv,'energy',return_value=180):
            with self.assertRaisesRegex(RuntimeError,'单份消耗'):stable_detail(r,'无法核对')

    def test_hotel_other_level_still_requires_interaction(self):
        g=np.zeros((720,1280),np.uint8)
        for k in ('progress','exit','key','start','start_goal','level'):
            x,y=hotel.T['xy_'+k]
            a=hotel.T[k]
            if k=='level':
                a=a[:,62:]
                x+=62
            h,w=a.shape
            g[y:y+h,x:x+w]=a
        self.assertEqual(hotel.room(g),'start')
        g[365:386,706:766]=0
        self.assertNotEqual(hotel.room(g),'start')
