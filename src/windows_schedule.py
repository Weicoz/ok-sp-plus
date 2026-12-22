"""Explicit, per-user Task Scheduler integration. No credentials or elevation."""
from datetime import datetime
from pathlib import Path
from project_paths import ROOT
import os
import subprocess
import sys
import zlib

WAKE='--schedule-wake='


def token(mode,anchor,weekdays=()):
    base={'每天':'D','每周':'W','仅一次':'O'}.get(mode,'off')+anchor.strftime('%Y%m%d%H%M')
    if mode=='每周' and weekdays and tuple(weekdays)!=(anchor.weekday(),):
        return base+'-'+''.join(map(str,weekdays))
    return base


def definition(service,user,root,python,mode,anchor,weekdays=()):
    if mode not in ('每天','每周','仅一次'):raise ValueError('请先设置并保存每天、每周或仅一次的计划')
    if mode=='仅一次' and anchor<=datetime.now():raise ValueError('一次性计划需要选择未来时间')
    task=service.NewTask(0)
    task.RegistrationInfo.Description='OK-SP 定时启动 · '+str(root)
    task.Principal.UserId=user
    task.Principal.LogonType=3  # TASK_LOGON_INTERACTIVE_TOKEN
    task.Principal.RunLevel=0
    task.Settings.StartWhenAvailable=False
    task.Settings.MultipleInstances=2
    task.Settings.ExecutionTimeLimit='PT0S'
    task.Settings.DisallowStartIfOnBatteries=False
    task.Settings.StopIfGoingOnBatteries=False
    trigger=task.Triggers.Create({'每天':2,'每周':3,'仅一次':1}[mode])
    trigger.StartBoundary=anchor.isoformat(timespec='seconds')
    if mode=='每周':
        trigger.WeeksInterval=1
        trigger.DaysOfWeek=sum(1<<((d+1)%7) for d in (weekdays or (anchor.weekday(),)))
    if mode=='每天':trigger.DaysInterval=1
    trigger.Enabled=True
    action=task.Actions.Create(0)
    action.Path=str(python)
    action.WorkingDirectory=str(root)
    action.Arguments=subprocess.list2cmdline([str(root/'app.py'),WAKE+token(mode,anchor,weekdays)])
    return task


def manage(mode,anchor,remove=False,weekdays=()):
    import win32api
    from win32com.client import Dispatch
    root=ROOT
    exe=Path(sys.executable).with_name('pythonw.exe')
    if not exe.is_file() or not (root/'app.py').is_file():raise ValueError('找不到当前安装的 pythonw.exe 或 app.py')
    user=win32api.GetUserNameEx(2)
    name='OK-SP-'+format(zlib.crc32((user+'|'+os.path.normcase(str(root))).encode()),'08x')
    service=Dispatch('Schedule.Service')
    service.Connect()
    folder=service.GetFolder('\\')
    old=next((obj for obj in folder.GetTasks(1) if obj.Name.lower()==name.lower()),None)
    if old and old.Definition.RegistrationInfo.Description!='OK-SP 定时启动 · '+str(root):
        raise ValueError('该名称已被其他计划占用，未修改')
    if remove:
        if old:folder.DeleteTask(name,0)
        return '已取消 Windows 定时启动，助手内的计划仍保留'
    task=definition(service,user,root,exe,mode,anchor,weekdays)
    folder.RegisterTaskDefinition(name,task,4 if old else 2,user,'',3)
    return f'已注册 {name} · {mode} · {anchor:%Y-%m-%d %H:%M}'
