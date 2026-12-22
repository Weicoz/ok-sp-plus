"""Settings-file safety helpers: corrupt backup and atomic replacement."""
import os
import shutil
import time
from pathlib import Path


def backup_corrupt(path):
    path=Path(path)
    stamp=time.strftime('%Y%m%d-%H%M%S')
    target=path.with_name(f'{path.stem}.corrupt-{stamp}{path.suffix}')
    n=1
    while target.exists():
        target=path.with_name(f'{path.stem}.corrupt-{stamp}-{n}{path.suffix}')
        n+=1
    try:
        shutil.copy2(path,target)
        return target
    except OSError:
        return None


def atomic_write_text(path,text):
    """Replace a settings file atomically; never leave a half-written JSON."""
    path=Path(path)
    temporary=path.with_name(path.name+'.tmp')
    with open(temporary,'w',encoding='utf8',newline='\n') as target:
        target.write(text)
        target.flush()
        try:os.fsync(target.fileno())
        except OSError:pass
    os.replace(temporary,path)
