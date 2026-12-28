"""Check, download and install updates through PyAppify without blocking the panel.

PyAppify installs (setup EXEs and the portable ZIP) download from Mirror酱 with a
CD-KEY, otherwise from GitHub Releases. The download runs in the background and
can be cancelled; the verified package is installed only once the assistant is
idle and in front, then OK-SP restarts. A source checkout only reports releases.
"""
from pathlib import Path
import shutil
import tempfile
import os
import re
import threading

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QVBoxLayout)

import pyappify
import i18n
import update_sources
import update_proxy
from launcher_versions import TAG as LAUNCHER_TAG
from packaging.version import Version, InvalidVersion

RELEASES = "https://github.com/Els00Qan/ok-sp/releases"
MIRROR_URL = "https://mirrorchyan.com/zh/projects?rid=ok-sp&source=ok-sp_about"
VERSION = pyappify.app_version or "开发版"
CHECK_MS = 6000      # the startup check gives up after this
CHECK_TIMEOUT = 6    # seconds without an answer from a source
STALL_TIMEOUT = 15   # seconds without data before a download is cancelled
NOTES_LIMIT = 2200   # keep the update dialog compact if a release note grows long


def take_launcher_request(packaged, request):
    """Consume native launcher hints once. A CLI task always takes priority."""
    view = os.environ.pop('OKSP_LAUNCHER_VIEW', '')
    tag = os.environ.pop('OKSP_LAUNCHER_VERSION', '')
    method = os.environ.pop('OKSP_LAUNCHER_METHOD', '')
    legacy = os.environ.pop('OKSP_OPEN_UPDATES', '') == '1'
    if not packaged or request:
        return '', '', ''
    if view not in ('profiles', 'version'):
        view = 'updates' if legacy else ''
    return view, tag if view == 'version' else '', method


def newer_entries(entries, preview=False):
    try:current=Version(pyappify.app_version or '')
    except InvalidVersion:return []
    found={}
    for entry in entries or ():
        tag=entry.get('version') if isinstance(entry,dict) else None
        if not isinstance(tag,str) or not re.fullmatch(r'v?\d+\.\d+\.\d+(?:[-.]?[a-zA-Z]+[.\d-]*)?',tag):continue
        try:v=Version(tag)
        except InvalidVersion:continue
        if v<=current or (not preview and (v.is_prerelease or entry.get('prerelease'))):continue
        found[v]=entry
    return [found[v] for v in sorted(found,reverse=True)]


def rollback_target(tag):
    # Earlier archives predate the shared native launcher.
    if not isinstance(tag,str) or not re.fullmatch(r'v\d+\.\d+\.\d+',tag):return False
    try:return Version('0.2.15')<=Version(tag)<Version(pyappify.app_version or '')
    except InvalidVersion:return False


def backup_settings(panel,tag):
    root=Path(panel.session_root)
    base=root/'runtime'/'rollback-backups'
    base.mkdir(parents=True,exist_ok=True)
    dest=Path(tempfile.mkdtemp(prefix=f'{pyappify.app_version}-to-{tag}-',dir=base))
    files=[root/'settings-standard.json',*(root/'runtime'/'sessions').glob('*/settings-standard.json')]
    if panel.cfgpath not in files or not panel.cfgpath.is_file():
        raise OSError('未找到当前配置，已停止回退')
    for path in files:
        if not path.is_file():continue
        if not path.resolve().is_relative_to(root.resolve()):raise OSError('配置路径异常')
        target=dest/path.relative_to(root)
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(path,target)
    return dest


def newest(entries):
    return next(iter(newer_entries(entries)),None)


def notes_text(entry):
    """The update dialog shows only the release changelog, without boilerplate."""
    lang = i18n.get_language()
    raw_lines = pyappify.entry_notes(entry, lang) or []
    if not raw_lines and lang != 'zh_CN':
        raw_lines = pyappify.entry_notes(entry, 'zh_CN') or []
    raw="\n".join(raw_lines).strip()
    if not raw:return ''
    # QMessageBox uses plain text: strip Markdown markers instead of showing
    # literal ** / ` / [text](url) in the dialog.
    text=re.sub(r'\[([^\]]+)\]\(([^)]+)\)',r'\1（\2）',raw)
    text=re.sub(r'(?m)^\s*#{1,6}\s*','',text)
    text=re.sub(r'(?m)^\s*---+\s*$','',text)
    text=text.replace('**','').replace('__','').replace('`','')
    text=re.sub(r'\n{3,}','\n\n',text).strip()
    if lang!=i18n.DEFAULT_LANGUAGE:
        # A PyAppify manifest can contain a single Chinese update_note
        # even for releases shipped with translated changelog bullets.
        # Preserve bullet prefixes, foreign notes and unknown text verbatim.
        text=re.sub(r'(?m)^([ \t]*(?:[-*•][ \t]+)?)(\S[^\r\n]*?)([ \t]*)(?=\r?$)',
                    lambda m:m[1]+i18n.t(m[2])+m[3],text)
    if len(text)>NOTES_LIMIT:
        cut=text.rfind('\n',0,NOTES_LIMIT)
        if cut<NOTES_LIMIT//2:cut=NOTES_LIMIT
        text=text[:cut].rstrip()+i18n.t('\n\n……完整更新记录请前往发布页或关于页查看。')
    return text


def start_install(job_path):
    """Start PyAppify's applier for a downloaded package; it waits for this process to exit."""
    from pyappify import package_update
    folder = os.path.dirname(job_path)
    package_update._start_applier(os.path.join(folder, package_update.APPLY_SCRIPT), job_path, folder)


def download_size(value):
    """Decimal units for both byte counts and bytes per second."""
    for unit in ('B', 'KB', 'MB', 'GB'):
        if value < 1000 or unit == 'GB':
            return f'{value:.0f} B' if unit == 'B' else f'{value:.2f} {unit}'
        value /= 1000


class PackageSettings(QDialog):
    """Edit only the package install's local preferences. Never read back a key."""
    def __init__(self, parent):
        super().__init__(parent)
        from pyappify import package_update
        info = package_update.get_update_sources()
        self.setWindowTitle(i18n.t("OK-SP 更新设置"))
        self.setMinimumWidth(395)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        layout.addWidget(QLabel(i18n.t("更新来源")))
        self.source = QComboBox()
        self.source.addItem(i18n.t("自动（允许切换下载源）"), "")
        for item in info["sources"]:
            self.source.addItem(i18n.t({"github":"GitHub", "mirrorchyan":"Mirror 酱"}.get(item,item)), item)
        if info.get("chosen"):
            self.source.setCurrentIndex(max(0,self.source.findData(info["selected"])))
        self.initial = self.source.currentData()
        layout.addWidget(self.source)
        layout.addWidget(QLabel(i18n.t('GitHub 更新代理（仅影响检查和下载）')))
        self.proxy_mode=QComboBox()
        for title,mode in update_proxy.MODE_NAMES:self.proxy_mode.addItem(i18n.t(title),mode)
        self.proxy_address=QLineEdit(self)
        self.proxy_address.setPlaceholderText('http://127.0.0.1:7890')
        self.proxy_address.setMaxLength(512)
        try:self.initial_proxy=update_proxy.load()
        except ValueError:
            self.initial_proxy=None
            layout.addWidget(QLabel(i18n.t('更新代理设置无效，请在更新设置中重新保存。')))
        mode,address=self.initial_proxy or update_proxy.DEFAULT
        self.proxy_mode.setCurrentIndex(max(0,self.proxy_mode.findData(mode)))
        self.proxy_address.setText(address)
        self.proxy_mode.currentIndexChanged.connect(self._show_proxy)
        layout.addWidget(self.proxy_mode)
        layout.addWidget(self.proxy_address)
        self._show_proxy()
        self.key = QLineEdit(self)
        self.key.setEchoMode(QLineEdit.Password)
        self.clear_key = QCheckBox(i18n.t("清除本机保存的 CD-KEY"),self)
        self.clear_key.toggled.connect(self.key.setDisabled)
        if "mirrorchyan" in info["sources"]:
            layout.addWidget(QLabel(i18n.t("Mirror 酱 CD-KEY（可选，保存在本机）")))
            self.key.setPlaceholderText(i18n.t("已配置，留空保留原值" if info["has_mirrorchyan_cdk"] else "未配置，可使用 GitHub 下载"))
            layout.addWidget(self.key)
            layout.addWidget(self.clear_key)
            self.clear_key.setVisible(info["has_mirrorchyan_cdk"])
        else:
            self.key.hide()
            self.clear_key.hide()
        layout.addWidget(QLabel(i18n.t("指定 Mirror 酱后，下载失败时会先询问是否改用 GitHub。")))
        layout.addWidget(QLabel(i18n.t("在「关于」页查看版本、检查更新和安装。")))
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText(i18n.t("保存"))
        buttons.button(QDialogButtonBox.Cancel).setText(i18n.t("取消"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _show_proxy(self,*_):
        self.proxy_address.setVisible(self.proxy_mode.currentData()=='manual')

    def accept(self):
        from pyappify import package_update
        source = self.source.currentData()
        key = self.key.text().strip()
        try:
            proxy=update_proxy.validate(self.proxy_mode.currentData(),self.proxy_address.text())
        except ValueError as exc:
            QMessageBox.warning(self,i18n.t('更新设置'),i18n.t(str(exc)))
            return
        try:
            if proxy!=self.initial_proxy:
                self.initial_proxy=update_proxy.save(*proxy)
            if source != self.initial:
                package_update.set_update_source(source)
                self.initial = source
            if self.clear_key.isChecked() or key:
                package_update.set_mirrorchyan_cdk("" if self.clear_key.isChecked() else key)
        except (OSError, RuntimeError, ValueError):
            QMessageBox.warning(self,i18n.t("更新设置"),i18n.t("未能保存全部设置，请检查更新源和安装目录的写入权限。"))
            return
        self.key.clear()
        super().accept()


class Updates(QObject):
    checked = Signal(object, object, object)
    downloaded = Signal(object, object, object)

    def __init__(self, panel, packaged):
        super().__init__(panel)
        self.panel = panel
        self.packaged = packaged
        self.available = {}
        self.pause_checks = False
        self.offered = None
        self.once_source = None
        self.check_job = None   # cancel event of the running check
        self.job = None         # cancel event of the running download
        self.stage = None       # (version, job path) of a verified download
        self.installing = False
        self.closing = False
        self.checked.connect(self.on_checked)
        self.downloaded.connect(self.on_downloaded)
        self.meter = None
        self.progress_timer = QTimer(self)
        self.progress_timer.setInterval(250)
        self.progress_timer.timeout.connect(self.refresh_progress)
        self.prompt_timer = QTimer(self)
        self.prompt_timer.setInterval(1500)
        self.prompt_timer.timeout.connect(self.offer)
        self.install_timer = QTimer(self)
        self.install_timer.setInterval(1500)
        self.install_timer.timeout.connect(self.install)
        self.watch = QTimer(self)
        self.watch.setSingleShot(True)
        self.watch.timeout.connect(self.check_timeout)

        self.dialog = QDialog(panel)
        i18n.bind_attr(self.dialog, 'setWindowTitle', "更新 OK-SP")
        self.dialog.setMinimumWidth(420)
        layout = QVBoxLayout(self.dialog)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)
        self.label = QLabel()
        self.label.setTextFormat(Qt.PlainText)
        self.percent = QLabel()
        self.amount = QLabel()
        self.speed = QLabel()
        for item in (self.label, self.percent, self.speed):
            font = item.font()
            font.setBold(True)
            item.setFont(font)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(12)
        def row(left, right):
            line = QHBoxLayout()
            line.addWidget(left)
            line.addStretch()
            line.addWidget(right)
            layout.addLayout(line)
        self.cancel_button = QPushButton()
        i18n.bind_attr(self.cancel_button, 'setText', "取消更新")
        self.cancel_button.clicked.connect(self.dialog.reject)
        self.dialog.rejected.connect(self.cancel)
        row(self.label, self.percent)
        layout.addWidget(self.bar)
        row(self.amount, self.speed)
        dl_hint = QLabel()
        dl_hint.setWordWrap(True)
        i18n.bind_attr(dl_hint, 'setText', "下载时可继续使用助手，取消不会影响当前版本。")
        layout.addWidget(dl_hint)
        layout.addWidget(self.cancel_button, alignment=Qt.AlignRight)

    # --- checking -------------------------------------------------------------

    def startup(self, method=''):
        if not self.packaged or not self.panel.auto_update.isChecked() or method == 'MANUAL_UPDATE':
            return
        if method == 'AUTO_UPDATE_PRE_RELEASE':
            if hasattr(self.panel, 'preview_updates'):
                self.panel.preview_updates.setChecked(True)
            self.check(quiet=True, include_preview=True)
        else:
            self.check(quiet=True)

    def launcher_version(self, tag):
        """Resolve a native selection against this installation before offering it."""
        if not self.packaged or not pyappify.is_package_install() or self.closing:
            return
        if self.busy() or self.check_job or self.job or self.stage or self.installing:
            self.report('请先停止任务，再切换版本。')
            return
        if rollback_target(tag):
            self.refresh_choices(tag)
            if self.panel.history.currentData() == tag:
                self.select_version()
                return
        elif (isinstance(tag, str) and LAUNCHER_TAG.fullmatch(tag)
              and newer_entries([dict(version=tag)], True)):
            self.panel.preview_updates.setChecked('.dev' in tag)
            self.check(target=tag)
            return
        self.report('所选版本当前不可用，请刷新后重试。')

    def refresh_choices(self,selected=None):
        if hasattr(self.panel,'refresh_versions'):
            self.panel.refresh_versions(self.available,selected)

    def can_select(self,tag):
        return self.packaged and (tag in self.available or rollback_target(tag)) and not (
            self.check_job or self.job or self.stage or self.installing or self.closing)

    def select_version(self):
        tag=self.panel.history.currentData()
        if not self.can_select(tag):return
        if rollback_target(tag):
            if not pyappify.is_package_install():
                self.manage_versions()
                return
            if self.busy():
                self.report('请先停止任务，再回退版本。')
                return
            self.offered=None
            self.prompt_timer.stop()
            self.once_source=None
            box=QMessageBox(self.panel)
            box.setWindowTitle(i18n.t('确认回退 OK-SP'))
            box.setText(f'{pyappify.app_version} → {tag}')
            box.setInformativeText(i18n.t('将从 GitHub 下载并校验完整包，备份各会话设置后安装并重启。旧版可能不支持部分新设置。'))
            pause=QCheckBox(i18n.t('暂停当前会话的启动检查（可在设置中恢复）'),box)
            pause.setEnabled(self.panel.auto_update.isChecked())
            box.setCheckBox(pause)
            confirm=box.addButton(i18n.t('确认回退'),QMessageBox.AcceptRole)
            box.setDefaultButton(box.addButton(i18n.t('取消'),QMessageBox.RejectRole))
            box.exec()
            if box.clickedButton()!=confirm or not self.can_select(tag) or self.busy():return
            self.pause_checks=pause.isChecked()
            self.download(tag,source='github')
            return
        self.offered=self.available[tag]
        self.report(f"已选择 {tag}，助手空闲后确认安装。")
        self.prompt_timer.start()
        self.offer()

    def clear_preview(self,checked):
        if checked:return
        self.available={t:e for t,e in self.available.items() if newer_entries([e])}
        if self.offered and self.offered['version'] not in self.available:
            self.offered=None
            self.prompt_timer.stop()
            self.report('已切回正式版，可重新检查。')
        self.refresh_choices()

    def check(self, quiet=False, *, source=None, include_preview=False, target=None):
        if self.check_job or self.job or self.stage or self.installing or self.closing:
            return
        if not pyappify.app_version:
            self.report("源码运行无版本号，请在 GitHub 查看正式版。")
            return
        self.prompt_timer.stop()
        self.panel.update_button.setEnabled(False)
        self.panel._update_status_raw = "正在检查新版本…"
        self.panel.update_status.setText(i18n.translate_event("正在检查新版本…"))
        cancel = self.check_job = threading.Event()
        self.quiet_check = quiet
        self.once_source = source
        self.offered=None
        self.available.clear()
        self.refresh_choices()
        toggle=getattr(self.panel,'preview_updates',None)
        preview=bool(include_preview or (not quiet and toggle and toggle.isChecked()))
        if toggle:toggle.setEnabled(False)
        self.watch.start(CHECK_MS if quiet else CHECK_MS*3)

        def work():
            try:
                entries = update_sources.versions(preview, CHECK_TIMEOUT, cancel, source)
                options=newer_entries(entries,preview)
                if target is not None:
                    options=[e for e in options if e['version']==target]
                    if not options:
                        self.checked.emit(cancel, None, '所选版本当前不可用，请刷新后重试。')
                        return
            except InterruptedError:
                return
            except update_sources.MirrorUnavailable as e:
                # A generic source fallback must not offer a different release.
                error = "Mirror 酱 · " + str(e) if target else update_sources.MirrorUnavailable(str(e))
                self.checked.emit(cancel, None, error)
            except Exception as e:
                self.checked.emit(cancel, None, "检查失败 · " + (str(e) or type(e).__name__))
            else:
                self.checked.emit(cancel, options, "")

        threading.Thread(target=work, daemon=True).start()

    def check_timeout(self):
        if self.check_job:
            self.check_job.set()
            self.check_job = None
            self.panel.update_button.setEnabled(True)
            if hasattr(self.panel,'preview_updates'):self.panel.preview_updates.setEnabled(True)
            self.report("检查超时，已跳过。可在「关于」重新检查。")

    def on_checked(self, cancel, entry, error):
        if cancel is not self.check_job or self.closing:
            return
        self.check_job = None
        self.watch.stop()
        self.panel.update_button.setEnabled(True)
        if hasattr(self.panel,'preview_updates'):self.panel.preview_updates.setEnabled(True)
        entries=entry if isinstance(entry,list) else [entry] if entry else []
        self.available={e['version']:e for e in entries}
        entry=next(iter(entries),None)
        self.offered = entry
        self.refresh_choices(entry['version'] if entry else None)
        if isinstance(error, update_sources.MirrorUnavailable):
            self.mirror_problem(error, quiet=self.quiet_check)
            return
        if not entry:
            self.report(error or f"当前已是最新正式版  ·  {VERSION}")
        elif not self.packaged:
            self.report(f"发现 {entry['version']}，请从 GitHub 更新源码。")
        else:
            self.report(f"发现 {entry['version']}，助手空闲且窗口在前台时提示安装。")
            self.prompt_timer.start()
            self.offer()

    def report(self, text):
        self.panel._update_status_raw = text
        self.panel.update_status.setText(i18n.translate_event(text))
        self.panel.note(text)

    def busy(self):
        p = self.panel
        suite=getattr(p,'suite',None)
        return getattr(getattr(p,"child_control",None),"active",False) or p.running or p.entering or p.brewing or p.worker.preparing or bool(suite and (suite.running or suite.patrol.active))

    def ready(self):
        p = self.panel
        return not self.busy() and p.isActiveWindow() and not QApplication.activeModalWidget()

    def manage_versions(self):
        from pyappify.updates import uses_launcher
        p = self.panel
        if self.busy() or self.check_job or self.job or self.stage or self.installing or self.closing:
            p.note("请等当前任务或更新结束后再打开版本管理。")
            return
        try:
            if uses_launcher():
                if not pyappify.show_pyappify():
                    QMessageBox.warning(p,i18n.t("版本管理"),i18n.t("未能打开 PyAppify 启动器。"))
            elif pyappify.is_package_install():
                dialog = PackageSettings(p)
                try:
                    if dialog.exec() == QDialog.Accepted:
                        self.once_source = None
                        self.report("更新设置已保存，可在「关于」页检查更新。")
                        return True
                finally:
                    dialog.deleteLater()
            else:
                p.switchTo(p.pages['about'])
        except (OSError, RuntimeError, ValueError):
            QMessageBox.warning(p,i18n.t("版本管理"),i18n.t("无法打开版本管理，请检查启动器和安装包配置。"))

    # --- offering and downloading ---------------------------------------------

    def offer(self):
        if self.closing or self.job or self.stage or not self.offered or not self.ready():
            return
        self.prompt_timer.stop()
        p = self.panel
        entry = self.offered
        notes = notes_text(entry)
        box = QMessageBox(p)
        box.setWindowTitle(i18n.t("发现 OK-SP 新版本"))
        box.setTextFormat(Qt.PlainText)
        box.setText(f"{VERSION}  →  {entry['version']}")
        box.setInformativeText((i18n.t('测试版本，功能可能不稳定。\n') if not newest([entry]) else '')+(notes or i18n.t('发现新版本。')))
        install = box.addButton(i18n.t("下载并安装"), QMessageBox.AcceptRole)
        manager = None
        if pyappify.is_package_install():
            from pyappify.updates import uses_launcher
            manager = box.addButton(i18n.t("打开启动器" if uses_launcher() else "更新设置（CD-KEY）"), QMessageBox.ActionRole)
        later = box.addButton(i18n.t("稍后再说"), QMessageBox.RejectRole)
        box.setDefaultButton(later)
        box.exec()
        clicked = box.clickedButton()
        if manager is not None and clicked == manager:
            self.manage_versions()
            return
        if clicked != install or self.closing:
            self.once_source = None
            self.report(f"已暂缓更新至 {entry['version']}。可随时重新检查。")
            return
        source, self.once_source = self.once_source, None
        self.download(entry["version"], source=source)

    def mirror_problem(self, error, version=None, quiet=False):
        self.report("Mirror 酱 · " + str(error))
        if quiet or self.closing or self.busy():
            return
        box = QMessageBox(self.panel)
        box.setWindowTitle(i18n.t("Mirror 酱更新"))
        box.setTextFormat(Qt.PlainText)
        box.setText(i18n.translate_event(str(error)))
        box.setInformativeText(i18n.t("本次改用 GitHub 不会修改已保存的更新来源。"))
        edit = box.addButton(i18n.t("修改密钥" if version else "更新设置"), QMessageBox.ActionRole)
        github = box.addButton(i18n.t("本次用 GitHub"), QMessageBox.ActionRole)
        cancel = box.addButton(i18n.t("取消"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked == edit:
            if self.manage_versions() and not self.closing:
                self.check()
        elif clicked == github and not self.closing and not self.busy():
            if version:
                self.download(version, source="github")
            else:
                self.check(source="github")

    def download(self, version, *, source=None):
        if self.job or self.installing or self.stage or self.closing:return
        self.prompt_timer.stop()
        self.download_version = version
        cancel = self.job = threading.Event()
        self.panel.update_button.setEnabled(False)
        self.refresh_choices(version)
        self.download_source = source
        meter = self.meter = update_sources.DownloadProgress()
        self.refresh_progress()
        self.progress_timer.start()
        self.dialog.show()
        self.report(f"正在下载 {version}…")

        def work():
            try:
                result = update_sources.download(version, STALL_TIMEOUT, cancel, source, progress=meter)
            except InterruptedError:
                if not cancel.is_set():
                    self.downloaded.emit(cancel, None, "下载中断，请重新尝试。")
            except update_sources.MirrorUnavailable as e:
                self.downloaded.emit(cancel, None, update_sources.MirrorUnavailable(str(e)))
            except Exception as e:
                self.downloaded.emit(cancel, None, str(e) or type(e).__name__)
            else:
                self.downloaded.emit(cancel, (version, result["job_path"]), "")

        threading.Thread(target=work, daemon=True).start()

    def refresh_progress(self):
        if self.meter is None:
            return
        phase, done, total, speed = self.meter.snapshot()
        if phase == 'verifying':
            title = "正在校验 {version}…"
        elif self.download_source == 'github':
            title = "正在从 GitHub 下载 {version}…"
        else:
            title = "正在下载 {version}…"
        self.label.setText(i18n.t(title, version=self.download_version))
        if total and done <= total:
            percent = done * 100 // total
            self.bar.setRange(0, 100)
            self.bar.setValue(percent)
            self.percent.setText(f"{percent}%")
            self.amount.setText(f"{download_size(done)} / {download_size(total)}")
        else:
            self.bar.setRange(0, 0)
            self.percent.clear()
            self.amount.setText(i18n.t("正在连接下载源…") if phase == 'connecting' else
                                i18n.t("已下载 {size}", size=download_size(done)))
        self.speed.setText(f"{download_size(speed)}/s" if speed is not None else "")

    def finish_download(self):
        self.progress_timer.stop()
        self.meter = self.job = None
        self.dialog.hide()

    def cancel(self):
        if self.job:
            self.job.set()
            self.finish_download()
            self.panel.update_button.setEnabled(True)
            self.refresh_choices()
            self.report("已取消更新，继续使用当前版本。")

    def on_downloaded(self, cancel, stage, error):
        if cancel is not self.job or self.closing:
            return
        self.finish_download()
        self.panel.update_button.setEnabled(True)
        if stage is None:
            self.refresh_choices()
            if isinstance(error, update_sources.MirrorUnavailable):
                self.mirror_problem(error, self.download_version)
                return
            self.report("更新已取消 · " + error)
            QMessageBox.warning(self.panel, i18n.t("未安装更新"), i18n.translate_event(error))
            return
        self.stage = stage
        self.report(f"{stage[0]} 已下载并校验。助手空闲且窗口在前台时安装并重启。")
        self.install_timer.start()
        self.install()

    # --- installing -----------------------------------------------------------

    def install(self):
        if not self.stage or self.closing or not self.ready():
            return
        self.install_timer.stop()
        version, job_path = self.stage
        self.installing = True
        paused=False
        try:
            if rollback_target(version):
                dest=backup_settings(self.panel,version)
                self.panel.note(f'回退设置已备份到 {dest}')
                if self.pause_checks and self.panel.auto_update.isChecked():
                    self.panel.auto_update.setChecked(False)
                    paused=True
                    if self.panel.config_write_blocked:raise OSError('无法保存启动检查设置')
            start_install(job_path)
        except (OSError,RuntimeError,ValueError) as e:
            if paused:self.panel.auto_update.setChecked(True)
            self.installing = False
            self.stage = None
            self.refresh_choices()
            self.report("更新已取消 · " + str(e))
            QMessageBox.warning(self.panel, i18n.t("未安装更新"), i18n.translate_event(str(e)))
            return
        # PyAppify replaces the files once OK-SP has exited, then starts it again.
        self.installing = False
        self.closing = True
        self.report(f"正在安装 {version}，助手将重启。")
        self.panel.close()

    def shutdown(self):
        self.closing = True
        for timer in (self.prompt_timer, self.install_timer, self.watch):
            timer.stop()
        for event in (self.check_job, self.job):
            if event:
                event.set()
        self.check_job = None
        self.finish_download()
