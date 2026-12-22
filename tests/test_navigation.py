"""Navigation must not launch tasks or install an older version."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import app
from update_ui import VERSION


class Navigation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=app.QApplication.instance() or app.QApplication([])

    def setUp(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        (root/'settings-standard.json').write_text('{"hotel": true, "quest": true}',encoding='utf-8')
        self.enterContext(patch('app.CONFIG',root))
        self.enterContext(patch('app.Worker.loop'))
        self.enterContext(patch('app.locate',return_value=0))
        self.enterContext(patch('app.read_only',return_value=False))
        self.p=p=app.Panel()
        p.timer.stop()
        p.window_monitor.stop()
        p.setAttribute(app.Qt.WA_DontShowOnScreen)
        self.addCleanup(p.close)
        p.show()
        self.qt.processEvents()

    def test_toolbar_preserves_full_messages_and_accepts_hover(self):
        p=self.p
        message='等待界面响应 · '*15+'请手动关闭详情页 [vine.py:630 wait_stable]'
        with patch.object(p.coffee,'start'):
            for key,prefix in (('coffee','工坊'),('vine','红藤')):
                p.tasks.actions[key].click()
                p.coffee_note(message)
                self.qt.processEvents()
                self.assertEqual(p.summary.text(),prefix+' · '+message)
                self.assertEqual(p.summary.toolTip(),p.summary.text())
                self.assertIs(p.childAt(p.summary.mapTo(p,p.summary.rect().center())),p.summary)
                p.coffee_done('已停止')
        p.halt(message)
        self.assertEqual(p.summary.toolTip(),message)

    def test_manual_task_timer_resets_and_uses_elapsed_time(self):
        p=self.p
        self.assertTrue(p.elapsed_label.isHidden())
        with patch.object(p.coffee,'start'),patch('app.time.monotonic',return_value=100) as clock:
            p.brew.click()
            self.assertEqual(p.elapsed_label.text(),'00:00')
            self.assertIn('咖啡工坊',p.elapsed_label.toolTip())
            clock.return_value+=3662
            p.refresh_window()
            self.assertEqual(p.elapsed_label.text(),'01:01:02')
            self.assertTrue(p.queue_pill.isHidden())
            p.coffee_done('已停止')
            self.assertTrue(p.elapsed_label.isHidden())
            p.vine_go.click()
            self.assertIn('红藤秘弈',p.elapsed_label.toolTip())
            self.assertEqual(p.elapsed_label.text(),'00:00')
            p.coffee_done('已停止')

    def test_task_icons_match_stop_pause_and_return_to_idle(self):
        from panel_kit import RunIcon,Icon,colors
        p=self.p
        self.assertIs(p.power_icon.symbol,RunIcon.POWER)
        p.running=True
        p.refresh_power()
        self.assertIs(p.power_icon.symbol,RunIcon.PAUSE)
        p.running=False
        p.refresh_power()
        p.cafe_claim.setChecked(True)
        self.assertIs(p.tasks.quick['coffee'].symbol,Icon.VIEW)
        with patch.object(p.daily,'begin',return_value=True),patch.object(p.coffee,'start'):
            for key in ('coffee','vine','daily','hotel'):
                with self.subTest(task=key):
                    action=p.tasks.actions[key]
                    quick=p.tasks.quick[key]
                    idle=quick.symbol
                    self.assertIs(action.symbol,RunIcon.PLAY)
                    action.click()
                    self.qt.processEvents()
                    self.assertIn('停止',action.text())
                    self.assertIs(action.symbol,RunIcon.STOP)
                    self.assertIs(quick.symbol,RunIcon.STOP)
                    self.assertIs(p.power_icon.symbol,RunIcon.STOP)
                    self.assertEqual(p.power_text.palette().windowText().color().name(),colors()['danger'])
                    for other,button in p.tasks.quick.items():
                        if other!=key:self.assertIsNot(button.symbol,RunIcon.STOP)
                    quick.click()
                    if key=='daily':p.entry_done('日常已停止')
                    elif key!='hotel':p.coffee_done('已停止')
                    self.assertIs(action.symbol,RunIcon.PLAY)
                    self.assertIs(quick.symbol,idle)
                    self.assertIs(p.power_icon.symbol,RunIcon.POWER)
                    self.assertEqual(p.power_text.palette().windowText().color().name(),'#ffffff')

    def test_window_controls_are_available_without_sidebar_shortcut(self):
        p=self.p
        titles=[button.accessibleName() for button in p.nav_buttons]
        self.assertNotIn('窗口设置',titles)
        self.assertEqual(titles.count('窗口采集'),1)
        p.links['capture'].click()
        self.assertIs(p.content.currentWidget(),p.pages['capture'])
        from panel_kit import Button
        with patch.object(p.window_panel,'open_panel') as show:
            p.capture_link.click()
            show.assert_called_once_with()
            show.reset_mock()
            p.links['settings'].click()
            next(b for b in p.pages['settings'].findChildren(Button) if b.text()=='窗口设置').click()
            show.assert_called_once_with()

    def test_desktop_is_optional_and_blocked_while_running(self):
        p=self.p
        before=p.buttons['background'].isChecked(),p.cursor_sync,p.mouse_guard
        p.window_panel.refresh()
        self.assertTrue(p.window_panel.child.isEnabled())
        with patch('child_desktop.request_desktop') as ask:
            p.window_panel.child.click()
            ask.assert_called_once_with(p)
        self.assertEqual(before,(p.buttons['background'].isChecked(),p.cursor_sync,p.mouse_guard))
        with patch.object(p.suite,'running',True):
            p.window_panel.refresh()
            self.assertFalse(p.window_panel.child.isEnabled())

    def test_mouse_protection_default_and_opt_out(self):
        p=self.p
        self.assertTrue(p.window_panel.guard.isChecked())
        self.assertTrue(p.worker.cfg['mouse_guard'])
        p.window_panel.guard.setChecked(False)
        p.window_panel.prefer(p.capture_preference)
        self.assertFalse(p.mouse_guard)
        self.assertFalse(p.worker.cfg['mouse_guard'])
        self.assertFalse(json.loads(p.cfgpath.read_text(encoding='utf8'))['mouse_guard'])
        with patch.object(p.coffee,'start') as play:
            p.start_vine()
            self.assertFalse(play.call_args.kwargs['mouse_guard'])

    def test_navigation_only(self):
        p=self.p
        with patch.object(p.daily,'begin') as daily,patch.object(p.coffee,'start') as play:
            p.tasks.filters['battle'].click()
            self.assertNotIn('daily',p.links)
            self.assertNotIn('游戏',[s.text() for s in p.sections])
            p.links['settings'].click()
            from panel_kit import Button
            next(b for b in p.pages['settings'].findChildren(Button) if b.text()=='任务设置').click()
            self.assertTrue(p.links['tasks'].isChecked())
            self.assertIs(p.content.currentWidget(),p.tasks)
            self.assertEqual(p.tasks.selected,'daily')
            p.tasks.filters['manual'].click()
            for key in ('daily','vine','coffee','hotel'):
                self.assertNotIn(key,p.links)
                self.assertIn(key,p.tasks.quick)
                self.assertIn(key,p.tasks.matches('manual'))
                self.assertNotIn(key,p.tasks.matches('trigger'))
                p.tasks.rows[key].click()
                self.assertTrue(p.links['tasks'].isChecked())
            daily.assert_not_called()
            play.assert_not_called()
            self.assertFalse(p.running or p.entering or p.brewing)
        self.assertTrue(p.links['about'].isVisible())
        p.fold()
        self.assertFalse(p.links['about'].caption.isVisible())
        p.links['about'].click()
        self.assertIs(p.content.currentWidget(),p.pages['about'])
        self.assertEqual(p.history.currentData(),VERSION)
        self.assertNotIn('keys',p.links)
        self.assertNotIn('keys',p.pages)
        self.assertIn('F8',p.start.accessibleName())
        self.assertNotIn('未找到本地更新说明',p.history_text.text())
        current=p.history_text.text()
        with patch.object(p.updates,'check') as check:
            p.history.setCurrentIndex(1)
            self.assertNotEqual(current,p.history_text.text())
            self.assertNotIn('未找到本地更新说明',p.history_text.text())
            check.assert_not_called()
            p.update_button.click()
            check.assert_called_once()

    def test_vine_strategy_shared_by_advice_and_auto(self):
        p=self.p
        self.assertEqual(p.vine_strategy.currentData(),'flush')
        p.vine_strategy.setCurrentIndex(2)
        self.assertEqual(json.loads(p.cfgpath.read_text(encoding='utf8'))['vine_strategy'],'classic')
        with patch.object(p,'toggle_coffee') as run:
            for button,advice in ((p.vine_tip,True),(p.vine_go,False)):
                button.click()
                job=run.call_args.kwargs['vine']
                self.assertEqual((job.strategy,job.advice,job.claim),('classic',advice,False))

    def test_vine_zero_round_switch(self):
        p=self.p
        rounds=p.vine_rounds
        self.assertEqual((rounds.minimum(),rounds.maximum(),rounds.value()),(0,99,1))
        self.assertFalse(p.vine_claim.isChecked())
        rounds.stepDown()
        with patch.object(p,'toggle_coffee') as run:
            for index in (0,1):
                p.vine_mode.setCurrentIndex(index)
                self.assertIn('最多 99 次',p.vine_fee.text())
                p.vine_go.click()
                plan=run.call_args.kwargs['vine']
                self.assertEqual((plan.advance,plan.max_starts,plan.claim),(bool(index),99,False))
            p.vine_claim.setChecked(True)
            self.assertFalse(rounds.isEnabled())
            self.assertFalse(hasattr(p,'vine_budget'))
            self.assertIn('不足 5 点',p.vine_fee.text())
            run.reset_mock()
            p.tasks.quick['vine'].click()
            run.assert_not_called()
            p.vine_go.click()
            plan=run.call_args.kwargs['vine']
            self.assertTrue(plan.until_empty)
            self.assertEqual(plan.budget,0)
            p.vine_tip.click()
            plan=run.call_args.kwargs['vine']
            self.assertTrue(plan.advice and not plan.claim)
            rounds.setValue(3)
            p.vine_go.click()
            plan=run.call_args.kwargs['vine']
            self.assertEqual((plan.budget,plan.max_starts,plan.until_empty),(0,None,True))
            p.vine_claim.setChecked(False)
            self.assertTrue(rounds.isEnabled())
            self.assertEqual(rounds.value(),3)

    def test_auto_stop_alerts_once_without_taking_focus(self):
        p=self.p
        with (patch.object(p.coffee,'start'),patch('app.down',return_value=False),
              patch.object(p,'isActiveWindow',return_value=False),
              patch.object(p,'activateWindow') as focus,patch('app.QApplication.alert') as flash):
            p.start_vine()
            p.coffee.finished.emit('后台点击暂停 · 出牌次数变化或未核实')
            flash.assert_called_once_with(p,15000)
            self.assertFalse(p.running or p.brewing)
            flash.reset_mock()
            p.coffee.finished.emit('重复通知')
            flash.assert_not_called()
            p.toggle_coffee()
            p.coffee.finished.emit('完成')
            flash.assert_called_once_with(p,15000)
            focus.assert_not_called()

    def test_manual_stop_and_advice_are_silent(self):
        p=self.p
        with (patch.object(p.coffee,'start'),patch.object(p,'isActiveWindow',return_value=False),
              patch('app.down',return_value=False),patch('app.QApplication.alert') as flash):
            p.start_vine(advice=True)
            p.coffee.finished.emit('仅提示')
            p.start_vine()
            p.power()
            p.coffee.finished.emit('已停止')
            p.coffee.stop.clear()
            p.start_vine()
            with patch('app.down',side_effect=lambda vk:vk==0x77):
                p.coffee.finished.emit('F8')
                p.keys()
            self.assertFalse(p.running or p.brewing)
            flash.assert_not_called()

    def test_active_window_is_silent_and_minimized_task_flashes(self):
        p=self.p
        with (patch('app.down',return_value=False),patch.object(p,'isActiveWindow',return_value=True),
              patch('app.QApplication.alert') as flash):
            p.toggle_hotel()
            p.worker.halted.emit('退房')
            flash.assert_not_called()
            with patch.object(p,'isMinimized',return_value=True):
                p.toggle_hotel()
                p.worker.halted.emit('退房')
                flash.assert_called_once_with(p,15000)

    def test_login_alert_keeps_daily_running(self):
        p=self.p
        with (patch.object(p.daily,'begin'),patch('app.QApplication.alert') as flash,
              patch('app.QApplication.beep') as beep):
            p.start_daily()
            p.daily.login_required.emit()
            self.assertTrue(p.entering)
            flash.assert_called_once_with(p,15000)
            beep.assert_called_once()
            p.daily.finished.emit('每日任务完成')

    def test_daily_auto_stop_uses_single_existing_login_alert(self):
        p=self.p
        with (patch.object(p.daily,'begin'),patch.object(p,'isActiveWindow',return_value=False),
              patch('app.down',return_value=False),patch('app.QApplication.alert') as flash,
              patch('app.QApplication.beep') as beep):
            p.start_daily()
            p.daily.finished.emit(app.AUTH)
            flash.assert_called_once_with(p,15000)
            beep.assert_called_once()
            flash.reset_mock()
            p.start_daily()
            p.daily.finished.emit('每日任务完成')
            flash.assert_called_once_with(p,15000)
            flash.reset_mock()
            p.start_daily()
            p.power()
            p.daily.finished.emit('已停止')
            flash.assert_not_called()

    def test_worker_remembers_quick_f8_before_finish(self):
        from coffee import stop_requested
        stop=self.p.coffee.stop
        with patch('coffee.down',side_effect=lambda vk:vk==0x77):
            self.assertTrue(stop_requested(stop))
        self.assertTrue(stop.is_set())

    def test_hotel_lifetime(self):
        p=self.p
        self.assertFalse(p.worker.cfg['hotel'])
        self.assertTrue(all(not box.isEnabled() for box in p.hotel_choices.values()))
        self.assertEqual(p.hotel_budget.value(),60)
        self.assertFalse(p.buttons['hotel_claim'].isChecked())
        self.assertTrue(p.buttons['hotel_return'].isChecked())
        self.assertFalse(p.buttons['hotel_return'].isEnabled())
        self.assertFalse(p.hotel_drops.isEnabled())
        self.assertEqual(p.hotel_drops.count(),22)
        for key in ('hotel_start','hotel_route'):
            p.buttons[key].setChecked(True)
        self.assertTrue(p.buttons['hotel_return'].isEnabled())
        p.buttons['hotel_return'].setChecked(False)
        for name,index in [('hotel_level',2),('hotel_difficulty',3),('hotel_team',1)]:
            self.assertTrue(p.hotel_choices[name].isEnabled())
            p.hotel_choices[name].setCurrentIndex(index)
        p.buttons['hotel_claim'].setChecked(True)
        p.hotel_drops.setCurrentIndex(3)
        self.assertTrue(p.hotel_budget.isEnabled())
        self.assertFalse(p.buttons['hotel_double'].isEnabled())
        p.hotel_budget.setValue(120)
        self.assertTrue(p.buttons['hotel_double'].isEnabled())
        self.assertTrue(p.worker.cfg['quest'])
        p.tasks.quick['hotel'].click()
        self.assertEqual(p.worker.cfg['hotel_level'],'窃语与秘辛层级')
        self.assertEqual(p.worker.cfg['hotel_drops'],'莫戈街惨案 + 灰姑娘')
        self.assertFalse(p.hotel_budget.isEnabled() or p.hotel_drops.isEnabled())
        self.assertTrue(all(not box.isEnabled() for box in p.hotel_choices.values()))
        self.assertTrue(p.worker.cfg['hotel'] and p.running and p.worker.live)
        self.assertFalse(p.worker.cfg['quest'] or p.worker.cfg['talk'])
        self.assertFalse(p.daily_go.isEnabled() or p.brew.isEnabled() or p.vine_go.isEnabled())
        self.assertIn('停止',p.hotel_go.text())
        saved=json.loads(p.cfgpath.read_text(encoding='utf-8'))
        self.assertNotIn('hotel',saved)
        self.assertEqual(saved['hotel_level'],'窃语与秘辛层级')
        self.assertEqual(saved['hotel_difficulty'],3)
        self.assertEqual(saved['hotel_team'],1)
        self.assertTrue(saved['hotel_claim'])
        self.assertFalse(saved['hotel_return'])
        self.assertEqual(saved['hotel_budget'],120)
        self.assertEqual(saved['hotel_drops'],'莫戈街惨案 + 灰姑娘')
        self.assertTrue(saved['quest'])
        with patch('app.down',side_effect=lambda key:key==0x77):
            p.keys()
        self.assertFalse(p.worker.live or p.hotel_active or p.running)
        self.assertTrue(p.worker.cfg['quest'])
        self.assertTrue(p.brew.isEnabled() and p.daily_go.isEnabled())
        p.hotel_go.click()
        self.assertTrue(p.worker.cfg['hotel'])
        p.worker.halted.emit('退房离店')
        self.assertFalse(p.running or p.worker.cfg['hotel'])
        self.assertIn('退房',p.hotel_status.text())
        p.start.click()
        self.assertTrue(p.running)
        self.assertFalse(p.worker.cfg['hotel'])
        p.start.click()

    def test_skip_story_owns_the_former_dialogue_task(self):
        p=self.p
        self.assertEqual(p.tasks.spec['talk'].name,'跳过剧情')
        self.assertIn('talk',p.buttons)
        self.assertNotIn('skip',p.buttons)
        self.assertTrue(p.buttons['talk'].isChecked())
