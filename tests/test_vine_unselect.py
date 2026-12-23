"""Offline simulations for lift-only deselection when faces are unreadable."""
from unittest import TestCase
from unittest.mock import Mock, patch

from tests.test_vine_entry import canvas, paste
from vine import Vine, VinePlan, core, gray
from vine_vision import BANK, RAISED_RANKS, lifted, positions


def screen(*labels):
    g=canvas()
    for key in labels:paste(g,BANK[key],*BANK['xy_'+key])
    return g[:,:,None].repeat(3,axis=2)


def raise_card(a,j,n=8):
    x=positions(n)[j]
    a[496:521,x:x+59]=240
    t=RAISED_RANKS[j%len(RAISED_RANKS)][1][1]
    a[482:482+t.shape[0],x-28:x-28+t.shape[1]]=t[:,:,None]


class FakeClock:
    def __init__(self):
        self.now=0.

    def monotonic(self):
        return self.now


class ScriptRun(Vine):
    """Simulate frames and the Bridge entry_check/card_retry click gates."""
    def __init__(self,state,clock,**options):
        self.clock=clock
        self.state=state
        self.log=[]
        self.attempts=[]
        self.sent=[]
        self.retry_modes=[]
        self.entry_results=[]
        self.suppressed=0
        self.release=None
        self.on_attempt=None
        self.before_click=None
        reader=Mock()
        reader.words.return_value=[]
        super().__init__(Mock(),self.log.append,VinePlan(**options),reader)

    def sample(self):
        if self.release is not None and self.clock.now>=self.release[0]:
            self.state=self.release[1]
            self.release=None
        return self.state

    def pause(self,t):
        self.clock.now+=t

    def click(self,x,y,delay=.19,*,entry_check=None):
        self.attempts.append((x,y))
        self.retry_modes.append(self.b.card_retry is not None)
        if self.before_click is not None:
            self.before_click(self)
        if self.b.card_retry is not None and self.b.card_retry(self.sample()):
            self.suppressed+=1
            return False
        allowed=entry_check is None or bool(entry_check())
        self.entry_results.append(allowed)
        if not allowed:
            return False
        if self.on_attempt is not None:
            self.on_attempt(self,len(self.sent)+1)
        self.sent.append((x,y))
        self.pause(delay)
        return None


class ClearSelectionFallback(TestCase):
    cards=('TR','TB','7Y','6R','5Y','4Y','4B','3Y')

    def setUp(self):
        self.clock=FakeClock()
        self.enterContext(patch('vine.time',self.clock))
        self.enterContext(patch('vine.read_hand',side_effect=self.read))
        self.enterContext(patch('vine.unraised_cards',
                                side_effect=lambda img,raised=None:tuple(f'?{i}' for i in range(8))))

    def read(self,img,**kwargs):
        return () if lifted(gray(img)) else self.cards

    def table(self,*picked):
        a=screen('table','wax','hand8','play' if picked else 'empty')
        for j in picked:raise_card(a,j)
        self.assertEqual(lifted(gray(a)),picked)
        return a

    def unselect_x(self,j):
        return positions()[j]+36,557

    def test_fourth_card_late_success_after_grace_never_toggles_twice(self):
        first=self.table(0,1,3)
        after_fourth=self.table(0,1)
        after_second=self.table(0)
        empty=self.table()
        b=ScriptRun(first,self.clock)
        def click(bot,index):
            if index==1:
                # The first click on the card in slot 4 lands only after grace.
                bot.release=(self.clock.now+1.12,after_fourth)
            elif index==2:bot.state=after_second
            elif index==3:bot.state=empty
        b.on_attempt=click
        self.assertIs(b.clear_selection(first),empty)
        self.assertEqual(b.attempts,[self.unselect_x(j) for j in (3,1,0)])
        self.assertEqual(b.sent,[self.unselect_x(j) for j in (3,1,0)])
        self.assertFalse(b.suppressed)

    def test_abnormal_state_before_retry_never_clicks_or_submits(self):
        abnormal=(self.table(0,2),
                  screen('table_suit','wax','empty'),
                  screen('shop','next'))
        for after in abnormal:
            with self.subTest(after=id(after)):
                first=self.table(0,1,3)
                b=ScriptRun(first,self.clock)
                def click(bot,index):
                    if index==1:bot.release=(self.clock.now+1.2,after)
                b.on_attempt=click
                with self.assertRaisesRegex(core.BotError,'未继续'):
                    b.clear_selection(first)
                self.assertEqual(b.attempts,[self.unselect_x(3)])
                self.assertEqual(b.sent,[self.unselect_x(3)])

    def test_replaced_visible_card_prevents_retry_even_with_same_slots(self):
        first=self.table(3)
        other=first.copy()
        b=ScriptRun(first,self.clock)
        def change(bot,index):
            bot.state=other
        b.on_attempt=change
        def readable(img,raised):
            return self.cards if img is first else ('2Y',*self.cards[1:])
        with patch('vine.unraised_cards',side_effect=readable):
            with self.assertRaisesRegex(core.BotError,'未继续'):
                b.clear_selection(first)
        self.assertEqual(b.sent,[self.unselect_x(3)])

    def test_retry_limit_is_two_supplements_then_abort_without_submit(self):
        first=self.table(0,1,3)
        b=ScriptRun(first,self.clock)
        with self.assertRaisesRegex(core.AbortRequested,'补点两次.*未提交'):
            b.clear_selection(first)
        self.assertEqual(b.attempts,[self.unselect_x(3)]*3)
        self.assertEqual(b.sent,[self.unselect_x(3)]*3)
        self.assertEqual(b.retry_modes,[False,True,True])
        self.assertIsNone(b.b.card_retry)

    def test_late_success_at_retry_press_is_suppressed_by_bridge_gate(self):
        first=self.table(0,1,3)
        after_fourth=self.table(0,1)
        after_second=self.table(0)
        empty=self.table()
        b=ScriptRun(first,self.clock)
        swapped=[False]
        def before_click(bot):
            # The late release arrives after pre-retry checks, just before press.
            if len(bot.attempts)==2 and not swapped[0]:
                swapped[0]=True
                bot.state=after_fourth
        def click(bot,index):
            if index==2:bot.state=after_second
            elif index==3:bot.state=empty
        b.before_click=before_click
        b.on_attempt=click
        self.assertIs(b.clear_selection(first),empty)
        self.assertEqual(b.suppressed,1)
        self.assertEqual(b.attempts,[self.unselect_x(j) for j in (3,3,1,0)])
        self.assertEqual(b.sent,[self.unselect_x(j) for j in (3,1,0)])
