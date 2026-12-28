"""Slow Red Vine transitions. Synthetic pages and an interruptible fake clock."""
from itertools import count
from unittest import TestCase
from unittest.mock import Mock, patch

from tests.test_vine_takeover import TimedRun, raise_card, screen
from vine import core


class OriginalGameRecovery(TestCase):
    cards=('QG','JR','JG','TR','9R','9B','7R','2G')
    nums=(5,384,1500,1,3,12)

    def setUp(self):
        self.enterContext(patch('vine.time')).monotonic.side_effect=count(0,.25)
        self.hand=self.enterContext(patch('vine.read_hand',return_value=self.cards))
        self.score=self.enterContext(patch('vine.counters',return_value=self.nums))
        self.table=screen('table','wax','hand8','empty')
        self.picked=screen('table','wax','hand8','play')
        raise_card(self.picked,2)
        self.loss=screen('loss','loss_info','loss_continue')
        self.shop=screen('shop','next')
        self.begin=screen('begin','foe')

    def game(self,*frames,**options):
        b=TimedRun(*frames,**options)
        b.running=True
        b.b.deadline=1200.
        b.b.payment_check=None
        b.started=1
        b.round=5
        b.read_levels=False
        b.levels={'同族':2}
        b.upgrades=3
        b.played['成对']=2
        b.owned.add('同盟')
        return b

    def after(self,b,retries,page):
        waits=[]
        def advance(delay):
            if delay<3:return
            waits.append(delay)
            if len(waits)==retries:b.frames=[page]
            if len(waits)>retries:raise AssertionError('unexpected additional pause')
        b.pause=advance
        return waits

    def test_delayed_lift_after_unknown_animation_does_not_toggle_again(self):
        b=self.game(self.table,screen())
        waits=self.after(b,4,self.picked)
        result=b.set_selection(self.cards,(),(2,))
        self.assertIs(result,self.picked)
        self.assertEqual(waits,[3,5,8,8])
        self.assertEqual(len(b.clicks),1)
        self.assertEqual((b.started,b.upgrades,b.played['成对']),(1,3,2))
        self.assertEqual(b.owned,{'同盟'})
        self.assertIsNone(b.b.card_retry)

    def test_limit_on_clicks_does_not_limit_passive_waits(self):
        b=self.game(*([self.table]*4))
        waits=self.after(b,3,self.picked)
        self.assertIs(b.set_selection(self.cards,(),(2,)),self.picked)
        self.assertEqual(waits,[3,5,8])
        self.assertEqual(len(b.clicks),3)
        self.assertIsNone(b.b.card_retry)

    def test_score_animation_cannot_resubmit_a_hand(self):
        b=self.game(self.table)
        b.last_play=self.nums,self.cards
        self.score.return_value=(5,816,1500,1,3,12)
        waits=self.after(b,2,self.shop)
        with patch('vine.plan',side_effect=AssertionError('no second plan')):
            b.play(self.table)
        self.assertEqual(waits,[3,5])
        self.assertFalse(b.clicks)
        self.assertFalse(b.hand_advanced((5,816,1500,1,2,12),tuple(reversed(self.cards))))
        self.assertFalse(b.hand_advanced(self.nums,('2R',)+self.cards[1:]))
        self.assertTrue(b.hand_advanced((5,816,1500,1,2,12),('2R',)+self.cards[1:]))

    def test_prepress_refusal_only_clears_the_unsubmitted_hand(self):
        from actions import InputAttempt
        from ui_guard import note_gesture
        from affairs import CoffeeInputBusy
        for step in ('play','discard'):
            for pressed in (None,False,True):
                b=self.game(self.table)
                b.last_play=self.nums,self.cards
                b.pending_draw=step=='discard',(2,)
                def reject():
                    if pressed is not None:
                        attempt=InputAttempt()
                        attempt.pressed=pressed
                        note_gesture(True,False,attempt)
                    return False
                self.assertIs(b.ui_gesture(step,'selection_verified',reject),False)
                self.assertEqual(b.last_play is None,pressed is False)
                self.assertEqual(b.pending_draw is None,pressed is False)
            with self.assertRaises(CoffeeInputBusy):
                b.ui_gesture(step,'selection_verified',Mock(side_effect=CoffeeInputBusy('occupied')))
            self.assertIsNone(b.last_play)
            self.assertIsNone(b.pending_draw)
            b.last_play=self.nums,self.cards
            b.pending_draw=step=='discard',(2,)
            def uncertain():
                attempt=InputAttempt()
                attempt.pressed=True
                note_gesture(True,False,attempt)
                raise CoffeeInputBusy('interrupted after press')
            with self.assertRaises(CoffeeInputBusy):
                b.ui_gesture(step,'selection_verified',uncertain)
            self.assertIsNotNone(b.last_play)
            self.assertIsNotNone(b.pending_draw)

    def test_spacing_wait_only_resumes_after_the_new_row_is_read_twice(self):
        from vine_vision import HandSpacing
        b=self.game(self.table)
        b.deal_stage='playing'
        waits=self.after(b,1,self.table)
        valid=[]
        def spacing(g):
            if not waits:return HandSpacing('count_conflict',10)
            valid.append(True)
            return HandSpacing('weak')
        def complete(a):
            self.assertGreaterEqual(len(valid),2)
            b.frames=[self.loss]
        b.play=Mock(side_effect=complete)
        with patch('vine.hand_spacing',side_effect=spacing):
            self.assertIn('竞秘失败',b.run())
        self.assertEqual(waits,[3])
        b.play.assert_called_once()
        self.assertFalse(b.clicks)

    def test_round_end_and_missing_cards_are_only_reread(self):
        self.score.return_value=(5,384,1500,1,0,12)
        b=self.game(self.table)
        waits=self.after(b,1,self.shop)
        b.play(self.table)
        self.assertEqual(waits,[3])
        self.assertFalse(b.clicks)
        b=self.game(self.table)
        self.hand.return_value=()
        def recover(delay):
            if delay==3:self.hand.return_value=self.cards
            if delay==5:raise AssertionError('hand should have been recognized')
        b.pause=recover
        with patch.object(b,'table_wait',return_value=('shop',self.shop)) as wait:
            b.play(self.table)
        self.assertEqual(wait.call_args.args[0],'回合结算动画')
        self.assertFalse(b.clicks)

    def test_single_bad_ocr_frame_cannot_unlock_a_submitted_hand(self):
        b=self.game(self.table)
        b.last_play=self.nums,self.cards
        b.pending_draw=False,(0,)
        changed=('2R',)+self.cards[1:]
        first=[changed]
        self.hand.side_effect=lambda *a,**kw:first.pop() if first else self.cards
        self.score.return_value=(5,784,1500,1,2,12)
        self.after(b,1,self.shop)
        with patch('vine.plan',side_effect=AssertionError('no second plan')):
            b.play(self.table)
        self.assertFalse(b.clicks)
        self.assertEqual(b.last_play,(self.nums,self.cards))
        self.assertFalse(b.used_cards)
        self.assertEqual(b.pending_draw,(False,(0,)))

    def test_uncertain_or_incompatible_transition_cannot_spend_cards(self):
        for nums,hand in [
                ((5,784,1500,1,3,12),('2R',)+self.cards[1:]),
                ((5,784,1500,0,3,12),('2R',)+self.cards[1:]),
                ((5,784,1500,1,1,12),('2R',)+self.cards[1:]),
                ((5,784,1500,1,2,12),('2R','3R')+self.cards[2:]),
                ((6,0,2100,1,2,12),('2R',)+self.cards[1:])]:
            b=self.game(self.table)
            b.last_play=self.nums,self.cards
            b.pending_draw=False,(0,)
            b.confirm_draw(nums,hand)
            self.assertFalse(b.used_cards)

    def test_worker_reopens_same_deal_without_charging_its_cards_twice(self):
        from coffee import Coffee
        from vine import VinePlan
        task=Coffee()
        old=self.game(self.table)
        old.used_cards.update(('TY','TY','6G'))
        old.pending_draw=False,(0,)
        old.last_play=self.nums,self.cards
        old.run=Mock(side_effect=RuntimeError('capture interrupted'))
        new=TimedRun(self.table)
        new.run=Mock(return_value='ok')
        with (patch('coffee.locate',return_value=123),patch('coffee.read_only',return_value=False),
              patch('coffee.core.load_config'),patch('coffee.Vision'),patch('coffee.Capture'),
              patch('coffee.Bridge'),patch('coffee.Vine',side_effect=[old,new]),
              patch('coffee.pythoncom.CoInitializeEx'),patch('coffee.pythoncom.CoUninitialize'),
              patch('coffee.resilience.wait_for_retry',side_effect=[True,False])):
            task.run(True,VinePlan())
        new.run.assert_called_once()
        self.assertTrue(new.resume_keep)
        self.assertEqual(new.used_cards,old.used_cards)
        self.assertIsNot(new.used_cards,old.used_cards)
        for _ in range(2):
            new.confirm_draw((5,784,1500,1,2,12),('2R',)+self.cards[1:])
        self.assertEqual(new.used_cards,{'TY':2,'6G':1,'QG':1})
        self.assertFalse(new.clicks)

    def reopen(self,old,new):
        from coffee import Coffee
        task=Coffee()
        results=[]
        task.finished.connect(results.append)
        with (patch('coffee.locate',return_value=123),patch('coffee.read_only',return_value=False),
              patch('coffee.core.load_config'),patch('coffee.Vision'),patch('coffee.Capture'),
              patch('coffee.Bridge'),patch('coffee.Vine',side_effect=[old,new]),
              patch('coffee.pythoncom.CoInitializeEx'),patch('coffee.pythoncom.CoUninitialize'),
              patch('coffee.resilience.wait_for_retry',side_effect=[True,False])):
            task.run(True,old.opt)
        self.assertEqual(len(results),1)
        return results[0]

    def test_background_first_banner_interruption_before_round_ocr_preserves_attempt(self):
        from screen import StaleFrame
        for rounds in (1,2):
            with self.subTest(rounds=rounds):
                old=TimedRun(self.begin,rounds=rounds,retry_loss=False)
                old.continue_round=Mock(side_effect=StaleFrame())
                new=TimedRun(self.begin,self.loss,rounds=rounds,retry_loss=False)
                message=self.reopen(old,new)
                self.assertEqual((old.started,old.round,old.done),(1,0,0))
                self.assertIn('竞秘失败',message)
                self.assertEqual((new.started,new.done,new.spent),(1,0,0))
                self.assertEqual(new.clicks,[(640,646)])

    def test_submitted_start_must_wait_for_a_deal_without_repeating_or_counting(self):
        from screen import StaleFrame
        menu=screen('game_title','difficulty','start')
        old=TimedRun(menu,retry_loss=False)
        old.click=Mock(side_effect=StaleFrame())
        new=TimedRun(menu,self.begin,self.loss,retry_loss=False)
        new.b.payment_check=None
        def arrive(delay):
            if delay>=3:
                self.assertEqual(new.started,0)
                self.assertFalse(new.clicks)
                new.frames=[self.begin,self.loss]
        new.pause=arrive
        message=self.reopen(old,new)
        self.assertIn('竞秘失败',message)
        self.assertEqual(old.started,0)
        self.assertEqual(new.started,1)
        self.assertEqual(new.clicks,[(640,646)])

    def test_interrupted_loss_or_retry_never_counts_the_old_loss_as_a_new_deal(self):
        from screen import StaleFrame
        for interrupted in ('loss','retry'):
            with self.subTest(interrupted=interrupted):
                old=TimedRun(self.loss,rounds=2)
                old.defeat_options=Mock(side_effect=StaleFrame() if interrupted=='loss' else None)
                old.retry_defeat=lambda paid:old.ui_click('retry','settlement_verified',649,660,.65)
                old.click=Mock(side_effect=StaleFrame())
                new=TimedRun(self.loss,self.begin,rounds=2)
                message=self.reopen(old,new)
                self.assertEqual((old.started,new.started,new.done,new.spent),(1,1,0,0))
                self.assertFalse(new.clicks)
                self.assertNotIn('已达到开局次数',message)

    def test_only_a_completed_result_can_be_returned_twice(self):
        for interrupted in (False,True):
            with self.subTest(interrupted=interrupted):
                b=TimedRun(screen('success','chest','claim','skip'),rounds=1,claim=False)
                b.settlement=Mock(return_value=None)
                b.after_result=Mock(side_effect=RuntimeError('lost frame') if interrupted else None)
                if interrupted:
                    with self.assertRaisesRegex(RuntimeError,'lost frame'):b.run()
                else:
                    result=b.run()
                    self.assertIn('已达到开局次数',result)
                b.sample=Mock(side_effect=AssertionError('不应再操作结算页'))
                if interrupted:
                    with self.assertRaisesRegex(core.AbortRequested,'结算中断'):b.run()
                else:self.assertEqual(b.run(),result)
                self.assertEqual((b.started,b.done,b.spent),(1,1,0))
                b.settlement.assert_called_once()
                b.after_result.assert_called_once()
                b.sample.assert_not_called()
                self.assertFalse(b.clicks)

    def test_partial_retry_with_old_round_number_cannot_bypass_the_start_limit(self):
        from ui_guard import note_gesture
        old=self.game(self.loss,rounds=1)
        def partial(*args):
            note_gesture(True,False,Mock(pressed=True))
            return False
        old.click=partial
        old.ui_click('retry','settlement_verified',649,660,.65)
        old.run=Mock(side_effect=RuntimeError('等待新牌局'))
        new=TimedRun(self.begin,rounds=1)
        new.sample=Mock(side_effect=AssertionError('旧局的回合数不能授权新开局'))
        result=self.reopen(old,new)
        self.assertIn('已达到开局次数',result)
        self.assertFalse(new.resume_keep)
        self.assertEqual((new.started,new.done,new.spent),(1,0,0))
        new.sample.assert_not_called()

    def test_takeover_missing_hand_recovers_before_counting_an_attempt(self):
        b=TimedRun(self.table,retry_loss=False)
        b.b.payment_check=None
        self.hand.return_value=()
        waits=[]
        def resume(t):
            if t>=3:
                waits.append(t)
                self.assertEqual(b.started,0)
                self.hand.return_value=self.cards
        b.pause=resume
        def complete(img):
            self.assertIs(img,self.table)
            b.frames=[self.loss]
        b.play=Mock(side_effect=complete)
        self.assertIn('竞秘失败',b.run())
        self.assertEqual(waits,[3])
        self.assertEqual(b.started,1)
        self.assertFalse(b.clicks)

    def test_confirmed_stuck_rules_icon_is_retried_only_after_a_fresh_hand(self):
        table=screen('table','hand8','wax','empty','rules_icon')
        sheet=screen('rules','board')
        b=self.game(table,table,sheet,self.table)
        b.read_levels=True
        waits=[]
        def pause(t):
            if t>=3:
                waits.append(t)
                if len(waits)>1:raise AssertionError('unexpected additional pause')
        b.pause=pause
        with patch('vine.levels',return_value={'同族':4}):
            self.assertEqual(b.play(table),'rules')
        self.assertEqual(waits,[3])
        self.assertEqual(b.levels,{'同族':4})
        self.assertEqual(b.clicks,[(96,38),(96,38),(639,647)])

    def test_menu_click_budget_never_reopens_when_feedback_is_late(self):
        b=self.game(screen('rules','board'))
        for _ in range(3):b.ui_history.record('close_rules')
        waits=self.after(b,3,self.table)
        sent=b.menu_click('close_rules',639,647,.32,entry_check=lambda:True)
        self.assertFalse(sent)
        self.assertFalse(b.clicks)
        self.assertEqual(waits,[3,5,8])
        self.assertTrue(b.ui_history.blocked('close_rules'))

    def test_unconfirmed_purchase_cannot_trigger_a_paid_refresh(self):
        b=self.game(self.shop,self.shop,self.begin)
        with patch('vine.shop_pick',return_value=('储君之冠',945,318,50,5)), \
             patch('vine.shop_funds',return_value=50), \
             patch('vine.shop_slot_empty',return_value=False), \
             patch('vine.shop_refresh',return_value=True):
            b.shop(self.shop)
        self.assertEqual(b.clicks,[(945,318),(802,646)])
        self.assertNotIn('储君之冠',b.owned)

    def test_shop_next_waits_without_reentering_purchases_or_replaying_next(self):
        self.shop[29:55,237:253]=220
        b=self.game(self.shop,self.shop,self.shop)
        b.shop_entered=True
        waits=self.after(b,3,self.begin)
        with patch('vine.shop_pick',side_effect=AssertionError('replayed purchase')):
            b.shop(self.shop)
        self.assertEqual(waits,[3,5,8])
        self.assertEqual(b.clicks,[(802,646),(802,646)])

    def test_background_refresh_interruption_resumes_same_game_without_spending(self):
        # The real interruption followed round six, with 27 clues left.
        self.shop[29:55,237:253]=220
        for core_item in (False,True):
            with self.subTest(core_item=core_item):
                b=self.game(self.shop,self.begin,self.loss,retry_loss=False)
                b.resume_keep=True
                b.round=6
                if core_item:
                    b.current_level=(5,1)
                    b.v.words.return_value=[('知情者1/2',145,170)]
                old=b.click
                delays=[]
                def click(x,y,delay=.19,*,entry_check=None):
                    if (x,y)==(499,645):
                        self.assertTrue(entry_check())
                        self.assertNotIn((499,645),b.clicks)
                        b.clicks.append((x,y))
                        raise core.AbortRequested('后台点击暂停',final=False)
                    return old(x,y,delay,entry_check=entry_check)
                def pause(t):
                    if t>=3:
                        delays.append(t)
                        if len(delays)>1:raise AssertionError('duplicate pause')
                b.click=click
                b.pause=pause
                with patch('vine.shop_pick',return_value=None) as pick, \
                     patch('vine.store_offers',return_value=[]), \
                     patch('vine.shop_funds',return_value=27), \
                     patch('vine.shop_refresh',return_value=True):
                    self.assertIn('竞秘失败',b.run())
                self.assertEqual(pick.call_count,0 if core_item else 1)
                self.assertEqual(b.clicks,[(499,645),(802,646),(640,646)])
                self.assertEqual(delays,[3])
                self.assertEqual((b.started,b.upgrades,b.played['成对'],b.spent),(1,3,2,0))

    def test_broken_purchase_only_credits_a_confirmed_receipt_once(self):
        self.shop[29:55,237:253]=220
        for funds in (None,27,24):
            with self.subTest(funds=funds):
                b=self.game(self.shop,self.begin)
                delays=[]
                def click(x,y,delay=.19,*,entry_check):
                    b.clicks.append((x,y))
                    self.assertTrue(entry_check())
                    if x==585:raise core.AbortRequested('焦点变化',final=False)
                    b.frames.pop(0)
                b.click=click
                b.pause=lambda t:delays.append(t) if t>=3 else None
                with patch('vine.shop_pick',return_value=('同心拉格',585,466,27,3)), \
                     patch('vine.shop_funds',return_value=funds), \
                     patch('vine.shop_slot_empty',return_value=False), \
                     patch('vine.shop_refresh',side_effect=AssertionError('paid refresh')):
                    b.shop(self.shop)
                self.assertEqual(delays,[3])
                self.assertEqual(b.clicks,[(585,466),(802,646)])
                self.assertEqual(b.upgrades,4 if funds==24 else 3)
                self.assertTrue(b.shop_entered)

    def test_reroll_false_then_new_page_never_clicks_next(self):
        b=self.game(self.shop)
        b.click=Mock(return_value=False)
        waits=self.after(b,1,self.begin)
        with patch('vine.shop_pick',return_value=None),patch('vine.shop_refresh',return_value=True), \
             patch('vine.shop_funds',return_value=27):
            b.shop(self.shop)
        self.assertEqual(waits,[3])
        self.assertEqual(b.click.call_count,1)
        self.assertEqual(b.click.call_args.args[:2],(499,645))

    def test_transient_capture_failure_after_press_stops_further_spending(self):
        for purchase in (False,True):
            with self.subTest(purchase=purchase):
                b=self.game(self.shop,self.shop,self.begin)
                original=b.wait
                interrupted=False
                def wait(*args,**kwargs):
                    nonlocal interrupted
                    if not interrupted:
                        interrupted=True
                        raise core.AbortRequested('焦点变化',final=False)
                    return original(*args,**kwargs)
                b.wait=wait
                pauses=[]
                b.pause=lambda t:pauses.append(t) if t>=3 else None
                offer=('同心拉格',585,466,27,3) if purchase else None
                with patch('vine.shop_pick',return_value=offer),patch('vine.shop_refresh',return_value=True), \
                     patch('vine.shop_funds',side_effect=lambda *a:24 if interrupted else 27):
                    b.shop(self.shop)
                self.assertEqual(pauses,[3])
                self.assertEqual(b.clicks,[(585,466) if purchase else (499,645),(802,646)])
                self.assertEqual(b.upgrades,4 if purchase else 3)

    def test_refresh_needs_new_tiles_and_lower_balance_before_another_order(self):
        changed=self.shop.copy()
        changed[189:317,295:392]=210
        for second,amount,confirmed in ((self.shop,24,False),(changed,80,False),(changed,0,True)):
            with self.subTest(amount=amount):
                b=self.game(self.shop,second,self.begin)
                def funds(*args):return amount if b.clicks else 27
                with patch('vine.shop_pick',return_value=None),patch('vine.shop_refresh',return_value=True), \
                     patch('vine.shop_funds',side_effect=funds):
                    b.shop(self.shop)
                self.assertEqual(b.clicks,[(499,645),(802,646)])
                self.assertEqual(any('已更换商品' in msg for msg in b.log),confirmed)

    def test_shop_stop_and_window_change_always_propagate(self):
        for reason in ('F8','游戏窗口已关闭或更换'):
            b=self.game(self.shop)
            b.click=Mock(side_effect=core.AbortRequested(reason))
            b.pause=Mock()
            with patch('vine.shop_pick',return_value=None),patch('vine.shop_refresh',return_value=True), \
                 patch('vine.shop_funds',return_value=27),self.assertRaisesRegex(core.AbortRequested,reason):
                b.shop(self.shop)
            b.click.assert_called_once()
            b.pause.assert_not_called()

    def test_next_interrupted_after_press_only_checks_the_following_page(self):
        b=self.game(self.shop,shop=False)
        b.click=Mock(side_effect=core.AbortRequested('焦点变化',final=False))
        waits=self.after(b,1,self.begin)
        b.shop(self.shop)
        self.assertEqual(waits,[3])
        self.assertEqual(b.click.call_count,1)
        self.assertEqual(b.click.call_args.args[:2],(802,646))

    def test_background_result_press_rechecks_the_same_page(self):
        victory=screen('success','win_info','loss_continue')
        class Preflight(Exception):pass
        for page,other in ((self.loss,victory),(victory,self.loss)):
            with self.subTest(loss=page is self.loss):
                b=TimedRun(page,rounds=2)
                def press(x,y,delay,*,entry_check):
                    self.assertEqual((x,y),(640,666))
                    self.assertTrue(entry_check())
                    b.frames=[other]
                    self.assertFalse(entry_check())
                    raise Preflight
                b.click=press
                with self.assertRaises(Preflight):b.run()

    def test_rules_sheet_can_be_dismissed_again_once_after_two_matching_frames(self):
        sheet=screen('board','rules')
        b=self.game(sheet,sheet,self.loss,retry_loss=False)
        b.resume_keep=True
        waits=[]
        def elapsed(t):
            if t>=3:
                waits.append(t)
                if len(waits)>1:raise AssertionError('unexpected additional pause')
        b.pause=elapsed
        with patch('vine.levels',return_value={'同族':3}):
            b.run()
        self.assertEqual(waits,[3])
        self.assertEqual(b.levels,{'同族':3})
        self.assertEqual(b.clicks,[(639,647)]*2)
        self.assertEqual(b.started,1)

    def test_resume_with_round_ledger_at_limit_preserves_the_open_game(self):
        b=self.game(self.loss,retry_loss=False)
        b.resume_keep=True
        b.ledger=Mock(rounds=1)
        b.ledger.spent.return_value=5
        b.spent=5
        b.last_play=self.nums,self.cards
        with patch('vine.round_checkpoint') as checkpoint:
            self.assertIn('竞秘失败',b.run())
        self.assertEqual((b.started,b.done,b.spent,b.round),(1,0,5,5))
        self.assertEqual((b.upgrades,b.played['成对'],b.levels),(3,2,{'同族':2}))
        self.assertEqual(b.owned,{'同盟'})
        self.assertEqual(b.last_play,(self.nums,self.cards))
        self.assertFalse(b.clicks)
        checkpoint.assert_called_once_with(b.ledger,1,vine_loss=True)

    def test_completed_standalone_task_cannot_reopen_on_previous_receipt_or_menu(self):
        for page in (screen('success','retry','leave'),screen('loss','received','retry','leave'),
                     screen('game_title','difficulty','start'),screen('hero','role_heading','role_next')):
            b=TimedRun(page,self.begin,rounds=1)
            b.started=b.done=1
            b.resume_keep=True
            b.round=14
            b.sample=Mock(side_effect=AssertionError('must stop before any new entry'))
            self.assertIn('已达到开局次数',b.run())
            self.assertEqual(b.clicks,[])

    def test_exhausted_standalone_budget_stops_before_retry(self):
        b=TimedRun(screen('success','retry','leave'),self.begin,rounds=2,claim=True,budget=10)
        b.started=b.done=1
        b.spent=10
        self.assertIn('已用完体力预算',b.run())
        self.assertFalse(b.clicks)

    def test_standalone_limit_preserves_existing_shop(self):
        b=self.game(self.shop,self.begin,self.loss,rounds=1,retry_loss=False)
        b.shop_entered=True
        with patch('vine.shop_pick',side_effect=AssertionError('no second purchase')):
            self.assertIn('竞秘失败',b.run())
        self.assertEqual((b.started,b.spent),(1,0))
        self.assertEqual(b.clicks,[(802,646),(640,646)])

    def test_restoring_a_run_on_another_menu_never_starts_over(self):
        b=self.game(self.table)
        b.resume_keep=True
        with patch('vine.stage',return_value='start'), self.assertRaises(core.AbortRequested):
            b.run()
        self.assertFalse(b.clicks)
        self.assertEqual(b.started,1)

    def test_cancellation_changed_window_and_payment_never_retry(self):
        for stop in ('F8','游戏窗口已更换','payment'):
            with self.subTest(stop=stop):
                b=self.game(self.table)
                b.pause=Mock()
                b.sample=Mock()
                if stop=='F8':b.pause.side_effect=core.AbortRequested(stop)
                elif stop=='payment':b.b.payment_check=Mock()
                else:b.sample.side_effect=core.AbortRequested(stop)
                with self.assertRaises(core.AbortRequested) as stopped:
                    b.reread('选牌反馈',lambda a,g:True,'操作未确认')
                self.assertTrue(stopped.exception.final)
                if stop=='payment':b.pause.assert_not_called()
                if stop in ('payment','F8'):b.sample.assert_not_called()
                else:b.sample.assert_called_once()
                self.assertFalse(b.clicks)
