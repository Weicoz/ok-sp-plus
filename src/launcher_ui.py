"""Shared first-run and settings UI for the official Silver Palace launcher."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog,QFileDialog,QHBoxLayout
from qfluentwidgets import FluentIcon as Icon

from entry import (GLOBAL_LAUNCHER,LAUNCHER,LAUNCHER_FILES,discover,launcher_channel,
                   official,official_error)
from panel_kit import Button,Glyph,caption,colors,label,layout,surface
import i18n


def current_path(saved):
    return saved if official(saved) else discover()


def load_preferences(p,cfg,legacy):
    p.launcher_path=cfg['launcher_path']
    p.launcher_candidate=current_path(p.launcher_path)
    # A fresh install must confirm even a valid suggestion. Prior installs
    # may already be using the desktop shortcut with no explicit path.
    p.launcher_setup_done=(cfg['launcher_setup_done'] or official(p.launcher_path)
                           or (legacy and not p.launcher_path and bool(p.launcher_candidate)))


def launcher_prefix(path):
    key={LAUNCHER:'国服  ·  ',GLOBAL_LAUNCHER:'国际服  ·  '}.get(launcher_channel(path),'')
    return i18n.t(key) if key else ''


def show_path(p):
    path=p.launcher_candidate
    if p.launcher_path and path!=p.launcher_path:
        p.entry_path.setText(i18n.t('已保存的启动器无效，请重新选择。'))
    elif not path:
        p.entry_path.setText(i18n.t('未找到唯一的启动器，请手动选择国服或国际服启动器。'))
    else:
        source=i18n.t('自动识别  ·  ') if path!=p.launcher_path else ''
        channel=launcher_channel(path)
        prefix=launcher_prefix(path)
        hint=''
        if channel and (channel==GLOBAL_LAUNCHER)!=p.server_profile.international:
            hint=i18n.t('\n与当前区服设置不同，请在下方核对区服后再自动启动。')
        p.entry_path.setText(source+prefix+path+hint)
    p.entry_path.setToolTip(path)


class LauncherDialog(QDialog):
    def __init__(self,parent,candidate,first):
        super().__init__(parent)
        i18n.bind_attr(self,'setWindowTitle','OK-SP  ·  游戏启动器')
        self.setWindowFlag(Qt.WindowContextHelpButtonHint,False)
        self.setObjectName('gameLauncher')
        self.setStyleSheet('#gameLauncher {background:'+colors()['canvas']+'}')
        self.setFixedWidth(542)
        body=layout(self,margins=(23,22,23,18),gap=15)
        head=QHBoxLayout()
        head.addWidget(Glyph(Icon.GAME,'manual',23))
        head.addWidget(label('选择《白银之城》官方启动器',19,True),1)
        body.addLayout(head)
        body.addWidget(caption('国服和国际服均可选 Launcher.exe 或下方对应的版本程序。游戏内建议使用简体中文。英文仅支持部分登录、剧情和任务界面。'))
        card=surface()
        body.addWidget(card)
        box=layout(card,margins=(15,13,15,14),gap=8)
        row=QHBoxLayout()
        self.source=label('',14,True)
        row.addWidget(self.source,1)
        self.browse=Button('secondary','选择文件',Icon.FOLDER,self.choose)
        row.addWidget(self.browse)
        box.addLayout(row)
        self.location=label('',13,ink='dim',wrap=True)
        self.location.setMaximumWidth(460)
        box.addWidget(self.location)
        self.error=label('',13,True,ink='danger',wrap=True)
        self.error.hide()
        box.addWidget(self.error)
        body.addWidget(caption(' / '.join(LAUNCHER_FILES[1:])))
        body.addWidget(caption('确认后只保存路径，不会启动游戏。以后可在「设置 → 游戏启动器」修改。'))
        buttons=QHBoxLayout()
        buttons.addStretch()
        self.later=Button('flat','稍后设置' if first else '取消',slot=self.reject)
        self.confirm=Button('go','确认位置',Icon.ACCEPT,self.save)
        buttons.addWidget(self.later)
        buttons.addWidget(self.confirm)
        body.addLayout(buttons)
        for item in self.findChildren(Button):item.setAutoDefault(False)
        detected=first or candidate!=getattr(parent,'launcher_path','')
        self.set_candidate(candidate,'检测到启动器' if detected else '当前启动器')

    def set_candidate(self,path,source):
        self.attempted=path
        self.reason=official_error(path)
        self.path=path if not self.reason else ''
        self.source.setText(launcher_prefix(self.path)+i18n.t(source) if self.path else i18n.t('请选择启动器'))
        self.location.setText(self.path or (i18n.t(self.reason) if path else i18n.t('没有找到可用的官方启动器。')))
        self.location.setToolTip(self.path)
        self.confirm.setEnabled(bool(self.path))
        self.error.hide()
        (self.confirm if self.path else self.browse).setDefault(True)

    def choose(self):
        path,_=QFileDialog.getOpenFileName(self,i18n.t('选择白银之城官方启动器'),self.path,
                                           i18n.t('白银之城启动器')+' ('+' '.join(LAUNCHER_FILES)+')')
        if not path:return
        self.set_candidate(path,'已选择启动器')
        if not self.path:self.invalid()

    def invalid(self,path=None):
        self.confirm.setEnabled(False)
        target=path if path is not None else (self.path or getattr(self,'attempted',''))
        reason=official_error(target)
        self.error.setText(i18n.t('无法核对官方启动器文件：{reason}',reason=i18n.t(reason)) if reason
                           else i18n.t('无法核对官方启动器文件。请选择国服或国际服的官方启动器。'))
        self.error.show()

    def save(self):
        if not official(self.path):
            self.invalid(self.path or getattr(self,'attempted',''))
            return
        self.accept()


def choose_launcher(p,first=False):
    if p.brewing or p.entering or (first and p.launcher_setup_done):return
    candidate=p.launcher_candidate if first else current_path(p.launcher_path)
    dialog=LauncherDialog(p,candidate,first)
    resume=p.timer.isActive() and not (p.running or p.worker.preparing)
    if resume:p.timer.stop()
    try:
        if dialog.exec()==QDialog.Accepted:
            p.launcher_path=p.launcher_candidate=dialog.path
            show_path(p)
        elif not first:
            return
        p.launcher_setup_done=True
        p.save_config()
    finally:
        dialog.deleteLater()
        if resume:p.timer.start()
