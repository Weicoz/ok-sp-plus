"""Strict source selection for OK-SP packages (PyAppify 1.0.29).

The default PyAppify planner merges sources, including on CDK failure. Keep it
for automatic mode. Explicit choices only prepare one verified package for
the existing PyAppify applier, without changing the user's saved source.
"""
from collections import deque
from contextlib import contextmanager, nullcontext
from http.client import HTTPResponse
import json
import os
from pathlib import Path
import re
import shutil
import threading
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import urlencode, quote, urlsplit
import zipfile

import pyappify
import update_proxy
from pyappify import package_update as pu, package_apply

_download_lock = threading.Lock()


class DownloadProgress:
    """One job's byte counters. Only the UI samples them, never per-chunk signals."""
    def __init__(self, clock=monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._samples = deque()
        self._done = self._total = 0
        self._phase = 'connecting'

    def begin(self, total=0):
        # A failed range attempt or a source change starts a different payload.
        with self._lock:
            self._phase = 'downloading'
            self._done, self._total = 0, max(0, total)
            self._samples.clear()
            self._samples.append((self._clock(), 0))

    def received(self, done, total=None):
        with self._lock:
            self._done = done
            if total is not None:
                self._total = total

    def verifying(self):
        with self._lock:
            self._phase = 'verifying'

    def snapshot(self):
        with self._lock:
            speed = None
            if self._phase == 'downloading':
                now = self._clock()
                # Keep a two-second window, including ticks with no new bytes.
                while len(self._samples) > 1 and self._samples[1][0] <= now - 2:
                    self._samples.popleft()
                start, baseline = self._samples[0]
                if now - start >= .1:
                    speed = (self._done - baseline) / (now - start)
                if now > self._samples[-1][0]:
                    self._samples.append((now, self._done))
            return self._phase, self._done, self._total, speed

    def wrap(self, response):
        return _ProgressResponse(response, self)


class _ProgressResponse:
    """PyAppify 1.0.29 streams packages with read(CHUNK), metadata with read()."""
    def __init__(self, response, progress):
        self.response = response
        self.progress = progress
        self.done = None

    def __getattr__(self, name):
        return getattr(self.response, name)

    def __enter__(self):
        self.response.__enter__()
        return self

    def __exit__(self, *args):
        return self.response.__exit__(*args)

    def read(self, size=None):
        if size != pu.CHUNK:
            return self.response.read() if size is None else self.response.read(size)
        if self.done is None:
            self.done = 0
            self.progress.begin(int(self.response.headers.get('Content-Length') or 0))
        # On slow links let real HTTP streams report the first available bytes
        # without waiting to fill a 256 KiB buffer. PyAppify still hashes each read.
        read = self.response.read1 if isinstance(self.response, HTTPResponse) else self.response.read
        data = read(size)
        if data:
            self.done += len(data)
            self.progress.received(self.done)
        else:
            self.progress.verifying()
        return data


@contextmanager
def _range_progress(cancel, progress):
    # The pinned planner does not pass RemoteFile's progress argument. Scope
    # its callback to this job under _download_lock, including parallel fetches.
    ranges = pu.package_range
    original = ranges.RemoteFile

    class TrackedRemote(original):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.tracked = self.exit_event is cancel and self.progress is None
            if self.tracked:
                progress.begin()
                self.progress = progress.received

        def prefetch(self, spans, workers=1):
            # The first requests read the ZIP directory and manifest. Only the
            # final prefetch knows the changed spans, some already cached.
            planned = self.tracked and workers == ranges.WORKERS
            if planned:
                spans = list(spans)
                needed = sum(b-a for a,b in spans if self._covering(a,b) is None)
                progress.received(self.fetched, self.fetched + needed)
            super().prefetch(spans, workers)
            if planned:
                progress.verifying()

    ranges.RemoteFile = TrackedRemote
    try:
        yield
    finally:
        if ranges.RemoteFile is TrackedRemote:
            ranges.RemoteFile = original


class InstallPathError(RuntimeError):
    pass


def check_install_path(folder,package):
    if os.name!='nt' or not package.get('files'):return
    longest=max(package['files'],key=len)
    path=Path(folder).absolute()/longest
    if len(str(path))<260 or path.exists():return
    if Path('\\\\?\\'+str(path)).exists():
        raise InstallPathError('Windows 无法访问安装目录中的长路径。请备份配置，在较短路径（如 D:\\OK-SP）安装后重试。')


class MirrorUnavailable(RuntimeError):
    """Only safe, locally generated explanations may reach the UI."""


ERRORS = {
    7001: "CD-KEY 已过期，请续费或更换密钥。",
    7002: "CD-KEY 无效，请检查输入。",
    7003: "今日下载次数已用完，请明天再试。",
    7004: "此 CD-KEY 不适用于 OK-SP。",
    7005: "CD-KEY 已停用，请联系 Mirror 酱售后。",
    8001: "当前平台或通道暂无可用更新包。",
    8009: "测试 CD-KEY 无法下载，请使用正式密钥。",
}


def selected():
    if not pyappify.is_package_install():
        return None
    info = pu.get_update_sources()
    return info["selected"] if info["chosen"] or os.getenv(pu.SOURCE_ENV) else None


def source_config(source):
    folder = pu.find_app_dir()
    package = pu.read_package(folder)
    sources = pu._sources(package, pu._read_settings(folder))
    for entry in sources:
        if entry["type"] == source:
            return folder, package, entry
    raise RuntimeError("安装包未配置所选更新源。")


def mirror_error(code):
    reason = ERRORS.get(code, "服务暂时不可用。")
    return MirrorUnavailable(reason + (f"（{code}）" if isinstance(code,int) else ""))


def mirror_query(source, current, cdk, timeout):
    # The ZIP resource has no os/arch tags. Never log a URL or server text.
    params = dict(current_version=current, cdk=cdk, channel=source.get("channel") or "stable",
                  user_agent="ok-sp")
    for key in ("os", "arch"):
        if source.get(key):
            params[key] = source[key]
    url = pu.MIRRORCHYAN_API.format(rid=quote(source["rid"],safe="")) + "?" + urlencode(params)
    try:
        response = pu._open(url,timeout)
    except HTTPError as exc:
        response = exc
    with response:
        payload = json.loads(response.read().decode("utf-8-sig"))
    code = payload.get("code")
    if code != 0:
        raise mirror_error(code)
    data = payload["data"]
    if not isinstance(data.get("version_name"),str) or not data["version_name"]:
        raise MirrorUnavailable("未收到有效的版本信息。")
    return data


def versions(preview, timeout, cancel, source=None):
    source = source or selected()
    with nullcontext() if source == "mirrorchyan" else update_proxy.github_requests():
        return _versions(preview,timeout,cancel,source)


def _versions(preview, timeout, cancel, source):
    if source == "mirrorchyan":
        try:
            _, package, entry = source_config(source)
            if preview:
                entry = dict(entry,channel="beta")
            data = mirror_query(entry, package["version"], "", timeout)
            return [dict(version=data["version_name"], update_note=pu._note_lines(data.get("release_note")))]
        except MirrorUnavailable:
            raise
        except Exception:
            raise MirrorUnavailable("查询失败，请检查网络或稍后重试。") from None
    if source == "github":
        _, package, entry = source_config(source)
        notes = pu._github_versions(entry, package, not preview, 15, timeout)
        return pu._entries(notes, package["version"], 15)
    return pyappify.get_versions(number_versions=15, release_only=not preview,
                                 timeout=timeout, exit_event=cancel)


def download(version, timeout, cancel, source=None, *, progress=None):
    # Cancelled workers can still be unwinding a socket read. Never let their
    # cleanup remove a subsequent attempt's ZIP or job.
    while not _download_lock.acquire(timeout=.1):
        if cancel.is_set():
            raise InterruptedError
    try:
        if cancel.is_set():
            raise InterruptedError
        source = source or selected()
        automatic = source not in ('github', 'mirrorchyan')
        ranges = _range_progress(cancel, progress) if automatic and progress else nullcontext()
        with update_proxy.github_requests(github=source != 'mirrorchyan',
                                          wrap=progress.wrap if progress else None), ranges:
            return _download(version, timeout, cancel, source)
    finally:
        _download_lock.release()


def _download(version, timeout, cancel, source):
    if source not in ("mirrorchyan","github"):
        return pu.update_to_version(version, timeout=timeout, exit_event=cancel, start=False)
    try:
        folder, package, entry = source_config(source)
        check_install_path(folder,package)
        if source == "mirrorchyan":
            key = pu._cdk(folder)
            if not key:
                raise MirrorUnavailable("尚未填写 CD-KEY。")
            # A full ZIP can be verified before staging. Do not use range
            # workers, retain a signed fallback URL, or request a second link.
            from packaging.version import Version
            if Version(version).is_prerelease:
                entry = dict(entry,channel="beta")
            data = mirror_query(entry, "", key, timeout)
            if data["version_name"] != version:
                raise MirrorUnavailable("所选版本与当前可下载版本不一致，请重新检查更新。")
            if not data.get("url"):
                raise MirrorUnavailable("没有获得下载链接，请检查密钥或重新检查更新。")
            if (data.get("update_type") or "full") != "full":
                raise MirrorUnavailable("没有获得所需的完整更新包。")
            url, digest = data["url"], data.get("sha256")
            notes = pu._note_lines(data.get("release_note"))
        else:
            index_url, base = pu._index_location(entry,package,version)
            index = pu._get_json(index_url,timeout)
            package_apply.validate_identity(package,index,version)
            full = index["full"]
            url, digest = pu._join_url(base,full["file"]), full.get("sha256")
            notes = pu._note_lines(index.get("notes"))
        if cancel.is_set():
            raise InterruptedError
        if urlsplit(url).scheme != "https" or not re.fullmatch(r"[a-fA-F0-9]{64}",digest or ""):
            raise ValueError("更新包缺少有效的下载地址或校验值。")
        return stage_full(folder,package,version,notes,url,digest,timeout,cancel)
    except (InterruptedError, MirrorUnavailable, InstallPathError):
        raise
    except HTTPError as exc:
        with exc:
            if source == "mirrorchyan":
                try:
                    code = json.loads(exc.read(16384)).get("code")
                except (ValueError,AttributeError,OSError):
                    code = None
                if isinstance(code,int) and code in ERRORS:
                    raise mirror_error(code) from None
                raise MirrorUnavailable(f"下载请求失败（HTTP {exc.code}），请稍后重试。") from None
            raise RuntimeError(f"GitHub 下载失败（HTTP {exc.code}）。") from None
    except Exception:
        if source == "mirrorchyan":
            raise MirrorUnavailable("下载或校验失败，请检查网络、磁盘空间和安装目录权限。") from None
        raise RuntimeError("GitHub 下载或校验失败，请检查网络及安装目录。") from None


def stage_full(folder,package,version,notes,url,digest,timeout,cancel):
    # Same job format and restart command as package_update.update_to_version(start=False).
    directory = Path(folder) / pu.UPDATE_DIR
    directory.mkdir(exist_ok=True)
    target = directory / "full.zip"
    job = directory / pu.JOB_FILE
    if cancel.is_set():
        raise InterruptedError
    try:
        pu._download(url,str(target),digest,timeout,cancel,pu.get_logger())
        with zipfile.ZipFile(target) as archive:
            *_, incremental = package_apply.plan_changes(archive,package,version)
            if incremental:
                raise ValueError("需要完整更新包。")
        if cancel.is_set():
            raise InterruptedError
        shutil.copyfile(Path(pu.__file__).with_name(pu.APPLY_SCRIPT),directory / pu.APPLY_SCRIPT)
        spec = dict(app_dir=str(folder), version=version, previous_version=package["version"],
                    package_path=str(target), kind="full", update_note=notes, pid=os.getpid(),
                    exit_timeout=pu.APP_EXIT_TIMEOUT_SECONDS, relaunch=pu._relaunch_info(),
                    cleanup=[str(target)], full_fallback=None, repair=False)
        job.write_text(json.dumps(spec),encoding="utf8")
        return {"job_path":str(job)}
    except Exception:
        for path in (target,target.with_suffix(".zip.part"),job):
            path.unlink(missing_ok=True)
        raise
