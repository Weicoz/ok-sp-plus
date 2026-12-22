"""Local monthly-card receipts. Never share a fallback slot for unknown UIDs."""
import json
import time
from server_profile import DEFAULT

from config_store import atomic_write_text
from project_paths import ROOT

ACCOUNTS=ROOT/'runtime'/'automation'/'accounts'


def game_day(ts,profile=DEFAULT):
    return profile.game_day(ts)


def _path(uid,profile):
    if profile.accepts(uid):
        return profile.folder(ACCOUNTS)/uid/'monthly.json'


def needs_check(uid,profile=DEFAULT):
    path=_path(uid,profile)
    if path is None:return True
    try:
        row=json.loads(path.read_text(encoding='utf8'))
        ts=row.get('processed_at') if isinstance(row,dict) else None
        return not (type(ts) in (int,float) and ts>0 and game_day(ts,profile)==game_day(time.time(),profile))
    except (OSError,ValueError,OverflowError):
        return True


def mark(uid,processed_at,profile=DEFAULT):
    """Write only after returning to the world, using the original action time."""
    path=_path(uid,profile)
    if path is None:return
    try:
        path.parent.mkdir(parents=True,exist_ok=True)
        atomic_write_text(path,json.dumps({'processed_at':processed_at}))
    except OSError:
        pass  # A missed optimization must not abort login.
