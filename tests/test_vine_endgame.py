"""Offline regression hands from the 14/14 Moon/Feather run."""
from collections import Counter
from unittest import TestCase
from unittest.mock import Mock,patch

from tests.test_vine_takeover import Run,screen
from vine_rules import Rules,_samples,_unseen,plan
from vine_vision import levels


class LateHands(TestCase):
    effects=('snow','spare','saving','heir','rapport')
    upgraded={'同族':(80,12),'双发':(80,6)}

    def choose(self,cards,need,discards,plays,**extra):
        hand=cards.split()
        rules=Rules(self.upgraded,self.effects,discards,moon_feather=True,**extra)
        return plan(hand,rules,need,plays,discards,{'quill'},strategy='flush',seen=set(hand))[1]

    def test_do_not_discard_five_feathers_for_three_moons_when_behind_pace(self):
        move=self.choose('AY AG TG 8Y 7G 6G 5G 3Y',37500,3,4)
        self.assertEqual((move.name,move.picks,move.score),('同族',(1,2,4,5,6),7733))

    def test_double_pairs_match_recorded_score_changes(self):
        second=self.choose('KY QY QG 9G 6G 4Y 2Y 2G',37500-6734,2,3)
        third=self.choose('KY JG 9G 9G 6Y 6G 4Y 3Y',37500-13288,2,2)
        self.assertEqual((second.name,second.score),('双发',13288-6734))
        self.assertEqual((third.name,third.score),('双发',20016-13288))

    def test_gold_moon_only_triggers_on_scoring_moons(self):
        # Round 8 had a Moon in hand, but all five scoring cards were Feathers.
        cards='AY KG QG JG 9G 8G 7G 7G'.split()
        effects=('flush_mult','rose_bonus','elite','wind','gold_moon')
        rules=Rules({'双发':(80,6)},effects,2)
        move=plan(cards,rules,6000,4,2,strategy='flush')[1]
        self.assertEqual((move.name,move.picks,move.score),('同族',(1,2,3,4,5),5797))
        self.assertEqual(rules.score('同族','KY JY TY 8Y 5Y'.split()),153*31)
        self.assertEqual(rules.score('双发','QY QG 7G 7G'.split()),174*18)
        self.assertEqual(Rules(informants=('gold_moon',)).score('散证',['AG']),21)
        self.assertEqual(Rules(informants=('gold_moon',)).score('散证',['AY']),84)

    def test_matching_suits_in_a_converted_full_house_keep_the_flush_bonus(self):
        # In the recorded run these two hands used the same informants.
        # Check only the difference, without assuming a run-wide flat bonus.
        effects=('twin','pairs_plus','coronation','even_mult','flush_mult')
        rules=Rules(informants=effects,moon_feather=True)
        mixed='QG QG 6Y 6Y 6G'.split()
        pure='JY JY 6Y 6Y 6Y'.split()
        self.assertEqual(rules.score('三二互证',mixed)-rules.score('三二互证',pure),
                         7992-(12880-6072))
        self.assertEqual(rules.score('三二互证',pure)-rules.score('三二互证','JY JG 6Y 6Y 6Y'.split()),
                         148*10)
        self.assertEqual(Rules().score('三二互证',pure),98*6)

    def test_last_hand_does_not_destroy_the_spare_bonus_for_a_worse_ceiling(self):
        cards='KY KY KG JG 5Y 4Y 3Y 3G'
        move=self.choose(cards,37500-20016,2,1)
        self.assertEqual((move.name,move.score),('三二互证',6851))
        last=self.choose('AG KY KY KG 6Y 4G 3Y 3G',37500-20016,0,1)
        self.assertEqual(last.score,2736)

    def test_draws_remain_available_with_unmodelled_effect_or_better_upgrade(self):
        hand='KY KY KG JG 5Y 4Y 3Y 3G'.split()
        for rules in (Rules(self.upgraded,(*self.effects,'unknown'),2),
                      Rules({**self.upgraded,'族中秘闻':(180,25)},self.effects,2)):
            move=plan(hand,rules,8000,1,2,strategy='flush')[1]
            self.assertEqual(move.name,'弃牌')

    def test_partial_sheet_does_not_forget_an_earlier_verified_upgrade(self):
        b=Run(screen('table','hand8','empty'))
        b.levels={'双发':(80,6),'同族':(70,10)}
        with patch('vine.levels',return_value={'同族':(80,12)}):
            b.close_rules(screen('rules','board'))
        self.assertEqual(b.levels,self.upgraded)
        self.assertFalse(b.clicks)

    def test_missing_upgraded_multiplier_needs_a_real_digit(self):
        v=Mock()
        v.words.side_effect=lambda a,x,*args:[('80',581,457)] if x==520 else []
        for value,expected in (('6',{'双发':(80,6)}),('',{}),('2',{}),('坏',{})):
            v.read_digits.return_value=value
            self.assertEqual(levels(v,screen('rules','board')),expected)


class MoonFeatherDeck(TestCase):
    opening='AG AG JG TG 9Y 6G 3Y 2Y'.split()
    second='QG 9Y 9Y 8G 6Y 5Y 3Y 2Y'.split()

    def test_round_13_pool_matches_six_observed_hands(self):
        # Transcribed from hand-17 through hand-22. The deck counter is an
        # independent observation, not an input to the planner.
        rows=[
            ('KG TG 8Y 8Y 5Y 5G 4Y 4Y',    0,3,4,44),
            ('AY AG KG TG 8G 6Y 5G 2G',    0,2,4,39),
            ('AY QY 7Y 7G 6Y 5Y 3G 2G', 3844,2,3,34),
            ('TY 7G 6G 5G 4G 3G 2Y 2G', 7533,2,2,29),
            ('JG TY TY TY 9Y 8G 2Y 2G',19783,2,1,24),
            ('AY JY JG 8G 7Y 7G 4G 2G',19783,1,1,19),
        ]
        table=screen('table','wax','hand8','empty')
        b=Run(table)
        b.owned={'同乐之冠','上流阶层','长风之冠','血蔷之冠','金月之冠'}
        b.levels={'族中秘闻':(220,25),'双发':(100,8)}
        with (patch('vine.read_hand') as hand,patch('vine.counters') as counters,
              patch('vine.stamps',return_value={'quill':1099}),
              patch('vine.plan',wraps=plan) as choose,patch.object(b,'table_wait'),
              patch.object(b,'set_selection',return_value=table),patch.object(b,'ui_click',return_value=True),
              patch.object(b,'wait_submitted') as confirm,patch.object(b,'stamp') as stamp):
            for text,score,discards,plays,left in rows:
                cards=hand.return_value=tuple(text.split())
                counters.return_value=(13,score,25000,discards,plays,14)
                confirm.return_value=(counters.return_value,cards)
                b.play(table)
                rules=choose.call_args.args[1]
                self.assertTrue(rules.moon_feather)
                pool=_unseen(cards,choose.call_args.kwargs['seen'],True)
                self.assertEqual(len(pool),left)
                if left<=24:self.assertFalse(any(c[0]=='T' for c in pool))
            stamp.assert_called_once()
            name,_,move,_=stamp.call_args.args
            self.assertEqual((name,move.picks,move.score),('quill',(1,2),5432))
            # The proposed stamp, or another view of it, spends no cards.
            b.play(table)
            self.assertEqual(sum(b.used_cards.values()),25)
            counters.return_value=(14,0,37500,3,4,14)
            b.play(table)
            self.assertFalse(b.used_cards)
            self.assertEqual(len(_unseen(cards,choose.call_args.kwargs['seen'],True)),44)

    def test_converted_suit_does_not_create_extra_copies(self):
        for known,remaining in [('TY TY TY',1),('TY TY TY TG',0),('TY TY TY TY',0)]:
            pool=_unseen((),Counter(known.split()),True)
            self.assertEqual(sum(c[0]=='T' for c in pool),remaining)
            self.assertNotIn('TY',pool)
        self.assertEqual(len(_unseen((),{'TY'},False)),51)

    def test_conversion_and_quill_marks_are_not_redraws(self):
        table=screen('table','wax','hand8','empty')
        b=Run(table,advice=True)
        b.current_level=(6,0)
        with (patch('vine.read_hand') as hand,patch('vine.counters',return_value=(9,3534,8000,3,3,14)),
              patch('vine.plan',wraps=plan) as choose,patch('vine.quill_marks') as marks):
            for text,stamp in [('AG KY QY TG 6G 3G 2Y 2G',{}),
                               ('AY KY QY TY 6Y 3G 2Y 2G',{}),
                               ('AY KY QY TY 6Y 3G 2Y 2G',{'KY':'quill','QY':'quill'})]:
                hand.return_value=tuple(text.split())
                marks.return_value=stamp
                b.play(table)
                self.assertEqual(choose.call_args.kwargs['seen'],Counter(hand.return_value))
                self.assertFalse(b.used_cards)

    def test_replaced_copy_can_have_the_same_face_but_counts_once(self):
        old=tuple('KG TG 8Y 8Y 5Y 5G 4Y 4Y'.split())
        new=tuple('KG TG 8Y 8Y 5Y 5G 4Y 2G'.split())
        b=Run()
        b.last_play=(13,0,25000,3,4,14),old
        b.pending_draw=True,(0,6)
        # KG was discarded then replaced by another KG.
        for _ in range(2):b.confirm_draw((13,0,25000,2,4,14),new)
        self.assertEqual(b.used_cards,Counter(('KG','4Y')))
        self.assertNotIn('KG',_unseen(new,b.used_cards+Counter(new),True))

    def test_one_twin_needs_three_separate_plays_and_enough_distinct_faces(self):
        table=screen('table','wax','hand8','empty')
        b=Run(table)
        hands=['AY AG JY JG 9G 4G 3Y 3Y','AG KY TG 9Y 8Y 6Y 5Y 3Y','AY AG KY QY JY JG 7Y 7G']
        def submit(current,hand):
            b.last_play=None
            cards=tuple(hand.split())
            with patch('vine.read_hand',return_value=cards), \
                 patch('vine.counters',return_value=(current,0,150,3,4,14)), \
                 patch.object(b,'set_selection',return_value=table), \
                 patch.object(b,'table_wait'),patch.object(b,'ui_click',return_value=True):
                b.play(table)
        submit(1,hands[0])
        submit(2,hands[1])
        submit(2,hands[2])
        self.assertFalse(b._veto_suit_purchase('血蔷之冠'))
        self.assertEqual(len(b._moon_openers),2)
        submit(3,hands[2])
        self.assertFalse(b._moon_feather())
        self.assertTrue(b._veto_suit_purchase('血蔷之冠'))
        self.assertFalse(b._veto_suit_purchase('同乐之冠'))
        self.assertIsNone(b.current_level)
        b._moon_feather(('AR',))
        self.assertFalse(b._veto_suit_purchase('血蔷之冠'))
        self.assertFalse(b._moon_openers)

    def test_ordinary_deck_small_sample_and_new_game_keep_original_policy(self):
        failed=screen('loss','loss_again','loss_reward','chest')
        b=Run(failed,screen('begin','foe'),failed,rounds=2)
        b._moon_feather(self.opening)
        b._moon_openers={i:tuple(self.opening) for i in (1,2,3)}
        self.assertFalse(b._veto_suit_purchase('霜雪之冠'))
        b._moon_feather(self.second)
        self.assertTrue(b._veto_suit_purchase('霜雪之冠'))
        b.run()
        self.assertEqual(b._paired_ranks,set())
        self.assertFalse(b._moon_openers)
        self.assertFalse(b._veto_suit_purchase('霜雪之冠'))
        b._moon_feather('AB AY AG KR JY 9G 2G 3Y'.split())
        self.assertFalse(b._veto_suit_purchase('霜雪之冠'))

    def test_distinct_evidence_only_and_contradiction_invalidates_for_this_game(self):
        b=Run()
        self.assertFalse(b._moon_feather(self.opening))
        self.assertFalse(b._moon_feather(self.opening))
        self.assertTrue(b._moon_feather(self.second))
        self.assertIsNone(b.current_level)
        self.assertFalse(b._moon_feather(['QB',*self.opening[1:]]))
        self.assertFalse(b._moon_feather(self.opening))
        self.assertFalse(b._moon_feather(self.second))
        other=Run()
        other.current_level=(3,0)
        other._moon_feather(self.opening)
        self.assertFalse(other._moon_feather(self.second))

    def test_disallowed_suit_cannot_trigger_an_alternative_purchase_or_reroll(self):
        shop=screen('shop','next')
        b=Run(shop,screen('begin','foe'))
        b._moon_feather(self.opening)
        b._moon_feather(self.second)
        with patch('vine.shop_pick',return_value=('霜雪之冠',945,318,24,5)) as pick, \
             patch('vine.shop_refresh',side_effect=AssertionError('unexpected refresh')):
            b.shop(shop)
        pick.assert_called_once()
        self.assertEqual(b.clicks,[(802,646)])
        self.assertEqual(b.owned,set())
        self.assertIsNone(b.current_level)

    def test_draws_keep_second_copies_but_cannot_recreate_seen_twins(self):
        seen=set(self.opening)|{'KY'}
        deck=_unseen(self.opening,seen,True)
        self.assertEqual(len(deck),43)
        self.assertEqual((deck.count('AG'),deck.count('JG'),deck.count('KY')),(0,1,1))
        self.assertEqual({c[1] for c in deck},{'Y','G'})
        samples=_samples(self.opening,seen,43,moon_feather=True)
        self.assertEqual(Counter(d[0] for d in samples),Counter(deck))
        for sample in samples:self.assertEqual(Counter(sample),Counter(deck))
