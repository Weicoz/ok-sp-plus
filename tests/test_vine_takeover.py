"""Offline Red Vine progress and accounting tests. No window input."""
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from tests.test_vine_entry import canvas, paste
from vine import (Vine, VinePlan, ResumablePageChange, core, stage, gray,
                  same_round_prompt, same_shop_next, delayed_click_check)
from vine_vision import BANK, RAISED_RANKS, lifted, positions, informants


def screen(*labels):
    g=canvas()
    for key in labels:paste(g,BANK[key],*BANK['xy_'+key])
    return np.repeat(g[:,:,None],3,axis=2)


def raise_card(a,j,n=8):
    x=positions(n)[j]
    a[496:521,x:x+59]=240
    t=RAISED_RANKS[j%len(RAISED_RANKS)][1][1]
    a[482:482+t.shape[0],x-28:x-28+t.shape[1]]=t[:,:,None]


class Run(Vine):
    def __init__(self,*screens,**options):
        self.frames=list(screens)
        self.clicks=[]
        self.log=[]
        reader=Mock()
        reader.words.return_value=[]
        super().__init__(Mock(),self.log.append,VinePlan(**options),reader)

    def sample(self):
        return self.frames[0]

    def pause(self,t):
        pass

    def click(self,x,y,delay=.19,**kwargs):
        self.clicks.append((x,y))
        if len(self.frames)==1:raise AssertionError(('unexpected click',self.clicks))
        self.frames.pop(0)

    def wait(self,probe,reason,timeout=5,stable=2):
        a=self.sample()
        for _ in range(stable):
            result=probe(a,gray(a))
            if not result:raise core.BotError(reason)
        return result,a


class TimedRun(Run):
    wait=Vine.wait


class ExchangeGuideTests(TestCase):
    def setUp(self):
        from itertools import count
        self.enterContext(patch('vine.time')).monotonic.side_effect=count(0,.25)
        self.guide=screen()
        for x in (347,933):self.guide[202:400,x:x+2]=210
        self.guide[660:687,550:730]=212
        self.guide[107:130,366:552]=225
        self.text={357:[('红藤秘弈-内幕交换',460,118)],
                   353:[('可以前往内幕交换',640,512),('桌边服务',470,529)],
                   555:[('确定',640,673)]}
        self.loss=screen('loss','loss_info','loss_continue')

    def bot(self,*frames,**opts):
        b=TimedRun(*frames,**opts)
        b.v.words.side_effect=lambda a,x,*_:self.text.get(x,[])
        return b

    def test_start_with_tutorial_dismisses_once_without_using_an_attempt(self):
        b=self.bot(self.guide,screen('begin','foe'),self.loss,rounds=3,retry_loss=False)
        b.run()
        self.assertEqual((b.started,b.done,b.spent),(1,0,0))
        self.assertEqual(b.clicks,[(640,673),(640,646)])

    def test_guide_after_skip_resumes_wait_without_repeating_skip(self):
        b=self.bot(screen('success','chest','claim','skip'),self.guide,
                   screen('success','retry','leave'),screen())
        b.run()
        self.assertEqual(b.clicks,[(468,659),(640,673),(467,659)])
        self.assertEqual((b.started,b.done,b.spent),(1,1,0))

    def test_page_changed_before_click_reenters_state_loop(self):
        loss=screen('loss','loss_info','loss_continue')

        class RecoveryRun(Run):
            def __init__(self,*screens,**options):
                super().__init__(*screens,**options)
                self.raised=False

            def click(self,x,y,delay=.19,**kwargs):
                if (x,y)==(639,647) and not self.raised:
                    self.raised=True
                    self.frames[0]=loss
                    raise ResumablePageChange(
                        '前台点击暂停 · 页面变化（rules → loss） · 位置 (1278,1294) · 等待 0.40 秒')
                return super().click(x,y,delay)

        b=RecoveryRun(screen('board','rules'))
        with patch('vine.levels',return_value={}):
            message=b.run()
        self.assertEqual(b.clicks,[])
        self.assertIn('竞秘失败',message)
        self.assertEqual((b.started,b.done),(1,0))
        self.assertTrue(any('重新识别当前画面后继续' in note for note in b.log))

    def test_accidental_rules_page_during_play_reenters_loop_and_continues(self):
        from vine_rules import Choice
        rules=screen('board','rules')
        table=screen('table','wax','hand8','rules_icon','empty')
        cards=tuple('AY AR QY TR TG 7B 6Y 4G'.split())

        class StopAfterRecovery(Exception):
            pass

        class RecoveryRun(Run):
            def __init__(self,*screens,**options):
                super().__init__(*screens,**options)
                self.click_calls=[]
                self.play_calls=0

            def click(self,x,y,delay=.19,**kwargs):
                self.click_calls.append((x,y))
                if (x,y)==(96,38):
                    self.frames[0]=rules
                    raise ResumablePageChange(
                        '前台点击暂停 · 页面变化（table → rules） · 位置 (192,76) · 等待 1.08 秒')
                if (x,y)==(639,647):
                    self.frames[0]=table
                    return
                return super().click(x,y,delay)

            def play(self,img):
                self.play_calls+=1
                if not self.read_levels:raise StopAfterRecovery
                return super().play(img)

        b=RecoveryRun(table)
        with patch('vine.read_hand',return_value=cards), \
             patch('vine.counters',return_value=(3,0,300,4,4,14)), \
             patch('vine.lifted',return_value=False), \
             patch('vine.levels',return_value={}), \
             patch('vine.plan',return_value=('',Choice('弃牌',(0,1,2,3),0))):
            with self.assertRaises(StopAfterRecovery):b.run()
        self.assertEqual(b.click_calls,[(96,38),(639,647)])
        self.assertEqual(b.play_calls,2)
        self.assertFalse(b.read_levels)
        self.assertEqual((b.started,b.round),(1,3))
        self.assertTrue(any('重新识别当前画面后继续' in note for note in b.log))

    def test_no_click_for_unrelated_dialog_disabled_or_ambiguous_button(self):
        disabled=self.guide.copy()
        disabled[660:687,550:730]=60
        for key,rows in [(357,[('内幕交换',460,118)]),(353,[('是否消耗古董币',640,512)]),
                         (555,[('兑换',640,673)]),(555,[('确定',610,673)]),
                         (555,self.text[555]*2)]:
            with patch.dict(self.text,{key:rows}):
                b=self.bot(self.guide)
                with self.assertRaises(core.BotError):b.wait(lambda a,g:False,'timeout',1)
                self.assertFalse(b.clicks)
        for a,advice in [(disabled,False),(screen(),False),(self.guide,True)]:
            b=self.bot(a,advice=advice)
            with self.assertRaises(core.BotError):b.wait(lambda a,g:False,'timeout',1)
            self.assertFalse(b.clicks)

    def test_one_frame_or_lingering_tutorial_never_leads_to_extra_clicks(self):
        b=self.bot(self.guide)
        b.sample=Mock(side_effect=[self.guide,self.loss,self.loss])
        b.run()
        self.assertFalse(b.clicks)
        b=self.bot(self.guide,self.guide)
        with self.assertRaises(core.BotError):b.run()
        self.assertEqual(b.clicks,[(640,673)])
        self.assertEqual(b.started,0)

    def test_delayed_close_requires_same_tutorial_and_button(self):
        a=self.guide
        self.assertEqual(delayed_click_check(a,a,(1280,1346)),('',False))
        changed=a.copy()
        changed[107:130,366:552]=20
        for page in (changed,screen(),self.loss):
            self.assertTrue(delayed_click_check(a,page,(1280,1346))[0])
        self.assertTrue(delayed_click_check(a,a,(1620,1318))[0])


class QuillFaces(TestCase):
    def setUp(self):
        from vine_vision import RANK_TEMPLATES
        self.cards=('AB','KY','TR','TG','8R','7G','5R','3B')
        self.a=screen('table','wax','hand8','empty')
        colors={'Y':(0,140,200),'R':(0,0,190),'G':(100,170,25),'B':(190,80,30)}
        for x,(rank,suit) in zip(positions(),self.cards):
            self.a[537:650,x:x+73]=244
            t=next(t for key,t in RANK_TEMPLATES if key==rank)
            paste(self.a,t[:,:,None],x+2,541)
            self.a[572:617,x+19:x+56]=colors[suit]
        x,y=positions()[2:4]
        paste(self.a,BANK['penmark'][:,:,None],x+33,552)
        # Only 102 saturated green pixels survive on the second 10.
        self.symbol=self.a[572:617,y+19:y+56]
        self.symbol[:]=244
        self.symbol[13:30,8:28]=(162,180,152)
        self.symbol[13:30,8:14]=(100,170,25)
        self.mark=self.a[552:579,y+33:y+70]
        self.mark[:,10:]=BANK['penmark'][:,10:,None]

    def test_round_six_verifies_both_tens_after_quill_without_reusing_it(self):
        from vine_vision import read_hand,quill_marks
        self.assertEqual(read_hand(self.a),self.cards)
        self.assertEqual(read_hand(self.a,allow_selected=True),self.cards)
        marks={'TR':'quill','TG':'quill'}
        self.assertEqual(quill_marks(gray(self.a),self.cards),marks)
        bot=Run(self.a)
        bot.round=6
        bot.confirm_stamp('quill',self.cards,(2,3))
        self.assertEqual(bot.marks,marks)
        self.assertFalse(bot.clicks or bot.skipped_seals)

    def test_muted_suit_requires_both_imprint_and_consistent_colour(self):
        from vine_vision import read_hand
        self.symbol[13:30,14:28]=(152,152,180)
        self.assertFalse(read_hand(self.a))
        self.symbol[13:30,14:28]=244
        self.assertFalse(read_hand(self.a))
        self.symbol[13:30,14:28]=(162,180,152)
        self.mark[:]=244
        self.assertFalse(read_hand(self.a))


class DuplicateFaces(TestCase):
    cards=('KY','JY','TY','9R','8R','7R','7R','2G')

    def test_round_nine_reads_both_sevens_but_marks_only_one(self):
        from vine_vision import RANK_TEMPLATES,read_hand,quill_marks
        from vine_rules import Rules,best
        img=screen('table','wax','hand8','empty')
        colors={'Y':(0,140,200),'R':(0,0,190),'G':(100,170,25)}
        for x,(rank,suit) in zip(positions(),self.cards):
            img[537:650,x:x+73]=245
            t=next(t for key,t in RANK_TEMPLATES if key==rank)
            paste(img,t[:,:,None],x+2,541)
            img[572:617,x+19:x+56]=colors[suit]
        paste(img,BANK['penmark'][:,:,None],positions()[6]+30,550)
        self.assertEqual(read_hand(img),self.cards)
        marks=quill_marks(gray(img),self.cards)
        self.assertEqual(marks,{6:'quill'})
        move=best(self.cards,Rules(marks=marks))
        self.assertEqual((move.name,move.picks),('连环',(1,2,3,4,6)))
        self.assertEqual(best(('7R','7R'),Rules(marks={1:'quill'})).score,(30+14)*(2+4))
        img[572:617,positions()[6]+19:positions()[6]+56]=245
        self.assertFalse(read_hand(img))

    def test_duplicate_face_still_requires_distinct_slots(self):
        a=screen('table','wax','hand8','empty')
        b=screen('table','wax','hand8','play')
        x=positions()[6]
        raise_card(b,6)
        bot=Run(a,b)
        with patch('vine.read_hand',return_value=self.cards):
            with self.assertRaises(core.BotError):bot.set_selection(self.cards,(),(5,5))
            self.assertFalse(bot.clicks)
            bot.set_selection(self.cards,(),(6,))
        self.assertEqual(bot.clicks,[(x+36,588)])


def stamp_panel(key='moon',text='moon_text',confirm=False):
    from vine_vision import STAMP_ICONS
    a=screen('stamp_back','hand8',text)
    if confirm:paste(a,BANK['stamp_confirm'][:,:,None],*BANK['xy_stamp_confirm'])
    paste(a,STAMP_ICONS[key][:,:,None],1037,227)
    return a


class StampSelection(TestCase):
    cards=('AY','KG','QB','JB','9Y','8Y','4Y','3G')

    def setUp(self):
        from itertools import count
        self.enterContext(patch('vine.time')).monotonic.side_effect=count(0,.2)
        self.panel=stamp_panel()
        self.table=screen('table','wax','hand8','empty')

    def test_moon_caption_and_icon_outweigh_similar_rose_template(self):
        from vine_vision import stamp_symbol,stamp_caption
        a=stamp_panel(text='rose_text')
        reader=Mock()
        reader.words.return_value=[('将最多3张选定传闻转换为',610,421),('月牙花色',720,421)]
        self.assertEqual(stamp_symbol(gray(a)),'moon')
        self.assertTrue(stamp_caption(reader,a,gray(a),'moon'))
        self.assertFalse(stamp_caption(reader,a,gray(a),'rose'))
        self.assertEqual(stage(gray(a)),'stamp_target')
        for bad in (stamp_panel('rose'),stamp_panel('quill'),screen('hand8','moon_text','stamp_back')):
            b=TimedRun(bad)
            b.v=reader
            with self.assertRaisesRegex(core.BotError,'未核实印章'):
                b.select_stamp('moon',self.cards,(2,))
            self.assertFalse(b.clicks)

    def test_dimmed_quill_details_only_tap_empty_felt(self):
        for sort in ('table','table_suit'):
            popup=screen(sort,'hand8','quill_use','use')
            self.assertEqual(stage(gray(popup)),'stamp_popup')
            self.assertEqual(stage(gray(screen(sort,'hand8','quill_use'))),'table')
            b=TimedRun(popup,popup,self.table)
            b.dismiss_overlay('stamp_popup')
            self.assertEqual(b.clicks,[(700,347),(416,368)])
            b.dismiss_overlay('stamp_popup')
            self.assertEqual(len(b.clicks),2)
            b=TimedRun(popup,self.table)
            b.dismiss_overlay('stamp_popup')
            self.assertEqual(b.clicks,[(700,347)])

    def test_details_opened_during_selection_cancel_stale_click(self):
        popup=screen('table','hand8','quill_use','use')
        b=TimedRun(popup)
        with self.assertRaises(ResumablePageChange):b.set_selection(self.cards,(),(1,))
        self.assertFalse(b.clicks)
        b=TimedRun(popup,popup,popup)
        with self.assertRaisesRegex(core.AbortRequested,'未使用或出售'):b.dismiss_overlay('stamp_popup')
        self.assertEqual(b.clicks,[(700,347),(416,368)])

    def test_timeout_cancels_once_and_skips_seal_only_after_same_round(self):
        from vine_rules import Choice
        popup=screen('moon_use','use')
        for current in (9,10):
            b=TimedRun(self.table,popup,self.panel,self.panel,self.table)
            b.round=9
            with patch('vine.stamp_cards',return_value=(self.cards,())), \
                 patch('vine.read_hand',return_value=self.cards), \
                 patch('vine.counters',return_value=(current,0,900,2,3,12)):
                if current==9:
                    b.stamp('moon',1099,Choice('转色',(2,),0),self.cards)
                    self.assertEqual(b.skipped_seals,{'moon'})
                else:
                    with self.assertRaisesRegex(core.BotError,'印章目标未确认'):
                        b.stamp('moon',1099,Choice('转色',(2,),0),self.cards)
                    self.assertFalse(b.skipped_seals)
            self.assertEqual(b.clicks,[(1099,177),(1099,268),(positions()[2]+36,557),(471,659)])
            self.assertEqual(sum('0.6' in note for note in b.log),1)
            self.assertFalse(b.marks)

    def test_delayed_confirmation_needs_same_slot_suit_and_enabled_button(self):
        ready=stamp_panel(confirm=True)
        original=(self.cards,(2,))
        for other in ((self.cards,(3,)),(('AR',)+self.cards[1:],(2,)),((),(2,))):
            with patch('vine.stamp_cards',side_effect=[original,other]):
                self.assertTrue(delayed_click_check(ready,ready,(1610,1320))[0])
        with patch('vine.stamp_cards',return_value=original):
            self.assertTrue(delayed_click_check(ready,self.panel,(1610,1320))[0])
            self.assertTrue(delayed_click_check(ready,stamp_panel('rose',confirm=True),(1610,1320))[0])
            self.assertEqual(delayed_click_check(ready,ready,(1610,1320)),('',False))

    def test_no_cancel_in_unknown_page_or_on_stop(self):
        b=TimedRun(screen())
        b.round=9
        self.assertFalse(b.recover_stamp('moon',self.cards))
        b=TimedRun(self.panel)
        b.pause=Mock(side_effect=core.AbortRequested('F8'))
        with self.assertRaises(core.AbortRequested):b.recover_stamp('moon',self.cards)
        self.assertFalse(b.clicks or b.skipped_seals)


class CaptureRecovery(TestCase):
    """Elapsed capture time can exceed the original check without any input."""
    def setUp(self):
        self.elapsed=0
        self.enterContext(patch('vine.time')).monotonic.side_effect=lambda:self.elapsed
        self.hand=screen('table','wax','hand8','play')
        self.b=TimedRun(self.hand)
        self.b.pause=self.advance

    def advance(self,t):
        self.elapsed+=t

    def test_slow_first_match_gets_a_second_sample_before_submitting_once(self):
        from vine_rules import Choice
        cards=tuple('AY AR QY TR TG 7B 6Y 4G'.split())
        for i in (0,1,3,4):
            raise_card(self.hand,i)
        b=self.b
        b.frames.append(screen())
        b.round,b.levels,b.read_levels=1,{},False
        def slow():
            self.advance(3.15)
            return self.hand
        def confirmed(*args):
            b.sample=Mock(side_effect=slow)
            return self.hand
        with patch('vine.counters',return_value=(1,0,150,3,4,14)), \
             patch('vine.read_hand',return_value=cards),patch('vine.preview',return_value='双发'), \
             patch('vine.plan',return_value=('',Choice('双发',(0,1,3,4),164))), \
             patch.object(b,'set_selection',side_effect=confirmed) as pick:
            b.play(self.hand)
        self.assertEqual(pick.call_count,1)
        self.assertEqual(b.sample.call_count,2)
        self.assertEqual(b.clicks,[(817,462)])

    def test_capture_gap_resets_hits_and_needs_two_new_matches(self):
        from screen import CaptureUnavailable,StaleFrame
        frames=iter([self.hand,StaleFrame(),CaptureUnavailable(),self.hand,self.hand])
        def capture():
            self.advance(.45)
            frame=next(frames)
            if isinstance(frame,Exception):raise frame
            return frame
        self.b.sample=Mock(side_effect=capture)
        self.assertTrue(self.b.poll(lambda a,g:stage(g)=='table',1,2))
        self.assertEqual(self.b.sample.call_count,5)
        self.assertFalse(self.b.clicks)

    def test_one_late_match_cannot_authorize_a_changed_page(self):
        pages=iter([self.hand,screen('begin','foe')])
        def capture():
            self.advance(3.1)
            return next(pages)
        self.b.sample=capture
        self.assertIsNone(self.b.poll(lambda a,g:stage(g),2,2))
        self.assertFalse(self.b.clicks)

    def test_outage_is_bounded_and_stop_interrupts_recovery(self):
        from screen import CaptureUnavailable
        self.b.sample=Mock(side_effect=CaptureUnavailable())
        self.assertIsNone(self.b.poll(lambda a,g:True,2,2))
        self.assertLess(self.elapsed,8.1)
        self.b.sample.side_effect=core.AbortRequested('F8')
        with self.assertRaisesRegex(core.AbortRequested,'F8'):
            self.b.poll(lambda a,g:True,2,2)
        self.assertFalse(self.b.clicks)


class RecognitionRecovery(TestCase):
    cards=('QG','JR','JG','TR','9R','9B','7R','2G')
    nums=(5,384,1500,1,3,12)

    def setUp(self):
        from itertools import count
        self.enterContext(patch('vine.time')).monotonic.side_effect=count(0,.2)
        self.a=screen('table','wax','hand8','empty')
        self.hand=self.enterContext(patch('vine.read_hand',return_value=self.cards))
        self.marks=self.enterContext(patch('vine.quill_marks',return_value={}))
        self.enterContext(patch('vine.counters',return_value=self.nums))
        self.enterContext(patch('vine.stamps',return_value={'quill':1073}))

    def table(self,*frames):
        b=TimedRun(self.a,*frames)
        b.round,b.read_levels,b.levels=5,False,{}
        return b

    def test_visible_second_quill_does_not_veto_marked_targets(self):
        b=self.table()
        self.marks.return_value={'JR':'quill','JG':'quill'}
        b.confirm_stamp('quill',self.cards,(1,2))
        self.assertEqual(b.marks,self.marks.return_value)
        self.assertFalse(b.skipped_seals or b.clicks)
        self.assertFalse(any('0.6' in note for note in b.log))

    def test_delayed_marks_require_both_targets_and_two_fresh_frames(self):
        b=self.table()
        pauses=[]
        def settle(t):
            if t!=0.6:return
            pauses.append(t)
            both={'JR':'quill','JG':'quill'}
            self.marks.side_effect=iter([both,{'JR':'quill'},both,both])
        b.pause=settle
        b.confirm_stamp('quill',self.cards,(1,2))
        self.assertEqual(pauses,[0.6])
        self.assertEqual(list(self.marks.side_effect),[])
        self.assertEqual(b.marks,{'JR':'quill','JG':'quill'})
        self.assertFalse(b.clicks)

    def test_missing_effect_replans_without_bonus_or_another_use(self):
        from vine_rules import Choice
        b=self.table()
        b.confirm_stamp('quill',self.cards,(1,2))
        self.assertEqual(b.skipped_seals,{'quill'})
        self.assertFalse(b.marks or b.clicks)
        with patch('vine.plan',return_value=('',Choice('成对',(1,2),100))) as plan, \
             patch.object(b,'set_selection',side_effect=core.AbortRequested('F8')):
            with self.assertRaises(core.AbortRequested):b.play(self.a)
        self.assertNotIn('quill',plan.call_args.args[-1])
        self.assertFalse(b.clicks)

    def test_slow_highscore_reports_progress_without_shortening_search(self):
        from itertools import count
        from vine_rules import plan
        b=self.table()
        b.opt=VinePlan(strategy='highscore',advice=True)
        with patch('vine.time') as clock, patch('vine.stamps',return_value={}), \
             patch('vine.plan',wraps=plan) as planner:
            clock.monotonic.side_effect=count(0,10)
            b.play(self.a)
        self.assertEqual(planner.call_args.kwargs['round_target'],1500)
        self.assertEqual(planner.call_args.args[2],1116)
        self.assertTrue(any('正在模拟补牌 12/192' in line for line in b.log))
        self.assertIn('/192',b.log[-1])
        self.assertFalse(b.clicks)

    def test_lauren_excludes_faces_from_forecast_but_keeps_real_observations(self):
        from vine_rules import FACE_CARDS
        self.hand.return_value=tuple('AY 9Y 6Y 2Y 8R 3G 7G TB'.split())
        for hero,already_seen,excluded in ((3,set(),True),(3,{'JR'},False),(5,set(),False)):
            b=self.table()
            b.current_level=(hero,1)
            b.seen.update(already_seen)
            with patch('vine.plan',side_effect=core.AbortRequested('F8')) as plan:
                with self.assertRaises(core.AbortRequested):b.play(self.a)
            self.assertEqual(b.seen,set(self.hand.return_value)|already_seen)
            self.assertEqual(plan.call_args.kwargs['seen'],b.seen|FACE_CARDS if excluded else b.seen)
            self.assertFalse(b.clicks)

    def test_changed_hand_after_stamp_is_not_authorized(self):
        b=self.table()
        self.hand.return_value=('KG',)+self.cards[1:]
        self.marks.return_value={'JR':'quill','JG':'quill'}
        with self.assertRaisesRegex(core.BotError,'未确认印章'):
            b.confirm_stamp('quill',self.cards,(1,2))
        self.assertFalse(b.marks or b.skipped_seals or b.clicks)
        self.assertEqual(sum('0.6' in note for note in b.log),1)

    def test_converted_hand_may_be_reordered(self):
        b=self.table()
        self.hand.return_value=tuple(reversed(('QR',)+self.cards[1:]))
        b.confirm_stamp('rose',self.cards,(0,))
        self.assertFalse(b.clicks or b.marks or b.skipped_seals)

    def test_preview_recovers_without_repeating_selection(self):
        from vine_rules import Choice
        picked=screen('table','wax','hand8','play')
        for j in (1,2):raise_card(picked,j)
        b=self.table(picked,self.a)
        b.frames[0]=picked
        with patch('vine.plan',return_value=('',Choice('成对',(1,2),100))), \
             patch.object(b,'set_selection',return_value=picked) as select, \
             patch('vine.preview',side_effect=['','成对','成对']):
            b.play(self.a)
        self.assertEqual(select.call_count,1)
        self.assertEqual(b.clicks,[(817,462)])

    def test_transient_preview_miss_at_click_does_not_abort(self):
        from vine_rules import Choice
        picked=screen('table','wax','hand8','play')
        for j in (1,2):raise_card(picked,j)
        b=self.table(picked,self.a)
        b.frames[0]=picked
        clicked=[]
        def click(x,y,delay=.19,**kwargs):
            check=kwargs.get('entry_check')
            if check is not None and not check():
                raise core.AbortRequested('未确认原手牌或出牌状态，已暂停，未重复提交')
            clicked.append((x,y))
            return True
        b.click=click
        with patch('vine.plan',return_value=('',Choice('成对',(1,2),100))), \
             patch.object(b,'set_selection',return_value=picked), \
             patch('vine.preview',side_effect=['成对','','成对']):
            b.play(self.a)
        self.assertEqual(clicked,[(817,462)])

    def test_persistent_preview_mismatch_at_click_still_refuses_submit(self):
        from vine_rules import Choice
        picked=screen('table','wax','hand8','play')
        for j in (1,2):raise_card(picked,j)
        b=self.table(picked,self.a)
        b.frames[0]=picked
        clicked=[]
        def click(x,y,delay=.19,**kwargs):
            check=kwargs.get('entry_check')
            if check is not None and not check():
                raise core.AbortRequested('未确认原手牌或出牌状态，已暂停，未重复提交')
            clicked.append((x,y))
            return True
        b.click=click
        with patch('vine.plan',return_value=('',Choice('成对',(1,2),100))), \
             patch.object(b,'set_selection',return_value=picked), \
             patch('vine.preview',side_effect=['成对','','','','']):
            with self.assertRaisesRegex(core.AbortRequested,'未确认原手牌'):
                b.play(self.a)
        self.assertEqual(clicked,[])

    def test_waiting_after_submit_does_not_send_again(self):
        b=self.table()
        b.last_play=(self.nums,self.cards)
        def settle(t):
            if t==0.6:b.frames=[screen('shop','next')]
        b.pause=settle
        b.play(self.a)
        self.assertFalse(b.clicks)

    def test_exhausted_plays_wait_for_round_end(self):
        b=self.table()
        b.pause=Mock()
        b.sample=Mock(side_effect=[self.a,screen('shop','next'),screen('shop','next')])
        with patch('vine.counters',return_value=(5,0,1650,0,0,14)):
            b.play(self.a)
        self.assertFalse(b.clicks)

    def test_winning_score_waits_for_round_end(self):
        b=self.table()
        b.pause=Mock()
        b.sample=Mock(side_effect=[self.a,screen('shop','next'),screen('shop','next')])
        with patch('vine.counters',return_value=(3,963,300,3,2,12)):
            b.play(self.a)
        self.assertFalse(b.clicks)

    def test_f8_during_wait_never_restarts(self):
        b=self.table()
        def stop(t):
            if t==0.6:raise core.AbortRequested('F8')
        b.pause=stop
        with self.assertRaises(core.AbortRequested):
            b.confirm_stamp('quill',self.cards,(1,2))
        self.assertFalse(b.clicks or b.marks or b.skipped_seals)

    def test_payment_recovery_only_reads_receipt(self):
        before=screen('success','chest','claim','skip')
        receipt=screen('success','received','retry','leave')
        b=TimedRun(before,screen(),claim=True,rounds=0)
        b.v.words.return_value=[('5000',0,0)]
        def settle(t):
            if t==0.6:b.frames=[receipt]
        b.pause=settle
        with patch('vine.bill',return_value=(1,6,5)),patch('vine.balance',return_value=0):
            self.assertEqual(b.settlement(),0)
        self.assertEqual((b.spent,b.clicks),(5,[(808,659)]))


class SelectionRecovery(TestCase):
    cards=('TR','TB','7Y','6R','5Y','4Y','4B','3Y')
    picked=(2,3,4)

    def setUp(self):
        from itertools import count
        self.enterContext(patch('vine.time')).monotonic.side_effect=count(0,.2)
        self.hand=self.enterContext(patch('vine.read_hand',return_value=self.cards))

    def table(self,*picked):
        a=screen('table','wax','hand8','play' if picked else 'empty')
        for j in picked:raise_card(a,j)
        self.assertEqual(lifted(gray(a)),picked)
        return a

    def test_only_missed_card_is_retried_through_animation(self):
        before=self.table(*self.picked)
        hover=before.copy()
        hover[570:624,721:780]=215
        six=self.table(*self.picked,5)
        eight=self.table(*self.picked,5,7)
        b=TimedRun(before,hover,six,eight)
        attempts=[]
        click=b.click
        def record(x,y,delay,**kwargs):
            attempts.append(bool(b.b.card_retry))
            if b.b.card_retry:
                self.assertFalse(b.b.card_retry(hover))
                self.assertTrue(b.b.card_retry(six))
            click(x,y,delay)
        b.click=record
        self.assertIs(b.set_selection(self.cards,self.picked,(*self.picked,5,7)),eight)
        self.assertEqual(attempts,[False,True,False])
        self.assertEqual(b.clicks,[(754,588),(754,588),(902,588)])
        self.assertIsNone(b.b.card_retry)

    def test_late_success_after_grace_period_never_toggles_twice(self):
        before=self.table(*self.picked)
        after=self.table(*self.picked,5)
        b=TimedRun(before,after)
        b.sample=Mock(side_effect=[before]*6+[after]*2)
        self.assertIs(b.set_selection(self.cards,self.picked,(*self.picked,5)),after)
        self.assertEqual(b.clicks,[(754,588)])

    def test_changed_selection_suit_missing_hand_or_panel_never_retried(self):
        before=self.table(*self.picked)
        for after,hand in [(self.table(*self.picked,6),self.cards),
                           (self.table(*self.picked),('TY',)+self.cards[1:]),
                           (self.table(*self.picked),()),(screen('shop','next'),self.cards)]:
            b=TimedRun(before,after)
            self.hand.side_effect=lambda a,**kw:self.cards if a is before else hand
            with self.assertRaisesRegex(core.BotError,'未继续'):
                b.set_selection(self.cards,self.picked,(*self.picked,5))
            self.assertEqual(b.clicks,[(754,588)])

    def test_retry_limit_and_f8_on_retry(self):
        a=self.table(*self.picked)
        b=TimedRun(a,a,a,a)
        with self.assertRaisesRegex(core.BotError,'补点两次'):
            b.set_selection(self.cards,self.picked,(*self.picked,5))
        self.assertEqual(b.clicks,[(754,588)]*3)
        b=TimedRun(a,a)
        b.click=Mock(side_effect=[None,core.AbortRequested('F8')])
        with self.assertRaises(core.AbortRequested):
            b.set_selection(self.cards,self.picked,(*self.picked,5))
        self.assertEqual(b.click.call_count,2)
        self.assertIsNone(b.b.card_retry)

    def test_partial_takeover_retries_only_missed_deselection(self):
        a=self.table(*self.picked)
        empty=self.table()
        b=TimedRun(a,a,self.table(2,3),self.table(2),empty)
        self.assertIs(b.clear_selection(a),empty)
        self.assertEqual(b.clicks,[(positions()[j]+36,557) for j in (4,4,3,2)])

    def test_selected_face_unreadable_reuses_known_hand(self):
        before=self.table(*self.picked)
        after=self.table(*self.picked,5)
        b=TimedRun(before,after)
        def read(a,**kw):
            return self.cards if kw.get('known')==self.cards or a is before else ()
        self.hand.side_effect=read
        self.assertIs(b.set_selection(self.cards,self.picked,(*self.picked,5)),after)
        self.assertEqual(b.clicks,[(754,588)])

    def test_clear_selection_by_lift_when_raised_faces_unreadable(self):
        a=self.table(*self.picked)
        empty=self.table()
        b=TimedRun(a,self.table(2,3),self.table(2),empty)
        self.hand.side_effect=lambda img,**kw:() if lifted(gray(img)) else self.cards
        self.enterContext(patch('vine.unraised_cards',return_value=('?0','?1')))
        self.assertIs(b.clear_selection(a),empty)
        self.assertEqual(b.clicks,[(positions()[j]+36,557) for j in (4,3,2)])

    def test_clear_selection_replans_when_live_selection_changed(self):
        a=self.table(*self.picked)
        b=TimedRun(self.table(2,3),self.table(2),self.table())
        self.hand.side_effect=lambda img,**kw:() if lifted(gray(img)) else self.cards
        self.enterContext(patch('vine.unraised_cards',return_value=('?0','?1')))
        self.assertIs(b.clear_selection(a),b.frames[0])
        self.assertEqual(b.clicks,[(positions()[j]+36,557) for j in (3,2)])

    def test_stamp_has_no_retry(self):
        a=stamp_panel()
        b=TimedRun(a,a)
        with patch('vine.stamp_cards',return_value=(self.cards,())):
            with self.assertRaisesRegex(core.BotError,'印章目标未确认'):
                b.select_stamp('moon',self.cards,(2,))
        self.assertEqual(b.clicks,[(positions()[2]+36,557)])

    def test_submit_once_only_after_final_hand_check(self):
        from vine_rules import Choice
        self.enterContext(patch('vine.plan',return_value=('',Choice('连环',(2,3,4,5,7),260))))
        self.enterContext(patch('vine.counters',return_value=(2,0,225,4,4,12)))
        preview=self.enterContext(patch('vine.preview',return_value='连环'))
        for change in (False,True):
            a=self.table()
            goal=(2,3,4,5,7)
            b=TimedRun(a,a,*(self.table(*goal[:n]) for n in range(1,6)),a)
            b.round,b.levels,b.read_levels=2,{},False
            if change:
                def swap(*args):
                    self.hand.return_value=self.cards[::-1]
                    return '连环'
                preview.side_effect=swap
                with self.assertRaisesRegex(core.BotError,'未提交'):b.play(a)
            else:b.play(a)
            self.assertEqual(b.clicks.count((817,462)),int(not change))
            self.assertEqual(len(b.clicks),6+int(not change))


class ShopRecovery(TestCase):
    def setUp(self):
        from itertools import count
        clock=self.enterContext(patch('vine.time'))
        clock.monotonic.side_effect=count(0,.5)
        self.shop=screen('shop','next')
        self.begin=screen('begin','foe')
        self.loss=screen('loss','loss_info','loss_continue')
        self.crown=('储君之冠',945,318,5)

    def test_next_retry_only_on_same_shop(self):
        self.shop[29:55,237:253]=220
        b=TimedRun(self.shop,self.shop,self.begin,shop=False)
        b.shop(self.shop)
        self.assertEqual(b.clicks,[(802,646)]*2)
        self.assertIn('已进入下一回合',b.log[-1])

    def test_next_with_shifted_title_and_changed_table_rim(self):
        # Native 720p can leave all the prompt lettering intact while the
        # background no longer matches the full blank-area template.
        g=gray(screen('foe'))
        paste(g,BANK['begin'],254,338)
        paste(g,BANK['blanks'][8:-8,10:-10],588,641)
        banner=np.repeat(g[:,:,None],3,axis=2)
        b=TimedRun(self.shop,banner,self.loss,shop=False,retry_loss=False)
        b.run()
        self.assertEqual(b.clicks,[(802,646),(640,646)])
        self.assertEqual((b.started,b.spent),(1,0))
        self.assertEqual(delayed_click_check(banner,banner,(1280,1292)),('',False))
        for area in (np.s_[325:375,235:370],np.s_[325:375,840:950],np.s_[623:675,568:708]):
            missing=g.copy()
            missing[area]=45
            self.assertNotEqual(stage(missing),'begin')

    def test_next_never_retries_after_balance_change(self):
        self.shop[29:55,237:253]=220
        changed=self.shop.copy()
        changed[29:55,237:253]=0
        b=TimedRun(self.shop,changed,shop=False)
        with self.assertRaises(core.AbortRequested) as stopped:b.shop(self.shop)
        self.assertTrue(stopped.exception.final)
        self.assertEqual(b.clicks,[(802,646)])

    def test_unconfirmed_purchase_does_not_repeat_or_end_game(self):
        for remaining in (5,3,None):
            b=TimedRun(self.shop,self.shop,self.begin,self.loss)
            with patch('vine.shop_pick',return_value=self.crown) as pick, \
                 patch('vine.shop_funds',return_value=remaining):
                self.assertIn('竞秘失败',b.run())
            self.assertEqual(pick.call_count,2)
            self.assertEqual(b.clicks,[(945,318),(802,646),(640,646)])
            self.assertFalse(b.owned)
            self.assertTrue(any('不补点' in t for t in b.log))
            self.assertEqual((b.started,b.spent),(1,0))

    def test_no_phantom_upgrade_when_ocr_missing_and_expected_zero(self):
        b=TimedRun(self.shop,self.shop,self.begin)
        b.read_levels=False
        with patch('vine.shop_pick',return_value=('同心拉格',585,466,3)):
            b.shop(self.shop)
        self.assertEqual((b.upgrades,b.read_levels),(0,False))
        self.assertEqual(b.clicks,[(585,466),(802,646)])

    def test_empty_original_slot_with_missing_funds(self):
        b=TimedRun(self.shop,self.shop,self.begin)
        b.v.words.return_value=[('曾无道具',823,302)]
        with patch('vine.shop_pick',return_value=self.crown) as pick:
            b.shop(self.shop)
        self.assertEqual(pick.call_count,2)
        self.assertEqual(b.owned,{'储君之冠'})
        self.assertEqual(b.clicks,[(945,318),(802,646)])
        self.assertTrue(any('商品位已空' in s for s in b.log))
        self.assertIn('已进入下一回合',b.log[-1])

    def test_balance_confirmed_can_make_a_different_purchase(self):
        b=TimedRun(self.shop,self.shop,self.shop,self.begin)
        first=('同心拉格',585,466,8)
        with patch('vine.shop_pick',side_effect=[first,first,self.crown,self.crown,None]), \
             patch('vine.shop_funds',side_effect=[8,None,5,5,0,0]):
            b.shop(self.shop)
        self.assertEqual(b.upgrades,1)
        self.assertEqual(b.owned,{'储君之冠'})
        self.assertEqual(b.clicks,[(585,466),(945,318),(802,646)])

    def test_changed_offer_is_not_purchased(self):
        b=TimedRun(self.shop,self.begin)
        with patch('vine.shop_pick',side_effect=[self.crown,None]):
            b.shop(self.shop)
        self.assertEqual(b.clicks,[(802,646)])

    def test_advanced_page_or_unknown_dialog_no_next_click(self):
        for page in (self.begin,screen()):
            b=TimedRun(self.shop,page)
            with patch('vine.shop_pick',return_value=self.crown):
                if page is self.begin:b.shop(self.shop)
                else:
                    with self.assertRaisesRegex(core.BotError,'未确认桌边下一回合'):
                        b.shop(self.shop)
            self.assertEqual(b.clicks,[(945,318)])

    def test_stop_during_verification_is_not_a_timeout(self):
        b=TimedRun(self.shop,self.shop)
        with patch('vine.shop_pick',return_value=self.crown), \
             patch('vine.shop_funds',side_effect=core.AbortRequested('F8')):
            with self.assertRaises(core.AbortRequested):b.shop(self.shop)
        self.assertEqual(b.clicks,[(945,318)])
        self.assertFalse(b.owned)

    def test_missing_digits_differ_from_zero_and_empty_slot_needs_no_button(self):
        from vine_vision import shop_funds,shop_slot_empty
        v=Mock()
        v.words.side_effect=[[],[],[],[('0',242,43)]]
        self.assertIsNone(shop_funds(v,self.shop))
        self.assertEqual(shop_funds(v,self.shop),0)
        v.words.side_effect=None
        v.words.return_value=[('暂无道具',823,302)]
        self.assertTrue(shop_slot_empty(v,self.shop,945,318))
        self.shop[312:323,924:944]=220
        self.assertFalse(shop_slot_empty(v,self.shop,945,318))


class NewFailureSummary(TestCase):
    def test_blank_continue_failure_summary_is_recognized_as_loss(self):
        # Current 阿芙 failure statistics page: 竞秘失败 + 点击空白处继续,
        # without the old buttons/templates that the previous loss page used.
        self.assertEqual(stage(gray(screen('loss','loss_continue'))),'loss')
        self.assertEqual(stage(gray(screen('loss','loss_info','loss_continue'))),'loss')


class DelayedClick(TestCase):
    """Only replay captures. The mock backend counts accepted clicks."""
    def setUp(self):
        from coffee import Bridge
        with patch('coffee.Capture'),patch('coffee.win32process.GetWindowThreadProcessId'):
            self.b=Bridge(1,Mock(baseline=(2560,1440)),Mock(),True,Mock())
        self.b.cursor_sync=True
        self.b.stop.wait.return_value=False
        self.b.last_frame=screen('board','rules')
        self.b.check=Mock(return_value=True)
        self.b.valid=Mock(return_value=True)
        self.sent=[]
        def delayed(h,move,seen,opts,valid,dims):
            if not opts['refresh']():return False
            self.sent.append(seen.point)
            return True
        self.enterContext(patch('coffee.background_input',side_effect=delayed))
        self.enterContext(patch('coffee.time',monotonic=Mock(side_effect=[0,1,2,3,4])))

    def test_animation_rereads_until_original_returns(self):
        from screen import StaleFrame
        old=self.b.last_frame
        changed=old.copy()
        changed[629:664,595:684]=240
        self.b.raw=Mock(side_effect=[StaleFrame('过渡帧'),changed,old])
        self.b.click((1278,1294))
        self.assertEqual(self.b.raw.call_count,3)
        self.assertEqual(self.sent,[(1278,1294)])

    def test_vine_delayed_click_settles_then_checks_original_twice(self):
        self.b.vine_report=Mock()
        old=self.b.last_frame
        changed=old.copy()
        changed[629:664,595:684]=240
        self.b.raw=Mock(side_effect=[changed]*4+[old,changed,old,old])
        self.b.click((1278,1294))
        self.b.stop.wait.assert_any_call(0.6)
        self.assertEqual(self.b.raw.call_count,8)
        self.assertEqual(self.sent,[(1278,1294)])
        self.assertEqual(self.b.vine_report.call_count,2)

    def test_never_adopt_a_changed_target_or_resend(self):
        def refresh():
            self.b.last_frame=changed
            return changed
        changed=self.b.last_frame.copy()
        changed[629:664,595:684]=240
        self.b.raw=Mock(side_effect=refresh)
        with self.assertRaisesRegex(core.AbortRequested,'点击位置画面变化'):
            self.b.click((1278,1294))
        self.assertEqual((self.b.raw.call_count,self.sent),(4,[]))

    def test_payment_mismatch_is_not_retried(self):
        self.b.last_frame=screen('success','chest','claim','skip')
        self.b.raw=Mock(return_value=self.b.last_frame)
        self.b.payment_check=Mock(return_value=False)
        with self.assertRaisesRegex(core.AbortRequested,'领奖账单'):
            self.b.click((1616,1318))
        self.assertEqual((self.b.raw.call_count,self.sent),(1,[]))

    def test_page_change_and_f8_prevent_input(self):
        self.b.raw=Mock(return_value=screen('begin','foe'))
        with self.assertRaisesRegex(core.AbortRequested,'页面变化'):
            self.b.click((1278,1294))
        self.assertEqual((self.b.raw.call_count,self.sent),(1,[]))
        self.b.raw=Mock(return_value=screen())
        self.b.stop.wait.return_value=True
        with self.assertRaisesRegex(core.AbortRequested,'事务已停止'):
            self.b.click((1278,1294))
        self.assertEqual((self.b.raw.call_count,self.sent),(1,[]))

    def test_retry_during_mouse_wait_suppresses_late_click(self):
        self.b.last_frame=screen('table','wax','hand8','play')
        after=self.b.last_frame.copy()
        self.b.raw=Mock(return_value=after)
        self.b.card_retry=Mock(return_value=True)
        self.b.click((1508,1176))
        self.b.card_retry.assert_called_once_with(after)
        self.assertEqual(self.sent,[])

    @staticmethod
    def selected_table():
        a=screen('table','wax','hand8','play','discard')
        for x,y,w,h in ((827,455,11,13),(471,455,11,13),(1094,49,61,16),(590,65,103,18)):
            a[y:y+h,x:x+w]=np.where(np.indices((h,w))[1]%3,32,170)[:,:,None]
        for j in (2,3,4):raise_card(a,j)
        return a

    def test_delayed_table_submit_ignores_only_background_brightness(self):
        self.b.last_frame=before=self.selected_table()
        after=before.copy()
        after[444:480,772:862]=np.clip(before[444:480,772:862].astype(int)+28,0,255)
        region=np.s_[444:480,772:862]
        self.assertGreater(np.abs(gray(before)[region].astype(int)-gray(after)[region]).mean(),14)
        self.b.raw=Mock(return_value=after)
        with patch('vine.read_hand',return_value=tuple('ABCDEFGH')):
            self.b.click((1634,924))
        self.assertEqual(self.sent,[(1634,924)])
        self.assertEqual(self.b.raw.call_count,1)

    def test_submit_requires_the_selected_hand_button_count_round_and_preview(self):
        a=self.selected_table()
        cards=tuple('ABCDEFGH')
        for pixel,x in (((1634,924),817),((922,924),461)):
            with patch('vine.read_hand',return_value=cards):
                self.assertEqual(delayed_click_check(a,a,pixel),('',False))
                for region,reason in ((np.s_[450:471,x-25:x+5],'按钮'),
                                      (np.s_[455:468,x+10:x+21],'次数'),
                                      (np.s_[49:65,1094:1155],'回合'),
                                      (np.s_[65:83,590:693],'牌型预览'),
                                      (np.s_[496:521,351:944],'选牌状态')):
                    after=a.copy()
                    after[region]=0
                    self.assertIn(reason,delayed_click_check(a,after,pixel)[0])
                self.assertIn('没有选中',delayed_click_check(after,after,pixel)[0])
                self.assertIn('页面变化',delayed_click_check(a,screen('shop','next'),pixel)[0])
            with patch('vine.read_hand',side_effect=[cards,cards[::-1]]):
                self.assertEqual(delayed_click_check(a,a,pixel),('手牌变化',False))

    def test_failed_recheck_does_not_click_or_retry_submission(self):
        self.b.last_frame=before=self.selected_table()
        after=before.copy()
        after[455:468,827:838]=0
        self.b.raw=Mock(return_value=after)
        with patch('vine.read_hand',return_value=tuple('ABCDEFGH')):
            with self.assertRaisesRegex(core.AbortRequested,'出牌次数'):
                self.b.click((1634,924))
        self.assertEqual((self.b.raw.call_count,self.sent),(4,[]))

    def test_hover_requires_the_same_hand_and_selection(self):
        old=screen('table','wax','hand8','empty')
        after=old.copy()
        after[570:606,355:429]=230
        pixel=((positions()[0]+36)*2,1176)
        cards=tuple('ABCDEFGH')
        with patch('vine.read_hand',return_value=cards):
            self.assertEqual(delayed_click_check(old,after,pixel),('',False))
        with patch('vine.read_hand',side_effect=[cards,()]):
            self.assertEqual(delayed_click_check(old,after,pixel),('未重新读齐八张手牌',True))
        with patch('vine.read_hand',side_effect=[cards,cards[::-1]]):
            self.assertEqual(delayed_click_check(old,after,pixel),('手牌变化',False))
        raise_card(after,0)
        self.assertEqual(delayed_click_check(old,after,pixel),('选牌状态变化',False))


class Takeover(TestCase):
    def setUp(self):
        self.loss=screen('loss','loss_info','loss_continue')
        self.lost_options=screen('loss','loss_again','loss_reward','chest')
        self.paid=screen('success','received','retry','leave')
        self.claim=screen('success','chest','claim','skip')

    def test_next_highlight_is_not_an_offer_change(self):
        before=gray(screen('shop','next'))
        before[34:51,242:252]=220
        before[195:310,306:370]=216
        after=before.copy()
        region=np.s_[628:664,757:847]
        after[region]=np.clip(before[region].astype(int)-18,0,255)
        self.assertGreater(np.abs(before[region].astype(int)-after[region]).mean(),14)
        self.assertTrue(same_shop_next(before,after))
        for y,b,x,r in [(34,51,242,252),(195,310,306,370),(635,655,771,840)]:
            changed=after.copy()
            changed[y:b,x:r]=0
            self.assertFalse(same_shop_next(before,changed))
        self.assertFalse(same_shop_next(before,gray(self.claim)))

    def test_continuation_tolerates_only_the_same_prompt(self):
        before=gray(screen('desk','blanks'))
        win=gray(screen('desk','blanks','round','prize'))
        self.assertTrue(same_round_prompt(before,win))
        self.assertFalse(same_round_prompt(win,before))
        self.assertFalse(same_round_prompt(before,gray(screen('round','prize'))))
        for after in (self.claim,self.loss,screen('shop','next')):
            self.assertFalse(same_round_prompt(before,gray(after)))

    def test_scaled_round_start_needs_all_three_labels(self):
        def scaled(*keys):
            g=canvas()
            for key in keys:
                x,y=BANK['xy_'+key]
                paste(g,BANK[key],x+7,y+6)
            return g
        keys=('begin','foe','blanks')
        g=scaled(*keys)
        self.assertEqual(stage(g),'begin')
        for lost in keys:
            self.assertNotEqual(stage(scaled(*(k for k in keys if k!=lost))),'begin')
        self.assertTrue(same_round_prompt(gray(screen('desk','blanks')),g))
        for x in (466,813):
            g[634:659,x-80:x+80]=0
            g[640:650,x:x+10]=230
        self.assertNotEqual(stage(g),'begin')

    def test_round_start_retries_only_a_persistent_blank_prompt(self):
        a=screen('begin','foe','blanks')
        b=Run(a,a,self.loss,retry_loss=False)
        b.run()
        self.assertEqual(b.clicks,[(640,646)]*2)
        self.assertEqual((b.started,b.spent),(1,0))
        for end in (self.claim,self.loss,screen('shop','next'),self.final_choice(),screen()):
            b=Run(a,end)
            b.continue_round('begin',a)
            self.assertEqual(b.clicks,[(640,646)])
            self.assertFalse(b.continue_round('begin',a))
            self.assertEqual(len(b.clicks),1)

    def test_takeover_recovers_owned_crowns_in_screen_order(self):
        g=canvas()
        names=('heir','run_mult','pair_mult','two_pair_mult')
        for j,k in enumerate(names):paste(g,BANK[k],208,109+42*j)
        self.assertEqual(informants(g),names)

    def test_selected_requires_a_raised_rank_not_just_brightness(self):
        g=canvas()
        x=positions()[2]
        g[496:521,x:x+59]=241
        self.assertEqual(lifted(g),())
        t=RAISED_RANKS[2%len(RAISED_RANKS)][1][1]
        g[482:482+t.shape[0],x-28:x-28+t.shape[1]]=t
        self.assertEqual(lifted(g),(2,))

    def test_reject_ambiguous_reset(self):
        a=screen('table','wax','hand8','play')
        raise_card(a,3)
        b=Run(a)
        with self.assertRaises(core.BotError):b.run()
        self.assertEqual(b.clicks,[])

    def test_advance_can_join_every_round_interrupt(self):
        for start,point in [
            (screen('desk','blanks'),(640,646)),
            (screen('round','prize'),(640,646)),
            (screen('begin','foe'),(640,646)),
            (screen('board','rules'),(639,647)),
            (screen('shop','next'),(802,646))
        ]:
            with self.subTest(stage=stage(gray(start))):
                b=Run(start,self.loss,advance=True,auto_enter=False,shop=False)
                b.run()
                self.assertEqual((b.started,b.spent,b.clicks),(1,0,[point]))

    def test_receipt_does_not_count_or_claim(self):
        for receipt in (self.paid,screen('success','retry','leave')):
            b=Run(receipt,screen('begin','foe'),self.loss)
            b.run()
            self.assertEqual((b.started,b.done,b.spent,b.clicks),(1,0,0,[(810,659),(640,646)]))

    def test_previous_loss_receipt_respects_retry(self):
        receipt=screen('loss','received','retry','leave')
        self.assertEqual(stage(gray(receipt)),'loss_receipt')
        b=Run(receipt,retry_loss=False)
        b.run()
        self.assertEqual((b.started,b.clicks),(0,[]))
        b=Run(receipt,screen('begin','foe'),self.loss,advance=True)
        b.run()
        self.assertEqual((b.started,b.spent,b.clicks),(1,0,[(810,660),(640,646)]))

    def test_receipt_checks_balance_before_budget_restart(self):
        for money in (None,4):
            b=Run(self.paid,claim=True,budget=5)
            with patch('vine.balance',return_value=money):
                if money is None:
                    with self.assertRaises(core.BotError):b.run()
                else:self.assertIn('不足',b.run())
            self.assertEqual((b.started,b.spent,b.clicks),(0,0,[]))

    def final_choice(self):
        a=screen('round','prize')
        for x in (466,813):a[640:652,x-10:x+10]=230
        return a

    finish_words=[('回合12/12',298,385),('结算',466,646),('红藤尽头',813,646)]

    def test_final_choice_settles_once_then_retries_only_remaining_rounds(self):
        stats=screen('success','win_info','loss_continue')
        a=self.final_choice()
        self.assertEqual(stage(gray(a)),'final_choice')
        b=Run(a,stats,self.claim,self.paid,screen('begin','foe'),self.loss,rounds=2)
        b.v.words.return_value=self.finish_words
        b.run()
        self.assertEqual((b.started,b.done,b.spent),(2,1,0))
        self.assertEqual(b.clicks,[(466,646),(640,666),(468,659),(810,659),(640,646)])
        self.assertTrue(delayed_click_check(a,a,(1626,1292))[0])
        self.assertTrue(delayed_click_check(a,self.claim,(932,1292))[0])

    def test_final_choice_obeys_claim_budget(self):
        b=Run(self.final_choice(),self.claim,self.paid,self.loss,rounds=4,claim=True,budget=5)
        b.v.words.return_value=self.finish_words+[('5000',0,0)]
        with patch('vine.bill',return_value=(1,6,5)),patch('vine.balance',return_value=0):
            b.run()
        self.assertEqual((b.started,b.done,b.spent),(1,1,5))
        # The last affordable share stops on the verified receipt.
        self.assertEqual(b.clicks,[(466,646),(808,659)])

    def choice_page(self,active=4,cleared=4,locked_from=6):
        from vine_route import level_y
        a=screen('game_title','difficulty','start','hero_label')
        for i in range(8):
            if i<cleared:paste(a,BANK['done_mark'][:,:,None],57,level_y(i)-11)
            elif i>=locked_from:paste(a,BANK['level_lock'][:,:,None],57,level_y(i)-11)
        paste(a,BANK['edge'][:,:,None],30,level_y(active)+4)
        return a

    def reward_page(self):
        """The three-button 竞秘成功 page with shifted buttons."""
        a=screen('success','chest')
        for key,(x,y) in {
            'claim':(825,642),'skip':(371,645),'leave':(413,645),'retry':(605,646),
            'fee':(820,614),'more':(735,333),'less':(512,333),
        }.items():
            paste(a,BANK[key][:,:,None],x,y)
        return a

    def test_new_reward_page_is_recognized_and_skipped_at_shifted_button(self):
        a=self.reward_page()
        self.assertEqual(stage(gray(a)),'claim')
        b=Run(a,screen())
        b.settlement()
        self.assertEqual(len(b.clicks),1)
        x,y=b.clicks[0]
        self.assertTrue(370<=x<=415 and 645<=y<=675)
        self.assertIn('已选择跳过体力奖励',b.log[-1])

    def test_two_button_eight_shares_use_ticket_location_and_require_matching_cost(self):
        import affairs
        from vine import bill
        a=self.claim.copy()
        paste(a,BANK['fee'][:,:,None],744,614)
        paste(a,affairs.T['ticket'][:,:,None],812,615)
        values={585:'8/8',1150:'247/300',590:'40000',828:'40'}
        v=Mock()
        v.words.side_effect=lambda img,x,y,*args:[(values[x],x,y)] if x in values else []
        self.assertEqual(bill(v,a),(8,8,247))
        values[1150]='347/350'
        self.assertEqual(bill(v,a),(8,8,347))
        values[828]='45'
        self.assertIsNone(bill(v,a))
        values[828]='40'
        values[590]='45000'
        self.assertIsNone(bill(v,a))

    def test_new_reward_page_reads_15_shares_75_cost_and_196_free_time(self):
        from vine import bill
        from unittest.mock import Mock
        a=self.reward_page()
        reader=Mock()
        def words(img,x,y,r,b,*args,**kw):
            rows={
                (585,388):[('15/15',639,401)],
                (1150,26):[('196/300',1194,41)],
                (590,481):[('75000',642,491)],
                (865,608):[('75',895,625)],
            }
            return rows.get((x,y),[])
        reader.words.side_effect=words
        self.assertEqual(bill(reader,a),(15,15,196))

    def test_twenty_share_offer_checks_exact_cost_coins_balance_and_limit(self):
        from vine import bill
        a=self.reward_page()
        for shares,coins,cost,money,want in [
                ('11/20','55000','55','59/300',(11,20,59)),
                ('20/20','100000','100','345/350',(20,20,345)),
                ('11/20','55000','50','59/300',None),
                ('11/20','50000','55','59/300',None),
                ('11/20','55000','55','351/350',(11,20,351)),
                ('21/20','105000','105','351/350',None),
                ('11/200','55000','55','59/300',None)]:
            with self.subTest(shares=shares,coins=coins,cost=cost,money=money):
                v=Mock()
                values={585:shares,590:coins,865:cost,1128:money+'+',1150:money}
                v.words.side_effect=lambda img,x,y,*args:[(values[x],x,y)] if x in values else []
                self.assertEqual(bill(v,a),want)

    def test_twenty_share_offer_does_not_raise_authorized_amount(self):
        page=self.reward_page()
        for budget,target in ((0,15),(40,8)):
            with self.subTest(budget=budget):
                b=Run(*([page]*(21-target)),self.paid,claim=True,budget=budget)
                def words(img,x,y,*args,**kwargs):
                    paid=img is self.paid
                    n=target if paid else 20-len(b.clicks)
                    money=f'{345-5*n if paid else 345}/350'
                    value={585:f'{n}/20',590:str(n*5000),865:str(n*5),
                           1128:money+'+',1150:money,340:str(n*5000)}.get(x)
                    return [(value,x,y)] if value else []
                b.v.words.side_effect=words
                self.assertEqual(b.settlement(),345-target*5)
                self.assertEqual(b.spent,target*5)
                self.assertEqual(b.clicks[:-1],[(530,350)]*(20-target))
                self.assertGreater(b.clicks[-1][0],840)

    def test_reward_adjusts_all_the_way_between_one_and_fifteen(self):
        page=self.reward_page()
        for start,target,options in ((1,15,dict(budget=75)),(15,1,dict(budget=5)),
                                     (1,15,dict(shares=15)),(15,8,dict(budget=40))):
            with self.subTest(start=start,target=target,options=options):
                steps=abs(target-start)
                step=1 if target>start else -1
                b=Run(*([page]*(steps+1)),self.paid,claim=True,**options)
                def words(img,x,y,*args,**kwargs):
                    n=target if img is self.paid else start+step*len(b.clicks)
                    value={(585,388):f'{n}/15',(590,481):str(n*5000),(865,608):str(n*5),
                           (1150,26):f'{196-5*n if img is self.paid else 196}/300',
                           (340,382):str(n*5000)}.get((x,y))
                    return [(value,x,y)] if value else []
                b.v.words.side_effect=words
                self.assertEqual(b.settlement(),196-target*5)
                self.assertEqual(b.spent,target*5)
                self.assertEqual(b.clicks[:-1],[(753 if step>0 else 530,350)]*steps)
                self.assertGreater(b.clicks[-1][0],840)
        with self.assertRaises(ValueError):VinePlan(claim=True,shares=16)

    def test_reward_adjustment_stops_if_last_step_skips_or_balance_changes(self):
        page=self.reward_page()
        for changed in ((13,15,196),(15,15,195),(15,16,196)):
            b=Run(*([page]*15),claim=True,budget=75)
            def read(v,img):
                return changed if len(b.clicks)==14 else (1+len(b.clicks),15,196)
            with patch('vine.bill',side_effect=read),self.assertRaisesRegex(core.BotError,'未按预期变化'):
                b.settlement()
            self.assertEqual(b.clicks,[(753,350)]*14)
            self.assertEqual(b.spent,0)

    def test_new_reward_skip_then_enters_default_level(self):
        b=Run(self.reward_page(),self.choice_page(active=5,cleared=5),
              screen('begin','foe'),self.loss,rounds=2)
        b.run()
        self.assertEqual((b.started,b.done,b.spent),(2,1,0))
        self.assertEqual(b.clicks[0],(392,660))
        self.assertEqual(b.clicks[1:],[(1118,660),(640,646)])

    def test_final_choice_direct_return_respects_last_start_and_balance(self):
        a=self.choice_page()
        for options,message in [({},'已达到开局次数'),(dict(rounds=0,claim=True),'不足 5 点')]:
            b=Run(self.final_choice(),a,advance=True,**options)
            b.v.words.return_value=self.finish_words
            with patch('vine.balance',return_value=4):
                self.assertIn(message,b.run())
            self.assertEqual((b.started,b.done,b.spent,b.clicks),(1,1,0,[(466,646)]))

    def test_final_choice_direct_return_repeats_or_advances_after_unlock(self):
        selected=self.choice_page(cleared=5)
        for advance in (False,True):
            next_page=[self.choice_page(active=5,cleared=5)] if advance else []
            b=Run(self.final_choice(),selected,*next_page,screen('begin','foe'),self.loss,
                  advance=advance,rounds=2)
            b.current_level=(1,4)
            b.difficulty=4
            b.v.words.return_value=self.finish_words
            b.run()
            self.assertEqual((b.started,b.done,b.spent),(2,1,0))
            self.assertEqual(b.clicks,[(466,646)]+([(106,488)] if advance else [])+
                             [(1118,660),(640,646)])

    def test_final_choice_never_starts_a_locked_or_unverified_next_level(self):
        for count in (4,5):
            b=Run(self.final_choice(),self.choice_page(cleared=count,locked_from=5),
                  advance=True,rounds=2)
            b.current_level=(1,4)
            b.v.words.return_value=self.finish_words
            with self.assertRaisesRegex(core.BotError,'下一关已解锁'):b.run()
            self.assertEqual(b.clicks,[(466,646)])

    def test_final_choice_skip_then_leave_for_next_level(self):
        b=Run(self.final_choice(),self.claim,self.paid,self.choice_page(),
              screen('begin','foe'),self.loss,advance=True,rounds=2)
        b.v.words.return_value=self.finish_words
        b.run()
        self.assertEqual((b.started,b.done,b.spent),(2,1,0))
        self.assertEqual(b.clicks,[(466,646),(468,659),(467,659),(1118,660),(640,646)])

    def test_final_choice_requires_last_round_and_both_unique_labels(self):
        n,left,right=self.finish_words
        for labels in ([n,left],[n,right],[n,left,left,right],[left,right],
                       [('回合11/12',298,385),left,right],[n,('结算',810,646),right],
                       [n,left,('领取奖励',813,646)]):
            b=Run(self.final_choice())
            b.v.words.return_value=labels
            with self.assertRaisesRegex(core.BotError,'未核实末回合'):b.run()
            self.assertEqual(b.clicks,[])
        b=Run(self.final_choice(),advice=True)
        b.v.words.return_value=self.finish_words
        b.run()
        self.assertFalse(b.clicks or b.started)

    def test_slow_final_choice_never_clicks_settle_twice(self):
        for duration in (21,60):
            a=self.final_choice()
            b=TimedRun(a,a,self.paid,self.loss)
            b.v.words.return_value=self.finish_words
            now=0
            def pause(t):
                nonlocal now
                now+=max(t,.5)
                if now>=duration and b.frames[0] is a and b.clicks:b.frames[0]=self.claim
            b.pause=pause
            with patch('vine.time') as clock:
                clock.monotonic.side_effect=lambda:now
                if duration==21:
                    b.run()
                    self.assertEqual(b.clicks,[(466,646),(468,659),(467,659)])
                    self.assertFalse(any('0.6' in note for note in b.log))
                else:
                    with self.assertRaisesRegex(core.BotError,'不重复点击'):b.run()
                    self.assertEqual(b.clicks,[(466,646)])
                    self.assertEqual(b.spent,0)

    def test_victory_stats_then_skip_once(self):
        stats=screen('success','win_info','loss_continue')
        self.assertEqual(stage(gray(stats)),'victory')
        b=Run(stats,self.claim,self.paid,self.loss,advance=True)
        b.run()
        self.assertEqual((b.started,b.done,b.spent),(1,1,0))
        self.assertEqual(b.clicks,[(640,666),(468,659),(467,659)])
        for key in ('claim','chest','skip','retry','leave'):
            self.assertNotEqual(stage(gray(screen('success','win_info','loss_continue',key))),'victory')
        self.assertFalse(stage(gray(screen('success','loss_continue'))))

    def test_unpaid_claim_uses_only_skip(self):
        b=Run(self.claim,self.paid,self.loss,advance=True)
        b.run()
        self.assertEqual((b.started,b.done,b.spent,b.clicks),(1,1,0,[(468,659),(467,659)]))

    def test_no_reentry_into_settlement_after_retry(self):
        b=Run(self.paid,self.claim)
        with self.assertRaises(core.BotError):b.run()
        self.assertEqual((b.spent,b.clicks),(0,[(810,659)]))

    def test_initial_skip_requires_background_and_unambiguous_prompt(self):
        words=[('是否放弃本局奖励',640,340),('确认',780,490)]
        dim=self.claim//2
        b=Run(dim,self.paid,self.loss)
        b.v.words.return_value=words
        b.run()
        self.assertEqual((b.spent,b.clicks),(0,[(780,490),(467,659)]))
        for a,txt,paid in [(screen(),words,False),(dim,words,True),
                           (dim,[('是否消耗体力放弃奖励',600,300),words[1]],False)]:
            b=Run(a,claim=paid,budget=5 if paid else 0)
            b.v.words.return_value=txt
            with self.assertRaises(core.BotError):b.run()
            self.assertEqual(b.clicks,[])

    def test_generic_reward_does_not_authorize_dismissal(self):
        for keys in [('roam_got','roam_close'),('item_label','item_back'),
                     ('roam_back','roam_label'),('roam_title','roam_back')]:
            b=Run(screen(*keys))
            with self.assertRaises(core.BotError):b.run()
            self.assertFalse(b.clicks)

    def test_advice_never_dismisses_overlays(self):
        for a in (screen('stamp_back','rose_text','hand8'),screen('board','rules'),
                  screen('table','hand8','rules_icon','sell'),self.loss,self.paid,self.claim):
            b=Run(a,advice=True)
            self.assertIn('请',b.run())
            self.assertEqual((b.started,b.spent,b.clicks),(0,0,[]))

    def test_advance_from_settled_uses_selection_instead_of_retry(self):
        first=screen('hero','role_heading','role_next','challenge','role_2','role_3','role_4')
        b=Run(self.paid,first,advance=True)
        with patch('vine.start_next',return_value=False) as advance:
            self.assertIn('没有后续',b.run())
        self.assertEqual(advance.call_args.args[1],'hero')
        self.assertEqual((b.started,b.clicks),(0,[(467,659)]))

    def test_round_limits_and_paid_modes(self):
        for rounds in (1,32,33,98,99):
            self.assertEqual(VinePlan(rounds=rounds).max_starts,rounds)
        for rounds in (-1,100,False,0.0):
            with self.assertRaises(ValueError):VinePlan(rounds=rounds)
        self.assertEqual(VinePlan(rounds=0).max_starts,99)
        self.assertEqual(VinePlan(rounds=1,claim=True,budget=20).max_starts,4)
        self.assertIsNone(VinePlan(rounds=0,claim=True,budget=5).max_starts)
        self.assertTrue(VinePlan(claim=True).until_empty)
        for args in (dict(rounds=0,budget=5),dict(rounds=0,claim=True,shares=1),
                     dict(rounds=0,claim=True,advice=True)):
            with self.assertRaises(ValueError):VinePlan(**args)

    def test_zero_free_counts_all_99_starts_and_respects_retry(self):
        b=Run(self.lost_options,*([screen('begin','foe'),self.lost_options]*98),rounds=0,advance=True)
        self.assertIn('99/99',b.run())
        self.assertEqual((b.started,b.done,b.spent),(99,0,0))
        self.assertEqual(b.clicks,[(649,660),(640,646)]*98)
        b=Run(self.loss,rounds=0,retry_loss=False)
        self.assertIn('1/99',b.run())
        self.assertFalse(b.clicks)

    def test_zero_paid_pauses_on_low_balance_without_clicking(self):
        for page in (screen('game_title','difficulty','start'),self.paid,
                     screen('loss','received','retry','leave'),self.claim,self.lost_options):
            with self.subTest(page=stage(gray(page))):
                b=Run(page,claim=True,rounds=0)
                with patch('vine.balance',return_value=4),patch('vine.bill',return_value=None):
                    self.assertIn('不足 5 点，已停止',b.run())
                self.assertEqual((b.spent,b.clicks),(0,[]))
                b=Run(page,claim=True,rounds=0)
                with patch('vine.balance',return_value=None),patch('vine.bill',return_value=None):
                    with self.assertRaises(core.BotError):b.run()
                self.assertFalse(b.clicks)

    def test_zero_paid_spends_across_win_and_loss_then_pauses(self):
        lost_paid=screen('loss','received','retry','leave')
        table=screen('table','wax','hand8','play')
        b=Run(self.claim,self.paid,table,self.lost_options,lost_paid,rounds=0,claim=True,budget=5)
        def play(img):
            b.round+=1
            b.click(1,1)
        def charge(v,img,failed=False):
            return (1,6,7) if failed else (2,2,17)
        b.v.words.return_value=[('10000',0,0),('5000',0,0)]
        with patch('vine.bill',side_effect=charge),patch.object(b,'play',play), \
             patch('vine.balance',side_effect=lambda v,a:7 if a is self.paid else 2), \
             patch('vine.read_hand',return_value=tuple('ABCDEFGH')):
            result=b.run()
        self.assertIn('剩余 2 点，不足 5 点，已停止',result)
        self.assertIn('消耗 15 点',result)
        self.assertEqual((b.started,b.done,b.spent),(2,1,15))
        self.assertEqual(b.clicks,[(808,659),(810,659),(1,1),(872,659)])

    def test_low_balance_adjusts_eight_to_two_and_stops_after_receipt(self):
        from task_plan import success
        page=self.reward_page()
        for budget in (0,300):
            b=Run(*([page]*7),self.paid,claim=True,rounds=7,budget=budget)
            b.v.words.return_value=[('10000',0,0)]
            with patch('vine.bill',side_effect=lambda *_:(8-len(b.clicks),8,12)),patch('vine.balance',return_value=2):
                result=b.run()
            self.assertEqual(b.clicks[:-1],[(530,350)]*6)
            self.assertEqual((b.started,b.spent),(1,10))
            self.assertTrue(success('vine',result))

    def test_zero_paid_last_share_stays_at_receipt(self):
        b=Run(self.claim,self.paid,rounds=0,claim=True,advance=True)
        b.v.words.return_value=[('5000',0,0)]
        with patch('vine.bill',return_value=(1,6,5)),patch('vine.balance',return_value=0):
            self.assertIn('剩余 0 点，不足 5 点，已停止',b.run())
        self.assertEqual((b.started,b.spent,b.clicks),(1,5,[(808,659)]))

    def test_paid_positive_rounds_keep_budget(self):
        b=Run(self.claim,self.paid,self.loss,rounds=99,claim=True,budget=5)
        b.v.words.return_value=[('5000',0,0)]
        with patch('vine.bill',return_value=(1,6,30)),patch('vine.balance',return_value=25):
            self.assertIn('已用完体力预算',b.run())
        self.assertEqual((b.started,b.spent,b.clicks),(1,5,[(808,659),(467,659)]))

    def test_failed_round_uses_one_attempt(self):
        b=Run(self.lost_options,screen('begin','foe'),self.loss,rounds=2,advance=True)
        b.run()
        self.assertEqual((b.started,b.spent,b.clicks),(2,0,[(649,660),(640,646)]))

    def test_finishing_animation_yields_to_result_without_input(self):
        a=screen('table','wax','hand8','empty')
        b=Run(self.loss)
        with patch('vine.read_hand',return_value=tuple('ABCDEFGH')),patch('vine.counters',return_value=None):
            b.play(a)
        self.assertEqual(b.clicks,[])

    def test_changed_selection_cannot_submit(self):
        a=screen('table','wax','hand8','play')
        x=positions()[2]
        raise_card(a,2)
        b=Run(a,a)
        with patch('vine.read_hand',return_value=tuple('ABCDEFGH')):
            with self.assertRaises(core.BotError):b.run()
        self.assertEqual(b.clicks,[(x+36,557)])


class TableRecognitionTests(TestCase):
    def test_suit_sorted_table_is_recognized_without_wax_template(self):
        # In suit sort the 点数 label becomes 花色; at lower quality the
        # translucent 火漆印章 template can also drop below its threshold.
        self.assertEqual(stage(gray(screen('table_suit','hand8','empty'))),'table')

    def test_old_rank_sorted_table_still_recognized(self):
        self.assertEqual(stage(gray(screen('table','wax','hand8','empty'))),'table')

    def test_rank_sorted_table_is_recognized_without_wax_template(self):
        # The translucent 火漆印章 backing can miss at another quality.
        self.assertEqual(stage(gray(screen('table','hand8','empty'))),'table')

    def test_sort_labels_are_required_for_table_recognition(self):
        self.assertNotEqual(stage(gray(screen('hand8','empty'))),'table')
