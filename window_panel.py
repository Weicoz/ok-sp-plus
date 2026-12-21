"""Shared window controls for the game selected by the host application."""
import os
from pathlib import Path
from PySide6.QtCore import Qt,QPoint
from PySide6.QtWidgets import QFrame,QHBoxLayout,QButtonGroup,QFileDialog,QMessageBox
from qfluentwidgets import FluentIcon as Icon,RadioButton
from panel_kit import Button,label,caption,layout,scroll,rule,toggle,colors,stylesheet
from screen import CAPTURE_HEALTH,Capture
from diagnostics import build_diagnostics
from update_ui import VERSION


METHODS=(
    ('WGC','WGC','默认方式，支持后台窗口采集。'),
    ('WGC HDR','WGC_HDR','开启 HDR 后画面过亮时可尝试。'),
    ('窗口 RenderFull','BitBlt_RenderFull','兼容模式，速度较慢，适合排查黑屏。'),
)
INPUTS=((True,'允许后台运行 · PostMessage','切出后向游戏窗口发送消息，不主动切回游戏。请勿最小化。'),
        (False,'仅前台运行 · SendInput','切到其他窗口时暂停任务，切回游戏后继续。'))


def configure(p,cfg):
    p.capture_preference=cfg.get('capture_preference','WGC')
    if p.capture_preference not in {key for key,_,_ in METHODS}:p.capture_preference='WGC'
    Capture.preferred=p.capture_preference
    p.method.setText(dict((k,title) for k,title,_ in METHODS)[p.capture_preference])
    p.method.setToolTip('优先截图方式。不可用时会自动回退，实际方式见窗口采集。')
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
        row.addWidget(label('PC  ·  SilverPalaceClient-Win64-Shipping.exe',12,ink='dim',elide=True),1)
        row.addWidget(Button('small',icon=Icon.SYNC,slot=self.refresh,height=30))
        row.itemAt(1).widget().setFixedWidth(32)
        row.itemAt(1).widget().setToolTip('重新检测游戏窗口')
        self.preview=Button('secondary','截图预览',Icon.CAMERA,self.probe,31)
        row.addWidget(self.preview)
        area=scroll()
        root.addWidget(area,1)
        content=layout(area.widget(),margins=(0,0,6,1),gap=5)
        content.setAlignment(Qt.AlignTop)
        self.capture=self.radios(content,'截图方式',METHODS,self.prefer)
        self.interact=self.radios(content,'交互方式',INPUTS,self.input)
        self.cursor=toggle(p.cursor_sync,'后台点击时短暂移动鼠标并归位')
        self.cursor.checkedChanged.connect(self.set_cursor)
        cursor=QHBoxLayout()
        cursor.addWidget(caption('后台点击时短暂移动鼠标并归位'),1)
        cursor.addWidget(self.cursor)
        content.addLayout(cursor)
        title='咖啡和红藤后台点击时短暂屏蔽鼠标'
        self.guard=toggle(p.mouse_guard,title)
        self.guard.setToolTip('仅在同步光标时生效。每次约 0.1 秒，期间实体鼠标移动、点击和滚轮会被忽略，键盘仍可用。')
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
        self.ocr=Button('flat','OCR',Icon.SEARCH,lambda:self.probe(ocr=True))
        self.ocr.setToolTip('只识别当前游戏画面中的文字，结果仅在本机显示')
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
            row.setAccessibleName(name)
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
        self.interact[self.p.buttons['background'].isChecked()].setChecked(True)
        ready=not (self.p.entering or self.p.brewing or self.p.worker.preparing)
        for widget in (*self.capture.values(),*self.interact.values(),self.marks,self.cursor,self.guard,self.preview):
            widget.setEnabled(ready)
        self.ocr.setEnabled(ready and not self.p.running)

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
                              mouse_guard=self.p.mouse_guard))
        self.p.sync()

    def input(self,enabled):
        self.p.buttons['background'].setChecked(enabled)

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
        except OSError:QMessageBox.warning(self.p,'日志','无法打开日志目录')

    def export(self):
        self.hide()
        dest,_=QFileDialog.getSaveFileName(self.p,'导出诊断包','OK-SP-diagnostics.zip','诊断包 (*.zip)')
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
            'cursor_sync':bool(getattr(self.p,'cursor_sync',False)),
            'worker':{'live':bool(w.live),'preparing':bool(w.preparing),
                      'combat_paused':bool(w.combat_paused),'checked':bool(w.checked),
                      'version':int(w.version)},
        }
        try:
            path=build_diagnostics(dest,logs_dir=self.logs,cfg=w.cfg,events=rows,
                                   state=state,health=CAPTURE_HEALTH.snapshot(),
                                   replay=w.journal.snapshot())
            QMessageBox.information(self.p,'诊断包','诊断包已保存：\n'+str(path)+'\n\n默认不含截图；日志和配置中的本机路径已过滤。')
        except Exception as exc:
            QMessageBox.warning(self.p,'诊断包','导出失败：'+str(exc))
