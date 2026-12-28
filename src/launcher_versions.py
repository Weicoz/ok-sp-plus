"""List package release tags for the native launcher, without starting Qt."""
import contextlib
import io
import json
from pathlib import Path
import re
import sys
import threading


TAG = re.compile(r'v[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}(?:\.dev[0-9]{1,6})?')


def release_tags(entries, preview):
    tags = []
    for entry in entries or ():
        tag = entry.get('version') if isinstance(entry, dict) else None
        if not isinstance(tag, str) or not TAG.fullmatch(tag):
            continue
        if not preview and ('.dev' in tag or entry.get('prerelease')):
            continue
        if tag not in tags:
            tags.append(tag)
        if len(tags) == 20:
            break
    return tags


def main(args):
    if args not in (['stable'], ['preview']):
        return 2
    preview = args == ['preview']
    try:
        # Third-party startup messages and network diagnostics must never
        # share the launcher protocol or expose updater settings.
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            import pyappify
            import update_sources
            if not pyappify.is_package_install():
                return 1
            entries = update_sources.versions(preview, 6, threading.Event())
            tags = release_tags(entries, preview)
    except Exception:
        return 1
    print(json.dumps(tags, separators=(',', ':')))
    return 0


if __name__ == '__main__':
    # Embedded Python can omit the script directory from its search path.
    source = Path(__file__).resolve().parent
    sys.path[:0] = [str(source), str(source.parent)]
    raise SystemExit(main(sys.argv[1:]))
