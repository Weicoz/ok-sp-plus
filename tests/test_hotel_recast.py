"""Offline checks with bundled interface templates and mock window input."""
import unittest
from unittest.mock import Mock,patch

import cv2
from actions import DEFAULTS
from hotel import Hotel,room,room_objective
from hotel_route import Route,same_recast_view,recast_confirm_point
from tests.test_hotel_route import draw,put
from worker import Worker


CFG=dict(DEFAULTS,hotel=True,hotel_start=True,hotel_route=True,hotel_claim=False,
         background=True,cursor_sync=True,auto_combat=False)


def page(missing=''):
    keys=('recast','recast_hint','recast_arrow','recast_ok')
    g=draw(*(k for k in keys if k!=missing))
    if missing!='light':g[645:667,1065:1103]=220
    return cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)


def observe(r,img,t,stage='cards'):
    return r.observe(img,cv2.cvtColor(img,cv2.COLOR_BGR2GRAY),stage,t)


class RecastTests(unittest.TestCase):
    def shifted(self,dy,*,hint=True,bright=True):
        g=draw('recast','recast_arrow')
        if hint:put(g,'recast_hint')
        put(g,'recast_ok',0,dy)
        if bright:g[645+dy:667+dy,1065:1103]=220
        return g,cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)

    def test_confirm_follows_button_only_with_a_stable_bright_label(self):
        for dy in (-10,-6,0,6,10):
            with self.subTest(dy=dy):
                g,img=self.shifted(dy)
                self.assertEqual(recast_confirm_point(g),(1145,659+dy))
                self.assertTrue(same_recast_view(img,img))
                r=Route()
                self.assertFalse(observe(r,img,0.).action)
                s=observe(r,img,.3)
                self.assertEqual((s.action,s.point),('click',(2290,1318+2*dy)))
                self.assertIsNone(recast_confirm_point(self.shifted(dy,bright=False)[0]))
        for dy in (-15,15):
            self.assertIsNone(recast_confirm_point(self.shifted(dy)[0]))
        self.assertIsNone(recast_confirm_point(None))
        self.assertIsNone(recast_confirm_point(g[:40,:200]))
        self.assertFalse(same_recast_view(img,None))

    def test_recast_changed_button_needs_new_pair_and_cancels_retry(self):
        a=self.shifted(-6)[1]
        b=self.shifted(6)[1]
        self.assertFalse(same_recast_view(a,b))
        r=Route()
        self.assertFalse(observe(r,a,0.).action)
        self.assertFalse(observe(r,b,.3).action)
        self.assertEqual(observe(r,b,.6).action,'click')
        r.record('click',.6)
        self.assertFalse(observe(r,a,1.).action)
        for t in (4.,4.4,5.):self.assertFalse(observe(r,b,t).action)

    def test_ocr_reclassifies_cards_but_needs_independent_recast_evidence(self):
        reader=Mock()
        g,img=self.shifted(-6,hint=False)
        with patch('hotel.room',return_value='cards'):
            reader.words.return_value=[('催化剂重塑',104,42)]
            self.assertEqual(room_objective(g,reader,img),'recast')
            self.assertIsNone(recast_confirm_point(g,reader,img))
            reader.words.return_value=[('催化剂进行重塑',695,43),('请选择1个',569,43)]
            self.assertEqual(room_objective(g,reader,img),'recast')
            self.assertEqual(recast_confirm_point(g,reader,img),(1145,653))
            self.assertTrue(same_recast_view(img,img,reader))
            reader.words.return_value=[('请选择1个催化剂进行重塑',640,43),('购买',710,43)]
            self.assertFalse(same_recast_view(img,img,reader))
            reader.words.return_value=[('请选择1个催化剂进行重塑',640,43)]
            for k in ('one','two','three'):put(g,k)
            self.assertIsNone(recast_confirm_point(g,reader,img))

    def test_missing_card_frame_cannot_authorize_selection_or_restart_recast(self):
        r=Route()
        r.background=True
        for t in (0.,.2):
            self.assertFalse(r.observe(None,None,'cards',t).action)
        img=page()
        self.assertFalse(observe(r,img,.4).action)
        self.assertEqual(observe(r,img,.6).action,'click')
        r.record('click',.6)
        self.assertFalse(r.observe(None,None,'cards',.9).action)
        for t in (4.,4.2,4.6):
            self.assertFalse(observe(r,img,t).action)

    def test_recast_without_selection_logo_and_one_delayed_retry(self):
        img=page()
        self.assertEqual(room(cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)),'recast')
        reader=Mock()
        reader.words.return_value=[]
        for bg in (False,True):
            h=Hotel()
            h.route.background=bg
            actions=[]
            for i in range(40):
                t=i*.3
                s=h.observe(img,None,reader,CFG,t)
                if s.action:
                    actions.append((s.action,t))
                    h.record(s,t)
            self.assertEqual([move for move,t in actions],['click','F'])
            self.assertEqual(h.stage,'recast')
            self.assertGreaterEqual(actions[1][1]-actions[0][1],3.)
            self.assertEqual((h.route.card_clicks,h.route.card_rounds),(0,0))
            self.assertIn('请手动检查',s.label)

    def test_recast_does_not_fall_through_to_ordinary_confirmation(self):
        for missing in ('recast','recast_hint','recast_arrow','recast_ok','light'):
            img=page(missing)
            self.assertFalse(same_recast_view(page(),img))
            r=Route()
            for t in (0,.3,.6,4.):
                self.assertFalse(observe(r,img,t).action,missing)

    def test_ocr_only_recast_title_never_confirms_or_dismisses_ordinary_cards(self):
        from hotel import CARD_TITLES,selecting
        frame=page('recast_hint')
        reader=Mock()
        reader.words.return_value=[('催化剂重塑',102,43)]
        self.assertEqual(CARD_TITLES[selecting(reader,frame)],'recast')
        route=Route()
        for t in (0,.3,.6,4.):
            self.assertFalse(observe(route,frame,t,'recast').action)
        self.assertEqual(route.card_rounds,0)

    def test_retry_rejected_if_panel_or_arrow_changed_even_during_cooldown(self):
        for gap in (1.,3.5):
            for missing in ('recast_arrow','recast_hint','light','panel'):
                with self.subTest(gap=gap,missing=missing):
                    img=page()
                    r=Route()
                    self.assertFalse(observe(r,img,0.,'recast').action)
                    s=observe(r,img,.2,'recast')
                    self.assertEqual(s.action,'click')
                    r.record(s.action,.2)
                    bad=page(missing)
                    if missing=='panel':bad[236:348,302:417]=200
                    self.assertFalse(observe(r,bad,gap,'recast').action)
                    for t in (3.8,4.2,4.6):
                        self.assertFalse(observe(r,img,t,'recast').action)

    def test_stage_change_starts_a_new_pair_and_reports_recast(self):
        from ui_guard import _hotel_button
        img=page()
        route=Route()
        self.assertFalse(observe(route,img,0.,'recast').action)
        self.assertIsNone(observe(route,img,.2,'shop'))
        self.assertFalse(observe(route,img,.4,'recast').action)
        seen=observe(route,img,.65,'recast')
        self.assertEqual(seen.action,'click')
        h=Hotel()
        h.route=route
        h.stage='recast'
        self.assertEqual(_hotel_button(h,seen),'recast')

    def test_changed_panel_and_interruption_cancel_retry(self):
        for case in ('left','right','interrupt','unknown'):
            img=page()
            r=Route()
            observe(r,img,0.)
            s=observe(r,img,.2)
            self.assertEqual(s.action,'click')
            r.record(s.action,.2)
            if case=='interrupt':r.interrupt()
            elif case=='unknown':observe(r,img,1.,'')
            else:
                x=300 if case=='left' else 800
                img[240:340,x:x+100]=180
                self.assertFalse(same_recast_view(page(),img))
            for t in (3.3,3.6,4.,7.):
                self.assertFalse(observe(r,img,t).action,case)

    def test_changed_selection_needs_two_new_frames_and_remapped_key_uses_click(self):
        r=Route()
        img=page()
        self.assertFalse(observe(r,img,0.).action)
        img[240:340,300:400]=180
        self.assertFalse(observe(r,img,.2).action)
        self.assertEqual(observe(r,img,.4).action,'click')
        r.record('click',.4)
        with patch('hotel_route.interaction_label',return_value='G'):
            self.assertFalse(observe(r,img,3.6).action)
            self.assertEqual(observe(r,img,3.8).action,'click')
            r.record('click',3.8)
            for t in (7.,7.2):self.assertFalse(observe(r,img,t).action)

    def test_worker_refreshes_before_click_and_after_waiting_for_cursor(self):
        worker=Worker()
        worker.configure(CFG.copy(),True)
        img=page()
        changed=page('light')
        checks=[]
        def dispatch(h,move,seen,cfg,*args):
            self.assertEqual(move,'click')
            checks.append(cfg['refresh']())
            return checks[-1]
        with (patch('worker.Capture') as cam,patch('worker.Vision') as vision,patch('worker.w') as win,
              patch('worker.is_game',return_value=True),patch('worker.locate',return_value=1),
              patch('worker.read_only',return_value=False),patch('worker.CLOCK',return_value=1.),
              patch('worker.Guard.observe',return_value=None),patch('worker.perform') as front,
              patch('worker.background_input',side_effect=dispatch),patch('worker.Hotel.record') as record,
              patch.object(worker.exit,'wait',side_effect=lambda _:capture.call_count>=11 or record.called)):
            vision.return_value.words.return_value=[]
            win.GetForegroundWindow.return_value=2
            win.IsWindow.return_value=True
            win.IsIconic.return_value=False
            capture=cam.return_value.grab
            capture.side_effect=[img,img,changed, img,img,img,changed, img,img,img,img]
            worker.loop()
        self.assertEqual(checks,[False,True])
        record.assert_called_once()
        front.assert_not_called()
