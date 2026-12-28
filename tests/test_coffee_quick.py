"""Offline checks for the opt-in daily coffee shortcut. No Windows input."""
from itertools import count
from unittest import TestCase
from unittest.mock import Mock,patch

from affairs import Affairs,CoffeeOrders,Plan,_QuickFinishReady,coffee_pause_exit,coffee_end_confirm,core
from tests.test_coffee_entry import scene


class CoffeeQuick(TestCase):
    def setUp(self):
        self.b=Mock()
        self.b.stop.wait.return_value=False
        self.b.config.baseline=(1280,720)
        self.v=Mock()
        self.bot=Mock()
        self.task=Affairs(self.b,self.bot,Mock(),Plan('daily',1,0,quick_finish=True),self.v)
        self.orders=CoffeeOrders(self.task)
        self.frame=scene('beans','cups')
        self.b.grab.return_value=self.frame

    def delivery(self,score,other=None):
        def words(img,x,*_):
            return [('0',1196,42),(str(score),1219,40)]
        self.v.words.side_effect=words
        self.orders.observe('step2',self.frame)
        if other is not None:
            self.v.words.side_effect=[words(None,1184),[(str(other),1219,40)]]
        self.orders.observe('step1',self.frame)

    def test_failed_order_and_duplicate_frames_cannot_advance_count(self):
        self.orders.observe('step1',self.frame)
        for score in (60,180,378):
            self.delivery(score)
            self.orders.observe('step1',self.frame)
        self.assertEqual(self.orders.delivered,3)
        self.delivery(378)
        self.assertEqual(self.orders.delivered,3)
        self.delivery(618)
        with self.assertRaises(_QuickFinishReady):self.delivery(738)
        self.assertEqual(self.orders.delivered,5)
        self.b.interact.assert_not_called()

    def test_first_credit_frame_may_lag(self):
        self.v.words.side_effect=[[],[('60',1229,40)],[('60',1229,40)]]
        self.orders.observe('step3',self.frame)
        self.orders.observe('step1',self.frame)
        self.assertEqual(self.orders.delivered,1)

    def test_unstable_score_and_wrong_ui_are_not_counted(self):
        self.delivery(60)
        self.delivery(180,other=190)
        self.assertEqual(self.orders.delivered,1)
        self.delivery(378)
        self.b.grab.return_value=scene('claim','complete')
        self.delivery(610)
        self.assertEqual(self.orders.delivered,2)

    def test_default_off_peak_and_mid_order_disarmed(self):
        self.assertFalse(Plan('daily',1,0).quick_finish)
        self.assertEqual(self.task.start_menu('playing',self.frame),'playing')
        self.assertFalse(self.task.quick_verified)
        with patch('vine_entry.activate_entry'),patch.object(self.task,'wait'):
            for mode in ('peak','daily'):
                self.task.plan=Plan(mode,1,0,quick_finish=True)
                self.task.start_menu(mode,scene('cafe',mode,'start','lesson'))
                self.assertEqual(self.task.quick_verified,mode=='daily')
        self.task.start_menu('playing',self.frame)
        self.assertFalse(self.task.quick_verified)

    def test_stop_aborts_before_esc(self):
        self.b.stop.wait.return_value=True
        with self.assertRaises(core.AbortRequested):
            self.delivery(60)
        self.b.interact.assert_not_called()

    def test_pause_requires_coffee_page_and_exact_action(self):
        # Answer by region, not by call order: the page probe retries several
        # upscales, so a fixed call sequence would only measure call counts.
        def words(img,x,y,r,b,threshold=.83,scale=1.):
            if (x,y,r,b)==(24,20,211,110):return title
            if (x,y,r,b)==(79,566,226,681):return buttons
            return []
        self.v.words.side_effect=words
        title=[('暂停中',117,64)]
        buttons=[('继续制作',127,597),('退出经营',127,657)]
        for _ in range(3):self.assertEqual(coffee_pause_exit(self.v,self.frame),(127,657))
        # A different action in the same slot must not authorize the exit.
        buttons=[('继续制作',127,597),('放弃奖励',127,657)]
        self.assertIsNone(coffee_pause_exit(self.v,self.frame))
        # Another 暂停中 page that also offers 退出经营 stays rejected.
        buttons=[('继续挑战',127,597),('退出经营',127,657)]
        self.assertIsNone(coffee_pause_exit(self.v,self.frame))
        # Nor does a results page carry the pause title.
        buttons=[('继续制作',127,597),('退出经营',127,657)]
        title=[('营业完成',115,65)]
        self.assertIsNone(coffee_pause_exit(self.v,self.frame))

    def test_pause_survives_confusable_glyph_reads(self):
        # OCR reads 继 as 维 at some upscales. That must not strand the task on
        # the pause page, which is what made 满 5 单快速结算 stop here.
        def words(img,x,y,r,b,threshold=.83,scale=1.):
            if (x,y,r,b)==(24,20,211,110):return [('暂停中',117,64)]
            if (x,y,r,b)==(79,566,226,681):
                # A correct read at another scale would mask a broken
                # fuzzy matcher. Keep the misread on every scale.
                return [('维续制作',127,597),('退出经营',127,657)]
            return []
        self.v.words.side_effect=words
        self.assertEqual(coffee_pause_exit(self.v,self.frame),(127,657))

    def test_pause_retries_an_unreadable_button_row(self):
        tried=[]
        def words(img,x,y,r,b,threshold=.83,scale=1.):
            if (x,y,r,b)==(24,20,211,110):return [('暂停中',117,64)]
            if (x,y,r,b)==(79,566,226,681):
                tried.append(scale)
                if len(set(tried))>1:
                    return [('继续制作',127,597),('退出经营',127,657)]
            return []
        self.v.words.side_effect=words
        self.assertEqual(coffee_pause_exit(self.v,self.frame),(127,657))
        self.assertGreater(len(set(tried)),1)

    def test_changed_revenue_never_opens_menu(self):
        self.v.words.return_value=[('600',1219,40)]
        with self.assertRaises(core.AbortRequested):
            self.task.end_service(666)
        self.b.interact.assert_not_called()
        self.b.click.assert_not_called()

    def test_quick_session_handoff_and_disarm(self):
        self.task.quick_verified=True
        self.task.wait=Mock(return_value=('claim',self.frame))
        self.task.end_service=Mock()
        def brew():
            self.assertTrue(callable(self.bot.analyzer.order_observer))
            raise _QuickFinishReady(666)
        self.bot._run_session.side_effect=brew
        self.assertEqual(self.task.finish_session()[0],'claim')
        self.task.end_service.assert_called_once_with(666)
        self.assertIsNone(self.bot.analyzer.order_observer)
        self.b.click.assert_not_called()
        self.assertEqual(self.task.spent,0)

    def test_end_service_only_clicks_the_two_verified_buttons(self):
        title=[('暂停中',117,64)]
        buttons=[('继续制作',127,597),('退出经营',127,657)]
        modal=[('结束经营',639,276),('是否结束当前的日常营业关卡？',636,352),
               ('取消',526,426),('确认',755,425)]
        self.v.words.side_effect=[[('666',1220,40)],title,buttons,title,buttons,modal,modal,[]]
        self.task.end_service(666)
        self.b.interact.assert_called_once_with('menu')
        self.assertEqual([c.args[0] for c in self.b.click.call_args_list],[(127,657),(755,425)])
        self.assertFalse(self.b.click.call_args.kwargs['entry_check']())
        self.assertEqual(self.task.spent,0)

    def test_generic_and_paid_dialogs_never_authorize_confirmation(self):
        modal=[('结束经营',639,276),('是否结束当前的日常营业关卡?',636,352),
               ('取消',526,426),('确认',755,425)]
        for text in ('是否结束当前的峰值营业关卡？','是否放弃奖励？','是否消耗20点领取奖励？'):
            modal[1]=(text,636,352)
            self.v.words.return_value=modal
            self.assertIsNone(coffee_end_confirm(self.v,self.frame))

    def test_delayed_confirmation_rescans_without_reopening_pause_or_exit(self):
        from screen import StaleFrame
        self.b.background=True
        self.v.words.return_value=[('666',1220,40)]
        self.b.grab.side_effect=[self.frame,self.frame,self.frame,StaleFrame()]+[scene()]*12
        delays=[]
        def wait(delay):
            if delay>=3:delays.append(delay)
            return delay==8
        self.b.stop.wait.side_effect=wait
        with patch('affairs.time.monotonic',side_effect=count(0,1)), \
             patch('affairs.coffee_pause_exit',side_effect=lambda _,frame:(127,657) if frame is self.frame else None), \
             patch('affairs.coffee_end_confirm',side_effect=lambda *_:(755,425) if len(delays)>=2 else None):
            self.task.end_service(666)
        self.assertEqual(delays,[3,5])
        self.b.interact.assert_called_once_with('menu')
        self.assertEqual([c.args[0] for c in self.b.click.call_args_list],[(127,657),(755,425)])

    def test_manually_resumed_brewing_cancels_quick_exit(self):
        self.v.words.return_value=[('666',1220,40)]
        with patch('affairs.time.monotonic',side_effect=count(0,1)):
            with self.assertRaisesRegex(core.AbortRequested,'取消'):
                self.task.end_service(666)
        self.b.interact.assert_called_once_with('menu')
        self.b.click.assert_not_called()

    def test_f8_during_pause_denies_later_quick_exit(self):
        self.b.stop.wait.side_effect=lambda delay:delay==3
        with patch('affairs.time.monotonic',side_effect=count(0,1)):
            with self.assertRaises(core.AbortRequested):
                self.task.quick_click(lambda *_:None,'退出经营')
        self.b.click.assert_not_called()
