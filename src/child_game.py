"""Prepare the game inside the child only. The requested task owns all rewards."""
from types import SimpleNamespace

import psutil
import pywintypes
import win32ts
from PySide6.QtCore import Slot
from ok.child_session import win_api

import entry
import screen


def _other_desktop(session):
    # The official launcher can redirect a second launch to its running instance.
    # Do not try to move that window, send it input or terminate its process.
    # ProcessIdToSessionId may deny access to the elevated official launcher.
    # WTS exposes the session in its process list without opening the process.
    try:processes=win32ts.WTSEnumerateProcesses(win32ts.WTS_CURRENT_SERVER_HANDLE)
    except pywintypes.error:return '无法检查其他桌面的游戏进程，未启动游戏'
    for sid,pid,image,_ in processes:
        name=(image or '').lower()
        if name not in (entry.GAME,*entry.LAUNCHER_NAMES):continue
        if sid==session:
            if name==entry.GAME and pid not in screen.game_pids():return entry.PERMISSION
            continue
        if name==entry.STUB:
            try:
                if not entry.official(psutil.Process(pid).exe()):continue
            except (psutil.Error,OSError):
                continue  # An inaccessible generic Launcher.exe may be unrelated.
        target='游戏' if name==entry.GAME else '官方启动器'
        return f'主桌面或其他会话仍在运行白银之城{target}，请先退出那边的游戏和启动器再试'
    return ''


class _GameEntry(entry.Entry):
    def __init__(self,panel,ready,failed):
        super().__init__()
        self.panel=panel
        self.ready=ready
        self.failed=failed
        self.server_profile=panel.server_profile
        self.plan=SimpleNamespace(launch=True,background=panel.buttons['background'].isChecked(),
                                  cursor_sync=panel.cursor_sync,mouse_guard=panel.mouse_guard,
                                  monthly_prompt=False)
        self.cold=False
        self.reward_wait=False
        self.progress.connect(self.report)
        self.finished.connect(self.complete)

    def loop(self,path,folder):
        # Entry.start runs this on its COM worker. Keep process enumeration, PE
        # inspection, launcher discovery and login OCR off the Qt event loop.
        if self.stop.is_set():return entry.STOP
        session=win_api.current_session_id()
        if not session or not win_api.in_child_session()[0] or win_api.session_state(session)!='Active':
            return '独立桌面未登录或连接已断开，请重新连接'
        h=screen.locate()
        if not h:
            if screen.binding() is not None:return '绑定窗口不可用，请在独立桌面重新绑定'
            if entry.multiple_game_windows():return '独立桌面有多个游戏窗口，请只保留一个'
            if not screen.game_pids():
                problem=_other_desktop(session)
                if problem:return problem
        # Never navigate away from an in-progress table, shop, room or battle.
        # A retry during cold launch must still finish the login state machine.
        if not h or self.cold:
            self.cold=True
            if self.stop.is_set():return entry.STOP
            result=super().loop(path,None)
            if result!=entry.READY:return result
            h=screen.locate()
        identity=screen.game_identity(h) if h else None
        if identity and screen.read_only(h):return entry.PERMISSION
        if not identity or win_api.process_session_id(identity[1])!=session:
            return '独立桌面的游戏窗口已变化，请重新启动任务'
        channel=entry.game_channel(identity[1])
        if channel and (channel==entry.GLOBAL_LAUNCHER)!=self.server_profile.international:
            return '运行中的客户端与区服配置不符，请核对「设置 → 游戏启动器 → 区服设置」'
        if win_api.session_state(session)!='Active':return '独立桌面连接已断开'
        return entry.READY

    def detect(self,img,launcher,reader):
        cue=super().detect(img,launcher,reader)
        # Reuse Entry's manual-login wait, including cancellation and timeout
        # reset. Do not hand a click coordinate to its reward handlers.
        waiting=cue.kind in (*entry.CARDS,'reward')
        if waiting!=self.reward_wait:
            self.reward_wait=waiting
            if waiting:self.progress.emit('请在独立桌面手动处理月卡或奖励提示，随后自动继续')
            elif cue.kind in entry.LOGIN_HINTS:self.progress.emit(entry.LOGIN_HINTS[cue.kind])
        return entry.Cue('auth') if waiting else cue

    @Slot(str)
    def report(self,text):
        if self.panel._child_game is not self or self.stop.is_set():return
        if self.reward_wait and (text==entry.AUTH or text.startswith('国际服 · 请手动完成登录')):return
        message='独立桌面 · '+text
        self.panel.status.setText(message)
        self.panel.note(message)

    @Slot(str)
    def complete(self,result):
        if self.panel._child_game is not self:return
        self.panel._child_game=None
        if self.stop.is_set():return
        if result==entry.READY:self.ready()
        else:self.failed(result)


def ensure_game(panel,ready,failed):
    """Non-blocking. Both callbacks and progress run on the panel thread."""
    if getattr(panel,'_child_game',None) is not None:
        failed('正在独立桌面检查游戏，请勿重复启动')
        return
    panel._child_game=_GameEntry(panel,ready,failed)
    try:panel._child_game.start(panel.launcher_path,None)
    except Exception:
        cancel(panel)
        raise


def cancel(panel):
    job=getattr(panel,'_child_game',None)
    if job is not None:
        panel._child_game=None
        job.stop.set()
