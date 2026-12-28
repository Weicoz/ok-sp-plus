"""Only a live, verified, unpaid coffee result may be discarded at handoff."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch

from affairs import Affairs,Plan
from task_plan import Journal,command
from tests import test_task_plan
from tests.test_account_queue import target,B,V
from tests.test_coffee_takeover import reward


def finish_unpaid(ledger,plan):
    # Use actual coffee result recognition, round checkpoints and finish text.
    bridge=Mock()
    bridge.grab.return_value=reward()
    task=Affairs(bridge,Mock(),Mock(),plan,Mock())
    task.ledger=ledger
    task.enter=Mock(return_value='playing')
    task.pause=Mock()
    return task.run()


class Ledger(unittest.TestCase):
    def test_authorization_does_not_follow_reopened_or_paid_ledgers(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        j=Journal(root)
        j.begin('coffee')
        j.dispatch()
        ledger=j.accounts.open('coffee',{'leisure':0},dict(mode='daily',rounds=1))
        plan=Plan('daily',1,0)
        result=finish_unpaid(ledger,plan)
        self.assertTrue(ledger.can_skip_coffee(result))
        self.assertFalse(ledger.can_skip_coffee(result+' · 已停止'))
        restored=Journal(root)
        reopened=restored.accounts.open('coffee',{})
        self.assertFalse(reopened.can_skip_coffee(result))
        self.assertIn('队列已记录',finish_unpaid(reopened,plan))
        self.assertFalse(reopened.can_skip_coffee(result))
        j.advance()
        self.assertFalse(ledger.can_skip_coffee(result))
        j.begin('coffee')
        j.dispatch()
        paid=j.accounts.open('coffee',{'leisure':20},dict(mode='daily',rounds=1))
        self.assertFalse(paid.can_skip_coffee(finish_unpaid(paid,plan)))


class Ownership(unittest.TestCase):
    setUpClass=classmethod(test_task_plan.Dispatch.setUpClass.__func__)

    def setUp(self):
        test_task_plan.Dispatch.setUp(self)
        self.locate.return_value=42
        self.q.j.skip_coffee=True
        self.q.j.order=['coffee','daily']

    def handoff(self,skip,*,complete=False):
        q=self.q
        with patch('automation_ui.Handoff') as new:
            job=new.return_value
            job.h=42
            job.thread.is_alive.return_value=False
            job.stop.is_set.return_value=False
            job.error=''
            job.verified=True
            q.transfer(42)
            job.thread.start.assert_called_once()
            self.assertIs(new.call_args.args[2],skip)
            self.assertFalse(q.coffee_exit)
            if complete:q.transfer(42)

    def result(self):
        return finish_unpaid(self.q.ledger,self.coffee.call_args.args[1])

    def test_explicit_manager_queue_may_skip_its_own_unpaid_result_once(self):
        self.q.command(command('-t 5 -e --budget 0'.split()))
        self.p.coffee_done(self.result())
        self.handoff(True,complete=True)
        self.daily.assert_called_once()

    def test_consent_must_cover_the_actual_coffee_run(self):
        self.q.j.skip_coffee=False
        self.q.start()
        result=self.result()
        self.q.j.skip_coffee=True
        self.p.coffee_done(result)
        self.handoff(False)

    def test_old_handoff_cannot_discard_a_different_reward_after_restart(self):
        q=self.q
        q.start()
        self.p.coffee_done(self.result())
        self.assertTrue(q.coffee_exit)
        q.interrupt()
        q.j=Journal(q.j.path.parent)
        self.assertTrue(q.j.skip_coffee)
        self.assertEqual(q.j.exit_from,'coffee')
        q.resume()
        self.handoff(False)

    def test_missing_live_handoff_state_keeps_the_reward(self):
        self.q.start()
        self.p.coffee_done(self.result())
        self.assertTrue(self.q.coffee_exit)
        del self.q.coffee_exit
        self.handoff(False)

    def test_saved_round_count_is_not_a_live_claim_page(self):
        q=self.q
        q.start()
        self.result()
        self.p.coffee_done('用户中断')
        q.j=Journal(q.j.path.parent)
        q.resume()
        result=self.result()
        self.assertIn('队列已记录',result)
        self.p.coffee_done(result)
        self.handoff(False)

    def test_pause_until_next_item_revokes_skip(self):
        q=self.q
        q.start()
        q.pause()
        self.p.coffee_done(self.result())
        self.assertFalse(q.running or q.coffee_exit)
        q.resume()
        self.handoff(False)

    def test_lost_window_before_transfer_revokes_skip(self):
        self.q.start()
        self.p.coffee_done(self.result())
        self.q.transfer(0)
        self.handoff(False)

    def test_permission_cannot_move_to_a_different_next_task(self):
        self.p.vine_enter.setChecked(True)
        self.q.j.order=['coffee','daily','vine']
        self.q.start()
        self.p.coffee_done(self.result())
        self.q.j.pending.reverse()
        self.handoff(False)

    def test_cooldown_does_not_keep_permission_to_discard_an_old_page(self):
        q=self.q
        q.start()
        with patch.object(q.j.cycles,'wait',return_value=60):
            self.p.coffee_done(self.result())
        self.assertTrue(q.cooling)
        q.prepare_next()
        self.handoff(False)

    def test_last_task_never_carries_permission_into_the_next_run(self):
        q=self.q
        q.j.order=['coffee']
        q.start()
        self.p.coffee_done(self.result())
        self.assertFalse(q.running or q.coffee_exit)
        q.j.order=['coffee','daily']
        q.start()
        self.p.coffee_done('已完成 1 局')
        self.handoff(False)

    def test_verified_receipt_allows_exit_without_skip(self):
        self.q.start()
        self.p.coffee_done('已核对 1 局')
        self.handoff(False,complete=True)
        self.daily.assert_called_once()

    def test_rotation_only_allows_an_uninterrupted_verified_transition(self):
        q=self.q
        first,second=q.plans.snapshot(),q.plans.snapshot()
        first['order'],second['order']=['coffee'],['daily']
        q.start(rotation=[target(first),target(second,B,V)])
        self.handoff(False,complete=True)
        self.p.coffee_done(self.result())
        self.assertEqual(q.j.rotation['entries'][0]['uid'],V)
        self.handoff(True,complete=True)
        self.daily.assert_called_once()

    def test_rotation_must_retain_the_original_uid_during_coffee(self):
        q=self.q
        plan=q.plans.snapshot()
        plan['order']=['coffee','daily']
        q.start(rotation=[target(plan)])
        self.handoff(False,complete=True)
        q.j.rotation['entries'][0]['uid']=V
        self.p.coffee_done(self.result())
        self.handoff(False)
