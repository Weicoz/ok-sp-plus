"""Persistent, validated key bindings that update actions.SCANS and VIRTUAL.

The short forward step always follows the forward binding. F8/Esc stay reserved.
"""
from pathlib import Path
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from qfluentwidgets import ComboBox
from shiboken6 import isValid as _qt_is_valid

import i18n
from config_store import atomic_write_text
from panel_kit import Button, caption, label, layout, rule, scroll, surface

FILE='key_bindings.json'
LABELS={'F':'交互','settings_prev':'菜单左','settings_next':'菜单右',
        'todo':'待办','hotel_card':'旅馆选卡','Space':'跳跃','dodge':'闪避',
        'walk':'前进与短步','left':'向左','back':'后退','right':'向右'}
ACTIONS=tuple(LABELS)
DEFAULTS={'F':'F','settings_prev':'Q','settings_next':'E','todo':'F2',
          'hotel_card':'2','Space':'Space','dodge':'Shift',
          'walk':'W','left':'A','back':'S','right':'D'}

_LETTERS='ABCDEFGHIJKLMNOPQRSTUVWXYZ'
_LETTER_SCANS=(0x1E,0x30,0x2E,0x20,0x12,0x21,0x22,0x23,0x17,0x24,0x25,0x26,0x32,
               0x31,0x18,0x19,0x10,0x13,0x1F,0x14,0x16,0x2F,0x11,0x2D,0x15,0x2C)
_DIGITS='1234567890'
_DIGIT_SCANS=(0x02,0x03,0x04,0x05,0x06,0x07,0x08,0x09,0x0A,0x0B)
_FKEYS=(('F1',0x3B,0x70),('F2',0x3C,0x71),('F3',0x3D,0x72),('F4',0x3E,0x73),
        ('F5',0x3F,0x74),('F6',0x40,0x75),('F7',0x41,0x76),('F8',0x42,0x77),
        ('F9',0x43,0x78),('F10',0x44,0x79),('F11',0x57,0x7A),('F12',0x58,0x7B))
_EXTRA={'Space':(0x39,0x20),'Shift':(0x2A,0x10),'Ctrl':(0x1D,0x11),'Alt':(0x38,0x12),
        'Escape':(0x01,0x1B),'Tab':(0x0F,0x09),'Enter':(0x1C,0x0D),
        'Backspace':(0x0E,0x08),'Delete':(0x53,0x2E),'Insert':(0x52,0x2D),
        'Home':(0x47,0x24),'End':(0x4F,0x23),'PageUp':(0x49,0x21),
        'PageDown':(0x51,0x22),'CapsLock':(0x3A,0x14),
        'Up':(0x48,0x26),'Down':(0x50,0x28),'Left':(0x4B,0x25),'Right':(0x4D,0x27)}
CATALOG={**{c:(s,ord(c)) for c,s in zip(_LETTERS,_LETTER_SCANS)},
         **{c:(s,ord(c)) for c,s in zip(_DIGITS,_DIGIT_SCANS)},
         **{name:(scan,vk) for name,scan,vk in _FKEYS},
         **_EXTRA}
OPTIONS=tuple(CATALOG)
_LOOKUP={name.lower():name for name in CATALOG}
_LOOKUP['esc']='Escape'
MOVEMENT_KEYS=frozenset({'W','A','S','D','Up','Down','Left','Right'})
RESERVED_KEYS=frozenset({'Escape','F1','F8','F11','F12','Tab','Enter','Backspace',
                         'Delete','Insert','Home','End','PageUp','PageDown',
                         'CapsLock','Ctrl','Alt'})


def normalize_key(key):
    """Return the canonical key name or raise ValueError."""
    if not isinstance(key,str):
        raise ValueError('按键名称需为字符串')
    name=key.strip()
    if not name:
        raise ValueError('按键名称不能为空')
    canonical=_LOOKUP.get(name.lower())
    if canonical is None:
        raise ValueError(f'不支持的按键：{key}')
    return canonical


def key_codes(key):
    """Return (scan code, virtual-key code) for a key name."""
    return CATALOG[normalize_key(key)]


def validate_binding(action,key,current=None):
    """Validate one binding and return its canonical key name."""
    if action not in DEFAULTS:
        raise ValueError(f'未知的按键操作：{action}')
    name=normalize_key(key)
    if action in ('walk','left','back','right'):
        if name not in MOVEMENT_KEYS and name not in _LETTERS:
            raise ValueError('移动键只允许字母或方向键')
    elif name in MOVEMENT_KEYS:
        raise ValueError(f'{name} 是移动键，不能绑定')
    if name in RESERVED_KEYS:
        raise ValueError(f'{name} 是保留键，不能绑定')
    if current is not None:
        for other,value in current.items():
            if other!=action and value==name:
                raise ValueError(f'{name} 已被「{LABELS.get(other,other)}」使用')
    return name


def validate_bindings(bindings):
    """Strictly validate a complete binding mapping."""
    if not isinstance(bindings,dict):
        raise ValueError('键位配置需为对象')
    if set(bindings)-set(ACTIONS):
        raise ValueError('键位配置包含未知操作')
    result={}
    for action in ACTIONS:
        if action not in bindings:
            raise ValueError(f'缺少按键配置：{action}')
        result[action]=validate_binding(action,bindings[action],result)
    return result


def recover_bindings(data):
    """Safely merge valid entries from disk onto defaults, ignoring bad rows."""
    result=dict(DEFAULTS)
    if not isinstance(data,dict):
        return result
    # Validate the whole map first. Applying rows one by one loses swaps
    # such as A and D, because the other row still holds its default.
    try:return validate_bindings({**result,**data})
    except ValueError:pass
    for action in ACTIONS:
        if action not in data:
            continue
        try:
            key=validate_binding(action,data[action],result)
        except (TypeError,ValueError):
            continue
        result[action]=key
    return result


def build_maps(bindings):
    """Pure helper returning the SCANS and VIRTUAL updates for bindings."""
    data=validate_bindings(bindings)
    data['near']=data['walk']
    return ({action:CATALOG[key][0] for action,key in data.items()},
            {action:CATALOG[key][1] for action,key in data.items()})


def apply_bindings(bindings,target=None):
    """Update actions.SCANS and actions.VIRTUAL in place."""
    scans,virtual=build_maps(bindings)
    if target is None:
        import actions as target
    target.SCANS.update(scans)
    target.VIRTUAL.update(virtual)
    return scans,virtual


def read_bindings(path):
    """Read and validate a bindings file; missing or corrupt files use defaults."""
    try:
        path=Path(path) if path is not None else None
        if path is None or not path.is_file():
            return dict(DEFAULTS)
        data=json.loads(path.read_text(encoding='utf8'))
    except (OSError,TypeError,ValueError,UnicodeError):
        return dict(DEFAULTS)
    return recover_bindings(data)


def write_bindings(path,bindings):
    """Validate and atomically write bindings as JSON."""
    data=validate_bindings(bindings)
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    ordered={action:data[action] for action in ACTIONS}
    atomic_write_text(path,json.dumps(ordered,ensure_ascii=False,indent=2))
    return ordered


class KeyBindings:
    """Key binding settings page backed by folder/key_bindings.json."""
    def __init__(self,panel,folder:Path):
        self.panel=panel
        self.folder=Path(folder) if folder is not None else None
        self.bindings=dict(DEFAULTS)
        self._page=None
        self.combos={}
        self.status_label=None
        self._status_raw=''
        self.load()

    @property
    def path(self):
        return self.folder/FILE if self.folder is not None else None

    @property
    def page(self):
        if self._page is None:
            self._build()
        return self._page

    def load(self):
        self.bindings=read_bindings(self.path)
        self._apply()
        if self._page is not None:
            self._sync()
            self._message('已读取键位。请确认游戏键位一致。')
        return self.bindings

    def save(self):
        path=self.path
        if path is None:
            return False
        try:
            write_bindings(path,self.bindings)
        except (OSError,TypeError,ValueError):
            return False
        return True

    def set_binding(self,action,key):
        candidate=dict(self.bindings)
        candidate[action]=validate_binding(action,key,candidate)
        build_maps(candidate)
        path=self.path
        if path is not None:
            try:
                write_bindings(path,candidate)
            except (OSError,TypeError,ValueError):
                return False
        self.bindings=candidate
        self._apply()
        if self._page is not None:
            self._sync()
            self._message(f'已保存：{LABELS[action]} → {candidate[action]}。请确认游戏键位一致。')
        return candidate[action]

    def reset(self):
        candidate=dict(DEFAULTS)
        path=self.path
        if path is not None:
            try:
                write_bindings(path,candidate)
            except (OSError,TypeError,ValueError):
                return False
        self.bindings=candidate
        self._apply()
        if self._page is not None:
            self._sync()
            self._message('已恢复默认键位。请确认游戏键位一致。')
        return True

    def _apply(self):
        apply_bindings(self.bindings)

    def _message(self,text):
        self._status_raw=text
        if self.status_label is not None and _qt_is_valid(self.status_label):
            self.status_label.setText(i18n.translate_event(text))

    def _retranslate(self):
        if self.status_label is not None and _qt_is_valid(self.status_label) and self._status_raw:
            self.status_label.setText(i18n.translate_event(self._status_raw))

    def _sync(self):
        for action,combo in self.combos.items():
            index=OPTIONS.index(self.bindings[action])
            if combo.currentIndex()!=index:
                combo.blockSignals(True)
                combo.setCurrentIndex(index)
                combo.blockSignals(False)

    def _choose(self,action,combo):
        key=OPTIONS[combo.currentIndex()]
        if key==self.bindings.get(action):
            return
        try:
            saved=self.set_binding(action,key)
        except ValueError as exc:
            self._sync()
            self._message(str(exc))
            return
        if saved is False:
            self._sync()
            self._message('保存失败，键位未更改。')

    def _reset_clicked(self,*_):
        if not self.reset():
            self._message('保存失败，仍保持当前键位。')

    def _build(self):
        self._page=scroll()
        body=layout(self._page.widget(),margins=(22,19,22,24),gap=14)
        body.setAlignment(Qt.AlignTop)
        body.addWidget(label('键位映射',22,True))
        notice=surface('inset')
        body.addWidget(notice)
        box=layout(notice,margins=(14,12,14,12),gap=8)
        self.hint_label=label('游戏键位须一致：修改后请同时在游戏内改为相同按键，'
                              '否则助手发出的按键不会生效。',13,True,wrap=True)
        box.addWidget(self.hint_label)
        box.addWidget(caption('移动支持字母或方向键，巡游录制和回放跟随当前设置。交互提示须与所选键一致。'
                              '按键不能重复，W、A、S、D 和方向键仅供移动使用，F8、Esc 保留。'))
        body.addWidget(label('按键绑定',15,True))
        rows=surface('inset')
        body.addWidget(rows)
        rows_box=layout(rows,margins=(12,6,12,6),gap=0)
        self.combos={}
        for action in ACTIONS:
            if action!=ACTIONS[0]:
                rule(rows_box)
            holder=QWidget()
            line=layout(holder,True,(2,8,2,8),12)
            texts=layout(None,gap=1)
            texts.addWidget(label(LABELS[action],14,True))
            default_cap=caption(tr=False)
            i18n.bind_attr(default_cap,'setText','默认 {key}',key=DEFAULTS[action])
            texts.addWidget(default_cap)
            line.addLayout(texts,1)
            combo=ComboBox()
            combo.setMinimumWidth(160)
            i18n.bind_attr(combo,'setAccessibleName',LABELS[action])
            for key in OPTIONS:
                combo.addItem(key)
            combo.setCurrentIndex(OPTIONS.index(self.bindings[action]))
            combo.currentIndexChanged.connect(
                lambda _=0,a=action,c=combo:self._choose(a,c))
            line.addWidget(combo,0,Qt.AlignVCenter)
            self.combos[action]=combo
            rows_box.addWidget(holder)
        footer=layout(None,True,gap=10)
        body.addLayout(footer)
        self._status_raw='修改会立即生效并保存到本地。'
        self.status_label=caption(i18n.t(self._status_raw),tr=False)
        self._i18n_cb=self._retranslate
        i18n.on_change(self._i18n_cb)
        footer.addWidget(self.status_label,1)
        self.reset_button=Button('secondary','恢复默认',None,self._reset_clicked,32)
        footer.addWidget(self.reset_button)
