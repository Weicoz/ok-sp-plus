"""Replay open-world movement with bounded, window-only landmark recovery."""
from pathlib import Path
import json
import os
import re
import tempfile
import threading
import time
import numpy as np

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QLineEdit

from qfluentwidgets import ComboBox, FluentIcon as Icon
from shiboken6 import isValid as _qt_is_valid
import i18n
from panel_kit import Button, RunIcon, caption, label, layout, scroll, surface

import win32api
import win32con as wc
from screen import Capture, StaleFrame, is_game, locate, w, win32process
from actions import down, send, VIRTUAL, extended_key
from mouse_guard import gesture as mouse_gesture
import patrol_position as position
from resilience import PauseBackoff
from ui_guard import UiOperation
from viewport import Viewport, task_frame
from daily_vision import navigation
from combat import active

KEYS=('W','A','S','D')
VK={'W':0x57,'A':0x41,'S':0x53,'D':0x44}
MOVE={'W':'walk','A':'left','S':'back','D':'right'}
MAX_STEP_MS=5000
MAX_TOTAL_MS=180000
MAX_STEPS=3000
MAX_FILE_BYTES=384*1024
FRAME_INTERVAL=.18
FRAME_MAX_AGE=1.0
STALE_LIMIT=1.6
TICK=.018
START_TIMEOUT=12.
NAME_RE=re.compile(r'^[0-9A-Za-z_\-\u4e00-\u9fff ]{1,32}$')
RESERVED={'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),
          *(f'LPT{i}' for i in range(1,10))}


def scenery_moved(before,after):
    # Ignore the HUD and character animations. Compare both flanks against
    # the last moving frame so slow motion can accumulate across samples.
    delta=np.abs(after.astype(np.int16)-before)
    return np.mean(np.max(delta,axis=2)>12)>.08


class _Stop(Exception):
    pass


class _Blocked(_Stop):
    """Rendering continues, but both scenery and minimap have stopped moving."""


class _FrameGap(_Stop):
    """A verified landmark playback lost its live visual feedback."""


def clean_name(name):
    text=str(name or '').strip()
    if not NAME_RE.fullmatch(text) or text.upper() in RESERVED:
        raise ValueError('路线名称只能包含中文、字母、数字、空格、- 和 _，最多 32 个字符')
    return text


def clean_steps(raw):
    if not isinstance(raw,(list,tuple)) or not raw or len(raw)>MAX_STEPS:
        raise ValueError('路线步骤为空或过多')
    steps=[]
    total=0
    for item in raw:
        if not isinstance(item,dict) or set(item)!={'keys','ms'}:
            raise ValueError('路线步骤格式不正确')
        keys,ms=item['keys'],item['ms']
        if type(ms) is not int or not 1<=ms<=MAX_STEP_MS:
            raise ValueError('路线单步时长必须在 1 至 5000 毫秒之间')
        if (not isinstance(keys,(list,tuple)) or len(keys)>len(KEYS)
                or any(not isinstance(k,str) or k not in KEYS for k in keys)
                or len(set(keys))!=len(keys)):
            raise ValueError('路线只允许 W、A、S、D 四个移动键')
        total+=ms
        if total>MAX_TOTAL_MS:
            raise ValueError('路线总时长不能超过 180 秒')
        steps.append({'keys':tuple(k for k in KEYS if k in keys),'ms':ms})
    if not steps[0]['keys'] or not steps[-1]['keys']:
        raise ValueError('只允许在两段移动之间停留')
    return steps


def clean_landmarks(items,total):
    if not isinstance(items,list) or not 1<=len(items)<=75:
        raise ValueError('路线定位点数量错误')
    last=-1
    for item in items:
        if not isinstance(item,dict) or set(item)-{'velocity'}!={'ms','signature'}:
            raise ValueError('路线定位点格式错误')
        ms=item['ms']
        if (type(ms) is not int or not last<ms<=total or
                (last==-1 and ms!=0) or (last>=0 and ms-last>4000)):
            raise ValueError('路线定位时间错误')
        position.decode(item['signature'])
        if 'velocity' in item:
            v=item['velocity']
            if (not isinstance(v,list) or len(v)!=3 or any(type(k) is not int for k in v)
                    or max(abs(v[0]),abs(v[1]))>8 or not 150<=v[2]<=min(650,ms-last)):
                raise ValueError('路线纠偏数据无效')
        last=ms
    if total-last>4000:raise ValueError('缺少路线末段定位点')
    return items


def route_document(name, steps,landmarks=None):
    name=clean_name(name)
    steps=clean_steps(steps)
    doc={'version':1,'name':name,'duration_ms':sum(s['ms'] for s in steps),
         'steps':[{'keys':list(s['keys']),'ms':s['ms']} for s in steps]}
    if landmarks is not None:
        doc.update(version=2,landmarks=clean_landmarks(landmarks,doc['duration_ms']))
    return doc


def write_route(folder, name, steps,landmarks=None):
    folder=Path(folder)
    data=route_document(name,steps,landmarks)
    folder.mkdir(parents=True,exist_ok=True)
    path=(folder/(data['name']+'.json')).resolve()
    if path.parent!=folder.resolve():
        raise ValueError('路线文件路径无效')
    text=json.dumps(data,ensure_ascii=False,separators=(',',':'))
    if len(text.encode('utf-8'))>MAX_FILE_BYTES:
        raise ValueError('路线数据过大')
    temporary=None
    try:
        with tempfile.NamedTemporaryFile('w',encoding='utf-8',dir=folder,
                                         prefix='.patrol-',suffix='.tmp',delete=False) as handle:
            temporary=Path(handle.name)
            handle.write(text)
        # Publish only a complete recording. Never overwrite an existing route,
        # including a case-only name collision on Windows.
        if os.name=='nt':os.rename(temporary,path)
        else:os.link(temporary,path)
    except FileExistsError as exc:
        raise ValueError('已有同名路线，请换一个名称') from exc
    finally:
        if temporary is not None and temporary.exists():
            try: temporary.unlink()
            except OSError: pass
    return path


def load_route(path, folder=None):
    path=Path(path)
    if folder is not None and path.resolve().parent!=Path(folder).resolve():
        raise ValueError('路线文件不在指定目录')
    if not path.is_file() or path.stat().st_size>MAX_FILE_BYTES:
        raise ValueError('路线文件不存在或过大')
    try:
        data=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,UnicodeError,ValueError) as exc:
        raise ValueError('路线文件无法读取') from exc
    result=validate_document(data)
    if result['name']!=path.stem:raise ValueError('路线名称不匹配')
    result.pop('version')
    return result


def validate_document(data):
    if not isinstance(data,dict) or type(data.get('version')) is not int or data['version'] not in (1,2):
        raise ValueError('路线版本不支持')
    fields={'version','name','duration_ms','steps'}
    if data['version']==2:fields.add('landmarks')
    if set(data)!=fields:
        raise ValueError('路线文件格式不正确')
    if not isinstance(data['name'],str) or clean_name(data['name'])!=data['name']:
        raise ValueError('路线名称错误')
    steps=clean_steps(data['steps'])
    duration=sum(s['ms'] for s in steps)
    if type(data['duration_ms']) is not int or data['duration_ms']!=duration:
        raise ValueError('路线总时长不一致')
    doc=dict(data,steps=steps)
    if doc['version']==2:clean_landmarks(doc['landmarks'],duration)
    if len(json.dumps(doc,ensure_ascii=False,separators=(',',':')).encode('utf8'))>MAX_FILE_BYTES:
        raise ValueError('路线数据过大')
    return doc


def export_route(folder,name):
    """Share only directions and duration. Local visual landmarks stay private."""
    route=load_route(Path(folder)/(clean_name(name)+'.json'),folder)
    return route_document(route['name'],route['steps'])


def import_route(folder,doc,*,save=False):
    data=validate_document(doc)
    name=data['name']
    path=Path(folder)/(name+'.json')
    if path.exists():
        current=load_route(path,folder)
        if current['steps']!=data['steps'] or (
                'landmarks' in data and current.get('landmarks')!=data['landmarks']):
            raise ValueError('已有不同的同名路线，请先修改路线名称')
    elif save:write_route(folder,name,data['steps'],data.get('landmarks'))
    return name


def list_routes(folder):
    folder=Path(folder)
    if not folder.is_dir():
        return []
    routes=[]
    try: entries=sorted(folder.iterdir(),key=lambda p:p.name)
    except OSError: return []
    for path in entries:
        if path.suffix.lower()!='.json' or not NAME_RE.fullmatch(path.stem):
            continue
        try: routes.append(load_route(path,folder))
        except (ValueError,OSError): continue
    return routes


def background_enabled(panel):
    buttons=getattr(panel,'buttons',None)
    if isinstance(buttons,dict):
        widget=buttons.get('background')
        if widget is not None and hasattr(widget,'isChecked'):
            try: return bool(widget.isChecked())
            except Exception: pass
    value=getattr(panel,'background',None)
    if isinstance(value,bool):
        return value
    cfg=getattr(getattr(panel,'worker',None),'cfg',None)
    if isinstance(cfg,dict) and isinstance(cfg.get('background'),bool):
        return cfg['background']
    return True


def panel_busy(panel):
    if getattr(getattr(panel,'suite',None),'running',False) or getattr(getattr(panel,'worker',None),'preparing',False):
        return 'running'
    for name in ('running','entering','brewing','hotel_active'):
        if bool(getattr(panel,name,False)):
            return name
    return ''


class _PlaybackTrace:
    """One operation per route section, short correction or camera turn."""
    def __init__(self,background):
        self.background=background
        self.op=None

    def begin(self,step,reason):
        self.finish('no_measurement')
        self.op=UiOperation('patrol',step,reason,self.background)
        if step=='start':self.op.dispatch('read_only')

    def gap(self):
        if self.op:self.op.gap='unavailable'

    def sent(self):
        if self.op:self.op.dispatch('sent')

    def finish(self,reason):
        if self.op:
            self.op.finish(reason)
            self.op=None


class _Job:
    def __init__(self,kind):
        self.kind=kind
        self.stop=threading.Event()
        self.abort=threading.Event()
        self.blocked=threading.Event()
        self.landmark_play=False
        self.trace=None
        self.frame_gap=threading.Event()
        self.pause_message=None
        self.lock=threading.Lock()
        self.reason=''
        self.ready=False
        self.h=0
        self.owner=0
        self.size=(0,0)
        self.healthy_until=0.
        self.armed=False
        self.arm_time=0.
        self.frame=(0.,None)
        self.origin=None
        self.landmarks=[]
        self.recent=[]

    def target(self,h,owner,size):
        with self.lock:
            self.h,self.owner,self.size=h,owner,size

    def info(self):
        with self.lock:
            return self.h,self.owner,self.size

    def mark_frame(self,now,sample=None):
        with self.lock:
            self.ready=True
            self.healthy_until=now+FRAME_MAX_AGE
            self.frame=(now,sample)
            if self.origin is not None and sample is not None:
                ms=round((now-self.origin)*1000)
                if ms-self.landmarks[-1]['ms']>=position.INTERVAL_MS:
                    self.landmarks.append(self._point(ms,sample))
                self.recent=[(t,s) for t,s in self.recent if ms-t<=650]+[(ms,sample)]

    def _point(self,ms,sample):
        point=dict(ms=ms,signature=position.encode(sample))
        # Fast movement can cross more than an entire map tile in 2.5 s.
        # Calibrate from a shorter, observed displacement just before arrival.
        for t,prior in self.recent:
            if not 150<=ms-t<=650 or t<self.landmarks[-1]['ms']:continue
            motion=position.offset(prior,sample)
            if motion and max(map(abs,motion))>=3:
                point['velocity']=[*motion,ms-t]
                break
        return point

    def latest(self):
        with self.lock:return self.frame

    def first_movement(self,now):
        with self.lock:
            sample=self.frame[1]
            if self.origin is None and sample is not None:
                self.origin=now
                self.landmarks=[dict(ms=0,signature=position.encode(sample))]

    def finish_landmarks(self,total):
        with self.lock:
            points=[p for p in self.landmarks if p['ms']<=total]
            if points and total-points[-1]['ms']>300:
                stamp,sample=self.frame
                if abs(round((stamp-self.origin)*1000)-total)<300:
                    points.append(self._point(total,sample))
            return points

    def fail(self,reason):
        with self.lock:
            if not self.reason:
                self.reason=str(reason or '安全检查未通过')
        self.abort.set()

    def failure(self):
        with self.lock:
            return self.reason

    def healthy(self,now):
        with self.lock:
            return not self.abort.is_set() and self.ready and now<=self.healthy_until

    def arm(self,now):
        with self.lock:
            self.armed=True
            self.arm_time=now

    def armed_since(self):
        with self.lock:
            return self.arm_time if self.armed else None


class Patrol(QObject):
    updated=Signal()
    noted=Signal(str)

    def __init__(self,panel,folder:Path):
        super().__init__()
        self.panel=panel
        self.folder=Path(folder)
        self._state=threading.RLock()
        self._input_lock=threading.RLock()
        self._active=False
        self._job=None
        self._thread=None
        self._recorded=[]
        self._landmarks=None
        self._routes={}
        self._input=None
        self._status_raw='等待操作'
        self.page=self._build()
        self.noted.connect(self._set_status)
        self.updated.connect(self._refresh)
        self._i18n_cb=self._retranslate
        i18n.on_change(self._i18n_cb)
        self._reload_routes()

    def _set_status(self,text):
        self._status_raw=text
        if _qt_is_valid(self.status):
            self.status.setText(i18n.translate_event(text))

    def _retranslate(self):
        if not _qt_is_valid(self.page):return
        self.status.setText(i18n.translate_event(self._status_raw))
        for idx in range(self.route_combo.count()):
            data=self.route_combo.itemData(idx)
            if not data:
                self.route_combo.setItemText(idx,i18n.t('暂无已保存路线'))
            elif data in self._routes:
                seconds=self._routes[data]['duration_ms']/1000
                self.route_combo.setItemText(idx,i18n.translate_event(f'{data}  ·  {seconds:.1f} 秒'))
        self._segments()

    @property
    def active(self):
        with self._state:
            return bool(self._active)

    def _build(self):
        area=scroll()
        body=layout(area.widget(),margins=(22,19,22,24),gap=14)
        body.setAlignment(Qt.AlignTop)
        body.addWidget(label('巡游路线',24,True))
        body.addWidget(caption(
            '在游戏前台的大世界录制。记录四个移动方向（默认 W、A、S、D）、时长和本地定位特征。'
            '分享时仅导出路线名称、移动方向和时长。'))
        guide=surface()
        box=layout(guide,margins=(18,15,18,15),gap=9)
        box.addWidget(label('使用说明',14,True))
        box.addWidget(caption(
            '1. 点击「开始录制」后切回游戏，用设定的移动键行走，停止后命名保存。\n'
            '2. 回放只对开始时的同一个游戏窗口。开启「后台运行」时只向该窗口投递按键消息；'
            '关闭时仅在游戏前台发送。\n'
            '3. 离开大世界、进入战斗、前台模式失焦或按 F8 时停止并松键。\n'
            '4. 新路线可从定位点继续。请回到原位置和视角。直行偏离时尝试短步纠偏，确认碰墙时尝试侧移。'
            '画面停滞或定位暂时丢失会先松键，再按 3 秒、5 秒、每 8 秒复核。位置或视角冲突时停止。\n'
            '5. 旧版和分享路线只按时长回放，无定位纠偏。巡游不点击、不交互。'))
        body.addWidget(guide)

        recording=surface()
        box=layout(recording,margins=(18,15,18,15),gap=10)
        box.addWidget(label('录制与保存',14,True))
        row=layout(None,horizontal=True,gap=10)
        box.addLayout(row)
        self.name_edit=QLineEdit()
        i18n.bind_attr(self.name_edit,'setPlaceholderText','路线名称（必填）')
        self.name_edit.setMaxLength(32)
        self.name_edit.setMinimumWidth(230)
        self.name_edit.returnPressed.connect(self.save_recorded)
        row.addWidget(self.name_edit)
        self.record_button=Button('go','开始录制',Icon.CAMERA,self.start_record,36)
        self.save_button=Button('secondary','保存路线',Icon.ACCEPT,self.save_recorded,36)
        self.stop_button=Button('stop','停止',RunIcon.STOP,self.stop,36)
        row.addWidget(self.record_button)
        row.addWidget(self.save_button)
        row.addWidget(self.stop_button)
        row.addStretch()
        body.addWidget(recording)

        playback=surface()
        box=layout(playback,margins=(18,15,18,15),gap=10)
        box.addWidget(label('选择与回放',14,True))
        row=layout(None,horizontal=True,gap=10)
        box.addLayout(row)
        self.route_combo=ComboBox()
        self.route_combo.setMinimumWidth(260)
        self.route_combo.currentIndexChanged.connect(self._segments)
        row.addWidget(self.route_combo)
        self.segment_combo=ComboBox()
        self.segment_combo.setMinimumWidth(195)
        row.addWidget(self.segment_combo)
        self.play_button=Button('go','回放路线',RunIcon.PLAY,self.start_playback,36)
        row.addWidget(self.play_button)
        row.addStretch()
        body.addWidget(playback)

        self.status=label(i18n.t(self._status_raw),13,True,wrap=True,tr=False)
        body.addWidget(self.status)
        return area

    def _notify(self,text):
        try: self.noted.emit(str(text))
        except Exception: pass

    def _reload_routes(self,select=None):
        with self._state:
            current=select or self.route_combo.currentData()
        routes=list_routes(self.folder)
        with self._state:
            self._routes={route['name']:route for route in routes}
        self.route_combo.blockSignals(True)
        self.route_combo.clear()
        names=list(self._routes)
        if not names:
            self.route_combo.addItem(i18n.t('暂无已保存路线'),userData='')
        else:
            for name in names:
                seconds=self._routes[name]['duration_ms']/1000
                self.route_combo.addItem(i18n.translate_event(f'{name}  ·  {seconds:.1f} 秒'),userData=name)
            index=self.route_combo.findData(current) if current in self._routes else 0
            self.route_combo.setCurrentIndex(max(0,index))
        self.route_combo.blockSignals(False)
        self._segments()
        self._refresh()

    def _segments(self,*_):
        route=self._routes.get(self.route_combo.currentData(),{})
        self.segment_combo.clear()
        for i,point in enumerate(route.get('landmarks',())):
            if point['ms']<route['duration_ms']:
                self.segment_combo.addItem(i18n.translate_event(f'第 {i+1} 段 · {point["ms"]/1000:.1f} 秒'),userData=i)
        if not self.segment_combo.count():
            self.segment_combo.addItem(i18n.t('从头回放 · 无定位'),userData=0)
        self.segment_combo.setCurrentIndex(0)

    def _refresh(self):
        active=self.active
        with self._state:
            has_steps=bool(self._recorded)
            has_routes=bool(self._routes)
        self.record_button.setEnabled(not active)
        self.save_button.setEnabled(not active and has_steps)
        self.stop_button.setEnabled(active)
        self.play_button.setEnabled(not active and has_routes)
        self.name_edit.setEnabled(not active)
        self.route_combo.setEnabled(not active)
        self.segment_combo.setEnabled(not active and has_routes)

    def save_recorded(self):
        if self.active:
            self._notify('请先停止录制或回放')
            return
        with self._state:
            steps=[{'keys':list(step['keys']),'ms':step['ms']} for step in self._recorded]
        if not steps:
            self._notify('没有可保存的移动记录')
            return
        try:
            path=write_route(self.folder,self.name_edit.text(),steps,self._landmarks)
        except (ValueError,OSError) as exc:
            self._notify('保存失败：'+str(exc))
            return
        self._reload_routes(select=path.stem)
        self._notify('已保存路线：'+path.stem)

    def start_record(self):
        if getattr(self.panel,'child_mode',False):
            self._notify('巡游路线需要在独立桌面内手动启动助手')
            return
        if self.active:
            self._notify('已有巡游操作进行中')
            return
        if panel_busy(self.panel):
            self._notify('当前任务正在运行，请先停止后再开始录制')
            return
        self._begin('record',None)

    def start_playback(self):
        if getattr(self.panel,'child_mode',False):
            self._notify('巡游路线需要在独立桌面内手动启动助手')
            return
        if self.active:
            self._notify('已有巡游操作进行中')
            return
        if panel_busy(self.panel):
            self._notify('当前任务正在运行，请先停止后再开始回放')
            return
        name=self.route_combo.currentData()
        with self._state:
            route=self._routes.get(name) if name else None
        if not route:
            self._notify('请先选择已保存的巡游路线')
            return
        self._begin('play',dict(route,segment=self.segment_combo.currentData() or 0))

    def _begin(self,kind,route):
        with self._state:
            if self._active or (self._thread is not None and self._thread.is_alive()):
                self._notify('上一项巡游操作正在结束，请稍候')
                return False
            if not self._release_all():
                self._notify('上次移动键未能松开，请检查游戏窗口')
                return False
            job=_Job(kind)
            job.landmark_play=bool(kind=='play' and route and route.get('landmarks'))
            self._job=job
            self._active=True
            if kind=='record':
                self._recorded=[]
                self._landmarks=None
            job.background=background_enabled(self.panel)
            job.mouse_guard=getattr(self.panel,'mouse_guard',False)
            thread=threading.Thread(target=self._control,args=(job,kind,route),
                                    name='Patrol',daemon=True)
            self._thread=thread
        self._notify('正在确认游戏窗口和大世界…')
        self.updated.emit()
        thread.start()
        return True

    def stop(self):
        with self._state:
            job=self._job
            was=self._active
            self._active=False
        if job is not None:
            job.stop.set()
        released=self._release_all()
        if was or not released:
            self._notify('已停止' if released else '移动键未能松开，请检查游戏窗口')
            self.updated.emit()

    def _control(self,job,kind,route):
        monitor=None
        message=''
        try:
            monitor=threading.Thread(target=self._monitor,args=(job,),name='PatrolFrames',daemon=True)
            monitor.start()
            if kind=='record':
                h,owner,size=self._wait_ready(job,True)
                job.arm(time.monotonic())
                self._notify('录制中 · 仅采集移动和定位特征')
                steps,total,reason=self._record_loop(job,h,owner,size)
                with self._state:
                    self._recorded=steps
                    self._landmarks=job.finish_landmarks(total)
                message=reason or f'录制完成 · 共 {total/1000:.1f} 秒 · 可命名保存'
            else:
                background=job.background
                h,owner,size=self._wait_ready(job,not background)
                job.arm(time.monotonic())
                self._notify(('后台' if background else '前台')+f'回放 · {route["name"]}')
                self._play_loop(job,h,owner,size,route,background)
                message=f'回放完成 · {route["name"]}'
        except _Stop as exc:
            message=str(exc)
        except Exception as exc:
            message=('录制' if kind=='record' else '回放')+'已中止：'+str(exc)[:80]
        finally:
            job.stop.set()
            if not self._release_all():message='回放已停止，移动键未能松开，请检查游戏窗口'
            with self._state:
                if self._job is job:
                    self._job=None
                    self._active=False
                if self._thread is threading.current_thread():
                    self._thread=None
            if not message:
                message='已停止录制' if kind=='record' else '已停止回放'
            self._notify(message)
            self.updated.emit()
            if monitor is not None and monitor.is_alive():
                monitor.join(.12)

    def _wait_ready(self,job,need_foreground):
        deadline=time.monotonic()+START_TIMEOUT
        waiting_focus=False
        while True:
            now=time.monotonic()
            if job.stop.is_set():
                raise _Stop('已停止')
            if down(wc.VK_F8):
                raise _Stop('已停止 · F8')
            if job.abort.is_set():
                raise _Stop(job.failure() or '未确认大世界')
            if job.ready and job.healthy(now):
                h,owner,size=job.info()
                if not self._target_ok(h,owner,size):
                    raise _Stop('游戏窗口已改变')
                if not need_foreground or w.GetForegroundWindow()==h:
                    return h,owner,size
                if not waiting_focus:
                    waiting_focus=True
                    self._notify('请切换到游戏窗口，确认后自动开始')
            if now>deadline:
                raise _Stop('等待游戏窗口或大世界超时')
            time.sleep(TICK)

    def _same_target(self,h,owner):
        try:
            return bool(h) and w.IsWindow(h) and win32process.GetWindowThreadProcessId(h)[1]==owner
        except Exception:
            return False

    def _target_ok(self,h,owner,size):
        if not self._same_target(h,owner):
            return False
        try:
            if w.IsIconic(h):
                return False
            _,_,width,height=w.GetClientRect(h)
            return (width,height)==tuple(size)
        except Exception:
            return False

    def _monitor(self,job):
        import pythoncom
        pythoncom.CoInitialize()
        try:self._capture(job)
        except Exception as exc:
            if not job.landmark_play:raise
            # A live, recovering capture and a dead monitor are different.
            job.fail('巡游画面监控中断 · '+str(exc)[:60])
        finally:pythoncom.CoUninitialize()

    def _capture(self,job):
        cam=Capture()
        h=0
        owner=0
        size=None
        previous=None
        terrain=actor=held=None
        source=last_thumb=frozen=None
        changed_at=0.
        try:
            while not job.stop.is_set():
                if not h:
                    h=locate()
                    if not h:
                        job.fail('未找到游戏窗口')
                        return
                    owner=win32process.GetWindowThreadProcessId(h)[1]
                    _,_,width,height=w.GetClientRect(h)
                    if width<=0 or height<=0:
                        job.fail('游戏窗口尺寸无效')
                        return
                    size=(width,height)
                    job.target(h,owner,size)
                if not self._target_ok(h,owner,size) or not is_game(h):
                    job.fail('游戏窗口已关闭、最小化或改变')
                    return
                try:
                    raw=cam.grab(h)
                    captured_at=time.monotonic()
                except StaleFrame as exc:
                    if job.stop.is_set():
                        return
                    if (job.landmark_play and job.ready and source and cam.method==source
                            and str(exc) in ('等待窗口返回新帧','等待游戏画面变化')
                            and self._target_ok(h,owner,size) and is_game(h)):
                        job.frame_gap.set()
                        frozen=last_thumb
                        if job.stop.wait(.35):return
                        continue
                    job.fail('画面停滞，已松开按键')
                    return
                except Exception as exc:
                    if job.stop.is_set():
                        return
                    job.fail('画面不可用：'+str(exc)[:60])
                    return
                if raw is None:
                    job.fail('未获取到游戏画面')
                    return
                if job.landmark_play:
                    if source is None:source=cam.method
                    if cam.method!=source:
                        job.fail('画面采集来源已改变')
                        return
                    # A reconnect may return the same frozen frame as new.
                    # Keep it out of the motion and landmark checks.
                    current=raw[::13,::13,:3]
                    if frozen is not None and np.array_equal(current,frozen):
                        if job.stop.wait(.35):return
                        continue
                    frozen=None
                    last_thumb=current.copy()
                try:
                    layout=Viewport.detect(raw)
                    small=task_frame(layout.frame(raw))
                except Exception:
                    job.fail('游戏画面尺寸异常')
                    return
                if navigation(small)!='world':
                    job.fail('已离开大世界')
                    return
                if active(small):
                    job.fail('检测到战斗')
                    return
                if time.monotonic()-captured_at>FRAME_MAX_AGE:
                    if job.landmark_play and job.ready:
                        job.frame_gap.set()
                        if job.stop.wait(FRAME_INTERVAL):return
                        continue
                    job.fail('画面识别超时，已停止巡游')
                    return
                sample=position.signature(small)
                with self._input_lock:
                    moving=self._input
                    keys=tuple(moving['keys']) if moving else ()
                thumb=np.concatenate((small[180:545:12,125:355:12,:3],small[180:545:12,825:1055:12,:3]),axis=1)
                pose=small[250:570:6,492:788:6,:3]
                if not keys or keys!=held or previous is None or scenery_moved(previous,thumb):
                    changed_at=captured_at
                    previous=thumb
                    terrain,actor,held=sample,pose.copy(),keys
                armed_at=job.armed_since()
                if keys and armed_at is not None and captured_at-max(changed_at,armed_at)>STALE_LIMIT:
                    delta=position.offset(terrain,sample)
                    missing=job.landmark_play and delta is None and position.offset(sample,sample) is None
                    if len(keys)!=1 or (delta!=(0,0) and not missing):
                        job.fail('持续移动时场景无进展，已停止回放')
                        return
                    if missing or not scenery_moved(actor,pose):
                        if not job.landmark_play:
                            job.fail('持续移动时场景无进展，已停止回放')
                            return
                        job.frame_gap.set()
                        frozen=last_thumb
                        if job.stop.wait(.35):return
                        continue
                    with self._input_lock:
                        if self._input is moving and tuple(moving['keys'])==keys:
                            job.blocked.set()
                    changed_at=captured_at
                job.mark_frame(captured_at,sample)
                if job.stop.wait(FRAME_INTERVAL):
                    return
        finally:
            try: cam.close()
            except Exception: pass

    def _append_step(self,steps,keys,ms):
        keys=tuple(k for k in KEYS if k in keys)
        while ms>0 and len(steps)<MAX_STEPS:
            chunk=min(ms,MAX_STEP_MS)
            if (steps and steps[-1]['keys']==keys
                    and steps[-1]['ms']+chunk<=MAX_STEP_MS):
                steps[-1]['ms']+=chunk
            else:
                steps.append({'keys':keys,'ms':chunk})
            ms-=chunk
        return sum(step['ms'] for step in steps)

    def _record_loop(self,job,h,owner,size):
        steps=[]
        total=0
        held=()
        segment_start=0.
        reason=''
        last_status=0.
        try:
            while True:
                now=time.monotonic()
                if job.stop.is_set():
                    reason='已停止录制'
                    break
                if down(wc.VK_F8):
                    reason='已停止录制 · F8'
                    break
                if job.abort.is_set():
                    reason='录制已中止：'+(job.failure() or '安全检查未通过')
                    break
                if not self._target_ok(h,owner,size):
                    reason='录制已停止 · 游戏窗口已改变'
                    break
                if w.GetForegroundWindow()!=h:
                    reason='录制已停止 · 游戏失去前台焦点'
                    break
                if not job.healthy(now):
                    reason='录制已停止 · 未确认大世界'
                    break
                pressed=tuple(k for k in KEYS if down(VIRTUAL[MOVE[k]]))
                if pressed and not segment_start:job.first_movement(now)
                if pressed!=held:
                    if segment_start:
                        ms=min(MAX_TOTAL_MS-total,round((now-segment_start)*1000))
                        if ms>0:
                            total=self._append_step(steps,held,ms)
                    held=pressed
                    segment_start=now if held or steps else 0.
                    if total>=MAX_TOTAL_MS:
                        reason='已达到录制时长上限'
                        held=()
                        segment_start=0.
                        break
                elif segment_start:
                    elapsed=round((now-segment_start)*1000)
                    if total+elapsed>=MAX_TOTAL_MS:
                        remaining=max(0,MAX_TOTAL_MS-total)
                        if held and remaining:
                            total=self._append_step(steps,held,remaining)
                        reason='已达到录制时长上限'
                        held=()
                        segment_start=0.
                        break
                if len(steps)>=MAX_STEPS:
                    reason='已达到录制步数上限'
                    held=()
                    segment_start=0.
                    break
                if now-last_status>=.35:
                    last_status=now
                    movement='按住 '+'+'.join({'W':'前','A':'左','S':'后','D':'右'}[k] for k in held) if held else '等待移动'
                    self._notify(f'录制中 · 已记录 {total/1000:.1f} 秒 · {movement}')
                time.sleep(TICK)
        finally:
            if held and segment_start:
                now=time.monotonic()
                ms=round((now-segment_start)*1000)
                ms=min(ms,max(0,MAX_TOTAL_MS-total))
                if ms>0:
                    total=self._append_step(steps,held,ms)
        # F8, a focus change or a duration limit may land inside a pause.
        while steps and not steps[-1]['keys']:
            total-=steps.pop()['ms']
        return steps,total,reason

    def _post_key(self,h,key,up):
        vk=self._input['vk'][key]
        flags=(win32api.MapVirtualKey(vk,0)<<16)|1|(int(extended_key(vk))<<24)
        if up:
            flags|=0xC0000000
        # win32gui normally returns None on success and raises on failure.
        result=w.PostMessage(h,wc.WM_KEYUP if up else wc.WM_KEYDOWN,vk,flags)
        if result is not None and not result:raise RuntimeError('游戏窗口拒绝移动按键')

    def _press(self,key,h,owner,background,job=None):
        if key not in KEYS:
            raise ValueError('只允许 WASD 移动键')
        with self._input_lock:
            if job is not None and (job.stop.is_set() or job.abort.is_set()):
                raise _Stop('已停止回放')
            if job is not None and job.frame_gap.is_set():
                raise _FrameGap('等待游戏画面恢复')
            info=self._input
            if info is not None and (info['h'],info['owner'],info['bg'])!=(h,owner,bool(background)):
                raise RuntimeError('输入目标已改变')
            if info is not None and key in info['keys']:
                return
            if not self._same_target(h,owner):
                raise RuntimeError('游戏窗口已改变')
            if w.IsIconic(h):
                raise RuntimeError('游戏窗口已最小化')
            if not background and w.GetForegroundWindow()!=h:
                raise RuntimeError('游戏不在前台')
            if info is None:
                info={'h':h,'owner':owner,'bg':bool(background),'keys':[],'vk':{}}
                self._input=info
            info['keys'].append(key)
            info['vk'][key]=VIRTUAL[MOVE[key]]
            try:
                if background:self._post_key(h,key,False)
                else:send(MOVE[key],False)
            except Exception:
                self._release_key_locked(key)
                raise

    def _release_key_locked(self,key):
        info=self._input
        if not info or key not in info['keys']:
            return True
        h,owner,background=info['h'],info['owner'],info['bg']
        for attempt in range(3):
            try:
                # Never retarget a key-up to a reused handle or another app.
                if not w.IsWindow(h) or win32process.GetWindowThreadProcessId(h)[1]!=owner:break
                if (not background and w.GetForegroundWindow()==h and not w.IsIconic(h)
                        and info['vk'][key]==VIRTUAL[MOVE[key]]):
                    send(MOVE[key],True)
                else:self._post_key(h,key,True)
                break
            except Exception:
                if attempt==2:return False
                time.sleep(.01)
        info['keys'].remove(key)
        if not info['keys']:self._input=None
        return True

    def _release_key(self,key):
        with self._input_lock:
            if not self._release_key_locked(key):
                raise _Stop('回放中止，移动键释放失败')

    def _release_all(self):
        with self._input_lock:
            info=self._input
            if not info:
                return True
            for key in reversed(list(info['keys'])):
                self._release_key_locked(key)
            return self._input is None

    def _play_ok(self,job,h,owner,size,background,now=None,*,read_only=False):
        now=time.monotonic() if now is None else now
        if job.stop.is_set():
            raise _Stop('已停止回放')
        if down(wc.VK_F8):
            raise _Stop('已停止回放 · F8')
        if job.abort.is_set():
            raise _Stop('回放已停止：'+(job.failure() or '安全检查未通过'))
        if not self._target_ok(h,owner,size):
            raise _Stop('回放已停止 · 游戏窗口已改变')
        if not background and w.GetForegroundWindow()!=h:
            raise _Stop('回放已停止 · 游戏失去前台焦点')
        if not background and any(down(k) for k in (wc.VK_CONTROL,wc.VK_MENU,wc.VK_LWIN,wc.VK_RWIN)):
            raise _Stop('回放已停止 · 检测到系统组合键')
        if job.landmark_play and (job.frame_gap.is_set() or not job.healthy(now)):
            if read_only:return
            if not self._release_all():raise _Stop('画面停滞时无法松开移动键')
            raise _FrameGap('等待游戏画面恢复')
        if not job.healthy(now):
            raise _Stop('回放已停止：'+(job.failure() or '画面检查超时'))
        if job.blocked.is_set():
            if not self._release_all():raise _Stop('遇阻后无法松开移动键')
            job.blocked.clear()
            raise _Blocked('持续移动时场景无进展，已松键')

    def _yaw(self,job,h,owner,size,background,shift):
        # Aim by a small client-coordinate delta. Never move the desktop
        # pointer, press a mouse button, activate the game or post to a child.
        width,height=size
        cx,cy=width//2,height//2
        dx=round(width*max(-4,min(4,shift))*.012)
        with mouse_gesture(h,getattr(job,'mouse_guard',False),foreground=w.GetForegroundWindow()==h):
            for x in (cx,cx+dx):
                self._play_ok(job,h,owner,size,background)
                if not is_game(h) or not self._same_target(h,owner):raise _Stop('游戏窗口已改变')
                sent=w.PostMessage(h,wc.WM_MOUSEMOVE,0,(cy<<16)|x)
                if sent is not None and not sent:raise _Stop('游戏窗口拒绝转向消息')
                if job.stop.wait(.035):raise _Stop('已停止回放')

    def _pause_playback(self,job,check,pauses,end,reason):
        """Stay disarmed while the capture thread continues its normal checks."""
        if not self._release_all():raise _Stop('暂停回放时无法松开移动键')
        check()
        delay=pauses.next(end,task='patrol')
        message=(pauses.describe('巡游',delay,end+' · '+reason) if pauses.count<3 else
                 f'巡游 · {end} · {reason}，已松键，每 8 秒原地复核，F8 停止')
        if job.pause_message!=message:
            self._notify(message)
            job.pause_message=message
        due=time.monotonic()+delay
        with pauses.waiting():
            while True:
                check()
                remaining=due-time.monotonic()
                if remaining<=0:return
                if job.stop.wait(min(.04,remaining)):raise _Stop('已停止回放')

    def _play_loop(self,job,h,owner,size,route,background):
        trace=job.trace=_PlaybackTrace(background)
        try:
            return self._play_route(job,h,owner,size,route,background,trace)
        except _Stop:
            trace.finish('stopped')
            raise
        except Exception:
            trace.finish('error')
            raise
        finally:
            trace.finish('no_measurement')
            job.trace=None

    def _play_route(self,job,h,owner,size,route,background,trace):
        if not route.get('landmarks'):
            trace.begin('timed','route_selected')
            return self._play_steps(job,h,owner,size,route,background)
        job.landmark_play=True
        points=route['landmarks']
        start=route.get('segment',0)
        total=route['duration_ms']
        pauses=PauseBackoff()
        def check():
            self._play_ok(job,h,owner,size,background)
        def idle_check():
            self._play_ok(job,h,owner,size,background,read_only=True)
        def observe():
            # Do not judge the result of a key press from an earlier frame.
            after=time.monotonic()
            while True:
                check()
                stamp,sample=job.latest()
                if stamp>after and sample is not None:return sample
                if time.monotonic()-after>=FRAME_MAX_AGE:raise _FrameGap('等待定位画面')
                job.stop.wait(TICK)
        def play(steps,correction=False,step='section'):
            if not steps:return
            if any(s['keys'] for s in steps):
                trace.begin(step,'obstacle' if step in ('sidestep','bypass') else
                            'offset_measured' if correction else 'landmark_verified')
            self._play_steps(job,h,owner,size,dict(route,steps=steps,correction=correction),background)
        def verify(reason,*,turn=None):
            # Never repeat the interrupted section. A delayed response must
            # settle at a consistent position in two new, guarded captures.
            while True:
                self._pause_playback(job,idle_check,pauses,end,reason)
                job.frame_gap.clear()
                try:
                    first,second=observe(),observe()
                    a,b=position.offset(first,target),position.offset(second,target)
                    check()
                except _FrameGap:
                    trace.gap()
                    reason='等待游戏画面恢复'
                    continue
                if a is not None and b is not None:break
                # A readable but unrelated map is a hard stop. A blank
                # capture cannot authorize a move, even after many retries.
                for s,delta in ((first,a),(second,b)):
                    if delta is None and position.offset(s,s) is not None:
                        raise _Stop(f'{end} · 暂停后定位不符，已停止')
                    if delta is not None and (previous is None or turn) and max(map(abs,delta))>1:
                        raise _Stop(f'{end} · 暂停后定位不符，已停止')
                reason='等待小地图恢复'
            if a!=b:raise _Stop(f'{end} · 暂停后定位不符，已停止')
            if turn:
                if max(map(abs,b))>1:raise _Stop(f'{end} · 转向后位置不符')
                if not all(position.camera_match(target,s) or position.yaw_error(target,s)==turn
                           for s in (first,second)):
                    raise _Stop(f'{end} · 暂停后转向不明，已停止')
                if position.camera_match(target,first)!=position.camera_match(target,second):
                    raise _Stop(f'{end} · 暂停后视角不稳定，已停止')
            elif not all(position.camera_match(target,s) for s in (first,second)):
                raise _Stop(f'{end} · 暂停后视角不符，已停止')
            return second,b

        def pulse(key,ms,before,reason,step):
            try:
                play([dict(keys=(key,),ms=ms)],True,step)
                sample=observe()
            except _FrameGap:
                trace.gap()
                sample,_=verify('等待游戏画面恢复')
            if position.offset(sample,target) is None and position.offset(sample,sample) is None:
                sample,_=verify('等待小地图恢复')
            # Wait for a delayed effect only while the old location and
            # camera are still identifiable. Never repeat a failed pulse.
            while (position.offset(before,sample)==(0,0) and position.camera_match(target,sample)
                   and position.offset(sample,target) is not None):
                sample,_=verify(reason)
            return sample
        def align(sample,target,end):
            for _ in range(2):
                if position.camera_match(target,sample):return
                shift=position.yaw_error(target,sample)
                if not shift:raise _Stop(f'{end} · 未核实录制视角，请手动对准')
                self._notify(f'{end} · 校正视角')
                trace.begin('yaw','camera_offset')
                try:
                    self._yaw(job,h,owner,size,background,shift)
                    trace.sent()
                    sample=observe()
                except _FrameGap:
                    trace.gap()
                    sample,_=verify('等待游戏画面恢复',turn=shift)
                error=position.offset(sample,target)
                if error is None and position.offset(sample,sample) is None:
                    sample,error=verify('等待小地图恢复',turn=shift)
                if error is None or max(map(abs,error))>1:raise _Stop(f'{end} · 转向后位置不符')
                if position.camera_match(target,sample):
                    trace.finish('camera_aligned')
                    return
                after=position.yaw_error(target,sample)
                if after==shift:
                    while True:
                        sample,_=verify('等待转向反馈',turn=shift)
                        if position.camera_match(target,sample):
                            trace.finish('camera_aligned')
                            return
                if not after or abs(after)>=abs(shift) or after*shift<0:
                    trace.finish('camera_mismatch')
                    break
                trace.finish('camera_improving')
            raise _Stop(f'{end} · 视角未恢复，已停止转向')

        escapes=0
        previous=None
        index=start
        while index<len(points):
            point=points[index]
            target=position.decode(point['signature'])
            blocked=False
            end=f'第 {index+1} 个定位点'
            if previous is None:trace.begin('start','route_selected')
            try:
                if previous is not None:
                    steps=position.section(route['steps'],points[index-1]['ms'],point['ms'])
                    try:play(steps)
                    except _Blocked:blocked=True
                sample=observe()
                error=position.offset(sample,target)
            except _FrameGap:
                trace.gap()
                sample,error=verify('等待游戏画面恢复')
                # An interrupted timed section has no trusted remaining
                # duration. Only resume *after* its verified endpoint.
                if max(map(abs,error))>1:raise _Stop(f'{end} · 画面恢复后位置不符，已停止')
            if error is None and previous is not None and not blocked and index+1<len(points):
                # Advance only one adjacent landmark on an uninterrupted
                # straight. Never skip a turn or a recorded pause.
                ahead=points[index+1]
                straight=position.section(route['steps'],points[index-1]['ms'],ahead['ms'])
                if straight and len(straight[0]['keys'])==1 and all(s['keys']==straight[0]['keys'] for s in straight):
                    next_target=position.decode(ahead['signature'])
                    delta=position.offset(sample,next_target)
                    if delta is not None and max(map(abs,delta))<=1 and position.camera_match(next_target,sample):
                        trace.finish('landmark_verified')
                        previous=next_target
                        index+=2
                        self._notify(f'已定位到第 {index} 个定位点，继续后续路线')
                        continue
            if error is None and position.offset(sample,sample) is None:
                # A temporarily obscured map is distinct from a valid map
                # showing a different location. Never skip a landmark here.
                sample,error=verify('等待小地图恢复')
            if error is None:
                trace.finish('landmark_mismatch')
                raise _Stop(f'{end} · 小地图不匹配，请回到录制位置')
            if previous is None and max(map(abs,error))>1:
                trace.finish('landmark_mismatch')
                raise _Stop(f'{end} · 起点不匹配，未发送移动按键')
            if blocked and max(map(abs,error))>1:
                measured=position.basis(previous,target,steps,point.get('velocity'))
                if (escapes>=2 or not measured or not position.camera_match(target,sample)
                        or not position.along(measured,error)):
                    raise _Stop(f'{end} · 无法核实绕行方向，已停止')
                before=error
                sample,error=verify('持续移动无进展，等待定位')
                if error!=before:
                    if (max(map(abs,error))>1 and (not position.along(measured,error)
                            or sum(n*n for n in error)>=sum(n*n for n in before))):
                        raise _Stop(f'{end} · 暂停后偏离路线，已停止')
                    blocked=False
            trace.finish('landmark_verified' if max(map(abs,error))<=1 else
                         'no_progress' if blocked else 'offset_measured')
            if blocked and max(map(abs,error))>1:
                escapes+=1
                self._notify(f'{end} · 确认遇阻，尝试侧移绕行')
                key=measured[0]
                side=pulse(position.CLOCKWISE[key],200,sample,'等待侧移反馈','sidestep')
                drift=position.offset(sample,side)
                if (not position.along(measured,drift,sideways=True) or position.offset(side,target) is None
                        or not position.camera_match(target,side)):
                    trace.finish('landmark_mismatch')
                    raise _Stop(f'{end} · 侧移无效或偏离路线，已停止')
                trace.finish('position_changed')
                sample=pulse(key,250,side,'等待绕行反馈','bypass')
                if not position.along(measured,position.offset(side,sample)):
                    trace.finish('no_progress')
                    raise _Stop(f'{end} · 绕行仍受阻，已停止')
                error=position.offset(sample,target)
                trace.finish('position_changed' if error is not None else 'landmark_mismatch')
                if error is None:raise _Stop(f'{end} · 绕行后未定位')
            for _ in range(3):
                if max(map(abs,error))<=1:break
                if not position.camera_match(target,sample):
                    raise _Stop(f'{end} · 偏移时视角不明，已停止')
                fix=position.correction(previous,target,error,steps,point.get('velocity'),lateral=True)
                if not fix:raise _Stop(f'{end} · 路线偏离，无法确认纠偏方向')
                key,ms=fix
                self._notify(f'{end} · 短步纠偏')
                sample=pulse(key,ms,sample,'等待纠偏反馈','correct')
                after=position.offset(sample,target)
                if after is None or sum(n*n for n in after)>=sum(n*n for n in error):
                    trace.finish('no_progress' if after is not None else 'landmark_mismatch')
                    raise _Stop(f'{end} · 纠偏后未靠近目标，已停止')
                trace.finish('landmark_verified' if max(map(abs,after))<=1 else 'approaching')
                error=after
            if max(map(abs,error))>1:raise _Stop(f'{end} · 纠偏后位置仍不符，已停止')
            align(sample,target,end)
            previous=target
            self._notify(f'{end} · 位置已核实')
            index+=1
        try:play(position.section(route['steps'],points[-1]['ms'],total))
        except _FrameGap:raise _Stop('路线尾段缺少下一定位点，已松键并停止回放')
        return total-points[start]['ms']

    def _play_steps(self,job,h,owner,size,route,background):
        total=route['duration_ms']
        held=set()
        last_status=0.
        for step in route['steps']:
            target=set(step['keys'])
            for key in list(held-target):
                self._release_key(key)
                held.discard(key)
            self._play_ok(job,h,owner,size,background)
            for key in KEYS:
                if key in target and key not in held:
                    self._play_ok(job,h,owner,size,background)
                    self._press(key,h,owner,background or route.get('correction',False),job)
                    if job.trace:job.trace.sent()
                    held.add(key)
            deadline=time.monotonic()+step['ms']/1000
            while True:
                now=time.monotonic()
                self._play_ok(job,h,owner,size,background,now)
                if now>=deadline:
                    break
                if now-last_status>=.3:
                    last_status=now
                    self._notify(f'回放中 · {route["name"]} · 共 {total/1000:.1f} 秒')
                time.sleep(min(TICK,max(.001,deadline-now)))
            for key in list(held-target):
                self._release_key(key)
                held.discard(key)
        if not self._release_all():raise _Stop('回放中止，移动键释放失败')
        return total
