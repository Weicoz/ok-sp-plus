"""Runtime-only handling of OK-Manager dispatches and child sessions."""
from pathlib import Path
import psutil

_SAVED_CHILD_MODE='saved_child_mode'
_MISSING=object()

_RUNNERS=frozenset('scriptmanager.'+app+suffix+'.exe'
                   for app in ('app','agent') for suffix in ('','.compat'))
_EXIT_TASKS={'daily':'每日任务','hotel':'希尔伯特旅馆'}


def auto_close_task(request):
    """Distinguish a real manager dispatch from a script using the same flags."""
    if (not request or not request.exit or request.check_config or request.close_game
            or request.task not in _EXIT_TASKS):return ''
    try:
        parent=psutil.Process().parent()
        # Direct Python launch is usual. Some installations keep the native
        # OK-SP wrapper alive as the parent until it can forward our exit code.
        if parent and parent.name().lower()=='ok-sp.exe':parent=parent.parent()
        if not parent or parent.name().lower() not in _RUNNERS:return ''
        exe=Path(parent.exe())
        if (exe.name.lower() in _RUNNERS and exe.with_name('ScriptManager.Core.dll').is_file()
                and parent.is_running()):return request.task
    except (OSError,psutil.Error,ValueError):
        pass
    return ''


def closing(panel,log):
    """Poll after the successful journal commit, on the desktop owning the game."""
    task=getattr(panel,'manager_close_task','')
    if task not in _EXIT_TASKS or panel.child_mode:return False
    q=panel.suite
    if (q.running or q.command_result!='' or q.j.active or q.j.pending or q.j.blocked
            or q.j.accounts.pending or not q.cli or q.cli.task!=task):return False
    job=getattr(panel,'_manager_exit',None)
    if job is None:
        from game_exit import ManagedExit
        expected=q.run_identity
        path=None
        if task=='daily':
            completed=getattr(panel.daily,'completed_identity',None)
            if completed and expected and completed!=expected:
                log('管家 · 游戏进程已变化，未发送退出')
                return False
            expected=completed or expected
            path=getattr(panel.daily,'game_launcher_path',None)
        if not expected:
            log('管家 · 未记录本轮游戏窗口，未发送退出')
            return False
        log('管家 · '+_EXIT_TASKS[task]+'已完成，3 秒后退出游戏并清理官方启动器，F8 取消')
        job=panel._manager_exit=ManagedExit(expected,path)
        job.start()
        return True
    if job.is_alive():return True
    panel.daily.close_assistant=not job.result
    log('管家 · '+(job.result or '已确认游戏客户端和对应的启动器进程退出'))
    return False


def cancel_exit(panel):
    job=getattr(panel,'_manager_exit',None)
    if job is None:return False
    job.stop.set()
    return True


def active_child_session(api=None):
    """True only when this process is certainly in an active Windows child session."""
    if api is None:
        try:
            from child_desktop import windows
            api=windows()
        except Exception:
            return False
    try:
        detected=api.in_child_session()
    except Exception:
        return False
    if isinstance(detected,(tuple,list)):
        if not detected:return False
        flag=detected[0]
    elif isinstance(detected,bool):
        flag=detected
    else:
        return False
    if flag is not True:return False
    try:
        session=api.current_session_id()
        if type(session) is not int or session<=0:return False
        return api.session_state(session)=='Active'
    except Exception:
        return False


def persisted_child_mode(panel):
    """Child mode Panel.save_config must persist, preserving the saved value."""
    saved=getattr(panel,_SAVED_CHILD_MODE,_MISSING)
    if saved is not _MISSING:return bool(saved)
    return bool(getattr(panel,'child_mode',False))


def run_managed(panel, request, *, api=None):
    """Call for an explicit manager CLI after loading the panel settings.

    Returns True only when runtime child_mode becomes False while the original
    True stays in panel.saved_child_mode for Panel.save_config. Uncertain
    sessions, the main desktop, ordinary RDP and --check-config are untouched.
    """
    if (request is None or getattr(request,'check_config',False)
            or not getattr(request,'task',None)):return False
    if getattr(panel,'child_mode',None) is not True:return False
    if not active_child_session(api):return False
    panel.saved_child_mode=True
    panel.child_mode=False
    return True


def restore(panel):
    """Undo the runtime switch for a manager process that stays open."""
    if getattr(panel,'child_mode',None) is not False:return False
    saved=getattr(panel,_SAVED_CHILD_MODE,_MISSING)
    if saved is _MISSING:return False
    panel.child_mode=bool(saved)
    try:delattr(panel,_SAVED_CHILD_MODE)
    except AttributeError:pass
    return True
