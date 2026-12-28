"""Correlated Red Vine actions, with fake input and synthetic screens."""
from itertools import count
from unittest import TestCase
from unittest.mock import patch

from affairs import LeisureLedgerError
from replay import Journal
from tests.test_vine_takeover import TimedRun,screen
from ui_guard import note_gesture,ui_operations
from vine import match


class BackgroundRun(TimedRun):
    def __init__(self,*frames,**options):
        super().__init__(*frames,**options)
        self.b.last_background=True
        self.b.payment_check=None

    def click(self,x,y,delay=.19,**kwargs):
        note_gesture(True,True)
        return super().click(x,y,delay,**kwargs)


class VineOperations(TestCase):
    def setUp(self):
        self.enterContext(patch('ui_guard._OPERATIONS',Journal(300)))
        self.enterContext(patch('vine.time')).monotonic.side_effect=count(0,.25)
        self.shop=screen('shop','next')
        self.shop[29:55,237:253]=220
        self.begin=screen('begin','foe')
        self.loss=screen('loss','loss_info','loss_continue')
        self.failed=screen('loss','loss_again','loss_reward','chest')
        self.victory=screen('success','win_info','loss_continue')
        self.claim=screen('success','chest','claim','skip')
        self.paid=screen('success','received','retry','leave')

    def check(self,step,reasons,which=0):
        rows=[r for r in ui_operations() if r['task']=='vine' and r['step']==step]
        op=rows[3*which:3*(which+1)]
        self.assertEqual([r['phase'] for r in op],['decision','dispatch','feedback'])
        self.assertEqual([r['reason'] for r in op],reasons)
        self.assertEqual(len({r['op_id'] for r in op}),1)
        self.assertEqual({r['background'] for r in op},{True})
        return op[-1]

    def test_background_reroll_purchase_and_next_each_need_their_own_proof(self):
        fresh=self.shop.copy()
        fresh[189:317,295:392]=210
        empty=fresh.copy()
        b=BackgroundRun(self.shop,fresh,empty,self.begin)
        def funds(v,img):return 27 if img is self.shop else 23 if img is fresh else 18
        def pick(v,img,*args):
            if img is fresh:return ('储君之冠',945,318,23,5)
        with patch('vine.shop_pick',side_effect=pick),patch('vine.shop_funds',side_effect=funds), \
             patch('vine.shop_refresh',return_value=True):
            b.shop(self.shop)
        self.check('shop_refresh',['shop_verified','sent','offer_changed'])
        self.check('shop_purchase',['shop_verified','sent','purchase_verified'])
        self.check('shop_next',['shop_verified','sent','round_changed'])
        self.assertEqual(b.clicks,[(499,645),(945,318),(802,646)])
        self.assertEqual(len(ui_operations()),9)

    def test_late_flush_shop_checks_real_price_and_clue_balance_before_reroll(self):
        fresh=self.shop.copy()
        fresh[189:317,295:392]=210
        for strategy,round_no,played,balance,price,refresh in (
                ('flush',12,8,26,'4',True),('flush',12,8,26,'7',False),
                ('flush',12,8,26,'',False),('flush',12,8,19,'4',False),
                ('flush',12,2,26,'4',False),('smart',12,8,26,'4',False),
                ('flush',14,8,26,'4',False)):
            with self.subTest(strategy=strategy,round=round_no,price=price,count=played,balance=balance):
                b=BackgroundRun(self.shop,*([fresh] if refresh else []),self.begin,strategy=strategy)
                b.round=round_no
                b.played['同族']=played
                b.v.read_digits.return_value=price
                def funds(v,img):return balance if img is self.shop else balance-4
                with patch('vine.shop_pick',return_value=None),patch('vine.shop_funds',side_effect=funds), \
                     patch('vine.shop_refresh',return_value=True):
                    b.shop(self.shop)
                self.assertEqual(b.clicks,([(499,645)] if refresh else [])+[(802,646)])
                self.assertEqual(b.spent,0)

    def test_smaller_price_crop_must_match_the_full_counter(self):
        from vine_vision import refresh_price
        from unittest.mock import Mock
        v=Mock()
        v.read_digits.side_effect=['4','1']
        self.assertIsNone(refresh_price(v,self.shop))

    def test_next_retry_link_cannot_inherit_a_late_success(self):
        b=BackgroundRun(self.shop,self.shop,self.begin,shop=False)
        b.shop(self.shop)
        old=self.check('shop_next',['shop_verified','sent','no_response'])
        new=self.check('shop_next',['button_retry','sent','round_changed'],1)
        self.assertEqual(new['retry_of'],old['op_id'])

    def test_refused_refresh_does_not_take_credit_for_a_late_page(self):
        b=BackgroundRun(self.shop)
        b.running=True
        b.b.deadline=1200
        def refused(*a,**kwargs):
            b.frames=[self.begin]
            return False
        b.click=refused
        with patch('vine.shop_pick',return_value=None),patch('vine.shop_refresh',return_value=True), \
             patch('vine.shop_funds',return_value=27):
            b.shop(self.shop)
        self.check('shop_refresh',['shop_verified','not_sent','cancelled'])
        self.assertEqual(len(ui_operations()),3)

    def test_late_page_before_second_press_is_not_a_successful_retry(self):
        b=BackgroundRun(self.shop,self.shop,shop=False)
        b.running=True
        b.b.deadline=1200
        click=b.click
        def retry(*args,**kwargs):
            if not b.clicks:return click(*args,**kwargs)
            b.frames=[self.begin]
            self.assertFalse(kwargs['entry_check']())
            return False
        b.click=retry
        b.shop(self.shop)
        first=self.check('shop_next',['shop_verified','sent','no_response'])
        latest=self.check('shop_next',['button_retry','not_sent','cancelled'],1)
        self.assertEqual(latest['retry_of'],first['op_id'])
        self.assertEqual(b.clicks,[(802,646)])

    def test_purchase_timeout_is_not_relabelled_by_next_page(self):
        b=BackgroundRun(self.shop,self.shop,self.begin)
        with patch('vine.shop_pick',return_value=('储君之冠',945,318,27,5)), \
             patch('vine.shop_funds',return_value=27),patch('vine.shop_slot_empty',return_value=False):
            b.shop(self.shop)
        self.check('shop_purchase',['shop_verified','sent','timeout'])
        self.check('shop_next',['shop_verified','sent','round_changed'])
        self.assertFalse(b.owned)

    def test_defeat_retries_only_after_the_options_page(self):
        b=BackgroundRun(self.loss,self.failed,self.begin,self.loss,rounds=2)
        b.run()
        self.check('result',['summary_verified','sent','reward_verified'])
        self.check('retry',['settlement_verified','sent','round_changed'])
        self.assertEqual(b.clicks,[(640,666),(649,660),(640,646)])

    def test_skip_verification_is_distinct_from_unobserved_exit(self):
        b=BackgroundRun(self.victory,self.claim,self.paid,self.loss)
        b.run()
        self.check('result',['summary_verified','sent','reward_verified'])
        self.check('skip',['reward_verified','sent','skip_verified'])
        self.check('result',['settlement_verified','sent','unconfirmed'],1)
        self.assertEqual(b.spent,0)

    def test_skip_confirmation_dialog_requires_a_second_observation(self):
        b=BackgroundRun(self.claim,self.claim//2,self.paid,self.loss)
        b.v.words.return_value=[('是否放弃本局奖励',640,340),('确认',780,490)]
        b.run()
        self.check('skip',['reward_verified','sent','prompt_verified'])
        self.check('skip',['prompt_verified','sent','skip_verified'],1)

    def test_multiplier_and_charge_require_exact_amount_and_receipt(self):
        b=BackgroundRun(self.claim,self.claim,self.paid,claim=True,budget=10)
        b.v.words.return_value=[('10000',0,0)]
        with patch('vine.bill',side_effect=lambda *a:(1+len(b.clicks),2,10)), \
             patch('vine.balance',return_value=0), \
             patch('vine.match',side_effect=lambda g,k,*a:k=='more' or match(g,k,*a)):
            self.assertEqual(b.settlement(),0)
        self.check('multiplier',['balance_check','sent','verified'])
        self.check('claim',['payment_verified','sent','receipt_confirmed'])
        self.assertEqual(b.spent,10)

    def test_wrong_balance_cannot_confirm_a_charge(self):
        b=BackgroundRun(self.claim,self.paid,claim=True,budget=5)
        b.v.words.return_value=[('5000',0,0)]
        with patch('vine.bill',return_value=(1,6,5)),patch('vine.balance',return_value=5), \
             self.assertRaisesRegex(LeisureLedgerError,'禁止重复领取'):
            b.settlement()
        self.check('claim',['payment_verified','sent','timeout'])
        self.assertEqual((len(b.clicks),b.spent),(1,0))

    def test_failure_claim_and_retry_have_distinct_receipt_and_round_feedback(self):
        receipt=screen('loss','received','retry','leave')
        b=BackgroundRun(self.failed,receipt,self.begin,self.loss,claim=True,budget=10)
        b.v.words.return_value=[('5000',0,0)]
        with patch('vine.bill',return_value=(1,1,10)),patch('vine.balance',return_value=5):
            self.assertEqual(b.settlement(failed=True),5)
            b.retry_defeat(True)
        self.check('claim',['payment_verified','sent','receipt_confirmed'])
        self.assertEqual(b.spent,5)
        self.assertEqual([r['phase'] for r in ui_operations() if r['step']=='retry'],
                         ['decision','dispatch'])
        b.ui_finish('interrupted')
        self.check('retry',['receipt_confirmed','sent','interrupted'])

    def test_insufficient_balance_records_a_guard_without_input(self):
        b=BackgroundRun(self.claim,claim=True,rounds=0)
        with patch('vine.bill',return_value=None),patch('vine.balance',return_value=4):
            self.assertEqual(b.settlement(),4)
        self.check('claim',['balance_check','cancelled','budget_guard'])
        self.assertFalse(b.clicks)
