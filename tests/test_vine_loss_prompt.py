"""Red Vine failure prompt: a confirmed dropped blank click may be retried once."""
from itertools import count
from unittest import TestCase
from unittest.mock import patch

from replay import Journal
from tests.test_vine_takeover import TimedRun,screen
from ui_guard import note_gesture,ui_operations
from vine import FrameTimeout,core,gray,stage


class Tracked(TimedRun):
    def __init__(self,*frames,**options):
        super().__init__(*frames,**options)
        self.b.last_background=True
        self.b.payment_check=None
        self.deal_stage='result'
        self.started=1

    def click(self,x,y,delay=.19,**kwargs):
        note_gesture(True,True)
        return super().click(x,y,delay,**kwargs)


class LostTimeout(Tracked):
    """Make the first lost_options wait time out without sleeping."""
    def wait(self,probe,reason,timeout=5,stable=2):
        if timeout==8 and reason=='未确认失败结算页，未继续':
            self.ui_finish('timeout')
            raise FrameTimeout(reason)
        return super().wait(probe,reason,timeout,stable)


class LossPrompt(TestCase):
    def setUp(self):
        self.enterContext(patch('ui_guard._OPERATIONS',Journal(300)))
        self.enterContext(patch('vine.time')).monotonic.side_effect=count(0,.25)
        self.loss=screen('loss','loss_continue')
        self.lost=screen('loss','loss_again','loss_reward','chest')
        self.claim=screen('success','chest','claim','skip')

    def rows(self):
        return [r for r in ui_operations() if r['step']=='result']

    def test_successful_first_click_keeps_existing_single_operation(self):
        b=Tracked(self.loss,self.lost)
        b.defeat_options('loss')
        self.assertEqual(b.clicks,[(640,666)])
        self.assertEqual([(r['phase'],r['reason']) for r in self.rows()],
                         [('decision','summary_verified'),('dispatch','sent'),
                          ('feedback','reward_verified')])

    def test_confirmed_dropped_click_supplements_blank_once(self):
        b=Tracked(self.loss,self.loss,self.lost)
        b.defeat_options('loss')
        self.assertEqual(b.clicks,[(640,666),(640,666)])
        self.assertEqual(len(b.frames),1)
        self.assertEqual(stage(gray(b.frames[0])),'lost_options')
        self.assertEqual((b.started,b.done,b.spent,b.deal_stage),(1,0,0,'result'))
        rows=self.rows()
        self.assertEqual([(r['phase'],r['reason']) for r in rows],
                         [('decision','summary_verified'),('dispatch','sent'),
                          ('feedback','timeout'),('decision','button_retry'),
                          ('dispatch','sent'),('feedback','reward_verified')])
        self.assertEqual(rows[3]['retry_of'],rows[0]['op_id'])

    def test_uncertain_or_other_page_never_gets_a_supplemental_click(self):
        other=screen('loss','loss_continue','claim')
        for frame in (self.claim,other,screen()):
            with self.subTest(stage=stage(gray(frame)) or 'unknown'),patch('ui_guard._OPERATIONS',Journal(300)):
                b=Tracked(self.loss,frame)
                with self.assertRaisesRegex(core.BotError,'未确认失败结算页，未继续'):
                    b.defeat_options('loss')
                self.assertEqual(b.clicks,[(640,666)])
                self.assertEqual([(r['phase'],r['reason']) for r in self.rows()],
                                 [('decision','summary_verified'),('dispatch','sent'),
                                  ('feedback','timeout')])
                self.assertTrue(any('未补点' in note for note in b.log))

    def test_late_options_page_after_timeout_is_not_clicked_again(self):
        b=LostTimeout(self.loss,self.lost)
        def poll(probe,timeout,stable):
            return ('lost_options' if b.clicks else 'loss',b.frames[0])
        b.poll=poll
        b.defeat_options('loss')
        self.assertEqual(b.clicks,[(640,666)])
        self.assertEqual([(r['phase'],r['reason']) for r in self.rows()],
                         [('decision','summary_verified'),('dispatch','sent'),
                          ('feedback','timeout')])

    def test_changed_fresh_frame_before_supplement_blocks_the_click(self):
        b=LostTimeout(self.loss,self.loss,self.claim)
        def poll(probe,timeout,stable):
            if b.clicks:
                b.frames[0]=self.claim
                return ('prompt',self.loss)
            return ('loss',self.loss)
        b.poll=poll
        with self.assertRaisesRegex(core.BotError,'未确认失败结算页，未继续'):
            b.defeat_options('loss')
        self.assertEqual(b.clicks,[(640,666)])

    def test_entry_check_refuses_supplement_if_page_changes_at_press(self):
        class Guarded(Tracked):
            def __init__(self,*frames,**options):
                super().__init__(*frames,**options)
                self.checks=[]
            def click(self,x,y,delay=.19,entry_check=None,**kwargs):
                if self.clicks:
                    self.frames[0]=self.other
                    self.checks.append(entry_check() if entry_check else None)
                    return False
                return super().click(x,y,delay,entry_check=entry_check,**kwargs)
        b=Guarded(self.loss,self.loss)
        b.other=self.claim
        with self.assertRaisesRegex(core.BotError,'未确认失败结算页，未继续'):
            b.defeat_options('loss')
        self.assertEqual(b.clicks,[(640,666)])
        self.assertEqual(b.checks,[False])
        self.assertEqual([(r['phase'],r['reason']) for r in self.rows()][-3:],
                         [('decision','button_retry'),('dispatch','not_sent'),
                          ('feedback','cancelled')])

    def test_supplement_stops_when_no_longer_in_current_deal(self):
        for state in ('opening','playing'):
            with self.subTest(state=state):
                b=Tracked(self.loss,self.loss)
                b.deal_stage=state
                with self.assertRaisesRegex(core.BotError,'未确认失败结算页，未继续'):
                    b.defeat_options('loss')
                self.assertEqual(b.clicks,[(640,666)])
                self.assertTrue(any('未补点' in note for note in b.log))
