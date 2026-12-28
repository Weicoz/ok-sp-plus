"""Crimson Vine defeat handoff. No live window, payments or retries."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

import numpy as np

import queue_handoff as handoff
from task_plan import Journal
from tests.test_vine_entry import paste, world_frame
from tests.test_vine_takeover import screen
from vine_vision import BANK


class VineHandoff(TestCase):
    def setUp(self):
        self.stats=screen('loss','loss_continue')
        self.page=screen('loss','chest','loss_again','loss_reward')
        self.world=np.repeat(world_frame()[:,:,None],3,axis=2)
        self.route=Mock()
        self.route.reader.words.return_value=[('退出',417,659)]
        self.route.frame.side_effect=lambda:self.current

    def options(self,x=418):
        g=self.page[:,:,0].copy()
        stamp=BANK['leave']
        paste(g,stamp,x-stamp.shape[1]//2,659-stamp.shape[0]//2)
        return np.repeat(g[:,:,None],3,axis=2)

    def play(self,*frames,**kw):
        views=iter(frames)
        def stable(read,*args,**kwargs):
            self.current=next(views)
            pair=[read(self.current) for _ in range(2)]
            self.assertIsNotNone(pair[0])
            self.assertEqual(*pair)
            return pair[1]
        self.route.stable.side_effect=stable
        return handoff.return_world(self.route,'vine',True,**kw)

    def test_coffee_permission_does_not_discard_vine_rewards(self):
        for img in (self.stats,self.options()):
            with self.assertRaisesRegex(RuntimeError,'保留红藤'):
                self.play(img)
        self.route.click.assert_not_called()
        self.route.send.assert_not_called()

    def test_verified_left_exit_never_retries_or_claims(self):
        page=self.options()
        self.assertEqual(self.play(self.stats,page,self.world,skip_vine_loss=True),'world')
        first,second=self.route.click.call_args_list
        self.assertEqual(first.args,(640,594))
        self.assertLess(first.args[1],620)  # clear of the retry/claim row
        self.assertEqual(second.args,(418,659))
        self.assertIsNone(first.kwargs['nav_check'](page))
        self.assertIsNone(second.kwargs['nav_check'](self.stats))
        self.assertIsNone(second.kwargs['nav_check'](self.world))
        self.assertEqual(second.kwargs['nav_check'](page),second.args)
        self.route.send.assert_not_called()

    def test_changed_frame_immediately_before_click(self):
        self.route.frame.side_effect=[self.options()]
        with self.assertRaisesRegex(RuntimeError,'画面已变化'):
            self.play(self.stats,skip_vine_loss=True)
        self.route.click.assert_not_called()

    def test_unconfirmed_exit_keeps_unpaid_reward(self):
        for img,rows in ((self.page,[('退出',417,659)]),
                         (self.options(471),[('退出',471,659)]),
                         (self.options(),[('退出',392,659)]),
                         (self.options(),[('领取奖励',417,659)]),
                         (self.options(),[('退出',417,659),('确认',441,660)])):
            self.route.reader.words.return_value=rows
            with self.assertRaisesRegex(RuntimeError,'未核实'):
                self.play(img,skip_vine_loss=True)
        self.route.click.assert_not_called()
        self.route.send.assert_not_called()

    def test_consent_is_explicit_and_persistent(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        j=Journal(root)
        j.skip_coffee=True
        j.skip_vine_loss=True
        j.save()
        self.assertIs(Journal(root).skip_vine_loss,True)
        raw=json.loads(j.path.read_text(encoding='utf8'))
        del raw['skip_vine_loss']
        j.path.write_text(json.dumps(raw),encoding='utf8')
        previous=Journal(root)
        self.assertFalse(previous.blocked)
        self.assertIs(previous.skip_vine_loss,False)
        raw['skip_vine_loss']=1
        j.path.write_text(json.dumps(raw),encoding='utf8')
        self.assertTrue(Journal(root).blocked)
