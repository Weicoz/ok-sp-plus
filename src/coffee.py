"""Silver Palace window backend for Qian0318/sp-auto-coffee (MIT, spcoffee/LICENSE)."""
import logging,threading,time
import numpy as np
import resilience
from project_paths import ROOT
from entry import PERMISSION
from screen import Capture,CaptureUnavailable,StaleFrame,w,locate,read_only,is_game,cv2,win32api,win32process,win32con,redact_preview_uid
from actions import InputAttempt,down,perform,background_input,send,VIRTUAL
from vine_entry import marker,world
from vine_vision import align_rules_panel
from ui_guard import note_gesture
from viewport import Viewport, task_frame, physical_shape, client_point
from vision import Seen,Vision
from affairs import Affairs,CafeBot,CoffeeInputBusy,gray720,selection_page,coffee_result_frame
from vine import (Vine,VinePlan,ResumablePageChange,delayed_click_check,
                  RECHECK_DELAY,RECHECK_NOTE,RESUME_NOTE)
from spcoffee import coffee_bot as core
from PySide6.QtCore import QObject,Signal
import pythoncom

CONFIG=ROOT/'spcoffee'/'config.json'
# Keep per-gesture diagnostics in assistant.log, out of the UI event stream.
vine_log=logging.getLogger('oksp.vine')
vine_log.setLevel(logging.INFO)
# Bounds of the top-anchored selection panel on the 2560 x 1440 input canvas.
CARD_LEFT,CARD_BOTTOM=1880,1100

class CoffeeLog(logging.Handler):
    def __init__(self,notify):
        super().__init__(logging.INFO)
        self.notify=notify
    def emit(self,record):
        self.notify(record.getMessage().replace('Esc','F8')[:95])

def stop_requested(stop):
    # Remember a short F8 press even if it ends before the UI gets the result.
    if down(0x77):stop.set()
    return stop.is_set()


TASK_RETRY_DELAY=1.0


class Bridge:
    def __init__(self,h,config,stop,background,preview,cursor_sync=True,*,mouse_guard=False,capture=None):
        self.h=h
        self.config=config
        self.stop=stop
        self.background=background
        self.cursor_sync=cursor_sync
        self.mouse_guard=mouse_guard
        self.owns_capture=capture is None
        self.cam=Capture() if self.owns_capture else capture
        self.preview=preview
        self.next_preview=0
        self.deadline=None
        self.held=None
        # PID/handle reuse cannot transfer an interrupted order or its budget.
        self.owner=(win32process.GetWindowThreadProcessId(h),is_game(h,return_identity=True))
        self.dims=None
        self.last_frame=None
        self.last_background=None
        self.payment_check=None
        self.unpaid_vine=False
        self.vine_report=None
        self.vine_reader=None
        self.bg_clicked=False
        self.coffee_click=False
        self.coffee_panel=False
        self.card_retry=None  # Optional predicate for a late card toggle.
        self.vine_press_check=None  # A final visual check after moving onto a card.

    def valid(self):
        return (not stop_requested(self.stop)
                and (not self.deadline or time.monotonic()<self.deadline))

    def window_background(self):
        if stop_requested(self.stop):
            raise core.AbortRequested('事务已停止')
        if self.deadline and time.monotonic()>=self.deadline:
            raise core.AbortRequested('本次事务超时，已停止')
        if w.IsIconic(self.h):raise core.AbortRequested('游戏已最小化，已暂停事务',final=False)
        identity=is_game(self.h,return_identity=True)
        if not identity or self.owner!=(win32process.GetWindowThreadProcessId(self.h),identity):
            raise core.AbortRequested('游戏窗口已关闭或更换，已停止事务')
        return w.GetForegroundWindow()!=self.h

    def check(self):
        bg=self.window_background()
        if bg and not self.background:
            if self.vine_report is None:raise core.AbortRequested('游戏已切出，事务停止',final=False)
            self.vine_report('仅前台交互 · 等待切回游戏，F8 可停止')
            self.last_background=True
            while bg:
                if self.stop.wait(.12):raise core.AbortRequested('事务已停止')
                bg=self.window_background()
        if self.held is not None and self.held!=bg:
            raise core.AbortRequested('长按期间窗口焦点变化，已松开空格',final=False)
        return bg

    def raw(self):
        bg=self.check()
        img=self.cam.grab(self.h)
        layout=Viewport.detect(img)
        if self.dims is not None and layout!=self.dims:
            raise core.AbortRequested('游戏画面布局变化，准备重新连接事务',final=False)
        self.dims=layout
        native=img
        img=layout.frame(img)
        if self.vine_report is not None and layout.tall_hud:
            img=align_rules_panel(native,img)
        # A focus switch still needs the authorizing frame in message-only mode.
        if self.coffee_click or self.cursor_sync or self.vine_report is not None:
            self.last_frame=img
            self.last_background=bg
        if time.monotonic()>=self.next_preview:
            pic=cv2.resize(img,(640,360),interpolation=cv2.INTER_AREA)
            redact_preview_uid(pic)
            self.preview(pic)
            self.next_preview=time.monotonic()+.6
        # On tall clients the ingredient cards are anchored to the top. The
        # general HUD mapping otherwise samples the 雪顶 label as its marker.
        # Keep the unmodified HUD frame for delayed_click_check and previews.
        self.coffee_panel=False
        if self.coffee_click and layout.tall_hud:
            g=gray720(img)
            h,w=img.shape[:2]
            if selection_page(g):
                self.coffee_panel=True
                left,bottom=round(w*CARD_LEFT/2560),round(h*CARD_BOTTOM/1440)
                img=img.copy()
                img[:bottom,left:]=native[:bottom,left:]
            else:
                img=coffee_result_frame(layout,native,img,g)
        return img

    def grab(self):
        return core.normalize_frame(self.raw(),self.config.baseline,self.config.aspect_tolerance)

    def grab_regions(self,rects):
        frame=self.raw()
        sy,sx=frame.shape[0]/self.config.baseline[1],frame.shape[1]/self.config.baseline[0]
        out=[]
        for r in rects:
            box=frame[round(r.y*sy):round((r.y+r.h)*sy),round(r.x*sx):round((r.x+r.w)*sx)]
            out.append(cv2.resize(box,(r.w,r.h),interpolation=cv2.INTER_AREA))
        return tuple(out)

    def click(self,point,*,retry_check=None,entry_check=None,settlement=False):
        x,y=point
        pixel=(round(x*2560/self.config.baseline[0]),round(y*1440/self.config.baseline[1]))
        if self.coffee_panel and pixel[0]>=CARD_LEFT and pixel[1]<CARD_BOTTOM:
            # client_point will apply the normal HUD mapping once at send time.
            height=self.dims.logical[-1]
            logical_y=np.interp(pixel[1]*height/1440,self.dims.physical,self.dims.logical)
            pixel=(pixel[0],round(logical_y*1440/height))
        result=self._input('click',pixel,retry_check=retry_check,entry_check=entry_check,settlement=settlement)
        self.stop.wait(.100 if self.coffee_click else .05)
        return result

    def interact(self,move='F'):
        if move not in ('F','near','menu'):
            raise ValueError('未知交互')
        self._input(move)

    def _entry_ready(self,pixel,entry_check,end,*,sample=.18,protected=False):
        """Wait for idle before a refused coffee click, never repeat a sent press here."""
        height,width=physical_shape(self.dims)
        point=client_point(self.dims,pixel)
        previous=None
        probe_at=time.monotonic()+.8
        notice_at=probe_at+4
        while time.monotonic()<end:
            bg=self.check()
            # With protection, movement alone cannot displace a verified click.
            # Still wait out any held button or key, including a drag.
            require_still=not protected
            old=w.GetCursorPos() if require_still else None
            if self.stop.wait(sample):raise core.AbortRequested('事务已停止')
            if w.GetClientRect(self.h)!=(0,0,width,height):
                raise core.AbortRequested('游戏窗口尺寸变化，已停止事务')
            if (self.check()!=bg or (require_still and old!=w.GetCursorPos())
                    or any(down(k) for k in (1,2,4,5,6,9,17,18,VIRTUAL['Space'],VIRTUAL['F'],91,92))
                    or (not bg and w.WindowFromPoint(w.ClientToScreen(self.h,point))!=self.h)):
                previous=None
                # The game can still accept the original message while the user
                # moves the cursor. Observe progress without moving it back.
                now=time.monotonic()
                if now>=probe_at:
                    probe_at=now+.8
                    try:
                        if not entry_check():return None
                    except (StaleFrame,CaptureUnavailable):
                        continue
                if now>=notice_at:
                    notice_at=now+5
                    core.log.info('点击复核 · 等待鼠标空闲或窗口恢复，仍在识别画面，F8 可停止')
                continue
            try:
                if not entry_check():return None
            except (StaleFrame,CaptureUnavailable):
                previous=None
                continue
            if self.check()!=bg or (require_still and old!=w.GetCursorPos()):
                previous=None
                continue
            if time.monotonic()>=end:break
            if previous==(bg,old):return bg
            previous=(bg,old)
        raise CoffeeInputBusy('点击位置仍被遮挡或输入忙，未点击')

    def _input(self,move,pixel=(),*,retry_check=None,entry_check=None,settlement=False):
        bg=self.check()
        # The predicate authorizes this one gesture and never a subsequent one.
        coffee_retry=self.coffee_click and move=='click' and retry_check is not None
        vine=self.vine_report is not None
        entry=(self.coffee_click or vine) and move=='click' and entry_check is not None
        vine_press=self.vine_press_check if vine and entry else None
        recoveries=0
        interrupted_moves=0
        recovery_end=None
        notice_at=0.
        since=time.monotonic()
        # Always compare to the frame that authorized the action. A fresh
        # capture updates last_frame, including while waiting for mouse idle.
        before=self.last_frame
        coffee=self.coffee_click and not vine
        coffee_payment=coffee and move=='click' and self.payment_check is not None
        if (coffee_payment or settlement) and not entry:
            raise core.AbortRequested('咖啡账单缺少本次核验，未点击领取')
        issue=''
        skip_retry=False
        checked_at_pointer=False
        recovering=False
        def note(text):
            if self.vine_report:self.vine_report(text)
            else:core.log.info(text.replace('识别复核','点击复核'))
        missing_frame=False
        def verify_entry():
            nonlocal skip_retry,missing_frame
            try:skip_retry=not entry_check()
            except (StaleFrame,CaptureUnavailable):
                # Retry only an unreadable pre-press check. A known change
                # or an uncertain payment must never trigger another input.
                missing_frame=vine and self.payment_check is None and not attempt.pressed
                skip_retry=not missing_frame
                return False
            return not skip_retry
        def verify_vine_press():
            nonlocal skip_retry,checked_at_pointer
            checked_at_pointer=True
            started=time.monotonic()
            try:verified=vine_press()
            except (StaleFrame,CaptureUnavailable):verified=False
            # A delayed capture or changed hand invalidates this gesture.
            # Never retry the press from a later cursor or focus state.
            skip_retry=not verified or time.monotonic()-started>.35
            return not skip_retry
        def refreshed(switched=False):
            nonlocal issue,skip_retry,recovering
            if coffee_payment or entry and not switched and bg and (self.cursor_sync or vine):
                return verify_entry()
            if coffee_retry:
                # User activity may have delayed us while the first click took effect.
                try:skip_retry=not retry_check()
                except (StaleFrame,CaptureUnavailable):skip_retry=True
                return not skip_retry
            if not switched and time.monotonic()-since<.7 and not self.card_retry:return True
            if before is None:
                issue='缺少点击前的画面'
                return False
            a=task_frame(before)
            # Only the original click may be sent. A delayed retry compares
            # two fresh frames to its original authorization, never each other.
            checks=(0,.12,.18,.24)
            if vine and self.payment_check is None and not recovering:
                checks+=(RECHECK_DELAY,.12,.18,.24)
            hits=0
            for delay in checks:
                if delay==RECHECK_DELAY:
                    recovering=True
                    note(RECHECK_NOTE)
                if delay and self.stop.wait(delay):raise core.AbortRequested('事务已停止')
                if self.check()!=bg:
                    attempt.switched=True
                    issue='' if vine or coffee else '游戏前后台切换'
                    return False
                try:after=self.raw()
                except StaleFrame:
                    issue='游戏画面未刷新'
                    hits=0
                    continue
                if before.shape!=after.shape:
                    issue='游戏画面尺寸变化'
                    return False
                b=task_frame(after)
                if self.payment_check is not None and not self.payment_check(b):
                    issue='领奖账单变化或未能核实'
                    return False
                # The first toggle may have arrived while waiting for the
                # mouse. Suppress the click and let Vine verify two frames.
                if self.card_retry and self.card_retry(b):
                    skip_retry=True
                    return False
                if move=='click':
                    issue,retry=delayed_click_check(a,b,pixel)
                else:
                    g=cv2.cvtColor(b,cv2.COLOR_BGR2GRAY)
                    ok=world(g) if move=='menu' else marker(g,self.vine_reader)==('close' if move=='F' else 'near')
                    issue,retry=('' if ok else '牌桌入口状态变化'),True
                if not issue:
                    if not (recovering or switched):return True
                    hits+=1
                    if hits>=2:
                        note(RESUME_NOTE)
                        return True
                    issue='等待第二帧核实'
                    continue
                hits=0
                if not retry or self.payment_check is not None:return False
            return False
        seen=Seen('事务',move,pixel)
        opts=dict(background=self.background,cursor_sync=self.cursor_sync or coffee_retry,
                  allow_covered_input=(self.background and self.cursor_sync and self.payment_check is None
                                       and (coffee or (vine and self.unpaid_vine))),
                  refresh=refreshed,coffee_retry=coffee_retry,
                  mouse_guard=self.mouse_guard,
                  coffee_click=self.coffee_click,coffee_entry=entry and coffee,
                  vine_button=vine and move=='click' and (entry or self.mouse_guard),
                  card_retry=bool(self.card_retry),vine_entry=move=='menu')
        switching=(vine or coffee) and self.last_background is not None and self.last_background!=bg
        notified=False
        while True:
            attempt=InputAttempt()
            if vine_press is not None:attempt.before_press=verify_vine_press
            if vine or entry or (coffee and not coffee_retry):opts['attempt']=attempt
            if switching:
                if not notified:
                    note('识别复核 · 前后台切换，等待画面稳定后继续')
                    notified=True
                if self.stop.wait(.15):raise core.AbortRequested('事务已停止')
                bg=self.check()
                if not bg and any(down(k) for k in (1,2,9,17,18,91,92)):continue
                if not refreshed(switched=True):
                    if skip_retry:return
                    if attempt.switched:continue
                    break
            missing_frame=False
            # Foreground SendInput and message-only coffee clicks have no
            # cursor callback. A score page can close before either press.
            direct_result=settlement and (not bg or not opts['cursor_sync'])
            if (coffee_payment or direct_result or vine and entry and not bg) and not verify_entry():
                sent=False
            else:
                if pixel:self.bg_clicked |= bg
                method=background_input if bg else perform
                sent=method(self.h,move,seen,opts,self.valid,self.dims)
            if vine or coffee:note_gesture(bg,sent,attempt)
            if vine and pixel:
                vine_log.info('红藤点击 mode=%s capture=%s point=%s pressed=%s sent=%s '
                              'switched=%s busy=%s check=%s elapsed_ms=%d',
                              'background' if bg else 'foreground',self.cam.method,pixel,
                              attempt.pressed,bool(sent),attempt.switched,attempt.cursor_busy or '-',
                              'no_frame' if missing_frame else 'refused' if skip_retry else 'ok' if sent else 'interrupted',
                              round((time.monotonic()-since)*1000))
            if sent:return
            if skip_retry or checked_at_pointer:return False
            if issue:break
            current=self.check()
            if entry:
                height,width=physical_shape(self.dims)
                if w.GetClientRect(self.h)!=(0,0,width,height):
                    raise core.AbortRequested('游戏窗口尺寸变化，已停止事务')
                if attempt.pressed:return False
                if bg and coffee_retry and not attempt.switched and current==bg and not attempt.cursor_busy:
                    issue='补点时窗口或输入状态变化，未按下鼠标'
                    break
                now=time.monotonic()
                if recovery_end is None:recovery_end=now+30
                sample=.18
                if missing_frame:
                    if now>=notice_at:
                        note('红藤 · 点击前未获取新画面，等待恢复后重新核对，尚未按下')
                        notice_at=now+3
                elif attempt.cursor_busy:
                    # A busy check before SetCursorPos costs time, not a move or press.
                    # Keep a single deadline across short idle gaps. If the user took
                    # back the cursor, wait longer and cap actual repositioning.
                    if attempt.cursor_moved:interrupted_moves+=1
                    if interrupted_moves>=3:
                        mode='后台' if bg else '前台'
                        raise CoffeeInputBusy(f'{mode}点击暂停 · 鼠标或按键持续被占用，未补点 · 位置 {pixel}')
                    sample=(.12,.30,.50)[interrupted_moves]
                    if now>=notice_at or attempt.cursor_moved:
                        phase='定位后' if attempt.cursor_moved else '定位前'
                        core.log.info('点击复核 · %s%s，尚未按下，等待空闲后重新核对目标',phase,attempt.cursor_busy)
                        notice_at=now+3
                else:
                    if recoveries>=2:
                        issue='点击持续被打断，未按下鼠标'
                        break
                    recoveries+=1
                bg=self._entry_ready(pixel,entry_check,recovery_end,sample=sample,
                                     protected=opts['mouse_guard'])
                if bg is None:return False
                continue
            if vine and not bg and not current and not attempt.switched and not attempt.pressed:
                # The foreground overlay may cover the cursor just before focus transfers.
                if self.stop.wait(.12):raise core.AbortRequested('事务已停止')
                current=self.check()
            waited_for_focus=not self.background and self.last_background is True
            if (vine or coffee) and (attempt.switched or current!=bg or waited_for_focus):
                if attempt.pressed:
                    # The backend released in finally. Let the caller check the
                    # result, even if focus changed before the release.
                    height,width=physical_shape(self.dims)
                    if w.GetClientRect(self.h)!=(0,0,width,height):
                        raise core.AbortRequested('游戏窗口尺寸变化，已停止事务')
                    note('识别复核 · 切窗前已按下，核对结果，不重复操作')
                    return
                switching=True
                continue
            if not pixel:raise core.AbortRequested('交互中止',final=False)
            height,width=physical_shape(self.dims)
            if current!=bg:issue='游戏前后台切换'
            elif w.GetClientRect(self.h)!=(0,0,width,height):issue='游戏窗口尺寸变化'
            elif attempt.cursor_wait_timeout:issue='等待鼠标停止移动 10 秒超时，未继续'
            else:issue='点击时窗口或输入状态变化'
            break
        mode='后台' if bg else '前台'
        issue=issue or '窗口或输入状态变化'
        detail=f'{mode}点击暂停 · {issue} · 位置 {pixel} · 等待 {time.monotonic()-since:.2f} 秒'
        if vine and not attempt.pressed and issue.startswith('页面变化'):
            # A user's accidental click can move to a recognized game page
            # while we were waiting to click. Only the Vine state loop knows
            # how to verify and continue from that page, and this attempt did
            # not press, so let it re-read instead of ending the task.
            raise ResumablePageChange(issue+'，已取消旧页面点击')
        raise core.AbortRequested(detail,final=False)

    def key_down(self,key):
        if key.lower()!='space' or self.held is not None:
            raise core.BotError('工坊按键异常')
        bg=self.check()
        if bg:
            w.PostMessage(self.h,win32con.WM_KEYDOWN,32,0x390001)
        else:
            if down(32) or any(down(k) for k in (17,18,91,92)):
                raise core.AbortRequested('请先松开空格和修饰键',final=False)
            if w.GetForegroundWindow()!=self.h:
                raise core.AbortRequested('焦点变化，停止按键',final=False)
            send('Space',False)
        self.held=bg

    def key_up(self,key):
        mode,self.held=self.held,None
        if mode is True:
            if w.IsWindow(self.h) and self.owner[0]==win32process.GetWindowThreadProcessId(self.h):
                w.PostMessage(self.h,win32con.WM_KEYUP,32,0xC0390001)
        elif mode is False:
            send('Space',True)

    def press(self,key):
        self.key_down(key)
        try:
            for _ in range(4):
                self.stop.wait(.012)
                self.check()
        finally:self.key_up(key)

    def close(self):
        try:
            self.key_up('space')
            if (self.bg_clicked and w.GetForegroundWindow()!=self.h and self.owner[1]
                    and is_game(self.h,return_identity=True)==self.owner[1]
                    and self.owner[0]==win32process.GetWindowThreadProcessId(self.h)):
                w.PostMessage(self.h,win32con.WM_ACTIVATE,win32con.WA_INACTIVE,0)
        except w.error:
            logging.debug('Game window closed during cleanup')
        finally:
            if self.owns_capture:self.cam.close()

class Coffee(QObject):
    finished=Signal(str)
    event=Signal(str)
    preview=Signal(object)
    def __init__(self):
        super().__init__()
        self.name = '咖啡工坊'
        self.stop=threading.Event()
        self.thread=None
        self.ledger=None

    def start(self,background,plan=None,cursor_sync=True,*,mouse_guard=True):
        self.stop.clear()
        self.thread=threading.Thread(target=self.run,args=(background,plan,cursor_sync,mouse_guard),name='Coffee',daemon=True)
        self.thread.start()

    def run(self,background,plan=None,cursor_sync=True,mouse_guard=True):
        # Native WGC dispatches frame callbacks on pool threads. Give the
        # dedicated Vine worker an MTA without changing the UI or coffee STA.
        vine_task=isinstance(plan,VinePlan)
        apartment=(pythoncom.COINIT_MULTITHREADED if vine_task and threading.current_thread() is self.thread
                   else pythoncom.COINIT_APARTMENTTHREADED)
        try:pythoncom.CoInitializeEx(apartment)
        except pythoncom.com_error as exc:
            self.ledger=None
            self.finished.emit('事务停止 · 无法初始化采集线程 · '+str(exc))
            return
        handler=CoffeeLog(self.event.emit)
        old=core.log.level
        # Only the embedded coffee engine uses this callback. Standalone
        # spcoffee keeps its own hotkey when run without OK-SP.
        original_stop=core.esc_pressed
        core.esc_pressed=lambda: stop_requested(self.stop)
        core.log.addHandler(handler)
        core.log.setLevel(logging.INFO)
        message='事务已停止'
        capture=None
        try:
            # Keep the working backend across same-task retries. Each new
            # Bridge still starts with no input state or authorizing frame.
            if vine_task:capture=Capture(sticky_fallback=True)
            ledger=self.ledger
            vine_state={}
            cafe_state={}
            owner=None
            def attempt():
                nonlocal owner
                h=locate()
                if not h:raise core.BotError('请先还原游戏窗口')
                if read_only(h) and not (isinstance(plan,VinePlan) and plan.advice):
                    raise core.AbortRequested(PERMISSION)
                if not background:
                    self.event.emit("请在 5 秒内切回游戏")
                    for _ in range(100):
                        if self.stop.wait(.05):raise core.AbortRequested('事务已停止')
                        if w.GetForegroundWindow()==h:break
                cfg=core.load_config(CONFIG)
                # Coffee follows the global setting. Vine has its own cursor flag.
                sync=plan.cursor_sync if isinstance(plan,VinePlan) else cursor_sync
                bridge=Bridge(h,cfg,self.stop,background,self.preview.emit,cursor_sync=sync,
                              mouse_guard=mouse_guard,capture=capture)
                v=task=None
                try:
                    if owner is not None and owner!=(h,bridge.owner):
                        raise core.AbortRequested('游戏窗口发生变化，未将当前事务转交给其他窗口')
                    owner=(h,bridge.owner)
                    if ledger is not None and ledger.pending is not None:
                        raise core.AbortRequested('有待核对的空闲行程账单，未重复操作')
                    if vine_task:
                        bridge.vine_reader=Vision()
                        v=Vine(bridge,self.event.emit,plan,bridge.vine_reader)
                        v.ledger=ledger
                        if vine_state:
                            for key,value in vine_state.items():setattr(v,key,value)
                            deal=vine_state.get('deal_stage')
                            v.resume_keep=bool(v.started>v.done and
                                               (deal=='playing' or not deal and vine_state.get('round')))
                        return v.run()
                    # Only the coffee paths use the slower click cadence.
                    bridge.coffee_click=True
                    bot=CafeBot(cfg,retry_cursor=plan.retry_cursor if plan and not plan.daily_activity else None)
                    bot.screen=bot.input=bridge
                    task=Affairs(bridge,bot,self.event.emit,plan,Vision(),capture_hud=bridge.raw)
                    task.ledger=ledger
                    for name,value in cafe_state.items():setattr(task,name,value)
                    return task.run()
                finally:
                    if task is not None:
                        # Without a queue ledger these counters still belong to
                        # the current request, even if the capture is reopened.
                        for name in ('done','spent','coins','failures','consecutive_failures'):
                            value=getattr(task,name,None)
                            if type(value)==int:cafe_state[name]=value
                        # An observed account must still match on the next
                        # visible HUD, even when capture reopens in a menu.
                        uid=getattr(task,'_uid',None)
                        if type(uid) is str and uid:cafe_state['_uid']=uid
                    if v is not None:
                        try:
                            vine_state.clear()
                            for key in ('current_level','difficulty','owned','upgrades','played',
                                        'rhythm_runs','round','seen','used_cards','pending_draw',
                                        'marks','levels','pending_levels','last_play',
                                        'skipped_seals','unscored','pending_growth','read_levels',
                                        '_paired_ranks','_moon_openers',
                                        'started','done','spent','shop_entered','deal_stage','completed_result'):
                                if not hasattr(v,key):continue
                                value=getattr(v,key,None)
                                if isinstance(value,(set,dict)) or hasattr(value,'copy'):
                                    value=value.copy()
                                vine_state[key]=value
                        except Exception:pass
                    try:bridge.close()
                    except Exception: logging.exception('Coffee bridge close')
            budget=resilience.RetryBudget()
            pauses=resilience.PauseBackoff()
            while not self.stop.is_set():
                try:
                    message=attempt()
                    break
                except Exception as exc:
                    if isinstance(exc,core.BotError):
                        message=str(exc).replace('Esc','F8')
                    else:
                        message='事务停止 · '+str(exc)
                    if not resilience.should_retry(exc,self.stop):break
                    if ledger is not None and ledger.pending is not None:
                        message='空闲行程扣费结果待核对，未重复操作'
                        break
                    if resilience.recoverable(exc,self.stop) and not isinstance(exc,core.ConfigError):
                        delay=pauses.next(resilience.failure_site(exc) or type(exc),
                                          task='vine' if vine_task else 'coffee')
                        reason=resilience.failure_reason(exc)
                        notice=pauses.describe('红藤秘弈' if vine_task else '咖啡工坊',delay,reason)
                        self.event.emit(notice)
                        logging.warning('%s',notice)
                        if not resilience.wait_for_retry(self.stop,delay) or self.stop.is_set():
                            pauses.interrupt()
                            message='事务已停止'
                            break
                        pauses.recheck()
                        self.event.emit('自动继续事务 · 正在重新识别当前画面')
                        continue
                    if not budget.fail(exc):
                        message=resilience.retry_exhausted_message('事务',budget.max_attempts,exc)
                        logging.error('%s；同一位置连续 %d 次',message,budget.same_site)
                        self.event.emit(message)
                        break
                    if isinstance(exc,core.BotError):
                        logging.warning("Coffee task error; retrying in 1s: %s",
                                        resilience.failure_reason(exc))
                    else:
                        logging.exception("Coffee task error; retrying in 1s")
                    self.event.emit(resilience.retry_message(exc,'事务',TASK_RETRY_DELAY))
                    if not resilience.wait_for_retry(self.stop,TASK_RETRY_DELAY):
                        message='事务已停止'
                        break
                    self.event.emit(f'已等待 {TASK_RETRY_DELAY:g} 秒，自动继续事务')
        finally:
            try:
                core.esc_pressed=original_stop
                core.log.removeHandler(handler)
                core.log.setLevel(old)
                if capture is not None:
                    try:capture.close()
                    except Exception:logging.exception('Vine capture close')
            finally:
                pythoncom.CoUninitialize()
                self.ledger=None
                self.finished.emit(message)
