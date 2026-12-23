"""Ten-card (05 尔阁) selection regressions.

The 10-card layout has tighter slots.  The old brightness-only lift probe at
slot 8 also matched bright scenery/selection UI, so a completed second pick was
read as ``(4, 5, 7)``.  The retry code then tried to deselect the phantom 7
three times and aborted.  Raised cards are now confirmed by their rank (or an
enlarged face) before they count as selected.
"""
from unittest import TestCase
from unittest.mock import patch

from tests.test_vine_takeover import TimedRun, screen
from vine import gray
from vine_vision import RAISED_RANKS, lifted, positions


def raise_slot(a,j):
    x=positions(10)[j]
    a[496:521,x:x+59]=240
    t=RAISED_RANKS[j%len(RAISED_RANKS)][1][1]
    a[482:482+t.shape[0],x-28:x-28+t.shape[1]]=t[:,:,None]


def table(*picked, ghost=False):
    """A 10-card table with real raised-rank templates, plus an optional
    brightness-only slot-8 ghost mirroring the failing v0.2.21 frames."""
    a=screen('table','wax','play' if picked else 'empty')
    for j in picked:
        raise_slot(a,j)
    if ghost:
        x=positions(10)[7]
        a[496:521,x:x+59]=240
        a[496:516,x+24:x+50]=245
    return a


class TenCardLift(TestCase):

    def test_bright_slot_8_without_rank_is_not_lifted(self):
        a=screen('table','wax','empty')
        x=positions(10)[7]
        a[496:521,x:x+59]=240
        a[496:516,x+24:x+50]=245
        self.assertEqual(lifted(gray(a)),())

    def test_raised_cards_are_still_lifted(self):
        a=table(4,5)
        self.assertEqual(lifted(gray(a)),(4,5))
        self.assertEqual(lifted(gray(table(4,5,ghost=True))),(4,5))

    def test_bright_ghost_does_not_hide_real_slot_4(self):
        a=table(4,ghost=True)
        self.assertEqual(lifted(gray(a)),(4,))


class TenCardSelection(TestCase):
    cards=('AR','KR','QR','JR','TR','9R','8R','7R','6R','5R')

    def setUp(self):
        self.enterContext(patch('vine.read_hand',return_value=self.cards))

    def test_second_pick_with_bright_slot_8_ghost_is_accepted_once(self):
        # State before: slot 5 selected.  Clicking slot 6 must reach (4,5),
        # not the failing (4,5,7) and never click slot 8 to "cancel" anything.
        b=TimedRun(table(4),table(4,5,ghost=True))
        b.set_selection(self.cards,(4,),(4,5))
        self.assertEqual(b.clicks,[(positions(10)[5]+29,588)])

    def test_slot_8_can_still_be_selected_after_ghost(self):
        # Before: slots 5/6 selected plus ghost 8.  The real click on slot 8
        # must still be required and accepted when it becomes a real raised card.
        b=TimedRun(table(4,5,ghost=True),table(4,5,7))
        b.set_selection(self.cards,(4,5),(4,5,7))
        self.assertEqual(b.clicks,[(positions(10)[7]+29,588)])

    def test_clear_selection_ignores_ghost_and_only_clicks_raised_cards(self):
        # Before: real (4,5) plus ghost 8.  Clear 6 then 5; never click 8.
        b=TimedRun(table(4,5,ghost=True),
                   table(4,ghost=True),
                   table(ghost=True))
        b.clear_selection(b.sample())
        self.assertEqual(b.clicks,
                         [(positions(10)[5]+29,557),(positions(10)[4]+29,557)])

    def test_takeover_clears_after_a_ghost_abort(self):
        # A takeover may see only one real raised card and a phantom 8.
        b=TimedRun(table(6,ghost=True),table(ghost=True))
        b.clear_selection(b.sample())
        self.assertEqual(b.clicks,[(positions(10)[6]+29,557)])
