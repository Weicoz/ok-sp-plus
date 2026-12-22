"""Offline Red Vine route and input guards. No keyboard or cursor interaction."""
import unittest
from unittest.mock import Mock, call, patch
import cv2
import numpy as np

import actions
from daily_vision import T
from vine import Vine, VinePlan, core, stage
from vine_entry import (UI, TABLE_ICON, TABLE_TEXT, Approach, activate_entry,
                        entrance, marker, travel_target)
from vision import ANCHORS
from vine_vision import BANK


def canvas():
    return np.full((720,1280),45,np.uint8)


def paste(image,template,x,y):
    h,w=template.shape[:2]
    image[y:y+h,x:x+w]=template


def world_frame():
    g=canvas()
    for key in ('mini_h','mini_tab','mini_alt'):
        paste(g,T[key],*T['xy_'+key])
    return g


def table_prompt():
    g=world_frame()
    paste(g,cv2.resize(ANCHORS['f'],(19,19),interpolation=cv2.INTER_AREA),621,366)
    paste(g,TABLE_TEXT,706,367)
    paste(g,TABLE_ICON,675,367)
    return g


class Navigation(unittest.TestCase):
    def test_folded_world_after_hotel_needs_all_three_keycaps(self):
        from daily_vision import _KEYCAPS
        for missing in (None,'mini_h','mini_alt','mini_tab'):
            g=canvas()
            for key in ('mini_h','mini_tab','mini_alt'):
                if key!=missing:paste(g,_KEYCAPS[key],*_KEYCAPS['xy_'+key])
            self.assertEqual(entrance(g),'world' if missing is None else '')
        with patch('vine_entry.active',return_value=True):
            self.assertFalse(entrance(world_frame()))

    def test_expanded_shortcuts_with_only_one_exploration_key(self):
        from simple_combat import T as simple
        g=canvas()
        for key,x in [('esc',1225),('f1',889)]:
            h,w=simple[key].shape
            paste(g,simple[key],x-w//2,69-h//2)
        self.assertFalse(entrance(g))
        paste(g,T['mini_h'],*T['xy_mini_h'])
        self.assertEqual(entrance(g),'world')
        with patch('vine_entry.active',return_value=True):
            self.assertFalse(entrance(g))

    def test_centered_menu_requires_icon_and_label(self):
        from simple_combat import T as simple
        g=canvas()
        for key,x,y in (('menu',238,202),('gear',1039,217)):
            h,w=simple[key].shape
            paste(g,simple[key],x-w//2,y+40-h//2)
        paste(g,UI['city_icon'],205,362)
        self.assertFalse(entrance(g))
        paste(g,UI['city_menu'],271,389)
        self.assertEqual(entrance(g),'game_menu')
        from simple_combat import menu_gear,page
        self.assertEqual((page(g),menu_gear(g)),('menu',257))

    def test_text_position_wins_only_on_the_right_page(self):
        from vine_entry import card_target
        reader=Mock()
        g=canvas()
        paste(g,BANK['card'],*BANK['xy_card'])
        g[477:493,501:552:2]=235
        reader.words.return_value=[('红藤秘弈',526,485)]
        self.assertIsNone(card_target(g,reader))
        reader.words.assert_not_called()
        paste(g,BANK['menu'],*BANK['xy_menu'])
        self.assertEqual(card_target(g,reader),(526,485))
        self.assertEqual(stage(g,reader),'affairs')
        reader.words.return_value*=2
        self.assertIsNone(card_target(g,reader))
        reader.words.return_value=[('红藤秘弈',526,485)]
        g[477:493,501:552]=85
        self.assertIsNone(card_target(g,reader))

    def test_tall_screen_lettering_and_client_coordinates(self):
        from viewport import Viewport,task_frame
        from vine_entry import card_target
        from affairs import T as cafe,cafe_entry
        for source,template,x in ((BANK['menu'],BANK['card'],526),(cafe['heading'],cafe['card'],122)):
            raw=np.full((800,1280),45,np.uint8)
            paste(raw,source,69,42)
            h,w=template.shape
            paste(raw,template,x-w//2,563-h//2)
            view=Viewport.detect(raw)
            g=task_frame(view.frame(raw))
            point=card_target(g) if x==526 else cafe_entry(g)[1]
            self.assertIsNotNone(point)
            u,v=view.point(2*point[0],2*point[1])
            self.assertLessEqual(abs(u-x),1)
            self.assertLessEqual(abs(v-563),2)

    def test_challenge_waits_for_portrait_animation(self):
        g=canvas()
        for k in ('role_heading','role_next','challenge','hero','role_2'):
            paste(g,BANK[k],*BANK['xy_'+k])
        self.assertFalse(stage(g))
        paste(g,BANK['role_3'],*BANK['xy_role_3'])
        self.assertFalse(stage(g))
        paste(g,BANK['role_4'],*BANK['xy_role_4'])
        self.assertEqual(stage(g),'hero')

    def test_city_requires_heading_and_label(self):
        g=canvas()
        paste(g,UI['affairs'],609,259)
        self.assertFalse(entrance(g))
        paste(g,UI['city_title'],68,30)
        self.assertEqual(entrance(g),'city')

    def test_matching_map_destinations(self):
        g=canvas()
        paste(g,BANK['travel'],1029,640)
        paste(g,BANK['map'],939,27)
        self.assertFalse(travel_target(g))
        paste(g,UI['destination'],82,170)
        self.assertEqual(stage(g),'map')
        self.assertEqual(travel_target(g),(1073,658))
        g[0:125,850:]=0
        self.assertFalse(travel_target(g))

    def test_world_marker_and_combat(self):
        g=world_frame()
        self.assertEqual(entrance(g),'world')
        paste(g,UI['venue_far'],591,191)
        self.assertFalse(marker(g))
        paste(g,UI['far_icon'],611,155)
        self.assertEqual(marker(g),'near')
        self.assertEqual(entrance(g),'venue')
        with patch('vine_entry.active',return_value=True):
            self.assertFalse(entrance(g))
            self.assertFalse(marker(g))
        g=world_frame()
        paste(g,UI['venue_close'],415,33)
        self.assertEqual(marker(g),'near')

    def test_named_f_prompt_with_missing_or_clipped_overhead_sign(self):
        for top in (False,True):
            g=table_prompt()
            if top:paste(g,UI['venue_close'],650,9)
            self.assertEqual(marker(g),'close')
            self.assertEqual(entrance(g),'venue')
            with patch('vine_entry.active',return_value=True):
                self.assertFalse(marker(g))
            g[360:392,698:775]=45
            self.assertFalse(marker(g))
        g=table_prompt()
        g[360:392,667:703]=45
        self.assertFalse(marker(g))

    def test_click_rechecks_moving_text_and_retries_only_unchanged_source(self):
        from screen import StaleFrame
        a,b=(300,399),(300,405)
        for observations,count in (([b,b,None],1),([b,b,b,b,b],2),
                                   ([b,b,b,a],1),([b,b,StaleFrame()],1)):
            send,pause=Mock(),Mock()
            activate_entry('城中动向',a,Mock(side_effect=observations),send,pause,Mock())
            self.assertEqual(send.call_args_list,[call(b)]*count)
            self.assertGreaterEqual(pause.call_args_list[0].args[0],.45)

    def test_no_click_if_source_vanishes_or_stopped_during_settle(self):
        for pause in (Mock(),Mock(side_effect=core.AbortRequested('F8'))):
            send=Mock()
            with self.assertRaises((core.BotError,core.AbortRequested)):
                activate_entry('万能事务',(640,267),Mock(return_value=None),send,pause,Mock())
            send.assert_not_called()

    def test_absolute_walk_limit_even_if_sign_jitters(self):
        walk=Approach(stall_limit=5)
        self.assertTrue(all(walk.advance((620,y)) for y in range(200,100,-10)))
        self.assertFalse(walk.advance((620,100)))


    def test_no_input_for_disabled_or_advice(self):
        for opt in (VinePlan(auto_enter=False),VinePlan(advice=True)):
            b=Mock()
            b.stop.wait.return_value=False
            g=canvas()
            paste(g,BANK['menu'],*BANK['xy_menu'])
            paste(g,BANK['card'],*BANK['xy_card'])
            b.raw.return_value=np.repeat(g[:,:,None],3,axis=2)
            bot=Vine(b,Mock(),opt,Mock())
            bot.v.words.return_value=[]
            self.assertIn('请',bot.run())
            b.click.assert_not_called()
            b.interact.assert_not_called()
            self.assertEqual((bot.started,bot.spent),(0,0))

    def test_stuck_marker_bounds_movement(self):
        b=Mock()
        b.stop.wait.return_value=False
        bot=Vine(b,Mock(),VinePlan(),Mock())
        g=world_frame()
        paste(g,UI['venue_close'],415,33)
        bot.sample=Mock(return_value=cv2.cvtColor(g,cv2.COLOR_GRAY2BGR))
        with self.assertRaises(core.BotError):bot.approach()
        self.assertEqual([c.args for c in b.interact.call_args_list],[('near',)]*5)

    def test_slow_character_stops_on_named_prompt_and_retries_missed_f_once(self):
        b=Mock()
        b.stop.wait.return_value=False
        bot=Vine(b,Mock(),VinePlan(),Mock())
        def current():
            n=b.interact.call_count
            if n<7:
                g=world_frame()
                paste(g,UI['venue_far'],591,221-n*12)
                paste(g,UI['far_icon'],611,185-n*12)
            elif n<9:
                g=table_prompt()
            else:
                g=canvas()
                for key in ('role_heading','role_next','challenge','hero','role_2','role_3','role_4'):
                    paste(g,BANK[key],*BANK['xy_'+key])
            return cv2.cvtColor(g,cv2.COLOR_GRAY2BGR)
        bot.sample=current
        bot.approach()
        self.assertEqual(b.interact.call_args_list,[call('near')]*7+[call('F')]*2)
        b.click.assert_not_called()

    def test_menu_key_is_scoped_to_vine_navigation(self):
        with patch.object(actions,'w') as w,patch.object(actions,'win32process'), \
             patch.object(actions,'is_game',return_value=True),patch.object(actions,'send') as send, \
             patch.object(actions,'down',return_value=False):
            w.GetClientRect.return_value=(0,0,1280,800)
            w.GetForegroundWindow.return_value=7
            w.IsIconic.return_value=False
            def invoke(fn,**opts):
                return fn(7,'menu',None,dict(background=True,**opts),lambda:True,(800,1280))
            self.assertFalse(invoke(actions.perform))
            self.assertTrue(invoke(actions.perform,vine_entry=True))
            self.assertEqual([c.args for c in send.call_args_list],[('menu',False),('menu',True)])
            w.GetForegroundWindow.return_value=8
            self.assertFalse(invoke(actions.background_input))
            self.assertTrue(invoke(actions.background_input,vine_entry=True))
            self.assertEqual([(c.args[1],c.args[2]) for c in w.PostMessage.call_args_list
                              if c.args[1] in (256,257)],[(256,27),(257,27)])
            self.assertEqual(send.call_count,2)

    def test_stop_before_menu(self):
        bot=Vine(Mock(),Mock(),VinePlan(),Mock())
        bot.b.stop.wait.return_value=True
        with self.assertRaises(core.AbortRequested):bot.run()
        bot.b.interact.assert_not_called()
        bot.b.click.assert_not_called()
