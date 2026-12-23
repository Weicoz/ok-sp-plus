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
from vine_vision import lifted, positions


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

    def test_bright_ghost_does_not_block_selection_or_trigger_deselect(self):
        before=bright_ghost()
        after=before.copy()
        raise_card(after,0)
        b=TimedRun(before,after)
        with patch('vine.read_hand',return_value=self.cards):
            b.set_selection(self.cards,(),(0,))
        self.assertEqual(b.clicks,[(positions()[0]+36,588)])
