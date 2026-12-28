"""Exit only the verified Silver Palace client and its matching launchers."""
from pathlib import Path
import threading

import psutil
import win32ts

from entry import GAME, LAUNCHER, GLOBAL_LAUNCHER, launcher_channel, launcher_entry, official, owner
from screen import w, game_identity, is_game, read_only

# Task Manager shows the UE bootstrap's FileDescription, not its file name.
BOOT='silverpalaceclient.exe'
MONITOR='silverpalacemonitorcn.exe'
HELPERS={BOOT,'launcher.exe',LAUNCHER,GLOBAL_LAUNCHER,MONITOR}


def _session(proc):
    return win32ts.ProcessIdToSessionId(proc.pid)


def _clients(names,session):
    for proc in psutil.process_iter(['name']):
        if (proc.info['name'] or '').lower() not in names:continue
        try:
            if proc.is_running() and _session(proc)==session:yield proc
        except psutil.NoSuchProcess:
            continue


def _launcher_root(game_root,path):
    # Prefer the installation containing this client over a stale preference.
    if game_root:
        stub=game_root.parent/'Launcher.exe'
        if official(stub):return stub.parent
    if path and official(path):return Path(launcher_entry(path)).resolve().parent
    return None


def snapshot(pid,path):
    game=psutil.Process(pid)
    exe=Path(game.exe()).resolve()
    if exe.name.lower()!=GAME:raise ValueError('游戏进程已变化')
    session=_session(game)
    root=exe.parents[3] if exe.parent.match('SilverPalace/Binaries/Win64') else None
    launcher=_launcher_root(root,path)
    # A manually selected version may share a folder with another channel.
    stub=launcher/'Launcher.exe' if launcher else None
    if not official(stub):stub=None
    channel=launcher_channel(stub or path) if launcher and (stub or path) else None
    allowed={channel,MONITOR} if channel==LAUNCHER else {channel}
    helpers=[]
    for proc in _clients(HELPERS,session):
        try:
            binary=Path(proc.exe()).resolve()
        except psutil.NoSuchProcess:
            continue
        name=binary.name.lower()
        if name==BOOT and binary.parent==root:
            helpers.append(proc)
        elif launcher and (
                binary==stub or
                (name in allowed and
                 (binary.parent==launcher or binary.parent.parent==launcher))):
            helpers.append(proc)
    return game,session,helpers


def _windows(processes):
    by_pid={proc.pid:proc for proc in processes}
    handles=[]
    w.EnumWindows(lambda h,_:handles.append(h),None)
    for h in handles:
        try:
            if w.IsWindowVisible(h):
                proc=by_pid.get(owner(h)[1])
                if proc and proc.is_running():yield h
        except w.error:
            continue  # window disappeared during enumeration


def _wait(processes,ticks,cancel):
    for _ in range(ticks):
        if not any(p.is_running() for p in processes):break
        if cancel(.1):return True
    return cancel(0)


def cleanup(snapshot,cancel):
    """Called only once the original game window has disappeared."""
    game,session,helpers=snapshot
    if _wait([game],60,cancel):return '已取消后续清理'
    if game.is_running():
        if any(_windows([game])):return '游戏仍有窗口，未强制关闭'
        game.terminate()  # psutil checks PID reuse before termination
        if _wait([game],10,cancel):return '已取消后续清理'
        if game.is_running():return '游戏仍在退出，已保留启动器'
    if not helpers:return ''
    if any(_clients({GAME},session)):return '还有其他游戏实例，已保留共享进程'
    for h in _windows(helpers):
        w.PostMessage(h,0x0010,0,0)
    if _wait(helpers,20,cancel):return '已取消后续清理'
    if any(_clients({GAME},session)):return '游戏已重启，已保留共享进程'
    # Closing the launcher window can leave both tray and monitor alive.
    failed=[]
    for proc in helpers:
        try:
            if proc.is_running():proc.terminate()
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            failed.append(proc.info['name'])
    if failed:return '权限不足，未关闭 '+ '、'.join(failed)
    if _wait(helpers,10,cancel):return '已取消后续清理'
    if any(p.is_running() for p in helpers):return '部分关联进程仍在运行'
    return ''


def close_client(h,identity,expected,path,cancel,progress):
    """Return an empty string only after the client and its helpers have exited."""
    def same_window():
        return (is_game(h) and owner(h)==identity and not read_only(h)
                and (not expected or game_identity(h)==expected))
    try:
        for _ in range(30):
            if cancel(.1):return '已取消退出'
        if not same_window():return '游戏窗口变化或权限不足，未退出'
        targets=snapshot(identity[1],path)
        if not targets[0].is_running() or not same_window():return '游戏窗口变化，未退出'
        if cancel(0):return '已取消退出'
        w.PostMessage(h,0x0010,0,0)  # WM_CLOSE, never take focus
        for _ in range(120):
            if cancel(.1):return '已取消后续清理'
            if not w.IsWindow(h) or owner(h)!=identity:
                progress('游戏窗口已关闭 · 正在清理游戏与官方启动器进程')
                return cleanup(targets,cancel)
    except Exception as exc:
        # The task already finished. A shutdown error cannot authorize replay.
        return '退出未完成（'+type(exc).__name__+'）'
    return '需要手动确认退出游戏'


class ManagedExit(threading.Thread):
    """Keep the Qt loop and child-session heartbeats alive during shutdown."""
    def __init__(self,identity,launcher):
        super().__init__(name='SP-managed-exit',daemon=True)
        self.identity=identity
        self.launcher=launcher
        self.stop=threading.Event()
        self.result='退出未完成'

    def run(self):
        from actions import down
        def cancel(delay):
            return self.stop.wait(delay) or down(0x77)
        self.result=close_client(self.identity[0],self.identity[:2],self.identity,
                                 self.launcher,cancel,lambda _:None)
