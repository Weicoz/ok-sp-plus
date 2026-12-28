"""Offline checks for session paths, isolation, binding and switch guards."""
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from PySide6.QtWidgets import QApplication
import detail_log
import sessions


class FakeUpdates:
    def __init__(self, busy=False):
        self._busy = busy
        self.job = None
        self.stage = None

    def busy(self):
        return self._busy


class FakeWorker:
    def __init__(self):
        self.probe = None


class FakePanel:
    def __init__(self, root, session=''):
        self.session_root = root
        self.session = session
        self.next_session = None
        self.updates = FakeUpdates()
        self.worker = FakeWorker()
        self.close_result = True
        self.close_calls = 0

    def close(self):
        self.close_calls += 1
        return self.close_result


class SessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name) / 'root'
        self.outside = Path(area.name) / 'outside'
        self.root.mkdir()
        self.outside.mkdir()
        self.game_windows = self._replace('game_windows', Mock(return_value=[]))
        self.game_identity = self._replace('game_identity', Mock(return_value=None))
        self.binding = self._replace('binding', Mock(return_value=None))
        self.bind_game = self._replace('bind_game', Mock())

    def _replace(self, name, value):
        p = patch.object(sessions.screen, name, new=value)
        p.start()
        self.addCleanup(p.stop)
        return value

    def make_sessions(self, panel):
        view = sessions.Sessions(panel)
        self.addCleanup(view.page.widget().close)
        return view

    def select(self, combo, value):
        for index in range(combo.count()):
            if combo.itemData(index) == value:
                combo.setCurrentIndex(index)
                return
        self.fail(f'combo value missing: {value!r}')

    def test_window_enumeration_retry_never_keeps_a_stale_binding(self):
        panel = FakePanel(self.root)
        first = (10, 100, 1)
        changed = (20, 200, 2)
        self.game_windows.return_value = [(10, first)]
        view = self.make_sessions(panel)
        self.select(view.windows, first)
        self.game_windows.side_effect = sessions.screen.win32api.error(3, 'EnumWindows', 'desktop unavailable')
        for delay in (3000, 5000, 8000, 8000):
            view.refresh()
            self.assertTrue(view.recheck.isActive())
            self.assertEqual(view.recheck.interval(), delay)
            self.assertEqual(view.windows.count(), 0)
            view.switch()
            self.assertIsNone(panel.next_session)
            self.assertEqual(panel.close_calls, 0)
        self.game_windows.side_effect = None
        self.game_windows.return_value = [(20, changed)]
        view.recheck.timeout.emit()
        self.assertFalse(view.recheck.isActive())
        self.assertEqual(view.window_retry.count, 0)
        self.assertEqual(view.windows.count(), 2)
        self.assertEqual(view.windows.itemData(1), changed)
        self.bind_game.assert_not_called()

    def test_unavailable_desktop_on_first_open_only_retries_the_list(self):
        panel = FakePanel(self.root)
        self.game_windows.side_effect = [OSError('unavailable'), []]
        view = self.make_sessions(panel)
        self.assertIn('3 秒后自动刷新', view.status.text())
        self.assertEqual(view.windows.count(), 0)
        view.refresh()
        self.assertFalse(view.recheck.isActive())
        self.assertEqual(view.windows.count(), 1)
        self.assertIsNone(view.windows.currentData())
        self.assertEqual(panel.close_calls, 0)

    def test_directory_validation_and_containment(self):
        self.assertEqual(sessions.directory(self.root, ''), self.root)
        self.assertEqual(sessions.directory(self.root, None), self.root)
        for name in ('a', 'Z9', 'a_b-c', '会话一', '字' * 24):
            with self.subTest(valid=name):
                self.assertEqual(
                    sessions.directory(self.root, name),
                    self.root / 'runtime' / 'sessions' / name)
        invalid = (
            '默认', 'two words', ' ', 'a/b', 'a\\b', '..', '.', 'a.b',
            'x' * 25, 'CON', 'con', 'PRN', 'AUX', 'NUL',
            'COM1', 'com9', 'LPT0', 'lpt9',
        )
        for name in invalid:
            with self.subTest(invalid=name):
                with self.assertRaisesRegex(ValueError, '请输入'):
                    sessions.directory(self.root, name)

    def test_directory_rejects_resolved_escape(self):
        base = self.root / 'runtime' / 'sessions'
        original = Path.resolve
        outside = self.outside.resolve()

        def base_escape(path, strict=False):
            if path == base:
                return outside
            return original(path, strict=strict)

        with patch.object(Path, 'resolve', base_escape):
            with self.assertRaisesRegex(ValueError, '会话目录不可用'):
                sessions.directory(self.root, 'safe')

        def entry_escape(path, strict=False):
            if path == base / 'escape':
                return outside
            return original(path, strict=strict)

        with patch.object(Path, 'resolve', entry_escape):
            with self.assertRaisesRegex(ValueError, '会话目录不可用'):
                sessions.directory(self.root, 'escape')

    def test_create_lists_only_valid_directories(self):
        panel = FakePanel(self.root)
        view = self.make_sessions(panel)
        self.assertEqual(view.names.count(), 1)
        self.assertEqual(view.names.itemData(0), '')

        view.name.setText('  alpha  ')
        view.create()
        alpha = self.root / 'runtime' / 'sessions' / 'alpha'
        self.assertTrue(alpha.is_dir())
        self.assertEqual(view.names.currentData(), 'alpha')
        self.assertEqual(view.name.text(), '')

        view.name.setText('beta')
        view.create()
        beta = self.root / 'runtime' / 'sessions' / 'beta'
        self.assertTrue(beta.is_dir())
        self.assertNotEqual(alpha, beta)

        view.name.setText('alpha')
        view.create()
        self.assertEqual(view.status.text(), '会话名称已存在')
        self.assertEqual(view.names.count(), 3)

        for bad in ('../escape', 'CON'):
            view.name.setText(bad)
            view.create()
            self.assertIn('请输入', view.status.text())
            self.assertFalse((self.root / 'runtime' / 'escape').exists())
        self.assertEqual(view.names.count(), 3)

        home = alpha.parent
        (home / 'CON').mkdir()
        (home / 'bad name').mkdir()
        (home / 'note.txt').write_text('x', encoding='utf8')
        second = self.make_sessions(FakePanel(self.root, session='alpha'))
        data = [second.names.itemData(i) for i in range(second.names.count())]
        self.assertEqual(data, ['', 'alpha', 'beta'])
        self.assertEqual(second.names.currentData(), 'alpha')

    def test_refresh_window_choices_and_binding_checks(self):
        (self.root / 'runtime' / 'sessions' / 'alpha').mkdir(parents=True)
        identity = (101, 500, 123.5)
        self.game_windows.return_value = [(101, identity)]
        panel = FakePanel(self.root)
        view = self.make_sessions(panel)
        self.assertEqual(view.windows.count(), 2)
        self.assertIsNone(view.windows.itemData(0))
        self.assertEqual(view.windows.itemData(1), identity)
        self.assertIn('需先结束', view.status.text())

        self.select(view.names, 'alpha')
        self.assertEqual(view.windows.count(), 1)
        self.assertEqual(view.windows.itemData(0), identity)
        self.assertEqual(view.status.text(), '运行中的任务和更新需先结束。')
        self.select(view.windows, identity)

        for stale in (None, (101, 501, 123.5), (101, 500, 999.0)):
            with self.subTest(stale=stale):
                self.game_identity.return_value = stale
                panel.next_session = None
                panel.close_calls = 0
                view.status.setText('')
                view.switch()
                self.assertEqual(view.status.text(), '请刷新并重新选择有效游戏窗口')
                self.assertIsNone(panel.next_session)
                self.assertEqual(panel.close_calls, 0)

        self.game_identity.return_value = identity
        panel.next_session = None
        panel.close_calls = 0
        view.switch()
        self.assertEqual(panel.next_session, ('alpha', identity))
        self.assertEqual(panel.close_calls, 1)

        panel.next_session = None
        panel.close_calls = 0
        panel.close_result = False
        view.switch()
        self.assertEqual(panel.close_calls, 1)
        self.assertIsNone(panel.next_session)

    def test_named_session_without_window_cannot_switch(self):
        (self.root / 'runtime' / 'sessions' / 'beta').mkdir(parents=True)
        self.game_windows.return_value = []
        panel = FakePanel(self.root, session='beta')
        view = self.make_sessions(panel)
        self.assertEqual(view.windows.count(), 0)
        self.assertIsNone(view.windows.currentData())
        self.assertEqual(
            view.status.text(), '未找到游戏窗口，请启动或还原游戏后刷新')
        panel.close_calls = 0
        view.switch()
        self.assertEqual(view.status.text(), '请刷新并重新选择有效游戏窗口')
        self.assertEqual(panel.close_calls, 0)
        self.assertIsNone(panel.next_session)

    def test_switch_rejected_while_busy(self):
        (self.root / 'runtime' / 'sessions' / 'alpha').mkdir(parents=True)
        identity = (101, 500, 123.5)
        self.game_windows.return_value = [(101, identity)]
        panel = FakePanel(self.root)
        view = self.make_sessions(panel)
        self.select(view.names, 'alpha')
        self.select(view.windows, identity)
        self.game_identity.return_value = identity

        for kind in ('busy', 'job', 'stage', 'probe'):
            with self.subTest(kind=kind):
                panel.updates = FakeUpdates(busy=kind == 'busy')
                panel.updates.job = object() if kind == 'job' else None
                panel.updates.stage = object() if kind == 'stage' else None
                panel.worker = FakeWorker()
                panel.worker.probe = object() if kind == 'probe' else None
                panel.next_session = None
                panel.close_calls = 0
                view.status.setText('')
                view.switch()
                self.assertEqual(
                    view.status.text(),
                    '任务、检查或更新正在进行，请等结束后再切换')
                self.assertIsNone(panel.next_session)
                self.assertEqual(panel.close_calls, 0)

        panel.updates = FakeUpdates()
        panel.worker = FakeWorker()
        view.switch()
        self.assertEqual(panel.next_session, ('alpha', identity))

    def test_enter_separates_config_and_log_directories(self):
        forget = Mock()
        module = types.ModuleType('simple_combat')
        module.forget_verified = forget
        first = (11, 101, 1.25)
        second = (22, 202, 2.5)
        with patch.dict(sys.modules, {'simple_combat': module}):
            a_dir, a_logs = sessions.enter(self.root, 'alpha', first, False)
            b_dir, b_logs = sessions.enter(self.root, 'beta', second, False)
            main_dir, main_logs = sessions.enter(self.root, '', None, False)

        self.assertEqual(a_dir, self.root / 'runtime' / 'sessions' / 'alpha')
        self.assertEqual(b_dir, self.root / 'runtime' / 'sessions' / 'beta')
        self.assertEqual(main_dir, self.root)
        self.assertEqual(a_logs, a_dir / 'runtime')
        self.assertEqual(b_logs, b_dir / 'runtime')
        self.assertEqual(main_logs, self.root / 'runtime')
        self.assertEqual(len({a_dir, b_dir, main_dir}), 3)
        self.assertEqual(len({a_logs, b_logs, main_logs}), 3)

        cfg_a = a_dir / 'settings-standard.json'
        cfg_b = b_dir / 'settings-standard.json'
        cfg_main = main_dir / 'settings-standard.json'
        cfg_a.write_text(json.dumps({'session': 'alpha'}), encoding='utf8')
        cfg_b.write_text(json.dumps({'session': 'beta'}), encoding='utf8')
        cfg_main.write_text(json.dumps({'session': ''}), encoding='utf8')
        self.assertEqual(json.loads(cfg_a.read_text(encoding='utf8'))['session'], 'alpha')
        self.assertEqual(json.loads(cfg_b.read_text(encoding='utf8'))['session'], 'beta')
        self.assertEqual(json.loads(cfg_main.read_text(encoding='utf8'))['session'], '')

        (a_logs / 'assistant.log').write_text('alpha-log', encoding='utf8')
        self.assertFalse((b_logs / 'assistant.log').exists())
        self.assertFalse((main_logs / 'assistant.log').exists())
        self.assertEqual(forget.call_count, 3)
        self.assertEqual(
            self.bind_game.call_args_list,
            [call(first), call(second), call(None)])

    def test_enter_closes_previous_detail_log_and_requires_opt_in(self):
        self.addCleanup(detail_log.stop)
        original = Path(detail_log.start(self.root))
        with patch.dict(sys.modules, {'simple_combat': Mock()}):
            folder, logs = sessions.enter(self.root, 'alpha', (11, 101, 1.25), False)
            self.assertFalse(detail_log.enabled())
            detail_log.log('before opt-in')
            self.assertFalse((logs / 'detail.log').exists())
            self.assertEqual(Path(detail_log.start(folder)), logs / 'detail.log')
            detail_log.log('alpha-only')
            sessions.enter(self.root, '', None, False)
        self.assertFalse(detail_log.enabled())
        self.assertNotIn('before opt-in', original.read_text(encoding='utf8'))
        self.assertNotIn('alpha-only', original.read_text(encoding='utf8'))
        self.assertIn('alpha-only', (logs / 'detail.log').read_text(encoding='utf8'))

    def test_enter_named_session_requires_binding(self):
        forget = Mock()
        module = types.ModuleType('simple_combat')
        module.forget_verified = forget
        with patch.dict(sys.modules, {'simple_combat': module}):
            with self.assertRaisesRegex(ValueError, '子会话必须绑定游戏窗口'):
                sessions.enter(self.root, 'alpha', None, False)
        forget.assert_not_called()
        self.bind_game.assert_not_called()

    def test_enter_packaged_logs_to_session_folder(self):
        forget = Mock()
        module = types.ModuleType('simple_combat')
        module.forget_verified = forget
        old = SimpleNamespace(name='previous/assistant.log', flush=Mock())
        identity = (11, 101, 1.25)
        with patch.object(sessions.sys, 'stdout', old), \
                patch.object(sessions.sys, 'stderr', None):
            with patch.dict(sys.modules, {'simple_combat': module}):
                folder, logs = sessions.enter(self.root, 'alpha', identity, True)
            stream = sessions.sys.stdout
            try:
                self.assertIs(stream, sessions.sys.stderr)
                self.assertEqual(
                    Path(stream.name).resolve(),
                    (logs / 'assistant.log').resolve())
                stream.write('alpha-line\n')
                stream.flush()
            finally:
                stream.close()
        old.flush.assert_called_once_with()
        self.assertEqual(
            (logs / 'assistant.log').read_text(encoding='utf8'),
            'alpha-line\n')
        self.assertFalse((self.root / 'runtime' / 'assistant.log').exists())


if __name__ == '__main__':
    unittest.main()
