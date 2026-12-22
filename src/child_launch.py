"""Start this installation's executor in the signed-in local Windows child session."""
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

import psutil
from project_paths import ROOT

INTERACTIVE_TOKEN=3
CREATE_ONLY=2
USE_SESSION_ID=4


def _check(api,child_id,user):
    import win32ts
    if (api.in_child_session()[0] or api.current_session_id()==child_id
            or api.child_session_id()!=child_id or api.session_state(child_id)!='Active'):
        raise RuntimeError('独立桌面未登录或连接已变化，请重新连接后再试。')
    name=win32ts.WTSQuerySessionInformation(None,child_id,win32ts.WTSUserName)
    domain=win32ts.WTSQuerySessionInformation(None,child_id,win32ts.WTSDomainName)
    if not name or not domain or (domain+'\\'+name).casefold()!=user.casefold():
        raise RuntimeError('请用主桌面相同的 Windows 账号登录独立桌面。')


def _executor_pid(api,child_id,exe,args):
    # IRunningTask.EnginePID can be the scheduler engine, not the executor.
    for proc in psutil.process_iter(['name']):
        if (proc.info['name'] or '').casefold()!=exe.name.casefold():continue
        try:
            if (api.process_session_id(proc.pid)==child_id and Path(proc.exe())==exe
                    and proc.cmdline()[1:]==args and proc.is_running()):
                return proc.pid
        except (psutil.Error,OSError):
            continue


def _dispatch(service,api,child_id,user,run_id):
    _check(api,child_id,user)
    exe=Path(sys.executable).with_name('pythonw.exe')
    if not exe.is_file():exe=Path(sys.executable)
    script=ROOT/'app.py'
    if not exe.is_file() or not script.is_file():
        raise RuntimeError('找不到当前安装的 Python 或 app.py，请检查安装目录。')
    args=[str(script),'--child-executor',run_id]
    service.Connect()
    folder=service.GetFolder('\\')
    task=service.NewTask(0)
    task.RegistrationInfo.Description='OK-SP · 本次独立桌面执行端'
    task.Principal.UserId=user
    task.Principal.LogonType=INTERACTIVE_TOKEN
    task.Principal.RunLevel=1 if api.is_elevated() else 0
    task.Settings.StartWhenAvailable=False
    task.Settings.ExecutionTimeLimit='PT0S'
    task.Settings.DisallowStartIfOnBatteries=False
    task.Settings.StopIfGoingOnBatteries=False
    action=task.Actions.Create(0)
    action.Path=str(exe)
    action.Arguments=subprocess.list2cmdline(args)
    action.WorkingDirectory=str(ROOT)
    # Demand start only. No triggers, password, SYSTEM account or persisted job.
    name='OK-SP-Child-'+uuid.uuid4().hex
    registered=folder.RegisterTaskDefinition(name,task,CREATE_ONLY,user,None,INTERACTIVE_TOKEN)
    try:
        _check(api,child_id,user)
        registered.RunEx(None,USE_SESSION_ID,child_id,user)
        # RunEx is asynchronous. Wait for process creation before unregistering.
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            pid=_executor_pid(api,child_id,exe,args)
            if pid:
                _check(api,child_id,user)
                return pid
            time.sleep(.1)
        raise RuntimeError('未检测到独立桌面执行端，请检查 Windows 任务计划程序及助手日志。')
    finally:
        try:folder.DeleteTask(name,0)
        except Exception as exc:
            raise RuntimeError('未能移除临时 Windows 任务，请在任务计划程序检查 '+name) from exc


def launch(child_id:int,run_id:str)->int:
    """Call on a worker thread. The host must still verify the executor handshake."""
    if (type(child_id) is not int or not 0<child_id<=0x7fffffff
            or not isinstance(run_id,str) or not re.fullmatch('[0-9a-f]{32}',run_id)):
        raise RuntimeError('无效的独立桌面编号或任务标识。')
    import pythoncom
    import win32api
    from win32com.client import Dispatch
    from ok.child_session import win_api
    pythoncom.CoInitialize()
    try:
        return _dispatch(Dispatch('Schedule.Service'),win_api,child_id,win32api.GetUserNameEx(2),run_id)
    except RuntimeError:raise
    except Exception as exc:
        info=getattr(exc,'excepinfo',None)
        code=(info and info[-1]) or getattr(exc,'hresult',None) or getattr(exc,'winerror',0)
        if code in (5,-2147024891):
            raise RuntimeError('Windows 拒绝启动独立桌面执行端，请以管理员身份重新打开主助手，'
                               '或改用手动独立桌面。') from exc
        raise RuntimeError('独立桌面执行端启动失败，请检查登录状态和 Windows 任务计划程序。'+str(exc)) from exc
    finally:pythoncom.CoUninitialize()
