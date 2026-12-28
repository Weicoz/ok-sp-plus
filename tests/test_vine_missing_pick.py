"""Offline action recovery when one intended card lift was suppressed."""
from itertools import count
from unittest import TestCase
from unittest.mock import Mock, patch

from tests.test_vine_takeover import raise_card, screen
from vine import Vine, VinePlan, core, gray
from vine_rules import Choice
from vine_vision import lifted


class MissingPickBot(Vine):
    def __init__(self,cards,nums,frame):
        self.cards=cards
        self.nums=nums
        self.frame=frame
        self.clicks=[]
        self.log=[]
        self.on_click=None
        reader=Mock()
        reader.words.return_value=[]
        super().__init__(Mock(),self.log.append,VinePlan(),reader)
        self.round=nums[0]
        self.b.deadline=1200.
        self.b.payment_check=None
        self.running=True

    def sample(self):
        return self.frame

    def pause(self,t):
        pass

    def click(self,x,y,delay=.19,**kwargs):
        self.clicks.append((x,y))
        if self.on_click:
            self.on_click(x,y)
        return None


class MissingPickTests(TestCase):
    cards=('9Y','2Y','2B','3Y','3R','6G','7R','8B')
    target=(1,2,3,4)
    nums=(2,0,225,4,4,12)

    def setUp(self):
        self.clock=Mock()
        self.clock.monotonic.side_effect=count(0,.2)
        self.enterContext(patch('vine.time',self.clock))
        self.read_patch=self.enterContext(patch('vine.read_hand',
                                                side_effect=lambda a,**kw:self.cards))
        self.enterContext(patch('vine.counters',return_value=self.nums))
        self.enterContext(patch('vine.quill_marks',return_value={}))
        self.enterContext(patch('vine.stamps',return_value={}))
        self.enterContext(patch('vine.informants',return_value=()))
        self.enterContext(patch('vine.plan',
                                return_value=('',Choice('双发',self.target,164))))

    def table(self,*picked):
        a=screen('table','wax','hand8','play')
        for j in picked:
            raise_card(a,j)
        self.assertEqual(lifted(gray(a)),tuple(picked))
        return a

    def bot(self,frame,preview):
        b=MissingPickBot(self.cards,self.nums,frame)
        self.enterContext(patch('vine.preview',side_effect=preview))
        return b

    def preview_by_lift(self,mapping):
        return lambda v,img:mapping.get(tuple(lifted(gray(img))),'')

    def test_missing_fourth_pick_is_rechecked_once_then_submitted(self):
        wrong=self.table(1,2,4)
        corrected=self.table(1,2,3,4)
        b=self.bot(wrong,self.preview_by_lift({(1,2,4):'成对',(1,2,3,4):'双发'}))
        original=b.set_selection
        calls=[]
        def select(cards,chosen,goal):
            calls.append((chosen,goal))
            if len(calls)==1:
                return wrong
            return original(cards,chosen,goal)
        def click(x,y):
            if (x,y)!=(817,462):
                b.frame=corrected
        b.on_click=click
        with patch.object(b,'set_selection',side_effect=select):
            b.play(wrong)
        self.assertEqual(calls,[((),(1,2,3,4)),((1,2,4),(1,2,3,4))])
        self.assertEqual(len(b.clicks),2)
        self.assertEqual(b.clicks[-1],(817,462))
        self.assertTrue(any('已确认少选第 4 张' in note for note in b.log),b.log)
        self.assertTrue(any('已补选一次并核实牌型预览为「双发」' in note for note in b.log),b.log)

    def test_after_one_repair_a_persistent_wrong_preview_is_not_submitted(self):
        wrong=self.table(1,2,4)
        corrected=self.table(1,2,3,4)
        b=self.bot(wrong,lambda v,img:'成对')
        original=b.set_selection
        calls=[]
        def select(cards,chosen,goal):
            calls.append((chosen,goal))
            if len(calls)==1:
                return wrong
            return original(cards,chosen,goal)
        b.on_click=lambda x,y:setattr(b,'frame',corrected) if (x,y)!=(817,462) else None
        with patch.object(b,'set_selection',side_effect=select):
            with self.assertRaisesRegex(core.BotError,'纠偏后牌型预览仍与目标不符'):
                b.play(wrong)
        self.assertEqual(len(calls),2)
        self.assertNotIn((817,462),b.clicks)
        self.assertTrue(any('已补选一次' in note and '仍与目标' in note for note in b.log),b.log)

    def test_transient_frames_do_not_trigger_blind_pick(self):
        wrong=self.table(1,2,4)
        corrected=self.table(1,2,3,4)
        values=iter(['成对','','','成对','成对','双发'])
        def preview(v,img):
            return next(values,'双发')
        b=self.bot(wrong,preview)
        original=b.set_selection
        calls=[]
        def select(cards,chosen,goal):
            calls.append((chosen,goal))
            if len(calls)==1:
                return wrong
            return original(cards,chosen,goal)
        b.on_click=lambda x,y:setattr(b,'frame',corrected) if (x,y)!=(817,462) else None
        with patch.object(b,'set_selection',side_effect=select):
            b.play(wrong)
        self.assertEqual(calls,[((),(1,2,3,4)),((1,2,4),(1,2,3,4))])
        self.assertEqual(b.clicks[-1],(817,462))
        self.assertEqual(b.clicks.count((817,462)),1)

    def assert_refuses_without_pick(self,frame,preview,message):
        b=self.bot(frame,preview)
        calls=[]
        def select(cards,chosen,goal):
            calls.append((chosen,goal))
            return frame
        with patch.object(b,'set_selection',side_effect=select):
            with self.assertRaisesRegex(core.BotError,'未补选|未出牌'):
                b.play(frame)
        self.assertEqual(len(calls),1)
        self.assertFalse(b.clicks)
        self.assertTrue(any(message in note for note in b.log),b.log)

    def test_empty_selection_is_not_supplemented(self):
        self.assert_refuses_without_pick(self.table(),lambda v,img:'成对','空')

    def test_multi_select_or_extra_card_is_not_supplemented(self):
        self.assert_refuses_without_pick(self.table(0,1,2,4),lambda v,img:'成对','多选')

    def test_more_than_one_missing_card_is_not_supplemented(self):
        self.assert_refuses_without_pick(self.table(1,2),lambda v,img:'成对','不是恰好一张')

    def test_preview_matching_selected_pattern_but_contradicting_target_is_not_guessed(self):
        self.assert_refuses_without_pick(self.table(1,2,4),lambda v,img:'连环','矛盾')

    def test_preview_already_matching_target_never_supplements(self):
        wrong=self.table(1,2,4)
        calls=count(1)
        def preview(v,img):
            return '成对' if next(calls)==1 else '双发'
        self.assert_refuses_without_pick(wrong,preview,'预览已对')

    def test_changed_hand_blocks_supplement(self):
        wrong=self.table(1,2,4)
        changed=('KY',)+self.cards[1:]
        raise_card_hand={'changed':False}
        def read(a,**kw):
            return changed if raise_card_hand['changed'] else self.cards
        self.read_patch.side_effect=read
        b=self.bot(wrong,lambda v,img:'成对')
        calls=[]
        def select(cards,chosen,goal):
            calls.append((chosen,goal))
            raise_card_hand['changed']=True
            return wrong
        with patch.object(b,'set_selection',side_effect=select):
            with self.assertRaisesRegex(core.BotError,'未补选|未出牌'):
                b.play(wrong)
        self.assertEqual(len(calls),1)
        self.assertFalse(b.clicks)
        self.assertTrue(any('手牌变化' in note for note in b.log),b.log)
