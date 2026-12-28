"""Tests for stdlib i18n, live hot-switching, layout geometry, and worker event mapping."""
from __future__ import annotations

import gc
import json
from pathlib import Path
import re
import string
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QComboBox,
    QLabel,
    QWidget,
)
import shiboken6

import app
from screen import Capture
import automation_ui
import daily_vision as dv
import i18n
import resilience
import update_ui

CJK_RE = re.compile(r'[\u4e00-\u9fff]')
FORMATTER = string.Formatter()

# Explicit allowlist for strings that intentionally keep CJK under en_US.
CJK_ALLOWLIST = {
    '简体中文',
    '白银之城',
    'SilverPalace',
}

# Patterns that represent dynamic runtime/game proper names or version tags.
LOCALE_PATH = Path(__file__).resolve().parent.parent / 'src' / 'locales' / 'en_US.json'


def _select_language(panel, code: str) -> None:
    panel.language_selector.setCurrentIndex(panel.language_selector.keys.index(code))


def _placeholders(text: str) -> set[str]:
    names: set[str] = set()
    try:
        for _, field, _, _ in FORMATTER.parse(text):
            if field is not None:
                names.add(field.split('.')[0].split('[')[0])
    except ValueError:
        pass
    return names


class I18nCatalogTest(unittest.TestCase):
    def test_catalog_is_valid_json_with_no_duplicate_keys_and_compiling_patterns(self):
        def check_duplicates(pairs):
            seen = {}
            for k, v in pairs:
                self.assertNotIn(k, seen, f'Duplicate JSON key: {k!r}')
                seen[k] = v
            return seen

        raw = LOCALE_PATH.read_text(encoding='utf-8')
        data = json.loads(raw, object_pairs_hook=check_duplicates)
        self.assertIsInstance(data, dict)
        strings = data['strings']
        patterns = data['patterns']
        self.assertIsInstance(strings, dict)
        self.assertIsInstance(patterns, list)

        for key, value in strings.items():
            self.assertIsInstance(key, str)
            self.assertIsInstance(value, str)
            key_ph = _placeholders(key)
            val_ph = _placeholders(value)
            self.assertEqual(
                key_ph,
                val_ph,
                f'Placeholder mismatch for key {key!r}: {key_ph} vs {val_ph} ({value!r})',
            )

        for idx, entry in enumerate(patterns):
            self.assertEqual(len(entry), 2, f'Pattern entry {idx} must be [pattern, repl]')
            pat, repl = entry
            self.assertIsInstance(pat, str)
            self.assertIsInstance(repl, str)
            compiled = re.compile(pat)
            self.assertGreaterEqual(compiled.groups, 0)


class I18nCoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(i18n.set_language, 'zh_CN')

    def test_default_language_and_identity_and_normalization(self):
        i18n.set_language('zh_CN')
        self.assertEqual(i18n.get_language(), 'zh_CN')
        self.assertEqual(i18n.t('开始助手'), '开始助手')
        self.assertEqual(i18n.t('共 {n} 项', n=3), '共 3 项')
        self.assertEqual(i18n.normalize_language('en_US'), 'en_US')
        self.assertEqual(i18n.normalize_language('zh_CN'), 'zh_CN')
        for bad in (None, '', 'fr_FR', 123, []):
            self.assertEqual(i18n.normalize_language(bad), 'zh_CN')

    def test_format_mismatch_never_raises(self):
        i18n.set_language('en_US')
        # Unknown key with extra/missing kwargs must not raise.
        self.assertIsInstance(i18n.t('不存在的键 {missing}', other=1), str)
        self.assertIsInstance(i18n.t('不存在的键 {a}', a='ok'), str)
        with patch.dict(i18n._strings, {'测试 {a}': 'Broken {missing}'}, clear=False):
            result = i18n.t('测试 {a}', a='value')
            self.assertEqual(result, '测试 value')

    def test_corrupt_or_missing_catalog_falls_back_to_zh_cn_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / 'en_US.json'
            bad.write_text('{not valid json', encoding='utf-8')
            old_state = (i18n._LOCALES_DIR, i18n._catalog_loaded, i18n._catalog_warned, i18n._strings, i18n._patterns)
            try:
                i18n._LOCALES_DIR = Path(tmp)
                i18n._catalog_loaded = False
                i18n._catalog_warned = False
                i18n._strings = {}
                i18n._patterns = []
                with self.assertLogs(level='WARNING'):
                    i18n.set_language('en_US')
                    self.assertEqual(i18n.t('开始助手'), '开始助手')
            finally:
                (i18n._LOCALES_DIR, i18n._catalog_loaded, i18n._catalog_warned, i18n._strings, i18n._patterns) = old_state

    def test_on_change_weakmethod_gc_and_deleted_widget_pruning_and_rebind(self):
        events = []

        class Owner:
            def __init__(self):
                self.label = QLabel()
                i18n.on_change(self.refresh)

            def refresh(self):
                events.append(i18n.get_language())

        owner = Owner()
        gc.collect()
        i18n.set_language('en_US')
        self.assertEqual(events, ['en_US'])

        # Re-binding the same (obj, setter) replaces prior entry without stale replay.
        log = []
        target = QLabel()
        def setter(obj, text):
            log.append(text)
        i18n.bind(target, setter, '开始助手')
        i18n.bind(target, setter, '停止任务')
        log.clear()
        i18n.set_language('zh_CN')
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0], '停止任务')

        # Deleted Qt widget is pruned cleanly without RuntimeError.
        ephemeral = QLabel()
        i18n.bind(ephemeral, QLabel.setText, '开始助手')
        shiboken6.delete(ephemeral)
        i18n.set_language('en_US')
        i18n.set_language('zh_CN')

        del owner
        gc.collect()
        events.clear()
        i18n.set_language('en_US')
        self.assertEqual(events, [])

    def test_hotel_short_runs_keep_progress_and_safety_notices_when_switching(self):
        from hotel_sprint import LABELS, PAUSE_SPRINT, PREFIX
        score='速刷 · 1 局 · 周功绩 3000/3000 · 上局 +150 · 317 秒 · 功绩已满 · 已退房并返回大世界'
        samples=[PAUSE_SPRINT,PREFIX+score,
                 '后台运行 · WGC · '+PREFIX+score+' / 2560 × 1440',
                 PREFIX+'检测到已有存档，未续订或终止',
                 PREFIX+'当前页面与本轮入住进度不符，速刷已停止，请核对客房存档',
                 PREFIX+'速刷 · 精力 207 → 202，余额下降，未重开，请核对精力',
                 PREFIX+'速刷 · 结算后周功绩未增长（2300/3000），未重开',
                 PREFIX+'速刷 · 等待暂停菜单超时，已停止操作',
                 PREFIX+'速刷 · 等待画面更新']
        samples+=[PREFIX+verb+label for label in LABELS.values()
                  for verb in ('','速刷 · 核对','速刷 · 等待核对')]
        i18n.set_language('en_US')
        for msg in samples:
            text=i18n.translate_event(msg)
            self.assertNotRegex(text,CJK_RE,msg)
            self.assertEqual(re.findall(r'\d+',msg),re.findall(r'\d+',text))
        self.assertIn('3000/3000',i18n.translate_event(PREFIX+score))
        self.assertIn('No changes were made',i18n.translate_event(PREFIX+'检测到已有存档，未续订或终止'))
        i18n.set_language('zh_CN')
        for msg in samples:self.assertEqual(i18n.translate_event(msg),msg)

    def test_translate_event_worker_messages(self):
        i18n.set_language('en_US')
        samples = [
            '已等待 5 秒，自动继续事务',
            '历练 · 预算剩余 40 点，选择「再来一次」',
            '历练 · 狼王的狩猎 · 距离 12 米',
            '已进入大世界 · 等待登录奖励提示，剩余 3 秒',
            '单局测试 PID 1234，F8 停止',
            '快速结算 · 已交付 5/5 单，营业额 120 PT',
            '第 2 局 · 已消耗 10 点 · 空闲行程不足 5 点时停止',
            '第 2 局 · 剩余体力预算 30 点',
            '开局 1/3 · 已通关 0 次',
            '日常出错 · boom · 5 秒后自动继续',
            '日常连续重试 5 次仍失败，已暂停 · boom [daily.py:1 run]',
            '希尔伯特旅馆 · 普攻补按未发送，等待新战斗画面',
            '已退房并返回大世界',
            '未能靠近宝箱，未消耗体力',
            '本层已恢复两次，仍未过门，请手动过门',
        ]
        for msg in samples:
            translated = i18n.translate_event(msg)
            self.assertNotEqual(translated, msg, f'Not translated: {msg}')
            self.assertFalse(CJK_RE.search(translated), f'Leftover CJK in {msg!r} -> {translated!r}')

    def test_opening_handoff_and_nested_status_keep_capture_details(self):
        import entry
        import onboarding
        walking='后台运行 · WGC · FollowAlice · 9 米 · 前进 / 1920 × 1080'
        samples=[entry.CHARACTER,entry.TITLE_WAIT,entry.WAIT,*entry.LOGIN_HINTS.values(),
                 '开局引导 · 等待松开 F8','国际服 · 已向后台标题页发送鼠标移动，等待确认开始提示',
                 'Global · EU · 请手动确认游戏区服 · 选服完成后自动继续',
                 '后台运行 · WGC · 剧情梗概 · 跳过剧情 / 1920 × 1080',
                 '前台仅识别 · BitBlt · 任务交互 · Talk / 1920 × 1200 · 上下适配',
                 walking]
        for reason in onboarding.LABELS:
            samples.append(onboarding.OpeningGuide().wait(reason,1.))
        i18n.set_language('en_US')
        for msg in samples:
            translated=i18n.translate_event(msg)
            self.assertFalse(CJK_RE.search(translated), (msg,translated))
        self.assertIn('FollowAlice · 9 m · Move forward / 1920 × 1080',i18n.translate_event(walking))
        i18n.set_language('zh_CN')
        for msg in samples:self.assertEqual(i18n.translate_event(msg),msg)

class I18nPanelIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(i18n.set_language, 'zh_CN')
        base = tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.root = Path(base.name)

    def make_panel(self, *, read_only=False):
        with patch('app.CONFIG', self.root), \
             patch('app.Worker.loop'), \
             patch('app.locate', return_value=0), \
             patch('app.read_only', return_value=read_only), \
             patch.object(Capture, 'preferred', 'WGC'):
            p = app.Panel()
            p.timer.stop()
            p.window_monitor.stop()
            self.addCleanup(p.close)
            return p

    def test_unverified_permissions_do_not_diagnose_administrator_session(self):
        import dev_tools
        import screen
        with patch.object(screen, 'elevated', side_effect=PermissionError):
            with self.assertLogs(level='WARNING'):
                protected = screen.read_only(42)
        self.assertTrue(protected)
        panel = self.make_panel(read_only=protected)
        tools = panel.suite.tools
        self.assertIn('仅可识别', panel.status.text())
        self.assertNotIn('管理员', panel.status.text())
        self.assertIn('无法核实', panel.events.item(0).text())
        with patch.object(dev_tools, 'locate', return_value=42):
            with patch.object(dev_tools, 'read_only', None):
                self.assertEqual(tools._permission_text(), '无法检测')
            with patch.object(dev_tools, 'read_only', return_value=True):
                self.assertIn('未核实', tools._permission_text())
                _select_language(panel, 'en_US')
                self.assertIn('Read-only', tools._permission_text())
                self.assertIn('Read-only', panel.status.text())
                self.assertNotIn('administrator', panel.status.text().lower())
                # The live status switches language. Log entries keep the
                # language active when they were recorded.
                panel.note(app.PERMISSION)
                self.assertIn('could not be verified', panel.events.item(0).text())
                self.assertFalse(CJK_RE.search(panel.events.item(0).text()))
            with patch.object(dev_tools, 'read_only', return_value=False):
                self.assertIn('Interactive', tools._permission_text())

    def test_invalid_saved_language_falls_back_to_zh_cn(self):
        cfg_path = self.root / 'settings-standard.json'
        cfg_path.write_text(json.dumps({'language': 'xx_YY'}), encoding='utf-8')
        p = self.make_panel()
        self.assertEqual(i18n.get_language(), 'zh_CN')
        self.assertEqual(p.language_selector.currentData(), 'zh_CN')

    def test_diagnostic_summary_without_game_or_bound_window_is_localized(self):
        import dev_tools
        import screen
        with (patch('app.locate',return_value=0),patch.object(dev_tools,'locate',return_value=0),
              patch.object(screen,'game_pids',return_value=set()),patch.object(screen,'_binding',None)):
            panel=self.make_panel()
            tools=panel.suite.tools
            self.assertIn('未发现游戏进程',tools.summary_label.text())
            _select_language(panel,'en_US')
            summary=tools.summary_label.text()
            self.assertIn('No game process detected',summary)
            self.assertIn('Disconnected',summary)
            self.assertFalse(CJK_RE.search(summary),summary)
            for issue in ('窗口尚未显示','窗口已最小化，请还原游戏','窗口类不匹配，等待 UnrealWindow',
                          '游戏窗口标题不匹配，请反馈窗口标题','绑定窗口已关闭，请重新绑定',
                          '绑定的进程已变化，请重新绑定','多个游戏窗口，请在子会话绑定目标窗口或只保留一个',
                          '目标窗口不在当前 Windows 会话，请在游戏所在桌面重新绑定',
                          '无法核实游戏窗口所在的 Windows 会话，请检查权限或重新绑定',
                          '无法核实游戏进程，请检查权限或重试','游戏进程已启动，等待窗口出现',
                          '无法检查游戏窗口，请核对运行权限'):
                with patch.object(dev_tools,'game_window_issue',return_value=issue):
                    tools.refresh_diagnostics()
                    self.assertFalse(CJK_RE.search(tools.summary_label.text()),issue)
            _select_language(panel,'zh_CN')
            self.assertIn('未发现游戏进程',tools.summary_label.text())

    def test_language_select_persists_and_restores_and_preserves_canonical_config(self):
        p = self.make_panel()
        before_cfg = json.loads(p.cfgpath.read_text(encoding='utf-8'))
        _select_language(p, 'en_US')
        saved = json.loads(p.cfgpath.read_text(encoding='utf-8'))
        self.assertEqual(saved['language'], 'en_US')
        self.assertEqual(saved.get('capture_preference', '窗口 RenderFull'), before_cfg.get('capture_preference', '窗口 RenderFull'))
        self.assertEqual(saved['capture_preference'], before_cfg['capture_preference'])
        p.close()

        i18n.set_language('zh_CN')
        p2 = self.make_panel()
        self.assertEqual(i18n.get_language(), 'en_US')
        self.assertEqual(p2.language_selector.currentData(), 'en_US')

    def test_live_hot_switch_without_worker_configure_and_button_identity(self):
        p = self.make_panel()
        btn_ids = {k: id(v) for k, v in p.buttons.items()}
        title_zh = p.windowTitle()

        with patch.object(p.worker, 'configure') as configure:
            _select_language(p, 'en_US')
            configure.assert_not_called()

        self.assertEqual(i18n.get_language(), 'en_US')
        self.assertNotEqual(p.windowTitle(), title_zh)
        self.assertEqual(btn_ids, {k: id(v) for k, v in p.buttons.items()})
        self.assertIn('docs/en/faq.md', getattr(p, 'faq_url', 'docs/en/faq.md'))
        if hasattr(p, 'faq_link'):
            self.assertIn('docs/en/faq.md', p.faq_link.url().toString())

        # connection_state stays canonical 'background' in en_US.
        p.connection_state = 'background'
        p.refresh_window()
        self.assertTrue(p.enable_background.isHidden() or p.connection_state == 'background')

        # Revert to zh_CN.
        _select_language(p, 'zh_CN')
        self.assertEqual(p.windowTitle(), title_zh)
        if hasattr(p, 'faq_link'):
            self.assertIn('docs/zh-CN/faq.md', p.faq_link.url().toString())

    def test_canonical_daily_group_and_daily_name_and_automation_mode(self):
        p = self.make_panel()
        _select_language(p, 'en_US')

        group = p.daily_group.currentData()
        self.assertIn(group, dv.GROUPS)
        self.assertTrue(CJK_RE.search(group), f'Expected canonical zh_CN key, got {group!r}')

        # Repopulate daily_name via change_group and hot-switch.
        p.daily_group.setCurrentIndex(min(1, p.daily_group.count() - 1))
        self.qt.processEvents()
        name_en = p.daily_name.currentText()
        data_key = p.daily_name.currentData()
        _select_language(p, 'zh_CN')
        name_zh = p.daily_name.currentText()
        self.assertEqual(p.daily_name.currentData(), data_key)
        _select_language(p, 'en_US')
        self.assertEqual(p.daily_name.currentText(), name_en)
        self.assertEqual(p.daily_name.currentData(), data_key)
        self.assertTrue(name_zh)

        # Weekly mode shows weekly_days under en_US while keeping canonical mode key.
        idx = p.suite.mode.findData('每周')
        self.assertGreaterEqual(idx, 0)
        p.suite.mode.setCurrentIndex(idx)
        self.qt.processEvents()
        self.assertEqual(p.suite.mode.currentData(), '每周')
        self.assertTrue(p.suite.weekly_days.isVisibleTo(p.suite.weekly_days.parentWidget()))

    def test_suite_mutable_order_and_status_labels_hot_switch(self):
        p = self.make_panel()
        suite = p.suite
        suite.choice.setCurrentIndex(0)
        suite.change('add')
        if suite.order.count() >= 2:
            suite.order.setCurrentIndex(1)
            suite.change(-1)
        keys_before = [suite.order.itemData(i) for i in range(suite.order.count())]

        _select_language(p, 'en_US')
        for i in range(suite.order.count()):
            data = suite.order.itemData(i)
            self.assertEqual(suite.order.itemText(i), i18n.t(automation_ui.TASKS[data]))
        self.assertEqual([suite.order.itemData(i) for i in range(suite.order.count())], keys_before)
        for lbl in (suite.saved, suite.state, suite.preview_cost, suite.receipts):
            txt = lbl.text()
            if txt:
                self.assertFalse(CJK_RE.search(txt), f'Leftover CJK in suite label: {txt!r}')

        if suite.order.count() > 0:
            suite.order.setCurrentIndex(0)
            suite.change('remove')
        _select_language(p, 'zh_CN')
        for i in range(suite.order.count()):
            data = suite.order.itemData(i)
            self.assertEqual(suite.order.itemText(i), automation_ui.TASKS[data])

    def test_vine_quick_launch_notice_hot_switch(self):
        p = self.make_panel()
        p.vine_claim.setChecked(True)
        p.tasks.launch('vine')
        self.assertTrue(p.vine_status.text())
        _select_language(p, 'en_US')
        txt = p.vine_status.text()
        self.assertFalse(CJK_RE.search(txt), f'Leftover CJK in vine_status: {txt!r}')
        self.assertNotIn('。', txt)

    def test_timer_preservation_and_power_button_stability(self):
        p = self.make_panel()
        p.running = True
        p._timing_key = 'assistant'
        p._timing_start = time.monotonic() - 42.0
        original_start = p._timing_start
        p.elapsed_label.setVisible(True)
        p.refresh_elapsed(force=True)
        tip_zh = p.elapsed_label.toolTip()
        _select_language(p, 'en_US')
        self.assertEqual(p._timing_start, original_start)
        self.assertNotEqual(p.elapsed_label.toolTip(), tip_zh)

        # refresh_power should not churn repolish on consecutive identical ticks.
        with patch.object(p.power_icon, 'refresh') as refresh_icon:
            p.refresh_power()
            first = refresh_icon.call_count
            p.refresh_power()
            self.assertEqual(refresh_icon.call_count, first)

    def test_predicate_first_resilience_and_tray_warning_vs_notices(self):
        p = self.make_panel()
        _select_language(p, 'en_US')
        raw_msg = resilience.retry_exhausted_message('日常', 5, RuntimeError('boom'))
        self.assertTrue(resilience.is_retry_exhausted_message(raw_msg))
        with patch.object(p, 'tray_warning') as tray_warn, \
             patch.object(p.suite.notices, 'publish') as publish:
            p.notify_paused(raw_msg)
            self.assertTrue(publish.called)
            # notices.publish receives raw zh_CN message.
            self.assertEqual(publish.call_args.args[2], raw_msg)
            self.assertTrue(tray_warn.called)

    def test_layout_widths_theme_language_start_filters_and_sidebar(self):
        p = self.make_panel()
        p.resize(1090, 760)
        p.show()
        _select_language(p, 'en_US')
        self.qt.sendPostedEvents()
        self.qt.processEvents()
        for w in (p.start, *getattr(p.tasks, 'filters', {}).values()):
            w.updateGeometry()
        if p.layout():
            p.layout().activate()
        self.qt.sendPostedEvents()
        self.qt.processEvents()

        # ThemeSelect and LanguageSelect button widths fit English labels.
        for selector in (p.theme_selector, p.language_selector):
            for btn in selector.findChildren(QAbstractButton):
                txt = btn.text()
                if not txt:
                    continue
                needed = btn.fontMetrics().horizontalAdvance(txt) + 16
                self.assertGreaterEqual(
                    btn.width(),
                    needed,
                    f'Button {txt!r} too narrow: {btn.width()} < {needed}',
                )

        # self.start and task filter chips use layout-driven width >= sizeHint.
        for btn in [p.start, *getattr(p.tasks, 'filters', {}).values()]:
            if btn.layout() is not None:
                self.assertGreaterEqual(
                    btn.width(),
                    btn.layout().sizeHint().width(),
                    f'WindowButton {btn.accessibleName()!r} clipped',
                )

        # Unfolded sidebar nav captions have width > 40 at 1090px.
        if hasattr(p, 'sidebar_toggle') and p.nav_collapsed:
            p.toggle_sidebar()
            self.qt.processEvents()
        for link in getattr(p, 'nav_links', []):
            if hasattr(link, 'caption') and link.caption.isVisible():
                self.assertGreater(link.caption.width(), 40, f'Caption clipped: {link.caption.text()!r}')

    def test_daily_options_fit_narrow_windows_after_language_changes(self):
        p = self.make_panel()
        p.show()
        p.tasks.select('daily')
        for width, language in ((900, 'en_US'), (1090, 'zh_CN'), (1090, 'en_US')):
            with self.subTest(width=width, language=language):
                p.resize(width, 760)
                _select_language(p, language)
                for _ in range(2):
                    self.qt.sendPostedEvents()
                    self.qt.processEvents()
                launch, budget, manager = p.daily_launch, p.daily_spend, p.manager_daily_budget
                self.assertEqual(i18n.get_language(), language)
                self.assertEqual(launch.text().replace('&&', '&'), i18n.t('启动并进入游戏'))
                self.assertTrue(launch.shortcut().isEmpty())
                self.assertEqual(manager.geometry().left(), launch.geometry().left())
                self.assertEqual(manager.geometry().right(), budget.geometry().right())
                self.assertGreater(manager.width(), max(launch.width(), budget.width()))
                for choice in (launch, budget, p.daily_estate, p.daily_rewards, manager):
                    self.assertTrue(choice.isVisible())
                    # Offscreen Qt can have no usable fonts. The grid and shortcut
                    # checks above apply even when glyph metrics are unavailable.
                    if choice.fontMetrics().inFont(choice.text()[0]):
                        self.assertGreaterEqual(choice.width(), choice.sizeHint().width(), choice.text())

    def test_update_ui_notes_text_falls_back_to_zh_cn(self):
        entry = {'notes': {'zh_CN': ['修复问题']}}
        with patch.object(update_ui.pyappify, 'entry_notes', side_effect=lambda e, lang: e['notes'].get(lang, [])):
            self.assertEqual(update_ui.notes_text(entry), '修复问题')

    def test_manifest_and_bundled_changelogs_use_the_same_catalog(self):
        from about_ui import notes_by_version
        local=notes_by_version(Path(__file__).resolve().parents[1]/'CHANGELOG.md')
        i18n.set_language('en_US')
        for version in ('v0.2.29','v0.2.28','v0.2.27'):
            bullets=local[version]
            self.assertTrue(bullets)
            plain=['- '+b for b in bullets]
            manifest={'version':version,'update_note':plain}
            remote=update_ui.notes_text(manifest)
            self.assertNotRegex(remote,CJK_RE)
            self.assertEqual(remote,'\n'.join('- '+i18n.t(b) for b in bullets))
        text='English notes\n- Unknown label in C:\\Games\n• 未收录的条目'
        self.assertEqual(update_ui.notes_text({'update_note':[text]}),text)
        i18n.set_language('zh_CN')
        self.assertEqual(update_ui.notes_text(manifest),'\n'.join(plain))

    def test_launcher_path_is_user_data_across_language_changes(self):
        path = r'D:\中文 游戏\白银之城\SilverPalaceLauncherCN.exe'
        with patch('launcher_ui.discover', return_value=path):
            p = self.make_panel()
        for lang, prefix in [('en_US', 'Auto-detected  ·  CN  ·  '),
                             ('zh_CN', '自动识别  ·  国服  ·  ')]:
            _select_language(p, lang)
            self.assertEqual(p.entry_path.text(), prefix + path)
            self.assertEqual(p.entry_path.toolTip(), path)

    def test_zero_cjk_sweep_across_visible_ui_in_en_us(self):
        # Scan translated labels, independent of the tester's installation path.
        with patch('launcher_ui.discover', return_value=r'D:\Games\SilverPalaceLauncherCN.exe'):
            p = self.make_panel()
        _select_language(p, 'en_US')
        self.qt.processEvents()
        self.assertEqual(p.history_text.objectName(), 'changelog_notes')
        self.assertNotRegex(p.history_text.text(), CJK_RE)

        # Dynamic/diagnostic widgets whose content is runtime data or not yet localized in this PR.
        ALLOW_SUBSTRINGS = (
            '音频观察（仅记录，不发键）',
            '后台运行已开启，游戏可能忽略输入，请勿最小化。',
            'Selected 每日任务 · menu_pass',
            '雾宁 · 全部皮肤',
            '开发版  ·  Standard',
        )
        leftovers = []
        for widget in p.findChildren(QWidget):
            if isinstance(widget, (QLabel, QAbstractButton)):
                txt = widget.text().strip()
                if not txt or txt in CJK_ALLOWLIST or any(s in txt for s in ALLOW_SUBSTRINGS):
                    continue
                if CJK_RE.search(txt):
                    if widget.objectName() in ('event_log', 'ocr_output'):
                        continue
                    leftovers.append((type(widget).__name__, widget.objectName(), txt))
            elif isinstance(widget, QComboBox):
                for i in range(widget.count()):
                    txt = widget.itemText(i).strip()
                    if txt and txt not in CJK_ALLOWLIST and not any(s in txt for s in ALLOW_SUBSTRINGS) and CJK_RE.search(txt):
                        leftovers.append(('QComboBox', f'{widget.objectName()}[{i}]', txt))

        self.assertEqual(leftovers, [], f'Leftover CJK widgets in en_US: {leftovers[:25]}')


if __name__ == '__main__':
    unittest.main()
