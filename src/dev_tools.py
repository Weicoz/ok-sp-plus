"""Read-only developer pages: built-in scripts, templates and diagnostics.

Scripts are fixed built-in descriptions, never user code. Template inspection
compares a captured frame without sending input, redacts the UID strip and does
not save frames. Diagnostic archives reuse diagnostics.build_diagnostics.
"""
from dataclasses import dataclass
from pathlib import Path
from project_paths import ROOT, ASSETS
import re

import cv2
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QFileDialog, QLabel, QMessageBox, QWidget
from qfluentwidgets import ComboBox, FluentIcon as Icon

from diagnostics import VERSION, build_diagnostics
from panel_kit import Button, Glyph, caption, label, layout, rule, scroll, surface

try:
    from screen import CAPTURE_HEALTH, game_window_issue, locate, read_only, redact_preview_uid
except Exception:  # Keep the pages usable in offline UI tests.
    CAPTURE_HEALTH = game_window_issue = locate = read_only = redact_preview_uid = None


FRAME_SIZE = (1280, 720)
MAX_TEMPLATES = 2000

SCRIPTS = (
    dict(key='daily', title='每日任务', icon=Icon.CALENDAR, tint='manual',
         sources=('daily.py', 'daily_vision.py', 'daily_roam.py'),
         features='启动游戏与登录、待办/历练接手、派遣与日常奖励、咖啡补活跃'),
    dict(key='coffee', title='咖啡工坊', icon=Icon.CAFE, tint='manual',
         sources=('coffee.py', 'affairs.py', 'order_lookup.py'),
         features='日常末关与峰值营业、订单核对、制作结算，可中途接手并控制局数/体力'),
    dict(key='vine', title='红藤秘弈', icon=Icon.LIBRARY, tint='manual',
         sources=('vine.py', 'vine_rules.py', 'vine_vision.py'),
         features='自动进桌、出牌策略、逐关挑战、失败重试与体力领奖'),
    dict(key='hotel', title='希尔伯特旅馆', icon=Icon.HOME, tint='manual',
         sources=('hotel.py', 'hotel_route.py', 'hotel_chest.py', 'hotel_setup.py'),
         features='登记/续订入住、选卡过门、房间战斗、宝箱与退房'),
)
SCRIPT_KEYS = frozenset(item['key'] for item in SCRIPTS)

# Fixed built-in npz files. Nothing is loaded from user-provided paths or names.
TEMPLATE_BANKS = (
    ('daily_hud.npz', '每日任务', .77),
    ('affairs_hud.npz', '咖啡工坊', .80),
    ('order_templates.npz', '咖啡订单', .40),
    ('vine_hud.npz', '红藤秘弈', .80),
    ('vine_access.npz', '红藤入口', .80),
    ('hotel_hud.npz', '希尔伯特旅馆', .78),
    ('hotel_route.npz', '旅馆路线', .74),
    ('entry_hud.npz', '启动登录', .80),
    ('combat_hud.npz', '自动战斗', .76),
    ('simple_hud.npz', '简化战斗', .76),
    ('tutorial_hud.npz', '教学提示', .67),
    ('quest_hud.npz', '任务追踪', .68),
    ('anchors.npz', '通用按键', .79),
)


@dataclass(frozen=True)
class TemplateSpec:
    bank: str
    bank_label: str
    key: str
    source: str
    image: np.ndarray
    region: tuple
    threshold: float
    position: tuple = None

    @property
    def id(self):
        return self.bank + ':' + self.key

    @property
    def name(self):
        return self.key

    @property
    def title(self):
        return self.bank_label + ' · ' + self.key


def _asset_path(folder, name):
    candidates = []
    if folder is not None:
        base = Path(folder)
        if base.is_file():
            base = base.parent
        candidates.append(base / name)
    candidates.append(ASSETS / name)
    for path in candidates:
        if path.is_file():
            return path
    return None


def _template_array(value):
    if not isinstance(value, np.ndarray) or value.dtype != np.uint8:
        return None
    if value.ndim == 2:
        h, w = value.shape
    elif value.ndim == 3 and value.shape[2] == 3:
        h, w = value.shape[:2]
    else:
        return None
    if min(h, w) < 4 or h > FRAME_SIZE[1] or w > FRAME_SIZE[0]:
        return None
    return np.ascontiguousarray(value.copy())


def _read_position(data, key):
    meta = 'xy_' + key
    if meta not in data.files:
        return None
    try:
        value = np.asarray(data[meta])
        if value.shape == (2,) and np.issubdtype(value.dtype, np.number):
            return int(value[0]), int(value[1])
    except Exception:
        pass
    return None


def _region_for(position, width, height, pad=5):
    frame_w, frame_h = FRAME_SIZE
    x, y = position
    x = max(0, min(x, frame_w - width))
    y = max(0, min(y, frame_h - height))
    region = (max(0, x - pad), max(0, y - pad),
              min(frame_w, x + width + pad), min(frame_h, y + height + pad))
    if region[2] - region[0] < width or region[3] - region[1] < height:
        return (0, 0, frame_w, frame_h)
    return region


def load_templates(folder=None):
    """Load fixed built-in npz templates without pickle or user code."""
    specs = []
    for filename, bank_label, threshold in TEMPLATE_BANKS:
        path = _asset_path(folder, filename)
        if path is None:
            continue
        try:
            with np.load(path, allow_pickle=False) as data:
                keys = list(data.files)
                for key in keys:
                    if len(specs) >= MAX_TEMPLATES:
                        break
                    if key.startswith('xy_'):
                        continue
                    if filename == 'order_templates.npz' and not key.endswith(':gray'):
                        continue
                    try:
                        image = _template_array(data[key])
                    except Exception:
                        continue
                    if image is None:
                        continue
                    height, width = image.shape[:2]
                    position = _read_position(data, key)
                    if position is not None:
                        x = max(0, min(position[0], FRAME_SIZE[0] - width))
                        y = max(0, min(position[1], FRAME_SIZE[1] - height))
                        position = (x, y)
                        region = _region_for(position, width, height)
                    else:
                        region = (0, 0, FRAME_SIZE[0], FRAME_SIZE[1])
                    specs.append(TemplateSpec(
                        bank=path.stem, bank_label=bank_label, key=key,
                        source=filename, image=image, region=region,
                        threshold=float(threshold), position=position))
        except Exception:
            continue
    return specs


def _pixmap(image, max_width=None, max_height=None):
    if not isinstance(image, np.ndarray) or image.dtype != np.uint8:
        return QPixmap()
    data = image
    if data.ndim == 2:
        data = cv2.cvtColor(data, cv2.COLOR_GRAY2BGR)
    if data.ndim != 3 or data.shape[2] != 3:
        return QPixmap()
    data = np.ascontiguousarray(data)
    qimage = QImage(data.data, data.shape[1], data.shape[0], data.strides[0],
                    QImage.Format_BGR888).copy()
    pix = QPixmap.fromImage(qimage)
    if max_width is None or max_height is None or pix.isNull():
        return pix
    h, w = data.shape[:2]
    scale = min(max_width / max(1, w), max_height / max(1, h))
    if scale < 1:
        return pix.scaled(max_width, max_height, Qt.KeepAspectRatio,
                          Qt.FastTransformation)
    scale = min(scale, 4.)
    return pix.scaled(max(1, round(w * scale)), max(1, round(h * scale)),
                      Qt.KeepAspectRatio, Qt.FastTransformation)


def _redact_preview(pic):
    if redact_preview_uid is not None:
        try:
            return redact_preview_uid(pic)
        except Exception:
            pass
    h, w = pic.shape[:2]
    left = round(139 * w / 640)
    top = round(337 * h / 360)
    if left > 0 and top < h:
        block = max(4, min(10, round(w / 80)))
        strip = pic[top:h, :left]
        small = cv2.resize(strip, (max(1, left // block), max(1, (h - top) // block)),
                           interpolation=cv2.INTER_AREA)
        pic[top:h, :left] = cv2.resize(small, (left, h - top),
                                       interpolation=cv2.INTER_NEAREST)
    cv2.putText(pic, 'UID hidden', (4, max(12, h - 5)),
                cv2.FONT_HERSHEY_SIMPLEX, .35, (232, 237, 242), 1, cv2.LINE_AA)
    return pic


def _list_rows(widget, limit=80):
    if widget is None:
        return []
    try:
        count = widget.count()
        rows = []
        for index in range(min(count, limit)):
            item = widget.item(index)
            text = getattr(item, 'text', None)
            text = text() if callable(text) else str(item)
            if text:
                rows.append(str(text))
        return rows
    except Exception:
        if isinstance(widget, (list, tuple)):
            return [str(item) for item in widget[:limit]]
    return []


def _widget_text(widget):
    if widget is None:
        return ''
    text = getattr(widget, 'text', None)
    try:
        return str(text() if callable(text) else text or '')
    except Exception:
        return ''


def _flag(obj, name):
    try:
        return bool(getattr(obj, name, False))
    except Exception:
        return False


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class DeveloperTools:
    """Three scroll pages that can be mounted by the main window."""

    def __init__(self, panel, folder: Path):
        self.panel = panel
        self.folder = Path(folder) if folder is not None else None
        self.specs = load_templates(self.folder)
        self.current_index = 0 if self.specs else -1
        self.script_buttons = {}
        self.scripts = self._build_scripts()
        self.templates = self._build_templates()
        self.diagnostics = self._build_diagnostics()

    # Scripts
    def _build_scripts(self):
        area = scroll()
        body = layout(area.widget(), margins=(22, 19, 22, 24), gap=14)
        body.setAlignment(Qt.AlignTop)
        body.addWidget(label('开发 · 脚本', 24, True))
        body.addWidget(caption(
            '这里只列出内置脚本的来源和功能。没有代码编辑或执行入口；'
            '「查看任务」只打开已有任务设置，不启动任务。'))

        log_card = surface()
        box = layout(log_card, margins=(18, 15, 18, 15), gap=8)
        head = layout(None, True, gap=8)
        head.addWidget(label('面板日志预览', 14, True))
        head.addStretch()
        head.addWidget(Button('small', '刷新日志', Icon.SYNC, self.refresh_logs, 30))
        box.addLayout(head)
        box.addWidget(caption('读取主界面「日志」已有的运行记录和万能事务记录，不读取额外日志文件。'))
        self.script_log = label(self._panel_log_text(), 13, wrap=True)
        self.script_log.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.script_log.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.log_preview = self.script_log
        box.addWidget(self.script_log)
        body.addWidget(log_card)

        for spec in SCRIPTS:
            card = surface()
            box = layout(card, margins=(18, 15, 18, 15), gap=8)
            head = layout(None, True, gap=10)
            head.addWidget(Glyph(spec['icon'], spec['tint'], 19))
            head.addWidget(label(spec['title'], 16, True))
            head.addWidget(label(spec['key'], 12, ink='chip'))
            head.addStretch()
            button = Button('secondary', '查看任务', Icon.VIEW,
                            lambda checked=False, key=spec['key']: self.open_task(key), 34)
            button.setToolTip('打开「' + spec['title'] + '」任务设置，不启动任务')
            button.setAccessibleName(spec['title'] + ' · 查看任务')
            self.script_buttons[spec['key']] = button
            head.addWidget(button)
            box.addLayout(head)
            box.addWidget(label('来源：' + '、'.join('src/'+name for name in spec['sources']),
                                13, ink='dim', wrap=True))
            box.addWidget(label('功能：' + spec['features'], 13, wrap=True))
            body.addWidget(card)
        return area

    def _panel_log_text(self):
        sections = []
        for attr, title in (('events', '运行记录'), ('cafe_log', '万能事务记录')):
            rows = _list_rows(getattr(self.panel, attr, None), limit=40)
            if rows:
                sections.append(title + '\n' + '\n'.join(rows[:8]))
        return '\n\n'.join(sections) or (
            '暂无面板日志。启动任务或操作后，这里会显示主界面「日志」中的最近记录。')

    def refresh_logs(self, *_):
        if hasattr(self, 'script_log'):
            self.script_log.setText(self._panel_log_text())

    def open_task(self, key):
        if key not in SCRIPT_KEYS:
            return False
        opener = getattr(self.panel, 'open_task', None)
        if callable(opener):
            opener(key)
            return True
        return False

    # Templates
    def _build_templates(self):
        area = scroll()
        body = layout(area.widget(), margins=(22, 19, 22, 24), gap=14)
        body.setAlignment(Qt.AlignTop)
        body.addWidget(label('开发 · 模板', 24, True))
        body.addWidget(caption(
            '浏览内置模板的预览小图、匹配区域和阈值。只读检测只比较当前游戏画面，'
            '不发送键鼠输入，不保存截图；预览左下角 UID 已打码。'))

        viewer = surface()
        box = layout(viewer, margins=(18, 15, 18, 15), gap=10)
        row = layout(None, True, gap=10)
        box.addLayout(row)
        row.addWidget(label('模板库', 13, True))
        self.bank_combo = ComboBox()
        self.bank_combo.setFixedWidth(190)
        self.bank_combo.currentIndexChanged.connect(self._bank_changed)
        row.addWidget(self.bank_combo)
        row.addWidget(label('模板', 13, True))
        self.template_combo = ComboBox()
        self.template_combo.setFixedWidth(310)
        self.template_combo.currentIndexChanged.connect(self._template_changed)
        row.addWidget(self.template_combo)
        row.addStretch()

        preview_row = layout(None, True, gap=14)
        box.addLayout(preview_row)
        self.preview_label = QLabel('暂无可用模板')
        self.preview_label.setAlignment(Qt.AlignCenter)
        self.preview_label.setFixedSize(220, 160)
        self.preview_label.setStyleSheet(
            'background:#101016;color:#abb9c8;border-radius:6px;'
            'font:13px "Microsoft YaHei UI"')
        preview_row.addWidget(self.preview_label)
        details = layout(None, gap=5)
        preview_row.addLayout(details, 1)
        self.template_info = label('', 14, True, wrap=True)
        details.addWidget(self.template_info)
        self.region_label = label('', 13, ink='dim', wrap=True)
        details.addWidget(self.region_label)
        self.threshold_label = label('', 13, ink='dim', wrap=True)
        details.addWidget(self.threshold_label)
        details.addStretch()

        controls = layout(None, True, gap=10)
        box.addLayout(controls)
        self.probe_button = Button('go', '只读检测', Icon.CAMERA,
                                   self.request_probe, 36)
        self.probe_button.setToolTip('只读比较当前游戏画面，不发送输入、不保存画面')
        self.probe_button.setAccessibleName('只读检测')
        controls.addWidget(self.probe_button)
        self.template_status = label('等待选择模板', 13, ink='dim', wrap=True)
        controls.addWidget(self.template_status, 1)
        body.addWidget(viewer)

        result_card = surface()
        box = layout(result_card, margins=(18, 15, 18, 15), gap=10)
        box.addWidget(label('只读检测结果', 14, True))
        result_row = layout(None, True, gap=14)
        box.addLayout(result_row)
        self.live_label = QLabel('等待只读检测画面')
        self.live_label.setAlignment(Qt.AlignCenter)
        self.live_label.setFixedSize(320, 180)
        self.live_label.setStyleSheet(
            'background:#101016;color:#abb9c8;border-radius:6px;'
            'font:13px "Microsoft YaHei UI"')
        result_row.addWidget(self.live_label)
        right = layout(None, gap=8)
        result_row.addLayout(right, 1)
        self.result_label = label(
            '尚未检测。选择模板后点击「只读检测」，由主程序回传 1280×720 游戏画面进行只读匹配。',
            13, wrap=True)
        right.addWidget(self.result_label)
        right.addWidget(caption('结果仅在本机显示。预览左下角 UID 已打码，不保存原图或截图。'))
        right.addStretch()
        body.addWidget(result_card)

        self.template_preview = self.preview_label
        self.template_region = self.region_label
        self.template_threshold = self.threshold_label
        self.template_result = self.result_label
        self.live_preview = self.live_label
        self.inspect_button = self.probe_button
        self.inspect_status = self.template_status
        self._populate_templates()
        return area

    def _populate_templates(self):
        banks = []
        for spec in self.specs:
            if spec.bank not in banks:
                banks.append(spec.bank)
        self.bank_combo.blockSignals(True)
        self.bank_combo.clear()
        for bank in banks:
            name = next(spec.bank_label for spec in self.specs if spec.bank == bank)
            self.bank_combo.addItem(name, userData=bank)
        self.bank_combo.blockSignals(False)
        if banks:
            self.bank_combo.blockSignals(True)
            self.bank_combo.setCurrentIndex(0)
            self.bank_combo.blockSignals(False)
            self._bank_changed()
        else:
            self.current_index = -1
            self._show_template()

    def _bank_changed(self, *_):
        bank = self.bank_combo.currentData()
        rows = [(index, spec) for index, spec in enumerate(self.specs)
                if spec.bank == bank]
        self.template_combo.blockSignals(True)
        self.template_combo.clear()
        for index, spec in rows:
            self.template_combo.addItem(spec.key, userData=index)
        self.template_combo.blockSignals(False)
        if rows:
            position = next((pos for pos, (index, _) in enumerate(rows)
                             if index == self.current_index), 0)
            self.template_combo.setCurrentIndex(position)
            self.current_index = rows[position][0]
        else:
            self.current_index = -1
        self._show_template()

    def _template_changed(self, *_):
        index = self.template_combo.currentData()
        if isinstance(index, int) and 0 <= index < len(self.specs):
            self.current_index = index
            self._show_template()

    def select_template(self, bank_or_index, key=None):
        if key is not None:
            index = next((i for i, spec in enumerate(self.specs)
                          if spec.bank == str(bank_or_index) and spec.key == key), None)
        elif isinstance(bank_or_index, int):
            index = bank_or_index if 0 <= bank_or_index < len(self.specs) else None
        elif isinstance(bank_or_index, str):
            index = next((i for i, spec in enumerate(self.specs)
                          if spec.id == bank_or_index or spec.key == bank_or_index), None)
        else:
            index = None
        if index is None:
            return None
        spec = self.specs[index]
        self.current_index = index
        if hasattr(self, 'bank_combo'):
            bank_pos = self.bank_combo.findData(spec.bank)
            if bank_pos >= 0 and self.bank_combo.currentIndex() != bank_pos:
                self.bank_combo.blockSignals(True)
                self.bank_combo.setCurrentIndex(bank_pos)
                self.bank_combo.blockSignals(False)
            rows = [(i, item) for i, item in enumerate(self.specs)
                    if item.bank == spec.bank]
            self.template_combo.blockSignals(True)
            self.template_combo.clear()
            for i, item in rows:
                self.template_combo.addItem(item.key, userData=i)
            position = next((pos for pos, (i, _) in enumerate(rows) if i == index), 0)
            self.template_combo.setCurrentIndex(position)
            self.template_combo.blockSignals(False)
            self._show_template()
        return spec

    @property
    def current(self):
        if 0 <= self.current_index < len(self.specs):
            return self.specs[self.current_index]
        return None

    @property
    def current_template(self):
        return self.current

    def _show_template(self):
        spec = self.current
        if spec is None:
            self.preview_label.setText('暂无可用模板')
            self.template_info.setText('未找到内置 npz 模板')
            self.region_label.setText('匹配区域：—')
            self.threshold_label.setText('阈值：—')
            self.template_status.setText('没有可浏览的模板')
            self.probe_button.setEnabled(False)
            return
        self.preview_label.setText('')
        self.preview_label.setPixmap(_pixmap(spec.image, 210, 150))
        self.template_info.setText(spec.title + '\n来源：' + spec.source)
        x1, y1, x2, y2 = spec.region
        self.region_label.setText(
            f'匹配区域：({x1}, {y1}) – ({x2}, {y2}) · 1280×720')
        self.threshold_label.setText(
            f'阈值：{spec.threshold:.2f}（归一化相关）')
        self.template_status.setText(
            f'已选择 {spec.bank_label} · {spec.key} · 等待只读检测')
        self.probe_button.setEnabled(True)

    def request_probe(self, *_):
        suite=getattr(self.panel,'suite',None)
        if suite and (suite.running or suite.busy()):
            self.template_status.setText('请先停止任务后再检测模板')
            return False
        if suite and not locate():
            self.template_status.setText('未找到可用窗口，请先还原或绑定游戏')
            return False
        worker = getattr(self.panel, 'worker', None)
        if worker is None:
            self.template_status.setText('无法请求只读检测：未找到面板工作器')
            return False
        try:
            worker.probe = 'template'
        except Exception as exc:
            self.template_status.setText('无法请求只读检测：' + str(exc))
            return False
        spec = self.current
        name = '「' + spec.key + '」' if spec is not None else ''
        self.template_status.setText(
            f'已请求只读检测{name} · 等待游戏画面，不发送输入')
        return True

    def probe(self, *args):
        return self.request_probe(*args)

    def inspect(self, small):
        """Compare one 1280x720 BGR uint8 frame with the selected template."""
        if small is None:
            self.live_label.clear()
            self.result_label.setText('登录或验证页面已隐藏')
            self.template_status.setText('请进入游戏后再检测')
            return None
        spec = self.current
        if spec is None:
            return None
        if (not isinstance(small, np.ndarray) or small.shape != (720, 1280, 3)
                or small.dtype != np.uint8):
            return None
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        template = spec.image
        if template.ndim == 3:
            template = cv2.cvtColor(template, cv2.COLOR_BGR2GRAY)
        x1, y1, x2, y2 = spec.region
        roi = gray[y1:y2, x1:x2]
        height, width = template.shape[:2]
        if roi.shape[0] < height or roi.shape[1] < width:
            score = 0.
            u = v = 0
        else:
            result = cv2.matchTemplate(roi, template, cv2.TM_CCOEFF_NORMED)
            _, raw, _, (u, v) = cv2.minMaxLoc(result)
            score = float(raw) if np.isfinite(raw) else 0.
            patch = roi[v:v + height, u:u + width]
            template_std = float(template.std())
            patch_std = float(patch.std())
            if template_std > 0 and patch_std < .55 * template_std:
                score = 0.
            elif template_std <= 0 and patch_std < 1.:
                score = 0.
        matched = bool(score >= spec.threshold)
        left, top = x1 + int(u), y1 + int(v)
        box = (left, top, left + width, top + height)

        preview = cv2.resize(small, (640, 360), interpolation=cv2.INTER_AREA)
        if matched:
            sx, sy = 640 / 1280, 360 / 720
            cv2.rectangle(preview,
                          (round(box[0] * sx), round(box[1] * sy)),
                          (round(box[2] * sx), round(box[3] * sy)),
                          (76, 240, 132), 2)
        _redact_preview(preview)
        if hasattr(self, 'live_label'):
            self.template_status.setText('只读检测已完成')
            self.live_label.setText('')
            self.live_label.setPixmap(_pixmap(preview, 320, 180))
            self.result_label.setText(
                ('命中' if matched else '未命中')
                + f' · {spec.key} · 分数 {score:.3f} / 阈值 {spec.threshold:.2f}'
                + f' · 区域 {box[0]},{box[1]}'
                + ' · 未发送输入，未保存画面')
        return {
            'bank': spec.bank,
            'key': spec.key,
            'template': spec.id,
            'score': score,
            'threshold': spec.threshold,
            'matched': matched,
            'region': spec.region,
            'box': box,
            'preview': preview,
        }

    # Diagnostics
    def _build_diagnostics(self):
        area = scroll()
        body = layout(area.widget(), margins=(22, 19, 22, 24), gap=14)
        body.setAlignment(Qt.AlignTop)
        body.addWidget(label('开发 · 诊断', 24, True))
        body.addWidget(caption(
            '汇总当前采集尺寸、DPI、权限和输入方式。导出复用原诊断包功能，'
            '只写入脱敏后的日志、状态和环境信息，默认不包含截图。'))
        card = surface()
        box = layout(card, margins=(18, 15, 18, 15), gap=10)
        head = layout(None, True, gap=8)
        head.addWidget(label('当前环境摘要', 14, True))
        head.addStretch()
        self.refresh_button = Button('small', '刷新信息', Icon.SYNC,
                                     self.refresh_diagnostics, 30)
        head.addWidget(self.refresh_button)
        box.addLayout(head)
        self.summary_label = label('', 13, wrap=True)
        self.summary_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.summary_label.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        box.addWidget(self.summary_label)
        rule(box)
        row = layout(None, True, gap=10)
        box.addLayout(row)
        self.export_button = Button('go', '导出诊断包', Icon.DOWNLOAD,
                                    self.export, 36)
        self.export_button.setToolTip('导出脱敏诊断包，不包含截图')
        self.export_button.setAccessibleName('导出诊断包')
        row.addWidget(self.export_button)
        row.addStretch()
        box.addWidget(caption(
            '导出内容由原 diagnostics.py 生成：默认不含截图，日志和配置中的'
            '本机路径及凭据字段会过滤。'))
        body.addWidget(card)
        self.diag_summary = self.summary_label
        self.refresh_diagnostics()
        return area

    def _health(self):
        try:
            if CAPTURE_HEALTH is not None:
                snapshot = CAPTURE_HEALTH.snapshot()
                if isinstance(snapshot, dict):
                    return snapshot
        except Exception:
            pass
        return {}

    def _permission_text(self):
        try:
            if not callable(locate):
                return '无法检测'
            window = locate()
            if not window:
                connection = _widget_text(getattr(self.panel, 'connection', None))
                return '未检测到游戏窗口 · ' + game_window_issue() + (
                    '（主界面：' + connection + '）' if connection else '')
            observed = bool(read_only(window)) if callable(read_only) else False
            return '仅识别（权限不足）' if observed else '可交互（权限一致）'
        except Exception as exc:
            return '无法检测：' + type(exc).__name__

    def _config(self):
        worker = getattr(self.panel, 'worker', None)
        cfg = getattr(worker, 'cfg', None)
        return cfg if isinstance(cfg, dict) else {}

    def _input_text(self):
        cfg = self._config()
        background = cfg.get('background')
        if background is None:
            buttons = getattr(self.panel, 'buttons', None)
            if isinstance(buttons, dict):
                toggle = buttons.get('background')
                if toggle is not None and hasattr(toggle, 'isChecked'):
                    try:
                        background = bool(toggle.isChecked())
                    except Exception:
                        pass
        if background is True:
            return 'PostMessage · 后台输入'
        if background is False:
            return 'SendInput · 前台输入'
        return _widget_text(getattr(self.panel, 'input_mode', None)) or '未知'

    def _summary_text(self):
        snapshot = self._health()
        window = snapshot.get('window') if isinstance(snapshot, dict) else None
        if not isinstance(window, dict):
            window = {}
        width = _int(window.get('width'))
        height = _int(window.get('height'))
        if not width or not height:
            status = _widget_text(getattr(self.panel, 'status', None))
            found = re.search(r'(\d{3,5})\s*[×x]\s*(\d{3,5})', status)
            if found:
                width, height = int(found.group(1)), int(found.group(2))
        dpi = _int(window.get('dpi'))
        backend = str(snapshot.get('backend') or '') if isinstance(snapshot, dict) else ''
        preferred = str(snapshot.get('preferred') or '') if isinstance(snapshot, dict) else ''
        if not backend:
            backend = _widget_text(getattr(self.panel, 'method', None)) or '未知'
        if not preferred:
            preferred = str(getattr(self.panel, 'capture_preference', '') or '')
        capture = backend + (
            f'（优先 {preferred}）' if preferred and preferred != backend else '')
        cfg = self._config()
        cursor = cfg.get('cursor_sync', getattr(self.panel, 'cursor_sync', False))
        return '\n'.join((
            f'采集尺寸：{width} × {height}' if width and height else '采集尺寸：尚未采集',
            f'DPI：{dpi}' if dpi else 'DPI：尚未采集',
            '权限：' + self._permission_text(),
            '输入方式：' + self._input_text(),
            '截图方式：' + capture,
            '光标同步：' + ('开' if cursor else '关'),
            '版本：' + str(VERSION),
        ))

    def refresh_diagnostics(self, *_):
        if hasattr(self, 'summary_label'):
            self.summary_label.setText(self._summary_text())

    def _state(self):
        panel = self.panel
        worker = getattr(panel, 'worker', None)
        return {
            'version': VERSION,
            'status': _widget_text(getattr(panel, 'status', None)),
            'goal': _widget_text(getattr(panel, 'goal', None)),
            'running': _flag(panel, 'running'),
            'entering': _flag(panel, 'entering'),
            'brewing': _flag(panel, 'brewing'),
            'hotel_active': _flag(panel, 'hotel_active'),
            'capture_preference': getattr(panel, 'capture_preference', ''),
            'cursor_sync': _flag(panel, 'cursor_sync'),
            'worker': {
                'live': _flag(worker, 'live'),
                'preparing': _flag(worker, 'preparing'),
                'combat_paused': _flag(worker, 'combat_paused'),
                'checked': _flag(worker, 'checked'),
                'version': _int(getattr(worker, 'version', 0)),
            },
        }

    def _events(self):
        return list(reversed(_list_rows(getattr(self.panel, 'events', None), limit=1000)))

    def _replay(self):
        journal = getattr(getattr(self.panel, 'worker', None), 'journal', None)
        try:
            if hasattr(journal, 'snapshot'):
                return journal.snapshot() or ()
        except Exception:
            pass
        return ()

    def _logs_dir(self):
        candidates = []
        for owner in (self.panel, getattr(self.panel, 'window_panel', None)):
            for attr in ('logs', 'logs_dir'):
                value = getattr(owner, attr, None)
                if value:
                    candidates.append(Path(value))
        if self.folder is not None:
            base = self.folder
            if base.is_file():
                base = base.parent
            candidates.extend((base, base / 'runtime'))
        for candidate in candidates:
            try:
                if (candidate / 'assistant.log').is_file():
                    return candidate
            except OSError:
                continue
        if candidates:
            return candidates[0]
        if self.folder is not None:
            base = self.folder
            if base.is_file():
                base = base.parent
            return base if base.name == 'runtime' else base / 'runtime'
        return ROOT / 'runtime'

    def export(self, *_):
        return self.export_diagnostics()

    def export_diagnostics(self, destination=None):
        if destination is not None and not isinstance(destination, (str, Path)):
            destination = None
        parent = self.panel if isinstance(self.panel, QWidget) else None
        if destination is None:
            destination, _ = QFileDialog.getSaveFileName(
                parent, '导出诊断包', 'OK-SP-diagnostics.zip', '诊断包 (*.zip)')
            if not destination:
                return None
        destination = str(destination)
        if not destination.lower().endswith('.zip'):
            destination += '.zip'
        try:
            path = build_diagnostics(
                destination,
                logs_dir=self._logs_dir(),
                cfg=self._config(),
                events=self._events(),
                state=self._state(),
                health=self._health(),
                replay=self._replay(),
            )
            QMessageBox.information(
                parent, '诊断包',
                '诊断包已保存：\n' + str(path)
                + '\n\n默认不含截图；日志和配置中的本机路径已过滤。')
            return path
        except Exception as exc:
            QMessageBox.warning(parent, '诊断包', '导出失败：' + str(exc))
            return None
