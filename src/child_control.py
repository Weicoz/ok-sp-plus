"""The main panel owns one dispatch, the Windows child owns all game input."""
import logging
import threading
import time
import uuid

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer
from shiboken6 import isValid as _qt_is_valid

import child_desktop
import child_link as link
import i18n


class Control(QObject):
    launched=Signal(str,object,str)

    def __init__(self,panel):
        super().__init__(panel)
        self.p=panel
        self.task=''
        self.run=''
        self.pipe=None
        self.server=None
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.launched.connect(self.on_launch)
        self._last_status_text=''
        self._last_status_task=''
        self._last_queue_text=''
        self.last_capture={}
        i18n.on_change(self._retranslate)

    @property
    def active(self):return bool(self.run)

    def _display_status(self,text,task=None):
        p=self.p
        msg=i18n.t('子会话 · ')+i18n.translate_event(text)
        active_task=self.task if task is None else task
        if _qt_is_valid(p.status):p.status.setText(msg)
        if _qt_is_valid(p.summary):p.summary.setText(msg)
        if _qt_is_valid(p.task_state):p.task_state.setText(msg)
        if active_task=='daily' and _qt_is_valid(p.daily_status):p.daily_status.setText(msg)
        if active_task in ('vine','advice') and _qt_is_valid(p.vine_status):p.vine_status.setText(msg)
        if active_task=='hotel' and _qt_is_valid(p.hotel_status):p.hotel_status.setText(msg)

    def _retranslate(self):
        if not _qt_is_valid(self) or not self.active:return
        if self._last_status_text:
            self._display_status(self._last_status_text,self._last_status_task)
        pill=getattr(self.p,'queue_pill',None)
        if pill is not None and _qt_is_valid(pill) and self._last_queue_text:
            pill.setText(i18n.translate_event(self._last_queue_text))

    def status(self,text,log=True):
        raw='子会话 · '+text
        p=self.p
        if log:p.note(raw)
        self._last_status_text=text
        self._last_status_task=self.task
        self._display_status(text,self.task)

    def start(self,task):
        p=self.p
        if self.active:
            if task==self.task:self.stop()
            return False
        if p.suite.busy() or p.suite.running or p.worker.probe or p.updates.installing:
            self.status('请先停止当前任务')
            return False
        if p.session:
            self.status('请切回默认配置，账号绑定的窗口不能跨桌面复用')
            return False
        if p.suite.j.rotation or p.suite.temporary_plan:
            self.status('账号轮换需要在独立桌面内运行')
            return False
        p.save_config()
        if p.config_write_blocked or p.config_warning:
            self.status(p.config_warning or '请先核对本地设置')
            return False
        self.payload=link.snapshot(p,task)
        p.daily.close_assistant=False
        p.suite.command_result=None
        self.run=uuid.uuid4().hex
        self.task=task
        self.last_capture={}
        self.pid=self.child=None
        self.sent=self.stopping=False
        self.disabled=[page for name,page in p.pages.items() if name!='logs' and page.isEnabled()]
        for page in self.disabled:page.setEnabled(False)
        self.status('正在连接独立桌面，按 F8 取消')
        p.refresh_window()
        run=self.run
        try:
            child_desktop.ensure_connected(p,
                lambda child:self.connected(child) if run==self.run else None,
                lambda text:self.finish(text) if run==self.run else None)
        except Exception as exc:self.finish(str(exc))
        return self.active

    def connected(self,child):
        if not self.active or self.stopping:return
        self.child=child
        self.server=QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self.accept)
        if not self.server.listen(link.pipe_name(self.run)):
            self.finish('无法建立本机通信，请重试')
            return
        self.status('已连接，正在启动执行端')
        self.deadline=time.monotonic()+60
        self.timer.start(400)
        def launch(run):
            try:
                from child_launch import launch as start
                pid=start(child,run)
                error=''
            except Exception as exc:
                logging.exception('独立桌面执行端启动失败')
                pid,error=None,str(exc)
            try:self.launched.emit(run,pid,error)
            except RuntimeError:pass  # main panel was closed during startup
        threading.Thread(target=launch,args=(self.run,),daemon=False).start()

    def on_launch(self,run,pid,error):
        if self.run!=run:return
        if error or not pid:
            self.finish(error or '未找到子会话执行端')
            return
        self.pid=pid
        self.dispatch()

    def accept(self):
        if self.sender()!=self.server:return
        sock=self.server.nextPendingConnection()
        if not sock:return
        if self.pipe:
            sock.abort()
            sock.deleteLater()
            return
        self.pipe=sock
        sock.disconnected.connect(self.disconnected)
        sock.readyRead.connect(self.read)
        self.dispatch()

    def dispatch(self):
        if not self.pid or not self.pipe or self.sent or self.stopping:return
        try:
            api=child_desktop.windows()
            if (link.peer_pid(self.pipe,server=False)!=self.pid or
                    api.process_session_id(self.pid)!=self.child or api.child_session_id()!=self.child
                    or api.session_state(self.child)!='Active'):
                raise RuntimeError('无法核对独立桌面执行端')
            self.server.close()
            self.sent=link.write(self.pipe,start=self.payload)
            if not self.sent:raise RuntimeError('未发送任务')
            self.status('执行端已连接，正在核对游戏')
        except Exception as exc:self.finish(str(exc))

    def read(self):
        if not self.pipe or self.sender()!=self.pipe:return
        try:
            for data in link.packets(self.pipe):
                if not self.sent:raise ValueError('执行端未就绪')
                if not self.stopping:self.deadline=time.monotonic()+30
                if 'capture' in data:
                    sample=link.capture_counters(data['capture'])
                    if sample:
                        self.last_capture=dict(sample,task=self.task,sampled_at=time.strftime('%Y-%m-%d %H:%M:%S'))
                if 'done' in data:
                    self.p.suite.command_result=data.get('result')
                    self.p.daily.close_assistant=data.get('close') is True
                    self.finish(str(data['done']))
                    return
                if self.stopping:continue
                if 'log' in data:
                    text=str(data['log'])
                    self.p.note('子会话 · '+text)
                    if data.get('cafe'):
                        box=self.p.cafe_log
                        box.insertItem(0,time.strftime('%H:%M:%S')+'    '+i18n.translate_event(text))
                        if box.count()>80:box.takeItem(80)
                if 'status' in data:
                    self.status(str(data['status']),False)
                    raw_queue=str(data.get('queue','') or '')
                    self._last_queue_text=raw_queue
                    pill=self.p.queue_pill
                    pill.setText(i18n.translate_event(raw_queue))
                    pill.setVisible(bool(pill.text()))
        except (ValueError,TypeError,RuntimeError):
            logging.exception('子会话通信异常')
            self.finish('通信异常，已断开执行端，请核对游戏状态')

    def disconnected(self):
        if self.sender()==self.pipe and self.active:
            self.finish('执行端连接已断开，请核对任务记录')

    def tick(self):
        if not self.active:return
        if time.monotonic()>self.deadline:
            self.finish('等待执行端超时，已断开，请核对任务记录')
        elif self.sent and not self.stopping:
            link.write(self.pipe,ping=True)

    def stop(self):
        if not self.active or self.stopping:return
        self.stopping=True
        if not self.sent or not link.write(self.pipe,stop=True):
            self.finish('已取消启动' if not self.sent else '连接已断开，请核对任务记录')
            return
        self.status('正在停止任务')
        self.deadline=time.monotonic()+15

    def finish(self,text):
        if not self.active:return
        child_desktop.cancel_connect(self.p)
        self.timer.stop()
        p=self.p
        task,self.task=self.task,''
        self.run=''
        sock,self.pipe=self.pipe,None
        if sock:
            sock.abort()
            sock.deleteLater()
        if self.server:
            self.server.close()
            self.server.deleteLater()
            self.server=None
        for page in self.disabled:page.setEnabled(True)
        if task=='daily':p.daily_exit.setChecked(False)
        if self.sent:
            # The child was the only writer of the queue and run records.
            q=p.suite
            q.j=type(q.j)(q.j.path.parent)
            q.plans.details=type(q.plans.details)(q.j.path.parent)
            q.goals.load()
            q.goals._rebuild_goals()
            q.goals._refresh()
        p.suite.show_plan(text)
        self.status(text)
        p.refresh_power()
        if task=='daily' and p.daily.close_assistant:QTimer.singleShot(0,p.close)

    def shutdown(self):
        if self.active:
            self.stop()
            self.finish('主助手已关闭，停止子会话任务')
        child_desktop.dispose_desktop(self.p)
