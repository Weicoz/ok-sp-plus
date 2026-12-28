"""A session's game server and reset clock. Windows schedules stay on PC time."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
import time
import i18n


@dataclass(frozen=True)
class ServerProfile:
    channel: str = 'cn'
    server: str = ''
    offset: int | None = None  # minutes east of UTC, None follows the PC
    reset: int = 240           # minutes after midnight
    weekday: int = 0           # Monday = 0
    uid: str = ''

    def __post_init__(self):
        if self.channel not in ('cn','global'):
            raise ValueError(i18n.t('请选择国服或国际服'))
        if not isinstance(self.server,str) or not re.fullmatch('[a-zA-Z0-9一-鿿_-]{0,24}',self.server):
            raise ValueError(i18n.t('区服名限 24 个字，可用中文、英文字母、数字、横线和下划线'))
        if self.offset is not None and (type(self.offset)!=int or self.offset not in range(-720,841,15)):
            raise ValueError(i18n.t('时区偏移无效'))
        if type(self.reset)!=int or not 0<=self.reset<1440 or type(self.weekday)!=int or not 0<=self.weekday<7:
            raise ValueError(i18n.t('刷新时间无效'))
        if not isinstance(self.uid,str) or not re.fullmatch('[0-9]{8,12}|',self.uid):
            raise ValueError(i18n.t('请填写完整的 8 到 12 位数字 UID，或留空'))

    @property
    def international(self):
        return self.channel=='global'

    @property
    def rotation_allowed(self):
        return not self.international and not self.uid

    @property
    def label(self):
        name=i18n.t('国际服' if self.international else '国服')
        if self.server:name+=' · '+self.server
        if self.uid:name+=' · UID …'+self.uid[-4:]
        return name

    def accepts(self,uid):
        if self.uid:return uid==self.uid
        return isinstance(uid,str) and bool(re.fullmatch('[0-9]{10}',uid))

    def folder(self,base):
        # Keep the old CN layout. Never derive a path from an OCR string.
        if not self.international and not self.server:return base
        key=self.channel+('-'+self.server.lower() if self.server else '')
        return base/'servers'/key

    def workspace(self,base):
        folder=self.folder(base)
        return folder/'profiles'/self.uid if self.uid else folder

    def game_day(self,ts):
        tz=None if self.offset is None else timezone(timedelta(minutes=self.offset))
        return (datetime.fromtimestamp(ts,tz)-timedelta(minutes=self.reset)).date()

    def week_start(self,ts=None):
        day=self.game_day(time.time() if ts is None else ts)
        return (day-timedelta(days=(day.weekday()-self.weekday)%7)).isoformat()


DEFAULT=ServerProfile()


def from_settings(data):
    """Before profiles existed, a saved Global launcher was the only explicit signal."""
    config=data.get('server_profile',{})
    if not isinstance(config,dict):raise ValueError(i18n.t('区服配置格式错误'))
    if config:
        try:return ServerProfile(**config)
        except TypeError as exc:raise ValueError(i18n.t('区服配置字段错误')) from exc
    path=data.get('launcher_path')
    if path and isinstance(path,str):
        from entry import GLOBAL_LAUNCHER,launcher_channel
        if launcher_channel(path)==GLOBAL_LAUNCHER:return ServerProfile('global')
    return DEFAULT
