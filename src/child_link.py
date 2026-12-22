"""One local user-only pipe per dispatch. Never accept generic commands or keystrokes."""
import ctypes
import json
import re
from pathlib import Path

from PySide6.QtCore import QLockFile
from PySide6.QtNetwork import QLocalSocket

TASKS=('trigger','daily','coffee','vine','advice','hotel','queue','resume','command')
LIMIT=65536


def pipe_name(run):
    if not re.fullmatch('[0-9a-f]{32}',run):raise ValueError('无效的任务标识')
    return 'OK-SP-local-'+run


def peer_pid(socket,*,server):
    kernel=ctypes.windll.kernel32
    get=kernel.GetNamedPipeServerProcessId if server else kernel.GetNamedPipeClientProcessId
    pid=ctypes.c_ulong()
    if not get(ctypes.c_void_p(socket.socketDescriptor()),ctypes.byref(pid)):
        raise RuntimeError('无法确认本机通信进程')
    return pid.value


def executor_lock(runtime):
    return QLockFile(str(Path(runtime)/'child-executor.lock'))


def write(socket,**packet):
    data=json.dumps(packet,ensure_ascii=False,separators=(',',':')).encode()+b'\n'
    if len(data)>LIMIT or socket.state()!=QLocalSocket.ConnectedState:return False
    if socket.write(data)!=len(data):return False
    socket.flush()
    return True


def packets(socket):
    while socket.canReadLine():
        raw=bytes(socket.readLine(LIMIT+1))
        if not raw.endswith(b'\n') or len(raw)>LIMIT:raise ValueError('消息过长')
        packet=json.loads(raw)
        if type(packet)!=dict:raise ValueError('消息格式无效')
        yield packet
    if socket.bytesAvailable()>LIMIT:raise ValueError('消息过长')


def snapshot(panel,task):
    # Claim switches are intentionally not persisted across application launches.
    if task not in TASKS:raise ValueError('不支持的子会话任务')
    result=dict(task=task,temporary=panel.suite.plans.temporary(),
                daily_exit=task=='daily' and panel.daily_exit.isChecked())
    if task=='command':
        import sys
        result['args']=sys.argv[1:]
    return result


def apply_request(p,data):
    key=data['task']
    if key not in TASKS or type(data['daily_exit'])!=bool:raise ValueError('任务设置无效')
    if not data['temporary']:raise ValueError('本次任务设置不完整')
    p.suite.plans.restore_temporary(data['temporary'])
    p.daily_exit.setChecked(key=='daily' and data['daily_exit'])
    if key=='command':
        from task_plan import command
        args=command(data['args'])
        if not args or args.check_config:raise ValueError('无效的管家任务')
        p.managed_task=args.exit
        return lambda:p.suite.command(args)
    return {'trigger':p.toggle,'daily':p.start_daily,'coffee':p.toggle_coffee,
            'vine':p.start_vine,'advice':lambda:p.start_vine(True),'hotel':p.toggle_hotel,
            'queue':p.suite.start,'resume':p.suite.resume}[key]
