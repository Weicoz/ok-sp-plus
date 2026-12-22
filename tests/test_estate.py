"""Daily estate dispatch tests. Device input is mocked throughout."""
import unittest
from unittest.mock import Mock,patch,call
import cv2
import numpy as np
import daily_vision as dv
from daily import Ledger,Route


def draw(*keys):
    g=np.zeros((720,1280),np.uint8)
    for key in keys:
        x,y=dv.T['xy_'+key]
        t=dv.T[key]
        h,w=t.shape
        g[y:y+h,x:x+w]=t
    return cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)


class EstateTest(unittest.TestCase):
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

    def test_timed_income_precedes_right_side_and_is_not_retried(self):
        a=draw('estate_city','estate_bright_home','estate_income','estate_done')
        self.assertEqual(dv.navigation(a),'estate_city')
        self.assertEqual(dv.estate_action(a,Mock()),('income',237,76))
        self.assertEqual(dv.estate_action(a,Mock(),income_pending=True),('open',1225,110))
        self.assertIsNone(dv.estate_action(draw('estate_income','estate_city','estate_bright_home'),Mock()))
        self.assertIsNone(dv.estate_action(draw('got','dismiss'),Mock()))
        r=Mock(free=0)
        busy=draw('estate_title','estate_tab','home','estate_recall')
        busy[87:111,44:72]=200
        images=iter([a,draw('got','dismiss'),a,busy])
        r.stable.side_effect=lambda read,*args,**kw:read(next(images))
        Route.estate(r,'estate_city')
        self.assertEqual([c.args[1] for c in r.send.call_args_list],[(237,76),(640,661),(1225,110)])
        self.assertEqual(r.free,1)

    def test_direct_report_button_and_verification(self):
        r=Mock(free=0)
        r.reader.words.return_value=[('滨河公园',394,206)]
        report=draw('estate_report','estate_close','estate_again')
        city=draw('estate_city','estate_icon','estate_income','home')
        busy=draw('estate_title','estate_tab','home','estate_recall')
        busy[87:111,44:72]=200
        self.assertIsNone(dv.estate_action(draw('estate_report','estate_close'),r.reader))
        self.assertIsNone(dv.estate_action(report,r.reader,started=True))
        images=iter([report,city,busy])
        r.stable.side_effect=lambda read,*args,**kw:read(next(images))
        Route.estate(r,'estate_report')
        self.assertEqual([c.args[1] for c in r.send.call_args_list],[(810,659),(1225,110)])
        r.home.assert_called_once()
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
        r=Mock(free=0)
        r.reader.words.side_effect=[[('一键领取',1134,666)],[],[('再次派遣',864,642)],[]]
        frames=iter((overview,receipt,draw('estate_title','estate_tab','home','estate_recall')))
        def stable(read,*_,**kw):
            a=next(frames)
            a[87:111,44:72]=199
            return read(a)
        r.stable.side_effect=stable
        Route.estate(r,'estate_list')
        self.assertEqual(r.free,1)
        self.assertEqual(r.send.call_args_list,[call('click',(1134,666),.38),call('click',(864,642),.38)])
        r.home.assert_called_once()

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
        r=Mock(free=0)
        def stable(read,*_,**kw):
            action=read(None)
            if not action:raise RuntimeError('no new state')
            return action
        r.stable.side_effect=stable
        with patch('daily.dv.estate_action',return_value=('collect',1128,210)):
            with self.assertRaises(RuntimeError):Route.estate(r,'estate_list')
        r.send.assert_called_once()
        self.assertEqual(r.free,0)
