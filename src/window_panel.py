"""Shared window controls for the game selected by the host application."""
import os
from pathlib import Path
from PySide6.QtCore import Qt,QPoint
from PySide6.QtWidgets import QFrame,QHBoxLayout,QButtonGroup,QFileDialog,QMessageBox
from qfluentwidgets import FluentIcon as Icon,RadioButton
from panel_kit import Button,label,caption,layout,scroll,rule,toggle,colors,stylesheet
from screen import CAPTURE_HEALTH,Capture
from diagnostics import build_diagnostics,with_child_capture
from update_ui import VERSION
import i18n


METHODS=(
    ('WGC','WGC','默认方式，支持后台窗口采集（需 Windows 10 1903 及以上）。'),
    ('WGC HDR','WGC_HDR','开启 HDR 后画面过亮时可尝试。'),
    ('窗口 RenderFull','BitBlt_RenderFull','兼容模式，速度较慢，适合排查黑屏。'),
)
INPUTS=((True,'允许后台运行 · PostMessage','切出后向游戏窗口发送消息，不主动切回游戏。请勿最小化。'),
        (False,'仅前台运行 · SendInput','切到其他窗口时暂停任务，切回游戏后继续。'),
        ('child','子会话（鼠标隔离）','开始任务时自动连接独立桌面。首次使用需登录 Windows。'))


def configure(p,cfg):
    p.child_mode=cfg.get('child_mode') is True
    p.capture_preference=cfg.get('capture_preference','WGC')
    if p.capture_preference not in {key for key,_,_ in METHODS}:p.capture_preference='WGC'
    Capture.preferred=p.capture_preference
    i18n.bind_attr(p.method,'setText',dict((k,title) for k,title,_ in METHODS)[p.capture_preference])
    i18n.bind_attr(p.method,'setToolTip','优先截图方式。不可用时会自动回退，实际方式见窗口采集。'
                       'Windows 10 1903 以下的旧系统不支持 WGC，会自动使用「窗口 RenderFull」。')
    p.show_marks=cfg.get('show_marks',True)
    p.cursor_sync=bool(cfg.get('cursor_sync',True))
    p.mouse_guard=cfg.get('mouse_guard',True)


class WindowPanel(QFrame):
    def __init__(self,p,logs):
        super().__init__(p,Qt.Popup | Qt.FramelessWindowHint)
        self.p=p
        self.logs=logs
        self.setObjectName('windowOptions')
        self.setAttribute(Qt.WA_DeleteOnClose,False)
        root=layout(self,margins=(16,12,14,12),gap=8)
        head=QHBoxLayout()
        root.addLayout(head)
        head.addWidget(label('游戏窗口',17,True))
        self.status=label('',12,ink='chip')
        head.addWidget(self.status)
        head.addStretch()
        head.addWidget(Button('flat',icon=Icon.CLOSE,slot=self.hide,height=28))
        row=QHBoxLayout()
        root.addLayout(row)
        row.addWidget(label('PC  ·  SilverPalaceClient-Win64-Shipping.exe',12,ink='dim',elide=True,tr=False),1)
        row.addWidget(Button('small',icon=Icon.SYNC,slot=self.refresh,height=30))
        row.itemAt(1).widget().setFixedWidth(32)
        i18n.bind_attr(row.itemAt(1).widget(),'setToolTip','重新检测游戏窗口')
        self.preview=Button('secondary','截图预览',Icon.CAMERA,self.probe,31)
        row.addWidget(self.preview)
        area=scroll()
        root.addWidget(area,1)
        content=layout(area.widget(),margins=(0,0,6,1),gap=5)
        content.setAlignment(Qt.AlignTop)
        self.interact=self.radios(content,'交互方式',INPUTS,self.input)
        self.child=Button('secondary','打开独立桌面（测试）',Icon.FULL_SCREEN,self.child_desktop,34)
        i18n.bind_attr(self.child,'setToolTip','在 Windows 子会话中运行游戏和助手。需要重新打开游戏，不会接管主桌面鼠标。')
        content.addWidget(self.child)
        self.child_hint=label('',12,ink='dim',wrap=True)
        content.addWidget(self.child_hint)
        self.capture=self.radios(content,'截图方式',METHODS,self.prefer)
        self.cursor=toggle(p.cursor_sync,'后台点击时短暂移动鼠标并归位')
        self.cursor.checkedChanged.connect(self.set_cursor)
        cursor=QHBoxLayout()
        cursor.addWidget(caption('后台点击时短暂移动鼠标并归位'),1)
        cursor.addWidget(self.cursor)
        content.addLayout(cursor)
        title='前后台鼠标操作短时保护'
        self.guard=toggle(p.mouse_guard,title)
        i18n.bind_attr(self.guard,'setToolTip','移动、点击、滚轮和转向时短暂忽略实体鼠标输入，单次最多 0.2 秒。持续普攻不长锁，切换游戏焦点或按 F8 即解除。键盘仍可用。')
        self.guard.checkedChanged.connect(self.set_guard)
        guard=QHBoxLayout()
        guard.addWidget(caption(title),1)
        guard.addWidget(self.guard)
        content.addLayout(guard)
        self.marks=toggle(p.show_marks,'在预览中标记交互位置')
        self.marks.checkedChanged.connect(self.set_marks)
        marks=QHBoxLayout()
        marks.addWidget(caption('在预览中标记交互位置'),1)
        marks.addWidget(self.marks)
        content.addLayout(marks)
        rule(root)
        footer=QHBoxLayout()
        root.addLayout(footer)
        footer.setSpacing(3)
        footer.addWidget(Button('flat','导出诊断包',Icon.DOWNLOAD,self.export))
        footer.addWidget(Button('flat','日志目录',Icon.FOLDER,self.open_logs))
        footer.addWidget(Button('flat','查看日志',Icon.HISTORY,lambda:self.navigate('logs')))
        self.ocr=Button('flat','OCR',Icon.SEARCH,lambda:self.probe(ocr=True),tr=False)
        i18n.bind_attr(self.ocr,'setToolTip','只识别当前游戏画面中的文字，结果仅在本机显示')
        footer.addWidget(self.ocr)
        footer.addStretch()

    def radios(self,content,title,spec,select):
        heading=caption(title)
        heading.setContentsMargins(0,5,0,2)
        content.addWidget(heading)
        group=QButtonGroup(self)
        rows={}
        for key,name,hint in spec:
            row=Button('task',height=55)
            row.setCheckable(True)
            i18n.bind_attr(row,'setAccessibleName',name)
            group.addButton(row)
            line=layout(row,True,(11,0,10,0),6)
            indicator=RadioButton()
            indicator.setFixedWidth(23)
            indicator.setFocusPolicy(Qt.NoFocus)
            indicator.setAttribute(Qt.WA_TransparentForMouseEvents)
            row.toggled.connect(indicator.setChecked)
            line.addWidget(indicator)
            texts=layout(None,gap=1)
            texts.addWidget(label(name,13,True))
            texts.addWidget(label(hint,12,ink='dim',elide=True))
            line.addLayout(texts,1)
            row.clicked.connect(lambda _,value=key:select(value))
            rows[key]=row
            content.addWidget(row)
        return rows

    def refresh(self):
        self.p.refresh_window()
        self.status.setText(self.p.connection.text())
        self.capture[self.p.capture_preference].setChecked(True)
        isolated=self.p.child_mode
        self.interact['child' if isolated else self.p.buttons['background'].isChecked()].setChecked(True)
        remote=getattr(getattr(self.p,'child_control',None),'active',False)
        ready=not (remote or self.p.entering or self.p.brewing or self.p.worker.preparing)
        for widget in (*self.capture.values(),self.marks,self.cursor,self.guard,self.preview):
            widget.setEnabled(ready)
        self.preview.setEnabled(ready and not isolated)
        self.ocr.setEnabled(ready and not self.p.running and not isolated)
        from child_desktop import can_switch
        switch=can_switch(self.p)
        for key,widget in self.interact.items():
            widget.setEnabled(switch if isolated or key=='child' else ready)
        i18n.bind_attr(self.child,'setText','查看独立桌面' if isolated else '打开独立桌面（测试）')
        hint_key=('主助手可直接开始和停止任务。主桌面的游戏不会迁移，请先退出游戏。'
                  if isolated else '手动切换会关闭主助手。需要自动连接时，请选择上方「子会话」。')
        i18n.bind_attr(self.child_hint,'setText',hint_key)
        i18n.bind_attr(self.child,'setToolTip',hint_key)
        self.child.setEnabled(isolated or switch)

    def child_desktop(self):
        from child_desktop import request_desktop
        self.hide()
        request_desktop(self.p)

    def open_panel(self):
        self.refresh()
        anchor=self.p.capture_link
        rect=anchor.screen().availableGeometry()
        self.setStyleSheet(stylesheet(colors())+'#windowOptions{background:%s;border:1px solid %s;border-radius:10px}'%
                           (colors()['panel'],colors()['edge']))
        self.resize(496,min(540,rect.height()-22))
        pos=anchor.mapToGlobal(QPoint(0,anchor.height()+6))
        self.move(max(rect.left(),min(pos.x(),rect.right()-self.width())),
                  max(rect.top(),min(pos.y(),rect.bottom()-self.height())))
        self.show()
        self.raise_()

    def prefer(self,key):
        configure(self.p,dict(capture_preference=key,show_marks=self.p.show_marks,cursor_sync=self.p.cursor_sync,
                              mouse_guard=self.p.mouse_guard,child_mode=self.p.child_mode))
        self.p.sync()

    def input(self,enabled):
        from child_desktop import can_switch
        isolated=enabled=='child'
        if self.p.child_mode!=isolated and not can_switch(self.p):
            self.refresh()
            return
        self.p.child_mode=isolated
        background=self.p.buttons['background']
        if not isolated and background.isChecked()!=enabled:
            background.setChecked(enabled)  # checkedChanged calls sync and saves.
        else:
            self.p.sync()
        self.refresh()

    def set_marks(self,enabled):
        self.p.show_marks=enabled
        self.p.sync()

    def set_cursor(self,enabled):
        self.p.cursor_sync=enabled
        self.p.sync()

    def set_guard(self,enabled):
        self.p.mouse_guard=enabled
        self.p.sync()

    def navigate(self,page):
        self.hide()
        self.p.switchTo(self.p.pages[page])

    def probe(self,checked=False,ocr=False):
        self.navigate('capture')
        self.p.ocr_result.hide()
        self.p.worker.probe='ocr' if ocr else True

    def open_logs(self):
        self.hide()
        try:os.startfile(str(self.logs))
        except OSError:QMessageBox.warning(self.p,i18n.t('日志'),i18n.t('无法打开日志目录'))

    def export(self):
        self.hide()
        dest,_=QFileDialog.getSaveFileName(self.p,i18n.t('导出诊断包'),'OK-SP-diagnostics.zip',i18n.t('诊断包 (*.zip)'))
        if not dest:return
        if not dest.lower().endswith('.zip'):dest+='.zip'
        rows=[self.p.events.item(i).text() for i in range(self.p.events.count()-1,-1,-1)]
        w=self.p.worker
        state={
            'version':VERSION,
            'status':self.p.status.text(),
            'goal':self.p.goal.text(),
            'running':bool(self.p.running),'entering':bool(self.p.entering),
            'brewing':bool(self.p.brewing),'hotel_active':bool(self.p.hotel_active),
            'capture_preference':getattr(self.p,'capture_preference',''),
            'child_mode':getattr(self.p,'child_mode',False),
            'cursor_sync':bool(getattr(self.p,'cursor_sync',False)),
            'mouse_guard':bool(self.p.mouse_guard),
            'worker':{'live':bool(w.live),'preparing':bool(w.preparing),
                      'combat_paused':bool(w.combat_paused),'checked':bool(w.checked),
                      'version':int(w.version)},
        }
        try:
            path=build_diagnostics(dest,logs_dir=self.logs,cfg=w.cfg,events=rows,
                                   state=state,health=with_child_capture(self.p,CAPTURE_HEALTH.snapshot()),
                                   replay=w.journal.snapshot())
            QMessageBox.information(self.p,i18n.t('诊断包'),i18n.t('诊断包已保存：\n{path}\n\n默认不含截图；日志和配置中的本机路径已过滤。',path=path))
        except Exception as exc:
            QMessageBox.warning(self.p,i18n.t('诊断包'),i18n.t('导出失败：{exc}',exc=exc))
