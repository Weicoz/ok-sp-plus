"""Daily estate dispatch tests. Device input is mocked throughout."""
import unittest
from contextlib import contextmanager
from unittest.mock import ANY,Mock,patch,call
import cv2
import numpy as np
import win32con as wc
import daily
import daily_vision as dv
from daily import Ledger,Route,ObservationTimeout,StaleFrame
from daily_roam import ReviewRequired
from tests.test_vine_focus import WindowFixture


TIMER=[('04:59后可领取收益',221,75)]


def dispatch_route(**kwargs):
    return Mock(free=0,book=Ledger(dv.Plan(estate=True)),**kwargs)


def draw(*keys):
    g=np.zeros((720,1280),np.uint8)
    for key in keys:
        x,y=dv.T['xy_'+key]
        t=dv.T[key]
        h,w=t.shape
        g[y:y+h,x:x+w]=t
    return cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)


class EstateTest(unittest.TestCase):
    def test_known_but_ineligible_list_skips_once_without_replaying_dispatch(self):
        city=draw('estate_city','estate_icon','home')
        full=draw('estate_title','estate_tab','home','estate_offer','estate_full')
        full[87:111,44:72]=200
        self.assertEqual(dv.navigation(full),'estate_list')
        for page,skip in ((full,True),(draw(),False)):
            r=dispatch_route(epoch=1,shape=(720,1280))
            r.reader.words.side_effect=lambda img,*_:TIMER if img is city else []
            images=iter([city,city]+[page]*150)
            now=[0.]
            def grab():
                r.stamp=now[0]
                return next(images)
            r.frame.side_effect=grab
            r.wait.side_effect=lambda delay:now.__setitem__(0,now[0]+delay)
            r.stable.side_effect=lambda *args,**kw:Route._read_stable(r,*args,**kw)
            with patch('daily.clock',side_effect=lambda:now[0]):
                if skip:
                    Route.estate(r,'estate_city')
                    r.home.assert_called_once()
                    self.assertIn('跳过',r.note.call_args.args[0])
                else:
                    with self.assertRaises(ObservationTimeout):Route.estate(r,'estate_city')
                    r.home.assert_not_called()
            self.assertEqual([c.args[1] for c in r.send.call_args_list],[(1225,110)])
            self.assertEqual(r.free,0)

    def test_wide_assist_requires_aligned_page_counter_and_own_button(self):
        def overview(counter='estate_free',button='estate_offer'):
            image=draw()
            image[96:122,48:79]=180
            for key,x,y,scale in (('estate_title',77,47,1.09),('estate_tab',95,100,1.09),
                                  ('home',1151,27,1.09),(counter,1117,98,1.12),(button,1094,221,1.12)):
                t=cv2.resize(dv.T[key],None,fx=scale,fy=scale,interpolation=cv2.INTER_CUBIC)
                image[y:y+t.shape[0],x:x+t.shape[1]]=t[:,:,None]
            return image
        image=overview()
        self.assertEqual(dv.navigation(image),'estate_list')
        reader=Mock()
        empty=[('协助上限：0/1',1169,111)]
        offer=[('协助',1116,236)]
        reader.words.side_effect=[empty,offer,[]]
        self.assertEqual(dv.estate_action(image,reader),('offer',1116,235))
        self.assertIsNone(dv.estate_action(image,reader,started=True))
        for counter,buttons,bottom in (
                ([],offer,[]),([('协助上限：1/1',1169,111)],offer,[]),
                (empty,[('领取',1116,236)],[]),(empty,[('协助',1131,214)],[]),
                (empty,offer*2,[]),(empty,offer,[('一键协助',611,572)]),
                (empty,[('召回',1116,236)],[]),(empty,offer,[('支付',641,621)])):
            reader.words.side_effect=[counter,buttons,bottom]
            self.assertIsNone(dv.estate_action(image,reader))
        reader.words.reset_mock()
        self.assertEqual(dv.estate_action(overview('estate_full'),reader),('manual',0,0))
        self.assertEqual(dv.estate_action(overview('estate_full','estate_recall'),reader),('busy',0,0))
        for left,top,right,bottom in ((69,40,169,80),(86,89,154,137),(1142,18,1200,77),(48,96,79,122)):
            broken=image.copy()
            broken[top:bottom,left:right]=0
            self.assertIsNone(dv.estate_action(broken,reader))
        reader.words.assert_not_called()

    def test_opt_in_and_order(self):
        self.assertFalse(dv.Plan().estate)
        plan=dv.Plan(launch=False,estate=True,rewards=False)
        r=Mock(plan=plan,book=Ledger(plan),free=0)
        r.page.return_value='estate_list'
        Route.execute(r)
        r.estate.assert_called_once_with('estate_list')
        r.setup.assert_not_called()
        r.gifts.assert_not_called()
        r.battle_pass.assert_not_called()
        self.assertEqual(r.book.confirmed,0)
        r=Mock(plan=dv.Plan(estate=True),book=Ledger(dv.Plan(estate=True)),free=0)
        r.page.return_value='world'
        Route.execute(r)
        self.assertEqual([c[0] for c in r.method_calls if c[0] in ('estate','events','stages','gifts','battle_pass')],
                         ['estate','gifts','battle_pass','stages'])

    def test_takeover_normalizes_start_page_before_training(self):
        plan=dv.Plan(estate=True,budget=210)
        for state in ('estate_list','estate_city','menu','training','roam','todo'):
            r=Mock(plan=plan,book=Ledger(plan),free=0)
            r.page.return_value=state
            r.payout.return_value=False
            Route.execute(r)
            before=[] if state in ('training','roam','todo') else ['home','setup']
            self.assertEqual([c[0] for c in r.method_calls if c[0] not in ('page','note','attack.release','cam.close')],
                             before+['select','enter','battle','payout','estate','gifts','battle_pass','stages'])
            r.estate.assert_called_once_with('world')

    def test_exact_action_and_region(self):
        f=dv.estate_choice
        for s in ('一键派遣','再次派遣','一键协助','再次协助','重新派遣'):
            self.assertEqual(f([(s,932,651)],False,True)[0],'repeat')
        for s in ('召回','花费10再次派遣','取消派遣','领取地产收益','确认','再次挑战','流动沙龙'):
            self.assertIsNone(f([(s,932,651)]))
        for rows in ([('领取',288,51)],[('再次派遣',624,170)],[('领取',1113,211),('召回',1113,351)],
                     [('再次派遣',812,635),('加速',545,650)],[('领取',1100,211),('领取',1122,626)]):
            self.assertIsNone(f(rows))
        self.assertEqual(f([('领取',1125,211)])[0],'collect')
        self.assertIsNone(f([('领取',1125,211)],False))
        self.assertIsNone(f([('领取',1125,211)],True,True))

    def test_timed_income_precedes_right_side_and_retries_if_still_visible(self):
        a=draw('estate_city','estate_bright_home','estate_income','estate_done')
        settled=draw('estate_city','estate_bright_home','estate_done')
        self.assertEqual(dv.navigation(a),'estate_city')
        self.assertEqual(dv.estate_action(a,Mock()),('income',237,76))
        self.assertEqual(dv.estate_action(a,Mock(),income_pending=True),('income',237,76))
        reader=Mock()
        reader.words.return_value=[]
        self.assertIsNone(dv.estate_action(settled,reader,income_pending=True))
        reader.words.return_value=TIMER
        self.assertEqual(dv.estate_action(settled,reader,income_pending=True),('open',1225,110))
        self.assertIsNone(dv.estate_action(draw('estate_income','estate_city','estate_bright_home'),Mock()))
        self.assertIsNone(dv.estate_action(draw('got','dismiss'),Mock()))
        r=dispatch_route()
        r.reader=reader
        busy=draw('estate_title','estate_tab','home','estate_recall')
        busy[87:111,44:72]=200
        images=iter([a,draw('got','dismiss'),settled,busy])
        r.stable.side_effect=lambda read,*args,**kw:read(next(images))
        Route.estate(r,'estate_city')
        self.assertEqual([c.args[1] for c in r.send.call_args_list],[(237,76),(640,661),(1225,110)])
        self.assertEqual(r.free,1)

    def test_direct_report_button_and_verification(self):
        r=dispatch_route()
        r.reader.words.side_effect=[[('滨河公园',394,206)],TIMER]
        report=draw('estate_report','estate_close','estate_again')
        city=draw('estate_city','estate_icon','estate_income','home')
        settled=draw('estate_city','estate_icon','home')
        busy=draw('estate_title','estate_tab','home','estate_recall')
        busy[87:111,44:72]=200
        self.assertIsNone(dv.estate_action(draw('estate_report','estate_close'),r.reader))
        self.assertIsNone(dv.estate_action(report,r.reader,started=True))
        images=iter([report,city,settled,busy])
        r.stable.side_effect=lambda read,*args,**kw:read(next(images))
        Route.estate(r,'estate_report')
        self.assertEqual([c.args[1] for c in r.send.call_args_list],[(810,659),(237,76),(1225,110)])
        self.assertEqual(r.free,1)
        r.home.assert_called_once()
        r.reader.words.side_effect=None
        r.reader.words.return_value=[('消耗',700,355)]
        self.assertEqual(dv.estate_action(report,r.reader),('manual',0,0))

    def test_busy_does_not_recall(self):
        a=draw('estate_title','estate_tab','home','estate_recall','estate_full')
        a[87:111,44:72]=200
        r=Mock()
        self.assertEqual(dv.estate_action(a,r),('busy',0,0))
        r.words.assert_not_called()
        a[85:111,44:72]=0
        self.assertIsNone(dv.estate_action(a,r))
        r.words.assert_not_called()

    def test_receipt_and_repeat(self):
        overview=draw('estate_title','estate_tab','home')
        overview[87:111,44:72]=199
        receipt=draw('got','dismiss')
        city=draw('estate_city','estate_icon','estate_income','home')
        settled=draw('estate_city','estate_icon','home')
        r=dispatch_route()
        r.reader.words.side_effect=[TIMER,[('一键领取',1134,666)],[],[('再次派遣',864,642)],[]]
        busy=draw('estate_title','estate_tab','home','estate_recall')
        frames=iter((city,receipt,settled,overview,receipt,busy))
        def stable(read,*_,**kw):
            a=next(frames)
            a[87:111,44:72]=199
            return read(a)
        r.stable.side_effect=stable
        Route.estate(r,'estate_list')
        self.assertEqual(r.free,2)
        self.assertEqual(r.send.call_args_list,[
            call('click',(237,76),.9,page_check=ANY,click_attempt=ANY),
            call('click',(640,661),.38,page_check=ANY,click_attempt=ANY),
            call('click',(1225,110),.38,nav_check=ANY,nav_label='一键派遣 · 打开右侧协助总览',
                 page_check=ANY,click_attempt=ANY),
            call('click',(1134,666),.38),
            call('click',(864,642),.38,page_check=None,click_attempt=ANY)])
        self.assertEqual(r.home.call_count,2)
        r.menu.assert_called_once_with('estate')

    def test_only_continue_on_the_right_receipt(self):
        img=draw()
        reader=Mock()
        reader.words.side_effect=[[('协助完成',637,136)],[('一键派遣',877,632)],[]]
        self.assertIsNone(dv.estate_action(img,reader))
        reader.words.assert_not_called()
        self.assertEqual(dv.estate_action(img,reader,True),('repeat',876,630))
        reader.words.side_effect=[[('协助奖励',641,138)],[('再次派遣',850,603)],[('消耗 50',422,340)]]
        self.assertEqual(dv.estate_action(img,reader,True),('manual',0,0))

    def test_never_repeat_a_pending_click(self):
        r=dispatch_route()
        def stable(read,*_,**kw):
            action=read(None)
            if not action:raise RuntimeError('no new state')
            return action
        r.stable.side_effect=stable
        with patch('daily.dv.estate_action',return_value=('collect',1128,210)):
            with self.assertRaises(RuntimeError):Route.estate(r,'estate_list')
        r.send.assert_called_once()
        self.assertEqual(r.free,0)

    def test_plain_offer_with_scaled_slot_counter(self):
        a=draw('estate_title','estate_tab','home','estate_offer')
        a[87:111,44:72]=200
        self.assertFalse(dv.has(dv.gray(a),'estate_free',.92))
        reader=Mock()
        for counter in ('协助上限：0/1','协助上限: 0 / 1'):
            reader.words.side_effect=[[],[('协助',1131,213)],[(counter,1179,100)]]
            self.assertEqual(dv.estate_action(a,reader),('offer',1131,214))
        self.assertIsNone(dv.estate_choice([('协助',1131,213)]))
        self.assertIsNone(dv.estate_choice([('协助',109,100)]))

    def test_assist_split_counter_must_be_unique_aligned_and_uncontradicted(self):
        a=draw('estate_title','estate_tab','home','estate_offer','estate_free')
        a[87:111,44:72]=200
        reader=Mock()
        split=[('0/1',1215,101),('协助上限：',1151,100)]
        for counter,ok in ((split,True),([('1/1',1215,101),split[1]],False),
                           ([('协助上限：0/1',1179,152)],False),
                           ([('0/1',1215,114),split[1]],False),(split+split,False)):
            reader.words.side_effect=[[],[('协助',1131,213)],counter]
            self.assertEqual(dv.estate_action(a,reader),('offer',1131,214) if ok else None)
        for left,right in (('召','回'),('消','耗'),('付','费'),('确','认')):
            reader.words.side_effect=[[(left,600,582),(right,629,582)],[('协助',1131,213)],split]
            self.assertEqual(dv.estate_action(a,reader),('manual',0,0))
        full=draw('estate_title','estate_tab','home','estate_offer','estate_full')
        full[87:111,44:72]=200
        reader.words.side_effect=[[],[('协助',1131,213)],split]
        self.assertIsNone(dv.estate_action(full,reader))

    def test_offer_rechecked_before_dispatch_never_turns_into_recall(self):
        from daily_roam import ReviewRequired
        for fresh in [('busy',0,0),('collect',1130,212),None,('offer',1131,214)]:
            r=dispatch_route(epoch=1)
            r.stable.side_effect=[('offer',1131,214),RuntimeError('stop after roster')]
            with patch.object(dv,'estate_action',return_value=fresh):
                if fresh==('offer',1131,214):
                    with self.assertRaisesRegex(RuntimeError,'stop after roster'):Route.estate(r,'estate_team')
                    r.send.assert_called_once_with('click',(1131,214),.38)
                else:
                    with self.assertRaises(ReviewRequired):Route.estate(r,'estate_team')
                    r.send.assert_not_called()
            self.assertEqual(r.free,0)

    def test_plain_offer_does_not_bypass_verification(self):
        a=draw('estate_title','estate_tab','home','estate_offer')
        a[87:111,44:72]=200
        reader=Mock()
        button=('协助',1131,213)
        limit=('协助上限：0/1',1179,100)
        for row,cap in (([('协助',109,100)],[limit]),([button,button],[limit]),
                        ([button],[]),([button],[('协助上限：1/1',1179,100)]),
                        ([button],[('协助上限：0/10',1179,100)]),
                        ([button],[limit,('消耗',1100,100)])):
            reader.words.side_effect=[[],row,cap]
            self.assertIsNone(dv.estate_action(a,reader))
        for kwargs in ({'started':True},{'income_pending':True}):
            reader.words.side_effect=[[],[button],[limit]]
            self.assertIsNone(dv.estate_action(a,reader,**kwargs))
        for label,op in (('召回','busy'),('消耗','manual')):
            reader.words.side_effect=[[(label,1075,605)],[button],[limit]]
            self.assertEqual(dv.estate_action(a,reader),(op,0,0))
        for frame in (a.copy(),draw('estate_title','estate_tab','home')):
            frame[87:111,44:72]=200
            if dv.has(dv.gray(frame),'estate_offer',.79):frame[202:227,1068:1100]=200
            reader.words.side_effect=[[],[button],[limit]]
            self.assertIsNone(dv.estate_action(frame,reader))

    def test_income_falls_back_to_ocr_when_template_misses(self):
        city=draw('estate_city','estate_icon','home')
        reader=Mock()
        reader.words.return_value=[('当前可领取',230,72)]
        self.assertEqual(dv.estate_action(city,reader),('income',237,76))
        reader.words.return_value=[('协助',230,72)]
        self.assertIsNone(dv.estate_action(city,reader))
        reader.words.return_value=TIMER
        self.assertEqual(dv.estate_action(city,reader),('open',1225,110))

    def test_income_ocr_requires_one_exact_aligned_label_or_a_timer(self):
        city=draw('estate_city','estate_icon','home')
        reader=Mock()
        for rows in ([('当前',218,75),('可领取',251,76)],[('Available',242,76)],
                     [('當前可領取',230,72)],[('可领取',251,75),('当前',220,76)]):
            reader.words.return_value=rows
            self.assertEqual(dv.estate_action(city,reader),('income',237,76),rows)
        for rows in ([],[('可领取',245,72)],[('当前',218,70),('可领取',251,86)],
                     [('当前可领取',231,176)],[('当前可领取',234,75),('购买',294,74)],
                     [('后可领取收益',240,74)],[('不可领取',235,77)],
                     [('下次可领取',235,77)],[('暂不可领取',235,77)],
                     [('Unavailable',242,76)],[('当前可领取',230,72)]*2):
            reader.words.return_value=rows
            self.assertIsNone(dv.estate_action(city,reader),rows)
            self.assertIsNone(dv.estate_action(city,reader,income_pending=True),rows)
        reader.words.return_value=[('后可领取收益',254,75),('04：56',188,75)]
        self.assertEqual(dv.estate_action(city,reader,income_pending=True),('open',1225,110))
        reader.words.side_effect=RuntimeError('OCR offline')
        self.assertIsNone(dv.estate_action(city,reader,income_pending=True))

    def test_english_badge_needs_chart_gold_and_orange_dot_when_ocr_fuses_the_icon(self):
        city=draw('en_property','estate_done','home')
        city[68:84,205:223]=dv.T['estate_income'][:,1:19,None]
        city[68:84,223:278]=(140,205,239)
        city[74:85,282:294]=(61,121,207)
        reader=Mock()
        reader.words.return_value=[('MAvailable',242,76)]
        self.assertEqual(dv.estate_action(city,reader),('income',237,76))
        for left,top,right,bottom in ((205,68,223,84),(223,68,278,84),(282,74,294,85),(1163,24,1199,60)):
            damaged=city.copy()
            damaged[top:bottom,left:right]=0
            self.assertIsNone(dv.estate_action(damaged,reader))
        self.assertIsNone(dv.estate_action(cv2.convertScaleAbs(city,alpha=.45),reader))

    def test_visual_cooldown_requires_both_aligned_ends_and_the_timer(self):
        city=draw('estate_city','estate_icon','home')
        city[68:84,137:155]=dv.T['estate_income'][:,1:19,None]
        city[68:84,212:252]=dv.T['estate_income'][:,54:94,None]
        city[68:84,162:201]=200
        cv2.putText(city,'03:19',(162,81),cv2.FONT_HERSHEY_SIMPLEX,.37,(30,30,30),1)
        reader=Mock()
        reader.words.return_value=[]
        self.assertEqual(dv.estate_action(city,reader,income_pending=True),('open',1225,110))
        for left,right in ((137,155),(162,201),(212,252)):
            broken=city.copy()
            broken[68:84,left:right]=0
            self.assertIsNone(dv.estate_action(broken,reader,income_pending=True))
        reader.words.return_value=[('Available',222,76)]
        self.assertIsNone(dv.estate_action(broken,reader))

    def test_pending_income_cannot_authorize_report_or_busy_or_an_empty_ocr_read(self):
        reader=Mock()
        reader.words.return_value=[]
        busy=draw('estate_title','estate_tab','home','estate_recall')
        busy[87:111,44:72]=200
        for img in (busy,draw('estate_report','estate_again','estate_close'),
                    draw('estate_city','estate_icon','home'),draw('got')):
            self.assertIsNone(dv.estate_action(img,reader,income_pending=True))
        for clicked in (True,False):
            r=dispatch_route()
            r.frame.return_value=draw('estate_city','estate_icon','home')
            r.stable.side_effect=([('income',237,76)] if clicked else [])+[ObservationTimeout('animation')]
            with self.assertRaisesRegex(ReviewRequired,'未确认左上角' if clicked else '未看清左上角') as caught:
                Route.estate(r,'estate_city')
            self.assertTrue(caught.exception.final)
            self.assertEqual(r.free,0)
            self.assertEqual(r.send.call_count,int(clicked))
            r.home.assert_not_called()

    def test_income_holds_through_empty_frames_and_rechecks_each_button(self):
        ready=draw('estate_city','estate_icon','estate_income','home')
        loading=draw('estate_city','estate_icon','home')
        timer=loading.copy()
        receipt=draw('got','dismiss')
        busy=draw('estate_title','estate_tab','home','estate_recall')
        busy[87:111,44:72]=200
        for after_click,expected in (([receipt]*2+[ready]*2,[(237,76),(640,661),(1225,110)]),
                                     ([],[(237,76),(1225,110)])):
            r=dispatch_route(epoch=1,shape=(720,1280))
            r.reader.words.side_effect=lambda img,*_:TIMER if img is timer else []
            images=iter([loading]*2+[ready]*2+[loading]*3+after_click+[timer]*2+[busy]*2)
            now=[0.]
            def grab():
                r.stamp=now[0]
                return next(images)
            r.frame.side_effect=grab
            r.wait.side_effect=lambda delay:now.__setitem__(0,now[0]+delay)
            r.stable.side_effect=lambda *args,**kw:Route._read_stable(r,*args,**kw)
            with patch('daily.clock',side_effect=lambda:now[0]):
                Route.estate(r,'estate_city')
            self.assertEqual([c.args[1] for c in r.send.call_args_list],expected)
            self.assertEqual(r.free,1)
            r.home.assert_called_once()
            for click in r.send.call_args_list:
                check=click.kwargs['page_check']
                point=click.args[1]
                for img,where in ((ready,(237,76)),(receipt,(640,661)),(timer,(1225,110)),
                                  (loading,None),(busy,None)):
                    self.assertEqual(check(img),point if point==where else None)

    def test_skip_from_overview_without_city_check_revisits_income_only(self):
        r=dispatch_route()
        overview=draw('estate_title','estate_tab','home','estate_full')
        overview[87:111,44:72]=200
        r.frame.return_value=overview
        r.reader.words.return_value=TIMER
        steps=iter([('manual',0,0),draw('estate_city','estate_icon','estate_income','home'),
                    draw('estate_city','estate_icon','home')])
        def observe(read,*args,**kw):
            current=next(steps)
            if isinstance(current,tuple):return current
            self.assertIsNone(read(draw('estate_report','estate_close','estate_again')))
            return read(current)
        r.stable.side_effect=observe
        Route.estate(r,'estate_team')
        r.menu.assert_called_once_with('estate')
        self.assertEqual([c.args[1] for c in r.send.call_args_list],[(237,76)])
        self.assertEqual(r.free,1)

    def test_estate_list_start_returns_to_city_for_income(self):
        r=dispatch_route()
        r.reader.words.return_value=TIMER
        city=draw('estate_city','estate_icon','estate_income','home')
        settled=draw('estate_city','estate_icon','home')
        busy=draw('estate_title','estate_tab','home','estate_recall')
        busy[87:111,44:72]=200
        images=iter([city,draw('got','dismiss'),settled,busy])
        r.stable.side_effect=lambda read,*args,**kw:read(next(images))
        Route.estate(r,'estate_list')
        r.menu.assert_called_once_with('estate')
        self.assertEqual(r.home.call_count,2)
        self.assertEqual([c.args[1] for c in r.send.call_args_list],[(237,76),(640,661),(1225,110)])
        self.assertEqual(r.free,1)

    def test_unclaimed_income_is_retried_then_counted_without_receipt(self):
        r=dispatch_route()
        r.reader.words.return_value=TIMER
        city=draw('estate_city','estate_icon','estate_income','home')
        settled=draw('estate_city','estate_icon','home')
        busy=draw('estate_title','estate_tab','home','estate_recall')
        busy[87:111,44:72]=200
        images=iter([city,city,settled,busy])
        r.stable.side_effect=lambda read,*args,**kw:read(next(images))
        Route.estate(r,'estate_city')
        self.assertEqual([c.args[1] for c in r.send.call_args_list],[(237,76),(237,76),(1225,110)])
        self.assertEqual(r.free,1)
        r.home.assert_called_once()

    def test_income_stops_after_two_unconfirmed_clicks(self):
        r=dispatch_route()
        city=draw('estate_city','estate_icon','estate_income','home')
        r.stable.side_effect=lambda read,*args,**kw:read(city)
        with self.assertRaisesRegex(ReviewRequired,'已两次点击左上角地产收益'):
            Route.estate(r,'estate_city')
        self.assertEqual(len(r.send.call_args_list),2)
        self.assertEqual(r.free,0)

    def test_two_dropped_income_clicks_are_final_across_task_retries(self):
        import resilience
        ready=draw('estate_city','estate_icon','estate_income','home')
        r=dispatch_route()
        r.stable.side_effect=lambda read,*args,**kw:read(ready)
        task=Mock(side_effect=lambda:Route.estate(r,'estate_city'))
        with patch('resilience.wait_for_retry',return_value=False) as wait:
            with self.assertRaises(ReviewRequired):
                resilience.run_with_retry(task,recover_stalls=True)
        wait.assert_not_called()
        task.assert_called_once()
        self.assertEqual([c.args[1] for c in r.send.call_args_list],[(237,76)]*2)
        r.home.assert_not_called()
        self.assertEqual(r.free,0)

    def test_busy_after_team_dispatch_makes_one_income_pass(self):
        r=dispatch_route()
        r.reader.words.side_effect=[[('滨河公园',394,206)],TIMER]
        report=draw('estate_report','estate_close','estate_again')
        city=draw('estate_city','estate_icon','estate_income','home')
        settled=draw('estate_city','estate_icon','home')
        busy=draw('estate_title','estate_tab','home','estate_recall')
        busy[87:111,44:72]=200
        images=iter([report,busy,city,draw('got','dismiss'),settled,busy])
        r.stable.side_effect=lambda read,*args,**kw:read(next(images))
        Route.estate(r,'estate_report')
        self.assertEqual([c.args[1] for c in r.send.call_args_list],
                         [(810,659),(237,76),(640,661)])
        self.assertEqual(r.menu.call_count,1)
        self.assertEqual(r.home.call_count,2)
        self.assertEqual(r.free,1)

    def test_capture_restart_keeps_click_budget_and_receipt_in_the_run_ledger(self):
        ready=draw('estate_city','estate_icon','estate_income','home')
        timer=draw('estate_city','estate_icon','home')
        busy=draw('estate_title','estate_tab','home','estate_recall')
        busy[87:111,44:72]=200
        book=Ledger(dv.Plan(estate=True))

        def resume(*images):
            route=Mock(free=0,book=book)
            route.reader.words.return_value=TIMER
            stream=iter(images)
            def observe(read,*args,**kw):
                for image in stream:
                    action=read(image)
                    if action:return action
                raise StaleFrame('interrupted')
            route.stable.side_effect=observe
            return route
        for count in (1,2):
            r=resume(ready)
            with self.assertRaises(StaleFrame):Route.estate(r,'estate_city')
            r.send.assert_called_once()
            self.assertEqual(book.income_clicks,count)
            self.assertEqual(r.free,0)
        r=resume(ready)
        with self.assertRaises(ReviewRequired):Route.estate(r,'estate_city')
        r.send.assert_not_called()
        r=resume(timer,busy)
        Route.estate(r,'estate_city')
        self.assertEqual(r.free,1)
        self.assertTrue(book.income_confirmed)
        r=resume(ready,timer,busy)
        Route.estate(r,'estate_city')
        self.assertEqual(r.free,0)
        self.assertEqual([c.args[1] for c in r.send.call_args_list],[(1225,110)])
        self.assertEqual(Ledger(book.plan).income_clicks,0)

    def test_unconfirmed_dispatch_cannot_repeat_on_timeout_or_capture_restart(self):
        for action,page in ((('repeat',810,659),'estate_report'),(('begin',1083,659),'estate_team')):
            for exc in (ObservationTimeout,StaleFrame):
                with self.subTest(op=action[0],failure=exc):
                    r=dispatch_route()
                    r.frame.return_value=draw('estate_report','estate_close','estate_again')
                    r.stable.side_effect=[action,exc('interrupted')]
                    with self.assertRaises(ReviewRequired if exc is ObservationTimeout else StaleFrame):
                        Route.estate(r,page)
                    r.send.assert_called_once()
                    again=Mock(book=r.book,free=0)
                    def stable(read,*args,**kwargs):
                        self.assertIsNone(read(r.frame.return_value))
                        raise ObservationTimeout('interrupted')
                    again.stable.side_effect=stable
                    with patch('daily.dv.estate_action',return_value=action),self.assertRaises(ReviewRequired):
                        Route.estate(again,page)
                    again.send.assert_not_called()

    def test_focus_switch_after_down_keeps_action_but_an_unsent_click_is_free(self):
        for action in (('income',237,76),('repeat',810,659),('begin',1083,659)):
            for pressed in (False,True):
                with self.subTest(action=action[0],pressed=pressed):
                    r=dispatch_route()
                    r.stable.return_value=action
                    def interrupt(*args,click_attempt,**kwargs):
                        click_attempt.pressed=pressed
                        raise StaleFrame('focus switched')
                    r.send.side_effect=interrupt
                    with self.assertRaises(StaleFrame):Route.estate(r,'estate_city')
                    self.assertEqual(r.book.income_clicks,int(pressed and action[0]=='income'))
                    self.assertEqual(r.book.estate_dispatched,pressed and action[0]!='income')
                    self.assertFalse(r.book.income_confirmed)
                    self.assertEqual(r.free,0)


class EstatePress(WindowFixture):
    def test_page_change_between_mouse_move_and_press_cancels_the_click(self):
        self.enterContext(patch('daily.w',self.win))
        self.enterContext(patch('daily.hotel_handoff',return_value=None))
        self.enterContext(patch('daily.note_gesture'))
        self.enterContext(patch('actions._attack_app_state',return_value=True))
        locked=False
        @contextmanager
        def guard(*args,**kwargs):
            nonlocal locked
            self.assertFalse(locked)
            locked=True
            try:yield lambda:locked
            finally:locked=False
        self.enterContext(patch('mouse_guard.protect',side_effect=guard))
        ready=draw('estate_city','estate_icon','estate_income','home')
        popup=draw('got','dismiss')
        for bg,sync in ((False,True),(True,False),(True,True)):
            for protected in (False,True):
                for changed in (True,False):
                    with self.subTest(bg=bg,sync=sync,guard=protected,changed=changed):
                        self.focus(2 if bg else 1)
                        self.send.reset_mock()
                        self.move.reset_mock()
                        self.win.PostMessage.reset_mock()
                        self.win.GetCursorPos.return_value=(5,7)
                        route=object.__new__(Route)
                        route.h,route.shape,route.epoch=1,(720,1280),0
                        route.plan=dv.Plan(estate=True,mouse_guard=protected,cursor_sync=sync)
                        route.book=Ledger(route.plan)
                        route.reader=Mock()
                        route.valid=lambda:True
                        route.note=route.wait=Mock()
                        route.stable=Mock(side_effect=[('income',237,76),StaleFrame('next frame')])
                        def frame():
                            self.assertFalse(locked)
                            route.stamp=daily.clock()
                            moved=self.move.called or any(c.args[1]==wc.WM_MOUSEMOVE
                                                         for c in self.win.PostMessage.call_args_list)
                            return popup if changed and moved else ready
                        route.frame=frame
                        with self.assertRaises(RuntimeError):route.estate('estate_city')
                        edges=len(self.buttons()) if bg else self.send.call_count
                        self.assertEqual(edges,0 if changed else 2)
                        self.assertEqual(route.book.income_clicks,int(not changed))
                        self.assertFalse(locked)
