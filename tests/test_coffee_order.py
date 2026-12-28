"""Offline order confirmation and guarded retries. Never use game input."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock,call,patch

import cv2
import numpy as np

from affairs import CafeAnalyzer,CafeBot,core
from coffee import Bridge,CONFIG
from screen import CaptureUnavailable,StaleFrame
from viewport import Viewport,client_point


class CoffeeTallPanel(TestCase):
    def setUp(self):
        from tests.test_coffee_entry import scene
        cfg=core.load_config(CONFIG)
        self.step=cfg.steps[1]
        self.an=CafeAnalyzer(cfg)
        self.rects=[self.an.marker_rect(c) for c in self.step.candidates]
        image=np.full((800,1280,3),35,np.uint8)
        image[:720]=cv2.cvtColor(scene('base','syrup'),cv2.COLOR_GRAY2BGR)
        image[:65]=35
        # The usual HUD conversion samples this white label as a lit 雪顶 ring.
        image[525:542,955:1044]=215
        self.image=image
        self.light(4)
        with patch('coffee.Capture'),patch('coffee.win32process.GetWindowThreadProcessId',return_value=(1,2)):
            b=self.bridge=Bridge(1,cfg,Mock(),True,Mock())
        b.cam.grab.return_value=image
        b.check=Mock(return_value=True)
        b._input=Mock()
        b.coffee_click=True
        b.next_preview=float('inf')

    def test_tall_score_preserves_center_labels_and_rechecks_footer(self):
        from affairs import T,gray720,service_screen
        for height in (800,803,900):
            for title,expected in (('complete','score'),('failed','failed_score')):
                with self.subTest(height=height,title=title):
                    img=np.full((height,1280,3),35,np.uint8)
                    self.bridge.dims=None
                    self.bridge.cam.grab.return_value=img
                    extra=height-720
                    for key,dy in ((title,0),('score_label',extra//2),('score_orders',extra//2),
                                   ('score_continue',extra)):
                        x,y=T['xy_'+key]
                        y=int(y)+dy
                        h,w=T[key].shape
                        img[y:y+h,x:x+w]=T[key][:,:,None]
                    self.assertEqual(service_screen(gray720(self.bridge.grab())),expected)
                    self.assertFalse(self.bridge.coffee_panel)
                    img[y:y+h,x:x+w]=35
                    self.assertNotIn(service_screen(gray720(self.bridge.grab())),('score','failed_score'))

    def test_tall_reward_restores_centre_without_moving_payment(self):
        from affairs import T,gray720,service_screen,visible
        for w,h in ((1280,800),(1500,937),(1920,1200),(2560,1600)):
            with self.subTest(size=(w,h)):
                base=round(w*9/16)
                extra=h-base
                a=np.full((h,w,3),32,dtype=np.uint8)
                for key,delta in [('chest',extra//2),('complete',0),('claim',extra),('fee',extra)]:
                    t=T[key]
                    tx,ty=T['xy_'+key]
                    x,y=round(tx*w/1280),round(ty*base/720)+delta
                    glyph=cv2.resize(t,(round(t.shape[1]*w/1280),round(t.shape[0]*base/720)))
                    a[y:y+glyph.shape[0],x:x+glyph.shape[1]]=glyph[:,:,None]
                a[round(483*base/720)+extra//2:round(503*base/720)+extra//2,
                  round(610*w/1280):round(650*w/1280)]=200
                self.bridge.cam.grab.return_value=a
                self.bridge.dims=None
                g=gray720(self.bridge.grab())
                self.assertEqual(service_screen(g),'claim')
                self.assertTrue(visible(g,'fee',.76,(803,607,885,640)))
                self.assertGreater(g[493,630],180)
                self.assertEqual(self.bridge.dims.point(1728,1320),(int(864*w/1280+.5),int(660*base/720+.5)+extra))
                self.bridge._input.assert_not_called()
                a[round(276*base/720)+extra//2:round(397*base/720)+extra//2]=32
                self.assertNotEqual(service_screen(gray720(self.bridge.grab())),'claim')

    def test_wait_and_recheck_bill_use_same_pixels_as_final_click(self):
        from affairs import Affairs,Bill,Plan,LeisureLedgerError
        from tests.test_coffee_takeover import reward
        b=self.bridge
        native=cv2.cvtColor(reward(),cv2.COLOR_GRAY2BGR)
        # A one-pixel stroke on the HUD must survive every prepayment check.
        native[32:48,1183]=249
        b.cam.grab.return_value=native
        task=Affairs(b,Mock(),Mock(),Plan('daily',1,20),Mock(),capture_hud=b.raw)
        task.check_account=Mock()
        task.pause=Mock()
        expected=Bill(81,1,1,20,20000,False)
        with patch('affairs.bill',return_value=expected) as read, \
             patch.object(b,'grab',side_effect=AssertionError('bill resampled as recipe')):
            state,frame=task.wait({'claim'},2,'missing bill',allow_session=True)
            self.assertEqual(state,'claim')
            np.testing.assert_array_equal(frame,native)
            self.assertEqual(task.read_bill(),expected)
            self.assertTrue(task.same_bill(expected))
            self.assertEqual(read.call_count,3)
            for operation in read.call_args_list:
                np.testing.assert_array_equal(operation.args[1],native)
            read.return_value=replace(expected,balance=8)
            with self.assertRaises(LeisureLedgerError):task.same_bill(expected)
        self.assertEqual(b.cam.grab.call_count,6)
        b._input.assert_not_called()

    def test_order_analysis_keeps_recipe_scale_without_a_second_capture(self):
        from affairs import Affairs,Plan
        b=self.bridge
        b.cam.grab.return_value=np.zeros((720,1280,3),np.uint8)
        bot=Mock()
        bot.analyzer.analyze.return_value.step='step1'
        task=Affairs(b,bot,Mock(),Plan('daily',1,0),Mock(),capture_hud=b.raw)
        task.pause=Mock()
        self.assertEqual(task.wait({'playing'},2,'no recipe',allow_session=True)[0],'playing')
        self.assertEqual(b.cam.grab.call_count,2)
        for obs in bot.analyzer.analyze.call_args_list:
            self.assertEqual(obs.args[0].shape[:2],tuple(reversed(b.config.baseline)))
        b._input.assert_not_called()

    def light(self,index):
        r=self.rects[index]
        centre=(round((r.x+r.w/2)*1280/2730),round((r.y+r.h/2)*720/1536))
        cv2.circle(self.image,centre,8,(210,235,254),3)

    def test_syrup_and_real_extra_selection_agree_in_full_and_fast_reads(self):
        b=self.bridge
        for expected in ({4},{4,6}):
            if 6 in expected:self.light(6)
            gray=cv2.cvtColor(b.grab(),cv2.COLOR_BGR2GRAY)
            states=self.an._marker_states(gray,self.step)
            self.assertEqual({i for i,on in enumerate(states) if on},expected)
            crops=b.grab_regions(self.rects)
            self.assertEqual(tuple(self.an.marker_lit(cv2.cvtColor(c,cv2.COLOR_BGR2GRAY))
                                   for c in crops),states)

    def test_click_mapping_and_reset_after_leaving_panel(self):
        b=self.bridge
        b.grab()
        self.assertTrue(b.coffee_panel)
        for index in (4,6):
            point=self.step.candidates[index].click
            b.click(point)
            x,y=client_point(b.dims,b._input.call_args.args[1])
            self.assertAlmostEqual(y,point[1]*720/1536,delta=1)
            self.assertAlmostEqual(x,point[0]*1280/2730,delta=1)
        self.image[247:272,959:1005]=0
        self.assertTrue(np.array_equal(b.raw(),b.dims.frame(self.image)))
        self.assertFalse(b.coffee_panel)

    def test_standard_and_letterboxed_layouts_keep_original_mapping(self):
        b=self.bridge
        standard=self.image[:720].copy()
        for image in (standard,cv2.copyMakeBorder(standard,40,40,0,0,cv2.BORDER_CONSTANT)):
            b.dims=None
            b.cam.grab.return_value=image
            self.assertTrue(np.array_equal(b.raw(),Viewport.detect(image).frame(image)))
            self.assertFalse(b.coffee_panel)


class CoffeeSelection(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg=core.load_config(CONFIG)

    def setUp(self):
        self.bot=bot=CafeBot.__new__(CafeBot)
        bot.config=self.cfg
        bot.retry_cursor=True
        bot.screen=bot.input=Mock()
        bot.screen.stop.wait.return_value=False
        bot.analyzer=Mock()
        bot._wait_for_target_markers=Mock(return_value=False)
        self.read=bot.analyzer.pending_selection
        self.bean=self.order(0,(0,))
        self.pair=self.order(0,(0,4))
        self.mix=self.order(1,(4,6))

    def order(self,n,indices):
        step=self.cfg.steps[n]
        targets=tuple(core.TargetMatch(i,index,step.candidates[index],60,1)
                      for i,index in enumerate(indices))
        return core.Observation(step,{},0,False,targets,(False,)*len(step.candidates))

    def at(self,order,index):
        return self.bot._card_click(order.target_matches[index].candidate)

    def confirm(self,order):
        clicked=tuple(m for m in order.target_matches if not order.marker_states[m.candidate_index])
        return self.bot._confirm_selection(order,clicked)

    def test_session_advances_only_after_missed_bean_is_confirmed(self):
        self.bot.analyzer.analyze.side_effect=[self.bean,core.Observation(None,{},99,True)]
        self.read.side_effect=[{0},{0},set(),set()]
        with patch.object(core,'esc_pressed',return_value=False):
            self.assertEqual(self.bot._run_session(),0)
        first,retry=self.bot.input.click.call_args_list
        self.assertEqual(first.args,(self.at(self.bean,0),))
        self.assertTrue(callable(first.kwargs['entry_check']))
        self.assertEqual(retry.args,first.args)
        self.assertIn('retry_check',retry.kwargs)
        self.bot.input.press.assert_called_once_with('space')

    def test_manual_marker_deadline_is_shorter_but_daily_uses_config(self):
        self.bot._wait_for_target_markers.side_effect=[False,True,True]
        self.read.side_effect=[{0},{0},set(),set()]
        self.assertTrue(self.confirm(self.bean))
        self.bot.retry_cursor=None
        self.assertTrue(self.confirm(self.bean))
        self.assertEqual([c.args[1] for c in self.bot._wait_for_target_markers.call_args_list],
                         [.35,.35,self.cfg.marker_settings.click_confirm_timeout_seconds])
        first,second,daily=self.bot._wait_for_target_markers.call_args_list
        self.assertEqual(first.kwargs,{'poll_interval_seconds':.05})
        self.assertEqual(second.kwargs,first.kwargs)
        self.assertFalse(daily.kwargs)
        self.bot.input.click.assert_called_once()

    def test_marker_polling_sleeps_only_while_unlit_and_within_deadline(self):
        bot=self.bot
        bot.screen.grab_regions.return_value=(np.zeros((48,48),np.uint8),)
        bot.analyzer.marker_lit.side_effect=[False,False,True]
        with patch.object(core,'esc_pressed',return_value=False),patch.object(core,'time') as clock:
            clock.monotonic.side_effect=[0.,0.,.05]
            self.assertTrue(core.CoffeeBot._wait_for_target_markers(
                bot,self.bean.target_matches,.08,poll_interval_seconds=.05))
        self.assertEqual(bot.screen.grab_regions.call_count,3)
        self.assertEqual(clock.sleep.call_args_list,[call(.05),call(.03)])

    def test_normal_and_late_success_never_retry(self):
        self.bot._wait_for_target_markers.return_value=True
        self.assertTrue(self.confirm(self.bean))
        self.read.assert_not_called()
        self.bot._wait_for_target_markers.return_value=False
        self.read.side_effect=[{0},set(),set()]
        self.assertTrue(self.confirm(self.bean))
        self.bot.input.click.assert_not_called()

    def test_only_missing_cup_is_retried(self):
        self.read.side_effect=[{4},{4},set(),set()]
        self.assertTrue(self.confirm(self.pair))
        self.bot.input.click.assert_called_once()
        self.assertEqual(self.bot.input.click.call_args.args,(self.at(self.pair,1),))

    def test_two_missing_additions_and_delayed_markers(self):
        self.read.side_effect=[{4,6},{4,6},{4,6},{4,6},set(),set()]
        self.assertTrue(self.confirm(self.mix))
        first,second=self.bot.input.click.call_args_list
        self.assertEqual([first.args[0],second.args[0]],[self.at(self.mix,i) for i in range(2)])
        self.read.side_effect=[{6},{6}]
        self.assertFalse(first.kwargs['retry_check']())
        self.assertTrue(second.kwargs['retry_check']())

    def test_change_while_waiting_for_cursor_suppresses_retry(self):
        for late in (None,set(),{0}):
            with self.subTest(late=late):
                self.read.side_effect=[{4},{4},late,set(),set()]
                def send(point,**opts):
                    self.assertFalse(opts['retry_check']())
                    return False
                self.bot.input.click.side_effect=send
                self.assertTrue(self.confirm(self.pair))

    def test_already_lit_target_is_never_toggled_even_if_it_goes_dark(self):
        order=replace(self.pair,marker_states=(True,False,False,False,False,False))
        self.read.side_effect=[{0,4},{0,4},{0},{0}]
        with self.assertRaisesRegex(core.BotError,'果香型'):
            self.confirm(order)
        self.assertEqual(self.bot.input.click.call_count,1)
        self.assertEqual(self.bot.input.click.call_args.args,(self.at(order,1),))

    def test_disabled_cursor_and_daily_task_are_separate(self):
        self.bot.retry_cursor=False
        self.read.side_effect=[{0},{0},set(),set()]
        self.assertTrue(self.confirm(self.bean))
        self.assertIsNone(self.bot.input.click.call_args.kwargs.get('retry_check'))
        self.bot.retry_cursor=None
        self.assertFalse(self.confirm(self.bean))
        self.bot.input.click.assert_called_once()

    def test_stale_frame_breaks_consecutive_misses_and_stop_interrupts(self):
        self.read.side_effect=[{0},StaleFrame(),{0},CaptureUnavailable(),set(),set()]
        self.assertTrue(self.confirm(self.bean))
        self.bot.screen.stop.wait.return_value=True
        self.read.side_effect=[{0}]
        with self.assertRaises(core.AbortRequested):
            self.confirm(self.bean)
        self.bot.input.click.assert_not_called()

    def test_unconfirmed_order_never_retries(self):
        self.read.return_value=None
        with self.assertRaisesRegex(core.BotError,'同一订单'):
            self.confirm(self.bean)
        self.bot.input.click.assert_not_called()

    def test_permanent_miss_fails_without_advancing_or_looping(self):
        self.bot.analyzer.analyze.return_value=self.bean
        self.read.return_value={0}
        with patch.object(core,'esc_pressed',return_value=False):
            with self.assertRaisesRegex(core.BotError,'仍未选中果香型'):
                self.bot._run_session()
        self.assertEqual(self.bot.input.click.call_count,3)  # Original click and two verified retries.
        self.bot.input.press.assert_not_called()

    def test_second_retry_is_for_the_missing_large_cup_only(self):
        order=self.order(0,(1,5))
        self.read.side_effect=[{1,5}]*2+[{5}]*6+[set()]*2
        self.assertTrue(self.confirm(order))
        self.assertEqual([c.args[0] for c in self.bot.input.click.call_args_list],
                         [self.at(order,0),self.at(order,1),self.at(order,1)])
        self.bot.screen.stop.wait.assert_any_call(.18)
        final=self.bot.input.click.call_args.kwargs
        self.read.side_effect=[{5},{1,5},set(),None]
        self.assertTrue(final['retry_check']())
        for _ in range(3):self.assertFalse(final['retry_check']())

    def test_late_cup_during_settle_cancels_last_retry(self):
        self.read.side_effect=[{4}]*4+[StaleFrame(),{4},set(),set()]
        self.assertTrue(self.confirm(self.pair))
        self.bot.input.click.assert_called_once()

    def test_refused_click_or_once_lit_marker_never_retried_again(self):
        for sent,lit in ((False,False),(None,True)):
            with self.subTest(sent=sent,lit=lit):
                self.bot.input.click.reset_mock()
                self.bot.input.click.return_value=sent
                self.bot._wait_for_target_markers.side_effect=[False,lit]
                self.read.return_value={4}
                with self.assertRaisesRegex(core.BotError,'仍未选中中杯'):
                    self.confirm(self.pair)
                self.bot.input.click.assert_called_once()
                self.bot.input.press.assert_not_called()

    def test_f8_while_waiting_for_final_retry(self):
        self.read.return_value={4}
        self.bot.screen.stop.wait.side_effect=lambda s:s==.18
        with self.assertRaises(core.AbortRequested):self.confirm(self.pair)
        self.bot.input.click.assert_called_once()

    def test_disabled_cursor_still_cannot_move_on_last_retry(self):
        self.bot.retry_cursor=False
        self.read.side_effect=[{4}]*6+[set()]*2
        self.assertTrue(self.confirm(self.pair))
        self.assertEqual(self.bot.input.click.call_count,2)
        for sent in self.bot.input.click.call_args_list:
            self.assertIsNone(sent.kwargs['retry_check'])

    def test_confirmation_reads_live_order_instead_of_step1_cache(self):
        a=CafeAnalyzer.__new__(CafeAnalyzer)
        a.config=self.cfg
        a._recorded_order_row=Mock()
        a._detect_step=Mock(return_value=(self.mix.step,{}))
        a._get_candidate_descriptors=Mock()
        a.analyze=Mock(return_value=self.mix)
        img=np.zeros((1536,2730,3),np.uint8)
        self.assertEqual(a.pending_selection(img,self.mix),{4,6})
        a.marker_rect(self.mix.step.candidates[4]).crop(img)[:]=230
        self.assertEqual(a.pending_selection(img,self.mix),{6})
        a.marker_rect(self.mix.step.candidates[6]).crop(img)[:]=180
        self.assertIsNone(a.pending_selection(img,self.mix))
        a.marker_rect(self.mix.step.candidates[6]).crop(img)[:]=0
        a.analyze.return_value=self.order(1,(3,6))
        self.assertIsNone(a.pending_selection(img,self.mix))
        a._detect_step.return_value=self.bean.step,{}
        self.assertIsNone(a.pending_selection(img,self.mix))

    def test_borderline_cup_sift_score_uses_relaxed_cup_match(self):
        a=CafeAnalyzer.__new__(CafeAnalyzer)
        a.config=self.cfg
        a.matcher=Mock()
        step=self.cfg.steps[0]
        descriptors=iter([('slot',i) for i in range(len(self.cfg.target_slots))])
        a.matcher.descriptors.side_effect=lambda crop,upscale=None:next(descriptors)
        # slot 1 -> 大杯, slot 2 -> 小杯; only the first is a real cup.
        scores={('slot',1):{5:14,4:10,0:3,1:2,2:1,3:0},
                ('slot',2):{3:11,4:10,5:2,0:0,1:0,2:0}}
        a.matcher.good_matches.side_effect=lambda td,cd:scores.get(td,{}).get(cd,0)
        cand=tuple(range(len(step.candidates)))
        got=a._relaxed_cups(np.zeros((1536,2730),np.uint8),step,cand,())
        self.assertEqual(len(got),1)
        self.assertEqual((got[0].slot_index,got[0].candidate.name,got[0].good_matches),
                         (1,'大杯',14))

    def test_second_cup_slot_also_gets_relaxed_match(self):
        a=CafeAnalyzer.__new__(CafeAnalyzer)
        a.config=self.cfg
        a.matcher=Mock()
        step=self.cfg.steps[0]
        # slot 1 is already matched, so descriptors are requested for 0, 2, 3.
        descriptors=iter([('slot',i) for i in range(3)])
        a.matcher.descriptors.side_effect=lambda crop,upscale=None:next(descriptors)
        scores={('slot',1):{5:16,3:5,0:2,1:2,2:1,4:0}}
        a.matcher.good_matches.side_effect=lambda td,cd:scores.get(td,{}).get(cd,0)
        cand=tuple(range(len(step.candidates)))
        existing=(core.TargetMatch(1,4,step.candidates[4],30,10),)
        got=a._relaxed_cups(np.zeros((1536,2730),np.uint8),step,cand,existing)
        self.assertEqual([(m.slot_index,m.candidate.name) for m in got],
                         [(1,'中杯'),(2,'大杯')])

    def test_compressed_lower_card_clicks_upper_area(self):
        bot=CafeBot.__new__(CafeBot)
        candidate=next(c for c in self.cfg.steps[1].candidates if c.name=='雪顶')
        point=bot._card_click(candidate)
        self.assertEqual(point[0],candidate.click[0])
        self.assertLess(point[1],candidate.click[1])
        self.assertLess(point[1],candidate.rect.y+candidate.rect.h)

    def test_cup_fallback_thresholds_scale_with_source_width(self):
        a=CafeAnalyzer.__new__(CafeAnalyzer)
        a.config=self.cfg
        self.assertEqual(a._cup_thresholds(),(12,3))
        for width,expected in {1280:(12,3),1571:(12,3),1920:(14,4),
                               2560:(17,5),2730:(17,5)}.items():
            with self.subTest(width=width):
                a.source_width_reader=lambda w=width:w
                self.assertEqual(a._cup_thresholds(),expected)

    def test_one_relaxed_cup_does_not_add_second_noisy_cup(self):
        a=CafeAnalyzer.__new__(CafeAnalyzer)
        a.config=self.cfg
        a.matcher=Mock()
        step=self.cfg.steps[0]
        descriptors=iter([('slot',i) for i in range(len(self.cfg.target_slots))])
        a.matcher.descriptors.side_effect=lambda crop,upscale=None:next(descriptors)
        scores={('slot',1):{5:16,4:5,3:1,0:0,1:0,2:0},
                ('slot',2):{3:16,4:5,5:1,0:0,1:0,2:0}}
        a.matcher.good_matches.side_effect=lambda td,cd:scores.get(td,{}).get(cd,0)
        got=a._relaxed_cups(np.zeros((1536,2730),np.uint8),step,
                            tuple(range(len(step.candidates))),())
        self.assertEqual([(m.slot_index,m.candidate.name) for m in got],[(1,'大杯')])

    def test_high_resolution_uses_stricter_cup_threshold(self):
        a=CafeAnalyzer.__new__(CafeAnalyzer)
        a.config=self.cfg
        a.matcher=Mock()
        step=self.cfg.steps[0]
        descriptors=iter([('slot',i) for i in range(len(self.cfg.target_slots))])
        a.matcher.descriptors.side_effect=lambda crop,upscale=None:next(descriptors)
        # 14 points / 5-point margin: accepted at 1571px, rejected at 2560px.
        scores={('slot',1):{5:14,4:9,0:3,1:2,2:1,3:0},
                ('slot',2):{3:11,4:10,5:2,0:0,1:0,2:0}}
        a.matcher.good_matches.side_effect=lambda td,cd:scores.get(td,{}).get(cd,0)
        cand=tuple(range(len(step.candidates)))
        gray=np.zeros((1536,2730),np.uint8)
        a.source_width_reader=lambda:2560
        self.assertEqual(a._relaxed_cups(gray,step,cand,()),())
        descriptors=iter([('slot',i) for i in range(len(self.cfg.target_slots))])
        a.source_width_reader=lambda:1571
        got=a._relaxed_cups(gray,step,cand,())
        self.assertEqual([(m.slot_index,m.candidate.name) for m in got],[(1,'大杯')])

    def test_cafebot_reads_source_width_from_capture(self):
        bot=CafeBot(self.cfg)
        class Dims:
            width=1571
        bot.screen=Mock(dims=Dims(),actual_width=None,last_frame=None)
        self.assertEqual(bot.analyzer.source_width_reader(),1571)
        bot.screen=Mock(dims=None,actual_width=1920)
        self.assertEqual(bot.analyzer.source_width_reader(),1920)

    def test_color_syrup_fallback_finds_fuzzy_hazelnut(self):
        a=CafeAnalyzer.__new__(CafeAnalyzer)
        a.config=self.cfg
        step=self.cfg.steps[1]
        frame=np.zeros((1536,2730,3),np.uint8)
        colours={3:(220,90,30),4:(20,180,245),5:(30,40,220)}  # vanilla/syrup burst/caramel BGR
        for index,colour in colours.items():
            r=step.candidates[index].rect
            frame[r.y:r.y+int(r.h*.72),r.x:r.x+r.w]=colour
        slot=step.target_slots[1]
        frame[slot.y:slot.y+slot.h,slot.x:slot.x+slot.w]=(20,180,245)
        got=a._color_syrups(frame,step,())
        self.assertEqual([(m.slot_index,m.candidate.name) for m in got],[(1,'馥郁榛果')])

    def test_small_cup_cannot_add_vanilla_to_hazelnut_and_snow(self):
        a=CafeAnalyzer(self.cfg)
        step=self.cfg.steps[1]
        frame=np.zeros((1536,2730,3),np.uint8)
        for i,colour in enumerate(((220,90,30),(20,180,245),(30,40,220)),3):
            r=step.candidates[i].rect
            frame[r.y:r.y+int(r.h*.72),r.x:r.x+r.w]=colour
        cup=step.target_slots[0]
        frame[cup.y:cup.y+cup.h,cup.x:cup.x+cup.w]=(220,90,30)
        hazel=core.TargetMatch(1,4,step.candidates[4],84,20)
        snow=core.TargetMatch(2,6,step.candidates[6],87,20)
        self.assertEqual(a._color_syrups(frame,step,(hazel,snow)),(hazel,snow))
        a.lookup.order=dict(confirmed=True,items={1:('小杯',.56,.2)})
        self.assertEqual(a._color_syrups(frame,step,(snow,)),(snow,))

    def test_fire_bar_ignores_bottom_cap_and_detects_real_target_and_fill(self):
        cfg=self.cfg
        step=cfg.steps[2]; ctl=step.fire_control; bar=ctl.bar
        a=CafeAnalyzer.__new__(CafeAnalyzer); a.config=cfg
        frame=np.zeros((1536,2730,3),np.uint8)
        target_y=bar.y+round(bar.h*.36)
        frame[target_y:target_y+5,bar.x:bar.x+bar.w]=200
        frame[bar.y+bar.h-round(bar.h*.08):bar.y+bar.h-round(bar.h*.04),bar.x:bar.x+bar.w]=245
        self.assertAlmostEqual(a.detect_fire_target_y(frame,ctl),target_y,delta=6)
        self.assertIsNone(a.detect_fire_fill_top(bar.crop(frame),ctl))
        fill_y=bar.y+round(bar.h*.70)
        frame[fill_y:bar.y+bar.h-round(bar.h*.12),bar.x:bar.x+bar.w]=220
        self.assertAlmostEqual(a.detect_fire_fill_top(bar.crop(frame),ctl),fill_y,delta=3)

    def test_fire_target_in_upper_trim_band_is_still_found(self):
        step=self.cfg.steps[2]; ctl=step.fire_control; bar=ctl.bar
        a=CafeAnalyzer.__new__(CafeAnalyzer); a.config=self.cfg
        frame=np.zeros((1536,2730,3),np.uint8)
        top_y=bar.y+round(bar.h*.05)
        frame[top_y:top_y+4,bar.x:bar.x+bar.w]=210
        frame[bar.y+bar.h-round(bar.h*.07):bar.y+bar.h-round(bar.h*.03),bar.x:bar.x+bar.w]=245
        self.assertAlmostEqual(a.detect_fire_target_y(frame,ctl),top_y,delta=3)
