"""Cooldowns, foreground gestures and window-specific background input."""
import ctypes as c
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from typing import Callable
from mouse_guard import gesture as mouse_gesture
from viewport import client_point, physical_shape
import logging
import time
import threading
import win32api
import win32con as wc
import win32process
from screen import u, w, is_game

DEFAULTS=dict(background=True, talk=True, skip=False, combat_replay=False,
              auto_combat=False, assume_combat=False, combat_background=True, guard=True, dodge=True, dodge_ms=200, hold=1150,
              quest=False, navigate=True, quest_fight=False, onboarding=False,
              hotel=False, hotel_start=False, hotel_route=False, hotel_grapple=False, hotel_return=True, hotel_click_ms=100,
              hotel_level='', hotel_difficulty=0, hotel_team=0,
              hotel_mode='full', hotel_runs=90, hotel_free='manual',
              hotel_claim=False, hotel_budget=60, hotel_double=False, hotel_drops='',
              cursor_sync=True)


def normalize_story_settings(cfg):
    """Merge the old separate 跳过剧情 sub-switch into the renamed talk task.

    The task formerly called 推进对话 now means 跳过剧情 and owns all of its
    paths.  A legacy config with talk off + skip on must stay enabled; the
    hidden skip key must not keep overriding a user who turns the new switch off.
    """
    if cfg.get('skip') and not cfg.get('talk',True):cfg['talk']=True
    cfg['skip']=False
    return cfg
class Gate:
    def __init__(self):
        from resilience import PauseBackoff
        self.last=None
        self.hits=0
        self.until=0
        self.pending=0
        self.clicked=None
        self.retry_at=0
        self.repeats=0
        self.scope=None
        self.confirmed=self.candidate=None
        self.confirm_stamp=None
        self.confirm_pauses=PauseBackoff()

    def cancel_confirmation(self):
        self.pending=0
        self.hits=0
        self.confirmed=self.candidate=self.confirm_stamp=None
        self.confirm_pauses.reset()

    def story_pending(self,stamp,scope):
        if self.scope is not None and scope!=self.scope:
            self.cancel_confirmation()
        self.scope=scope
        if self.confirm_stamp is not None and not 0<=stamp-self.confirm_stamp<=1.35:
            self.cancel_confirmation()
        return self.pending>stamp or self.confirmed is not None

    def choose(self, seen, cfg, now, *, cursor_visible=False):
        key=(seen.action,seen.label)
        if (not cursor_visible and self.confirmed is None
                and (seen.action=='confirm' or seen.label=='剧情 · 等待游戏光标出现')):
            self.candidate=self.confirm_stamp=None
            self.hits=0
            return
        if self.confirmed is not None or self.candidate is not None:
            original=self.confirmed or self.candidate
            if (not cursor_visible or not original.same_dialog(seen)
                    or not 0<now-self.confirm_stamp<=1.35):
                self.cancel_confirmation()
                return
        if seen.action=='confirm':
            from vision import StoryConfirmation
            if (not cursor_visible or not isinstance(seen,StoryConfirmation) or not seen.rows
                    or (self.confirmed is None and self.pending<=now)
                    or not (cfg.get('skip') or cfg.get('talk'))):
                self.cancel_confirmation()
                return
            self.confirm_stamp=now
            self.candidate=self.candidate or seen
            if self.confirmed is not None and now<self.retry_at:
                # No observation during cooldown counts toward the new pair.
                self.hits=0
                return
        elif self.pending and seen.action!='skip' and seen.label!='等待跳过提示':
            self.cancel_confirmation()
        if not seen.action or not cursor_visible:
            self.hits=0
            return
        if self.last==key and (not seen.point or max(abs(a-b) for a,b in zip(self.point,seen.point)) < 45):
            self.hits+=1
        else:
            self.hits=1
        self.last,self.point=key,seen.point
        if now<self.until or self.hits<2 or (key==self.clicked and now<self.retry_at):
            return
        if seen.action=='space':
            return 'Space'
        if seen.action in ('skip','next','confirm'):
            return 'click'

    def wait_confirmation(self,seen,now):
        self.hits=0
        self.pending=0
        if self.candidate is not None and self.candidate.same_dialog(seen):
            self.confirmed=self.candidate
            self.confirm_stamp=now
            self.retry_at=now+self.confirm_pauses.next('confirm',now)
        else:self.cancel_confirmation()

    def record(self, seen, move, now):
        # A verified new page can proceed promptly. Re-clicking the same
        # control is slower to avoid double input during fade animations.
        self.until=now+(.08 if move=='click' else .16)
        key=(seen.action,seen.label)
        self.repeats=min(self.repeats+1,2) if key==self.clicked and now<self.retry_at+.7 else 0
        self.clicked=key
        delay=.48*(1+self.repeats) if seen.action in ('skip','confirm') else .32
        self.retry_at=now+delay
        self.hits=0
        if seen.action=='skip':
            self.cancel_confirmation()
            self.pending=now+4
        elif seen.action=='confirm':
            self.wait_confirmation(seen,now)

class Mouse(c.Structure):
    _fields_=[('x',c.c_long),('y',c.c_long),('data',c.c_ulong),('flags',c.c_ulong),('time',c.c_ulong),('extra',c.c_size_t)]
class Key(c.Structure):
    _fields_=[('vk',c.c_ushort),('scan',c.c_ushort),('flags',c.c_ulong),('time',c.c_ulong),('extra',c.c_size_t)]
class Event(c.Union):
    _fields_=[('mouse',Mouse),('key',Key)]
class Input(c.Structure):
    _fields_=[('kind',c.c_ulong),('event',Event)]

WHEEL={'scroll_down':-120,'scroll_up':120}
SETTINGS_KEYS=('settings_prev','settings_next')
SCANS={'settings_prev':0x10,'settings_next':0x12,'hotel_card':3,'menu':1,'todo':60,'F':33,'Space':57,'dodge':42,'walk':17,'near':17,'left':30,'right':32,'back':31}
VIRTUAL={'settings_prev':ord('Q'),'settings_next':ord('E'),'hotel_card':ord('2'),'menu':wc.VK_ESCAPE,'todo':wc.VK_F2,'F':ord('F'),'Space':wc.VK_SPACE,'dodge':wc.VK_SHIFT,
         'walk':87,'near':87,'left':65,'right':68,'back':83}
DURATION={'walk':.46,'near':.16,'left':.20,'right':.20,'back':.20}
# Only the verified team driver and the single-fight diagnostic can issue these.
for _key,_scan in zip('1234EQ',(2,3,4,5,0x12,0x10)):
    SCANS['trial_'+_key]=_scan
    VIRTUAL['trial_'+_key]=ord(_key)
SCANS['trial_holdE']=SCANS['trial_E']
VIRTUAL['trial_holdE']=VIRTUAL['trial_E']
DURATION['trial_holdE']=.52

# Script key names refer to the live game bindings. Resolve a binding only
# once at key-down, as a later profile switch must release the original key.
COMBO_KEYS={'W':'walk','A':'left','S':'back','D':'right','SPACE':'Space',
            'SHIFT':'dodge','F':'F',**{k:'trial_'+k for k in 'EQ1234'}}
COMBO_EDGES={'trial_down','trial_up','trial_mdown','trial_mup','trial_rdown','trial_rup'}


class ComboHolds:
    """Only the director which pressed an edge may release it.

    Keep the recipient and the key-up message from the instant of the press.
    A watchdog also lifts the edge if frame delivery stops during a hold.
    """
    def __init__(self):
        self._lock=threading.RLock()
        self._pending={}

    def release(self,label=None,expected=None):
        with self._lock:
            for key in tuple(self._pending) if label is None else (label,):
                item=self._pending.get(key)
                if item is None or expected is not None and expected is not item:continue
                h,owner,up,stop=item
                if same_target(h,owner):
                    try:w.PostMessage(h,*up)
                    except Exception:
                        log.exception('出招表松键失败')
                        continue
                self._pending.pop(key)
                stop.set()

    def press(self,label,h,owner,press,up,valid,span,attempt):
        stop=threading.Event()
        item=(h,owner,up,stop)
        def watch():
            try:
                while True:
                    remaining=deadline-time.monotonic()
                    if remaining<=0 or stop.wait(min(.04,remaining)) or not valid():break
            finally:self.release(label,item)
        with self._lock:
            if label in self._pending or not valid():return False
            w.PostMessage(h,*press)
            self._pending[label]=item
            if attempt is not None:attempt.pressed=True
            deadline=time.monotonic()+span
            try:threading.Thread(target=watch,daemon=True,name='combo-release').start()
            except Exception:
                self.release(label,item)
                raise
            return True


def _combo_edge(h,move,seen,cfg,allowed,shape,*,background):
    plan=cfg.get('team_rotation')
    holds=cfg.get('combo_holds')
    if (not isinstance(holds,ComboHolds) or seen.action!=move
            or not isinstance(plan,dict) or plan.get('roster') is not True
            or background and not background_combat(cfg)):
        return False
    edge,sep,key=move.partition(':')
    mouse=edge in ('trial_mdown','trial_mup','trial_rdown','trial_rup')
    if mouse and sep or not mouse and key not in COMBO_KEYS:return False
    label=('R' if edge.startswith('trial_r') else 'L') if mouse else key
    if edge.endswith('up'):
        # No matching down means no edge. Never release a player's own key.
        holds.release(label)
        return True
    span=cfg.get('combo_seconds',10.)
    if type(span) not in (float,int) or not 0<=span<=10:return False
    height,width=physical_shape(shape)
    attempt=cfg.get('attempt')
    if not allowed() or not is_game(h):return False
    owner=win32process.GetWindowThreadProcessId(h)
    def safe():
        return (allowed() and same_target(h,owner) and not w.IsIconic(h)
                and mode_matches(h,background,attempt) and not down(wc.VK_F8)
                and w.GetClientRect(h)==(0,0,width,height)
                and (background or not any(down(k) for k in (17,18,91,92))))
    if mouse:
        pos=((height//2)<<16)|(width//2)
        if label=='L':
            vk=wc.VK_LBUTTON
            press=(wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
            release=(wc.WM_LBUTTONUP,0,pos)
        else:
            vk=wc.VK_RBUTTON
            press=(wc.WM_RBUTTONDOWN,wc.MK_RBUTTON,pos)
            release=(wc.WM_RBUTTONUP,0,pos)
    else:
        binding=COMBO_KEYS[key]
        vk=VIRTUAL[binding]
        flags=(SCANS[binding]<<16)|1|(int(extended_key(vk))<<24)
        press=(wc.WM_KEYDOWN,vk,flags)
        release=(wc.WM_KEYUP,vk,flags|0xC0000000)
    if down(vk):return False
    return holds.press(label,h,owner,press,release,safe,max(.01,span),attempt)


def rotation_allowed(move,cfg):
    return (not str(move).startswith('trial_') or
            (cfg.get('verified_battle') and cfg.get('auto_combat')
             and (cfg.get('team_rotation') or cfg.get('weekly_trial'))
             and not cfg.get('hotel')
             and not any(cfg.get(k) for k in ('daily_nav','prepare_combat','managed_task'))))

COFFEE_SETTLE=.100
# Leave room for the 96 ms button press and scheduler jitter inside the 200 ms guard.
GUARDED_COFFEE_SETTLE=.065
COFFEE_PRESS=.096
STAY_PRESS=.096
CURSOR_STILL=.100
CURSOR_WAIT=10.
BACKGROUND_REFRESH_LIMIT=3
BACKGROUND_REFRESH_INTERVAL=.35
log=logging.getLogger('coffee_bot')

def stay_delay(cfg):
    if not cfg.get('stay_click'):return 0.
    return max(50,min(400,cfg.get('hotel_click_ms',100)))/1000


def duration(move,cfg,default):
    # A normal approach pulse stops short of the transition plane.
    if move=='walk' and cfg.get('hotel') and cfg.get('hotel_route') and cfg.get('hotel_cross'):return 1.08
    if move=='click' and cfg.get('stay_click'):return STAY_PRESS
    if move=='hotel_card':return .12
    if move=='click' and cfg.get('coffee_click'):return COFFEE_PRESS
    return cfg['hold']/1000 if move=='hold' else DURATION.get(move,default)
def extended_key(vk):
    return vk in (wc.VK_UP,wc.VK_DOWN,wc.VK_LEFT,wc.VK_RIGHT)

def card_key(point):
    # Only the verified columns can override the default middle shortcut.
    vk=VIRTUAL['hotel_card']
    if vk==ord('2') and point:
        from silver_match import CENTRES
        for left,_,right in CENTRES.values():
            if point==(2*left,444):return ord('1')
            if point==(2*right,444):return ord('3')
    return vk


def send(key,up,*,vk=None):
    if key in SCANS:
        scan=SCANS[key] if vk is None else win32api.MapVirtualKey(vk,0)
        flags=8 | (2 if up else 0) | int(extended_key(VIRTUAL[key] if vk is None else vk))
        inp=Input(1,Event(key=Key(0,scan,flags,0,0)))
    elif key=='lock_on':
        inp=Input(0,Event(mouse=Mouse(0,0,0,wc.MOUSEEVENTF_MIDDLEUP if up else wc.MOUSEEVENTF_MIDDLEDOWN,0,0)))
    elif key=='guard':
        inp=Input(0,Event(mouse=Mouse(0,0,0,16 if up else 8,0,0)))
    elif key in ('hold','click','attack'):
        inp=Input(0,Event(mouse=Mouse(0,0,0,4 if up else 2,0,0)))
    else:
        raise ValueError('未知操作')
    if u.SendInput(1,c.byref(inp),c.sizeof(Input))!=1:
        raise RuntimeError("系统拒绝输入，请检查助手与游戏权限是否一致")

def down(vk):
    return bool(u.GetAsyncKeyState(vk)&0x8000)

def background_combat(cfg):
    return bool(cfg and cfg.get('auto_combat') and cfg.get('background')
                and cfg.get('combat_background'))

def same_target(h,owner):
    try:
        return w.IsWindow(h) and win32process.GetWindowThreadProcessId(h)==owner
    except Exception:
        return False

def _attack_app_state(h,owner,active):
    # The client filters background mouse input by app state. Do not change
    # system focus or send WM_ACTIVATE. Real foreground activation takes over.
    fg=w.GetForegroundWindow()
    if fg==h or not same_target(h,owner):return False
    # An Alt+Tab popup can disappear between reading the foreground handle
    # and looking up its thread. Wait for a new frame, never guess the target.
    try:tid=win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
    except (OSError,win32api.error):return False
    if w.GetForegroundWindow()!=fg or not same_target(h,owner):return False
    w.PostMessage(h,wc.WM_ACTIVATEAPP,int(active),tid)
    return True


@contextmanager
def background_dropdown(h,valid):
    """Keep one UMG menu open across two separately guarded gestures."""
    if not valid() or not is_game(h) or w.GetForegroundWindow()==h:
        raise RuntimeError('战斗设置 · 后台窗口状态变化，已取消展开')
    owner=win32process.GetWindowThreadProcessId(h)
    if not valid() or not _attack_app_state(h,owner,True):
        raise RuntimeError('战斗设置 · 无法确认后台窗口')
    try:
        yield owner
    finally:
        _attack_app_state(h,owner,False)

class BasicAttack:
    """One held attack, released on HUD loss, intervention or focus change."""
    def __init__(self):
        self.held=None
        self.mouse_guard=False
        self.posted=None
        self.posted_covered=False
        self.hits=0
        self.lock=threading.RLock()
        self.last=self.last_combat=0.
        self.locked=None
        self.last_route=None
        self.resume_target=None
        self.refreshes=0
        self.refresh_at=0.
        self.defend_until=0.

    def end_battle(self):
        # A short HUD loss or focus change releases input but must never
        # toggle the target off when we resume the same fight.
        with self.lock:
            self.release()
            self.locked=None
            self.last_route=None

    def lock_on(self,h,owner,pos=None):
        if self.locked==(h,owner):return
        if pos is None:
            send('lock_on',False)
        else:
            if not same_target(h,owner):return
            w.PostMessage(h,wc.WM_MBUTTONDOWN,wc.MK_MBUTTON,pos)
        self.locked=(h,owner)
        try:
            time.sleep(.045)
        finally:
            if pos is None:send('lock_on',True)
            elif same_target(h,owner):w.PostMessage(h,wc.WM_MBUTTONUP,0,pos)

    def release(self):
        with self.lock:
            suspended=bool(self.defend_until)
            self.defend_until=0.
            self.resume_target=None
            self.hits=0
            self.refreshes=0
            self.refresh_at=0.
            if self.posted:
                h,owner,pos=self.posted
                covered=self.posted_covered
                self.posted=None
                self.posted_covered=False
                if same_target(h,owner):
                    try:
                        if not suspended:w.PostMessage(h,wc.WM_LBUTTONUP,0,pos)
                    finally:
                        if not covered:_attack_app_state(h,owner,False)
            if not self.held:return
            send('attack',True)
            self.held=None

    def watch(self):
        # The independent UI timer keeps polling even if the next WGC frame stalls.
        with self.lock:
            if not (self.held or self.posted):return
            if down(wc.VK_F8):
                self.release()
            elif self.held and self.held[0]!=w.GetForegroundWindow():
                self.release()
            elif self.held and not down(wc.VK_LBUTTON):
                # A physical click can release our foreground SendInput hold.
                # Don't send a second up or resume until fresh combat frames.
                self.held=None
                self.hits=0
            elif self.posted:
                h,owner,_=self.posted
                if not same_target(h,owner) or (w.GetForegroundWindow()==h)!=self.posted_covered or w.IsIconic(h):
                    self.release()
            if time.monotonic()-self.last>.32 and (self.posted or self.held):
                # A slow background capture must still lift the button. Retain
                # only the identity, never a press or a stale frame.
                target=self.posted if not self.posted_covered else None
                self.release()
                self.resume_target=target

    def sustain(self,h,bg,allowed,shape,cfg):
        """Bridge skill animations only for an existing hold on a live frame."""
        with self.lock:
            self.mouse_guard=bool(cfg and cfg.get('mouse_guard'))
            now=time.monotonic()
            if self.defend_until or now-self.last_combat>5 or down(wc.VK_ESCAPE):return False
            if bg or self.posted_covered:
                if not self.posted or not background_combat(cfg):return False
                ok=self._background(h,allowed,shape,covered=not bg)
            else:
                if not self.held or w.GetCursorInfo()[0]:return False
                ok=self._update(h,bg,allowed,shape)
            if ok:self.last=now
            return ok

    def update(self,h,bg,allowed,shape,cfg=None,*,retry=False,reaction=False):
        with self.lock:
            self.mouse_guard=bool(cfg and cfg.get('mouse_guard'))
            now=time.monotonic()
            if reaction:
                # Lift only our own press. Keep the background app notification
                # paired until release(), so the game still accepts the defense.
                if self.held:
                    self.release()
                if self.posted and not self.defend_until:
                    target,owner,pos=self.posted
                    if not same_target(target,owner):
                        self.release()
                        return False
                    w.PostMessage(target,wc.WM_LBUTTONUP,0,pos)
                self.defend_until=now+.12
                return False
            if bg and cfg and cfg.get('wait_repeat'):
                # Keep the button up while Guard checks whether to follow up.
                # Do not bypass the watchdog, or start a hold on this frame.
                return False
            if self.defend_until and now<self.defend_until:return False
            if not self.posted:self.defend_until=0.
            if retry and bg and self.posted and not self.posted_covered:
                # Preserve only the validated target. The ordinary resume
                # checks below still require the same HWND, owner and size.
                target=self.posted
                self.release()
                self.resume_target=target
            covered=(not bg and background_combat(cfg) and w.GetForegroundWindow()==h
                     and w.WindowFromPoint(w.GetCursorPos())!=h)
            route=(bg,covered)
            resume,self.resume_target=self.resume_target,None
            if (resume and bg and background_combat(cfg) and now-self.last_combat<.75
                    and resume[:2]==self.locked and resume[0]==h and same_target(*self.locked)):
                height,width=physical_shape(shape)
                center=((height//2)<<16)|(width//2)
                if resume[2]==center:self.hits=1
            # watch() or the worker may already have lifted the old button.
            # Only hand off on a newly confirmed combat frame for the same game.
            if self.last_route is not None and route!=self.last_route:
                self.release()
                self.last_route=None
                if (background_combat(cfg) and now-self.last_combat<.75 and self.locked
                        and self.locked[0]==h and same_target(*self.locked)):
                    self.hits=1
            self.last=self.last_combat=now
            if bg or covered:
                if self.held or not background_combat(cfg):
                    self.release()
                    return False
                ok=self._background(h,allowed,shape,covered=covered,fresh=True)
                if ok and retry and cfg and cfg.get('recover_hold'):
                    self.refreshes=BACKGROUND_REFRESH_LIMIT
            elif self.posted:
                self.release()
                return False
            else:
                ok=self._update(h,bg,allowed,shape)
            if ok:self.last_route=route
            return ok

    def _background(self,h,allowed,shape,covered=False,fresh=False):
        # A separate window message pair. Never move, activate or inject desktop input.
        def changed():
            return ((w.GetForegroundWindow()==h)!=covered or
                    (covered and (w.WindowFromPoint(w.GetCursorPos())==h or
                                  any(down(k) for k in (1,2,4,16,17,18,91,92)))))
        if (not allowed() or not is_game(h) or down(wc.VK_F8) or w.IsIconic(h) or changed()
                or (self.posted and self.posted_covered!=covered)):
            self.release()
            return False
        _,_,width,height=w.GetClientRect(h)
        owner=win32process.GetWindowThreadProcessId(h)
        pos=((height//2)<<16)|(width//2)
        if (height,width)!=physical_shape(shape) or (self.posted and self.posted!=(h,owner,pos)):
            self.release()
            return False
        def ready():
            return (allowed() and not down(wc.VK_F8) and same_target(h,owner)
                    and not w.IsIconic(h) and not changed()
                    and w.GetClientRect(h)==(0,0,width,height))
        if self.posted:
            if self.defend_until:
                # Only a fresh, validated HUD can resume. Never re-lock or
                # restart the attack from the key-up callback or a timer.
                if not fresh:return False
                with mouse_gesture(h,self.mouse_guard,foreground=covered):
                    if not ready():
                        self.release()
                        return False
                    w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
                self.defend_until=0.
                self.refresh_at=time.monotonic()
                self.refreshes=0
                return True
            # Posting a button-down doesn't confirm the game accepted it.
            # Retry only on confirmed battle frames, never during sustain.
            if fresh and not covered and self.refreshes<BACKGROUND_REFRESH_LIMIT:
                now=time.monotonic()
                if now-self.refresh_at>=BACKGROUND_REFRESH_INTERVAL:
                    with mouse_gesture(h,self.mouse_guard):
                        if not ready():
                            self.release()
                            return False
                        w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
                    self.refreshes+=1
                    self.refresh_at=now
            return True
        self.hits+=1
        if self.hits<2:return False
        if not allowed() or not same_target(h,owner) or changed() or w.IsIconic(h):
            self.release()
            return False
        notified=False
        try:
            if not covered:
                notified=_attack_app_state(h,owner,True)
                if not notified:return False
                time.sleep(.065)
                if not ready():return False
            with mouse_gesture(h,self.mouse_guard,foreground=covered):
                if self.mouse_guard and not ready():return False
                self.lock_on(h,owner,pos)
                if not ready():return False
                w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
                self.posted=(h,owner,pos)
                self.posted_covered=covered
            self.refreshes=0
            self.refresh_at=time.monotonic()
            return True
        finally:
            if not self.posted:
                self.hits=0
                if notified:_attack_app_state(h,owner,False)

    def _update(self,h,bg,allowed,shape):
        if (bg or not allowed() or not is_game(h) or down(wc.VK_F8) or
            any(down(k) for k in (2,4,16,17,18,91,92)) or w.GetForegroundWindow()!=h or w.IsIconic(h)):
            self.release()
            return False
        _,_,width,height=w.GetClientRect(h)
        identity=(h,win32process.GetWindowThreadProcessId(h),width,height)
        if (height,width)!=physical_shape(shape) or (self.held and identity!=self.held):
            self.release()
            return False
        if w.WindowFromPoint(w.GetCursorPos())!=h:
            self.release()
            return False
        if self.held:return True
        self.hits+=1
        if self.hits<2 or down(1) or not allowed():return False
        if w.GetForegroundWindow()!=h:return False
        with mouse_gesture(h,self.mouse_guard,foreground=True):
            if self.mouse_guard and (not allowed() or down(wc.VK_F8) or w.GetForegroundWindow()!=h
                    or w.WindowFromPoint(w.GetCursorPos())!=h or down(1) or down(4)):return False
            self.lock_on(h,identity[1])
            if (not allowed() or not same_target(h,identity[1]) or w.GetForegroundWindow()!=h or w.IsIconic(h)
                    or w.GetClientRect(h)!=(0,0,width,height) or w.WindowFromPoint(w.GetCursorPos())!=h
                    or any(down(k) for k in (wc.VK_F8,1,2,4,16,17,18,91,92))):
                self.release()
                return False
            send('attack',False)
            self.held=identity
        return True

@dataclass
class InputAttempt:
    """Focus can change before a press, or while its release is still owed."""
    switched:bool=False
    pressed:bool=False
    cursor_busy:str=''
    cursor_moved:bool=False
    cursor_restored:bool=False
    cursor_wait_timeout:bool=False
    # A conservative timing sample, recorded only for a complete, single-axis
    # key pulse. Loading time and the subsequent WGC wait are not movement.
    move_ms:float=0.
    before_press:Callable[[],bool]|None=None


def _check_before_press(attempt,h,ready,protection=None,active=None,*,foreground=False):
    """Recheck the hovered control without holding the physical mouse hook."""
    if not isinstance(attempt,InputAttempt) or attempt.before_press is None:return True
    guarded=active is not None and active()
    if protection is not None:protection.close()
    if not attempt.before_press() or not ready():return False
    if guarded:
        resumed=protection.enter_context(mouse_gesture(h,True,foreground=foreground))
        if not resumed() or not ready():return False
    return True


def _complete_move(attempt,started):
    if attempt is None or started is None:return
    elapsed=(time.perf_counter_ns()-started)/1e6
    if 10<=elapsed<=1500:attempt.move_ms=elapsed


def mode_matches(h,background,attempt):
    if (w.GetForegroundWindow()!=h)==background:
        # Alt+Tab can block foreground input before Windows changes focus.
        if background or attempt is None or not any(down(k) for k in (9,18,91,92)):
            return True
    if attempt is not None:attempt.switched=True
    return False


def wheel_delta(move,cfg):
    # The horizontal F2 strip moves only a few pixels per wheel notch.
    return WHEEL[move]*(10 if cfg.get('training_strip') else 1)

def post_wheel(h,move,x,y,safe,cfg):
    sx,sy=w.ClientToScreen(h,(x,y))
    if not safe():return False
    w.PostMessage(h,wc.WM_MOUSEMOVE,0,(y<<16)|x)
    if not safe():return False
    w.PostMessage(h,wc.WM_MOUSEWHEEL,(wheel_delta(move,cfg)&0xffff)<<16,((sy&0xffff)<<16)|(sx&0xffff))
    return True

def post_turn(h,move,seen,shape,cfg,safe,*,owner=None):
    if not seen.point:return False
    height,width=physical_shape(shape)
    x,_=client_point(shape,seen.point)
    cx,cy=width//2,height//2
    if not 0<=x<width or x==cx or (move=='turn_left')!=(x<cx):return False
    percent,gain=(42,2) if cfg.get('weekly_nav') else (11,.56)
    if cfg.get('quest') and cfg.get('navigate') and seen.action==move:percent,gain=4,.11
    if cfg.get('hotel'):percent,gain=(29,1.8) if cfg.get('hotel_route') else (4,.11)
    if cfg.get('hotel') and cfg.get('hotel_route') and cfg.get('hotel_search'):
        percent=41
    limit=width*percent//100
    dx=max(-limit,min(limit,round((x-cx)*gain)))
    if not dx or not safe():return False
    # Keep the two samples in different game ticks. A pair of back-to-back
    # moves can collapse into the same endpoint on every scan. As for held
    # attacks, only notify the background client, never activate its window.
    scoped=owner is not None and (cfg.get('hotel') or cfg.get('daily_nav'))
    if scoped and not _attack_app_state(h,owner,True):return False
    try:
        if scoped and not safe():return False
        w.PostMessage(h,wc.WM_MOUSEMOVE,0,(cy<<16)|cx)
        if scoped:time.sleep(.035)
        if not safe():return False
        w.PostMessage(h,wc.WM_MOUSEMOVE,0,(cy<<16)|(cx+dx))
        if scoped:
            time.sleep(.035)
            if not safe():return False
        return True
    finally:
        if scoped:_attack_app_state(h,owner,False)

def post_reframe(h,owner,press,release,pos,safe,attempt,*,mouse_guard=False):
    # Ask for a recenter while facing the direction of motion. This is
    # only an input attempt; later optical feedback must establish yaw.
    if not safe() or not _attack_app_state(h,owner,True):return False
    try:
        if not safe():return False
        started=time.perf_counter_ns()
        w.PostMessage(h,*press)
        try:
            if attempt is not None:attempt.pressed=True
            for _ in range(8):
                time.sleep(.02)
                if not safe():return False
            with mouse_gesture(h,mouse_guard):
                if mouse_guard and not safe():return False
                w.PostMessage(h,wc.WM_MBUTTONDOWN,wc.MK_MBUTTON,pos)
                try:
                    for _ in range(5):
                        time.sleep(.02)
                        if not safe():return False
                finally:
                    if same_target(h,owner):w.PostMessage(h,wc.WM_MBUTTONUP,0,pos)
        finally:
            if same_target(h,owner):w.PostMessage(h,*release)
            else:started=None
        if started is None or not safe():return False
        _complete_move(attempt,started)
        return True
    finally:
        _attack_app_state(h,owner,False)

def confined_camera(h,width,height):
    # Unreal's foreground camera pins the pointer to the centre and confines
    # it just inside the client. A topmost overlay can win the hit test there.
    if w.GetForegroundWindow()!=h or w.IsIconic(h):return False
    x,y=w.ClientToScreen(h,(0,0))
    rect=(c.c_long*4)()
    if not u.GetClipCursor(c.byref(rect)):return False
    return all(0<d<=3 for d in (rect[0]-x,rect[1]-y,x+width-rect[2],y+height-rect[3]))

def hotel_pause(move,seen,cfg):
    if move!='menu' or not all(cfg.get(k) for k in ('hotel','hotel_start','hotel_route')):return False
    from hotel_resume import PAUSE_LABEL
    if seen.action!=move:return False
    if seen.label==PAUSE_LABEL:return True
    from hotel_sprint import MODES,PAUSE_SPRINT
    return (seen.label==PAUSE_SPRINT and cfg.get('hotel_mode') in MODES
            and cfg.get('sprint_verified') is True and not cfg.get('hotel_claim'))

def captured_center(h,width,height):
    return (confined_camera(h,width,height) and
            w.GetCursorPos()==w.ClientToScreen(h,(width//2,height//2)))

def story_click(h,x,y,cfg,safe,*,background,target_exists=None):
    """One verified story control. Never sleep between cursor placement and press."""
    sync=not background or cfg.get('cursor_sync',True)
    attempt=cfg.get('attempt')
    foreground=w.GetForegroundWindow()
    goal=w.ClientToScreen(h,(x,y))
    pos=(y<<16)|x
    def idle():
        return not any(down(k) for k in (1,2,4,5,6,9,17,18,91,92))
    def ready():
        return (safe() and w.GetForegroundWindow()==foreground and idle()
                and time.monotonic()<cfg['story_deadline']
                and (background or w.WindowFromPoint(goal)==h))
    if not ready():return False
    with mouse_gesture(h,cfg.get('mouse_guard'),foreground=not background) as active:
        old=w.GetCursorPos() if sync else None
        # Without a hook, yield to a moving pointer before touching it. The
        # worker will read a new frame instead of chasing an obsolete target.
        if sync and not (active and active()):
            time.sleep(.016)
            if w.GetCursorPos()!=old:return False
        if not ready():return False
        moved=False
        try:
            if sync and old!=goal:
                win32api.SetCursorPos(goal)
                moved=True
                if attempt is not None:attempt.cursor_moved=True
            if background:w.PostMessage(h,wc.WM_MOUSEMOVE,0,pos)
            if not ready() or (sync and w.GetCursorPos()!=goal):return False
            if background:w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
            else:send('click',False)
            try:
                if attempt is not None:attempt.pressed=True
                time.sleep(.026)
            finally:
                if not background:send('click',True)
                elif target_exists():w.PostMessage(h,wc.WM_LBUTTONUP,0,pos)
            if background and moved:time.sleep(.008)
            if w.GetForegroundWindow()!=foreground:
                if attempt is not None:attempt.switched=True
                return False
            return safe()
        finally:
            if (moved and w.GetForegroundWindow()==foreground and idle()
                    and w.GetCursorPos()==goal):
                win32api.SetCursorPos(old)
                if attempt is not None:attempt.cursor_restored=w.GetCursorPos()==old


def perform(h, move, seen, cfg, allowed, shape):
    if not rotation_allowed(move,cfg):return False
    if move.partition(':')[0] in COMBO_EDGES:
        return _combo_edge(h,move,seen,cfg,allowed,shape,background=False)
    if move not in SCANS and move not in WHEEL and move not in ('click','hold','guard','attack','turn_left','turn_right'):
        return False
    if move=='todo' and not cfg.get('daily_nav'):return False
    if move=='menu' and not (cfg.get('prepare_combat') or cfg.get('vine_entry') or hotel_pause(move,seen,cfg)):return False
    if (move in WHEEL or move in SETTINGS_KEYS) and not cfg.get('prepare_combat'):return False
    height,width=physical_shape(shape)
    attempt=cfg.get('attempt')
    def safe():
        return (allowed() and mode_matches(h,False,attempt) and not down(0x77)
                and w.GetClientRect(h)==(0,0,width,height)
                and not any(down(k) for k in (17,18,91,92)))
    blocked=(2,VIRTUAL['dodge']) if move in ('guard','dodge') else (1,2,VIRTUAL['F'],VIRTUAL['Space'])
    if move in SETTINGS_KEYS:blocked+=(16,VIRTUAL['settings_next'],VIRTUAL['settings_prev'])
    if cfg.get('hotel') and move in ('walk','near','turn_left','turn_right','F') and not cfg.get('hotel_start'):
        return False
    if move=='hotel_card':
        if seen.action!=move or not all(cfg.get(k) for k in ('hotel','hotel_start','hotel_route')):return False
        blocked+=(49,50,51,52,16,VIRTUAL['hotel_card'])
    if cfg.get('hotel') and (move=='attack' or (cfg.get('verified_battle') and move in ('left','right'))):
        blocked+=(16,49,50,51,52,69,81)
    if move in DURATION or move in ('turn_left','turn_right','attack'):
        blocked+=tuple(VIRTUAL[k] for k in ('walk','left','back','right'))+(16,)
    if not safe() or not is_game(h) or any(down(k) for k in blocked):
        return False
    if move in ('turn_left','turn_right'):
        can_turn = (cfg.get('daily_nav') or cfg.get('quest') and cfg.get('navigate')
                    or cfg.get('hotel') and cfg.get('hotel_start'))
        if not (can_turn and seen.point and safe()):return False
        with mouse_gesture(h,cfg.get('mouse_guard'),foreground=True):
            if cfg.get('mouse_guard') and not safe():return False
            covered=w.WindowFromPoint(w.GetCursorPos())!=h
            if covered:
                if not cfg.get('allow_covered_input'):return False
                # Yaw can leave the pointer along the horizontal camera axis
                # under an overlay. Re-arm only this hotel's
                # foreground camera, never a freely moving desktop pointer.
                if (cfg.get('cursor_sync') and cfg.get('hotel') and cfg.get('hotel_route')
                        and confined_camera(h,width,height)):
                    cx,cy=w.ClientToScreen(h,(width//2,height//2))
                    px,py=w.GetCursorPos()
                    if py==cy and px!=cx and safe() and not any(down(k) for k in blocked):
                        win32api.SetCursorPos((cx,cy))
                if not (cfg.get('cursor_sync') and captured_center(h,width,height)):
                    return post_turn(h,move,seen,shape,cfg,safe)
            # Small relative yaw, followed by a fresh reading of the marker.
            if cfg.get('hotel') and cfg.get('hotel_route'):
                # Door targets are in 2560-wide coordinates. Recheck after a partial turn.
                limit=1040 if cfg.get('hotel_search') else 730
                dx=max(-limit,min(limit,round((seen.point[0]-1280)*1.8)))
            elif cfg.get('daily_nav') and cfg.get('weekly_nav'):
                # In the weekly arena the loop is a world object, not a HUD badge.
                dx=max(-1080,min(1080,round((seen.point[0]-1280)*2)))
            elif cfg.get('daily_nav'):
                # Reward badges sit on a HUD arc. A proportional partial turn
                # followed by another capture avoids dozens of tiny corrections.
                dx=max(-280,min(280,round((seen.point[0]-1280)*.56)))
            else:
                dx=max(-95,min(95,round((seen.point[0]-1280)*.11)))
            if (move=='turn_left')!=(dx<0):return False
            inp=Input(0,Event(mouse=Mouse(dx,0,0,1,0,0)))
            if covered and (not captured_center(h,width,height) or any(down(k) for k in blocked)):return False
            return safe() and u.SendInput(1,c.byref(inp),c.sizeof(Input))==1
    hotel_click=(move in ('click','hotel_card') and cfg.get('hotel') and cfg.get('hotel_route')
                 and not cfg.get('prepare_combat') and seen.label.startswith('希尔伯特旅馆 · '))
    with ExitStack() as protection:
        if move=="click" or move in WHEEL:
            x,y=client_point(shape,seen.point)
            if not (0<=x<width and 0<=y<height):return False
            if move=='click' and 'story_deadline' in cfg:
                return story_click(h,x,y,cfg,safe,background=False)
            pos=w.ClientToScreen(h,(x,y))
            if (cfg.get('allow_covered_input')
                    and safe() and w.WindowFromPoint(pos)!=h):
                # A topmost window can cover a focused game. Never click the desktop through it.
                owner=win32process.GetWindowThreadProcessId(h)
                def present():return same_target(h,owner)
                def ready():return safe() and present() and not w.IsIconic(h) and not any(down(k) for k in blocked)
                if move in WHEEL:
                    with mouse_gesture(h,cfg.get('mouse_guard'),foreground=True):
                        return post_wheel(h,move,x,y,ready,cfg)
                if cfg.get('cursor_sync') and (cfg.get('refresh') or cfg.get('stay_click') or cfg.get('mouse_guard')):
                    return cursor_message(h,x,y,(y<<16)|x,ready,present,cfg.get('refresh'),
                                          cfg.get('card_retry',False),attempt,coffee_retry=cfg.get('coffee_retry',False),
                                          stay_wait=stay_delay(cfg),mouse_guard=cfg.get('mouse_guard',False),foreground=True)
                return bool(cfg.get('cursor_sync')) and cursor_click(h,x,y,(y<<16)|x,ready,present,attempt)
            if not safe() or w.WindowFromPoint(pos)!=h:
                return False
            active=protection.enter_context(mouse_gesture(h,cfg.get('mouse_guard'),foreground=True))
            if cfg.get('mouse_guard') and (not safe() or w.WindowFromPoint(pos)!=h or down(1) or down(2)):return False
            win32api.SetCursorPos(pos)
            if move=='click' and cfg.get('coffee_click'):
                time.sleep(GUARDED_COFFEE_SETTLE if active and active() else COFFEE_SETTLE)
                if down(1) or down(2):return False
            else:
                time.sleep(.020 if hotel_click else .034)
            if not safe() or w.GetCursorPos()!=pos or w.WindowFromPoint(pos)!=h or down(1) or down(2):
                return False
            if move=='click' and not _check_before_press(
                    attempt,h,lambda:safe() and w.GetCursorPos()==pos and w.WindowFromPoint(pos)==h
                    and not down(1) and not down(2),protection,active,foreground=True):
                return False
            if move in WHEEL:
                inp=Input(0,Event(mouse=Mouse(0,0,wheel_delta(move,cfg)&0xffffffff,0x800,0,0)))
                return safe() and u.SendInput(1,c.byref(inp),c.sizeof(Input))==1
        if move in ("hold","guard","attack") and w.WindowFromPoint(w.GetCursorPos())!=h:
            if move=='guard' and seen.action==move and background_combat(cfg):
                return background_input(h,move,seen,cfg,safe,shape,covered_guard=True)
            return False
        if move in ('hold','guard','attack'):
            protection.enter_context(mouse_gesture(h,cfg.get('mouse_guard'),foreground=True))
            if cfg.get('mouse_guard') and (w.WindowFromPoint(w.GetCursorPos())!=h or any(down(k) for k in blocked)):return False
        if not safe():
            return False
        # Snapshot the same key for both edges, even across a binding change.
        key_args={'vk':card_key(seen.point)} if move=='hotel_card' else {}
        send(move,False,**key_args)
        try:
            if attempt is not None:attempt.pressed=True
            if move in ('hold','attack'):protection.close()
            until=time.monotonic()+duration(move,cfg,.040 if hotel_click else .058)
            while time.monotonic()<until:
                if not safe():
                    return False
                time.sleep(.012)
        finally:
            send(move,True,**key_args)
    if cfg.get('stay_click'):time.sleep(stay_delay(cfg))
    return True


def protected_click(h,x,y,pos,safe,target_exists,idle,attempt,*,foreground=False,stay=False):
    """None means protection was unavailable before any cursor change."""
    goal=w.ClientToScreen(h,(x,y))
    with ExitStack() as protection:
        active=protection.enter_context(mouse_gesture(h,True,foreground=foreground))
        if not active():return None
        if not safe() or not idle():return False
        old=w.GetCursorPos()
        try:
            win32api.SetCursorPos(goal)
            if attempt is not None:attempt.cursor_moved=True
            if not safe():return False
            w.PostMessage(h,wc.WM_MOUSEMOVE,0,pos)
            time.sleep(.035)
            if not (active() and safe() and idle() and w.GetCursorPos()==goal):return False
            if not _check_before_press(attempt,h,lambda:safe() and idle() and w.GetCursorPos()==goal,
                                      protection,active,foreground=foreground):return False
            w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
            try:
                if attempt is not None:attempt.pressed=True
                time.sleep(STAY_PRESS if stay else .040)
            finally:
                if target_exists():w.PostMessage(h,wc.WM_LBUTTONUP,0,pos)
            # Background menu presses need time at the target *after* UP.
            # 35 + 96 + 50 ms leaves headroom under the 200 ms mouse guard.
            time.sleep(.050 if stay else .035)
            return safe()
        finally:
            if (w.GetForegroundWindow()==h)==foreground and w.GetCursorPos()==goal and idle():
                win32api.SetCursorPos(old)
                if attempt is not None:attempt.cursor_restored=w.GetCursorPos()==old


def cursor_message(h,x,y,pos,safe,target_exists,refresh,card_retry=False,attempt=None,coffee_retry=False,*,stay_wait=0.,mouse_guard=False,foreground=False):
    """Keep the short card gesture separate from the slower coffee menu retry."""
    settle=COFFEE_SETTLE if coffee_retry else .065 if card_retry or stay_wait else .025
    idle=lambda: not any(down(k) for k in (1,2,4,5,6,17,18,91,92))
    # Guarded coffee retries return to the bridge for a bounded wait and
    # fresh button checks. Never continue moving a cursor the user took over.
    guarded=coffee_retry and attempt is not None
    def idle_at(point):
        moved=w.GetCursorPos()!=point
        if not moved and idle():return True
        if guarded:attempt.cursor_busy='鼠标移动' if moved else '按键占用'
        return False
    alignments=0
    quiet=.100 if coffee_retry else .030
    waiting=False
    wait_ticks=0
    max_wait_ticks=round(CURSOR_WAIT/CURSOR_STILL)
    def wait_still():
        nonlocal wait_ticks
        if wait_ticks==0:
            log.info('点击复核 · 后台点击暂停，等待鼠标停止移动 0.1 秒后继续（最多 10 秒）')
        while safe() and wait_ticks<max_wait_ticks:
            before=w.GetCursorPos()
            time.sleep(CURSOR_STILL)
            wait_ticks+=1
            if w.GetCursorPos()==before and idle():
                log.info('点击复核 · 鼠标已停止 0.1 秒，继续原点击')
                return before
        if wait_ticks>=max_wait_ticks and safe() and attempt is not None:
            attempt.cursor_wait_timeout=True
        return None
    # A transient cursor/input busy state must wait and resume, not abort the
    # task. Monitor for up to 10 seconds, resuming after 0.1 seconds of quiet.
    while safe():
        if mouse_guard:
            if not idle():
                if guarded:
                    attempt.cursor_busy='按键占用'
                    return False
                if wait_still() is None:return False
                continue
            if refresh and not refresh():return False
            if not safe():return False
            if not idle():continue
            stay=bool(stay_wait and not foreground)
            sent=protected_click(h,x,y,pos,safe,target_exists,idle,attempt,foreground=foreground,stay=stay)
            if sent is not None:
                if sent and stay_wait:time.sleep(max(0.,stay_wait-(.050 if stay else 0.)))
                return sent
            mouse_guard=False
        if waiting:
            old=wait_still()
            if old is None:return False
        else:
            old=w.GetCursorPos()
            time.sleep(quiet)
            quiet=.120 if coffee_retry else .100
        if not idle_at(old):
            if guarded:return False
            waiting=True
            continue
        if not safe():return False
        if refresh and not refresh():return False
        if not safe():return False
        if not idle_at(old):
            if guarded:return False
            waiting=True
            continue
        goal=w.ClientToScreen(h,(x,y))
        try:
            win32api.SetCursorPos(goal)
            if attempt is not None:attempt.cursor_moved=True
            # SetCursorPos alone does not update Unreal's UMG pointer state.
            if safe():w.PostMessage(h,wc.WM_MOUSEMOVE,0,pos)
            time.sleep(settle)
            if not idle_at(goal):
                if coffee_retry:return False
                if stay_wait:
                    # No down was sent. Recheck the button after idle before
                    # trying to align again, even when the queue is checkpointed.
                    alignments+=1
                    if alignments>=3:
                        if attempt is not None:attempt.cursor_busy='鼠标连续三次偏离按钮'
                        return False
                waiting=True
                continue
            if not safe():return False
            if not _check_before_press(attempt,h,lambda:safe() and idle_at(goal)):return False
            w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
            try:
                if attempt is not None:attempt.pressed=True
                time.sleep(STAY_PRESS if stay_wait else COFFEE_PRESS if coffee_retry else settle)
            finally:
                if target_exists():w.PostMessage(h,wc.WM_LBUTTONUP,0,pos)
            # Keep the verified pointer in place while Unreal consumes mouse-up.
            time.sleep(stay_wait or (COFFEE_SETTLE if coffee_retry else .020))
            return safe()
        finally:
            # Never pull the cursor back out from under the user. A game that
            # grabbed it is handled by the still-cursor monitor, not by a wait here.
            if ((w.GetForegroundWindow()==h)==foreground and not (attempt and attempt.switched)
                    and w.GetCursorPos()==goal and idle()):
                win32api.SetCursorPos(old)
                if attempt is not None and (card_retry or stay_wait):
                    attempt.cursor_restored=w.GetCursorPos()==old
    return False


def cursor_click(h,x,y,pos,safe,target_exists,attempt=None):
    """Move the real cursor, click through window messages, then put it back.

    Unreal reads the real cursor for UMG buttons, so a plain WM_LBUTTONDOWN
    misses them. This follows ok-script's GenshinInteraction.do_click: one
    SetCursorPos, one WM_MOUSEMOVE, DOWN/UP, then restore. There is no idle
    wait and no retry loop, so a game that keeps pulling the cursor back can
    never trap the caller here.
    """
    if not safe():return False
    foreground=w.GetForegroundWindow()
    old=w.GetCursorPos()
    goal=w.ClientToScreen(h,(x,y))
    try:
        win32api.SetCursorPos(goal)
        time.sleep(.001)
        if not safe():return False
        w.PostMessage(h,wc.WM_MOUSEMOVE,0,pos)
        time.sleep(.025)
        if not safe():return False
        w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
        try:
            if attempt is not None:attempt.pressed=True
            time.sleep(.020)
        finally:
            if target_exists():w.PostMessage(h,wc.WM_LBUTTONUP,0,pos)
        time.sleep(.020)
        return safe()
    finally:
        if (w.GetForegroundWindow()==foreground and w.GetCursorPos() in (goal,old)
                and not down(1) and not down(2)):
            win32api.SetCursorPos(old)


def background_input(h, move, seen, cfg, allowed, shape, *, covered_guard=False):
    """Button messages target only the game. Cursor positioning is explicit opt-in."""
    if not rotation_allowed(move,cfg):return False
    if covered_guard and (move!='guard' or seen.action!=move or not background_combat(cfg)):
        return False
    if move.partition(':')[0] in COMBO_EDGES:
        if covered_guard:return False
        return _combo_edge(h,move,seen,cfg,allowed,shape,background=True)
    daily=cfg.get('daily_nav') and cfg.get('prepare_combat')
    setup=cfg.get('prepare_combat') and background_combat(cfg)
    hotel=cfg.get('hotel') and not setup
    if move=='menu' and not (daily or setup or cfg.get('vine_entry') or hotel_pause(move,seen,cfg)):return False
    if move=='todo' and not daily:return False
    if (move in WHEEL or cfg.get('prepare_combat')) and not (daily or setup):return False
    if move in SETTINGS_KEYS and not (daily or setup):return False
    if setup and move not in ('menu','click',*WHEEL,*SETTINGS_KEYS):return False
    if move=='hotel_card' and not hotel:return False
    if hotel:
        if seen.action!=move or not seen.label.startswith('希尔伯特旅馆 · '):return False
        if move not in ('attack','guard','dodge'):
            if not cfg.get('hotel_start'):return False
            if move in ('hotel_card','click','back','left','right'):
                if not cfg.get('hotel_route'):return False
            elif move not in ('walk','near','F','turn_left','turn_right','menu'):return False
    if move=='attack' and not (cfg.get('verified_battle') and
                              (hotel or cfg.get('quest') and cfg.get('quest_fight'))):return False
    if move in ('guard','dodge'):
        if not cfg.get(move) or not cfg.get('combat_background'):return False
        if not cfg.get('verified_battle') and not background_combat(cfg):return False
    if not cfg.get('background') or not is_game(h) or not allowed():
        return False
    owner=win32process.GetWindowThreadProcessId(h)
    attempt=cfg.get('attempt')
    if attempt is not None and hotel:attempt.move_ms=0.
    def target_exists():
        return same_target(h,owner)
    def safe():
        return (allowed() and target_exists() and not w.IsIconic(h)
                and mode_matches(h,not covered_guard,attempt) and not down(wc.VK_F8)
                and w.GetClientRect(h)==(0,0,width,height))
    height,width=physical_shape(shape)
    if not safe():
        return False
    if (daily or setup) and move in WHEEL:
        x,y=client_point(shape,seen.point)
        if not (0<=x<width and 0<=y<height):return False
        with mouse_gesture(h,cfg.get('mouse_guard')):
            return post_wheel(h,move,x,y,safe,cfg)
    quest_turn=cfg.get('quest') and cfg.get('navigate') and seen.action==move
    if (daily or hotel or quest_turn) and move in ('turn_left','turn_right'):
        with mouse_gesture(h,cfg.get('mouse_guard')):
            return post_turn(h,move,seen,shape,cfg,safe,owner=owner)
    if move in VIRTUAL:
        vk=card_key(seen.point) if move=='hotel_card' else VIRTUAL[move]
        flags=(win32api.MapVirtualKey(vk,0)<<16)|1|(int(extended_key(vk))<<24)
        press=(wc.WM_KEYDOWN,vk,flags)
        release=(wc.WM_KEYUP,vk,flags|0xC0000000)
    elif move=='guard':
        pos=((height//2)<<16)|(width//2)
        held=wc.MK_LBUTTON if cfg.get('holding_attack') else 0
        press=(wc.WM_RBUTTONDOWN,wc.MK_RBUTTON|held,pos)
        release=(wc.WM_RBUTTONUP,held,pos)
    elif move in ('click','hold','attack'):
        # Grabbing uses the existing aim. Story buttons use client coordinates.
        x,y=seen.point if move=='click' else (1280,720)
        x,y=client_point(shape,(x,y))
        if not (0<=x<width and 0<=y<height):
            return False
        pos=(y<<16)|x
        press=(wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
        release=(wc.WM_LBUTTONUP,0,pos)
        if move=='click':
            if 'story_deadline' in cfg:
                return story_click(h,x,y,cfg,safe,background=True,target_exists=target_exists)
            # Even a posted WA_ACTIVE can cause this client to take focus.
            if not safe():return False
            if (cfg.get('cursor_sync',True) and
                    ((daily and (cfg.get('hotel_button') or cfg.get('daily_button')) and cfg.get('refresh')) or
                     (cfg.get('coffee_entry') and cfg.get('coffee_click') and cfg.get('refresh')) or
                     (cfg.get('vine_button') and cfg.get('refresh')) or
                     (hotel and cfg.get('hotel_route') and
                      (not cfg.get('hotel_claim') or cfg.get('refresh') or
                       not seen.label.startswith('希尔伯特旅馆 · 住宿激励 · 领取'))))):
                # The same client that filters mouse attacks also drops the
                # daily and hotel menu presses while its app state is inactive.
                paired=daily and cfg.get('dropdown_owner') is not None
                if paired:
                    if cfg['dropdown_owner']!=owner:return False
                elif not _attack_app_state(h,owner,True):return False
                try:
                    time.sleep(.18)
                    if not safe():return False
                    return cursor_message(h,x,y,pos,safe,target_exists,cfg.get('refresh'),
                                          True,attempt,coffee_retry=bool(cfg.get('coffee_entry') or cfg.get('vine_button')),
                                          stay_wait=stay_delay(cfg),mouse_guard=cfg.get('mouse_guard',False))
                finally:
                    if not paired:_attack_app_state(h,owner,False)
            if (daily and cfg.get('hotel_button') or cfg.get('vine_button')) and not cfg.get('cursor_sync',True):
                if not cfg.get('refresh') or not cfg['refresh']() or not safe():return False
            if daily and cfg.get('weekly_nav') and cfg.get('weekly_confirm'):
                # Recheck the weekly trial menu after the cursor settles.
                check=cfg['weekly_confirm']
                if not cfg.get('cursor_sync',True):
                    if not check() or not safe():return False
                else:
                    for retry in range(3):
                        if retry:time.sleep(.7)
                        if not safe() or not _attack_app_state(h,owner,True):return False
                        gesture=attempt if attempt is not None else InputAttempt()
                        gesture.cursor_busy=''
                        try:
                            time.sleep(.22)
                            ok=cursor_message(h,x,y,pos,safe,target_exists,check,
                                              attempt=gesture,coffee_retry=True,mouse_guard=cfg.get('mouse_guard',False))
                        finally:
                            if w.GetForegroundWindow()!=h:_attack_app_state(h,owner,False)
                        # Never replay a press, even if the window changed on release.
                        if ok or gesture.pressed or not gesture.cursor_busy:return ok
                    return False
            # Unreal reads the real cursor for UMG buttons, so a message-only
            # click misses cards, buttons and menus. Verified retries keep the
            # guarded path that re-reads the screen before pressing.
            if cfg.get('cursor_sync',True):
                if cfg.get('refresh') or cfg.get('card_retry') or cfg.get('coffee_retry') or cfg.get('stay_click') or cfg.get('mouse_guard'):
                    return cursor_message(h,x,y,pos,safe,target_exists,cfg.get('refresh'),
                                          cfg.get('card_retry',False),attempt,
                                          coffee_retry=cfg.get('coffee_retry',False),stay_wait=stay_delay(cfg),
                                          mouse_guard=cfg.get('mouse_guard',False))
                return cursor_click(h,x,y,pos,safe,target_exists,attempt)
    else:
        return False
    if not safe():
        return False
    if hotel and cfg.get('hotel_reframe'):
        # Recentring is only part of a freshly verified search, never a
        # normal retreat from a threshold or a combat sidestep.
        if not ((move in ('left','right') and seen.label=='希尔伯特旅馆 · 侧移寻找门标')
                or (move=='back' and seen.label=='希尔伯特旅馆 · 后撤重置视角寻找门标')):
            return False
        return post_reframe(h,owner,press,release,((height//2)<<16)|(width//2),safe,attempt,mouse_guard=cfg.get('mouse_guard'))
    if (move in ('left','right') and daily and cfg.get('weekly_nav')
            and cfg.get('weekly_reframe') and seen.label=='每日任务'):
        return post_reframe(h,owner,press,release,((height//2)<<16)|(width//2),safe,attempt,mouse_guard=cfg.get('mouse_guard'))
    with ExitStack() as protection:
        if move in ('click','guard','attack','hold'):
            active=protection.enter_context(mouse_gesture(h,cfg.get('mouse_guard'),foreground=covered_guard))
            if not safe():return False
            if move=='click':
                w.PostMessage(h,wc.WM_MOUSEMOVE,0,pos)
                if cfg.get('coffee_click'):
                    time.sleep(GUARDED_COFFEE_SETTLE if active and active() else COFFEE_SETTLE)
                else:
                    time.sleep(.065 if cfg.get('card_retry') else .035)
                if not safe():return False
                if not _check_before_press(attempt,h,safe,protection,active):return False
        side_release=None
        started=time.perf_counter_ns() if hotel and move in ('left','right','back','walk') else None
        w.PostMessage(h,*press)
        try:
            if attempt is not None:attempt.pressed=True
            if move in ('attack','hold'):protection.close()
            delay=duration(move,cfg,.085)
            if hotel and move in ('left','right') and seen.label=='希尔伯特旅馆 · 住宿激励 · 侧移对准宝箱':
                delay=min(.24,max(.045,abs(seen.point[0]-1170)/2000))
            if daily and move in ('left','right') and seen.point:
                delay=min(delay,max(.065,abs(seen.point[0]-1280)/2800))
            if (hotel and move=='walk' and seen.point and not cfg.get('hotel_cross')
                    and seen.label.startswith('希尔伯特旅馆 · 走向') and seen.label.endswith('门')):
                if seen.point[1]>=410:delay=.92
                elif seen.point[1]>=300:delay=.68
                elif seen.point[1]<180 and 880<=seen.point[0]<=1220:delay=1.20
                elif seen.point[1]<180 and 800<=seen.point[0]<890:delay=.76
            if (hotel and move=='walk' and cfg.get('hotel_route') and not cfg.get('hotel_cross')
                    and seen.label=='希尔伯特旅馆 · 短步绕过立柱复核门标'):
                delay=.27
            shop_left=hotel and move=='walk' and seen.label=='希尔伯特旅馆 · 向左斜穿补给商店门槛'
            diagonal=(hotel and move=='walk' and cfg.get('hotel_route') and cfg.get('hotel_diagonal')
                      and seen.point and 190<seen.point[0]<(890 if shop_left else 782))
            right_entry=(hotel and move=='walk' and cfg.get('hotel_route') and seen.point
                         and seen.label=='希尔伯特旅馆 · 向右斜穿金色门槛'
                         and 1110<seen.point[0]<=1520 and seen.point[1]==160)
            if diagonal or right_entry:
                started=None
                if not safe():return False
                vk=VIRTUAL['right' if right_entry else 'left']
                flags=(win32api.MapVirtualKey(vk,0)<<16)|1|(int(extended_key(vk))<<24)
                w.PostMessage(h,wc.WM_KEYDOWN,vk,flags)
                side_release=(wc.WM_KEYUP,vk,flags|0xC0000000)
                if right_entry:
                    delay=1.05
                    side_until=time.monotonic()+(seen.point[0]-1010)/2750
                elif shop_left:
                    delay=1.05
                    side_until=time.monotonic()+(1010-seen.point[0])/2000
                else:
                    side_until=time.monotonic()+min(delay,max(.13,(1000-seen.point[0])/1450))
            if hotel and move in ('left','right') and seen.point:
                # Signed alignment error on the 2560 canvas. A full strafe close
                # to the threshold overshoots the opening and hits the door leaf.
                error=abs(seen.point[0]-1280)
                if seen.label=='希尔伯特旅馆 · 住宿激励 · 侧移对准宝箱':
                    delay=min(delay,max(.055,abs(seen.point[0]-1170)/2300))
                if error and seen.label.startswith('希尔伯特旅馆 · 侧移对准'):
                    delay=min(delay,max(.055,error/2300))
                    if seen.point[1]<270:
                        delay=min(.10,max(.025,error/6100))
                        if seen.point[1]<200:
                            delay=min(.052,max(.016,error/12500))
                    if seen.point[1]>=410 and error>=230 and seen.label.endswith('门'):
                        delay=min(.41,error/1230)
            until=time.monotonic()+delay
            while time.monotonic()<until:
                if not safe():
                    return False
                if side_release and time.monotonic()>=side_until:
                    w.PostMessage(h,*side_release)
                    side_release=None
                time.sleep(.012)
        finally:
            if target_exists():
                try:
                    if side_release:w.PostMessage(h,*side_release)
                finally:
                    w.PostMessage(h,*release)
            else:started=None
        _complete_move(attempt,started)
    if cfg.get('stay_click'):time.sleep(stay_delay(cfg))
    return True
