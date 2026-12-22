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
from pathlib import Path

from replay import summarize as summarize_replay,to_jsonl as replay_jsonl

try:
    from update_ui import VERSION
except Exception:
    VERSION='开发版'

LOG_LIMIT=2_000_000
EVENT_LIMIT=200_000
SENSITIVE_KEY=re.compile(r'(^|_)(path|token|secret|password|passwd|account|uid|user|cdkey|cd_key|key)($|_)',re.I)
PATH_VALUE=re.compile(r'(?i)(?:\\\\\?\\[^\s"\'<>|]+|[a-z]:[\\/][^\s"\'<>|]+|\\\\[^\s"\'<>|]+)')


def redact_text(value):
    return PATH_VALUE.sub('<path>',str(value))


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


def build_diagnostics(destination,*,logs_dir,cfg,events=(),state=None,health=None,
                      replay=(),version=VERSION):
    """Write a ZIP atomically and return its path. Content is fixed-path only."""
    destination=Path(destination)
    destination.parent.mkdir(parents=True,exist_ok=True)
    log=redact_text(log_tail(Path(logs_dir)/'assistant.log'))
    event_lines=[redact_text(e) for e in events]
    event_text=('\n'.join(event_lines)+'\n')[:EVENT_LIMIT]
    config=json.dumps(redact(cfg or {}),ensure_ascii=False,indent=2)
    state_safe=redact(state or {})
    health_safe=health or {}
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
                      'operation-events.jsonl contains the recent state/input journal.\n').encode('utf8'),
    }
    manifest={
        'schema':1,
        'generated_at':time.strftime('%Y-%m-%d %H:%M:%S'),
        'app':'OK-SP 标准版',
        'version':version,
        'state':state_safe,
        'capture':health_safe,
        'replay':summarize_replay(replay_rows),
        'files':{name:len(data) for name,data in files.items()},
        'excluded':['screenshots','preview frames','window titles','account identifiers'],
        'privacy':{'paths_redacted':True,'config_keys_redacted':True},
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
