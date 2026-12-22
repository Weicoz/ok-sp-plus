"""Vine bridge and turn transitions, no game input or real capture."""
from unittest import TestCase
from unittest.mock import Mock, patch

import win32con as wc

from coffee import Coffee, pythoncom
from screen import StaleFrame, CaptureUnavailable
from tests.test_vine_focus import WindowFixture
from tests.test_vine_takeover import Run, screen
from vine import VinePlan


class VineTaskCapture(TestCase):
    def test_native_worker_uses_mta_and_enables_sticky_fallback_only_for_vine(self):
        for vine in (True,False):
            with self.subTest(vine=vine):
                task=Coffee()
                with (patch('coffee.locate',return_value=123),patch('coffee.read_only',return_value=False),
                      patch('coffee.core.load_config'),patch('coffee.Vision'),patch('coffee.CafeBot'),
                      patch('coffee.Bridge') as bridge,patch('coffee.Capture') as captures,
                      patch('coffee.Vine') as cards,patch('coffee.Affairs') as cafe,
                      patch('coffee.pythoncom.CoInitializeEx',wraps=pythoncom.CoInitializeEx) as init,
                      patch('coffee.pythoncom.CoUninitialize',wraps=pythoncom.CoUninitialize) as close):
                    cards.return_value.run.return_value=cafe.return_value.run.return_value='ok'
                    task.start(True,VinePlan() if vine else None)
                    task.thread.join(5)
                    self.assertFalse(task.thread.is_alive())
                    init.assert_called_once_with(pythoncom.COINIT_MULTITHREADED if vine else pythoncom.COINIT_APARTMENTTHREADED)
                    close.assert_called_once()
                    if vine:
                        captures.assert_called_once_with(sticky_fallback=True)
                        self.assertIs(bridge.call_args.kwargs['capture'],captures.return_value)
                        captures.return_value.close.assert_called_once()
                    else:
                        captures.assert_not_called()
                        self.assertIsNone(bridge.call_args.kwargs['capture'])
                    (cards if vine else cafe).return_value.run.assert_called_once()


    def test_worker_keeps_backend_but_not_click_state_across_retry(self):
        task=Coffee()
        bridges=[]
        def run(bridge,*args):
            bridges.append(bridge)
            if len(bridges)==1:
                bridge.last_frame=object()
                bridge.card_retry=Mock()
                raise RuntimeError('simulated recognition timeout')
            return Mock(run=Mock(return_value='ok'))
        with (patch('coffee.locate',return_value=123),patch('coffee.read_only',return_value=False),
              patch('coffee.core.load_config'),patch('coffee.Vision'),patch('coffee.Capture') as captures,
              patch('coffee.win32process.GetWindowThreadProcessId',return_value=(1,23)),
              patch('coffee.Vine',side_effect=run),patch('coffee.logging.exception'),
              patch('coffee.resilience.wait_for_retry',return_value=True)):
            task.start(True,VinePlan())
            task.thread.join(5)
            self.assertFalse(task.thread.is_alive())
        self.assertEqual(len(bridges),2)
        self.assertIs(bridges[0].cam,bridges[1].cam)
        self.assertIsNone(bridges[1].last_frame)
        self.assertIsNone(bridges[1].card_retry)
        captures.return_value.close.assert_called_once()


class ClickRecheck(WindowFixture):
    def setUp(self):
        super().setUp()
        self.b.cam.method='窗口 RenderFull'
        self.b.mouse_guard=True
        self.b.raw()
        self.enterContext(patch('actions._attack_app_state',return_value=True))
        self.guard=self.enterContext(patch('mouse_guard.protect'))
        self.guard.return_value.__enter__.return_value=lambda:True

    def test_missing_frame_then_recovered_target_sends_one_press(self):
        check=Mock(side_effect=[StaleFrame(),True,True,True])
        with self.assertLogs('oksp.vine',level='INFO') as logs:
            self.b.click(self.point,entry_check=check)
        self.assertIn('check=no_frame',logs.output[0])
        self.assertIn('pressed=True',logs.output[-1])
        self.assertIn('capture=窗口 RenderFull',logs.output[-1])
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])
        self.guard.assert_called_once()

    def test_changed_button_during_recovery_never_pressed(self):
        check=Mock(side_effect=[CaptureUnavailable(),True,False])
        self.assertIs(self.b.click(self.point,entry_check=check),False)
        self.assertFalse(self.buttons())
        self.guard.assert_not_called()
        self.move.assert_not_called()

    def test_payment_never_retries_a_missing_frame(self):
        self.b.payment_check=Mock()
        check=Mock(side_effect=StaleFrame())
        self.assertIs(self.b.click(self.point,entry_check=check),False)
        check.assert_called_once()
        self.assertFalse(self.buttons())
        self.guard.assert_not_called()

    def test_foreground_target_change_aborts_before_cursor_lock(self):
        self.focus(1)
        self.b.raw()
        self.assertIs(self.b.click(self.point,entry_check=lambda:False),False)
        self.guard.assert_not_called()
        self.move.assert_not_called()
        self.send.assert_not_called()

    def test_user_releases_button_then_target_rechecked(self):
        checks=Mock(return_value=True)
        first=True
        def busy(key):
            nonlocal first
            if key==1 and first:
                first=False
                return True
            return False
        with patch('actions.down',side_effect=busy),self.assertLogs('oksp.vine',level='INFO') as logs:
            self.b.click(self.point,entry_check=checks)
        self.assertIn('pressed=False',logs.output[0])
        self.assertGreaterEqual(checks.call_count,3)
        self.assertEqual(self.buttons(),[wc.WM_LBUTTONDOWN,wc.WM_LBUTTONUP])

    def test_incomplete_release_is_not_replayed(self):
        def interrupted(h,move,seen,opts,*args):
            opts['attempt'].pressed=True
            return False
        with patch('coffee.background_input',side_effect=interrupted) as method:
            self.assertIs(self.b.click(self.point,entry_check=lambda:True),False)
        method.assert_called_once()


class BannerRecheck(TestCase):
    def test_late_hint_allows_one_retry_only_for_same_turn(self):
        early=screen('begin','foe')
        ready=screen('begin','foe','blanks')
        bot=Run(early,ready,screen())
        bot.sample=Mock(side_effect=[early,StaleFrame(),early,ready,ready])
        bot.continue_round('begin',early)
        self.assertEqual(bot.clicks,[(640,646)]*2)

    def test_delayed_table_or_changed_turn_cancels_retry(self):
        ready=screen('begin','foe','blanks')
        changed=ready.copy()
        changed[368:402,240:380]=255
        for next_frame in (screen('table','hand8'),changed):
            bot=Run(ready,next_frame)
            bot.continue_round('begin',ready)
            self.assertEqual(bot.clicks,[(640,646)])
