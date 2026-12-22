"""Trial-only safety checks. No Windows input or desktop access."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from tools import weekly_rotation_trial as trial


class WeeklyTrialStop(unittest.TestCase):
    def test_shared_confirmation_requires_original_dialog_in_background(self):
        point = (754, 427)
        for expected in ('entry', 'abandon'):
            for actual in ('entry', 'abandon'):
                with self.subTest(expected=expected, actual=actual):
                    route = Mock(h=1, shape=(720, 1280), epoch=0, stamp=trial.time.monotonic())
                    route.plan = trial.dv.Plan(group='重案回顾', name=trial.BOSS, budget=0, launch=True)
                    route.book.weekly_trial = True
                    route.valid.return_value = True
                    route.frame.return_value = actual
                    def dispatch(h, move, seen, cfg, valid, shape):
                        return cfg['weekly_confirm']()
                    def run():
                        trial.Route.send(route, 'click', point,
                                         nav_check=lambda img: point if img == expected else None)
                    with patch('daily.w.GetForegroundWindow', return_value=2), \
                            patch('daily.background_input', side_effect=dispatch), \
                            patch.object(trial.dv, 'weekly_decline_confirm', return_value=point):
                        if actual == expected:
                            run()
                        else:
                            self.assertRaises(RuntimeError, run)

    def test_end_or_reward_stops_before_any_input(self):
        for adaptive in (False, True):
            for complete in (True, False):
                route = Mock()
                with TemporaryDirectory() as directory, \
                        patch.object(trial, 'OUT', Path(directory)), \
                        patch.object(trial, 'note'), \
                        patch.object(trial, 'w') as windows, \
                        patch.object(trial.dv, 'weekly_complete', return_value=complete), \
                        patch.object(trial.dv, 'prompt', return_value=True) as take, \
                        patch.object(trial, 'background_input') as bg, \
                        patch.object(trial, 'perform') as fg:
                    trial.live_plan(route, adaptive)
                    if not complete:
                        take.assert_called_once_with(route.frame.return_value, 'take', route.reader)
                    self.assertFalse(windows.mock_calls)
                    bg.assert_not_called()
                    fg.assert_not_called()
                    route.click.assert_not_called()
                    route.attack.update.assert_not_called()
                    route.attack.release.assert_called_once()

    def test_compare_requires_completed_arena_and_same_team_each_run(self):
        for failure in ('not_clear', 'wrong_team', 'none'):
            route = Mock()
            roster = trial.CINDERELLA
            def check(probe, message, *args):
                if message.startswith('未确认周本完成'):
                    if not probe(None):
                        raise RuntimeError(message)
                    return True
                return roster if failure != 'wrong_team' else ('other',)
            route.stable.side_effect = check
            with patch.object(trial.dv, 'weekly_complete', side_effect=[True, failure != 'not_clear']), \
                    patch.object(trial, 'enter') as enter, patch.object(trial, 'live_plan') as run:
                if failure == 'none':
                    trial.compare_completed(route)
                else:
                    with self.assertRaises(RuntimeError):
                        trial.compare_completed(route)
                count = {'not_clear': 1, 'wrong_team': 0, 'none': 2}[failure]
                self.assertEqual(route.decline_weekly_reward.call_count, 3 if failure == 'none' else 1)
                route.leave_weekly_trial.assert_not_called()
                self.assertTrue(route.book.weekly_trial)
                self.assertEqual(enter.call_count, count)
                self.assertTrue(all(c.kwargs == {'verify_team': True} for c in enter.call_args_list))
                self.assertEqual([c.args[1] for c in run.call_args_list], [False, True][:count])
                route.click.assert_not_called()


class AudioTrialTests(unittest.TestCase):
    def test_calibration_stops_before_input_and_closes_probe(self):
        route = Mock()
        route.identity = (1, 111)
        with TemporaryDirectory() as folder, patch.object(trial, 'OUT', Path(folder)), \
                patch.object(trial, 'note'), patch.object(trial.dv, 'weekly_complete', return_value=True), \
                patch.object(trial, 'TrialAudio') as mock_audio:
            trial.live_plan(route, True, calibrate=True)
        audio = mock_audio.return_value
        audio.probe.start.assert_called_once_with(111)
        audio.probe.close.assert_called_once()
        audio.observe.assert_not_called()
        route.attack.update.assert_not_called()
        route.click.assert_not_called()

    def test_flash_and_repeated_prompts_cannot_train_audio(self):
        audio = trial.TrialAudio()
        route, journal, guard = Mock(stamp=1.), Mock(), Mock(details={}, pending=(1.2, (0,0)))
        audio.probe = Mock()
        audio.observe(route,None,guard,'',None,journal)
        guard.pending = None
        audio.observe(route,None,guard,'dodge',(1.2,(0,0)),journal)
        guard.details = {'decision':'repeat'}
        audio.observe(route,None,guard,'guard',None,journal)
        self.assertEqual(audio.cues, [(1.,'dodge','flash')])
        audio.probe.allow.assert_not_called()
        guard.details = {'decision':'first'}
        audio.observe(route,None,guard,'guard',None,journal)
        audio.probe.allow.assert_called_once()
        self.assertEqual(audio.cues[-1], (1.,'guard','prompt'))

    def test_only_level_envelopes_and_not_audio_are_written(self):
        import json
        import numpy as np
        with TemporaryDirectory() as folder, patch.object(trial,'OUT', Path(folder)):
            audio = trial.TrialAudio()
            observer = audio.probe.observer
            with patch('sound_observer.time.monotonic',return_value=2.):
                observer.start(111)
                observer.feed(np.full(4800, .006, np.float32), 48000)
                observer.stop()
            audio.focus.append((1.,True))
            audio.finish('unit',1.,2.)
            data=json.loads((Path(folder)/'calibration-unit.json').read_text('utf8'))
            self.assertEqual(len(data['levels']),10)
            self.assertEqual(data['levels_by_focus'][0]['signal_bins'],10)
            self.assertAlmostEqual(data['levels'][0][1],.006)


class WeeklyDeclineTests(unittest.TestCase):
    def test_no_reward_choice_never_authorizes_payment(self):
        dv=trial.dv
        reader=Mock()
        reader.words.return_value=[('放弃奖励',525,508),('领取奖励',755,508)]
        with patch.object(dv,'bill',return_value=dv.Bill(221,60,1,1)) as bill:
            self.assertEqual(dv.weekly_decline(reader,None),(525,509))
            reader.words.return_value.reverse()
            self.assertIsNone(dv.weekly_decline(reader,None))
            reader.words.return_value.reverse()
            bill.return_value=dv.Bill(221,30,1,2)
            self.assertIsNone(dv.weekly_decline(reader,None))

    def test_confirm_requires_exact_abandon_text_and_buttons(self):
        reader=Mock()
        def dialog(title):
            reader.words.return_value=[(title,636,352),('取消',526,427),('确认',754,426)]
            return trial.dv.weekly_decline_confirm(reader,None)
        self.assertEqual(dialog('将放弃奖励并退出当前历练，是否确认？'),(754,427))
        self.assertIsNone(dialog('将消耗60精力领取奖励，是否确认？'))
        self.assertIsNone(dialog('是否确认？'))
        self.assertIsNone(dialog('将退出当前历练，是否确认？'))

    def test_confirm_after_open_only_once_then_stop_in_detail(self):
        route = Mock()
        route.book.weekly_trial=True
        route.book.pending=0
        route.plan.group='重案回顾'
        route.stable.side_effect=['completed',(525,509),(754,427),'detail']
        with patch('daily.RewardApproach') as approach, patch.object(trial.dv,'scene',return_value=''):
            approach.return_value.step.return_value=True
            self.assertEqual(trial.Route.decline_weekly_reward(route),'detail')
            approach.return_value.step.assert_called_once()
        self.assertEqual([c.args for c in route.click.call_args_list],[(525,509),(754,427)])
        route.book.reserve.assert_not_called()
        route.payout.assert_not_called()
        route.send.assert_not_called()
        route.leave_weekly_trial.assert_not_called()

    def test_decline_refuses_unrelated_and_pending_sessions(self):
        for trial_only, pending, group in [(False,0,'重案回顾'),(True,60,'重案回顾'),(True,0,'日常筹备')]:
            route=Mock()
            route.book.weekly_trial=trial_only
            route.book.pending=pending
            route.plan.group=group
            with self.assertRaises(RuntimeError):
                trial.Route.decline_weekly_reward(route)
            route.click.assert_not_called()
            route.send.assert_not_called()
