"""Eight-card selection regressions.

An 8-card hand can have a bright card face (for example a moon card in slot 4)
that satisfies the old brightness-only lift probe even when nothing is
selected.  The retry then clicked slot 4 three times to "deselect" it and
aborted before submitting.  Eight-card hands now use the same raised-rank
proof as ten-card hands; the stamp tray keeps its separate brightness probe.
"""
from unittest import TestCase
from unittest.mock import patch

from tests.test_vine_takeover import TimedRun, screen, raise_card
from vine import gray
from vine_vision import lifted, positions, RANK_TEMPLATES, rank_at


def bright_ghost():
    a=screen('table','wax','hand8','play')
    x=positions()[3]
    a[496:521,x:x+59]=240
    a[496:516,x+24:x+50]=245
    return a


class EightCardLift(TestCase):
    cards=('TR','TB','7Y','6R','5Y','4Y','4B','3Y')

    def test_bright_slot4_without_raised_rank_is_not_lifted(self):
        a=bright_ghost()
        self.assertEqual(lifted(gray(a)),())
        raise_card(a,3)
        self.assertEqual(lifted(gray(a)),(3,))

    def test_real_raised_cards_are_still_lifted(self):
        a=screen('table','wax','hand8','play')
        for j in (3,5,6,7):raise_card(a,j)
        self.assertEqual(lifted(gray(a)),(3,5,6,7))

    def test_printed_corner_still_down_overrides_even_a_convincing_raised_rank(self):
        a=bright_ghost()
        for j in (1,2,3,4):raise_card(a,j)
        x=positions()[3]
        t=next(t for name,t in RANK_TEMPLATES if name=='7')
        corner=a[539:539+t.shape[0],x:x+t.shape[1]]
        corner[:]=t[:,:,None]
        self.assertEqual(rank_at(gray(a),x)[0],'7')
        self.assertEqual(lifted(gray(a),verify=False),(1,2,3,4))
        self.assertEqual(lifted(gray(a)),(1,2,4))
        corner[:]=0
        self.assertEqual(lifted(gray(a)),(1,2,3,4))

    def test_bright_ghost_does_not_block_selection_or_trigger_deselect(self):
        before=bright_ghost()
        after=before.copy()
        raise_card(after,0)
        b=TimedRun(before,after)
        with patch('vine.read_hand',return_value=self.cards):
            b.set_selection(self.cards,(),(0,))
        self.assertEqual(b.clicks,[(positions()[0]+36,588)])
