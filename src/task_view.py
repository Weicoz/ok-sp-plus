"""Filterable task list. Navigation never sends commands to the game."""
from dataclasses import dataclass
import i18n
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QStackedWidget, QSizePolicy, QHBoxLayout
from qfluentwidgets import FluentIcon as Icon
from panel_kit import (Button, WindowButton, Glyph, RunIcon, label, caption, surface, layout, scroll, rule,
                       toggle, font)

@dataclass(frozen=True)
class Task:
    name: str
    hint: str
    icon: Icon
    group: str
    tag: str = ''


TASKS = {
    'vine': Task('红藤秘弈', '自动进桌或中途接手，反复挑战当前角色当前关卡或逐关挑战', Icon.LIBRARY, 'manual'),
    'daily': Task('每日任务', '可从登录、月卡、历练、派遣或奖励页接手', Icon.CALENDAR, 'manual'),
    'coffee': Task('咖啡工坊', '日常与峰值营业，可从导航、制作或结算页接手', Icon.CAFE, 'manual'),
    'auto_combat': Task('自动战斗', '简化模式或自动循环（测试），跟随「后台运行」设置', Icon.GAME, 'trigger', 'battle'),
    'talk': Task('跳过剧情', '游戏光标出现后，自动点击跳过按钮、右上角快进或剧情梗概中的跳过剧情', Icon.CHAT, 'trigger'),
    'quest': Task('跟随追踪任务', '根据任务目标和紫色标记移动', Icon.MOVE, 'trigger', 'explore'),
    'hotel': Task('希尔伯特旅馆', '推荐编队、自动过门与房间战斗', Icon.HOME, 'manual', 'battle'),
}
FILTERS = {
    'all': ('全部', Icon.TILES, 'manual'),
    'manual': ('手动', Icon.SCROLL, 'mint'),
    'trigger': ('触发任务', Icon.STOP_WATCH, 'trigger'),
    'explore': ('探索', Icon.MOVE, 'lilac'),
    'battle': ('战斗', Icon.GAME, 'gold')
}


class TaskGroup:
    def __init__(self, group, column):
        self.box = surface()
        self.box.setMinimumWidth(254)
        self.box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        stack = layout(self.box)
        header = Button('group', height=45)
        title, icon, tint = FILTERS[group]
        i18n.bind_attr(header, 'setAccessibleName', title)
        bar = layout(header, True, (15,0,16,0), 10)
        bar.addWidget(Glyph(icon, tint, 18))
        bar.addWidget(label(title, 14, True))
        self.count = label('', 12, ink='chip', tr=False)
        bar.addWidget(self.count, 0, Qt.AlignVCenter)
        bar.addStretch()
        self.arrow = Glyph(Icon.UP, 'dim', 10)
        bar.addWidget(self.arrow)
        stack.addWidget(header)
        self.area = scroll()
        stack.addWidget(self.area, 1)
        self.rows = layout(self.area.widget(), margins=(6,6,12,6), gap=4)
        self.rows.setAlignment(Qt.AlignTop)
        self.collapsed = False
        self.limit = 16777215
        header.clicked.connect(self.fold)
        column.addWidget(self.box, 1)

    def fold(self):
        self.collapsed = not self.collapsed
        self.arrow.symbol = Icon.DOWN if self.collapsed else Icon.UP
        self.arrow.refresh()
        self.area.setVisible(not self.collapsed)
        self.box.setMaximumHeight(47 if self.collapsed else self.limit)

    def update(self, count, limited):
        self.count.setText(str(count))
        self.box.setVisible(bool(count))
        self.limit = 59+count*64 if limited else 16777215
        if not self.collapsed:
            self.box.setMaximumHeight(self.limit)


class Tasks(QWidget):
    def __init__(self, owner, cfg):
        super().__init__()
        self.p = owner
        self.spec = dict(TASKS)
        self.filters, self.rows, self.quick, self.pages = {}, {}, {}, {}
        self.actions, self.reset, self.forms = {}, {}, {}
        self.selected = None
        main = layout(self, margins=(19,17,19,17), gap=15)
        head = QHBoxLayout()
        main.addLayout(head)
        head.setSpacing(17)
        head.addWidget(label('任务', 24, True))
        strip = surface()
        buttons = layout(strip, True, (4,3,4,3), 3)
        head.addWidget(strip)
        head.addStretch()
        for key, (name, icon, tint) in FILTERS.items():
            items = self.matches(key)
            if not items:
                continue
            b = WindowButton('filter', height=31)
            b.setCheckable(True)
            i18n.bind_attr(b, 'setAccessibleName', name)
            b.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
            b.setMinimumWidth(72)
            row = layout(b, True, (10,0,10,0), 7)
            row.addWidget(Glyph(icon, tint, 17))
            b.caption = label(name, 13)
            row.addWidget(b.caption)
            row.addWidget(label(str(len(items)), 11, ink='count', tr=False), 0, Qt.AlignVCenter)
            b.clicked.connect(lambda checked, k=key: self.filter(k))
            buttons.addWidget(b)
            self.filters[key] = b
        self._i18n_cb = self._on_locale_change
        i18n.on_change(self._i18n_cb)
        body = QHBoxLayout()
        body.setSpacing(15)
        main.addLayout(body, 1)
        left = QWidget()
        self.column = column = layout(left, gap=12)
        column.setAlignment(Qt.AlignTop)
        self.groups = {g:TaskGroup(g, column) for g in ('manual', 'trigger')}
        body.addWidget(left, 40)
        self.detail = QStackedWidget()
        self.detail.setObjectName('panel')
        self.detail.setMinimumWidth(440)
        body.addWidget(self.detail, 60)
        for key, t in self.spec.items():
            self.add_row(key, t, cfg)

    def matches(self, key):
        return [k for k,t in self.spec.items() if key in ('all', t.group, t.tag)]

    def add_row(self, key, t, cfg):
        item = Button('task', height=60)
        item.setCheckable(True)
        i18n.bind_attr(item, 'setAccessibleName', t.name)
        i18n.bind_attr(item, 'setToolTip', t.hint)
        item.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row = layout(item, True, (15,0,12,0), 13)
        row.addWidget(Glyph(t.icon, t.group, 23))
        labels = QWidget()
        labels.setAttribute(Qt.WA_TransparentForMouseEvents)
        lines = layout(labels, gap=3)
        lines.setAlignment(Qt.AlignVCenter)
        lines.addWidget(label(t.name, 14, True, elide=True))
        lines.addWidget(label(t.hint, 12, ink='dim', elide=True))
        row.addWidget(labels, 1)
        self.rows[key] = item
        if t.group == 'manual':
            run = Button('small', icon=RunIcon.PLAY, height=32)
            run.setFixedWidth(32)
            run.clicked.connect(lambda: self.launch(key))
            self.quick[key] = run
        else:
            run = toggle(cfg[key], t.name)
            self.p.buttons[key] = run
            run.checkedChanged.connect(self.p.sync)
        row.addWidget(run)
        item.clicked.connect(lambda: self.select(key))
        self.groups[t.group].rows.addWidget(item)

    def detail_page(self, key, action, reset=None):
        t = self.spec[key]
        panel = QWidget()
        self.pages[key] = panel
        self.detail.addWidget(panel)
        body = layout(panel, margins=(22,21,22,16), gap=12)
        heading = QHBoxLayout()
        body.addLayout(heading)
        if key=='daily':
            titles=layout(None,gap=4)
            titles.addWidget(label(t.name,20,True))
            titles.addWidget(self.p.daily_status)
            heading.addLayout(titles,1)
        else:
            heading.addWidget(label(t.name,20,True))
            heading.addStretch()
        heading.addWidget(action)
        self.actions[key] = action
        if key!='daily':body.addWidget(caption(t.hint))
        tabs = QHBoxLayout()
        active = surface('clear')
        tab = layout(active, True, (8,6,10,9), 7)
        tab.addWidget(Glyph(Icon.SETTING, 'ink', 15))
        tab.addWidget(label('设置', 13, True))
        active.setStyleSheet('QFrame#clear {border-bottom:2px solid #078aea}')
        tabs.addWidget(active)
        tabs.addStretch()
        if reset is not None:
            restore = Button('flat', '重置配置', Icon.RETURN, reset, 30)
            i18n.bind_attr(restore, 'setToolTip', '恢复本任务的默认参数，保留任务总开关')
            tabs.addWidget(restore)
            self.reset[key] = restore
        body.addLayout(tabs)
        area = scroll()
        body.addWidget(area, 1)
        content = layout(area.widget(), margins=(0,1,6,6), gap=12)
        content.setAlignment(Qt.AlignTop)
        box = surface('inset')
        self.forms[key] = layout(box)
        content.addWidget(box)
        return content

    def filter(self, key):
        visible = self.matches(key)
        for k, button in self.filters.items():
            button.setChecked(k==key)
            button.caption.setFont(font(13, k==key))
        for k, item in self.rows.items():
            item.setVisible(k in visible)
        for g, group in self.groups.items():
            count = sum(self.spec[k].group==g for k in visible)
            group.update(count, g=='manual' and count<len(visible))
            self.column.setStretchFactor(group.box, 1+count)
            if count and group.collapsed:
                group.fold()
        self.select(self.selected if self.selected in visible else visible[0])

    def select(self, key):
        self.selected = key
        self.detail.setCurrentWidget(self.pages[key])
        for k, item in self.rows.items():
            item.setChecked(k==key)
        self.groups[self.spec[key].group].area.ensureWidgetVisible(self.rows[key], 0, 3)

    def launch(self, key):
        self.select(key)
        # Paid runs require the named action in the details pane.
        if key=='daily' and self.p.daily_uses_items() and not self.p.entering:
            if not self.blocked_by_queue(key):
                self.p.entry_note('尚未启动，核对预算后点右上角「运行任务」')
            return
        if key=='vine' and self.p.vine_claim.isChecked() and not self.p.brewing:
            if self.blocked_by_queue(key):return
            notice='已开启领奖，将消耗空闲行程至不足 5 点。确认后点击右上角「自动闯关」。'
            if hasattr(self.p, 'set_vine_status'):
                self.p.set_vine_status(notice)
            else:
                self.p.vine_status.setText(i18n.translate_event(notice))
            return
        if key=='coffee' and self.p.cafe_claim.isChecked() and not self.p.brewing:
            if not self.blocked_by_queue(key):
                self.p.fee_hint.setText(i18n.t('尚未启动，核对领奖和保留体力后点右上角「开始制作」'))
            return
        self.actions[key].click()

    def blocked_by_queue(self, key):
        suite=getattr(self.p,'suite',None)
        return bool(suite is not None and not getattr(suite,'running',False)
                    and hasattr(suite,'unresolved') and suite.unresolved(key))

    def _on_locale_change(self):
        for b in self.filters.values():
            if b.layout():
                b.layout().invalidate()
                b.setMinimumWidth(max(72, b.layout().sizeHint().width()))
            b.updateGeometry()
        if self.actions and all(k in self.actions for k in self.quick) and all(k in self.actions for k in self.p.buttons if k in self.spec):
            self.refresh()

    def refresh(self):
        p = self.p
        for k, button in self.quick.items():
            action = self.actions[k]
            button.setEnabled(action.isEnabled())
            paid = ((k=='vine' and p.vine_claim.isChecked()) or (k=='daily' and p.daily_uses_items())
                    or (k=='coffee' and p.cafe_claim.isChecked()))
            stop = action.symbol is RunIcon.STOP
            button.symbol = RunIcon.STOP if stop else Icon.VIEW if paid else RunIcon.PLAY
            button.refresh()
            name = (i18n.t('停止') if stop else i18n.t('查看消耗预算') if paid else action.text())
            if k=='vine' and paid and not stop:name=i18n.t('查看领奖设置')
            if k=='coffee' and paid and not stop:name=i18n.t('查看保留体力设置')
            button.setToolTip(i18n.t(self.spec[k].name)+' · '+name)
            button.setAccessibleName(button.toolTip())
        for k, action in self.actions.items():
            if k not in self.quick:
                switch = p.buttons[k]
                action.setEnabled(switch.isEnabled())
                i18n.bind_attr(action, 'setText', '关闭任务' if switch.isChecked() else '启用任务')
        for btn in self.reset.values():
            btn.setEnabled(not (p.brewing or p.entering or p.hotel_active))
