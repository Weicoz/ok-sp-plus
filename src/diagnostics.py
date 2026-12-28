"""Privacy-conscious diagnostic archive: full logs, state, health and redacted config.

Screenshots are intentionally not included by default. Callers pass only the
state/log text they want in the archive; local paths and credential-like
config keys are removed before writing.
"""
import importlib.metadata
import json
import os
import platform
import re
import sys
import time
import zipfile
from collections import deque
from pathlib import Path
from threading import Lock,active_count,current_thread
from time import monotonic
from weakref import WeakSet

from replay import summarize as summarize_replay,summarize_ui,to_jsonl as replay_jsonl
from focus_review import focus_summary

try:
    from update_ui import VERSION
except Exception:
    VERSION='开发版'

LOG_LIMIT=2_000_000
EVENT_LIMIT=200_000
SENSITIVE_KEY=re.compile(r'(^|_)(path|token|secret|password|passwd|account|uid|user|username|'
                         r'hwnd|pid|window_title|email|cdkey|cd_key|key)($|_)',re.I)
PROFILE_PATH=re.compile(r'(?i)[a-z]:[\\/]users[\\/][^\\/\r\n"<>|]+(?=[\\/])')
PRIVATE_VALUE=re.compile(r'(?i)(?:\b(?:uid|hwnd|pid|account|password|passwd|token|secret|cd[-_]?key)\b|账号|帐号)'
                         r'\s*[:=：#]\s*(?:"[^"\r\n]*"|[^\s，,;；]+)')
UID_TEXT=re.compile(r'(?<![0-9])\d{9,12}(?![0-9])')
EMAIL=re.compile(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}')
PATH_VALUE=re.compile(r'(?i)(?:\\\\\?\\[^\s"\'<>|]+|[a-z]:[\\/][^\s"\'<>|]+|\\\\[^\s"\'<>|]+)')


def process_resources():
    """Read our own cheap counters only. Do not scan processes or memory maps."""
    # psutil.num_threads() can walk the system thread table on Windows.
    values={'python_threads':active_count()}
    try:
        import psutil
        process=psutil.Process()
    except Exception:return values
    try:
        memory=process.memory_info()
        for name,key in (('rss','rss_mib'),('private','commit_mib')):
            size=getattr(memory,name,None)
            if type(size) is int:values[key]=round(size/(1024*1024),2)
    except Exception:pass
    for name in ('handles','fds'):
        try:
            count=getattr(process,'num_'+name)()
            if type(count) is int:values[name]=count
        except Exception:pass
    return values


class MemoryHistory:
    """Only numerical process observations and fixed labels. No frame references."""
    def __init__(self):
        self.lock=Lock()
        self.rows=deque(maxlen=384)
        self.serial=0
        self.active=WeakSet()
        self.pending=None

    def add(self,span,stage,now,**data):
        with self.lock:
            if stage=='start':
                self.serial+=1
                span.number=self.serial
                self.active.add(span)
                self.pending=None
            if stage=='stop':self.active.discard(span)
            label=dict(session=span.number,source=span.source,task=span.task,frames=span.frames)
            self.rows.append(dict(label,stage=stage,at=time.strftime('%H:%M:%S'),
                                  elapsed_s=round(now-span.start,2),**data,**process_resources()))
            if stage=='stop' and not self.active:
                self.pending=(now,span.start,label,5)

    def idle(self):
        # Run only on the existing idle loop or at export. A new session
        # invalidates the delayed measurement before it can be misattributed.
        if self.pending is None:return
        now=monotonic()
        with self.lock:
            if not self.pending:return
            stop,start,label,delay=self.pending
            if now-stop<delay:return
            self.rows.append(dict(label,stage='after_stop',at=time.strftime('%H:%M:%S'),
                                  elapsed_s=round(now-start,2),idle_s=round(now-stop,2),
                                  **process_resources()))
            self.pending=(stop,start,label,30) if now-stop<30 else None

    def snapshot(self):
        self.idle()
        with self.lock:
            return dict(limit=self.rows.maxlen,active=len(self.active),
                        samples=[row.copy() for row in self.rows])


memory_samples=MemoryHistory()


class MemorySpan:
    """One worker run or one capture backend lifetime, with no sampling thread."""
    def __init__(self,source):
        self.source='worker' if source=='worker' else 'capture'
        self.number=0

    def begin(self,*,cfg=None,sticky=False,backend='',probe=False):
        self.close()
        if self.source=='worker':
            cfg=cfg or {}
            self.task='probe' if probe else next(
                (k for k in ('hotel','quest','auto_combat','skip','talk') if cfg.get(k)),'worker')
        else:
            self.task={'SP-entry':'daily_entry','Coffee':'vine' if sticky else 'coffee',
                       'SilverPalace':'worker','PatrolFrames':'patrol'}.get(current_thread().name,'other')
        self.start=monotonic()
        self.frames=0
        self.next_at=self.start+10
        self.warm=False
        extra={'backend':backend} if type(backend) is str and backend in ('WGC','WGC HDR','窗口 RenderFull') else {}
        memory_samples.add(self,'start',self.start,**extra)

    def frame(self,*,thumb=None,clips=None):
        if not self.number:return
        self.frames+=1
        now=monotonic()
        if self.frames!=1 and now<self.next_at:return
        if self.frames==1:stage='first'
        else:
            stage='loop' if self.warm else 'warm'
            self.warm=True
            self.next_at=now+60
        extra={}
        if thumb is not None:extra['thumbnail_kib']=int(thumb.nbytes)//1024
        if clips is not None:
            extra.update(history_frames=len(clips.history),incident_frames=len(clips.frames))
        memory_samples.add(self,stage,now,**extra)

    def close(self):
        if not self.number:return
        memory_samples.add(self,'stop',monotonic())
        self.number=0


def redact_text(value):
    text=PROFILE_PATH.sub(r'C:/Users/redacted',str(value))
    text=PATH_VALUE.sub('<path>',text)
    text=PRIVATE_VALUE.sub('<redacted>',text)
    return UID_TEXT.sub('<id>',EMAIL.sub('<email>',text))


def redact(value,key=''):
    if key and SENSITIVE_KEY.search(str(key)):return '<redacted>'
    if isinstance(value,dict):
        return {str(k):redact(v,k) for k,v in value.items()}
    if isinstance(value,(list,tuple)):
        return [redact(v) for v in value]
    if isinstance(value,str):return redact_text(value)
    return value


def log_tail(path,limit=LOG_LIMIT):
    path=Path(path)
    if not path.is_file():return ''
    try:
        size=path.stat().st_size
        with open(path,'rb') as source:
            if size>limit:
                source.seek(size-limit)
                data=source.read()
                prefix=b'[... earlier log lines omitted ...]\n'
            else:
                data=source.read()
    except OSError:
        return ''
    return (prefix+data if size>limit else data).decode('utf8','replace')


def environment():
    packages={}
    for name in ('ok-script','PySide6','PySide6-Essentials','opencv-python','numpy',
                 'onnxocr-ppocrv5','pywin32','pyappify'):
        try:packages[name]=importlib.metadata.version(name)
        except Exception:packages[name]='unknown'
    return {'platform':platform.platform(),'machine':platform.machine(),
            'python':sys.version.split()[0],'packages':packages}


def _json(value):
    return json.dumps(redact(value),ensure_ascii=False,indent=2).encode('utf8')


def _combat_files(rows, status):
    segments=focus_summary(rows)
    counts={}
    for route,bg in [('foreground',False),('background',True),('unknown',None)]:
        counts[route]=sum(s['defense_sent'] for s in segments if s['background'] is bg)
    summary=dict(current=status,defense_sent=counts,segments=segments,
                 note='仅统计本次日志窗口内已发送的按键，含补按。提示消失不能证明化解或闪避成功。')
    events=[r for r in rows if r.get('kind') in
            ('defense_feedback','attack_feedback','attack_resumed','skill_feedback')]
    return {'input-health.json':_json(summary),'combat-feedback.json':_json(events)}


def _incident_files(incident):
    import cv2
    meta,frames=incident
    files={}
    index=[]
    for i,(stamp,wall,bg,image) in enumerate(frames):
        if image.shape[:2]!=(270,480):raise ValueError('战斗快照尺寸异常')
        ok,data=cv2.imencode('.jpg',image,[cv2.IMWRITE_JPEG_QUALITY,83])
        if not ok:raise ValueError('战斗快照编码失败')
        name=f'combat-replay/{i:03d}.jpg'
        files[name]=data.tobytes()
        index.append(dict(file=name,time=round(wall,3),background=bg,
                          offset_ms=round((stamp-meta['stamp'])*1000)))
    files['combat-replay/index.json']=_json(dict(event_seq=meta['seq'],time=meta['time'],
          reason=meta['reason'],frames=index))
    return files


def with_child_capture(panel,health):
    """A child owns its own capture backend; the host may have zero frames."""
    control=getattr(panel,'child_control',None)
    sample=getattr(control,'last_capture',None)
    if not isinstance(sample,dict) or not sample:return health
    return dict(health,child=dict(sample,active=bool(control.active)))


def build_diagnostics(destination,*,logs_dir,cfg,events=(),state=None,health=None,
                      replay=(),version=VERSION,combat_status=None,incident=None):
    """Write a ZIP atomically and return its path. Content is fixed-path only."""
    from ui_guard import UI_TRACE,ui_operations
    from resilience import pause_events
    memory=memory_samples.snapshot()
    destination=Path(destination)
    destination.parent.mkdir(parents=True,exist_ok=True)
    log=redact_text(log_tail(Path(logs_dir)/'assistant.log'))
    event_lines=[redact_text(e) for e in events]
    event_text=('\n'.join(event_lines)+'\n')[:EVENT_LIMIT]
    config=json.dumps(redact(cfg or {}),ensure_ascii=False,indent=2)
    state_safe=redact(state or {})
    health_safe=redact(health or {})
    replay_rows=list(replay or ())
    env=environment()
    files={
        'assistant.log':log.encode('utf8'),
        'ui-events.txt':event_text.encode('utf8'),
        'config-redacted.json':config.encode('utf8'),
        'capture-health.json':json.dumps(health_safe,ensure_ascii=False,indent=2).encode('utf8'),
        'environment.json':json.dumps(env,ensure_ascii=False,indent=2).encode('utf8'),
        'operation-events.jsonl':replay_jsonl(replay_rows).encode('utf8'),
        'README.txt':('OK-SP diagnostic archive\n'
                      'No screenshots are included. Paths and credential-like config keys are redacted.\n'
                      'assistant.log is the latest part of the runtime log (up to 2 MB).\n'
                      'operation-events.jsonl contains the recent state/input journal.\n'
                      'capture-health.json 顶层仅统计主桌面。child 为最近一轮独立桌面的采集统计，active 表示导出时是否仍在运行。\n'
                      'manifest.json 的 memory.samples 按 session 区分任务和采集后端，均为助手进程总量，不可相加。\n'
                      'start、first、warm、loop、stop 分别为启动、首帧、约 10 秒预热、每 60 秒和停止。\n'
                      '空闲时约 5 秒与 30 秒后采集 after_stop。若中途重启则取消，idle_s 为实际间隔。\n'
                      'rss_mib 为驻留集，commit_mib 为进程私有提交量，handles、fds、python_threads 为句柄、文件描述符和 Python 线程数。\n'
                      '不支持的指标省略。thumbnail_kib 仅为静帧检测缩略图，不含原生采集队列。\n'
                      'history_frames 和 incident_frames 为回放缓存张数，可能引用相同帧。预热后保持占用不等同于泄漏。\n'
                      '在 manifest.json 查看 ui_summary 和分任务的 ui_by_task，再按 ui_operations 的 op_id 关联决策、投递与反馈。\n'
                      'pause_events 中的 pause_id 关联短暂停顿与重新识别。delay_ms 为计划等待，elapsed_ms 为实际等待。\n'
                      'recheck 仅表示恢复读图，interrupted 表示等待中断。只有 paused 时，尚无后续记录。\n'
                      'background 表示操作时的窗口状态。elapsed_ms 自决策开始累计，observed_ms 为单次画面测量。\n'
                      'sent 只表示完成投递。no_response 表示画面没有可测响应，unconfirmed 表示证据不足。\n'
                      'evidence_seq 对应 operation-events.jsonl 的识别序号，rechecks 为等待同一回执时的只读重试次数。\n'
                      'trace_seq 对应 ui_trace 中的 seq，trace_step 保留转向无响应或绕门依据。短日志滚动后原条目可能已过期。\n'
                      'recover_unstuck 对应原地复位尝试。observation 中的 reset_wait 和 reset_interrupted 分别表示等待和重置中断。\n'
                      'room_verified 仅表示重新核实了原房间，不能证明复位成功。same_page 表示仍在原暂停页。\n'
                      'retry_of 指向上一次尝试，repeat_of 指静止后同向移动，capture_gap 表示等待期间采集曾中断。\n'
                      'frame_delta 表示下一帧两侧采样亮度变化比例，不能据此断定角色移动或进入了下一间。\n'
                      '巡游按路段合并，sent 代表已发出移动按键。landmark_verified 表示小地图位置吻合，camera_aligned 表示视角吻合。\n'
                      '跟随中的 approaching、marker_centered、counter_increased 分别表示距离缩短、标记更靠近中心、计数增加。\n'
                      '剧情的 same_page、dialog_visible 表示相同控件仍可见。page_changed 仅表示识别到另一种控件。\n'
                      '战斗的 reposts 合并普攻刷新或连续点按。prompt_cleared、player_change、icon_dim、resource_drop 只描述画面，不能证明防御成功或命中。\n'
                      '过门与菜单分别保留至多 300 条阶段记录。战斗 150 条，巡游和跟随各 90 条，剧情 60 条。\n'
                      '统计只覆盖已保留的操作，delivered 不含合并的重复按键。\n'
                      '未完成的操作可能只有前两条记录。旧日志和部分操作没有 op_id。\n').encode('utf8'),
    }
    if combat_status is not None:
        files.update(_combat_files(replay_rows,combat_status))
    pictures=bool(incident and incident[1] and (cfg or {}).get('combat_replay') is True)
    if pictures:
        files.update(_incident_files(incident))
        files['README.txt']=files['README.txt'].replace(b'No screenshots are included.',
            b'Includes cropped game screenshots. Review combat-replay before sharing.')
    operations=ui_operations()
    manifest={
        'schema':1,
        'generated_at':time.strftime('%Y-%m-%d %H:%M:%S'),
        'app':'OK-SP 标准版',
        'version':version,
        'state':state_safe,
        'capture':health_safe,
        'memory':memory,
        'replay':redact(summarize_replay(replay_rows)),
        'ui_trace':UI_TRACE.snapshot(),
        'ui_operations':operations,
        'ui_summary':summarize_ui(operations),
        'ui_by_task':{task:summarize_ui(r for r in operations if r['task']==task)
                      for task in sorted({r['task'] for r in operations})},
        'pause_events':pause_events(),
        'files':{name:len(data) for name,data in files.items()},
        'excluded':(['full screenshots','window titles'] if pictures else
                    ['screenshots','preview frames','window titles','account identifiers']),
        'privacy':{'paths_redacted':True,'config_keys_redacted':True,'combat_images':pictures},
    }
    files['manifest.json']=json.dumps(manifest,ensure_ascii=False,indent=2).encode('utf8')
    temporary=destination.with_name(destination.name+'.tmp')
    try:
        with zipfile.ZipFile(temporary,'w',zipfile.ZIP_DEFLATED) as archive:
            for name,data in files.items():archive.writestr(name,data)
        os.replace(temporary,destination)
    finally:
        try:
            if temporary.exists():temporary.unlink()
        except OSError:
            pass
    return destination
