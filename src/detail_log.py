"""Opt-in verbose logging for on-demand troubleshooting.

Off on every start: the switch is session-only and is never written to the
settings file, so a restart always returns to the quiet state. When enabled,
one rotating file collects everything that matters for diagnosis, and the
normal assistant.log is left untouched.
"""
import logging
import os
import subprocess
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

DETAIL_NAME='detail.log'
DETAIL_MAX_BYTES=20*1024*1024
DETAIL_BACKUPS=5
LOGGER_NAME='oksp.detail'
_FORMAT=logging.Formatter('%(asctime)s.%(msecs)03d %(levelname)s %(threadName)s %(message)s',
                          datefmt='%Y-%m-%d %H:%M:%S')
_logger=logging.getLogger(LOGGER_NAME)
_handler=None


def logs_dir(root):
    return Path(root)/'runtime'


def detail_path(root):
    return logs_dir(root)/DETAIL_NAME


def enabled():
    return _handler is not None


def start(root):
    """Attach the file handler. Returns the log path, or '' when already on."""
    global _handler
    if _handler is not None:return ''
    path=detail_path(root)
    path.parent.mkdir(parents=True,exist_ok=True)
    handler=RotatingFileHandler(path,maxBytes=DETAIL_MAX_BYTES,backupCount=DETAIL_BACKUPS,
                                encoding='utf-8')
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(_FORMAT)
    # Never propagate: the verbose stream must not flood assistant.log.
    _logger.addHandler(handler)
    _logger.setLevel(logging.DEBUG)
    _logger.propagate=False
    _handler=handler
    log('详细模式已开启 · 本次启动有效 · 日志写入 '+path.name)
    return str(path)


def stop():
    """Detach and close the handler. Safe to call twice."""
    global _handler
    if _handler is None:return False
    try:_logger.removeHandler(_handler)
    finally:
        try:_handler.close()
        except Exception:pass
        _handler=None
    return True


def log(message,*args):
    if _handler is None:return
    try:_logger.debug(message,*args)
    except Exception:pass


def snapshot(label,**fields):
    """Record one decision point as key=value pairs, in a stable order."""
    if _handler is None:return
    parts=[]
    for key,value in fields.items():
        if isinstance(value,float):value=f'{value:.3f}'
        parts.append(f'{key}={value}')
    log('%s | %s',label,' '.join(parts))


def reveal(root):
    """Open the log folder and select the detail file when it exists."""
    folder=logs_dir(root)
    folder.mkdir(parents=True,exist_ok=True)
    path=detail_path(root)
    if path.is_file():
        subprocess.Popen(['explorer','/select,'+str(path)])
    else:
        os.startfile(str(folder))
