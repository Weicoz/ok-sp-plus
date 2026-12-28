"""Single-task guest. Only the main panel holding app.lock may request a run."""
import logging
import sys
import time

from PySide6.QtCore import QLockFile,QTimer
from PySide6.QtNetwork import QLocalSocket

import child_link as link
import managed_session


class Executor:
    def __init__(self,panel,socket,api):
        self.p=panel
        self.socket=socket
        self.api=api
        self.task=''
        self.started=self.ending=False
        self.deadline=time.monotonic()+20
        self.last=None
        self.last_at=0.
        self.next_sample=0.
        self.timer=QTimer(panel)
        self.timer.timeout.connect(self.tick)
        self.timer.start(150)
        socket.readyRead.connect(self.read)
        socket.disconnected.connect(self.stop)
        panel.forward_note=self.log
        panel.executor_stop=self.stop

    def log(self,text):
        if not self.ending:
            link.write(self.socket,log=str(text)[:2048],cafe=self.p.brewing)

    def read(self):
        if self.ending:return
        try:
            for packet in link.packets(self.socket):
                self.deadline=time.monotonic()+12
                if packet=={'stop':True}:
                    self.stop()
                    return
                if packet=={'ping':True}:continue
                if self.task or set(packet)!={'start'}:raise ValueError('无效的任务请求')
                payload=packet['start']
                self.task=payload['task']
                if self.p.config_warning:raise ValueError(self.p.config_warning)
                self.action=link.apply_request(self.p,payload)
                # Consume any buffered cancellation before inspecting the game.
                QTimer.singleShot(0,self.prepare)
        except Exception as exc:
            logging.exception('子会话任务无效')
            self.finish('未启动 · '+str(exc))

    def prepare(self):
        if self.ending:return
        import child_game
        child_game.ensure_game(self.p,self.start,self.finish)

    def start(self):
        if self.ending:return
        if not self.valid():
            self.stop()
            return
        self.started=True
        self.log('已确认独立桌面游戏窗口，开始任务')
        self.action()
        if not (self.p.suite.running or self.p.suite.busy()):
            self.finish(self.p.suite.command_result or self.p.suite.state.text() or '任务未能启动')

    def valid(self):
        return (self.socket.state()==QLocalSocket.ConnectedState and time.monotonic()<self.deadline
                and self.api.session_state(self.api.current_session_id())=='Active')

    def capture_sample(self,final=False):
        now=time.monotonic()
        if not final and now<self.next_sample:return {}
        self.next_sample=now+5.
        try:
            from screen import CAPTURE_HEALTH
            return {'capture':link.capture_counters(CAPTURE_HEALTH.snapshot())}
        except Exception:
            # Diagnostics must never stop a heartbeat or a final task reply.
            return {}

    def tick(self):
        if self.ending:return
        p=self.p
        q=p.suite
        if not self.valid():
            self.stop()
            return
        if not self.task:return
        # While the guest waits for a launcher to exit, continue sending the
        # usual status heartbeat so the host does not time out mid-cleanup.
        if (self.started and not (q.running or q.busy()) and
                not (self.task=='command' and managed_session.closing(p,self.log))):
            text=q.command_result if self.task in ('queue','resume','command') else p.status.text()
            self.finish(('队列已完成' if text=='' else text) or q.state.text() or '任务已结束')
            return
        state=(p.status.text(),p.queue_pill.text() if not p.queue_pill.isHidden() else '')
        now=time.monotonic()
        if state!=self.last or now-self.last_at>2:
            self.last,self.last_at=state,now
            link.write(self.socket,status=state[0][:2048],queue=state[1],**self.capture_sample())

    def stop(self):
        self.finish('任务已停止')

    def finish(self,message):
        if self.ending:return
        self.ending=True
        self.timer.stop()
        p=self.p
        managed_session.cancel_exit(p)
        if getattr(p,'_child_game',None):
            import child_game
            job=p._child_game
            child_game.cancel(p)
            if job.thread:job.thread.join(2)
        if p.suite.running:p.suite.interrupt('子会话任务已暂停')
        if p.entering or p.brewing or p.running:p.power()
        p.close()
        if link.write(self.socket,done=message,result=p.suite.command_result,close=p.daily.close_assistant,
                      **self.capture_sample(final=True)):
            if self.socket.bytesToWrite():self.socket.waitForBytesWritten(1000)
            self.socket.disconnectFromServer()
        from PySide6.QtCore import QCoreApplication
        QCoreApplication.quit()


def run(app,Panel,runtime,run_id):
    from ok.child_session import win_api as api
    name=link.pipe_name(run_id)
    if not api.in_child_session()[0] or api.session_state(api.current_session_id())!='Active':return 2
    lock=link.executor_lock(runtime)
    if not lock.tryLock(0):return 2
    try:
        sock=QLocalSocket()
        sock.connectToServer(name)
        if not sock.waitForConnected(3000):return 2
        host=link.peer_pid(sock,server=True)
        owner=QLockFile(str(runtime/'app.lock')).getLockInfo()
        if not owner or owner[0]!=host or api.process_session_id(host)==api.current_session_id():return 2
        app.setQuitOnLastWindowClosed(False)
        panel=Panel(executor=True)
        import game_start
        game_start.install(panel)
        executor=Executor(panel,sock,api)
        def error(kind,exc,tb):
            logging.error('独立桌面执行端异常',exc_info=(kind,exc,tb))
            executor.finish('执行端异常 · '+str(exc))
        sys.excepthook=error
        QTimer.singleShot(0,executor.read)
        return app.exec()
    finally:lock.unlock()
