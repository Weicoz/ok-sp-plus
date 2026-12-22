"""Offline developer-tool pages: read-only navigation, templates and diagnostics."""
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np
from PySide6.QtWidgets import QApplication, QWidget

import dev_tools
from dev_tools import DeveloperTools


class FakeList:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def count(self):
        return len(self.rows)

    def item(self, index):
        return SimpleNamespace(text=lambda: self.rows[index])


class DeveloperPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.enterContext(patch.object(dev_tools, 'locate', return_value=0))
        self.worker = SimpleNamespace(probe=False)
        self.panel = SimpleNamespace(
            worker=self.worker,
            open_task=Mock(),
            events=FakeList(['12:00:00 运行第一行', '12:00:01 运行第二行']),
            cafe_log=FakeList(['12:00:02 咖啡订单']),
        )
        self.tools = DeveloperTools(self.panel, self.folder)

    def test_window_diagnosis_is_shown_when_not_connected(self):
        with patch.object(dev_tools,'game_window_issue',return_value='窗口已最小化'):
            self.tools.refresh_diagnostics()
            self.assertIn('窗口已最小化',self.tools.summary_label.text())

    def test_three_scroll_pages_and_builtin_scripts_are_read_only(self):
        for name in ('scripts', 'templates', 'diagnostics'):
            page = getattr(self.tools, name)
            self.assertIsInstance(page, QWidget)
            self.assertTrue(callable(getattr(page, 'widget', None)))
        text = self._text(self.tools.scripts)
        for word in ('daily.py', 'coffee.py', 'vine.py', 'hotel.py',
                     '每日任务', '咖啡工坊', '红藤秘弈', '希尔伯特旅馆',
                     '运行第一行', '咖啡订单', '查看任务'):
            self.assertIn(word, text)
        for key in ('daily', 'coffee', 'vine', 'hotel'):
            self.tools.script_buttons[key].click()
        self.assertEqual(
            [call.args[0] for call in self.panel.open_task.call_args_list],
            ['daily', 'coffee', 'vine', 'hotel'])
        self.panel.open_task.reset_mock()
        self.assertFalse(self.tools.open_task('custom-code'))
        self.panel.open_task.assert_not_called()
        self.panel.events.rows.insert(0, '12:00:03 新日志')
        self.tools.refresh_logs()
        self.assertIn('新日志', self.tools.script_log.text())

    def test_template_preview_probe_and_read_only_inspection(self):
        self.assertTrue(self.tools.specs)
        spec = next(
            item for item in self.tools.specs
            if item.position is not None and float(item.image.std()) > 5
            and item.position[1] + item.image.shape[0] < 674)
        self.tools.select_template(spec.id)
        self.assertEqual(self.tools.current, spec)
        self.assertFalse(self.tools.preview_label.pixmap().isNull())
        self.assertIn('匹配区域', self.tools.region_label.text())
        self.assertIn('阈值', self.tools.threshold_label.text())
        self.assertIn(f'{spec.threshold:.2f}', self.tools.threshold_label.text())

        self.tools.probe_button.click()
        self.assertEqual(self.worker.probe, 'template')

        frame = np.zeros((720, 1280, 3), np.uint8)
        image = spec.image
        if image.ndim == 2:
            patch = np.repeat(image[:, :, None], 3, axis=2)
        else:
            patch = image
        x, y = spec.position
        h, w = patch.shape[:2]
        frame[y:y + h, x:x + w] = patch
        frame[674:720, 0:260] = (
            np.arange(46 * 260 * 3, dtype=np.uint16).reshape(46, 260, 3) % 251
        ).astype(np.uint8)
        before = frame.copy()
        files_before = sorted(self.folder.rglob('*'))
        result = self.tools.inspect(frame)
        self.assertIsNotNone(result)
        self.assertTrue(result['matched'])
        self.assertGreaterEqual(result['score'], spec.threshold)
        self.assertEqual(result['preview'].shape, (360, 640, 3))
        self.assertTrue(np.array_equal(frame, before))
        self.assertEqual(sorted(self.folder.rglob('*')), files_before)
        raw = cv2.resize(before, (640, 360), interpolation=cv2.INTER_AREA)
        self.assertFalse(np.array_equal(
            result['preview'][337:360, :139], raw[337:360, :139]))
        self.assertIn('命中', self.tools.result_label.text())
        for bad in (None, np.zeros((720, 1280), np.uint8),
                    np.zeros((720, 1280, 3), np.float32),
                    np.zeros((7, 7, 3), np.uint8)):
            self.assertIsNone(self.tools.inspect(bad))

    def test_diagnostics_summary_and_existing_redacted_export(self):
        logs = self.folder / 'runtime'
        logs.mkdir()
        (logs / 'assistant.log').write_text(
            'ok D:\\Users\\Alice\\ok-sp\nboard ready\n', encoding='utf8')
        events = FakeList(['12:00:00 打开 D:\\Users\\Alice\\file.txt'])
        panel = SimpleNamespace(
            worker=SimpleNamespace(
                probe=False,
                cfg={'background': True, 'cursor_sync': True, 'token': 'topsecret'},
                live=True, preparing=False, combat_paused=False, checked=True,
                version=3, journal=SimpleNamespace(snapshot=lambda: [
                    {'seq': 1, 'kind': 'state', 'label': '走 D:\\Users\\Alice\\map'}])),
            status=SimpleNamespace(text=lambda: '后台运行 · WGC / 1280 × 720'),
            goal=SimpleNamespace(text=lambda: '测试'),
            connection=SimpleNamespace(text=lambda: '后台'),
            running=True, entering=False, brewing=False, hotel_active=False,
            capture_preference='WGC', cursor_sync=True, events=events,
        )
        snapshot = {
            'window': {'width': 1280, 'height': 720, 'dpi': 144},
            'backend': 'WGC', 'preferred': 'WGC',
        }
        with patch.object(dev_tools, 'CAPTURE_HEALTH',
                          SimpleNamespace(snapshot=lambda: snapshot)), \
                patch.object(dev_tools, 'locate', return_value=42), \
                patch.object(dev_tools, 'read_only', return_value=False):
            tools = DeveloperTools(panel, self.folder)
            summary = tools.summary_label.text()
            for word in ('采集尺寸', '1280 × 720', 'DPI', '144', '权限',
                         '可交互', '输入方式', 'PostMessage'):
                self.assertIn(word, summary)
            destination = self.folder / 'diagnostics.zip'
            with patch.object(dev_tools.QMessageBox, 'information') as info, \
                    patch.object(dev_tools.QMessageBox, 'warning') as warning:
                path = tools.export_diagnostics(destination)
            self.assertEqual(path, destination)
            info.assert_called_once()
            warning.assert_not_called()
        with zipfile.ZipFile(destination) as archive:
            names = set(archive.namelist())
            self.assertFalse(any(name.endswith(('.png', '.jpg', '.bmp')) for name in names))
            config = archive.read('config-redacted.json').decode('utf8')
            self.assertNotIn('topsecret', config)
            self.assertIn('<redacted>', config)
            log = archive.read('assistant.log').decode('utf8')
            self.assertIn('<path>', log)
            self.assertNotIn('Alice', log)

    @staticmethod
    def _text(widget):
        found = []
        for child in widget.findChildren(QWidget):
            if hasattr(child, 'text') and callable(child.text):
                try:
                    found.append(child.text())
                except Exception:
                    pass
        return ' '.join(found)


if __name__ == '__main__':
    unittest.main()
