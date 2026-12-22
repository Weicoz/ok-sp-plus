"""New 3/3 red-vine character page: per-character progress, arrow switching, role 05."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from spcoffee.coffee_bot import BotError
from vine import stage
from vine_route import (BANK, actor, current_from_cards, next_portrait,
                        overview, progress, _visible_roles)
from vine_vision import BANK as HUD
from vine_route import start_next


def paste(g,key,x,y):
    t=HUD[key]
    h,w=t.shape
    g[y:y+h,x:x+w]=t


def new_hero(roles=(3,4,5)):
    g=np.zeros((720,1280),np.uint8)
    for key in ('role_heading','role_next','challenge'):
        paste(g,key,*HUD['xy_'+key])
    for number,pos in ((3,(762,80)),(4,(911,109)),(5,(1061,80))):
        if number in roles:paste(g,'role_'+str(number),*pos)
    return g


class FakeReader:
    def __init__(self,actor_words=(),progress_words=()):
        self.actor_words=list(actor_words)
        self.progress_words=list(progress_words)
        self.calls=[]
    def words(self,a,x1,y1,x2,y2,q,scale):
        self.calls.append((x1,y1,x2,y2,q,scale))
        if (x1,y1,x2,y2)==(72,178,190,296):return self.actor_words
        if (x1,y1,x2,y2)==(1040,642,1210,686):return self.progress_words
        return []


class ProgressRecognition(unittest.TestCase):
    def test_role_5_template_and_per_character_fallback(self):
        self.assertIn('role_5',BANK)
        self.assertIn('xy_role_5',BANK)
        g=new_hero()
        self.assertEqual(current_from_cards(g),2)
        self.assertEqual(sorted(n for n,_,_ in _visible_roles(g)),[3,4,5])
        # Current 04 has only role 05 visible on the right.
        self.assertEqual(current_from_cards(new_hero(roles=(5,))),4)

    def test_overview_accepts_new_3_progress_and_garbled_ocr(self):
        g=new_hero()
        r=FakeReader(actor_words=[('02',100,200)],progress_words=[('已通关0/3',1122,660)])
        self.assertEqual(overview(r,np.repeat(g[:,:,None],3,2),g),(2,0,3))
        r=FakeReader(progress_words=[('已通）2/3',1122,660)])
        # Actor OCR missed 02: fall back to the visible role cards.
        self.assertEqual(overview(r,np.repeat(g[:,:,None],3,2),g),(2,2,3))

    def test_old_8_progress_remains_supported(self):
        g=new_hero(roles=())
        r=FakeReader(actor_words=[('01',100,200)],progress_words=[('已通关4/8',1122,660)])
        self.assertEqual(overview(r,np.repeat(g[:,:,None],3,2),g),(1,4,8))

    def test_actor_accepts_05(self):
        g=new_hero(roles=())
        r=FakeReader(actor_words=[('05',100,200)])
        self.assertEqual(actor(r,np.repeat(g[:,:,None],3,2),g,True),5)

    def test_start_template_is_recognized_without_old_page_chrome(self):
        g=np.zeros((720,1280),np.uint8)
        paste(g,'start',*HUD['xy_start'])
        self.assertEqual(stage(g),'start')


class FakeBot:
    def __init__(self,pages,current_level=None):
        self.pages=list(pages); self.i=0
        self.clicks=[]; self.reports=[]
        self.v=Mock(); self.opt=SimpleNamespace()
        self.current_level=current_level; self.difficulty=None
    def wait(self,probe,reason,timeout=5,stable=2):
        while self.pages:
            page=self.pages.pop(0)
            result=probe(None,page)
            if result:return result,page
        raise BotError(reason)
    def click(self,x,y,delay=0):self.clicks.append((x,y))
    def report(self,text):self.reports.append(text)
    def sample(self):return None


def hero(number,cleared,total=3):
    return {'kind':'hero','overview':(number,cleared,total),
            'matches':{'challenge'}}


def start():
    return {'kind':'start','matches':{'start'}}


class AdvanceFlow(unittest.TestCase):
    def run_flow(self,pages,current_level=None):
        bot=FakeBot(pages,current_level)
        with patch('vine_route.overview',side_effect=lambda r,a,g,hint=None:g.get('overview')), \
             patch('vine_route.character_page',side_effect=lambda g:g.get('kind')=='hero'), \
             patch('vine_route.match',side_effect=lambda g,key,*a,**k:key in g.get('matches',())):
            result=start_next(bot,'hero',stage,lambda g:None)
        return bot,result

    def test_character_done_uses_arrow_then_challenge_and_start(self):
        bot,result=self.run_flow([hero(2,3),hero(3,0),hero(3,0),start(),start()])
        self.assertTrue(result)
        self.assertEqual(bot.clicks,[(1232,355),(1107,632),(1118,660)])
        self.assertEqual(bot.current_level,(3,0))
        self.assertEqual(bot.difficulty,0)
        self.assertTrue(any('切换到角色 03' in r for r in bot.reports))
        self.assertTrue(any('已通关 0/3' in r for r in bot.reports))

    def test_skips_already_completed_next_characters(self):
        bot,result=self.run_flow([hero(2,3),hero(3,3),hero(4,0),hero(4,0),start(),start()])
        self.assertTrue(result)
        self.assertEqual(bot.clicks[:2],[(1232,355),(1232,355)])
        self.assertEqual(bot.current_level,(4,0))
        self.assertTrue(any('切换到角色 04' in r for r in bot.reports))

    def test_locked_next_character_returns_false(self):
        bot=FakeBot([hero(2,3)])
        with patch('vine_route.overview',side_effect=lambda r,a,g,hint=None:g.get('overview')), \
             patch('vine_route._locked_text',return_value=True):
            result=start_next(bot,'hero',stage,lambda g:None)
        self.assertFalse(result)
        self.assertEqual(bot.clicks,[(1232,355)])

    def test_switches_after_one_ignored_arrow_click(self):
        class FlakyArrow(FakeBot):
            failed=False
            def wait(self,probe,reason,timeout=5,stable=2):
                if reason=='未确认下一个角色' and not self.failed:
                    self.failed=True
                    raise BotError(reason)
                return super().wait(probe,reason,timeout,stable)
        bot=FlakyArrow([hero(2,3),hero(3,0),hero(3,0),start(),start()])
        bot.v.words.return_value=[]
        with patch('vine_route.overview',side_effect=lambda r,a,g,hint=None:g.get('overview')), \
             patch('vine_route.character_page',side_effect=lambda g:g.get('kind')=='hero'), \
             patch('vine_route.match',side_effect=lambda g,key,*a,**k:key in g.get('matches',())):
            result=start_next(bot,'hero',stage,lambda g:None)
        self.assertTrue(result)
        self.assertEqual(bot.clicks[:3],[(1232,355),(1232,355),(1107,632)])
        self.assertTrue(any('右箭头未生效' in r for r in bot.reports))

    def test_character_below_target_starts_without_switching(self):
        bot,result=self.run_flow([hero(2,0),hero(2,0),start(),start()])
        self.assertTrue(result)
        self.assertEqual(bot.clicks,[(1107,632),(1118,660)])
        self.assertEqual(bot.current_level,(2,0))

class OldEightLevelCompatibility(unittest.TestCase):
    def test_old_progress_still_selects_the_next_level(self):
        bot=FakeBot([hero(1,4,8),'start-page','start-page'])
        with patch('vine_route.overview',return_value=(1,4,8)), \
             patch('vine_route.actor',return_value=1), \
             patch('vine_route.cleared',return_value=4), \
             patch('vine_route.locked',return_value=False):
            result=start_next(bot,'hero',stage,lambda g:4 if g=='start-page' else None)
        self.assertTrue(result)
        self.assertEqual(bot.clicks,[(1107,632),(1118,660)])
        self.assertEqual(bot.current_level,(1,4))
        self.assertEqual(bot.difficulty,4)


if __name__=='__main__':
    unittest.main()
