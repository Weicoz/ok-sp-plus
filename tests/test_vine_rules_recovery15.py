"""Red Vine rules sheet recovery. Offline fixtures only, no live input."""
from itertools import count
from unittest import TestCase
from unittest.mock import Mock,patch

from tests.test_vine_takeover import TimedRun,screen
from vine import core
from vine_rules import BASE


class SheetRecovery(TestCase):
    def setUp(self):
        self.enterContext(patch('vine.time')).monotonic.side_effect=count(0,.25)
        self.sheet=screen('rules','board')
        self.table=screen('table','wax','hand8','empty','rules_icon')
        self.loss=screen('loss','loss_info','loss_continue')

    def game(self,*frames):
        b=TimedRun(*frames,retry_loss=False)
        b.b.payment_check=None
        b.b.deadline=1200.
        b.running=True
        b.started=1
        b.round=6
        b.resume_keep=True
        return b

    def test_second_swallowed_dismissal_still_allows_third_only_after_a_pause(self):
        b=self.game(self.sheet,self.sheet,self.sheet,self.loss)
        waits=[]
        def pause(t):
            if t<3:return
            waits.append((t,len(b.clicks)))
            if len(waits)>2:raise AssertionError('lost the third verified attempt')
        b.pause=pause
        with patch('vine.levels',return_value=BASE):
            b.run()
        self.assertEqual(waits,[(3,1),(3,2)])
        self.assertEqual(b.clicks,[(639,647)]*3)
        self.assertEqual((b.started,b.spent),(1,0))

    def test_three_failed_dismissals_stop_clicks_and_accept_late_external_progress(self):
        b=self.game(self.sheet,self.sheet,self.sheet,self.sheet)
        waits=[]
        def pause(t):
            if t<3:return
            waits.append((t,len(b.clicks)))
            if len(waits)==5:b.frames=[self.loss]
            if len(waits)>5:raise AssertionError('failed to accept a confirmed page change')
        b.pause=pause
        with patch('vine.levels',return_value=BASE):
            b.run()
        self.assertEqual(waits,[(3,1),(3,2),(3,3),(5,3),(8,3)])
        self.assertEqual(b.clicks,[(639,647)]*3)

    def test_late_return_during_backoff_does_not_click_on_new_page(self):
        b=self.game(self.sheet,self.sheet)
        def pause(t):
            if t>=3:b.frames=[self.loss]
        b.pause=pause
        with patch('vine.levels',return_value=BASE):
            b.run()
        self.assertEqual(b.clicks,[(639,647)])

    def test_f8_before_retry_never_dismisses_again(self):
        b=self.game(self.sheet,self.sheet)
        def pause(t):
            if t>=3:raise core.AbortRequested('已停止')
        b.pause=pause
        with patch('vine.levels',return_value=BASE),self.assertRaises(core.AbortRequested):
            b.run()
        self.assertEqual(b.clicks,[(639,647)])

    def test_full_but_old_panel_does_not_swallow_a_verified_upgrade(self):
        b=self.game(self.sheet,self.table)
        b.levels.update(BASE)
        b.levels['三二互证']=(85,9)
        b._shop_credit('烟熏拉格')
        self.assertEqual(b.pending_levels,{'三二互证'})
        # The previous nine rows can still be visible for the first frame.
        expected=dict(BASE,三二互证=(110,12))
        with patch('vine.levels',side_effect=[dict(b.levels),expected]) as ocr:
            b.close_rules(self.sheet)
        self.assertEqual(ocr.call_count,2)
        self.assertEqual(b.levels,expected)
        self.assertFalse(b.pending_levels)
        self.assertFalse(b.read_levels)
        self.assertEqual(b.clicks,[(639,647)])

    def test_partial_rows_merge_without_downgrading_or_reopening(self):
        b=self.game(self.sheet,self.table)
        b.levels={'三二互证':(110,12)}
        b._shop_credit('同心拉格')
        readings=[{'三二互证':(60,6)},{'同族':(65,9)}]
        with patch('vine.levels',side_effect=readings):
            b.close_rules(self.sheet)
        self.assertEqual(b.levels,{'三二互证':(110,12),'同族':(65,9)})
        self.assertFalse(b.pending_levels)
        self.assertEqual(b.clicks,[(639,647)])

    def test_late_upgrade_is_reread_in_place_no_extra_open_or_purchase(self):
        b=self.game(self.sheet,self.table)
        b._shop_credit('同心拉格')
        waits=[]
        def pause(delay):
            if delay<3:return
            waits.append(delay)
            self.assertFalse(b.clicks)
            if len(waits)>2:raise AssertionError('late upgrade not observed')
        b.pause=pause
        def rows(*_):
            return BASE if len(waits)<2 else dict(BASE,同族=(65,9))
        with patch('vine.levels',side_effect=rows):
            b.close_rules(self.sheet)
        self.assertEqual(waits,[3,5])
        self.assertEqual(b.clicks,[(639,647)])
        self.assertEqual(b.levels['同族'],(65,9))
        self.assertFalse(b.read_levels or b.pending_levels)

    def test_unreadable_lager_has_exactly_two_waits_then_warns_and_returns(self):
        b=self.game(self.sheet,self.table)
        b._shop_credit('烟熏拉格')
        waits=[]
        def pause(delay):
            if delay>=3:
                waits.append(delay)
                self.assertLessEqual(len(waits),2)
        b.pause=pause
        with patch('vine.levels',return_value=BASE):
            b.close_rules(self.sheet)
        self.assertEqual(waits,[3,5])
        self.assertEqual(b.clicks,[(639,647)])
        self.assertTrue(any('未核实三二互证升级' in s for s in b.log))
        self.assertEqual(b.levels['三二互证'],BASE['三二互证'])
        self.assertFalse(b.read_levels or b.pending_levels)

    def test_unrelated_buff_never_waits_for_a_numeric_change(self):
        b=self.game(self.sheet,self.table)
        b._shop_credit('金月之冠')
        b.pause=Mock(side_effect=AssertionError('unexpected extra wait'))
        with patch('vine.levels',return_value=BASE):
            b.close_rules(self.sheet)
        self.assertEqual(b.clicks,[(639,647)])
        self.assertFalse(b.read_levels or b.pending_levels)

    def test_player_closed_while_reading_a_delayed_upgrade(self):
        b=self.game(self.sheet)
        b._shop_credit('同心拉格')
        b.sample=Mock(side_effect=[self.sheet,self.table,self.table])
        with patch('vine.levels',return_value=BASE):
            b.close_rules(self.sheet)
        self.assertEqual(b.clicks,[])
        self.assertFalse(b.read_levels)

    def test_synchronously_bought_lagers_share_one_sheet_and_clear_next_game(self):
        b=self.game(self.sheet,self.table)
        b._shop_credit('节俭')
        self.assertFalse(b.read_levels)
        b._shop_credit('烟熏拉格')
        b._shop_credit('同心拉格')
        self.assertEqual(b.pending_levels,{'同族','三二互证'})
        expected=dict(BASE,三二互证=(85,9),同族=(65,9))
        with patch('vine.levels',return_value=expected) as ocr:
            b.close_rules(self.sheet)
        self.assertEqual(ocr.call_count,1)
        self.assertEqual(b.clicks,[(639,647)])
        self.assertEqual(b.levels,expected)
        b._shop_credit('同心拉格')
        b.clear_deal()
        self.assertFalse(b.levels or b.pending_levels or b.read_levels)
