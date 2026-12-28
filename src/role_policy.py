"""Named combo axes for the auto-combo (roster recognition) combat branch.

Each role owns one script in the combo language from ``combo_engine``. A role
that switches the party also says so in its own script, so no separate priority
table is needed. A role without a script holds the attack and stays on field,
which is the safe default for a role nobody has configured yet.

Axes are stored as one JSON per name under ``runtime/automation/axes/``, with
``active.json`` pointing at the one the fight uses. The legacy single
``role_policy.json`` is migrated to ``默认轴.json`` on first load.
"""
import json
import re
import threading
from pathlib import Path

import numpy as np

from combo_engine import MAX_SCRIPT, compile_combo
from config_store import atomic_write_text
from project_paths import ASSETS
from silver_match import ROLES

FILE='role_policy.json'
AXES='axes'
ACTIVE='active.json'
DEFAULT_AXIS='默认轴'
MAX_NAME=32
TEAM_NAME='自动合轴（测试）'
# Bad characters for a Windows file name, plus control characters.
_BAD_NAME=re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# The opener: which slot to stand in when the fight starts. It is its own
# setting rather than a script, so it runs even for a party nobody configured.
# 0 means "do not switch".
OPENERS=((0,'不切'),(1,'1 号位'),(2,'2 号位'),(3,'3 号位'),(4,'4 号位'))
# Ready-made scripts, offered in the editor so a new table is not empty.
EXAMPLES=(
    ('E, if_(spend(2), switch(1))','放 E，能量被消耗就切 1 号位'),
    ('E, until(empty, E), holdE(1.5)','连按 E 直到能量空，再长按 E'),
    ('until(empty, E)','反复按 E 直到能量为空'),
    ('if_(full, E), attack(2)','反应釜满时放 E，随后始终长按普攻'),
    ('attack(1.5), switch(3)','长按普攻 1.5 秒后切 3 号位'),
    ('E, switch(4)','放 E 后切 4 号位'),
    ('if_(Q, Q, attack(15)), if_(slot(30), E(0.5), switch(1)), attack',
     '大招满就放并站场 15 秒，资源槽掉到 30% 放 E 并切 1 号位，否则普攻'),
    ('if_(full, keydown(W), wait(0.5), keyup(W)), attack','资源条满时按住 W 半秒'),
)


def _icon_names():
    """Role ids that actually have a skill icon in the shipped bank."""
    try:
        with np.load(ASSETS / 'silver_skill_icons.npz',allow_pickle=False) as bank:
            return frozenset(bank.files)
    except (OSError,ValueError,EOFError):
        return frozenset()


def _skills(rid,names):
    # lit_skill reads the E icon as rid+'2' and the Q icon as rid+'3'.
    return ('E' if rid+'2' in names else '')+('Q' if rid+'3' in names else '')


def default_roles():
    """One row per catalogued role: its name, its role tag, its skill icons."""
    names=_icon_names()
    return {rid:dict(name=role['name'],role=role['role'],skills=_skills(rid,names))
            for rid,role in ROLES.items()}


def clean_script(text,*,rid=None):
    """Return ``(script, error)``. Empty is valid and means no script."""
    if text is None:
        return '',None
    if not isinstance(text,str):
        return '', '出招表必须是文本'
    text=text.strip()
    if len(text)>MAX_SCRIPT:
        return '', f'出招表不能超过 {MAX_SCRIPT} 个字符'
    if not text:
        return '',None
    return text, compile_combo(text,rid=rid)[1]


def clean_axis_name(text):
    """Return ``(name, error)`` for a user-supplied axis name.

    The name is also the file name, so path characters and Windows reserved
    names are rejected. ``.json`` is tolerated and stripped.
    """
    if not isinstance(text,str):
        return '', '轴名必须是文本'
    name=text.strip()
    if name.lower().endswith('.json'):
        name=name[:-5].strip()
    if not name:
        return '', '轴名不能为空'
    if len(name)>MAX_NAME:
        return '', f'轴名不能超过 {MAX_NAME} 个字符'
    stem=name.partition('.')[0].rstrip().casefold()
    if (not stem or name.endswith('.') or name.casefold().endswith('.json')
            or name.casefold()==Path(ACTIVE).stem
            or re.fullmatch(r'con|prn|aux|nul|clock\$|conin\$|conout\$|(?:lpt|com)[0-9¹²³]',stem)):
        return '', '轴名为保留名称或包含无效后缀'
    if _BAD_NAME.search(name) or any(0xd800<=ord(c)<=0xdfff for c in name):
        return '', '轴名不能包含 <>:"/\\|?* 等字符'
    return name,None


def _clean_opener(value):
    """A starting slot from 0 to 4. Anything else means "do not switch"."""
    if isinstance(value,str) and value in ('0','1','2','3','4'):value=int(value)
    return value if type(value) is int and 0<=value<=4 else 0


def clean_script_lenient(text):
    # Never execute the first 400 characters of a damaged or oversized script.
    return text.strip() if isinstance(text,str) else ''


def _read_axis(path):
    """Return None for corrupt or unsupported files, never manufacture an empty axis."""
    try:
        if path.is_symlink():return None
        data=json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError,ValueError,RecursionError):
        return None
    if not isinstance(data,dict) or not isinstance(data.get('roles'),dict):return None
    if not isinstance(data.get('entry',''),str):return None
    opener=data.get('opener',0)
    if type(opener) not in (int,str) or str(opener) not in ('0','1','2','3','4'):return None
    if any(not isinstance(item,dict) or not isinstance(item.get('script'),str)
           for item in data['roles'].values()):return None
    return data


def _dump(roles,entry,opener,name,original=None):
    # Preserve unknown roles and metadata when the catalogue changes.
    data=dict(original or {})
    saved=dict(data.get('roles',{}))
    for rid,row in roles.items():
        if row['script'] or rid in saved:
            saved[rid]=dict(saved.get(rid,{}),script=row['script'])
    return dict(data,version=3,name=name,entry=entry,opener=opener,roles=saved)


def _atomic_json(path,data):
    try:
        path.parent.mkdir(parents=True,exist_ok=True)
        atomic_write_text(path,json.dumps(data,ensure_ascii=False,indent=2))
        return True
    except (OSError,TypeError,ValueError,RecursionError):
        return False


class Policies:
    """The named axis table. A broken script is kept, so it can be fixed in the UI.

    The active axis file is re-read whenever its modification time changes, so
    editing the JSON by hand takes effect on the next start without restarting
    the app.
    """
    def __init__(self,folder):
        self.folder=Path(folder) if folder is not None else None
        self.axes_dir=self.folder/AXES if self.folder is not None else None
        self.active_path=self.axes_dir/ACTIVE if self.axes_dir is not None else None
        self._lock=threading.RLock()
        self.roles=default_roles()
        self.entry=''
        self.opener=0
        self.name=DEFAULT_AXIS
        # ``None`` means the file has not been read yet, so the first reload
        # always happens.
        self._stamp=None
        self._dirty=False
        self.issue=""
        self._migrate()
        self.load()

    @property
    def path(self):
        """Path of the active axis, for the file watcher and diagnostics."""
        return self.axes_dir/(self.name+'.json') if self.axes_dir is not None and self.name else None

    @property
    def dirty(self):
        return self._dirty

    def _file_stamp(self,path=None):
        """Modification time and size, cheap enough to check every read."""
        path=path or self.path
        if path is None:
            return None
        try:
            info=path.stat()
        except OSError:
            return None
        return (info.st_mtime_ns,info.st_size)

    def _migrate(self):
        """Move the legacy single role_policy.json into axes/默认轴.json."""
        if self.folder is None or self.axes_dir is None:
            return
        legacy=self.folder/FILE
        target=self.axes_dir/(DEFAULT_AXIS+'.json')
        if not legacy.is_file() or target.exists():
            return
        data=_read_axis(legacy)
        if data is None:
            self.issue='旧轴文件损坏，已保留原文件，请修复后重启'
            return
        if not _atomic_json(target,dict(data,name=DEFAULT_AXIS)):
            self.issue='旧轴迁移失败，已保留原文件'
            return
        if not self.active_path.exists() and not _atomic_json(self.active_path,dict(active=DEFAULT_AXIS)):
            self.issue='轴索引写入失败，已保留原文件'
            return
        try:legacy.unlink()
        except OSError:pass

    def axis_names(self):
        """Configured axis names, with 默认轴 first when present."""
        if self.axes_dir is None or not self.axes_dir.is_dir():
            return []
        try:
            names=[p.stem for p in self.axes_dir.glob('*.json')
                   if p.is_file() and not p.is_symlink() and clean_axis_name(p.stem)==(p.stem,None)]
        except OSError:
            return []
        names=sorted(names,key=lambda n:(n!=DEFAULT_AXIS,n))
        return names

    def active_name(self):
        """The axis chosen for the fight, or the first available one."""
        names=self.axis_names()
        chosen=''
        if self.active_path is not None and self.active_path.is_file():
            try:
                data=json.loads(self.active_path.read_text(encoding='utf8'))
                if isinstance(data,dict):chosen=data.get('active')
            except (OSError,ValueError,RecursionError):
                pass
        if isinstance(chosen,str):
            match=next((n for n in names if n.casefold()==chosen.casefold()),None)
            if match:return match
        return names[0] if names else DEFAULT_AXIS

    def select(self,name):
        """Choose which saved axis the fight uses. Returns an error or None."""
        name,error=clean_axis_name(name)
        if error:return error
        if name not in self.axis_names():
            return '轴不存在'
        if self.folder is None:
            return '未配置文件目录'
        if _read_axis(self.axes_dir/(name+'.json')) is None:
            return '轴文件已损坏，无法切换'
        if not _atomic_json(self.active_path,dict(active=name)):
            return '写入使用中轴失败'
        # Loading the target also clears any unsaved edits from the previous
        # axis, so switching axes can never leak one axis's script into another.
        if not self.load(name):return '轴文件读取失败'
        return None

    def load(self,name=None):
        """Read one axis into memory. Returns True on success."""
        if name is None:
            name=self.active_name() if self._stamp is not None or self.axis_names() else DEFAULT_AXIS
        else:
            cleaned,error=clean_axis_name(name)
            if error:return False
            name=cleaned
        path=self.axes_dir/(name+'.json') if self.axes_dir is not None else None
        data=None
        if path is not None and (path.exists() or path.is_symlink()):
            data=_read_axis(path)
            if data is None:self.issue='轴文件损坏，已停用出招表，请修复后重读'
        if data is None and (self.issue or name!=DEFAULT_AXIS) and self._stamp is not None:
            self.issue='轴文件损坏或丢失，已停用出招表，请修复后重读'
            return False
        if data is not None:self.issue=''
        data=data or {}
        roles=default_roles()
        for rid,row in roles.items():
            row['script']=clean_script_lenient(data.get('roles',{}).get(rid,{}).get('script'))
        entry=clean_script_lenient(data.get('entry'))
        opener=_clean_opener(data.get('opener'))
        with self._lock:
            self.roles=roles
            self.entry=entry
            self.opener=opener
            self.name=name
            self._stamp=self._file_stamp(path)
            self._dirty=False
        return not self.issue

    def reload_if_changed(self):
        """Pick up a hand edit. Returns True when the file was re-read."""
        selected=self.active_name()
        stamp=self._file_stamp()
        with self._lock:
            if not self._dirty and selected!=self.name and self.name in self.axis_names():
                return self.load(selected)
            if stamp==self._stamp or self._dirty:
                return False
        return self.load(self.name)

    def save(self,name=None):
        name,error=clean_axis_name(self.name if name is None else name)
        if self.axes_dir is None or error:return False
        path=self.axes_dir/(name+'.json')
        with self._lock:
            if name!=self.name and self._exists(name):return False
            original=_read_axis(path) if path.exists() else None
            if (path.exists() and original is None) or path.is_symlink():return False
            if self.issue and name==self.name:return False
            data=_dump(self.roles,self.entry,self.opener,name,original)
            if not _atomic_json(path,data):return False
            if name!=self.name or not self.active_path.exists():
                if not _atomic_json(self.active_path,dict(active=name)):return False
            self.name=name
            self._stamp=self._file_stamp(path)
            self._dirty=False
            return True

    def _exists(self,name):
        return (self.axes_dir is not None and
                ((self.axes_dir/(name+'.json')).exists() or
                 any(n.casefold()==name.casefold() for n in self.axis_names())))

    def create(self,name):
        """Create a new empty axis, save it, and make it active."""
        name,error=clean_axis_name(name)
        if error:return error
        if self._exists(name):return '轴名已存在'
        if self.axes_dir is None:return '未配置文件目录'
        if not _atomic_json(self.axes_dir/(name+'.json'),_dump({},'',0,name)):
            return '新建轴失败'
        return self.select(name)

    def duplicate(self,name,source=None):
        name,error=clean_axis_name(name)
        if error:return error
        if self._exists(name):return '轴名已存在'
        old,error=clean_axis_name(self.name if source is None else source)
        if error:return error
        if self.axes_dir is None:return '未配置文件目录'
        data=_read_axis(self.axes_dir/(old+'.json'))
        if data is None and (self.issue or old!=self.name or self.path.exists()):return '来源轴不可用'
        if old==self.name:
            with self._lock:
                data=_dump(self.roles,self.entry,self.opener,name,data)
        if not _atomic_json(self.axes_dir/(name+'.json'),dict(data,name=name)):return '另存轴失败'
        return self.select(name)

    def rename(self,old,new):
        old,error=clean_axis_name(old)
        if error:return error
        new,error=clean_axis_name(new)
        if error:return error
        names=self.axis_names()
        if old not in names:return '轴不存在'
        if old==new:return None
        if any(n!=old and n.casefold()==new.casefold() for n in names):return '轴名已存在'
        src=self.axes_dir/(old+'.json')
        dst=self.axes_dir/(new+'.json')
        data=_read_axis(src)
        if data is None:return '来源轴不可用'
        active=self.active_name()==old
        # On Windows a case-only rename aliases the same file. Move once,
        # never unlink the old spelling after writing the new one.
        try:
            if dst.exists() and (old.casefold()!=new.casefold() or not src.samefile(dst)):
                return '轴名已存在'
            src.rename(dst)
            if not _atomic_json(dst,dict(data,name=new)):
                dst.rename(src)
                return '重命名失败'
            if active and not _atomic_json(self.active_path,dict(active=new)):
                dst.rename(src)
                _atomic_json(src,data)
                return '写入使用中轴失败'
        except OSError:return '重命名失败'
        if self.name==old:
            self.name=new
            self._stamp=self._file_stamp(dst)
        return None

    def delete(self,name):
        name,error=clean_axis_name(name)
        if error:return error
        if name==DEFAULT_AXIS:return '默认轴不能删除'
        names=self.axis_names()
        if name not in names:return '轴不存在'
        remaining=[n for n in names if n!=name]
        active=self.active_name()==name
        if active and not _atomic_json(self.active_path,dict(active=remaining[0] if remaining else DEFAULT_AXIS)):
            return '写入使用中轴失败'
        try:(self.axes_dir/(name+'.json')).unlink()
        except OSError:
            if active:_atomic_json(self.active_path,dict(active=name))
            return '删除失败'
        if self.name==name:
            self._stamp=None
            self.issue=''
            self.load()
        return None

    def table(self):
        with self._lock:
            return tuple((rid,dict(row)) for rid,row in self.roles.items())

    def set_script(self,rid,text):
        """Validate and store one role's script. Returns an error or None."""
        script,error=clean_script(text,rid=rid)
        if error:
            return error
        with self._lock:
            row=self.roles.get(rid)
            if row is None:
                return '未知角色'
            row['script']=script
            # Unsaved editor state must not be replaced by a file reload.
            self._dirty=True
        return None

    def set_entry(self,text):
        """Validate and store the entry script. Returns an error or None."""
        script,error=clean_script(text)
        if error:
            return error
        with self._lock:
            self.entry=script
            self._dirty=True
        return None

    def set_opener(self,slot):
        """Store the starting slot. Returns an error or None."""
        slot=_clean_opener(slot)
        with self._lock:
            self.opener=slot
            self._dirty=True
        return None

    def clear(self):
        with self._lock:
            for row in self.roles.values():
                row['script']=''
            self.entry=''
            self._dirty=True
        return self.save()

    def plan(self,*,instances=False,sound=False):
        """The driver plan. Never enables input on its own.

        A hand edit to the active JSON is picked up here, so the next start uses
        it without restarting the assistant.
        """
        self.reload_if_changed()
        with self._lock:
            roles={rid:dict(row) for rid,row in self.roles.items()}
            entry=self.entry
            opener=self.opener
            # Editing a draft (or a failed save) must not arm a partially
            # typed combo. In-memory plans without a folder are intentional.
            if self.issue or self._dirty and self.folder is not None:
                data=None if self.issue else _read_axis(self.path)
                saved=(data or {}).get('roles',{})
                for rid,row in roles.items():
                    row['script']=clean_script_lenient(saved.get(rid,{}).get('script'))
                entry=clean_script_lenient((data or {}).get('entry'))
                opener=_clean_opener((data or {}).get('opener'))
            name=self.name
        return dict(version=1,team='roster',roster=True,policies=roles,entry=entry,
                    opener=opener,axis=name,
                    instances=bool(instances),sound=bool(sound))


def parse_plan(data):
    """Shape a roster-mode plan for the driver. Never validates team names."""
    if not isinstance(data,dict) or data.get('roster') is not True:
        raise ValueError('角色识别方案格式不正确')
    rows=data.get('policies')
    if not isinstance(rows,dict) or not rows:
        raise ValueError('角色识别方案缺少角色表')
    defaults=default_roles()
    policies={}
    for rid,base in defaults.items():
        entry=rows.get(rid)
        script=''
        if isinstance(entry,dict):
            script=clean_script_lenient(entry.get('script'))
        base=dict(base,script=script)
        policies[rid]=base
    return dict(version=1,team='roster',roster=True,policies=policies,
                entry=clean_script_lenient(data.get('entry')),
                opener=_clean_opener(data.get('opener')),
                axis=data.get('axis') or '',
                instances=data.get('instances') is True,
                sound=data.get('sound') is True)
