"""Client geometry, recognition and input without sending real mouse events."""
import unittest
from unittest.mock import Mock, patch
import numpy as np
import cv2
import actions
import entry
from daily_vision import T, navigation
from vision import Seen
from viewport import Viewport, client_point, task_frame


class Geometry(unittest.TestCase):
    def test_native_identity_and_invalid_sizes(self):
        for w,h in [(1280,720),(1366,768),(1920,1080),(2560,1440),(3840,2160)]:
            img=np.zeros((h,w),np.uint8)
            view=Viewport.detect(img)
            self.assertIs(view.frame(img),img)
            self.assertEqual(view.point(1280,720),(w//2,h//2))
        for shape in [(800,1080),(700,1280),(1500,1280),(720,3000)]:
            with self.assertRaises(ValueError):
                Viewport.detect(np.zeros(shape,np.uint8))

    def test_world_and_corner_positions(self):
        image=np.full((800,1280,3),55,np.uint8)
        for key in ('mini_h','mini_alt','mini_tab'):
            x,y=T['xy_'+key]
            if key=='mini_tab':y+=80
            h,w=T[key].shape
            image[y:y+h,x:x+w]=T[key][:,:,None]
        for w,h in [(1280,800),(1440,900),(1680,1050),(1920,1200),(2560,1600)]:
            img=cv2.resize(image,(w,h))
            view=Viewport.detect(img)
            self.assertEqual(view.point(1280,720),(w//2,h//2))
            self.assertEqual(view.point(1280,0),(w//2,0))
            self.assertEqual(view.point(1280,1360),(w//2,round(h-w/32)))
            self.assertEqual(entry.recognize(img,False,Mock()).kind,'world')
            self.assertEqual(navigation(task_frame(view.frame(img))),'world')

    def test_bars_require_both_edges_and_visible_content(self):
        for w,h,dx,dy in [(1280,800,0,40),(2560,1600,0,80),(3440,1440,440,0)]:
            img=np.zeros((h,w),np.uint8)
            self.assertNotEqual(len(Viewport.detect(img).logical),2)
            img[dy:h-dy,dx:w-dx]=100
            view=Viewport.detect(img)
            self.assertEqual(view.point(0,0),(dx,dy))
            self.assertTrue(np.all(view.frame(img)==100))
            img[:h-dy,:w-dx]=100
            self.assertNotEqual(len(Viewport.detect(img).logical),2)
            with self.assertRaises(ValueError):
                view.frame(img[:-1])

    def test_automatic_clicks_follow_recognition_in_all_bands(self):
        for w,h in [(1280,800),(1600,1200),(2560,1600),(2560,1080),(3440,1440)]:
            img=np.full((h,w),15,np.uint8)
            view=Viewport.detect(img)
            for x,y in [(40,40),(700,610),(1280,720),(1900,908),(2400,1360)]:
                img.fill(15)
                px,py=view.point(x,y)
                img[py-4:py+5,px-4:px+5]=240
                logical=view.frame(img)
                lx,ly=round(x*logical.shape[1]/2560),round(y*logical.shape[0]/1440)
                self.assertGreater(logical[ly,lx],150)

    def test_mapped_foreground_and_background(self):
        view=Viewport.detect(np.full((800,1280),100,np.uint8))
        seen=Seen('测试','click',(2400,1382))
        with patch.object(actions,'w') as w, patch.object(actions,'win32api') as api, \
             patch.object(actions,'win32process'), patch.object(actions,'down',return_value=False), \
             patch.object(actions,'is_game',return_value=True), patch.object(actions,'send') as send:
            w.GetClientRect.return_value=(0,0,1280,800)
            w.GetForegroundWindow.return_value=8
            w.WindowFromPoint.return_value=8
            w.ClientToScreen.side_effect=lambda h,p:p
            w.GetCursorPos.return_value=(1200,771)
            w.IsIconic.return_value=False
            self.assertTrue(actions.perform(8,'click',seen,{},lambda:True,view))
            api.SetCursorPos.assert_called_once_with((1200,771))
            w.GetForegroundWindow.return_value=9
            self.assertTrue(actions.background_input(8,'click',seen,{'background':True},lambda:True,view))
            w.PostMessage.assert_any_call(8,actions.wc.WM_LBUTTONDOWN,1,(771<<16)|1200)
            w.GetClientRect.return_value=(0,0,1280,720)
            self.assertFalse(actions.background_input(8,'click',seen,{'background':True},lambda:True,view))
            w.GetForegroundWindow.return_value=8
            send.reset_mock()
            self.assertFalse(actions.perform(8,'click',seen,{},lambda:True,view))
            send.assert_not_called()

    def test_launcher_keeps_raw_dialog_scaling(self):
        self.assertEqual(client_point((363,555,3),(1280,720)),(278,182))
