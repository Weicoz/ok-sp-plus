import os,sys,time,json,logging,traceback,ctypes
from pathlib import Path
ROOT=Path(__file__).resolve().parent
# Keep the public launcher at the checkout root. Prefer the current modules
# over loose .py files left by an older portable installation.
sys.path.insert(0,str(ROOT/'src'))
# PyAppify stores the Standard checkout and its ignored user files here.
PACKAGED=(ROOT.name=='working' and ROOT.parent.name=='ok-sp' and ROOT.parent.parent.name=='apps')
SCHEDULE_WAKE=next((s.partition('=')[2] for s in sys.argv[1:] if s.startswith('--schedule-wake=')),'')
CHILD_EXECUTOR=len(sys.argv)==3 and sys.argv[1]=='--child-executor'
if (SCHEDULE_WAKE or CHILD_EXECUTOR) and PACKAGED:
    os.environ.update(PYAPPIFY_APP_JSON_PATH=str(ROOT.parent/'app.json'),PYAPPIFY_APP_PROFILE='Standard',
                      PYAPPIFY_UPGRADEABLE='0')
HOME=CONFIG=ROOT
COMMAND_OUTPUT=sys.stdout
LOGS=RUNTIME=ROOT/'runtime'
os.chdir(HOME)
for directory in (CONFIG,LOGS,RUNTIME):
    directory.mkdir(exist_ok=True)
if sys.stdout is None or PACKAGED:
    sys.stdout=sys.stderr=open(LOGS/'assistant.log',"a",encoding="utf-8",buffering=1)
from screen import w, win32con, win32process, is_game, locate, read_only
import game_start
import managed_session
from actions import down, DEFAULTS, normalize_story_settings
from worker import Worker
from coffee import Coffee
from daily import Daily
from daily_vision import Plan as DailyPlan, DEFAULT_GROUP, DEFAULT_NAME, DEFAULT_BUDGET, MAX_BUDGET
from entry import AUTH,PERMISSION,STOP
import launcher_ui
import server_profile
import detail_log
from dataclasses import asdict
from vine import VinePlan
from vine_rules import DEFAULT_STRATEGY
from affairs import Plan, COFFEE_ESTIMATE, ACTIVITY_CAP
from queue_ledger import BY_BALANCE
from panel_kit import Shell, RunIcon
from plan_tools import TASK_PREFERENCES
from task_plan import TASKS
import psutil
from PySide6.QtCore import Qt,QTimer,Signal,QLockFile,QSignalBlocker
from PySide6.QtGui import QPixmap,QImage,QIcon
from PySide6.QtWidgets import QApplication,QMessageBox,QSystemTrayIcon
from qfluentwidgets import Theme, setTheme
import dashboard
from update_ui import Updates, VERSION, take_launcher_request
from config_store import backup_corrupt as _backup_corrupt_config, atomic_write_text as _atomic_write_text
import resilience
import i18n

CONNECTION_LABELS = {
    'child_running': ('子会话运行中', '#2ac88a'),
    'child_idle': ('子会话待命', '#4299ed'),
    'disconnected': ('未连接', '#888b97'),
    'read_only': ('仅识别', '#dc9c39'),
    'minimized': ('已最小化', '#dc9c39'),
    'foreground': ('游戏前台', '#2ac88a'),
    'background': ('游戏后台', '#4299ed'),
}
TIMING_LABELS = {
    'assistant': '助手',
    'patrol': '巡游',
    'inventory_scan': '背包扫描',
}


def close_startup_launcher():
    """Ask only the PyAppify window that launched this installation to close."""
    import pyappify
    if not PACKAGED:
        return
    package=pyappify.is_package_install()
    if package:
        try:
            pid=int(os.environ.pop('OKSP_NATIVE_PARENT','0'))
        except ValueError:
            return
    else:
        pid=pyappify.pid
    if not pid or (not package and not pyappify.pyappify_executable):
        return
    try:
        parent=psutil.Process().parent()
        expected=(ROOT.parents[3]/'ok-sp.exe').resolve()
        if (not parent or parent.pid!=pid or Path(parent.exe()).resolve()!=expected
                or (not package and Path(pyappify.pyappify_executable).resolve()!=expected)):
            return
        # The launcher can be hidden in the tray. Ignore owned dialogs and WebView helpers.
        windows=[]
        def collect(h,_):
            if (win32process.GetWindowThreadProcessId(h)[1]==pid
                    and not w.GetWindow(h,win32con.GW_OWNER)
                    and 'ok-sp' in w.GetWindowText(h).casefold()):
                windows.append(h)
        w.EnumWindows(collect,None)
        if len(windows)!=1:
            return
        h=windows[0]
        if w.IsWindowEnabled(h) and parent.is_running() and win32process.GetWindowThreadProcessId(h)[1]==pid:
            w.PostMessage(h,win32con.WM_CLOSE,0,0)
            pyappify.pid=None  # Reopen via the executable even if Windows recycles the old PID.
    except (OSError,psutil.Error,w.error):
        logging.warning('未能关闭 OK-SP 应用启动器',exc_info=True)


class Panel(Shell):

    def __init__(self,session='',*,executor=False):
        super().__init__()
        from child_control import Control
        self.executor=executor
        self._game_boot=None
        self.window_guard=None
        self.child_mode=False
        self.child_control=Control(self)
        self.session=session
        self.session_root=ROOT if session else CONFIG
        self.next_session=None
        icon_path=ROOT/'icons/icon.ico'
        self.brand_icon=QIcon(str(icon_path)) if icon_path.is_file() else None
        self.connection_state=''
        self._power_key=''
        self._status_raw=''
        self._status_prefix=''
        self._daily_status_raw=''
        self._vine_status_raw=''
        self._hotel_status_raw=''
        self._goal_raw=''
        self._goal_prefix=''
        self.setWindowTitle(self._window_title())
        self.worker=Worker()
        self.worker.hotel_config_dir=CONFIG
        self.daily=Daily()
        self.entering=False
        self.coffee=Coffee()
        self.brewing=False
        self.advice_only=False
        self.vine_active=False
        self.running=False
        self.hotel_active=False
        self._timing_key=''
        self._timing_start=0.
        self.buttons={}
        self.prev={}
        self.packaged=PACKAGED
        self.cfgpath=CONFIG/'settings-standard.json'
        self.config_check=any(arg in sys.argv for arg in ('--self-test','--check-config'))
        self._saved_config=None
        self.config_warning=''
        self.manager_budget_reset=False
        self.config_write_blocked=False
        self.config_corrupt_backup=None
        cfg=dict(DEFAULTS,**TASK_PREFERENCES,combat_mode='simple',theme='dark',language=i18n.DEFAULT_LANGUAGE,child_mode=False,mouse_guard=True,launcher_path='',launcher_setup_done=False,entry_record=True,daily_name=DEFAULT_NAME,daily_tier=0,
                 close_launcher_after_start=True,background_mute=False,
                 launch_on_open=False,auto_start_game=True,auto_resize_game=True,
                 check_updates=True,daily_launch=True,daily_estate=False,daily_rewards=True,daily_coffee=True,daily_food=True,capture_preference="WGC",show_marks=True,monthly_prompt=True,
                 daily_spend=False,manager_daily_budget=False,daily_double=True,daily_budget=DEFAULT_BUDGET,
                 daily_auto_combat=True,vine_auto_enter=True,vine_strategy=DEFAULT_STRATEGY,cafe_entry_restore=False,cafe_quick_finish=False)
        legacy=False
        try:
            text=self.cfgpath.read_text(encoding='utf8')
        except FileNotFoundError:
            text=None
        except OSError as exc:
            self.config_warning=f'配置读取失败（{exc}）；未改动原文件，本次设置不会保存。'
            self.config_write_blocked=True
            text=None
        except UnicodeError as exc:
            backup=_backup_corrupt_config(self.cfgpath)
            if backup:
                self.config_warning=f'配置文件无法解码（{exc}）；已备份为 {backup.name} 并使用默认配置。'
                self.config_corrupt_backup=backup
                self.config_write_blocked=True
            else:
                self.config_warning=f'配置文件无法解码（{exc}），且无法备份；本次设置不会保存。'
                self.config_write_blocked=True
            text=None
        data=None
        if text is not None:
            try:
                data=json.loads(text)
                if not isinstance(data,dict):raise ValueError('配置不是对象')
            except (ValueError,TypeError) as exc:
                backup=_backup_corrupt_config(self.cfgpath)
                if backup:
                    self.config_warning=f'配置文件损坏（{exc}）；已备份为 {backup.name} 并使用默认配置。'
                    self.config_corrupt_backup=backup
                    self.config_write_blocked=True
                else:
                    self.config_warning=f'配置文件损坏（{exc}），且无法备份；本次设置不会保存。'
                    self.config_write_blocked=True
                data=None
        if data is not None:
            legacy=isinstance(data,dict) and 'launcher_path' in data and 'launcher_setup_done' not in data
            cfg.update({k:v for k,v in data.items() if k in cfg and type(v)==type(cfg[k])})
            # A spin box normalizes invalid values on load. Do not turn its
            # minimum or the first-run default into unattended authorization.
            saved=data.get('daily_budget')
            cfg['daily_budget']=min(MAX_BUDGET,max(30,cfg['daily_budget']))
            if cfg['manager_daily_budget'] and (type(saved)!=int or saved!=cfg['daily_budget'] or saved%30):
                cfg['manager_daily_budget']=False
                self.manager_budget_reset=True
            from hotel_setup import migrate_hotel
            migrate_hotel(cfg,data)
            if 'cursor_sync' not in data and isinstance(data.get('vine_restore'),bool):
                # The old per-feature switch was the only cursor control.
                cfg['cursor_sync']=data['vine_restore']
            if 'daily_rewards' not in data:
                # Preserve an explicit opt-out when consolidating older reward choices.
                cfg['daily_rewards']=all(data.get(k,True) is True for k in ('daily_stages','daily_gifts','daily_pass'))
        if cfg['theme'] not in dashboard.THEMES:cfg['theme']='dark'
        cfg['language']=i18n.normalize_language(cfg.get('language'))
        i18n.set_language(cfg['language'])
        self.setWindowTitle(self._window_title())
        normalize_story_settings(cfg)
        launcher_ui.load_preferences(self,cfg,legacy)
        self.invalid_server=False
        try:
            source=dict(data or {},launcher_path=self.launcher_path or self.launcher_candidate)
            self.server_profile=server_profile.from_settings(source)
        except ValueError:
            self.invalid_server=True
            self.server_profile=server_profile.DEFAULT
            self.config_warning='区服配置异常，请核对设置文件后重新打开助手。'
            self.config_write_blocked=True
        self.daily.server_profile=self.server_profile
        if executor:cfg['child_mode']=False
        dashboard.setup(self,cfg)
        self.suite.plans.bind_preferences(cfg)
        self.suite.audio.silent.setChecked(cfg['background_mute'])
        self.suite.audio.silent.checkedChanged.connect(self.save_background_mute)
        from window_panel import WindowPanel,configure
        configure(self,cfg)
        self.window_panel=WindowPanel(self,LOGS)
        self.enable_background.clicked.connect(self.resume_background)
        self.worker.ocr_text.connect(self.display_ocr)
        self.updates=Updates(self,PACKAGED)
        self.updates.refresh_choices()
        self.preview_updates.toggled.connect(self.updates.clear_preview)
        self.daily.progress.connect(self.entry_note)
        self.daily.login_required.connect(self.prompt_login)
        self.daily.gate_warning.connect(self.show_gate_warning)
        self.daily.finished.connect(self.entry_done)
        self.worker.objective.connect(self._on_objective)
        self.note("后台运行已开启，游戏可能忽略输入，请勿最小化。" if cfg['background'] else
                  "仅前台运行，切出游戏会暂停。可在「窗口采集」开启后台运行。")
        if self.config_warning:
            self.note(self.config_warning)
            self.set_status(self.config_warning)
        if not self.child_mode and read_only(locate()):
            self.note(PERMISSION)
            self.set_status("仅可识别  ·  请核对游戏与助手的运行权限")
        self.worker.status.connect(self._on_status)
        self.worker.event.connect(self.note)
        self.worker.mode_warning.connect(self.show_mode_warning)
        self.worker.halted.connect(self.halt)
        self.worker.hotel_receipt.connect(self.record_hotel_receipt)
        self.worker.preview.connect(self.picture)
        self.coffee.finished.connect(self.coffee_done)
        self.coffee.preview.connect(self.picture)
        self.coffee.event.connect(self.coffee_note)
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.keys)
        self.timer.start(28)
        self.window_monitor=QTimer(self)
        self.window_monitor.timeout.connect(self.refresh_window)
        self.window_monitor.start(1000)
        self.sync()
        self.refresh_window()
        self.worker.thread.start()
        self.suite.ready=not executor and not any(a in sys.argv for a in ('--test','--self-test'))

    def _window_title(self):
        return i18n.t("OK-SP  ·  白银之城助手  ·  标准版")+(' · '+self.session if self.session else '')

    def set_status(self, text, prefix=''):
        self._status_prefix = prefix
        self._status_raw = text
        display = (i18n.t(prefix) if prefix else '') + i18n.translate_event(text)
        self.status.setText(display)
        self.summary.setText(display)

    def set_daily_status(self, text):
        self._daily_status_raw = text
        self.daily_status.setText(i18n.translate_event(text))

    def set_vine_status(self, text):
        self._vine_status_raw = text
        self.vine_status.setText(i18n.translate_event(text))

    def set_hotel_status(self, text):
        self._hotel_status_raw = text
        self.hotel_status.setText(i18n.translate_event(text))

    def _set_goal(self, text, prefix=''):
        self._goal_prefix = prefix
        self._goal_raw = text
        display = (i18n.t(prefix) if prefix else '') + i18n.translate_event(text)
        self.goal.setText(display)
        self.task_state.setText(display)

    def _on_objective(self, text):
        self._set_goal(text)

    def _on_status(self, text):
        self.set_status(text)

    def _refresh_input_mode(self):
        bg = self.buttons['background'].isChecked()
        self.input_mode.setText(i18n.t('子会话 · 鼠标隔离' if self.child_mode else 'PostMessage' if bg else '仅前台 · SendInput'))
        tip = ('启动任务时自动连接独立桌面，点击查看或修改交互方式。' if self.child_mode else
               '已允许后台运行，点击修改窗口设置' if bg else
               '后台运行已关闭，切出游戏会暂停。点击选择 PostMessage。')
        self.capture_link.setToolTip(i18n.t(tip))

    def _refresh_method_label(self):
        from window_panel import METHODS
        titles = {k: title for k, title, _ in METHODS}
        if self.capture_preference in titles:
            self.method.setText(i18n.t(titles[self.capture_preference]))
        self.method.setToolTip(i18n.t(
            '优先截图方式。不可用时会自动回退，实际方式见窗口采集。'
            'Windows 10 1903 以下的旧系统不支持 WGC，会自动使用「窗口 RenderFull」。'))

    def _refresh_goal_text(self):
        if self._goal_prefix:
            self._set_goal(self._goal_raw, self._goal_prefix)
            return
        sep = '. ' if i18n.get_language() == 'en_US' else '。'
        end = '.' if i18n.get_language() == 'en_US' else '。'
        if self.hotel_active:
            hint = i18n.t('请显示房间进度，选卡和选门由你操作。')
            if self.buttons['hotel_start'].isChecked() and self.buttons['hotel_route'].isChecked():
                sprint=self.hotel_choices['hotel_mode'].currentData() in ('weekly','elite')
                hint = ' · '.join(box.currentText() for key,box in self.hotel_choices.items()
                                 if sprint or key not in ('hotel_runs','hotel_free')) + sep
                if sprint:
                    hint+=i18n.t('仅新开客房，不消耗精力。功绩满或未增长即停。')
                    hint+=i18n.t('完成后返回大世界。' if self.buttons['hotel_return'].isChecked() else '完成后留在大厅。')
                else:
                    hint+=(i18n.t('住宿激励最多消耗 {budget} 点。',budget=self.hotel_budget.value())
                           if self.buttons['hotel_claim'].isChecked() else i18n.t('不领取体力宝箱。'))
                    hint+=i18n.t('通关后自动退房并返回大世界。' if self.buttons['hotel_return'].isChecked() else '通关后手动退房。')
            text = i18n.t('希尔伯特旅馆 · ') + hint
            self.goal.setText(text)
            self.task_state.setText(text)
        elif self._goal_raw and self._goal_raw not in ('等待任务追踪栏', '可点击「仅识别一次」核对游戏画面。'):
            self._set_goal(self._goal_raw)
        else:
            raw = '等待任务追踪栏' if self.buttons['quest'].isChecked() else '可点击「仅识别一次」核对游戏画面。'
            self._set_goal(raw)
        _ = end

    def change_language(self, *_):
        lang = i18n.normalize_language(self.language_selector.currentData())
        i18n.set_language(lang)
        self.setWindowTitle(self._window_title())
        if hasattr(self, 'versions'):
            self.versions.setText(i18n.t('标准版' if not self.session else self.session)+'  '+i18n.t(VERSION))
        self.refresh_window(force=True)
        self.refresh_power(force=True)
        self.refresh_elapsed(force=True)
        self._refresh_input_mode()
        self._refresh_method_label()
        if self._status_raw:
            self.set_status(self._status_raw, self._status_prefix)
        if self._daily_status_raw:
            self.set_daily_status(self._daily_status_raw)
        if self._vine_status_raw:
            self.set_vine_status(self._vine_status_raw)
        if self._hotel_status_raw:
            self.set_hotel_status(self._hotel_status_raw)
        self._refresh_goal_text()
        if hasattr(self, 'combat_state'):
            paused = getattr(self, 'combat_was_paused', False)
            self.combat_state.setText(i18n.t('自动战斗已暂停 · 切回游戏并确认战斗画面后继续。' if paused else dashboard.COMBAT_HINT))
        if hasattr(self, 'tasks'):
            self.tasks.refresh()
        if hasattr(self, 'cafe_hint'):
            self.cafe_hint()
        if hasattr(self, 'vine_hint'):
            self.vine_hint()
        if hasattr(self, 'training_preview'):
            self.training_preview(persist=False)
        if hasattr(self, 'suite') and hasattr(self.suite, 'show_plan'):
            self.suite.show_plan()
        if hasattr(self, 'window_panel') and hasattr(self.window_panel, 'refresh'):
            self.window_panel.refresh()
        if hasattr(self, 'tray'):
            self.tray.setToolTip(i18n.t('OK-SP · 白银之城助手'))
        self.save_config()

    def change_theme(self,*_):
        theme=self.theme_selector.currentData()
        setTheme(dashboard.THEMES[theme],save=False)
        self.recolor()
        self.save_config()

    def system_theme(self,scheme):
        if self.theme_selector.currentData()=='system':
            setTheme(Theme.DARK if scheme==Qt.ColorScheme.Dark else Theme.LIGHT,save=False)
            self.recolor()

    def open_window_panel(self):
        self.window_panel.open_panel()

    def resume_background(self):
        if not self.running or self.entering or self.brewing or self.worker.preparing:return
        switch=self.buttons['background']
        if not switch.isEnabled() or switch.isChecked():return
        switch.setChecked(True)
        self.set_status('已开启后台运行 · 正在重新核对游戏画面')
        self.note('已切换至 PostMessage，游戏保持后台即可，请勿最小化。')
        self.refresh_power()

    def display_ocr(self,text):
        self.ocr_result.setText(text)
        self.ocr_result.show()

    def refresh_window(self, force=False):
        h=None if self.child_mode else locate()
        if self.window_guard:game_start.check_window(self,h)
        # Validation loads the real preferences but must never touch game audio.
        if not self.config_check and not self.child_control.active:self.suite.tick(h)
        if self.child_mode:
            state_key = 'child_running' if self.child_control.active else 'child_idle'
        elif not h:
            state_key = 'disconnected'
        elif read_only(h):
            state_key = 'read_only'
        elif w.IsIconic(h):
            state_key = 'minimized'
        elif w.GetForegroundWindow()==h:
            state_key = 'foreground'
        else:
            state_key = 'background'
        label_key, color = CONNECTION_LABELS[state_key]
        state = i18n.t(label_key)
        if self.connection_state != state_key or force:
            self.connection_state = state_key
            self.connection.setText(state)
            self.dot.setStyleSheet('QLabel[ink]{color:'+color+'}')
        if hasattr(self,'window_panel') and self.window_panel.isVisible():
            self.window_panel.status.setText(state)
        self.refresh_power()

    def refresh_power(self, force=False):
        self.enable_background.setVisible(bool(self.running and self.connection_state=='background'
            and not (self.entering or self.brewing or self.worker.preparing or self.worker.cfg['background'])
            and self.buttons['background'].isEnabled()))
        stop=self.child_control.active or self.brewing or self.entering or self.hotel_active or self.suite.running or self.suite.patrol.active or self.worker.inventory_scanning
        title='停止任务' if stop else '停止检查' if self.worker.preparing else '暂停助手' if self.running else '启动助手'
        stop=stop or self.worker.preparing
        translated=i18n.t(title)
        if self._power_key!=title or force:
            self._power_key=title
            self.power_text.setText(translated)
            symbol=RunIcon.STOP if stop else RunIcon.PAUSE if self.running else RunIcon.POWER
            self.start.set_kind(symbol.value)
            self.power_icon.symbol=symbol
            self.power_icon.tint='danger' if stop else 'ink' if self.running else '#ffffff'
            self.power_icon.refresh()
            if self.start.layout():
                self.start.layout().invalidate()
                self.start.setMinimumWidth(max(146, self.start.layout().sizeHint().width()))
            self.start.updateGeometry()
        self.start.setAccessibleName(translated+' F8')
        self.summary.setText(self.status.text())
        self.refresh_elapsed()

    def refresh_elapsed(self, force=False):
        q=self.suite
        key=''
        if self.child_control.active:key=self.child_control.task
        elif self.entering:key='daily'
        elif self.brewing:key='vine' if self.vine_active else 'coffee'
        elif self.hotel_active:key='hotel'
        elif q.patrol.active:key='patrol'
        elif self.worker.inventory_scanning:key='inventory_scan'
        elif self.running:key='assistant'
        now=time.monotonic()
        changed = key!=self._timing_key
        if changed:
            self._timing_key=key
            self._timing_start=now
            self.elapsed_label.setVisible(bool(key))
        if changed or force:
            display_name = i18n.t(TIMING_LABELS.get(key, TASKS.get(key, key)))
            self.elapsed_label.setToolTip(display_name+i18n.t(' · 本次运行耗时') if key else '')
        if key:
            start=q.attempt[1] if q.running and q.attempt and q.attempt[0]==key else self._timing_start
            # The monotonic clock is a float. A whole second can be just
            # below its boundary after subtraction (128.2 - 63.2 < 65).
            minutes,seconds=divmod(max(0,int(round(now-start,6))),60)
            hours,minutes=divmod(minutes,60)
            elapsed=(f'{hours:02d}:' if hours else '')+f'{minutes:02d}:{seconds:02d}'
            self.elapsed_label.setText(elapsed)

    def power(self):
        if managed_session.cancel_exit(self):return
        if game_start.cancel(self):return
        if self.child_control.active:
            self.child_control.stop()
            return
        if self.suite.patrol.active:
            self.suite.patrol.stop()
            return
        if self.suite.running and (self.suite.awaiting or not self.suite.j.active):
            self.suite.interrupt()
            return
        if self.entering:
            self.daily.stop.set()
            return
        if self.worker.preparing and not self.brewing:
            self.worker.cancel_setup()
            self.set_status('已停止战斗设置检查')
            self.refresh_power()
        else:
            self.toggle()

    def picture(self,img):
        q=QImage(img.data,640,360,img.strides[0],QImage.Format_BGR888)
        self.pic.setPixmap(QPixmap.fromImage(q).scaled(480,270,Qt.KeepAspectRatio,Qt.SmoothTransformation))

    def _note_prefixed(self, prefix_key, msg):
        raw = prefix_key + msg
        if getattr(self, "forward_note", None):
            self.forward_note(raw)
        if PACKAGED and '防御后已重新按下普攻' in raw:
            print(time.strftime('%Y-%m-%d %H:%M:%S'), raw, flush=True)
        display = (i18n.t(prefix_key) if prefix_key else '') + i18n.translate_event(msg)
        self.events.insertItem(0, time.strftime("%H:%M:%S") + "     " + display)
        if self.events.count() > 80:
            self.events.takeItem(80)

    def note(self,msg):
        self._note_prefixed('', msg)

    def set_detail_mode(self,enabled):
        """Session-only verbose logging. Never touches the settings file."""
        if enabled:
            path=detail_log.start(CONFIG)
            self.note(('详细模式已开启 · '+Path(path).name+' · 仅当前会话有效') if path
                      else '详细模式已在运行')
        else:
            detail_log.stop()
            self.note('详细模式已关闭')

    def reveal_detail_log(self):
        try:
            detail_log.reveal(CONFIG)
        except OSError:
            self.note('无法打开日志目录')

    def rotation_plan(self,*,instance=False):
        if self.combat_mode.currentData()=='roster':
            return self.suite.policies.plan(instances=instance)
        from team_workshop import automatic_rotation
        return automatic_rotation(instance=instance)

    def rotation_enabled(self):
        return (self.combat_mode.currentData() in ('rotation','roster') and not self.hotel_active
                and not self.suite.running and not self.suite.patrol.active
                and not getattr(self,'managed_task',False))

    def sync(self,*_):
        if self.entering:return
        cfg=self.worker.edition_config(DEFAULTS)
        cfg.update({k:v.isChecked() for k,v in self.buttons.items()})
        cfg.update(capture_preference=self.capture_preference,show_marks=self.show_marks,hotel=self.hotel_active,
                   cursor_sync=self.cursor_sync,mouse_guard=self.mouse_guard)
        cfg['combat_background']=cfg['background']
        cfg['dodge_ms']=self.delay.value()
        cfg['hotel_click_ms']=self.hotel_delay.value()
        cfg['hotel_budget']=self.hotel_budget.value()
        cfg['hotel_drops']=self.hotel_drops.currentData() or ''
        for name,select in self.hotel_choices.items():
            cfg[name]=select.currentData()
        self.delay.setEnabled(cfg['dodge'] and not self.brewing)
        for key in ('navigate','quest_fight'):
            self.buttons[key].setEnabled(cfg['quest'] and not self.brewing)
        editable=not (self.brewing or self.hotel_active)
        self.combat_mode.setEnabled(editable)
        self.buttons['assume_combat'].setEnabled(editable and self.combat_mode.currentData()=='simple')
        if self.hotel_active:
            cfg['assume_combat']=False
        elif self.rotation_enabled() and cfg['auto_combat']:
            cfg['assume_combat']=True
            if self.running and not self.brewing:
                cfg['team_rotation']=self.rotation_plan()
        self.buttons['hotel_start'].setEnabled(editable)
        self.buttons['hotel_route'].setEnabled(editable and cfg['hotel_start'])
        claim_enabled=editable and cfg['hotel_start'] and cfg['hotel_route']
        for select in self.hotel_choices.values():select.setEnabled(claim_enabled)
        self.buttons['hotel_grapple'].setEnabled(claim_enabled)
        self.buttons['hotel_return'].setEnabled(claim_enabled)
        sprint=cfg['hotel_mode'] in ('weekly','elite')
        for key in ('hotel_runs','hotel_free'):
            self.hotel_choices[key].setEnabled(claim_enabled and sprint)
        claim_enabled=claim_enabled and not sprint
        self.buttons['hotel_claim'].setEnabled(claim_enabled)
        self.hotel_budget.setEnabled(claim_enabled and cfg['hotel_claim'])
        self.hotel_drops.setEnabled(claim_enabled and cfg['hotel_claim'])
        self.buttons['hotel_double'].setEnabled(claim_enabled and cfg['hotel_claim'] and cfg['hotel_budget']>=120)
        self.hotel_delay.setEnabled(editable and cfg['hotel_start'] and cfg['hotel_route'])
        if cfg['auto_combat']:
            self.buttons['quest_fight'].setEnabled(False)
            cfg['quest_fight']=False
        if self.hotel_active and self.suite.running:
            cfg['managed_task']=getattr(self,'managed_task',False)
            ledger=self.suite.ledger
            cfg['queue_resume_stay']=bool(self.suite.recovering and ledger and ledger.stay_started)
            limit=self.suite.limit('hotel',cfg['hotel_budget'] if cfg['hotel_claim'] else 0)
            cfg.update(hotel_claim=bool(limit),hotel_budget=limit,hotel_double=cfg['hotel_double'] and limit>=120)
        if cfg['hotel']:
            self._goal_prefix = ''
            self._goal_raw = ''
            self._refresh_goal_text()
        else:
            self._set_goal('等待任务追踪栏' if cfg['quest'] else '可点击「仅识别一次」核对游戏画面。')
        prepare=(not self.child_mode and not self.suite.patrol.active and not self.suite.running and
                 cfg['auto_combat'] and self.sender() is self.buttons['auto_combat']
                 and not self.brewing and not cfg.get('assume_combat',False))
        if self.hotel_active:
            for key in self.tasks.spec:
                if key in self.buttons and key!='auto_combat':cfg[key]=False
        self.worker.configure(cfg,self.running,prepare)
        if prepare:
            self.note('检查简化模式 · 辅助化解开 · 四项进攻辅助开 · F8 中止')
            self.set_status('正在核对战斗设置 · 请停在大世界或战斗设置页')
        self._refresh_input_mode()
        self.tasks.refresh()
        self.refresh_power()
        self.save_config()

    def save_background_mute(self,enabled):
        # Rotation may have replaced task controls with another account's plan.
        # Change only this preference, without reconfiguring the running worker.
        if self._saved_config is not None:
            self._write_config(dict(self._saved_config,background_mute=enabled))

    def save_config(self,*_):
        if self.config_check or self.executor:return
        if self.config_write_blocked or getattr(getattr(self,'suite',None),'temporary_plan',False):return
        cfg=dict(self.worker.cfg,**self.suite.plans.preferences(),theme=self.theme_selector.currentData(),
                 language=self.language_selector.currentData(),check_updates=self.auto_update.isChecked(),
                 background_mute=self.suite.audio.silent.isChecked(),child_mode=managed_session.persisted_child_mode(self),
                 launch_on_open=self.launch_on_open.isChecked(),auto_start_game=self.auto_start_game.isChecked(),
                 auto_resize_game=self.auto_resize_game.isChecked(),
                 close_launcher_after_start=self.close_launcher_after_start.isChecked(),
                 launcher_path=self.launcher_path,launcher_setup_done=self.launcher_setup_done,
                 server_profile=asdict(self.server_profile),
                 entry_record=self.entry_record.isChecked(),
                 daily_name=self.daily_name.currentData(),daily_tier=self.daily_tier.currentIndex(),
                 daily_launch=self.daily_launch.isChecked(),daily_estate=self.daily_estate.isChecked(),
                 daily_spend=self.daily_spend.isChecked(),manager_daily_budget=self.manager_daily_budget.isChecked(),
                 daily_rewards=self.daily_rewards.isChecked(),daily_double=self.daily_double.isChecked(),
                 daily_coffee=self.daily_coffee.isChecked(),daily_food=self.daily_food.isChecked(),
                 monthly_prompt=self.monthly_prompt.isChecked(),
                 cursor_sync=self.cursor_sync,mouse_guard=self.mouse_guard,
                 daily_auto_combat=self.daily_auto_combat.isChecked(),
                 vine_strategy=self.vine_strategy.currentData(),
                 vine_auto_enter=self.vine_enter.isChecked(),
                 cafe_entry_restore=self.cafe_entry_restore.isChecked(),
                 cafe_quick_finish=self.cafe_quick_finish.isChecked(),
                 daily_budget=self.daily_budget_preference)
        cfg.pop('combat_background',None)
        cfg.pop('hotel',None)
        cfg.pop('managed_task',None)
        cfg.pop('queue_resume_stay',None)
        cfg.pop('team_rotation',None)
        # Verbose logging is session-only by design: never persist it.
        cfg.pop('detail',None)
        cfg.pop('detail_log',None)
        cfg['combat_mode']=self._hotel_mode if self.hotel_active else self.combat_mode.currentData()
        cfg['assume_combat']=self.buttons['assume_combat'].isChecked()
        cfg.pop('vine_switch_at',None)
        if self.hotel_active:
            cfg.update(hotel_claim=self.buttons['hotel_claim'].isChecked(),hotel_budget=self.hotel_budget.value(),
                       hotel_double=self.buttons['hotel_double'].isChecked())
            for key in self.tasks.spec:
                if key in self.buttons:cfg[key]=self.buttons[key].isChecked()
        cfg['quest_fight']=self.buttons['quest_fight'].isChecked()
        self._write_config(cfg)

    def _write_config(self,cfg):
        if self.config_check or self.config_write_blocked or self.executor:return
        try:
            _atomic_write_text(self.cfgpath,json.dumps(cfg,indent=2))
            self._saved_config=cfg
        except OSError as exc:
            self.config_write_blocked=True
            self.config_warning=f'配置保存失败（{exc}）；本次设置不会覆盖原文件。'
            self.note(self.config_warning)

    def record_hotel_receipt(self,record):
        self.suite.plans.record(sprint=record)

    def toggle_hotel(self):
        if not self.hotel_active and self.suite.unresolved('hotel'):return
        if self.child_mode:return self.child_control.start('hotel')
        if self.suite.patrol.active or (self.suite.running and not self.suite.launching and not self.hotel_active):return
        if self.entering or self.brewing:return
        if self.hotel_active:
            if self.suite.running and self.suite.j.active:self.suite.interrupt()
            self.hotel_active=self.running=False
            with QSignalBlocker(self.combat_mode):
                self.combat_mode.setCurrentIndex(self.combat_mode.findData(self._hotel_mode))
            timer=self.worker.room_timer
            self.worker.room_timer=None
            if timer is not None:self.suite.plans.record(rooms=timer.finish())
            self.worker.ledger=None
            for widget in self.hotel_locked:widget.setEnabled(True)
            self.hotel_locked=[]
            text='希尔伯特旅馆已停止 · 点击运行任务可再次接手'
        else:
            self.worker.cancel_setup()
            if game_start.defer(self,self.toggle_hotel):return
            self.worker.ledger=self.suite.ledger if self.suite.launching else None
            self._hotel_mode=self.combat_mode.currentData()
            with QSignalBlocker(self.combat_mode):self.combat_mode.setCurrentIndex(0)
            self.hotel_active=self.running=True
            from run_details import RoomTimer
            self.worker.room_timer=RoomTimer()
            self.hotel_locked=[w for w in (self.brew,self.cafe_claim,
                               self.daily_go,self.vine_go,self.vine_tip,
                               *(self.buttons[k] for k in self.tasks.spec if k in self.buttons))
                               if w.isEnabled()]
            for widget in self.hotel_locked:widget.setEnabled(False)
            text='希尔伯特旅馆已启动 · 请勿最小化游戏，F8 停止'
            if not self.buttons['auto_combat'].isChecked():
                self.note('旅馆 · 当前使用普攻连点。需要长按普攻和游戏辅助放技能、大招时，请在启动旅馆前开启「自动战斗」。')
        self.hotel_go.set_task_action('停止任务    F8' if self.hotel_active else '运行任务',self.hotel_active)
        self.sync()
        self.set_hotel_status(text)
        self.set_status(text)
        self.refresh_power()
        self.note(text)

    def toggle(self):
        if game_start.cancel(self):return
        if self.child_mode:return self.child_control.start('trigger')
        if getattr(self.worker,'inventory_scanning',False):
            self.worker.cancel_setup()
            self.set_status('正在停止背包扫描')
            return
        if self.suite.patrol.active or self.suite.awaiting or (self.suite.running and not self.suite.j.active):return
        if self.hotel_active:
            self.toggle_hotel()
            return
        if self.entering:
            self.daily.stop.set()
            return
        if self.brewing:
            self.coffee.stop.set()
            return
        if not self.running:
            if self.worker.preparing:self.worker.cancel_setup()
            if game_start.defer(self,self.toggle):return
        self.running=not self.running
        self.sync()
        self.set_status("已启动 · 等待游戏画面" if self.running else "已暂停  ·  不发送按键")
        self.refresh_power()
        self.note("已启动" if self.running else "已暂停")

    def daily_uses_items(self):
        return self.daily_spend.isChecked() or self.daily_exit.isChecked() or (self.daily_rewards.isChecked() and
                (self.daily_coffee.isChecked() or self.daily_food.isChecked()))

    def daily_limit(self):
        if not self.daily_spend.isChecked():return 0
        return self.daily_budget.value()

    def manager_budget_problem(self):
        if self.manager_budget_reset:
            return '管家预算缺失或无效，已关闭沿用。请在「每日任务」核对体力上限，再勾选「管家沿用助手体力设置」。'
        # Changing to a weekly stage can raise the visible minimum to 60
        # while the user's saved cap is still 30.
        if self.manager_daily_budget.isChecked() and self.daily_limit()>self.daily_budget_preference:
            return '管家预算不足一份，本次历练预算为 0 点。请在「每日任务」核对副本和体力上限。'
        return ''

    def start_daily(self):
        if self._game_boot:return
        if self.invalid_server:
            self.entry_note(self.config_warning)
            return
        if not self.entering and self.suite.unresolved('daily'):return
        if self.child_mode:return self.child_control.start('daily')
        if self.suite.patrol.active or (self.suite.running and not self.suite.launching and not self.entering):return
        if self.hotel_active:return
        if self.entering:
            self.daily.stop.set()
            return
        if self.brewing:return
        try:
            def allowed(resource,amount):
                if not self.suite.running:return True
                return (self.suite.spending and 'daily' not in self.suite.j.extra
                        and self.suite.budgets.get('daily',{}).get(resource,0)>=amount)
            # A mixed batch can spend 210 even if the manual target was a weekly.
            goals=self.suite.run_goals
            mixed=goals.enabled and self.daily_spend.isChecked()
            cli=self.suite.cli if self.suite.running else None
            dispatch=bool(cli and cli.dispatch)
            exit_after=bool(cli and cli.close_game) if self.suite.running else self.daily_exit.isChecked()
            plan=DailyPlan(launch=self.daily_launch.isChecked(),estate=dispatch or self.daily_estate.isChecked(),
                           rewards=self.daily_rewards.isChecked(),
                           coffee=allowed('leisure',ACTIVITY_CAP) and self.daily_coffee.isChecked(),
                           consumable=allowed('item',1) and self.daily_food.isChecked(),
                           exit_after=exit_after,monthly_prompt=self.monthly_prompt.isChecked(),
                           group=DEFAULT_GROUP if mixed else self.daily_group.currentData(),
                           name=DEFAULT_NAME if mixed else self.daily_name.currentData(),
                           tier=self.daily_tier.currentIndex(),double=self.daily_double.isChecked(),
                           budget=self.suite.limit('daily',self.daily_limit()),budget_source=self.suite.daily_budget_source(),
                           auto_combat=self.daily_auto_combat.isChecked(),
                           assume_combat=self.rotation_enabled() or self.buttons['assume_combat'].isChecked(),
                           background=self.buttons['background'].isChecked(),
                           guard=self.buttons['guard'].isChecked(),dodge=self.buttons['dodge'].isChecked(),
                           dodge_ms=self.delay.value(),cursor_sync=self.cursor_sync,mouse_guard=self.mouse_guard)
            if plan.budget and (goals.enabled or goals.needs_recheck):
                fixed=(self.daily_group.currentData(),self.daily_name.currentData())
                plan=goals.apply(plan,fallback=fixed)
                self.note('培养目标 · '+(f'首个副本 {plan.name} · 合计上限 {plan.total_budget} 点' if plan.budget else '请核对库存、剩余次数和预算，已跳过历练'))
        except ValueError as exc:
            self.entry_note(str(exc))
            return
        if self.brewing:return
        if self.running:self.toggle()
        self.worker.cancel_setup()
        self.entering=True
        self.entry_controls=[w for w in (*self.shared_controls(),self.delay,self.brew,
            self.vine_go,*self.vine_options) if w.isEnabled()]
        for control in self.entry_controls:control.setEnabled(False)
        self.daily_go.setEnabled(True)
        self.daily_go.set_task_action('停止任务    F8',True)
        self.refresh_power()
        self.tasks.refresh()
        self.entry_note(f'本次历练预算 {plan.total_budget} 点 · {plan.budget_source}')
        self.entry_note(' → '.join(name for enabled,name in (
            (plan.launch,'检查游戏并登录'),(plan.budget,f'历练合计上限 {plan.total_budget} 点' if plan.training else f'历练上限 {plan.budget} 点'),
            (plan.estate,'一键派遣'),(plan.rewards,'日常领奖')) if enabled))
        folder=RUNTIME/'entry' if self.entry_record.isChecked() else None
        self.goal_active=bool(plan.training)
        self.daily_goals=goals
        self.daily.account_locked=self.suite.account_mode
        self.suite.goals.page.setEnabled(False)
        self.daily.ledger=self.suite.ledger if self.suite.launching else None
        self.daily.rotation_plan=None
        if plan.auto_combat and self.rotation_enabled():
            self.daily.rotation_plan=self.rotation_plan(instance=True)
        self.record_daily=self.daily.begin(plan,self.launcher_path,folder) is not False
        if not self.record_daily:
            if self.goal_active:
                # No new ledger was started. Never reuse the previous one.
                try:self.daily_goals.finish(0)
                except OSError as exc:self.note('培养目标需核对 · '+str(exc))
            self.goal_active=False
            self.entry_done('上一轮日常正在结束，请稍后再点「运行任务」')

    def prompt_login(self):
        if (self.entering and not self.daily.stop.is_set() and
                self.suite.notices.publish('manual','每日任务',AUTH)):
            QApplication.alert(self,15000)
            QApplication.beep()

    def entry_note(self,text):
        print(time.strftime('%Y-%m-%d %H:%M:%S'),'每日任务',text,flush=True)
        self.set_daily_status(text)
        self.set_status(text)
        self._note_prefixed('日常 · ', text)

    def task_stopped(self,manual=False,title='',text=''):
        # A worker can see F8 before the panel's next hotkey poll. Consume
        # that edge here so it cannot start the assistant all over again.
        if down(0x77):
            self.prev[0x77]=True
            return
        if manual or resilience.is_retry_exhausted_message(text):return
        if text:
            kind=self.suite.notices.classify(text)
            if kind and not self.suite.notices.publish(kind,title,text):return
            if text==AUTH or kind=='manual':QApplication.beep()
        if self.isMinimized() or not self.isActiveWindow():
            QApplication.alert(self,15000)

    def entry_done(self,text):
        self.daily.ledger=None
        was_running=self.entering
        self.entering=False
        if was_running and getattr(self,'record_daily',False):
            self.record_daily=False
            self.suite.plans.record(book=self.daily.book)
        if was_running and getattr(self,'goal_active',False):
            self.goal_active=False
            try:
                goals=self.daily_goals
                book=self.daily.book
                goals.finish(book.confirmed,pending=book.pending,weekly_trial=book.weekly_trial,
                             progress=book.training)
            except (OSError,ValueError,RuntimeError) as exc:
                goals.needs_recheck=True
                self.note('培养目标需核对 · '+str(exc))
        if was_running:self.suite.finish('daily',text,self.daily.stop.is_set())
        for control in self.entry_controls:control.setEnabled(True)
        self.daily_go.set_task_action('运行任务',False)
        self.daily_exit.setChecked(False)
        self.sync()
        self.entry_note(text)
        if resilience.is_retry_exhausted_message(text):
            self.notify_paused(text)
        if not self.executor and self.daily.close_assistant and not self.daily.stop.is_set() and not getattr(self,'managed_task',False):
            self.close()
            return
        if was_running:
            self.task_stopped(self.daily.stop.is_set() or text==STOP,'每日任务',text)

    def cafe_hint(self,*_):
        self.cafe_quick_finish.setEnabled(self.cafe_mode.currentData()=='daily' and not self.brewing and not self.entering)
        claim=self.cafe_claim.isChecked()
        self.cafe_reserve.setEnabled(claim and not self.brewing and not self.entering)
        if not claim:
            self.fee_hint.setText(i18n.t('只制作 1 局。从待领奖页启动会跳过旧奖励。最后停在结算页，不消耗空闲行程。'))
            return
        peak=self.cafe_mode.currentData()=='peak'
        price=(i18n.t('峰值每局预计消耗 {estimate} 点，按结算份数每份 2 点核对，必要时减份。', estimate=COFFEE_ESTIMATE)
               if peak else i18n.t('日常末关每局消耗 20 点。'))
        self.fee_hint.setText(price+i18n.t('保留 {reserve} 点空闲行程后，不足 {estimate} 点不开新局。',
                                            reserve=self.cafe_reserve.value(), estimate=COFFEE_ESTIMATE))

    def vine_hint(self,*_):
        paid=self.vine_claim.isChecked()
        rounds=self.vine_rounds.value()
        self.vine_rounds.setEnabled(not paid and not self.brewing)
        if paid:
            retry=i18n.t('失败领奖后继续原关卡。' if self.vine_retry.isChecked() else '失败领奖后停止。')
            self.vine_fee.setText(i18n.t('胜负都领，每份 5 点空闲行程。最后一局自动调低份数，剩余不足 5 点时停止。')+retry)
            return
        count=rounds or VinePlan.MAX_ROUNDS
        fee=i18n.t('输赢都算一次，跳过体力奖励，消耗 0 点空闲行程。')
        retry=i18n.t('失败后用剩余次数重试。' if self.vine_retry.isChecked() else '失败即停止。') if count>1 else i18n.t('只打一次，结束即停。')
        self.vine_fee.setText(i18n.t('{mode}，最多 {count} 次。', mode=self.vine_mode.currentText(), count=count)+retry+fee)

    def start_vine(self,advice=False):
        if self.brewing:
            self.coffee.stop.set()
            return
        paid=self.vine_claim.isChecked() and not advice
        rounds=1 if advice else 0 if paid else self.vine_rounds.value()
        budget=0
        mode=self.vine_mode.currentData()
        if self.suite.launching:
            # Explicit command limits and the shared queue ledger still apply.
            budget=self.suite.limit('vine',BY_BALANCE if paid else 0)
            paid=bool(budget)
            settings=self.suite.ledger.settings
            rounds,mode=settings['rounds'] or 1,settings['mode']
            if budget==BY_BALANCE:
                rounds,budget=0,0
        if budget%5:
            self.set_vine_status('体力预算必须为 5 的倍数，尚未启动')
            return
        skip_shop=self.suite.launching and self.suite.j.no_shop
        job=VinePlan(rounds=rounds,strategy=self.vine_strategy.currentData(),
                     shop=not (advice or skip_shop),claim=paid,advice=advice,
                     cursor_sync=self.cursor_sync and not advice,
                     advance=mode=='advance' and not advice,
                     retry_loss=self.vine_retry.isChecked(),
                     auto_enter=self.vine_enter.isChecked() and not advice,
                     budget=budget)
        self.toggle_coffee(vine=job)

    def shared_controls(self):
        items=[self.combat_mode,self.hotel_go,self.monthly_prompt,self.server_settings,self.hotel_delay,self.daily_go,*self.daily_options,self.entry_record,self.entry_browse,self.probe_button,self.cafe_claim,self.cafe_entry_restore,self.cafe_quick_finish,self.cafe_reserve,self.cafe_mode,*self.buttons.values()]
        return [*items,self.hotel_budget,self.hotel_drops,*self.hotel_choices.values(),
                self.launch_on_open,self.auto_start_game,self.auto_resize_game]

    def toggle_coffee(self,*,vine=None):
        if not self.brewing and self.suite.unresolved('vine' if vine else 'coffee'):return
        if self.child_mode:return self.child_control.start('advice' if vine and vine.advice else 'vine' if vine else 'coffee')
        if self.suite.patrol.active or (self.suite.running and not self.suite.launching and not self.brewing):return
        if self.entering or self.hotel_active:return
        if self.brewing:
            self.coffee.stop.set()
            return
        if self.running:self.toggle()
        self.worker.cancel_setup()
        if not (vine and vine.advice) and game_start.defer(self,lambda:self.toggle_coffee(vine=vine)):return
        self.brewing=True
        self.vine_active=bool(vine)
        self.delay.setEnabled(False)
        self.brew.setEnabled(not vine)
        for item in self.vine_options:item.setEnabled(False)
        self.vine_go.setEnabled(bool(vine))
        if vine:
            self.vine_go.set_task_action('停止闯关    F8',True)
            self.set_vine_status('正在读取手牌…' if vine.advice else '正在识别红藤秘弈当前进度…')
        else:
            self.brew.set_task_action('停止咖啡工坊    F8',True)
        for item in self.shared_controls():
            item.setEnabled(False)
        self.tasks.refresh()
        self.refresh_power()
        self.cafe_log.clear()
        self.advice_only=bool(vine and vine.advice)
        self.coffee_note("正在识别当前进度 · F8 可随时停止" if vine and not vine.advice
                         else "等待游戏画面 · F8 可随时停止")
        if vine:
            plan=vine
            plan_text=('按余额自动调节份数 · 胜负都领 · 空闲行程不足 5 点停止' if vine.until_empty else
                       f'体力预算 {vine.budget} 点 · 胜负都领' if vine.budget else
                       f'最多开局 {vine.max_starts} 次 · 不消耗体力')
            self.note('仅分析当前手牌' if vine.advice else
                      f'红藤秘弈 · {self.vine_mode.currentText()} · {plan_text}')
        else:
            budget=self.suite.limit('coffee',BY_BALANCE if self.cafe_claim.isChecked() else 0)
            settings=self.suite.ledger.settings if self.suite.launching else {}
            by_balance=bool(budget) or ('reserve' in settings and self.suite.spending)
            reserve=settings.get('reserve',self.cafe_reserve.value()) if by_balance else 0
            rounds=settings.get('rounds') or (None if by_balance else 1)
            mode=settings.get('mode',self.cafe_mode.currentData())
            plan=Plan(mode,rounds,budget,quick_finish=mode=='daily' and self.cafe_quick_finish.isChecked(),
                      retry_cursor=self.cafe_entry_restore.isChecked(),reserve=reserve)
            fee=f'保留 {reserve} 点空闲行程' if by_balance else '不领取奖励'
            title=self.cafe_mode.itemText(self.cafe_mode.findData(plan.mode))
            self.note(f'{title} · {fee}')
        self.coffee.ledger=self.suite.ledger if self.suite.launching else None
        self.coffee.start(self.buttons["background"].isChecked(),plan,self.cursor_sync,mouse_guard=self.mouse_guard)

    def coffee_note(self,text):
        self.note(text)
        if PACKAGED and text.startswith(('入口复核','制作复核','点击复核','中途接手')):
            print(time.strftime('%Y-%m-%d %H:%M:%S'),'咖啡工坊',text,flush=True)
        if getattr(self,'vine_active',False) and '仅提示 ·' not in text:
            if PACKAGED and text.startswith(('桌边服务','选牌复核','识别复核','印章复核','回合 ')):
                print(time.strftime('%Y-%m-%d %H:%M:%S'),'红藤秘弈',text,flush=True)
            self.set_vine_status(text)
            self._set_goal(text, '红藤秘弈 · ')
        self.cafe_log.insertItem(0,time.strftime("%H:%M:%S")+"    "+i18n.translate_event(text))
        if self.cafe_log.count()>80:self.cafe_log.takeItem(80)
        self.set_status(text, "红藤 · " if self.vine_active else "工坊 · ")

        self.refresh_power()

    def coffee_done(self,text):
        if PACKAGED and not self.vine_active:
            print(time.strftime('%Y-%m-%d %H:%M:%S'),'咖啡工坊',text,flush=True)
        if PACKAGED and self.vine_active:
            print(time.strftime('%Y-%m-%d %H:%M:%S'),'红藤秘弈',text,flush=True)
        was_running=self.brewing
        self.brewing=False
        self.vine_go.set_task_action('自动闯关',False)
        self.vine_go.setEnabled(True)
        for item in self.vine_options:item.setEnabled(True)
        self.vine_hint()
        self.delay.setEnabled(self.buttons["dodge"].isChecked())
        self.brew.set_task_action('开始制作',False)
        self.brew.setEnabled(True)
        for item in self.shared_controls():
            item.setEnabled(True)
        self.cafe_hint()
        self.sync()
        self.coffee_note(text)
        if resilience.is_retry_exhausted_message(text):
            self.notify_paused(text)
        if was_running:self.suite.finish('vine' if self.vine_active else 'coffee',text,self.coffee.stop.is_set())
        if was_running:self.task_stopped(self.coffee.stop.is_set() or self.advice_only,
                                         '红藤秘弈' if self.vine_active else '咖啡工坊',text)
        self.vine_active=False

    def halt(self,msg):
        was_running=self.running
        hotel=self.hotel_active
        if hotel:
            self.suite.finish('hotel',msg)
            self.toggle_hotel()
            self.set_hotel_status(msg)
        elif self.running:self.toggle()
        self.set_status(msg)
        self.refresh_power()
        self.note(msg)
        if resilience.is_retry_exhausted_message(msg):
            self.notify_paused(msg)
        if was_running:self.task_stopped(False,'希尔伯特旅馆' if hotel else '自动任务',msg)

    def bring_forward(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def notify_paused(self,msg):
        """Five consecutive failures: flash taskbar, beep and show a tray notice."""
        logging.error('任务重试后暂停：%s',msg)
        if not self.suite.notices.publish('failure','任务暂停',msg):return
        from notifications import redact
        msg=redact(msg)
        try:
            QApplication.alert(self,30000)
            QApplication.beep()
        except Exception:
            logging.exception('任务栏提醒失败')
        self.tray_warning('OK-SP 任务已暂停',msg)

    def show_gate_warning(self,msg):
        if self.entering and not self.daily.stop.is_set():
            self.tray_warning('OK-SP 历练入口提醒',msg)
            QApplication.alert(self,15000)

    def show_mode_warning(self,msg):
        if self.running:
            self.tray_warning('OK-SP 战斗模式提醒',msg)

    def tray_warning(self,title,msg):
        try:
            if not hasattr(self,'tray'):
                self.tray=QSystemTrayIcon(self.brand_icon or self.windowIcon(),self)
                self.tray.setToolTip(i18n.t('OK-SP · 白银之城助手'))
                self.tray.messageClicked.connect(self.bring_forward)
            if QSystemTrayIcon.isSystemTrayAvailable():
                self.tray.show()
                self.tray.showMessage(i18n.t(title),i18n.translate_event(msg)[:240],
                                      QSystemTrayIcon.Warning,15000)
        except Exception:
            logging.exception('托盘提醒失败')

    def keys(self):
        if self.updates.installing or (not self.child_control.active and QApplication.activeModalWidget()
                                       and not self.updates.busy()):return
        self.worker.attack.watch()
        self.daily.attack.watch()
        paused=self.worker.combat_paused and (self.running or self.worker.preparing)
        if paused!=getattr(self,'combat_was_paused',False):
            self.combat_was_paused=paused
            self.combat_state.setText(i18n.t('自动战斗已暂停 · 切回游戏并确认战斗画面后继续。' if paused else
                                      dashboard.COMBAT_HINT))
        for vk in (0x77,):
            now=down(vk)
            edge=now and not self.prev.get(vk,False)
            self.prev[vk]=now
            if not edge:continue
            if managed_session.cancel_exit(self):return
            if self.executor:
                # Guest F8 is stop-only, including during login and handoff.
                if hasattr(self,'executor_stop'):self.executor_stop()
                return
            if vk==0x77 and (self.child_control.active or self.suite.patrol.active or self.suite.running or self.entering or self.worker.preparing or self.worker.inventory_scanning or self.brewing or self.running or self.isActiveWindow() or is_game(w.GetForegroundWindow())):
                self.power()

    def probe(self):
        if self.child_mode:
            self.set_status('请通过「查看独立桌面」核对游戏画面')
            return
        if not self.worker.inventory_scanning:self.worker.probe=True

    def closeEvent(self,event):
        if self.updates.installing:
            event.ignore()
            return
        managed_session.cancel_exit(self)
        game_start.cancel(self,closing=True)
        if self.window_guard:
            from screen import Capture
            self.window_guard.enabled=False
            if Capture.window_guard is self.window_guard:Capture.window_guard=None
            self.window_guard=None
        self.timer.stop()
        self.window_monitor.stop()
        self.suite.ready=False
        self.child_control.shutdown()
        self.suite.close()
        self.updates.shutdown()
        self.daily.stop.set()
        self.daily.attack.release()
        if self.daily.thread:self.daily.thread.join(2)
        if getattr(self,'record_daily',False) and self.daily.thread and not self.daily.thread.is_alive():
            self.record_daily=False
            self.suite.plans.record(book=self.daily.book)
        if self.worker.room_timer is not None:
            self.suite.plans.record(rooms=self.worker.room_timer.finish())
            self.worker.room_timer=None
        self.worker.live=False
        self.worker.cancel_setup()
        self.worker.attack.release()
        self.coffee.stop.set()
        if self.coffee.thread:self.coffee.thread.join(2)
        self.worker.exit.set()
        self.worker.live=False
        self.worker.thread.join(3)
        if getattr(self,'tray',None):
            try:self.tray.hide()
            except Exception:pass
        event.accept()

def check_portable(app,win):
    """Exercise the shipped UI and OCR without polling hotkeys or capturing the game."""
    from vision import Vision
    from PySide6.QtGui import QPainter,QFont,QFontDatabase,QFontMetrics
    import numpy as np
    # Check the viewer imports without connecting to or enabling a session.
    from child_desktop import prepare_viewer
    prepare_viewer()
    win.timer.stop()
    win.window_monitor.stop()
    win.setAttribute(Qt.WA_DontShowOnScreen)
    win.show()
    app.processEvents()
    if win.running or not win.worker.thread.is_alive() or win.grab().isNull():
        raise RuntimeError("标准版窗口初始化失败")
    # The offscreen Qt backend may start with an empty system font database.
    font=QFont("Microsoft YaHei UI",32)
    if not QFontMetrics(font).inFont("城"):
        path=Path(os.environ.get("SystemRoot","C:/Windows"))/"Fonts"/"msyh.ttc"
        if path.is_file():QFontDatabase.addApplicationFont(str(path))
        font=QFont("Microsoft YaHei UI",32)
        if not QFontMetrics(font).inFont("城"):
            raise RuntimeError("自检无法绘制中文，请检查当前系统的中文字体")
    image=QImage(540,120,QImage.Format_BGR888)
    image.fill(Qt.black)
    painter=QPainter(image)
    painter.setFont(font)
    painter.setPen(Qt.white)
    painter.drawText(36,84,"白银之城助手")
    painter.end()
    pixels=np.frombuffer(image.bits(),np.uint8).reshape(120,540,3)
    words=Vision().words(pixels,0,0,540,120)
    if not any("白银之城" in text for text,_,_ in words):
        raise RuntimeError("中文识别自检失败")
    print("OK-SP 自检通过",win.windowTitle(),words[0][0],flush=True)


def command_log(text):
    print('OK-SP ·',text,flush=True)
    if COMMAND_OUTPUT is not None and COMMAND_OUTPUT is not sys.stdout:
        try:print('OK-SP ·',text,file=COMMAND_OUTPUT,flush=True)
        except (OSError,UnicodeError):pass


def run_managed(app,win,request):
    # A manager run owns exactly one dispatch. No launcher setup, scheduled
    # jobs or update dialogs may hold the process open after the task ends.
    win.managed_task=True
    win.manager_close_task=managed_session.auto_close_task(request)
    if win.manager_close_task:command_log('管家 · 本次任务成功后将自动关闭游戏和官方启动器')
    if managed_session.run_managed(win,request):
        command_log('已在管家子会话内，直接执行本次任务')
    order=win.suite.j.order if request.task=='queue' else [request.task]
    background=win.buttons['background'].isChecked()
    command_log(f'{VERSION} · 配置 {win.cfgpath} · {" → ".join(order)} · 后台{"开启" if background else "关闭"}')
    request=win.suite.resolve_command(request)
    if request.task=='daily':
        command_log(f'每日任务 · 历练预算 {request.budget} 点 · {request.budget_source}')
        if not request.budget_explicit and not request.budget and not win.suite.j.pending and not win.manager_budget_problem():
            command_log('如需管家清体力，请在「每日任务」同时勾选「按预算清体力」和「管家沿用助手体力设置」')
    if win.suite.j.can_resume_managed(request):
        command_log('检测到上次中断的同一管家单项，符合不消费续跑条件')
    if hint:=win.suite.shop_hint():command_log(hint)
    elif 'vine' in order and request.no_shop:command_log('本次红藤将跳过桌边购买和刷新。')
    if 'hotel' in order:
        choices=win.hotel_choices
        target=(choices['hotel_level'].currentText()+' '+choices['hotel_difficulty'].currentText()
                if choices['hotel_level'].currentData() else '未指定关卡，仅接手当前旅馆')
        mode=choices['hotel_mode']
        command_log('旅馆 · '+mode.currentText()+' · '+target+' · 体力预算 '+str(request.budget if mode.currentData()=='full' else 0))
        command_log('旅馆固定使用简化模式 · 首次从大世界核对，房间内接手只提醒')
    if request.check_config:
        problem=win.suite.command_problem(request)
        command_log('配置检查失败 · '+problem if problem else '配置检查通过，未启动任务')
        win.close()
        return int(bool(problem))
    win.daily.progress.connect(command_log)
    win.daily.finished.connect(command_log)
    win.worker.objective.connect(command_log)
    win.worker.event.connect(command_log)
    win.worker.halted.connect(command_log)
    if not request.headless:win.show()
    code=1
    def check_result():
        nonlocal code
        suite=win.suite
        if suite.running or win.child_control.active or getattr(win,'_game_boot',None):return
        if managed_session.closing(win,command_log):return
        timer.stop()
        if suite.command_result=='' and not (suite.j.pending or suite.j.active or suite.j.blocked or suite.j.accounts.pending):
            if win.manager_close_task and not win.daily.close_assistant:
                command_log('任务已完成，游戏或启动器退出未确认，请检查进程。')
            elif request.close_game and not win.daily.close_assistant:
                command_log('日常已完成，游戏退出未完成 · '+win.daily_status.text())
            else:
                code=0
                command_log(request.task+' 已完成')
        else:
            reason=suite.command_result or '队列保存失败或已中断'
            command_log(request.task+' 未完成 · '+reason)
            hint=suite.recovery_hint()
            if hint and hint not in reason:command_log(hint)
        win.close()
        app.exit(code)

    timer=QTimer(win)
    timer.timeout.connect(check_result)
    previous_hook=sys.excepthook
    def task_exception(kind,error,tb):
        # Qt reports unhandled slot errors through sys.excepthook and would
        # otherwise leave a headless job running until the manager kills it.
        nonlocal code
        sys.excepthook=previous_hook
        code=1
        timer.stop()
        traceback.print_exception(kind,error,tb)
        command_log('任务异常退出，请检查 runtime/assistant.log')
        QTimer.singleShot(0,win.close)
        QTimer.singleShot(0,lambda:app.exit(1))

    def start():
        command_log('收到任务请求 · '+request.task+' · 预算 '+str(request.budget))
        if request.resolution:command_log('管家指定窗口尺寸 '+request.resolution+' · 按助手的 16:9 窗口设置处理')
        try:
            handle=None if win.child_mode else locate()
            if handle and w.IsIconic(handle):
                win.suite.command_result='游戏已最小化，请还原游戏窗口，可以保持在后台'
            elif handle and request.headless and not background and w.GetForegroundWindow()!=handle:
                win.suite.command_result='游戏不在前台，请在「窗口采集」开启后台运行或将游戏切回前台'
            elif handle and read_only(handle):
                win.suite.command_result=PERMISSION
            else:win.suite.command(request)
        except Exception:
            traceback.print_exc()
            command_log('启动任务失败，请检查 runtime/assistant.log')
            win.close()
            app.exit(1)
            return
        timer.start(200)
    sys.excepthook=task_exception
    try:
        QTimer.singleShot(0,start)
        app.exec()
    finally:
        sys.excepthook=previous_hook
    return code


if __name__=='__main__':
    from task_plan import command
    try:request=command(sys.argv[1:])
    except ValueError as exc:
        command_log('参数错误 · '+str(exc))
        sys.exit(2)
    if PACKAGED:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('OKSP.Standard')
    try:
        _pre_cfg = json.loads((CONFIG/'settings-standard.json').read_text(encoding='utf8'))
        i18n.set_language(i18n.normalize_language(_pre_cfg.get('language') if isinstance(_pre_cfg, dict) else None))
    except (OSError, ValueError):
        i18n.set_language(i18n.DEFAULT_LANGUAGE)
    app=QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(ROOT/'icons/icon.ico')))
    from child_desktop import viewer_running,offer_reconnect,show_desktop
    if CHILD_EXECUTOR:
        from child_executor import run
        sys.exit(run(app,Panel,RUNTIME,sys.argv[2]))
    if viewer_running(RUNTIME):
        if SCHEDULE_WAKE:sys.exit(0)
        if request:
            command_log('独立桌面窗口已打开，请在里面启动助手。')
        elif '--self-test' not in sys.argv:
            QMessageBox.information(None,i18n.t('OK-SP'),i18n.t('独立桌面窗口已打开，请在里面启动助手。'))
        sys.exit(2)
    lock=QLockFile(str(RUNTIME/'app.lock'))
    if not lock.tryLock(50):
        if request:
            command_log('已有 OK-SP 实例正在运行，任务未启动')
            sys.exit(2)
        if SCHEDULE_WAKE:sys.exit(0)
        if '--self-test' in sys.argv:sys.exit(2)
        if offer_reconnect(RUNTIME,lock):sys.exit(0)
        QMessageBox.information(None,i18n.t("OK-SP"),i18n.t("白银之城助手已运行。请在任务栏切换窗口。\n"
                                "如果当前显示「仅识别」，请先退出旧实例，再以管理员身份重新启动 ok-sp.exe。"))
        sys.exit(0)
    from child_link import executor_lock
    previous=executor_lock(RUNTIME)
    if not previous.tryLock(0):
        if request:
            command_log('独立桌面执行端尚未退出，请稍后再试。')
        elif not SCHEDULE_WAKE:
            QMessageBox.information(None,i18n.t('OK-SP'),i18n.t('独立桌面执行端尚未退出，请稍后再试。'))
        sys.exit(2)
    previous.unlock()
    if SCHEDULE_WAKE:
        from task_plan import Journal, due
        from windows_schedule import token
        from datetime import datetime
        try:
            data=json.loads((CONFIG/'settings-standard.json').read_text(encoding='utf8'))
            profile=server_profile.from_settings(data)
        except FileNotFoundError:
            profile=server_profile.DEFAULT
        except (OSError,ValueError,AttributeError):
            lock.unlock()
            sys.exit(2)
        saved=Journal(profile.workspace(RUNTIME/'automation'))
        if (saved.blocked or saved.pending or token(saved.mode,saved.anchor,saved.weekdays)!=SCHEDULE_WAKE
                or not due(saved.mode,saved.anchor,datetime.now(),saved.last,saved.weekdays)):
            lock.unlock()
            sys.exit(0)
    win=Panel()
    if '--test' not in sys.argv:game_start.install(win)
    if request and request.exit:
        try:sys.exit(run_managed(app,win,request))
        finally:lock.unlock()
    if '--self-test' in sys.argv:
        try:
            check_portable(app,win)
        finally:
            win.close()
            lock.unlock()
        sys.exit(0)
    win.show()
    if win.config_warning and '--self-test' not in sys.argv and '--test' not in sys.argv:
        if win.config_corrupt_backup:
            answer=QMessageBox.question(win,i18n.t("配置读取异常"),i18n.translate_event(win.config_warning)+
                i18n.t("\n\n是否使用默认设置继续？确认后才会替换原文件；选择「否」将退出并保留原文件。"),
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)
            if answer!=QMessageBox.Yes:
                win.close()
                lock.unlock()
                sys.exit(0)
            win.config_write_blocked=False
            win.save_config()
        else:
            QMessageBox.warning(win,i18n.t("配置读取异常"),i18n.translate_event(win.config_warning))
    if '--test' not in sys.argv and request:
        win.pending_command=True
        def launch_request():
            win.pending_command=False
            win.suite.command(request)
        QTimer.singleShot(2500,launch_request)
    if '--test' not in sys.argv and not SCHEDULE_WAKE and os.environ.get('OK_DISABLE_PYAPPIFY')!='1':
        # Allow PyAppify to finish its startup check and shortcut updates first.
        if PACKAGED and not win.config_warning:
            def finish_startup():
                if win.close_launcher_after_start.isChecked() and win.worker.thread.is_alive():
                    close_startup_launcher()
            QTimer.singleShot(2000,finish_startup)
        view,tag,method=take_launcher_request(PACKAGED,request)
        if view=='profiles':
            win.switchTo(win.pages['sessions'])
        elif view=='version':
            win.switchTo(win.pages['about'])
            QTimer.singleShot(0,lambda:win.updates.launcher_version(tag))
        elif view=='updates':
            win.switchTo(win.pages['about'])
            QTimer.singleShot(0,win.updates.manage_versions)
        else:
            launcher_ui.choose_launcher(win,first=True)
            if not request and win.launch_on_open.isChecked():QTimer.singleShot(0,lambda:game_start.defer(win))
            QTimer.singleShot(1600,lambda:win.updates.startup(method))
    if '--test' in sys.argv:
        def finish():
            print(win.status.text(),win.worker.thread.is_alive(),win.size())
            win.grab().save(str(RUNTIME/'panel.png'))
            win.close()
        win.probe()
        QTimer.singleShot(6200,finish)
    while True:
        app.exec()
        desktop=getattr(win,'open_child_desktop',False)
        if not win.next_session and not desktop:break
        threads=(win.worker.thread,win.daily.thread,win.coffee.thread,win.suite.patrol._thread)
        if any(thread and thread.is_alive() for thread in threads):
            QMessageBox.warning(None,'未切换会话','上一会话仍在结束，请稍后重新打开助手。')
            break
        if desktop:
            # No parent task loop or global hotkey polling while viewing.
            # Release the installation lock for the normal app inside Windows.
            win.deleteLater()
            show_desktop(ROOT/'runtime',lock)
            sys.exit(0)
        from sessions import enter
        name,identity=win.next_session
        reload_profile=getattr(win,'reload_profile',False)
        win.deleteLater()
        try:CONFIG,LOGS=enter(ROOT,name,identity,PACKAGED)
        except (ValueError,OSError) as exc:
            QMessageBox.warning(None,'会话不可用',str(exc))
            break
        RUNTIME=LOGS
        win=Panel(name)
        if '--test' not in sys.argv:game_start.install(win)
        win.show()
        win.switchTo(win.pages['settings' if reload_profile else 'sessions'])
    lock.unlock()
