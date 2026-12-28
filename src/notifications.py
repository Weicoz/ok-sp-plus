"""Local notification switches and recent records for the desktop panel.

This module never calls the system tray, toast APIs or the network. The host
uses the boolean returned by publish() to decide whether to show a real alert.
"""
from pathlib import Path
import json
import re
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
import shiboken6

from config_store import atomic_write_text
from panel_kit import caption, label, layout, rule, scroll, surface, toggle
import i18n

FILE='notifications.json'
KINDS=('success','failure','manual')
LABELS={'success':'任务完成','failure':'任务失败','manual':'需要用户接管'}
HINTS={
    'success':'任务正常完成时提醒。',
    'failure':'任务失败或连续重试暂停时提醒。',
    'manual':'登录、协议确认或需要手动处理时提醒。',
}
DEFAULTS={kind:True for kind in KINDS}
DEDUPE_SECONDS=300
RATE_SECONDS=30
MAX_RECORDS=50

_EMAIL=re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
_PHONE=re.compile(r'(?<!\d)1[3-9]\d{9}(?!\d)')
_IDCARD=re.compile(r'(?<!\d)\d{17}[\dXx](?!\d)')
_LABELED=re.compile(
    r'(账号|帐号|用户名|通行证|手机号|手机|邮箱|验证码|密码|QQ号|微信号|account|uid)'
    r'\s*(?:[:：=]|是|为)?\s*([A-Za-z0-9_.@+-]{3,})', re.IGNORECASE)


def redact(text):
    """Remove account names, phone numbers, emails and similar private values."""
    value=str(text or '')
    value=_EMAIL.sub('***',value)
    value=_PHONE.sub('***',value)
    value=_IDCARD.sub('***',value)
    return _LABELED.sub(r'\1：***',value)


def read_notifications(path):
    """Read settings and recent records; missing or corrupt files use defaults."""
    settings=dict(DEFAULTS)
    records=[]
    try:
        path=Path(path) if path is not None else None
        if path is None or not path.is_file():
            return settings,records
        data=json.loads(path.read_text(encoding='utf8'))
    except (OSError,TypeError,ValueError,UnicodeError):
        return settings,records
    if not isinstance(data,dict):
        return settings,records
    raw_settings=data.get('settings',data.get('switches'))
    if isinstance(raw_settings,dict):
        for kind in KINDS:
            if type(raw_settings.get(kind)) is bool:
                settings[kind]=raw_settings[kind]
    raw_records=data.get('records',data.get('recent',[]))
    if not isinstance(raw_records,list):
        return settings,records
    for raw in raw_records:
        if not isinstance(raw,dict) or raw.get('kind') not in KINDS:
            continue
        stamp=raw.get('stamp')
        if isinstance(stamp,bool) or not isinstance(stamp,(int,float)):
            stamp=0.0
        count=raw.get('count',1)
        if type(count) is not int or count<1:
            count=1
        shown=raw.get('time')
        if not isinstance(shown,str) or not shown:
            shown=time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(stamp)) if stamp else ''
        records.append(dict(kind=raw['kind'],title=redact(raw.get('title','')),
                            text=redact(raw.get('text','')),time=shown,
                            stamp=float(stamp),count=count))
    return settings,records[-MAX_RECORDS:]


def write_notifications(path,settings,records):
    """Validate and atomically write notification settings and records."""
    data={'settings':{kind:bool(settings.get(kind,DEFAULTS[kind])) for kind in KINDS},
          'records':list(records)}
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    atomic_write_text(path,json.dumps(data,ensure_ascii=False,indent=2))


class Notifications:
    """Notification switches and recent records backed by folder/notifications.json."""
    def __init__(self,panel,folder:Path):
        self.panel=panel
        self.folder=Path(folder) if folder is not None else None
        self.settings=dict(DEFAULTS)
        self.records=[]
        self.toggles={}
        self.status_label=None
        self.records_box=None
        self._last_alert={}
        self._page=None
        self._i18n_cb=self._on_language_change
        self.load()

    @property
    def path(self):
        return self.folder/FILE if self.folder is not None else None

    @property
    def recent(self):
        return self.records

    @property
    def page(self):
        if self._page is None:
            self._build()
        return self._page

    @staticmethod
    def classify(text):
        """Classify real task-end text as success, failure, manual or empty."""
        text=str(text or '').strip()
        if not text:
            return ''
        # Intentional stops from F8 or the stop button never notify.
        if text.startswith(('日常已停止','已停止进入游戏','已停止咖啡工坊','已停止红藤秘弈',
                            '已停止日常','事务已停止','事务停止 · 已停止',
                            '事务停止 · 事务已停止','希尔伯特旅馆已停止')):
            return ''
        if text.startswith(('正在','等待游戏','等待官方启动器','等待有效','等待旧游戏',
                            '已启动','已暂停','已等待','已确认更新','已点击','已发送',
                            '日常暂停 ·','请保持目标窗口')):
            return ''
        # Retry exhaustion is a failure even if the last reason mentions manual action.
        if '连续重试' in text and ('仍失败' in text or '已暂停' in text):
            return 'failure'
        if '手动' in text:
            return 'manual'
        if text.startswith(('日常结束 ·','已进入大世界 · 任务完成','队列已完成')):
            return 'success'
        if '已退房并返回大世界' in text:
            return 'success'
        if re.match(r'已(?:完成|核对) [1-9]\d* 局',text) and '失败' not in text:
            return 'success'
        if text.startswith(('已达到开局次数','没有后续已解锁角色',
                            '已用完体力预算','空闲行程剩余')) and '失败' not in text:
            return 'success'
        if any(token in text for token in (
                '失败','出错','错误','异常','超时','中止','权限','仅可识别','已停止',
                '未确认','未找到','未出现','未进入','未解锁','未返回','未核实','未完成',
                '未开局','未退出','未继续','未点击','未识别','未能','无法','冲突','不符',
                '不一致','未通过','未开启','未勾选','未选择','未保存','多个游戏','窗口已变化',
                '没有退出','旧客户端','请先','请核对','请检查')):
            return 'failure'
        return ''

    def load(self):
        self.settings,self.records=read_notifications(self.path)
        self._last_alert={}
        for record in self.records:
            kind=record['kind']
            self._last_alert[kind]=max(self._last_alert.get(kind,0.0),record['stamp'])
        if self._page is not None:
            self._sync()
            self._refresh()
            self._message('已读取本地通知设置和记录。')
        return self.settings,self.records

    def save(self):
        return self._write(self.settings,self.records)

    def set_enabled(self,kind,enabled):
        if kind not in KINDS:
            return False
        candidate=dict(self.settings)
        candidate[kind]=bool(enabled)
        if not self._write(candidate,self.records):
            return False
        self.settings=candidate
        if self._page is not None:
            self._sync()
            self._message('通知开关已保存。')
        return True

    def publish(self,kind,title,text):
        """Record one notification; return True only when a real alert should fire."""
        kind=str(kind or '').strip().lower()
        if kind not in KINDS or not self.settings.get(kind,True):
            return False
        clean_title=redact(title)
        clean_text=redact(text)
        if not clean_title and not clean_text:
            return False
        now=time.time()
        shown=time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(now))
        candidate=[dict(record) for record in self.records]
        for record in reversed(candidate):
            if (record['kind']==kind and record['title']==clean_title
                    and record['text']==clean_text):
                if now-record['stamp']<DEDUPE_SECONDS:
                    record['count']=record.get('count',1)+1
                    record['stamp']=now
                    record['time']=shown
                    if not self._write(self.settings,candidate):
                        return False
                    self.records=candidate
                    self._refresh()
                    return False
                break
        if now-self._last_alert.get(kind,-DEDUPE_SECONDS)<RATE_SECONDS:
            return False
        candidate.append(dict(kind=kind,title=clean_title,text=clean_text,
                              time=shown,stamp=now,count=1))
        candidate=candidate[-MAX_RECORDS:]
        if not self._write(self.settings,candidate):
            return False
        self.records=candidate
        self._last_alert[kind]=now
        self._refresh()
        return True

    def _write(self,settings,records):
        path=self.path
        if path is None:
            return True
        try:
            write_notifications(path,settings,records)
        except (OSError,TypeError,ValueError):
            return False
        return True

    def _toggle_changed(self,kind,checked):
        if self.settings.get(kind)==bool(checked):
            return
        if not self.set_enabled(kind,checked):
            self._sync()
            self._message('保存失败，通知开关未更改。')

    def _sync(self):
        for kind,widget in self.toggles.items():
            widget.blockSignals(True)
            widget.setChecked(bool(self.settings.get(kind,True)))
            widget.blockSignals(False)

    def _message(self,text):
        if self.status_label is not None and shiboken6.isValid(self.status_label):
            i18n.bind_attr(self.status_label,'setText',text)

    def _on_language_change(self):
        if self._page is None or not shiboken6.isValid(self._page):
            return
        if self.records_box is None or not shiboken6.isValid(self.records_box):
            return
        self._refresh()

    def _refresh(self):
        if self.records_box is None or not shiboken6.isValid(self.records_box):
            return
        while self.records_box.count():
            item=self.records_box.takeAt(0)
            widget=item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        if not self.records:
            self.records_box.addWidget(caption('暂无通知记录。'))
            return
        for index,record in enumerate(reversed(self.records)):
            if index:
                rule(self.records_box)
            holder=QWidget()
            box=layout(holder,gap=3)
            line=layout(None,True,gap=8)
            line.addWidget(label(LABELS.get(record['kind'],record['kind']),12,ink='chip'))
            line.addWidget(label(i18n.translate_event(record.get('title','')),14,True,elide=True,tr=False),1)
            if record.get('count',1)>1:
                line.addWidget(label(f"×{record['count']}",12,ink='count',tr=False))
            line.addWidget(label(record.get('time',''),12,ink='dim',tr=False))
            box.addLayout(line)
            if record.get('text'):
                box.addWidget(label(i18n.translate_event(record['text']),13,ink='dim',wrap=True,tr=False))
            self.records_box.addWidget(holder)

    def _build(self):
        self._page=scroll()
        body=layout(self._page.widget(),margins=(22,19,22,24),gap=14)
        body.setAlignment(Qt.AlignTop)
        body.addWidget(label('通知',22,True))
        notice=surface('inset')
        body.addWidget(notice)
        notice_box=layout(notice,margins=(14,12,14,12),gap=8)
        notice_box.addWidget(label('只记录本地通知，不调用系统提醒。',13,True,wrap=True))
        notice_box.addWidget(caption('实际系统提醒由主程序接管；账号、手机号、邮箱等隐私信息会先隐藏。'))
        body.addWidget(label('分类提醒',15,True))
        rows=surface('inset')
        body.addWidget(rows)
        rows_box=layout(rows,margins=(12,6,12,6),gap=0)
        self.toggles={}
        for index,kind in enumerate(KINDS):
            if index:
                rule(rows_box)
            holder=QWidget()
            line=layout(holder,True,(2,8,2,8),12)
            texts=layout(None,gap=1)
            texts.addWidget(label(LABELS[kind],14,True))
            texts.addWidget(caption(HINTS[kind]))
            line.addLayout(texts,1)
            switch=toggle(self.settings[kind],LABELS[kind])
            switch.checkedChanged.connect(lambda checked,k=kind:self._toggle_changed(k,checked))
            self.toggles[kind]=switch
            line.addWidget(switch,0,Qt.AlignVCenter)
            rows_box.addWidget(holder)
        self.hint_label=label('最近通知',15,True)
        body.addWidget(self.hint_label)
        records_panel=surface('inset')
        body.addWidget(records_panel)
        self.records_box=layout(records_panel,margins=(12,6,12,6),gap=0)
        self.status_label=caption('通知仅保存在本机。')
        body.addWidget(self.status_label)
        i18n.on_change(self._i18n_cb)
        self._refresh()
