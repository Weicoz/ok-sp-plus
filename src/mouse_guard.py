"""Bounded physical mouse suppression for a single Windows game gesture."""
import ctypes as c
from ctypes import wintypes as wt
from contextlib import contextmanager, nullcontext
import logging
import threading
import time

import win32gui
import win32con as wc

_user=c.WinDLL('user32',use_last_error=True)
_callback=c.WINFUNCTYPE(c.c_ssize_t,c.c_int,wt.WPARAM,wt.LPARAM)
_install=_user.SetWindowsHookExW
_install.argtypes=(c.c_int,_callback,wt.HINSTANCE,wt.DWORD)
_install.restype=wt.HANDLE
_remove=_user.UnhookWindowsHookEx
_remove.argtypes=(wt.HANDLE,)
_remove.restype=wt.BOOL
_next=_user.CallNextHookEx
_next.argtypes=(wt.HANDLE,c.c_int,wt.WPARAM,wt.LPARAM)
_next.restype=c.c_ssize_t
_limit=.20
_downs={wc.WM_LBUTTONDOWN,wc.WM_RBUTTONDOWN,wc.WM_MBUTTONDOWN,0x20b}
_motion={wc.WM_MOUSEMOVE,wc.WM_MOUSEWHEEL,0x20e}
_lock=threading.Lock()
log=logging.getLogger(__name__)


class _Mouse(c.Structure):
    _fields_=[('point',wt.POINT),('data',wt.DWORD),('flags',wt.DWORD),
              ('time',wt.DWORD),('extra',c.c_size_t)]


class _Guard:
    def __init__(self,target=None,*,foreground=False):
        self.target=target
        self.foreground=foreground
        self.ready=threading.Event()
        self.stop=threading.Event()
        self.end=0.
        self.suppressed=set()

    def active(self):
        if self.stop.is_set() or time.monotonic()>=self.end:return False
        if self.target and (win32gui.GetForegroundWindow()==self.target)!=self.foreground:
            # Hand control back immediately. Alt+Tab away again must not
            # reactivate a gesture from the previous foreground window.
            self.stop.set()
            return False
        return True

    def filter(self,code,msg,address):
        # Never swallow the release of a button pressed before protection.
        try:
            if code==0 and address and self.active():
                event=_Mouse.from_address(address)
                if not event.flags & 1:  # LLMHF_INJECTED, including our own positioning
                    if msg in _motion:return 1
                    button=event.data>>16 if msg in (0x20b,0x20c) else 0
                    if msg in _downs:
                        self.suppressed.add((msg+1,button))
                        return 1
                    if (msg,button) in self.suppressed:
                        self.suppressed.remove((msg,button))
                        return 1
        except Exception:
            self.stop.set()
        return _next(None,code,msg,address)

    def pump(self):
        hook=None
        try:
            callback=_callback(self.filter)
            hook=_install(14,callback,None,0)  # WH_MOUSE_LL on this thread's message loop
            if not hook:raise c.WinError(c.get_last_error())
            self.end=time.monotonic()+_limit
            self.ready.set()
            while self.active() and not win32gui.PumpWaitingMessages():
                if _user.GetAsyncKeyState(wc.VK_F8)&0x8000:break
                self.stop.wait(.002)
        except Exception:
            log.warning('鼠标保护不可用，保留原有输入检查',exc_info=True)
        finally:
            self.stop.set()
            self.ready.set()
            if hook:_remove(hook)


@contextmanager
def protect(target,*,foreground=False):
    """Never hold the hook across screen recognition or waiting for an idle user."""
    with _lock:
        guard=_Guard(target,foreground=foreground)
        thread=threading.Thread(target=guard.pump,name='SPMouseGuard',daemon=True)
        thread.start()
        try:
            if not guard.ready.wait(.08):guard.stop.set()
            yield guard.active
        finally:
            guard.stop.set()
            thread.join(.05)


def gesture(target,enabled,*,foreground=False):
    """Disabled gestures keep the original focus, cursor and button checks."""
    if not enabled:return nullcontext()
    return protect(target,foreground=True) if foreground else protect(target)
