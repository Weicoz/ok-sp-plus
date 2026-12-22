"""Close only the Silver Palace processes identified before the daily WM_CLOSE."""
from pathlib import Path

import psutil
import win32ts

from entry import GAME, LAUNCHER, GLOBAL_LAUNCHER, launcher_channel, launcher_entry, official, owner
from screen import w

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
