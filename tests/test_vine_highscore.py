from unittest import TestCase
from unittest.mock import patch
from vine_rules import Rules,plan,STRATEGIES

class HighScore(TestCase):
    cards='AY AR QY TR TG 7B 6Y 4G'.split()
    def choose(self,need,p,d,seals=(),cards=None,effects=()):
        return plan(cards or self.cards,Rules(discards=d,informants=effects),need,p,d,seals,strategy='highscore')

    def test_finish(self):
        self.assertIn('highscore',STRATEGIES)
        self.assertEqual(self.choose(150,1,2)[1].score,164)
        self.assertEqual(self.choose(130,1,2,('quill',))[0],'')
        self.assertEqual(self.choose(150,1,2,('quill',))[0],'quill')

    def test_separate_pairs(self):
        self.assertEqual(self.choose(200,2,2)[1].score,104)

    def test_bonus_uses_whole_round_and_rounds_up(self):
        def seal(target):
            return plan(self.cards,Rules(),100,1,0,('quill',),
                        strategy='highscore',round_target=target)[0]
        # The visible hand scores 164. A bonus of 64 is free, 65 needs a seal.
        self.assertEqual(seal(320),'')
        self.assertEqual(seal(321),'quill')
        self.assertEqual(seal(900),'quill')

    def test_forecast_counts_round_bonus_not_remaining_gap(self):
        with patch('vine_rules._play_out',return_value=(1100,0)):
            move=plan(self.cards,Rules(),900,3,2,strategy='highscore',round_target=1500)[1]
        self.assertIn('达标 192/192',move.reason)
        self.assertTrue(move.reason.endswith(' 0/192'))

    def test_timeout_cannot_shorten_highscore_search(self):
        from vine_rules import _choices,_flush_draws,_forecast
        rules=Rules(discards=2)
        args=(self.cards,rules,_choices(self.cards,rules),900,3,2,(),
              _flush_draws(self.cards,rules,()))
        batches=[]
        expected=_forecast(*args,full=True,highscore=True)
        actual=_forecast(*args,full=True,highscore=True,deadline=0,
                         progress=lambda n,total:batches.append((n,total)))
        self.assertEqual(actual,expected)
        self.assertEqual(batches[-1],(192,192))

    def test_stop_does_not_trigger_another_forecast(self):
        def stop(done,count):
            raise InterruptedError('stop')
        with self.assertRaises(InterruptedError):
            plan(self.cards,Rules(),900,3,2,strategy='highscore',progress=stop)

    def test_final_multiplier(self):
        self.assertEqual(self.choose(489,2,2,(), 'AB KY KB 9Y 9G 6R 5G 4G'.split(),('last_stand',))[1].score,21)

    def test_redraw(self):
        a=self.choose(900,1,1)[1]
        self.assertEqual(a.name,'弃牌')
        self.assertTrue(1<=len(a.picks)<=5)
        self.assertEqual(a,self.choose(900,1,1)[1])
        self.assertEqual(self.choose(900,1,0)[1].score,164)

    def test_run(self):
        a=self.choose(1440,1,1,(),'AY KR QY JB 9G 7B 6Y 4G'.split(),('run_mult',))[1]
        self.assertEqual(a.picks,(4,5,6,7))



class CycleTest(TestCase):
    def test_spares_are_not_scored(self):
        from vine_rules import _cycle
        for hand,name,n in [('AY AR 2B 5R 8G','成对',2),('AY AR 2B 2G 8G','双发',4),
                            ('AY AR AB 5R 8G','三方',3),('AY 3R 2B 5R 8G','散证',1)]:
            cards=hand.split()
            move=_cycle(cards,range(5),Rules())
            self.assertEqual((move.name,move.picks,move.score),
                             (name,tuple(range(5)),Rules().score(name,cards[:n])))
    def test_made_hands_not_mislabeled(self):
        from vine_rules import _cycle
        for hand in ('AY 2R 3B 4G 5B','AY 2Y 3Y 6Y 9Y','AY AR AB 2B 2G'):
            self.assertIsNone(_cycle(hand.split(),range(5),Rules()))
    def test_simulation_limit_and_real_slots(self):
        cards='TY QG 5Y 6B 9Y JG 5B 9G'.split()
        for clues in (True,False):
            move=plan(cards,Rules(discards=2),900,3,2,strategy='highscore',save_clues=clues)[1]
            self.assertIn('/192',move.reason)
            self.assertTrue(1<=len(set(move.picks))==len(move.picks)<=5)
            self.assertTrue(set(move.picks)<=set(range(8)))

class ShoppingTest(TestCase):
    def test_anchor_before_seal(self):
        from vine import shop_order
        from collections import Counter
        for hero in (None,1,2,3,4,5,6):
            order=shop_order('highscore',Counter(),hero=hero)
            self.assertLess(order.index('公信之冠'),order.index('趋光'))
            self.assertEqual(len(order),len(set(order)))
        self.assertNotIn('同盟',order)
        self.assertNotIn('加冕',shop_order('highscore',Counter(),hero=3))
    def test_select_upgrade(self):
        from vine import shop_order
        from collections import Counter
        for core,upgrade in [('顺与从','五月拉格'),('同盟','同心拉格')]:
            order=shop_order('highscore',Counter({'双发':5,'成对':3}),{core})
            self.assertLess(order.index(upgrade),order.index('琥珀拉格'))
    def test_traps_excluded_and_slot_discipline(self):
        from vine import shop_order,highscore_core_items
        from collections import Counter
        for owned in (set(),{'同盟'},{'加冕','安可','同谋','金月之冠'}):
            order=shop_order('highscore',Counter(),owned)
            for trap in ('二进之冠','穷途之冠','孤行之冠'):
                self.assertNotIn(trap,order)
        # When 4+ slots are already filled, low-impact fillers should not clog remaining slots.
        late_order=shop_order('highscore',Counter(),{'同盟','同谋','金月之冠','节俭'})
        self.assertNotIn('饱和集',late_order)
        self.assertIn('加冕',late_order)
        self.assertIn('同乐之冠',late_order)
        # Core reroll list must include synergy payoffs so 同乐之冠 is not rerolled away under 同盟.
        core=highscore_core_items({'同盟'},shop_order('highscore',Counter(),{'同盟'}),cap=6)
        self.assertIn('同乐之冠',core)
        self.assertIn('加冕',core)
    def test_trust_values_all_lagers(self):
        from vine import shop_order,LAGERS
        from collections import Counter
        order=shop_order('highscore',Counter(),{'公信之冠'})
        for lager in LAGERS.values():
            self.assertIn(lager,order)
    def test_coronation_keeps_king_and_queen_on_redraw(self):
        # With 加冕 + 安可 at a high target, redraw should preserve K/Q instead of discarding them.
        cards='KR QY 8B 7B 6B 5G 4G 2R'.split()
        _,act=plan(cards,Rules(discards=2,informants=('coronation','encore')),
                   20000,2,2,strategy='highscore')
        self.assertEqual(act.name,'弃牌')
        self.assertNotIn(0,act.picks)
        self.assertNotIn(1,act.picks)
    def test_lauren_skips_weak_pair_fillers_and_single_lager(self):
        from vine import shop_order
        from collections import Counter
        order=shop_order('highscore',Counter({'散证':5}),{'同盟'},hero=3)
        for weak in ('双子之冠','孪生之冠','默契之冠','孤独拉格'):
            self.assertNotIn(weak,order)
    def test_uses_seal_when_out_of_discards_and_behind_pace(self):
        # 2 plays left, 0 discards, best hand is far below half the target, but rose unlocks a flush.
        cards='AR KR QR 9B 7G 5B 4G 2B'.split()
        key,act=plan(cards,Rules(levels={'同族':(150,16)},informants=('flush_mult',)),
                     8000,2,0,('rose',),strategy='highscore')
        self.assertEqual(key,'rose')
        self.assertEqual(act.name,'转色')

class SealPlanTest(TestCase):
    def test_confirmed_two_hands(self):
        cards='AY KY QY 8Y 6Y 7B 7R 7G'.split()
        key,a=plan(cards,Rules(),1500,2,0,['quill'],strategy='highscore')
        self.assertEqual((key,a.score),('quill',1330))
        after=Rules(marks={cards[i]:'quill' for i in a.picks})
        _,b=plan(cards,after,1500,2,0,strategy='highscore')
        self.assertEqual(b.score,1330)
        remaining=[c for i,c in enumerate(cards) if i not in b.picks]
        _,c=plan(remaining,after,170,1,0,strategy='highscore')
        self.assertGreaterEqual(c.score,170)

    def test_save_seal_if_existing_line_wins(self):
        cards='AY KY QY 8Y 6Y 7B 7R 7G'.split()
        self.assertEqual(plan(cards,Rules(),730,2,0,['moon'],strategy='highscore')[0],'')
