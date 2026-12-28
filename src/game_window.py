"""Resize a verified game window to 16:9 without activating it."""
import re
import threading
import time

import screen
SIZES = ((3840, 2160), (2560, 1440), (1920, 1080), (1600, 900), (1280, 720))
MIN_WIDTH, MIN_HEIGHT = 1280, 720

def _requested(text):
    if not isinstance(text, str):
        return None
    match = re.fullmatch(r'([1-9]\d{2,4})x([1-9]\d{2,4})', text.strip())
    if not match:
        return None
    width, height = map(int, match.groups())
    if width < MIN_WIDTH or height < MIN_HEIGHT or width * 9 != height * 16:
        return None
    return width, height

def _valid(valid):
    try:
        return bool(valid())
    except Exception:
        return False

def resize_game(h, *, requested='', valid=lambda: True):
    if not _valid(valid):
        return 'cancelled'
    if not h:
        return 'unavailable'
    try:
        identity = screen.is_game(h, return_identity=True)
    except Exception:
        return 'unavailable'
    if not identity:
        return 'unavailable'
    try:
        style = screen.w.GetWindowLong(h, screen.win32con.GWL_STYLE)
        if (style & (screen.win32con.WS_MINIMIZE | screen.win32con.WS_MAXIMIZE)
                or not (style & screen.win32con.WS_CAPTION)):
            return 'unavailable'
        client = screen.w.GetClientRect(h)
        client_width, client_height = client[2] - client[0], client[3] - client[1]
        if client_width <= 0 or client_height <= 0:
            return 'unavailable'
        already = (client_width >= MIN_WIDTH and client_height >= MIN_HEIGHT
                   and abs(client_width * 9 - client_height * 16) <= 9)
        wanted = _requested(requested)
        if already and (not wanted or wanted == (client_width, client_height)):
            return 'unchanged'
        outer = screen.w.GetWindowRect(h)
        outer_width, outer_height = outer[2] - outer[0], outer[3] - outer[1]
        if outer_width <= 0 or outer_height <= 0:
            return 'unavailable'
        monitor = screen.win32api.MonitorFromWindow(
            h, screen.win32con.MONITOR_DEFAULTTONEAREST)
        if not monitor:
            return 'unavailable'
        info = screen.win32api.GetMonitorInfo(monitor)
        if not isinstance(info, dict) or not info.get('Work'):
            return 'unavailable'
        work, monitor_box = info['Work'], info.get('Monitor')
        if monitor_box and (outer[0] <= monitor_box[0] and outer[1] <= monitor_box[1]
                            and outer[2] >= monitor_box[2] and outer[3] >= monitor_box[3]):
            return 'unavailable'
        work_width, work_height = work[2] - work[0], work[3] - work[1]
        if work_width <= 0 or work_height <= 0:
            return 'unavailable'
        frame_width = max(0, outer_width - client_width)
        frame_height = max(0, outer_height - client_height)
        fits = lambda size: (size[0] + frame_width <= work_width
                             and size[1] + frame_height <= work_height)
        if wanted and fits(wanted):
            target = wanted
        elif already:
            return 'unchanged'
        else:
            available = [size for size in SIZES if fits(size)]
            if not available:
                return 'unavailable'
            smaller = [size for size in available
                       if size[0] <= client_width and size[1] <= client_height]
            target = smaller[0] if smaller else available[-1]
        if target == (client_width, client_height):
            return 'unchanged'
        outer_width, outer_height = target[0] + frame_width, target[1] + frame_height
        x = min(max(outer[0], work[0]), work[2] - outer_width)
        y = min(max(outer[1], work[1]), work[3] - outer_height)
    except Exception:
        return 'unavailable'
    try:
        if screen.read_only(h):
            return 'unavailable'
        if not _valid(valid):
            return 'cancelled'
        if (screen.is_game(h, return_identity=True) != identity
                or screen.w.GetClientRect(h) != client):
            return 'cancelled'
    except Exception:
        return 'unavailable'
    try:
        delivered = screen.w.SetWindowPos(
            h, 0, x, y, outer_width, outer_height,
            screen.win32con.SWP_NOZORDER | screen.win32con.SWP_NOACTIVATE
            | screen.win32con.SWP_NOOWNERZORDER | screen.win32con.SWP_ASYNCWINDOWPOS)
    except Exception:
        return 'unavailable'
    return 'unavailable' if delivered is False or delivered == 0 else 'resized'


class WindowGuard:
    """Discard the old capture size while an asynchronous resize settles."""
    def __init__(self,notify,enabled=True,*,active=lambda:True):
        self.notify=notify
        self.enabled=enabled
        self.active=active
        self.requested=''
        self.lock=threading.Lock()
        self.previous=None
        self.retry_after=0.
        self.attempts=0
        self.pending=None
        self.verified=None

    def __call__(self,h,width,height):
        if not self.enabled or not self.active():return False
        request=self.requested
        dims=(width,height)
        wanted=_requested(request)
        correct=(width>=MIN_WIDTH and height>=MIN_HEIGHT and abs(width*9-height*16)<=9)
        if correct and not self.pending and not self.previous and (not wanted or dims==wanted):
            return False
        # Both the window monitor and task captures can see the change first.
        if not self.lock.acquire(blocking=False):return True
        try:
            if correct and not self.pending and (not wanted or dims==wanted):
                # A user correction ends the previous sequence of two failed attempts.
                self.previous=None
                self.attempts=0
                return False
            ident=screen.is_game(h,return_identity=True)
            if not ident:return False
            now=time.monotonic()
            key=(ident,request,dims)
            if self.pending and self.pending[:2]==key[:2] and correct and key!=self.pending:
                self.notify(f'游戏窗口已调整为 {width}×{height} · 16:9')
                self.pending=None
                self.verified=key
                self.previous=None
                return False
            if self.verified==key and correct:return False
            if key!=self.previous:
                self.attempts=0
                self.previous=key
                self.verified=None
                self.pending=None
            if self.attempts>=2 and now>=self.retry_after:
                if self.pending:self.notify('游戏未接受窗口调整，继续按实际画面识别')
                self.pending=None
                return False
            if self.attempts and now<self.retry_after:return self.pending is not None
            def valid():
                return (self.enabled and self.active() and self.requested==request
                        and screen.is_game(h,return_identity=True)==ident)
            status=resize_game(h,requested=request,valid=valid)
            if status=='cancelled':return True
            if status=='unchanged':
                self.verified=key
                self.pending=None
                return False
            self.attempts+=1
            self.retry_after=now+1.5
            if status=='resized':
                self.pending=key
                return True
            self.pending=None
            if self.attempts==2:self.notify('当前窗口无法自动调整为 16:9，请使用窗口模式，继续按实际画面识别')
            return False
        finally:self.lock.release()
