"""Only one session owns input. Switching waits for all previous workers to exit."""
import logging
import re
import sys
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLineEdit
from qfluentwidgets import ComboBox, FluentIcon as Icon
from shiboken6 import isValid as _qt_is_valid

from panel_kit import Button, label, layout, scroll, surface
from resilience import PauseBackoff
import detail_log
import i18n
import screen


def directory(root,name):
    if not name:return root
    if not re.fullmatch(r'[a-zA-Z0-9_\-\u4e00-\u9fff]{1,24}',name) or name=='默认' or re.fullmatch(
            r'CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]',name,re.I):
        raise ValueError('请输入 1 至 24 个汉字、字母、数字、下划线或短横线，避开系统保留名')
    base=root/'runtime'/'sessions'
    path=base/name
    if (not base.resolve().is_relative_to(root.resolve()) or path.resolve()!=base.resolve()/name):
        raise ValueError('会话目录不可用')
    return path


class Sessions:
    def __init__(self,p):
        self.p=p
        self.page=scroll()
        box=layout(self.page.widget(),margins=(24,20,24,24),gap=14)
        box.setAlignment(Qt.AlignTop)
        box.addWidget(label('子会话',24,True))
        self.current_label=label('',16,True,tr=False)
        box.addWidget(self.current_label)
        box.addWidget(label('同一时间只有一个会话运行。切换会重新打开助手，配置、日志、计划和路线各自保存。下次启动默认进入主会话。',14,wrap=True))
        area=surface()
        box.addWidget(area)
        body=layout(area,margins=(16,16,16,16),gap=14)
        body.addWidget(label('选择配置',15,True))
        self.names=ComboBox()
        self.names.addItem(i18n.t('默认'),userData='')
        home=p.session_root/'runtime'/'sessions'
        if home.is_dir():
            for path in sorted(home.iterdir()):
                try:
                    if path.is_dir() and directory(p.session_root,path.name)==path:
                        self.names.addItem(path.name,userData=path.name)
                except (OSError,ValueError):continue
        i18n.bind_combo_map(self.names,{'':'默认'})
        self.names.setCurrentIndex(max(0,self.names.findData(p.session)))
        body.addWidget(self.names)
        self.name=QLineEdit()
        i18n.bind_attr(self.name,'setPlaceholderText','新会话名称')
        self.name.setMaxLength(24)
        add=layout(None,True,gap=10)
        body.addLayout(add)
        add.addWidget(self.name)
        add.addWidget(Button('secondary','新建空白配置',Icon.ADD,self.create))
        body.addWidget(label('绑定游戏窗口',15,True))
        body.addWidget(label('子会话只控制这里指定的窗口，不启动新游戏。游戏进程变化后需重新绑定。',13,ink='dim',wrap=True))
        bind=layout(None,True,gap=10)
        body.addLayout(bind)
        self.windows=ComboBox()
        bind.addWidget(self.windows,1)
        bind.addWidget(Button('secondary','刷新',Icon.SYNC,self.refresh))
        self.status=label('',13,ink='dim',wrap=True,tr=False)
        body.addWidget(self.status)
        body.addWidget(Button('go','切换会话并应用绑定',Icon.PLAY_SOLID,self.switch))
        self.window_retry=PauseBackoff()
        self.recheck=QTimer(self.page)
        self.recheck.setSingleShot(True)
        self.recheck.timeout.connect(self.refresh)
        self._status_raw=''
        self._window_rows=[]
        i18n.on_change(self._retranslate)
        self.names.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def _set_status(self,text):
        self._status_raw=text
        if _qt_is_valid(self.status):
            self.status.setText(i18n.translate_event(text))

    def _update_current_label(self):
        if _qt_is_valid(self.current_label):
            name=self.p.session or i18n.t('默认')
            self.current_label.setText(i18n.t('当前会话 · {name}',name=name))

    def _populate_windows(self):
        if not _qt_is_valid(self.windows):return
        current=self.windows.currentData()
        self.windows.blockSignals(True)
        self.windows.clear()
        if not self.names.currentData():
            self.windows.addItem(i18n.t('自动识别唯一游戏窗口'),userData=None)
        for h,identity in self._window_rows:
            self.windows.addItem(i18n.t('白银之城 · PID {pid} · 窗口 {hwnd}',pid=identity[1],hwnd=h),userData=identity)
        if current is not None:
            pos=self.windows.findData(current)
            if pos>=0:self.windows.setCurrentIndex(pos)
        self.windows.blockSignals(False)

    def _retranslate(self):
        if not _qt_is_valid(self.page):return
        self._update_current_label()
        self._populate_windows()
        self._set_status(self._status_raw)

    def refresh(self,*_):
        self.recheck.stop()
        try:
            self._window_rows=list(screen.game_windows())
        except (OSError,screen.win32api.error):
            self._window_rows=[]
            self.windows.clear()
            delay=self.window_retry.next('windows')
            self._set_status(i18n.t('暂时无法读取游戏窗口，{delay:g} 秒后自动刷新。',delay=delay))
            self.recheck.start(round(delay*1000))
            return
        self.window_retry.reset()
        self._update_current_label()
        self._populate_windows()
        if self.names.currentData() and self.windows.count()==0:
            self._set_status('未找到游戏窗口，请启动或还原游戏后刷新')
        else:
            self._set_status('运行中的任务和更新需先结束。')

    def create(self):
        name=self.name.text().strip()
        if not name:return
        try:directory(self.p.session_root,name).mkdir(parents=True,exist_ok=False)
        except FileExistsError:self._set_status('会话名称已存在')
        except (OSError,ValueError) as exc:self._set_status(str(exc))
        else:
            self.names.addItem(name,userData=name)
            self.names.setCurrentIndex(self.names.count()-1)
            self.name.clear()

    def switch(self):
        if self.recheck.isActive():return
        name=self.names.currentData()
        identity=self.windows.currentData()
        p=self.p
        suite=getattr(p,'suite',None)
        if (p.updates.busy() or p.updates.job or p.updates.stage or p.worker.probe
                or getattr(p,'_game_boot',None) or (suite and (suite.running or suite.busy()))
                or getattr(p.updates,'check_job',None) or getattr(p,'pending_command',False)):
            self._set_status('任务、检查或更新正在进行，请等结束后再切换')
            return
        if (name and not identity) or (identity and screen.game_identity(identity[0])!=identity):
            self._set_status('请刷新并重新选择有效游戏窗口')
            return
        if p.session==name and screen.binding()==identity:
            self._set_status('已在当前会话')
            return
        p.next_session=(name,identity)
        if not p.close():p.next_session=None


def enter(root,name,identity,packaged):
    if name and not identity:raise ValueError('子会话必须绑定游戏窗口')
    folder=directory(root,name)
    logs=folder/'runtime'
    logs.mkdir(parents=True,exist_ok=True)
    # The new panel starts with its detail switch off, even on profile reload.
    detail_log.stop()
    if packaged:
        old=sys.stdout
        sys.stdout=sys.stderr=open(logs/'assistant.log','a',encoding='utf8',buffering=1)
        if old and getattr(old,'name',None) and str(old.name).endswith('assistant.log'):
            old.flush()
            # Libraries may have attached a console handler before the switch.
            for logger in (logging.getLogger(),*list(logging.root.manager.loggerDict.values())):
                if not isinstance(logger,logging.Logger):continue
                for handler in logger.handlers:
                    if isinstance(handler,logging.StreamHandler) and handler.stream is old:
                        handler.setStream(sys.stdout)
            if hasattr(old,'close'):old.close()
    from simple_combat import forget_verified
    forget_verified()
    screen.bind_game(identity)
    return folder,logs
