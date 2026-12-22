"""Remember the assistant window in Qt logical coordinates, independently of game pixels."""
import json
import logging
from PySide6.QtCore import QObject, QEvent, QRect, QTimer, Qt
from PySide6.QtGui import QGuiApplication
from config_store import atomic_write_text


def initial_rect(area):
    width=min(1220,area.width(),max(900,area.width()-36))
    height=min(945,area.height(),max(620,area.height()-48))
    return QRect(area.x()+(area.width()-width)//2,area.y()+(area.height()-height)//2,width,height)


def placement(data, screens, primary, minimum):
    if not isinstance(data,dict):return
    values=[data.get(k) for k in ('left','top','width','height')]
    if any(type(n)!=int or abs(n)>1_000_000 for n in values):return
    x,y,width,height=values
    if width<=0 or height<=0:return
    area=screens.get(data.get('screen')) if isinstance(data.get('screen'),str) else None
    if area is None:area=primary
    width=min(area.width(),max(minimum.width(),width))
    height=min(area.height(),max(minimum.height(),height))
    x=max(0,min(x,area.width()-width))
    y=max(0,min(y,area.height()-height))
    return QRect(area.x()+x,area.y()+y,width,height)


class WindowPlacement(QObject):
    def __init__(self,panel):
        super().__init__(panel)
        self.panel=panel
        self.path=panel.cfgpath.with_name('settings-window.json')
        self.timer=QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.save)
        self.last=None
        self.shown=False
        try:data=json.loads(self.path.read_text(encoding='utf8'))
        except (OSError,ValueError):data=None
        screens={screen.name():screen.availableGeometry() for screen in QGuiApplication.screens()}
        primary=QGuiApplication.primaryScreen().availableGeometry()
        rect=placement(data,screens,primary,panel.minimumSize())
        if not rect:
            panel.setGeometry(initial_rect(panel.screen().availableGeometry()))
        if rect:
            self.last=data
            panel.setGeometry(rect)
            panel.collapsed=data.get('collapsed') is True
            panel.fit_sidebar()
            if data.get('maximized') is True:
                panel.setWindowState(Qt.WindowMaximized)
        panel.installEventFilter(self)

    def eventFilter(self,obj,event):
        kind=event.type()
        if kind==QEvent.Show:self.shown=True
        if kind==QEvent.Close:
            self.timer.stop()
            self.save()
        elif kind in (QEvent.Move,QEvent.Resize,QEvent.WindowStateChange,QEvent.Show):
            self.timer.start(450)
        return False

    def save(self):
        panel=self.panel
        if not self.shown or panel.isFullScreen():return
        maximized=panel.isMaximized()
        rect=panel.normalGeometry() if maximized or panel.isMinimized() else panel.geometry()
        if not rect.isValid():return
        screen=QGuiApplication.screenAt(rect.center()) or panel.screen()
        area=screen.availableGeometry()
        data=dict(screen=screen.name(),left=rect.x()-area.x(),top=rect.y()-area.y(),
                  width=rect.width(),height=rect.height(),maximized=maximized,collapsed=panel.collapsed)
        if data==self.last:return
        try:atomic_write_text(self.path,json.dumps(data))
        except OSError:
            logging.warning('未能保存助手窗口布局',exc_info=True)
        else:self.last=data
