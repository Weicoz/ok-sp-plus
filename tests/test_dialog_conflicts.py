"""Offline mixed-panel OCR. No game, input, claim, or purchase is made."""
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

import actions
import daily_vision as dv
import entry
import game_text
import onboarding
import vision
from tests import test_daily, test_entry


UPDATES=(test_entry.UPDATE,
         [('Notice',640,260),('Update completed. Please restart the game.',640,355),('Confirm',640,475)])
PASSES=(('获得道具','确认'),('Items Obtained','Confirm'))
SKIP=[('是否跳过当前剧情？',1200,600),('取消',1000,900),('确定',1500,900)]
SUMMARY=[('剧情梗概',1280,620),('继续观看',890,1125),('跳过剧情',1670,1125)]
COSTS=('提交订单','确认交易','交易中','金额30','20元','USD 10','30 EUR','使用门票','使用代币',
       'Use your Energy','Use Ticket','扣减30','Energy −30','体力 -10','Checkout')
OTHER=('验证码','账号登录','同意协议','删除角色','重置账号','重新挑战','退出游戏','不可撤销')
RESTART=('更新已完成，请重新启动游戏','Update completed. Please restart the game.')


def receipt(title,button,body):
    return [[(title,640,156)],body+[(button,751,651)],[(button,751,651)]]


class MixedPanels(TestCase):
    def test_monthly_and_login_receipts_veto_unrelated_actions_and_charges(self):
        days=('剩余天数：20天',640,195)
        cards=([days,('点击领取',640,560)],[days,('点击空白区域关闭',640,565)],[(entry.CONTINUE,640,600)])
        for rows in cards:
            for danger in COSTS+OTHER+RESTART+('跳过剧情','Skip Story'):
                with self.subTest(action=rows[-1][0],warning=danger):
                    self.assertFalse(entry.classify(rows+[(danger,325,313)]).point)
            for title in ('登录奖励','每日登录奖励','月卡奖励','获得道具'):
                self.assertTrue(entry.classify(rows+[(title,641,260),('精力 +10',630,310)]).point)
        self.assertFalse(entry.classify([('扣减 30',360,244)],reward=(640,600)).point)

    def test_update_checks_payment_or_other_page_in_either_ocr_pass(self):
        for rows in UPDATES:
            self.assertEqual(entry.classify(rows).kind,'confirm')
            for risk in COSTS+OTHER+('获得道具','Items Obtained','跳过剧情','Skip Story','Skip the current story?'):
                with self.subTest(title=rows[0][0],warning=risk):
                    for x,y in ((612,385),(232,543)):
                        mixed=rows+[(risk,x,y)]
                        self.assertTrue(game_text.update_conflict(mixed))
                        self.assertFalse(entry.classify(mixed).point)

    def test_second_restart_message_cannot_reuse_the_first_confirm_button(self):
        for rows in UPDATES:
            for text in RESTART:
                self.assertFalse(entry.classify(rows+[(text,640,551)]).point)

    def test_late_warning_cancels_update_retry_and_initial_warning_blocks_first_click(self):
        img=np.zeros((720,1280,3),np.uint8)
        reader=Mock()
        run=test_entry.TestEntry().replay
        clean=entry.classify(test_entry.UPDATE)
        world=[(11,entry.Cue('world'))]*12
        with patch.object(entry,'page',return_value=None),patch.object(entry,'reward_label',return_value=((),0)), \
                patch.object(dv,'world_key',return_value=False):
            for extra in ([],[('USD 10',210,550)],[('Use your Energy',212,550)],
                          [('体力 -10',202,551)],[('Items Obtained',234,541)],[('跳过剧情',212,550)]):
                with self.subTest(extra=extra):
                    reader.words.side_effect=[test_entry.UPDATE,test_entry.UPDATE+extra]
                    fresh=entry.recognize(img,False,reader)
                    for initial in (fresh,clean):
                        trace=[(10,initial)]*4+[(10,fresh)]*10+world
                        _,events,launches=run(trace,background=True)
                        self.assertEqual(launches,0)
                        self.assertEqual(len(events),int(initial==clean) if extra else 2)

    def test_pass_verifies_body_in_both_languages_before_and_after_claim(self):
        for title,button in PASSES:
            for risk in COSTS+OTHER+RESTART+('确认订单','跳过剧情','Skip Story','Skip the current story?'):
                with self.subTest(title=title,warning=risk):
                    rows=receipt(title,button,[(risk,640,334)])
                    route=test_daily.BattlePass().route()
                    route.reader.words.side_effect=rows*2
                    self.assertEqual(dv.pass_reward_dialog(None,route.reader),())
                    route.frame=Mock(return_value=None)
                    route.shape,route.epoch=(1280,720),1
                    route.page.return_value=('pass_receipt',(751,651))
                    with self.assertRaisesRegex(RuntimeError,'行令回执已变化'):
                        route.pass_finish('pass_track')
                    route.click.assert_not_called()
                    self.assertEqual(route.free,0)

    def test_story_rejects_unsafe_or_competing_prompts_even_after_a_skip(self):
        guide=dict(actions.DEFAULTS,quest=True,onboarding=True)
        for risk in COSTS+OTHER+RESTART+('获得道具','Items Obtained','是否继续','是否跳过当前剧情？'):
            with self.subTest(warning=risk):
                more=[(risk,1200,689)]
                for wide,mid in ((SKIP,SKIP+more),(SKIP+more,SKIP)):
                    seen=vision.story(wide,[],mid,guide,True)
                    self.assertFalse(seen.action)
                    self.assertFalse(onboarding.safe_story(seen,True,True))
                self.assertIsNone(vision.story_summary(SUMMARY+more,guide))

    def test_split_and_reordered_costs_do_not_become_positive_item_counts(self):
        for left,right in (('订','单'),('交易','中'),('Use your','Energy'),('USD','10'),('精力 −','30')):
            with self.subTest(left=left):
                # Exercise both an overlapping second message and a separate
                # physical line outside the high-resolution update crop.
                for y in (352,540):
                    more=[(right,667,y+2),('A',642,580),(left,606,y)]
                    self.assertFalse(entry.classify(test_entry.UPDATE+more).point)
                    reader=Mock()
                    reader.words.side_effect=receipt(*PASSES[0],more)
                    self.assertEqual(dv.pass_reward_dialog(None,reader),())
                    self.assertFalse(vision.story(more,[],SKIP,actions.DEFAULTS,True).action)

    def test_positive_quantities_and_known_controls_survive(self):
        self.assertFalse(onboarding.risk('前往交易中心'))
        for title,button in PASSES:
            for label in ('体力 ×30','精力 +10','Stamina x30','Energy +10','Crystals ×50',
                          'Energy','门票','门票 ×2','30','代币','金币 ×10'):
                reader=Mock()
                reader.words.side_effect=receipt(title,button,[(label,600,350)])
                self.assertEqual(dv.pass_reward_dialog(None,reader),(751,651),label)
        cfg=dict(actions.DEFAULTS,quest=True,onboarding=True)
        for rows in UPDATES:
            self.assertEqual(entry.classify(rows+[('版本 1.0.0.36',140,670)]).kind,'confirm')
        self.assertEqual(vision.story(SKIP,[],SKIP,cfg,True).action,'confirm')
        self.assertEqual(vision.story_summary(SUMMARY,cfg),(1670,1125))
        self.assertEqual(vision.story([('Skip Story',2410,90)],[],[],cfg,False).action,'skip')
        english=[('Story Summary',1280,620),('Continue Watching',890,1125),('Skip Story',1670,1125)]
        self.assertEqual(vision.story_summary(english,cfg),(1670,1125))
