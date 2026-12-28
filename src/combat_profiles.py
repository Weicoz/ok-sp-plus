"""Optional local main-character recognition and combat profile overrides.

Only the 42x43 main portrait crop is stored locally, never a full frame.
Matching is conservative: unknown or ambiguous frames keep the caller's
guard/dodge switches unchanged, and profiles only turn switches off.
"""
import base64
import json
import threading
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QObject, QSignalBlocker, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QButtonGroup, QLabel, QLineEdit, QWidget
from qfluentwidgets import ComboBox, FluentIcon as Icon
from shiboken6 import isValid as _qt_is_valid

import i18n
from config_store import atomic_write_text
from silver_match import ROLES, portrait_hint
from panel_kit import Button, caption, label, layout, rule, scroll, surface, toggle

FILE='combat_profiles.json'
PORTRAIT_SLICE=(slice(513,556),slice(109,151))
PORTRAIT_SHAPE=(43,42,3)
# The active portrait has a larger illuminated rim. It can move to the
# right-hand slot when switching from hotel to a weekly boss.
_RY,_RX=np.nonzero((np.abs(np.hypot(*np.ogrid[-27:28,-27:28])-25)<1.8))
_RY,_RX=_RY-27,_RX-27
ACTIONS={'all':'保留全部','guard':'仅化解','dodge':'仅闪避','none':'二者关闭'}
ALLOW={'all':(True,True),'guard':(True,False),'dodge':(False,True),'none':(False,False)}
ACTION_ALIASES={'keep':'all','guard_only':'guard','dodge_only':'dodge','off':'none','both_off':'none'}
MIN_SCORE=.90
MIN_MARGIN=.06
MAX_NAME=32
MAX_TEMPLATES=64
BUILTINS={}
for role in ROLES.values():
    BUILTINS[role['name']]=role['name']+' · 全部皮肤'
    for skin in role['skins'].values():
        title=role['name']+' · '+skin
        BUILTINS[title]=title


def normalize_action(action):
    if isinstance(action,str):
        if action in ACTIONS:return action
        if action in ACTION_ALIASES:return ACTION_ALIASES[action]
        for key,title in ACTIONS.items():
            if action==title:return key
    raise ValueError('请选择有效的战斗方案')


def crop_portrait(small):
    if not isinstance(small,np.ndarray) or small.shape!=(720,1280,3) or small.dtype!=np.uint8:
        return None
    def rim(x,y):
        return (small[y+_RY,x+_RX].min(axis=1)>154).mean()
    if rim(196,589)>.43 and rim(130,534)<.20:
        return small[568:611,175:217].copy()
    return np.ascontiguousarray(small[PORTRAIT_SLICE].copy())


def similarity(a,b):
    """Conservative combined colour and luminance-structure score in [0,1]."""
    if (not isinstance(a,np.ndarray) or not isinstance(b,np.ndarray)
            or a.shape!=PORTRAIT_SHAPE or b.shape!=PORTRAIT_SHAPE):
        return 0.
    x=a.astype(np.float32)
    y=b.astype(np.float32)
    colour=max(0.,1.-float(np.abs(x-y).mean()/255.))
    gx=x[...,0]*.114+x[...,1]*.587+x[...,2]*.299
    gy=y[...,0]*.114+y[...,1]*.587+y[...,2]*.299
    dx=gx-gx.mean()
    dy=gy-gy.mean()
    den=float(np.sqrt((dx*dx).sum()*(dy*dy).sum()))
    corr=colour if den<1e-3 else max(0.,float((dx*dy).sum()/den))
    return min(colour,corr)


@dataclass(frozen=True)
class CombatProfile:
    name:str
    action:str
    image:np.ndarray=field(repr=False)


Template=CombatProfile


def _encode(image):
    ok,data=cv2.imencode('.png',image)
    if not ok:raise ValueError('头像编码失败')
    return base64.b64encode(data.tobytes()).decode('ascii')


def _decode(text):
    if not isinstance(text,str):return None
    try:
        raw=base64.b64decode(text,validate=True)
        image=cv2.imdecode(np.frombuffer(raw,np.uint8),cv2.IMREAD_COLOR)
    except Exception:
        return None
    if image is None or image.shape!=PORTRAIT_SHAPE or image.dtype!=np.uint8:
        return None
    return np.ascontiguousarray(image)


class CombatProfiles(QObject):
    captured=Signal(object)

    def __init__(self,panel,folder:Path):
        super().__init__()
        self.panel=panel
        from team_workshop import Workshop
        self.workshop=Workshop(folder)
        self.folder=Path(folder) if folder is not None else None
        self._lock=threading.RLock()
        self._enabled=False
        self._profiles=[]
        self._rules={}
        self._run_rules=None
        self._current=None
        self._suggested=''
        self._status_raw='等待截取主控头像'
        self._builtin_raw=''
        self.action='all'
        self._page=None
        self.captured.connect(self._show_capture)
        self.load()

    @property
    def path(self):
        return self.folder/FILE if self.folder is not None else None

    @property
    def enabled(self):
        with self._lock:
            return self._enabled

    @enabled.setter
    def enabled(self,value):
        with self._lock:
            self._enabled=bool(value)

    @property
    def profiles(self):
        with self._lock:
            return tuple(self._profiles)

    @property
    def templates(self):
        return self.profiles

    @property
    def current(self):
        with self._lock:
            return None if self._current is None else self._current.copy()

    @property
    def page(self):
        if self._page is None:self._build()
        return self._page

    def load(self):
        enabled=False
        profiles=[]
        rules={}
        seen=set()
        path=self.path
        if path is not None and path.is_file():
            try:
                data=json.loads(path.read_text(encoding='utf8'))
            except (OSError,ValueError,UnicodeError):
                data=None
            if isinstance(data,dict):
                try:rules=self.import_rules(data.get('rules',{}))
                except ValueError:pass
                if type(data.get('enabled')) is bool:enabled=data['enabled']
                rows=data.get('profiles')
                if isinstance(rows,list):
                    for row in rows:
                        if len(profiles)>=MAX_TEMPLATES:break
                        if not isinstance(row,dict):continue
                        name=row.get('name')
                        name=name.strip() if isinstance(name,str) else ''
                        if not name or len(name)>MAX_NAME or name in seen:continue
                        try:action=normalize_action(row.get('action','all'))
                        except ValueError:continue
                        image=_decode(row.get('image'))
                        if image is None:continue
                        profiles.append(CombatProfile(name,action,image))
                        seen.add(name)
        with self._lock:
            self._enabled=enabled
            self._profiles=profiles
            self._rules=rules
        if self._page is not None:
            self._select_builtin()
            self._rebuild_templates()
            self._refresh()

    def export_rules(self):
        with self._lock:return self._rules.copy()

    def import_rules(self,data,*,save=False):
        """Share only named catalog policies, never local images or enable flags."""
        if (not isinstance(data,dict) or any(name not in BUILTINS or
                not isinstance(action,str) or action not in ACTIONS for name,action in data.items())):
            raise ValueError('角色方案包含未知的角色、皮肤或操作')
        rules=dict(data)
        if save:
            with self._lock:
                previous,self._rules=self._rules,rules.copy()
                if not self._write_locked():
                    self._rules=previous
                    raise ValueError('角色方案保存失败，已保留原设置')
            if self._page is not None:
                self._select_builtin()
                self._refresh()
        return rules

    def save(self):
        with self._lock:
            return self._write_locked()

    def _write_locked(self):
        path=self.path
        if path is None:return False
        try:
            rows=[{'name':p.name,'action':p.action,'image':_encode(p.image)}
                  for p in self._profiles]
            data={'version':2,'enabled':self._enabled,'profiles':rows,'rules':self._rules}
            self.folder.mkdir(parents=True,exist_ok=True)
            atomic_write_text(path,json.dumps(data,ensure_ascii=False,indent=2))
        except (OSError,TypeError,ValueError):
            return False
        return True

    def save_template(self,name,action=None,image=None):
        clean=name.strip() if isinstance(name,str) else ''
        if not clean:raise ValueError('请输入角色名称')
        if len(clean)>MAX_NAME:raise ValueError('角色名称过长')
        key=normalize_action(self.action if action is None else action)
        source=self.current if image is None else image
        if (isinstance(source,np.ndarray) and source.shape==(720,1280,3)
                and source.dtype==np.uint8):
            source=crop_portrait(source)
        if (not isinstance(source,np.ndarray) or source.shape!=PORTRAIT_SHAPE
                or source.dtype!=np.uint8):
            raise ValueError('请先截取有效的主控头像')
        profile=CombatProfile(clean,key,np.ascontiguousarray(source.copy()))
        with self._lock:
            rows=list(self._profiles)
            index=next((i for i,p in enumerate(rows) if p.name==clean),None)
            if index is None:
                if len(rows)>=MAX_TEMPLATES:raise ValueError('校准模板数量已达上限')
                rows.append(profile)
            else:
                rows[index]=profile
            self._profiles=rows
            self._write_locked()
        if self._page is not None:
            self._rebuild_templates()
            self._refresh()
        return profile

    add_template=save_template

    def delete_template(self,name):
        with self._lock:
            if isinstance(name,int):
                if not 0<=name<len(self._profiles):return False
                name=self._profiles[name].name
            rows=[p for p in self._profiles if p.name!=name]
            if len(rows)==len(self._profiles):return False
            self._profiles=rows
            self._write_locked()
        if self._page is not None:
            self._rebuild_templates()
            self._refresh()
        return True

    remove_template=delete_template

    def set_action(self,name,action):
        key=normalize_action(action)
        with self._lock:
            rows=[]
            changed=False
            for p in self._profiles:
                if p.name==name:
                    rows.append(CombatProfile(p.name,key,p.image))
                    changed=True
                else:
                    rows.append(p)
            if not changed:return False
            self._profiles=rows
            self._write_locked()
        if self._page is not None:
            self._rebuild_templates()
            self._refresh()
        return True

    set_template_action=set_action

    def set_run_rules(self,data):
        rules=self.import_rules(data) if data is not None else None
        with self._lock:self._run_rules=rules

    def filter(self,small,guard:bool,dodge:bool):
        with self._lock:
            rules=self._rules if self._run_rules is None else self._run_rules
            if not self._enabled or not (self._profiles or rules):return guard,dodge
            rows=tuple(self._profiles)
            rules=rules.copy()
        crop=crop_portrait(small)
        if crop is None:return guard,dodge
        ranked=sorted(((similarity(crop,p.image),p.action) for p in rows),reverse=True)
        if ranked and ranked[0][0]>=MIN_SCORE:
            if len(ranked)>1 and ranked[0][0]-ranked[1][0]<MIN_MARGIN:return guard,dodge
            action=ranked[0][1]
        elif rules:
            match=portrait_hint(crop,runtime=True)
            if not match:return guard,dodge
            role,skin=match
            name=ROLES[role]['name']
            action=rules.get(name+' · '+ROLES[role]['skins'][skin],rules.get(name,'all'))
        else:return guard,dodge
        allow_guard,allow_dodge=ALLOW[action]
        return bool(guard and allow_guard),bool(dodge and allow_dodge)

    @Slot(object)
    def preview(self,small):
        crop=crop_portrait(small)
        if crop is None:return None
        with self._lock:
            self._current=crop
        self.captured.emit(crop)
        return crop

    @Slot(object)
    def _show_capture(self,crop):
        if self._page is None:return
        self._render_preview(crop)
        if self._suggested and self.name_edit.text()==self._suggested:
            self.name_edit.clear()
        self._suggested=''
        guess=portrait_hint(crop)
        if guess:
            rid,sid=guess
            role=ROLES[rid]
            title=role['name']+' · '+role['skins'][sid]
            self._set_status('图鉴匹配到「'+title+'」，请核对后保存')
            if not self.name_edit.text().strip() and not any(p.name==title for p in self.profiles):
                self._suggested=title
                self.name_edit.setText(title)
        else:
            self._set_status('未匹配到明确的图鉴头像，请手动命名后保存')
        self._refresh()

    def _set_status(self,text):
        self._status_raw=text
        if self._page is not None and _qt_is_valid(self.status_label):
            self.status_label.setText(i18n.translate_event(text))

    def _set_builtin_status(self,text):
        self._builtin_raw=text
        if self._page is not None and _qt_is_valid(self.builtin_status):
            self.builtin_status.setText(i18n.translate_event(text))

    def _retranslate(self):
        if self._page is None or not _qt_is_valid(self._page):return
        self._refresh()
        self.status_label.setText(i18n.translate_event(self._status_raw))
        self.builtin_status.setText(i18n.translate_event(self._builtin_raw))

    def probe(self,*_):
        worker=getattr(self.panel,'worker',None)
        if worker is None:return
        worker.probe='portrait'
        if self._page is not None:
            self._set_status('正在截取主控头像，请保持游戏画面可见…')

    def summary(self):
        if not self.enabled:return '未启用 · 保持原化解/闪避设置'
        count=len(self.profiles)
        builtin=len(self.export_rules())
        if not count and not builtin:return '已启用 · 尚未设置角色方案，所有画面保持原设置'
        return f'已启用 · {builtin} 条内置头像规则，{count} 个本机模板 · 识别不确定时保持原设置'

    def _select_builtin(self,*_):
        name=self.builtin.currentData()
        rules=self.export_rules()
        self.policy.setCurrentIndex(self.policy.findData(rules.get(name,'')))
        self._set_builtin_status('、'.join(f'{BUILTINS[n]}（{ACTIONS[a]}）'
                                                 for n,a in rules.items()) or '未设置内置头像规则')

    def _save_builtin(self,*_):
        name=self.builtin.currentData()
        rules=self.export_rules()
        action=self.policy.currentData()
        if action:rules[name]=action
        else:rules.pop(name,None)
        try:self.import_rules(rules,save=True)
        except ValueError as exc:self._set_builtin_status(str(exc))

    def _set_enabled(self,checked):
        self.enabled=bool(checked)
        self.save()
        self._refresh()

    def _choose_action(self,key):
        self.action=normalize_action(key)

    def _save_clicked(self,*_):
        try:
            profile=self.save_template(self.name_edit.text(),self.action)
        except ValueError as exc:
            self._set_status(str(exc))
            return
        self.name_edit.clear()
        self._set_status(f'已保存模板「{profile.name}」 · {ACTIONS[profile.action]}')
        self._refresh()

    def _change_action(self,name,action):
        try:
            self.set_action(name,action)
        except ValueError:
            self._rebuild_templates()

    def _delete_clicked(self,name):
        if self.delete_template(name):
            self._set_status(f'已删除模板「{name}」')
            self._refresh()

    @staticmethod
    def _pixmap(image,scale=1):
        data=np.ascontiguousarray(image)
        raw=QImage(data.data,data.shape[1],data.shape[0],data.strides[0],
                   QImage.Format_BGR888).copy()
        pix=QPixmap.fromImage(raw)
        if scale>1:
            return pix.scaled(data.shape[1]*scale,data.shape[0]*scale,
                              Qt.KeepAspectRatio,Qt.FastTransformation)
        return pix

    def _render_preview(self,crop):
        if self._page is None:return
        self.preview_label.setText('')
        self.preview_label.setPixmap(self._pixmap(crop,4))

    def _refresh(self):
        if self._page is None:return
        self.summary_label.setText(i18n.translate_event(self.summary()))
        self.count_label.setText(i18n.t('{count} 个模板',count=len(self.profiles)))
        self.save_button.setEnabled(self.current is not None)

    def _clear_templates(self):
        while self.templates_layout.count():
            item=self.templates_layout.takeAt(0)
            widget=item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _rebuild_templates(self):
        if self._page is None:return
        self._clear_templates()
        profiles=self.profiles
        if not profiles:
            self.templates_layout.addWidget(caption('尚无校准模板。截取主控头像后输入名称并保存。'))
            return
        for index,profile in enumerate(profiles):
            if index:rule(self.templates_layout)
            widget=QWidget()
            line=layout(widget,True,gap=10)
            thumb=QLabel()
            thumb.setFixedSize(42,43)
            thumb.setPixmap(self._pixmap(profile.image))
            line.addWidget(thumb)
            line.addWidget(label(profile.name,13,True,elide=True),1)
            combo=ComboBox()
            combo.setMinimumWidth(122)
            for key,title in ACTIONS.items():combo.addItem(i18n.t(title),userData=key)
            i18n.bind_combo(combo,[(title,key) for key,title in ACTIONS.items()])
            combo.setCurrentIndex(list(ACTIONS).index(profile.action))
            combo.currentIndexChanged.connect(
                lambda _=0,n=profile.name,c=combo:self._change_action(n,c.currentData()))
            line.addWidget(combo)
            remove=Button('small','删除',None,
                          lambda *_,n=profile.name:self._delete_clicked(n),30)
            remove.setMinimumWidth(64)
            line.addWidget(remove)
            self.templates_layout.addWidget(widget)

    def _build(self):
        self._page=scroll()
        body=layout(self._page.widget(),margins=(22,19,22,24),gap=14)
        body.setAlignment(Qt.AlignTop)
        body.addWidget(label('角色方案',24,True))
        # Keep the local editor private. The task selector uses built-in teams only.
        body.addWidget(caption(
            '可选本地功能，默认关闭。只在本机保存 42×43 主控头像模板，不保存完整画面；'
            '识别未知角色时保持原化解和闪避设置，绝不重新打开已关闭项，也不改编队。'))
        top=surface('inset')
        body.addWidget(top)
        box=layout(top,margins=(14,12,14,12),gap=10)
        row=layout(None,True,gap=10)
        box.addLayout(row)
        self.enable=toggle(self.enabled,'启用角色战斗方案')
        self.enable.checkedChanged.connect(self._set_enabled)
        row.addWidget(self.enable)
        texts=layout(None,gap=2)
        row.addLayout(texts,1)
        texts.addWidget(label('启用角色战斗方案',14,True))
        texts.addWidget(caption('按主控头像匹配角色，仅收窄当前化解和闪避方案。'))
        rule(box)
        self.summary_label=label(i18n.translate_event(self.summary()),13,True,wrap=True,tr=False)
        box.addWidget(self.summary_label)

        panel=surface('inset')
        body.addWidget(panel)
        box=layout(panel,margins=(14,12,14,12),gap=10)
        builtin_head=label('',14,True,tr=False)
        i18n.bind_attr(builtin_head,'setText','内置头像 · {roles} 位角色，{skins} 套外观',
                       roles=len(ROLES),skins=len(BUILTINS)-len(ROLES))
        box.addWidget(builtin_head)
        box.addWidget(caption('无需截图。优先使用本机校准模板，其次是单独皮肤，最后是角色通用方案。选择「不指定」后保存可移除规则。'))
        row=layout(None,True,gap=10)
        box.addLayout(row)
        self.builtin=ComboBox()
        for name,title in BUILTINS.items():self.builtin.addItem(i18n.t(title),userData=name)
        i18n.bind_combo(self.builtin,[(title,name) for name,title in BUILTINS.items()])
        row.addWidget(self.builtin,1)
        self.policy=ComboBox()
        policy_entries=[('不指定','')]+[(title,key) for key,title in ACTIONS.items()]
        for title,key in policy_entries:self.policy.addItem(i18n.t(title),userData=key)
        i18n.bind_combo(self.policy,policy_entries)
        row.addWidget(self.policy)
        self.save_rule=Button('secondary','保存规则',Icon.ACCEPT,self._save_builtin,32)
        row.addWidget(self.save_rule)
        self.builtin_status=label('',13,ink='dim',wrap=True,tr=False)
        box.addWidget(self.builtin_status)
        self.builtin.currentIndexChanged.connect(self._select_builtin)
        self._select_builtin()

        capture=surface('inset')
        body.addWidget(capture)
        box=layout(capture,margins=(14,12,14,12),gap=10)
        box.addWidget(label('截取主控头像',14,True))
        row=layout(None,True,gap=14)
        box.addLayout(row)
        self.preview_label=QLabel()
        i18n.bind_attr(self.preview_label,'setText','尚未截取主控头像')
        self.preview_label.setAlignment(Qt.AlignCenter)
        self.preview_label.setFixedSize(168,172)
        self.preview_label.setStyleSheet(
            'background:#101016;color:#abb9c8;border-radius:6px;'
            'font:13px "Microsoft YaHei UI"')
        row.addWidget(self.preview_label)
        side=layout(None,gap=8)
        row.addLayout(side,1)
        top_row=layout(None,True,gap=8)
        side.addLayout(top_row)
        self.probe_button=Button('go','截取主控头像',Icon.CAMERA,self.probe,36)
        self.probe_button.setMinimumWidth(160)
        top_row.addWidget(self.probe_button)
        top_row.addStretch()
        side.addWidget(caption('截取主控头像，按 SilverWiki 角色与皮肤图鉴建议名称。保存后才应用方案。'))
        self.name_edit=QLineEdit()
        i18n.bind_attr(self.name_edit,'setPlaceholderText','角色名称（必填）')
        self.name_edit.setMaxLength(MAX_NAME)
        self.name_edit.setMinimumWidth(230)
        self.name_edit.returnPressed.connect(self._save_clicked)
        side.addWidget(self.name_edit)
        options=layout(None,True,gap=6)
        side.addLayout(options)
        self.action_group=QButtonGroup(self._page)
        self.action_buttons={}
        for key,title in ACTIONS.items():
            btn=Button('filter',title,height=30)
            btn.setCheckable(True)
            i18n.bind_attr(btn,'setAccessibleName',title)
            btn.clicked.connect(lambda *_,k=key:self._choose_action(k))
            self.action_group.addButton(btn)
            self.action_buttons[key]=btn
            options.addWidget(btn)
        self.action_buttons[self.action].setChecked(True)
        options.addStretch()
        bottom=layout(None,True,gap=10)
        side.addLayout(bottom)
        self.save_button=Button('secondary','保存模板',Icon.ACCEPT,self._save_clicked,36)
        bottom.addWidget(self.save_button)
        bottom.addStretch()
        self.status_label=label(i18n.t(self._status_raw),13,ink='dim',wrap=True,tr=False)
        side.addWidget(self.status_label)

        head=layout(None,True,gap=10)
        body.addLayout(head)
        head.addWidget(label('校准模板',15,True))
        head.addStretch()
        self.count_label=caption('',tr=False)
        head.addWidget(self.count_label)
        templates_box=surface('inset')
        body.addWidget(templates_box)
        self.templates_box=templates_box
        self.templates_layout=layout(templates_box,margins=(12,10,12,10),gap=8)
        self._rebuild_templates()
        self._refresh()
        current=self.current
        if current is not None:
            self._render_preview(current)
            self._set_status('已截取主控头像，请命名后保存')
        self._i18n_cb=self._retranslate
        i18n.on_change(self._i18n_cb)
