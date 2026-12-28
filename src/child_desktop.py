"""Local Windows child desktop, standalone or attached to the main assistant."""
import time
from pathlib import Path

from PySide6.QtCore import QLockFile, Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout,
                               QLabel, QMessageBox, QPushButton, QVBoxLayout, QGridLayout, QGroupBox)
from shiboken6 import isValid as _qt_is_valid

import child_startup
import i18n

SIZES=((1920,1080),(1280,720))


def configure_control(rdp,mstsc,width,height):
    """Configure only a child connection. Never fall back to normal RDP."""
    if (width,height) not in SIZES:raise ValueError('不支持的子会话分辨率')
    rdp.Server='localhost'
    rdp.DesktopWidth=width
    rdp.DesktopHeight=height
    options=rdp.AdvancedSettings9
    options.SmartSizing=True
    options.EnableCredSspSupport=True
    options.RedirectDrives=False
    options.RedirectPrinters=False
    options.RedirectClipboard=False
    rdp.SecuredSettings3.KeyboardHookMode=1
    extended=rdp.QueryInterface(mstsc.IMsRdpExtendedSettings)
    extended.Property['ConnectToChildSession']=True
    if not extended.Property['ConnectToChildSession']:
        raise RuntimeError('未能确认本机子会话模式，已取消连接。')


def prepare_viewer():
    # The pinned ok-script view hosts the native ATL control. Use its window
    # management only, without the upstream credential or certificate helpers.
    try:
        import comtypes.client
    except ModuleNotFoundError as exc:
        if exc.name not in ('comtypes','comtypes.client'):raise
        raise RuntimeError('当前助手的 Python 环境缺少 comtypes。请更新或重新安装完整包。'
                           '源码运行时，请在启动助手的环境中安装 requirements.txt。') from exc
    from ok.ui.qt.child_session import rdp_view

    class LocalView(rdp_view.RdpView):
        def start(self,size):
            self._create_control()
            configure_control(self._rdp,rdp_view._mstsc(),*size)
            self._session_active=True
            self._sync_native_window()
            try:self._rdp.Connect()
            except Exception:
                self._session_active=False
                self._sync_native_window()
                raise
    return LocalView


def windows():
    from ok.child_session import win_api
    return win_api


def can_switch(panel):
    updates=panel.updates
    return not (getattr(getattr(panel,'child_control',None),'active',False)
                or panel.suite.running or panel.suite.busy() or panel.worker.probe
                or getattr(panel,'pending_command',False) or getattr(panel,'managed_task',False)
                or updates.installing or updates.job or updates.stage or updates.check_job or panel.next_session)


def _prepare(panel,api):
    if api.in_child_session()[0]:
        raise RuntimeError('已在本机子会话内，请直接在这里启动游戏。')
    view=prepare_viewer()
    if not api.is_enabled():
        if not api.is_elevated():
            raise RuntimeError('首次启用 Windows 子会话需要管理员权限。请用管理员身份打开 OK-SP 后再试。')
        if QMessageBox.question(panel,i18n.t('启用 Windows 子会话？'),
                i18n.t('此操作会为本机启用 Windows 子会话，关闭助手后仍然有效。不会修改远程桌面证书或保存密码。是否启用？'),
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return None
        if not api.enable(True) or not api.is_enabled():
            raise RuntimeError('Windows 未启用子会话，请检查系统版本、权限和组策略。')
    return view


def request_desktop(panel):
    """Preview the hosted desktop, or use the original standalone handoff."""
    if getattr(panel,'child_mode',False):
        try:_host(panel).preview()
        except Exception as exc:QMessageBox.warning(panel,i18n.t('独立桌面不可用'),i18n.translate_event(str(exc)))
        return
    if not can_switch(panel):
        QMessageBox.information(panel,i18n.t('暂时无法切换'),i18n.t('请先停止任务并等候当前操作结束。'))
        return
    try:
        if not _prepare(panel,windows()):return
    except Exception as exc:
        QMessageBox.warning(panel,i18n.t('独立桌面不可用'),
                            i18n.t('请检查 Windows 远程桌面组件和 OK-SP 运行依赖。')+'\n'+i18n.translate_event(str(exc)))
        return
    if QMessageBox.question(panel,i18n.t('切换到独立桌面（测试）？'),
            i18n.t('将关闭当前助手，打开本机独立桌面。请在里面重新打开 OK-SP 和游戏。\n'
                   '已打开的游戏不会转移，也不会被关闭。请先自行退出主桌面的游戏。\n'
                   '切换后请在独立桌面内使用 F8 停止任务。'),
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
    if not can_switch(panel):
        QMessageBox.information(panel,i18n.t('暂时无法切换'),i18n.t('任务状态已变化，请停止任务后再试。'))
        return
    panel.open_child_desktop=True
    if not panel.close():panel.open_child_desktop=False


class Desktop(QDialog):
    """Viewer only. Game detection and all input run inside the child Windows session."""
    def __init__(self,view,settings=None,host=None):
        super().__init__()
        self.host=host
        self.authenticated=False
        self._state_spec=('尚未连接',{})
        self._cleanup_spec=('',{})
        i18n.bind_attr(self,'setWindowTitle','OK-SP · 独立桌面（测试）')
        self.setWindowFlags(Qt.Window|Qt.WindowMinMaxButtonsHint|Qt.WindowCloseButtonHint)
        self.resize(1060,690)
        root=QVBoxLayout(self)
        bar=QHBoxLayout()
        root.addLayout(bar)
        self.state=QLabel()
        bar.addWidget(self.state,1)
        self.resolution=QComboBox()
        self.resolution.addItems([f'{w} × {h}' for w,h in SIZES])
        bar.addWidget(self.resolution)
        self.observe=QCheckBox()
        i18n.bind_attr(self.observe,'setText','仅观看')
        bar.addWidget(self.observe)
        self.connect_button=QPushButton()
        i18n.bind_attr(self.connect_button,'setText','连接本机子会话')
        self.connect_button.clicked.connect(self.start)
        bar.addWidget(self.connect_button)
        self.intro=QLabel()
        if host:
            i18n.bind_attr(self.intro,'setText','在主助手开始任务时会自动连接，也可在此提前选择分辨率并登录。')
            i18n.bind_attr(self.observe,'setToolTip','取消勾选可在预览中操作游戏或确认 Windows 提示。主助手按 F8 停止任务。')
        else:
            i18n.bind_attr(self.intro,'setText','使用独立桌面\n\n选择分辨率后，点击右上角「连接本机子会话」。\n'
                                                 '按照 Windows 提示登录，然后在此桌面重新打开 OK-SP 和游戏。\n'
                                                 '开始任务后可勾选「仅观看」，避免无意操作游戏。')
            i18n.bind_attr(self.observe,'setToolTip','阻止本窗口向独立桌面传入键鼠。手动操作或按 F8 前请取消勾选。')
        self.intro.setAlignment(Qt.AlignCenter)
        self.intro.setWordWrap(True)
        root.addWidget(self.intro,1)
        self.settings=settings
        saved=child_startup.load_selection(settings) if settings else []
        self.choices={}
        self.options=QGroupBox()
        if host:
            i18n.bind_attr(self.options,'setTitle','仅在手动连接并确认后清理自启程序（自动连接时跳过）')
        else:
            i18n.bind_attr(self.options,'setTitle','新建独立桌面时关闭这些自启程序（可选）')
        grid=QGridLayout(self.options)
        for i,name in enumerate(child_startup.APPS):
            box=QCheckBox()
            i18n.bind_attr(box,'setText',name)
            box.setChecked(name in saved)
            grid.addWidget(box,i//3,i%3)
            self.choices[name]=box
        warning=QLabel()
        i18n.bind_attr(warning,'setText','登录后 3 分钟内会强制结束勾选的程序，包括期间手动打开的同名程序。'
                                        '程序可能短暂出现，未保存的内容可能丢失。重连时跳过，主桌面启动项保持不变。')
        warning.setWordWrap(True)
        grid.addWidget(warning,grid.rowCount(),0,1,3)
        root.addWidget(self.options)
        self.cleanup=None
        self.cleanup_timer=QTimer(self)
        self.cleanup_timer.setInterval(2000)
        self.cleanup_timer.timeout.connect(self.scan_startup)
        self.cleanup_status=QLabel()
        bar.addWidget(self.cleanup_status)
        self.cancel_cleanup=QPushButton()
        i18n.bind_attr(self.cancel_cleanup,'setText','停止清理')
        self.cancel_cleanup.hide()
        self.cancel_cleanup.clicked.connect(self.stop_cleanup)
        bar.addWidget(self.cancel_cleanup)
        self.view=view(self)
        self.view.hide()
        root.addWidget(self.view,1)
        hint=QLabel()
        if host:
            i18n.bind_attr(hint,'setText','请在主助手控制任务，按 F8 停止。需要手动操作游戏时取消「仅观看」。'
                                          '可最小化此预览，请勿最小化游戏。')
        else:
            i18n.bind_attr(hint,'setText','在此桌面打开 OK-SP 和游戏，保持游戏窗口可见。切回主桌面即可使用自己的鼠标。'
                                          '结束时先在此停止任务，退出游戏和助手，再从 Windows 开始菜单注销此桌面。')
        hint.setWordWrap(True)
        root.addWidget(hint)
        self.view.connected.connect(self.connected)
        self.view.login_complete.connect(self.logged_in)
        self.view.logon_error.connect(lambda code:self._set_state('请检查 Windows 登录状态（{code}）',code=code))
        self.view.disconnected.connect(self.disconnected)
        self.observe.toggled.connect(self.view.set_view_only)
        self.active=False
        self._set_state('尚未连接')
        i18n.on_change(self._retranslate)

    def _set_state(self,text,**kwargs):
        self._state_spec=(text,kwargs)
        if _qt_is_valid(self.state):
            self.state.setText(i18n.t(text,**kwargs) if text else '')

    def _set_cleanup_status(self,text,**kwargs):
        self._cleanup_spec=(text,kwargs)
        if _qt_is_valid(self.cleanup_status):
            self.cleanup_status.setText(i18n.t(text,**kwargs) if text else '')

    def _retranslate(self):
        if not _qt_is_valid(self):return
        self._set_state(self._state_spec[0],**self._state_spec[1])
        self._set_cleanup_status(self._cleanup_spec[0],**self._cleanup_spec[1])

    def set_active(self,active):
        self.active=active
        self.connect_button.setEnabled(not active)
        self.resolution.setEnabled(not active)
        self.options.setVisible(not active)
        self.intro.setVisible(not active)
        self.view.setVisible(active)

    def connected(self):
        self.set_active(True)
        self._set_state('已连接 · 等待 Windows 登录')

    def logged_in(self):
        if not self.active:return
        self.authenticated=True
        if self.host:
            self.observe.setChecked(True)
            self._set_state('已登录 · 请在主助手控制任务')
        else:self._set_state('已登录 · 请在此桌面打开 OK-SP 和游戏')
        if self.active and self.cleanup and self.cleanup.begin():
            self.cancel_cleanup.show()
            self.cleanup_timer.start()
            self.scan_startup()

    def scan_startup(self):
        if not self.cleanup:return
        try:
            running=self.cleanup.scan()
        except Exception:
            self.stop_cleanup()
            self._set_cleanup_status('无法核对会话，已停止清理')
            return
        self._set_cleanup_status('已结束 {stopped} 个进程 · 失败 {failed}',
                                 stopped=self.cleanup.stopped,failed=len(self.cleanup.failed))
        if not running:self.stop_cleanup()

    def stop_cleanup(self):
        self.cleanup_timer.stop()
        self.cancel_cleanup.hide()
        self.cleanup=None

    def start(self,*,automatic=False):
        if self.active:return
        self._set_cleanup_status('')
        try:
            api=windows()
            if not api.is_enabled() or api.in_child_session()[0]:
                raise RuntimeError('请在主桌面启用 Windows 子会话后再试。')
            names=[name for name,box in self.choices.items() if box.isChecked()]
            if names and not automatic and api.child_session_id() is None:
                display_names=', '.join(i18n.t(n) for n in names) if i18n.get_language()=='en_US' else '、'.join(names)
                if QMessageBox.question(self,i18n.t('确认清理新建子会话的自启程序？'),
                        i18n.t('登录后 3 分钟内将强制结束以下程序，未保存的内容可能丢失。')+'\n'+display_names,
                        QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
                if api.child_session_id() is None:self.cleanup=child_startup.Cleanup(api,names)
            if names and not self.cleanup:self._set_cleanup_status('已跳过自启清理')
            if not automatic and self.settings and names!=child_startup.load_selection(self.settings):
                try:child_startup.save_selection(self.settings,names)
                except OSError:QMessageBox.warning(self,i18n.t('保存失败'),i18n.t('自启程序选择仅对本次连接生效。'))
            if self.host:self.observe.setChecked(False)
            self.set_active(True)
            self._set_state('正在连接本机子会话…')
            self.view.start(SIZES[self.resolution.currentIndex()])
        except Exception as exc:
            if automatic:
                self.set_active(False)
                self._set_state('连接失败')
                raise
            self.disconnected(None)
            QMessageBox.warning(self,i18n.t('连接失败'),i18n.translate_event(str(exc)))

    def disconnected(self,code):
        self.authenticated=False
        self.stop_cleanup()
        self.set_active(False)
        if code is None:
            self._set_state('连接失败')
            raw='连接失败'
        else:
            self._set_state('已断开（{code}）· 可重新连接',code=code)
            raw=f'已断开（{code}）· 可重新连接'
        if self.host:self.host.lost(raw)

    def closeEvent(self,event):
        prompt=i18n.t('断开连接将停止主助手的子会话任务，游戏仍可能继续运行。仍要断开吗？' if self.host else
                      '断开预览不会注销子会话，里面的程序可能继续运行。请确认已停止任务。仍要断开吗？')
        if self.active and QMessageBox.question(self,i18n.t('断开独立桌面？'),prompt,
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            event.ignore()
            return
        self.stop_cleanup()
        event.accept()
        if self.host:
            host=self.host
            host.lost('已关闭独立桌面')
            host.release()

    def reject(self):
        # Escape must not tear down the viewer without a disconnect warning.
        self.close()


class _Host:
    """Keep one non-modal viewer per panel and dispatch only after Windows login."""
    def __init__(self,panel):
        self.panel=panel
        self.dialog=None
        self.pending=None
        self.bound=None
        self.timer=QTimer()
        self.timer.timeout.connect(self.poll)

    def preview(self):
        if self.dialog is None:
            api=windows()
            if _active_child(api):
                QMessageBox.information(self.panel,i18n.t('已复用子会话'),i18n.t('请切换到已连接的独立桌面窗口查看。'))
                return
            view=_prepare(self.panel,api)
            if not view:return
            self.open(view)
        self.dialog.showNormal()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def open(self,view):
        settings=Path(self.panel.cfgpath).with_name('settings-child-desktop.json')
        self.dialog=Desktop(view,settings,self)
        self.dialog.show()

    def connect(self,ready,failed):
        if self.pending:
            failed('正在连接独立桌面，请勿重复启动')
            return
        self.pending=(ready,failed)
        self.bound=None
        self.deadline=time.monotonic()+180
        self.timer.start(0)

    def poll(self):
        # The native control may pump a nested event loop while asking for
        # credentials. Never start a second connection from such a loop.
        self.timer.stop()
        request=self.pending
        control=self.panel.child_control
        if not request and not (self.bound and control.active):
            self.bound=None
            return
        try:
            api=windows()
            sid=_active_child(api)
            if not request:
                if sid!=self.bound:self.lost('独立桌面连接已中断')
                else:self.timer.start(500)
                return
            if time.monotonic()>=self.deadline:
                self.lost('等待 Windows 登录超时，请登录后重新开始任务。')
                return
            dialog=self.dialog
            if not sid and not dialog:
                view=_prepare(self.panel,api)
                if self.pending is not request:return
                if not view:
                    self.lost('已取消启用 Windows 子会话')
                    return
                self.open(view)
                dialog=self.dialog
            if dialog and not dialog.active:
                dialog.showNormal()
                dialog.start(automatic=True)
                sid=None
            if self.pending is not request:return
            if not sid or (dialog and not dialog.authenticated):
                self.timer.start(250)
                return
        except Exception as exc:
            if self.pending is request:self.lost('独立桌面连接失败 · '+str(exc))
            return
        self.pending=None
        self.bound=sid
        self.timer.start(500)
        request[0](sid)

    def lost(self,message):
        pending,bound=self.pending,self.bound
        self.cancel()
        if pending:pending[1](message)
        elif bound and self.panel.child_control.active:self.panel.child_control.stop()

    def cancel(self):
        self.pending=self.bound=None
        self.timer.stop()

    def release(self):
        dialog,self.dialog=self.dialog,None
        if dialog:
            dialog.host=None
            dialog.stop_cleanup()
            dialog.hide()
            dialog.view.dispose()
            dialog.deleteLater()


def _active_child(api):
    if api.in_child_session()[0]:
        raise RuntimeError('已在子会话内，不能再次连接子会话。')
    sid=api.child_session_id()
    if sid and sid!=api.current_session_id() and api.session_state(sid)=='Active':
        return sid
    return None


def _host(panel):
    if getattr(panel,'_desktop_host',None) is None:panel._desktop_host=_Host(panel)
    return panel._desktop_host


def ensure_connected(panel,ready,failed):
    """Call ready(session_id) on the GUI thread once, or failed(reason)."""
    _host(panel).connect(ready,failed)


def cancel_connect(panel):
    """Cancel pending dispatch. A late login can never start the old task."""
    host=getattr(panel,'_desktop_host',None)
    if host:host.cancel()


def dispose_desktop(panel):
    host=getattr(panel,'_desktop_host',None)
    if host:
        host.cancel()
        host.release()
        panel._desktop_host=None


def view_lock(runtime):
    import os,win32ts
    sid=win32ts.ProcessIdToSessionId(os.getpid())
    return QLockFile(str(Path(runtime)/f'child-view-{sid}.lock'))


def viewer_running(runtime):
    lock=view_lock(runtime)
    if lock.tryLock(0):
        lock.unlock()
        return False
    return lock.error()==QLockFile.LockError.LockFailedError


def offer_reconnect(runtime,app_lock):
    """Allow access to a disconnected guest without starting a second worker."""
    try:
        api=windows()
        child=api.child_session_id()
        if child is None or api.in_child_session()[0]:return False
        pid,_,_=app_lock.getLockInfo()
        if not pid or api.process_session_id(pid)!=child:return False
    except (OSError,ImportError,TypeError,ValueError):
        return False
    if QMessageBox.question(None,i18n.t('重新连接独立桌面？'),
            i18n.t('OK-SP 正在 Windows 子会话中运行。要打开独立桌面窗口吗？'),
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
        show_desktop(runtime)
    return True


def show_desktop(runtime,app_lock=None):
    lock=view_lock(runtime)
    if not lock.tryLock(0):
        QMessageBox.information(None,i18n.t('独立桌面'),i18n.t('请切换到已经打开的独立桌面窗口。'))
        return
    try:
        if app_lock is not None:app_lock.unlock()
        dialog=Desktop(prepare_viewer(),Path(runtime).parent/'settings-child-desktop.json')
        try:dialog.exec()
        finally:dialog.view.dispose()
    except Exception as exc:
        QMessageBox.warning(None,i18n.t('独立桌面不可用'),i18n.translate_event(str(exc)))
    finally:lock.unlock()
