"""Offline endgame planning. No capture, key or mouse input."""
from itertools import combinations
from random import Random
from unittest import TestCase

from vine_rules import DECK,Rules,best,pattern,plan,_choices


class GrowthStrategy(TestCase):
    cards='AY AR QY TR TG 7B 6Y 4G'.split()

    def test_growth_shop_is_opt_in_and_role_specific(self):
        from vine import SEALS,shop_order
        from collections import Counter
        for mode in ('smart','flush','classic'):
            self.assertNotIn('孤行之冠',shop_order(mode,Counter(),hero=5))
        for hero,level,second in ((5,1,'同乐之冠'),(5,2,'饱和集'),(2,1,'二进之冠')):
            order=shop_order('growth',Counter(),hero=hero,difficulty=level)
            self.assertEqual(order[:2],('孤行之冠',second))
            self.assertFalse(set(order)&SEALS)

    def test_requires_confirmed_crown_and_keeps_a_winning_hand(self):
        for mode in ('growth','smart'):
            self.assertEqual(plan(self.cards,Rules(),150,4,3,strategy=mode)[1].name,'双发')
        rules=Rules(informants=('orphan',))
        move=plan(self.cards,rules,300,4,2,strategy='growth')[1]
        self.assertEqual((move.name,len(move.picks),move.score),('散证',5,357))
        rules.unscored=4
        finish=plan(self.cards,rules,750,1,0,strategy='growth')[1]
        self.assertEqual(finish.name,'双发')
        self.assertEqual(finish.score,82*18)

    def test_only_unpaired_non_straight_non_flush(self):
        from vine_rules import growth_choice
        rules=Rules(informants=('orphan','alliance'))
        for hand in ('AY 2G 3Y 4B 5R','6Y 7G 8Y 9B TR','AY AR 3G 4B 7R','AY 8R 7Y 5R 2Y'):
            self.assertIsNone(growth_choice(hand.split(),rules))
        self.assertIsNone(growth_choice(self.cards,Rules()))

    def test_growth_only_once_after_progress(self):
        from vine import Vine,VinePlan
        from types import SimpleNamespace
        game=Vine(SimpleNamespace(),None,VinePlan(strategy='growth'),None)
        game.pending_growth=(2,3)
        game.confirm_growth(2,3)
        self.assertEqual(game.unscored,0)
        game.confirm_growth(2,2)
        game.confirm_growth(2,1)
        self.assertEqual(game.unscored,4)
        game.pending_growth=(2,1)
        game.confirm_growth(3,4)
        self.assertEqual(game.unscored,8)


class Strategy(TestCase):
    cards=tuple('AY AR QY TR TG 7B 6Y 4G'.split())

    def test_reported_first_round_finishes_with_double_pair(self):
        seal,move=plan(self.cards,Rules(discards=3),150,4,3,{'quill'})
        self.assertEqual((seal,move.name,move.picks,move.score),('','双发',(0,1,3,4),164))

    def test_two_separate_pairs_can_beat_a_single_double_pair(self):
        # One double pair is 164. Two separate pairs are 104 + 100.
        rules=Rules(discards=3)
        move=plan(self.cards,rules,200,2,3)[1]
        self.assertEqual((move.picks,move.score),((0,1),104))
        remaining=tuple(c for i,c in enumerate(self.cards) if i not in move.picks)
        self.assertEqual(best(remaining,rules).score,100)
        self.assertEqual(plan(self.cards,rules,200,1,0)[1].name,'双发')

    def test_last_play_cannot_submit_a_known_loss_while_a_draw_remains(self):
        cards='AY AB AG 7R 7Y 6Y 3B 2G'.split()
        self.assertEqual(best(cards,Rules()).score,642)
        # Three aces have an out to four of a kind for 992.
        turn=plan(cards,Rules(discards=1),900,1,1)[1]
        self.assertEqual((turn.name,turn.picks),('弃牌',(3,4,5,6,7)))
        self.assertEqual(plan(cards,Rules(),900,1,0)[1].name,'三二互证')

    def test_keep_four_toward_a_boosted_straight_or_flush(self):
        for hand,bonus,needed,drop in [
                ('AY KR QY JB 9G 7B 6Y 4G','run_mult',1300,(4,5,6,7)),
                ('AY KR QY JB 8Y 7B 6Y 4G','blood',1000,(1,3,5,7))]:
            turn=plan(hand.split(),Rules(informants=(bonus,),discards=1),needed,1,1)[1]
            self.assertEqual((turn.name,turn.picks),('弃牌',drop))

    def test_spare_bonus_is_not_assumed_after_second_to_last_discard(self):
        cards='AY AR QY JB 9G 7B 6Y 4G'.split()
        rules=Rules(informants=('spare',),discards=2)
        move=plan(cards,rules,2000,2,2)[1]
        self.assertEqual((move.name,move.score),('成对',884))
        self.assertEqual(rules.discards,2)

    def test_fast_scoring_preserves_every_legal_subset_and_duplicate_slot(self):
        rng=Random(319)
        cases=['AY 2Y 3Y 4Y 5Y 5Y 5B 5G'.split(),'TB TY TR 5G 5G 5R 6R 7Y'.split()]
        cases.extend(rng.choices(DECK,k=8) for _ in range(75))
        for cards in cases:
            rules=Rules(informants=('heir','wind'),marks={4:'quill'})
            expected={}
            for n in range(1,6):
                for idx in combinations(range(8),n):
                    hand=[cards[i] for i in idx]
                    name=pattern(hand)
                    if name:expected[idx]=(name,rules.score(name,hand,idx))
            moves=_choices(cards,rules)
            self.assertEqual(len(moves),len(expected))
            self.assertEqual({m.picks:(m.name,m.score) for m in moves},expected)

    def test_keep_known_rose_conversion_instead_of_spending_the_four(self):
        rules=Rules({'同族':(65,9)},('crown','chain','blood'),4)
        cards='AR KR TG 6B 4R 4B 4G 2G'.split()
        seal,turn=plan(cards,rules,1500,4,4,{'quill','rose'})
        self.assertEqual((seal,turn.name,turn.picks),('','弃牌',(3,5,6,7)))
        # Feed the observed replacement cards. The resulting flush beats 1500.
        drawn='AR KR TY TG 9R 8G 4R 3Y'.split()
        rules.discards=3
        seal,turn=plan(drawn,rules,1500,4,3,{'quill','rose'})
        self.assertEqual((seal,turn.score),('rose',1557))
        self.assertEqual([drawn[i][0] for i in turn.picks],['T','8'])


class QuickStrategy(TestCase):
    def decide(self,hand,need=500,plays=4,discards=4,strategy='smart',effects=(),seen=()):
        rules=Rules(informants=effects,discards=discards)
        return plan(hand.split(),rules,need,plays,discards,strategy=strategy,seen=seen)[1]

    def test_default_strategy_is_flush(self):
        from vine import VinePlan
        self.assertEqual(VinePlan().strategy,'flush')

    def test_blue_opening_then_full_house(self):
        # BV1yvmSzEEsk, 00:59 and 01:12. Indices refer to screen order.
        opening='AB KR KG QY 9B 6B 5G 3G'
        for strategy in ('smart','flush'):
            draw=self.decide(opening,150,strategy=strategy)
            self.assertEqual((draw.name,draw.picks),('弃牌',(1,2,3,6,7)))
            move=self.decide('AR AB TB 9B 8G 6Y 6B 6G',150,discards=3,strategy=strategy)
            self.assertEqual((move.name,move.picks,move.score),('三二互证',(0,1,5,6,7),600))
        self.assertEqual(self.decide(opening,150,strategy='classic').name,'成对')

    def test_feathers_then_cash_out_or_conserve(self):
        hand='JY TR 2R KB KG JG 6G 3G'
        self.assertEqual(self.decide(hand,strategy='flush').picks,(0,1,2,3))
        self.assertEqual(self.decide(hand,150,strategy='flush').name,'双发')
        self.assertEqual(self.decide(hand,discards=1,strategy='flush').name,'双发')
        self.assertEqual(self.decide(hand,plays=1,discards=1,strategy='flush').name,'弃牌')
        self.assertEqual(self.decide(hand,plays=1,discards=0,strategy='flush').name,'双发')
        self.assertEqual(self.decide('KG JG TG 6G 3G 8Y QR 7B',strategy='flush').name,'同族')

    def test_known_outs_and_suit_bonuses_break_ties(self):
        hand='AB KB 9B 7G 5G 2G QR 4Y'
        self.assertEqual(self.decide(hand,strategy='flush').picks,(3,4,5,6,7))
        for extra in (dict(effects=('wind',)),dict(seen={'TB','JB','3B'})):
            self.assertEqual(self.decide(hand,strategy='flush',**extra).picks,(0,1,2,6,7))

    def test_alliance_keeps_original_suit_bonuses_and_ranks(self):
        hand='AB KG QB JG TB 2R 5R 7Y'
        united=self.decide(hand,effects=('alliance','snow'))
        self.assertEqual((united.name,united.score),('族中秘闻',151*19))
        # Scoring without alliance stays unchanged; rollout may choose a faster discard.
        self.assertEqual(best(hand.split(),Rules(discards=4)).name,'连环')
        repeated='AB AG QB JG TB 2R 5R 7Y'
        self.assertEqual(self.decide(repeated,effects=('alliance',)).name,'同族')
        self.assertEqual(self.decide('AY KR QY JR TY 2B 5G 7G',effects=('alliance',)).name,'族中秘闻')

    def test_heir_bonus_counts_each_unmarked_card_once_on_even_retrigger(self):
        rules=Rules(informants=('heir','even','even_mult'))
        self.assertEqual(rules.score('连环','6G 5Y 4R 3G 2B'.split()),3306)
        self.assertEqual(rules.score('连环','QY JG TR 9B 8R'.split()),3600)
        self.assertEqual(rules.score('散证',['8G']),319)
        self.assertEqual(rules.score('散证',['6G']),275)

    def test_last_redraw_is_spent_when_keeping_it_cannot_reach_the_target(self):
        hand='2Y 5Y 9Y KY 3B 7R JG 4G'.split()
        move=plan(hand,Rules(discards=1),15000,4,1,strategy='flush',seen=hand)[1]
        self.assertEqual((move.name,move.picks,move.reason),
                         ('弃牌',(4,5,6,7),'留4张月牙，追同族'))
        # Repeating the current best hand can reach 80, so keep the redraw.
        move=plan(hand,Rules(discards=1),80,4,1,strategy='flush',seen=hand)[1]
        self.assertEqual((move.name,move.reason),('散证','保留弃牌次数，先拿分'))

    def test_paired_forecast_is_repeatable_and_never_selects_absent_cards(self):
        hand='AY AR QB QG 9G 7B 6Y 4G'
        move=self.decide(hand,1200,plays=2,effects=('pair_mult',))
        self.assertEqual(move,self.decide(hand,1200,plays=2,effects=('pair_mult',)))
        self.assertTrue(1<=len(move.picks)<=5)
        self.assertEqual(tuple(sorted(set(move.picks))),move.picks)
        self.assertTrue(set(move.picks)<=set(range(8)))
        self.assertEqual(self.decide(hand,900,plays=1,discards=1).name,'弃牌')

    def test_planning_does_not_depend_on_machine_speed_or_nested_redraw(self):
        from unittest.mock import patch
        with patch('vine_rules.time.monotonic') as timer,patch('vine_rules._redraw') as nested:
            self.decide('AY AR QB QG 9G 7B 6Y 4G',1200,plays=2,effects=('pair_mult',))
        timer.assert_not_called()
        nested.assert_not_called()

    def test_ten_cards_keep_four_of_a_suit_and_drop_at_most_five(self):
        hand='AY 9Y 6Y 2Y KR 8R 3G 7G TB 4B'
        move=self.decide(hand,1500,plays=3,discards=2,strategy='flush')
        self.assertEqual((move.name,move.picks),('弃牌',(5,6,7,8,9)))

    def test_do_not_break_a_made_flush_to_draw_another(self):
        hand='AY QY 9Y 5Y 2Y JR 8R 6R 4G 3B'
        for strategy in ('smart','flush'):
            move=self.decide(hand,1300,plays=3,discards=2,strategy=strategy,effects=('blood',))
            self.assertEqual((move.name,move.picks),('同族',(0,1,2,3,4)))

    def test_last_stand_saves_double_pair_for_tripled_final_play(self):
        cards='AB KY KB 9Y 9G 6R 5G 4G'.split()
        rules=Rules(informants=('last_stand',),discards=2)
        for strategy in ('classic','smart','flush'):
            first=plan(cards,rules,489,2,2,strategy=strategy)[1]
            self.assertEqual((first.picks,first.score),((0,),21))
            last=plan(cards[1:],rules,468,1,2,strategy=strategy)[1]
            self.assertEqual((last.name,last.score),('双发',468))
        self.assertFalse(rules.last_play)

    def test_final_play_always_tries_redraw_before_a_certain_loss(self):
        for strategy in ('smart','flush'):
            move=self.decide('AY QY 9Y 5Y 2Y JR 8R 6R 4G 3B',5000,
                             plays=1,discards=1,strategy=strategy)
            self.assertEqual(move.name,'弃牌')
            self.assertTrue(1<=len(move.picks)<=5)

    def test_full_forecast_compares_a_synergy_play_without_discards(self):
        from unittest.mock import patch
        cards='AB KY KB 9Y 9G 6R 5G 4G'.split()
        sample=('KR','9B','TR','JR')
        def controlled(cards,rules,needed,plays,discards,sample,action,full=False):
            return (needed,0) if action.picks==(0,) else (0,0)
        for strategy in ('smart','flush'):
            with self.subTest(strategy=strategy):
                with patch('vine_rules._samples',return_value=[sample]*8), \
                        patch('vine_rules._play_out',side_effect=controlled):
                    move=plan(cards,Rules(),230,2,0,strategy=strategy,seen=cards)[1]
                self.assertEqual((move.name,move.picks),('散证',(0,)))
        self.assertEqual(plan(cards,Rules(),230,2,0,strategy='classic',seen=cards)[1].name,'双发')

    def test_full_forecast_compares_alternate_flush_members(self):
        from unittest.mock import patch
        cards='QY QG JY JB TY 7Y 6Y 2Y'.split()
        sample=('KR','9B','TR','JR','8B')
        preferred=(0,2,4,5,7)
        def controlled(cards,rules,needed,plays,discards,sample,action,full=False):
            win=action.name=='同族' and action.picks==preferred
            return (needed,0) if win else (0,0)
        with patch('vine_rules._samples',return_value=[sample]*8), \
                patch('vine_rules._play_out',side_effect=controlled):
            move=plan(cards,Rules(),764,2,0,strategy='flush',seen=cards)[1]
        self.assertEqual((move.name,move.picks),('同族',preferred))

    def test_shop_targets_played_types_but_respects_price_and_capacity(self):
        from collections import Counter
        from unittest.mock import Mock,patch
        from vine import shop_order,shop_pick,VinePlan
        played=Counter({'三二互证':4,'连环':2})
        reader=Mock()
        reader.words.return_value=[('知情者5/5',0,0)]
        items=[('同盟',7,1,1),('同心拉格',3,2,2),('烟熏拉格',3,3,3),('挑剔',1,4,4)]
        with patch('vine.store_offers',return_value=items),patch('vine.shop_funds',return_value=7):
            def pick(key):return shop_pick(reader,None,set(),shop_order(key,played))
            self.assertEqual(pick('smart')[0],'烟熏拉格')
            self.assertEqual(pick('flush')[0],'同心拉格')
            reader.words.return_value=[('知情者4/5',0,0)]
            self.assertEqual(pick('smart')[0],'烟熏拉格')
            self.assertEqual(pick('classic')[0],'同心拉格')
            items[:]=[items[-1]]
            self.assertIsNone(pick('flush'))
        with self.assertRaises(ValueError):VinePlan(strategy='invalid')


class FullRoundRollout(TestCase):
    def test_first_simulated_refill_uses_the_actual_plays_left(self):
        from vine_rules import Choice,_play_out
        cards='AB KY KB 9Y 9G 6R 5G 4G'.split()
        rules=Rules(informants=('last_stand',))
        move=Choice('散证',(0,),21)
        self.assertEqual(_play_out(cards,rules,489,2,0,('2R',),move,full=True),(489,0))
        self.assertEqual(_play_out(cards,rules,489,3,0,('2R',),move,full=True),(177,1))

    def test_paired_decks_exclude_seen_cards_and_balance_first_draw(self):
        from vine_rules import _samples,FACE_CARDS
        cards='AY 9Y 6Y 2Y 8R 3G 7G TB'.split()
        seen=FACE_CARDS | {'9R','8G'}
        available=set(DECK)-seen-set(cards)
        decks=_samples(cards,seen,48)
        self.assertEqual(decks,_samples(cards,seen,48))
        self.assertEqual(len(decks),48)
        self.assertEqual({d[0] for d in decks[:len(available)]},available)
        for deck in decks:
            self.assertEqual(len(deck),len(available))
            self.assertEqual(set(deck),available)

    def test_low_score_play_can_preserve_kings_for_the_last_hand(self):
        try:
            from vine_rules import Choice,_play_out
        except ImportError as exc:
            self.fail(f'整回合推演接口尚未实现：{exc}')
        cards='AB KY KB 9Y 9G 6R 5G 4G'.split()
        rules=Rules()
        sample=('KR','9B','TR','JR')
        single=Choice('散证',(0,),21)
        self.assertEqual(_play_out(cards,rules,230,2,0,sample,single,full=True),(669,0))
        two_pair=best(cards,rules)
        self.assertEqual((two_pair.name,two_pair.picks,two_pair.score),('双发',(1,2,3,4),156))
        self.assertEqual(_play_out(cards,rules,230,2,0,sample,two_pair,full=True),(177,0))

    def test_discard_consumes_no_play_and_refills_before_scoring(self):
        try:
            from vine_rules import Choice,_play_out
        except ImportError as exc:
            self.fail(f'整回合推演接口尚未实现：{exc}')
        cards='AB KY KB 9Y 9G 6R 5G 4G'.split()
        action=Choice('弃牌',(5,6,7),0)
        sample=('KR','TR','JR','9B','8B')
        result=_play_out(cards,Rules(discards=1),250,2,1,sample,action,full=True)
        self.assertEqual(result,(648,1))


class ForecastSafety(TestCase):
    def test_exhausted_budget_falls_back_to_two_step_forecast(self):
        from vine_rules import _choices,_flush_draws,_forecast
        cards='2Y 5Y 9Y KY 3B 7R JG 4G'.split()
        rules=Rules(discards=1)
        moves=_choices(cards,rules)
        draws=_flush_draws(cards,rules,cards)
        args=(cards,rules,moves,15000,4,1,cards,draws)
        expected=_forecast(*args,full=False)
        self.assertEqual(_forecast(*args,full=True,deadline=0),expected)

    def test_rollout_does_not_mutate_rules(self):
        from copy import deepcopy
        from vine_rules import Choice,_play_out
        cards='AB KY KB 9Y 9G 6R 5G 4G'.split()
        rules=Rules(informants=('rhythm',),discards=1,marks={'AB':'quill'})
        original=deepcopy(rules)
        action=Choice('弃牌',(5,6,7),0)
        sample=('KR','TR','JR','9B','8B')
        _play_out(cards,rules,250,2,1,sample,action,full=True)
        self.assertEqual(rules,original)

    def test_rollout_error_falls_back_to_two_step_forecast(self):
        from vine_rules import _choices,_flush_draws,_forecast
        cards='2Y 5Y 9Y KY 3B 7R JG 4G'.split()
        rules=Rules(discards=1)
        moves=_choices(cards,rules)
        draws=_flush_draws(cards,rules,cards)
        args=(cards,rules,moves,15000,4,1,cards,draws)
        def fail_only_full(cards,rules,needed,plays,discards,sample,action,full=False):
            if full:raise ValueError('invalid simulated hand')
            return 0,plays
        from unittest.mock import patch
        with patch('vine_rules._play_out',side_effect=fail_only_full):
            expected=_forecast(*args,full=False)
            self.assertEqual(_forecast(*args,full=True),expected)
