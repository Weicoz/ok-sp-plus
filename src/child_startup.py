"""Opt-in cleanup for a newly created local child desktop only."""
import json
import time
from pathlib import Path

import psutil
from PySide6.QtCore import QSaveFile,QIODevice

# Never accept arbitrary executable names from a settings file.
APPS={
    'QQ':('qq.exe',),
    '微信':('wechat.exe','weixin.exe'),
    'QQ 音乐':('qqmusic.exe',),
    'Oopz':('oopz.exe',),
    'Steam':('steam.exe',),
    'Wallpaper Engine':('wallpaper32.exe','wallpaper64.exe','wallpaperui.exe'),
    'Discord':('discord.exe',),
    'Telegram':('telegram.exe',),
    'OneDrive':('onedrive.exe',),
}
DURATION=180


def load_selection(path):
    try:
        data=json.loads(Path(path).read_text(encoding='utf8'))
    except (OSError,ValueError):
        return []
    return [name for name in APPS if name in data] if isinstance(data,list) else []


def save_selection(path,names):
    data=json.dumps([key for key in APPS if key in names],ensure_ascii=False).encode('utf8')
    out=QSaveFile(str(path))
    if not out.open(QIODevice.WriteOnly) or out.write(data)!=len(data) or not out.commit():
        raise OSError(out.errorString())


class Cleanup:
    """Bind once after login. A reconnect or session change never inherits the job."""
    def __init__(self,api,names):
        self.api=api
        self.targets={exe for key,exes in APPS.items() if key in names for exe in exes}
        self.created=time.time()
        self.end=None
        self.child=None
        self.stopped=0
        self.failed=set()

    def begin(self):
        sid=self.api.child_session_id()
        if (not self.targets or self.end is not None or not sid or sid==self.api.current_session_id()
                or self.api.in_child_session()[0]):
            return False
        self.child=sid
        self.end=time.monotonic()+DURATION
        return True

    def scan(self):
        if (self.end is None or time.monotonic()>=self.end
                or self.api.child_session_id()!=self.child):
            return False
        for p in psutil.process_iter(['name']):
            name=(p.info.get('name') or '').casefold()
            if name not in self.targets:continue
            try:
                if self.api.process_session_id(p.pid)!=self.child or p.create_time()<self.created:
                    continue
                # Revalidate the process identity and the OS session immediately before termination.
                if not p.is_running() or p.name().casefold()!=name:continue
                if self.api.child_session_id()!=self.child or time.monotonic()>=self.end:return False
                if self.api.process_session_id(p.pid)!=self.child:continue
                p.terminate()
                self.stopped+=1
                self.failed.discard(p.pid)
            except psutil.NoSuchProcess:
                continue
            except (OSError,psutil.Error):
                self.failed.add(p.pid)
        return True
