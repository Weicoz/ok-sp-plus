"""Optional local tools. Only the panel thread changes the queue or launches tasks."""
from copy import copy
from datetime import datetime
import threading
import time

from PySide6.QtCore import QDateTime, Qt
from PySide6.QtWidgets import QApplication, QDateTimeEdit, QLabel, QLineEdit, QMessageBox
from qfluentwidgets import CheckBox, ComboBox, FluentIcon as Icon
from shiboken6 import isValid as _qt_is_valid

import i18n
from game_mute import GameMute
from key_bindings import KeyBindings
from panel_kit import Button, caption, label, layout, scroll, surface, toggle
from patrol import Patrol
from screen import is_game, win32process, w
from sound_observer import SoundObserver
from task_plan import TASKS, MODES, Journal, success
from training_goals import TrainingGoals
from server_profile import DEFAULT as DEFAULT_SERVER
from combat_profiles import CombatProfiles
from sessions import Sessions
from account_queue import AccountQueue
from screen import game_identity, locate, read_only
from notifications import Notifications
from queue_handoff import Handoff
from queue_ledger import RESOURCES, BY_BALANCE, VINE_LOSS_REVIEW
from dev_tools import DeveloperTools


def page(title):
    area=scroll()
    body=layout(area.widget(),margins=(24,20,24,24),gap=14)
    body.setAlignment(Qt.AlignTop)
    body.addWidget(label(title,24,True))
    return area,body


def card(body,title,hint):
    panel=surface()
    body.addWidget(panel)
    rows=layout(panel,margins=(18,16,18,16),gap=12)
    rows.addWidget(label(title,16,True))
    rows.addWidget(label(hint,13,ink='dim',wrap=True))
    return rows


def row(parent,*widgets):
    box=surface('clear')
    bar=layout(box,True,gap=10)
    for item in widgets:bar.addWidget(item)
    if widgets and isinstance(widgets[-1],QLabel) and widgets[-1].wordWrap():
        bar.setStretch(len(widgets)-1,1)
    else:bar.addStretch()
    parent.addWidget(box)


def week_label(days,anchor):
    sep = i18n.t('、')
    return sep.join(i18n.t('周'+'一二三四五六日'[d]) for d in (days or (anchor.weekday(),)))


class Audio:
    def __init__(self,folder=None):
        self.page,body=page('游戏声音')
        self.mute=GameMute()
        self.observer=SoundObserver(folder=folder)
        self.thread=None
        self.error=''
        self._details_raw=''
        self.stop=threading.Event()
        self.silent=toggle(False,'后台静音')
        box=card(body,'后台静音','自动保存当前会话的选择。只静音后台游戏，切回游戏或退出助手时恢复原有声音状态。')
        row(box,self.silent,label('切到其他窗口时静音'))
        box=card(body,'声音与战斗提示','仅在本会话的 runtime/automation/combat_audio.json 保存化解、闪避和对照样本的频谱特征与统计，不保存录音、不按键。关闭静音后再观察。')
        self.observe=toggle(False,'观察声音')
        row(box,self.observe,label('观察化解和闪避提示'),Button('secondary','清空声音样本',None,self.clear_samples))
        self.details=label('',14,wrap=True,tr=False)
        box.addWidget(self.details)
        self._i18n_cb=self._retranslate
        i18n.on_change(self._i18n_cb)

    def _retranslate(self):
        if not _qt_is_valid(self.details):return
        self.details.setText(i18n.translate_event(self._details_raw))

    def clear_samples(self):
        if QMessageBox.question(self.page,i18n.t('清空声音样本'),i18n.t('删除本会话的声音特征和统计？'),
                                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
            self.observe.setChecked(False)
            self.observer.clear_samples()

    def capture(self,pid):
        try:
            from game_loopback import capture
            capture(pid,self.stop,self.observer.feed)
        except Exception as exc:
            if not self.stop.is_set():self.error='游戏音频不可用 · '+str(exc)
        finally:self.observer.stop()

    def tick(self,h):
        pid=0
        if (self.silent.isChecked() or self.observe.isChecked()) and h and is_game(h):
            try:pid=win32process.GetWindowThreadProcessId(h)[1]
            except Exception:pass
        self.mute.tick(pid,self.silent.isChecked() and w.GetForegroundWindow()!=h)
        wanted=self.observe.isChecked() and not self.silent.isChecked()
        if not wanted or not pid or self.observer.pid!=pid:
            self.stop.set()
        if self.thread and not self.thread.is_alive():
            self.thread=None
            if self.stop.is_set():self.error=''
            elif self.error:self.observe.setChecked(False)
        if pid and wanted and self.observe.isChecked() and self.thread is None:
            self.stop.clear()
            self.error=''
            self.observer.start(pid)
            self.thread=threading.Thread(target=self.capture,args=(pid,),daemon=True)
            self.thread.start()
        hint='请先关闭后台静音' if self.observe.isChecked() and not wanted else '等待游戏窗口' if wanted and not pid else self.error
        self._details_raw=hint or self.observer.summary()
        self.details.setText(i18n.translate_event(self._details_raw))

    def close(self):
        self.stop.set()
        if self.thread:self.thread.join(1)
        self.mute.close()


class Suite:
    def __init__(self,p):
        self.name = '已保存的任务队列'
        self._last_msg=''
        self.command_result=None
        self.stop_reason=''
        self.p=p
        folder=p.cfgpath.parent/'runtime'/'automation'
        self.server=getattr(p,'server_profile',DEFAULT_SERVER)
        workspace=self.server.workspace(folder)
        self.j=Journal(workspace)
        self.sessions=Sessions(p)
        self.notices=Notifications(p,folder)
        self.tools=DeveloperTools(p,None)
        p.worker.template_frame.connect(self.tools.inspect)
        self.running=False
        self.awaiting=0
        self.handoff=None
        self.stopping=False
        self.vine_loss_exit=False
        self.coffee_run=self.coffee_exit=None
        self.ledger=None
        self.recovering=False
        self.resume_transfer=False
        self.last_signal=0.
        self.missing_since=None
        self.window_seen=False
        self.run_identity=None
        self.recent=set()
        self.launching=False
        self.cli=None
        self.pause_after=False
        self.spending=False
        self.goals=TrainingGoals(p,workspace,server=self.server)
        self.bindings=KeyBindings(p,folder)
        self.profiles=CombatProfiles(p,folder)
        from role_policy import Policies
        from axis_page import AxisPage
        self.policies=Policies(folder)
        self.axis_page=AxisPage(self.policies)
        self.patrol=Patrol(p,folder/'routes')
        self.audio=Audio(folder)
        self.cooling=False
        self.attempt=None
        p.worker.assists=p.daily.assists=self
        p.worker.portrait.connect(self.profiles.preview)
        p.worker.inventory.connect(self.goals.preview_inventory)
        p.worker.weekly_quota.connect(self.goals.preview_weekly)
        p.worker.objective.connect(self.progress)
        p.worker.hotel_retry.connect(self.hotel_recheck)
        p.daily.progress.connect(self.progress)
        p.coffee.event.connect(self.progress)
        entries=[
            ('schedule','计划任务',Icon.CALENDAR,self.schedule()),
            ('sessions','子会话',Icon.FULL_SCREEN,self.sessions.page),
            ('notifications','通知',Icon.MESSAGE,self.notices.page),
            ('training','培养目标',Icon.FLAG,self.goals.page),
            ('bindings','游戏按键',Icon.SETTING,self.bindings.page),
            ('profiles','角色方案',Icon.PEOPLE,self.profiles.page),
            ('axes','排轴',Icon.DOCUMENT,self.axis_page),
            ('audio','游戏声音',Icon.VOLUME,self.audio.page),
            ('patrol','巡游路线',Icon.FLAG,self.patrol.page),
            ('scripts','脚本',Icon.CODE,self.tools.scripts),
            ('templates','模板',Icon.PHOTO,self.tools.templates),
            ('diagnostics','诊断',Icon.HEART,self.tools.diagnostics)]
        self.rotation_ui=AccountQueue(self,row)
        for key,title,icon,area in entries:
            for field in area.findChildren(QLineEdit):
                if type(field) is QLineEdit and not isinstance(field.parent(),QDateTimeEdit):
                    field.setProperty('automation',True)
            p.pages[key]=area
            p.content.addWidget(area)
        links=[(key,title,icon) for key,title,icon,_ in entries]
        self.links=[('自动化',links[:-3]),('开发',links[-3:])]
        self._i18n_cb=self._retranslate
        i18n.on_change(self._i18n_cb)

    def _retranslate(self):
        if not _qt_is_valid(self.saved):return
        self.show_plan(self._last_msg)

    @property
    def temporary_plan(self):
        return hasattr(self,'rotation_ui') and self.rotation_ui.original is not None

    @property
    def account_mode(self):
        return bool(self.running and self.j.rotation)

    @property
    def run_goals(self):
        return self.rotation_ui.goals if self.account_mode else self.goals

    def allow(self,img,move,guard,dodge,*,strip_override=None,repeat=False):
        if not repeat and self.audio.observer.running:
            from combat import defense_prompt
            if defense_prompt(img,strip_override=strip_override)[0]==move:self.audio.observer.mark(move)
        options=self.profiles.filter(img,guard,dodge)
        return options[move=='dodge']

    def schedule(self):
        area,body=page('计划任务')
        j=self.j
        # The schedule selector and the unfinished run have separate lifetimes.
        # Keep the route to recovery above the disabled editor on small screens.
        self.recovery_bar=surface()
        notice=layout(self.recovery_bar,True,margins=(18,12,18,12),gap=12)
        self.recovery_text=label('',14,wrap=True,tr=False)
        self.recovery_jump=Button('secondary',slot=self.open_recovery,tr=False)
        notice.addWidget(self.recovery_text,1)
        notice.addWidget(self.recovery_jump)
        body.addWidget(self.recovery_bar)
        self.schedule_area=area
        box=card(body,'任务队列','按顺序执行，任务之间须识别到大世界。每项最多排一次。修改后请保存，未保存的编辑不会生效。')
        self.editor=surface('clear')
        fields=layout(self.editor,gap=12)
        self.order=ComboBox()
        for key in j.order:self.order.addItem(i18n.t(TASKS[key]),userData=key)
        i18n.bind_combo_map(self.order,TASKS)
        self.choice=ComboBox()
        for key,title in TASKS.items():self.choice.addItem(i18n.t(title),userData=key)
        i18n.bind_combo(self.choice,[(title,key) for key,title in TASKS.items()])
        def btn(text,fn):return Button('go' if fn==self.start else 'secondary',text,None,fn)
        row(box,self.choice,btn('加入队列',lambda:self.change('add')),btn('优先执行待办项',self.prioritize))
        self.insert_button=btn('仅本轮插入',self.insert_next)
        row(box,self.insert_button,caption('在当前任务结束并确认大世界后执行，不消耗体力或补活跃物品。'))
        box.addWidget(self.editor)
        row(fields,self.order,btn('上移',lambda:self.change(-1)),btn('下移',lambda:self.change(1)),btn('移除',lambda:self.change('remove')))
        self.mode=ComboBox()
        for m in MODES:self.mode.addItem(i18n.t(m),userData=m)
        i18n.bind_combo(self.mode,[(m,m) for m in MODES])
        self.mode.setCurrentIndex(MODES.index(j.mode))
        self.when=QDateTimeEdit(QDateTime(j.anchor))
        self.when.setProperty('automation',True)
        self.when.setDisplayFormat('yyyy-MM-dd ddd HH:mm')
        self.when.setCalendarPopup(True)
        self.when.setMinimumHeight(32)
        self.when.setMinimumWidth(232)
        row(fields,self.mode,self.when)
        self.weekly_days=surface('clear')
        daybar=layout(self.weekly_days,True,gap=10)
        self.days=[]
        for d,title in enumerate('一二三四五六日'):
            button=CheckBox('周'+title)
            i18n.bind_attr(button,'setText','周'+title)
            button.setChecked(d in j.weekdays)
            self.days.append(button)
            daybar.addWidget(button)
        daybar.addStretch()
        fields.addWidget(self.weekly_days)
        self.weekly_days.setVisible(j.mode=='每周')
        self.mode.currentIndexChanged.connect(lambda *_:self.weekly_days.setVisible(self.mode.currentData()=='每周'))
        self.rotate_at_time=toggle(bool(j.timed_rotation),'定时轮换账号')
        self.rotate_at_time.setEnabled(self.server.rotation_allowed)
        rotation_hint='到点执行「子会话」中的账号轮换，需要游戏已启动' if self.server.rotation_allowed else '国际服或绑定 UID 时不自动轮换账号'
        row(fields,self.rotate_at_time,label(rotation_hint))
        fields.addWidget(label('按本地时间执行，每周可多选，未勾选则沿用起始日期的星期。错过或忙碌时跳过。修改后需重新注册 Windows 定时启动。',13,ink='dim',wrap=True))
        from plan_tools import PlanTools
        self.plans=PlanTools(self,fields,row)
        self.paid=toggle(j.paid,'允许按任务设置消费')
        row(fields,self.paid,label('允许按各任务设置消耗体力及补活跃物品'))
        self.skip_coffee=toggle(j.skip_coffee,'交接时跳过咖啡奖励')
        row(fields,self.skip_coffee,label('咖啡仅在本次无消费局直接交接时放弃奖励。跳过后无法补领。',13,wrap=True))
        self.skip_vine_loss=toggle(j.skip_vine_loss,'红藤失败后放弃奖励')
        row(fields,self.skip_vine_loss,label('仅在队列交接时退出失败结算，退出后无法补领。关闭时保留奖励并暂停队列。',13,wrap=True))
        row(fields,btn('保存计划',self.save))
        fields.addWidget(caption('连续执行旅馆时请指定关卡并开启自动开战、自动过门和通关返回。红藤需开启自动进入牌桌。'))
        box=card(body,'资源与账单','历练与旅馆共用精力，咖啡和红藤共用空闲行程。各项上限按顺序执行，实际领取以游戏剩余余额为准。')
        self.preview_cost=label('',14,wrap=True,tr=False)
        self.receipts=label('',14,wrap=True,tr=False)
        box.addWidget(self.preview_cost)
        box.addWidget(self.receipts)
        self.charged=btn('已核实扣除',lambda:self.reconcile(True))
        self.uncharged=btn('已核实未扣除',lambda:self.reconcile(False))
        row(box,self.charged,self.uncharged)
        box=card(body,'运行与恢复','F8 停止并保留队列。中断后先核对账单，继续时默认不消费。完成的任务和已记录的局数不会重跑。')
        self.saved=label('',14,wrap=True,tr=False)
        self.state=label('',14,wrap=True,tr=False)
        box.addWidget(self.saved)
        box.addWidget(self.state)
        row(box,btn('运行已保存队列',self.start),btn('本项结束后暂停',self.pause),btn('继续队列',self.resume))
        self.skip_button=btn('核对后跳过当前项',self.skip)
        self.clear_button=btn('清空待执行项',self.clear)
        row(box,self.skip_button,self.clear_button)
        self.plans.build(body,card,row)
        self.show_plan()
        return area

    def change(self,action):
        if self.j.pending or self.running or self.j.blocked:return
        combo=self.order
        index=combo.currentIndex()
        if action=='add':
            key=self.choice.currentData()
            if combo.findData(key)<0:combo.addItem(i18n.t(TASKS[key]),userData=key)
            combo.setCurrentIndex(combo.findData(key))
        elif action=='remove':
            if combo.count()>1:combo.removeItem(index)
        elif 0<=index+action<combo.count():
            key=combo.currentData()
            combo.removeItem(index)
            combo.insertItem(index+action,i18n.t(TASKS[key]),userData=key)
            combo.setCurrentIndex(index+action)

    def open_recovery(self):
        # Scrolling is the only action here. Never confirm a debit or resume.
        target=self.receipts if self.j.accounts.pending else self.state
        self.schedule_area.ensureWidgetVisible(target,0,130)

    def refresh_recovery(self):
        j=self.j
        review=bool(j.accounts.pending)
        stopped=not (self.running or j.blocked)
        self.skip_button.setEnabled(stopped and bool(j.active) and not review)
        self.clear_button.setEnabled(stopped and bool(j.pending) and not review)
        self.recovery_bar.setVisible(stopped and bool(j.pending or review))
        if not stopped or not (j.pending or review):return
        if review:
            text=i18n.t('有消费待核对。请先核对游戏余额，再确认是否扣除。')
        else:
            hint=('上次的「{task}」尚未完成。「不启用」只关闭定时启动，未完成的队列仍会保留。'
                  if j.mode=='不启用' else '上次的「{task}」尚未完成。')
            text=i18n.t(hint,task=i18n.t(TASKS[j.pending[0]]))
        self.recovery_text.setText(text)
        self.recovery_jump.setText(i18n.t('查看资源与账单' if review else '查看运行与恢复'))

    def show_plan(self,msg=''):
        self._last_msg=msg
        j=self.j
        if not self.running:self.plans.finish_timed()
        def names(keys):return ' → '.join(i18n.t(TASKS[key]) for key in keys)
        # pending keeps the active task until its result is recorded.
        waiting=[k for k in j.pending if k!=j.active] if self.running else []
        self.p.queue_pill.setVisible(bool(waiting))
        if waiting:
            self.p.queue_pill.setText(i18n.t('排队 {count}',count=len(waiting)))
            self.p.queue_pill.setToolTip(i18n.t('本轮待执行 · ')+names(waiting))
        saved_text=i18n.t('已保存 · ')+names(j.order)+' · '+i18n.t(j.mode)+i18n.t(' · 允许按设置消费' if j.paid else ' · 不消费')
        if j.mode=='每周':
            saved_text+=' · '+week_label(j.weekdays,j.anchor)
        if j.timed_rotation:saved_text+=' · '+i18n.t('定时轮换 {count} 个账号',count=len(j.timed_rotation))
        if j.rotation and not j.blocked:
            saved_text=i18n.t('账号方案 · ')+names(j.run_order)+i18n.t(' · 本次允许按方案消费' if self.running and self.spending else ' · 不消费')
        saved_text+=' · '+i18n.t('{count} 轮',count=j.cycles.options["repeat"])
        self.saved.setText(saved_text)
        self.plans.refresh()
        state_msg=i18n.translate_event(msg) if msg else ''
        if j.blocked:state_msg=i18n.t('计划记录异常，已停用。请核对 runtime/automation/queue.json')
        elif j.pending:
            status='执行中' if self.running else '待核对' if j.active else '已暂停'
            if self.running and self.awaiting:
                status='核对账号与任务页面' if j.rotation else '等待大世界'
            pending_names=' → '.join(i18n.t(TASKS[k])+(i18n.t('（本轮不消费）') if k in j.extra else '') for k in j.pending)
            round_prefix=i18n.t('第 {index}/{count} 轮',index=j.cycles.index,count=j.cycles.count)
            state_msg+=f'\n{round_prefix} · {i18n.t(status)} · {pending_names}'
            if not self.running and not msg:
                state_msg+='\n'+i18n.t(self.recovery_hint())
        if self.running and not self.spending and not (self.cli and self.cli.budget):
            state_msg+=i18n.t(' · 本轮不消费')
        if hint:=self.shop_hint():state_msg+='\n'+i18n.t(hint)
        if hasattr(self,'rotation_ui'):
            ui=self.rotation_ui
            if j.rotation and not j.blocked:
                state_msg=i18n.translate_event(ui.head())+' · '+state_msg.strip()
                ui.set_state_text(state_msg,raw=False)
            if self.temporary_plan and not self.running:
                if not j.rotation or j.blocked:ui.set_state_text(state_msg,raw=False)
                ui.restore()
        self.state.setText(state_msg.strip() or i18n.t('等待启动'))
        self.refresh_recovery()
        self.editor.setEnabled(not (j.pending or j.blocked or self.running))
        self.choice.setEnabled(not j.blocked)
        self.insert_button.setEnabled(bool(j.pending and not j.blocked and not j.rotation and not self.cli and not self.awaiting))
        self.refresh_accounts()

    def insert_next(self):
        j=self.j
        if not j.pending or j.blocked or j.rotation or self.cli or self.awaiting:return
        key=self.choice.currentData()
        if key in j.order or key in j.pending or key in j.extra or key in j.accounts.rows:
            self.show_plan('本轮已有这项任务，未重复插入。可优先执行待办项。')
            return
        if self.store(lambda:j.insert_next(key)):self.show_plan('已插入下一项，不修改已保存的计划')

    def prioritize(self):
        j=self.j
        key=self.choice.currentData()
        if not j.pending or j.blocked or j.rotation or self.awaiting or key==j.active:return
        if key not in j.pending:
            self.show_plan('只能调整本轮尚未运行的任务')
            return
        j.pending.remove(key)
        j.pending.insert(int(bool(j.active)),key)
        if self.store(j.save):self.show_plan('已调整下一项，等待大世界确认')

    def store(self,action):
        try:action()
        except (OSError,ValueError) as exc:
            self.j.blocked=True
            self.running=False
            self.p.note('队列暂停 · '+str(exc))
            self.show_plan()
            return False
        return True

    def save(self):
        if self.j.pending or self.running:return
        anchor=self.when.dateTime().toPython().replace(second=0,microsecond=0,tzinfo=None)
        mode=self.mode.currentData()
        days=tuple(d for d,b in enumerate(self.days) if b.isChecked()) if mode=='每周' else ()
        rotation=None
        if self.rotate_at_time.isChecked() and mode!=MODES[0]:
            try:
                rotation=self.rotation_ui.schedule_snapshot(week_label(days,anchor) if mode=='每周' else i18n.t(mode),anchor,
                    self.paid.isChecked(),self.skip_coffee.isChecked(),self.skip_vine_loss.isChecked())
            except (ValueError,OSError,KeyError,TypeError,RecursionError) as exc:
                self.show_plan('未保存定时轮换 · '+str(exc))
                return
            if not rotation:return
        else:self.rotate_at_time.setChecked(False)
        self.j.timed_rotation=rotation
        self.j.order=[self.order.itemData(i) for i in range(self.order.count())]
        self.j.mode=mode
        self.j.anchor=anchor
        self.j.weekdays=days
        self.j.paid=self.paid.isChecked()
        self.j.skip_coffee=self.skip_coffee.isChecked()
        self.j.skip_vine_loss=self.skip_vine_loss.isChecked()
        self.j.cycles.options=self.plans.options()
        self.j.timed_options=self.plans.temporary() if self.j.mode!=MODES[0] else {}
        if self.store(self.j.save):self.show_plan('计划已保存')

    def busy(self):
        p=self.p
        if getattr(getattr(p,'child_control',None),'active',False):return True
        if getattr(p.worker,'inventory_scanning',False):return True
        return bool(self.handoff or p.running or p.entering or p.brewing or p.worker.preparing or self.patrol.active or getattr(getattr(p,'updates',None),'installing',False))

    def caps(self,key,enabled,cli=None):
        from affairs import ACTIVITY_CAP
        p=self.p
        override=cli.budget if cli and cli.task==key else None
        def cap(value):return override if override is not None else value if enabled else 0
        if key=='daily':
            extras=enabled and p.daily_rewards.isChecked()
            return dict(energy=cap(p.daily_limit()),leisure=ACTIVITY_CAP if extras and p.daily_coffee.isChecked() else 0,
                        item=int(extras and p.daily_food.isChecked()))
        if key=='hotel':
            mode=getattr(p,'hotel_choices',{}).get('hotel_mode')
            if mode is not None and mode.currentData() in ('weekly','elite'):return dict(energy=0)
            return dict(energy=cap(p.hotel_budget.value() if p.buttons['hotel_claim'].isChecked() else 0))
        claim=p.vine_claim if key=='vine' else p.cafe_claim
        return dict(leisure=cap(BY_BALANCE if claim.isChecked() else 0))

    def refresh_accounts(self):
        j=self.j
        totals={k:0 for k in RESOURCES}
        managed=self.running and self.cli is not None
        for key in (self.budgets if managed else j.run_order if not j.blocked else j.order):
            caps=self.budgets.get(key,{}) if managed or self.account_mode else self.caps(key,j.paid and not j.rotation)
            for k,n in caps.items():
                if n==BY_BALANCE:totals[k]='按实际余额'
                elif isinstance(totals[k],int):totals[k]+=n
        costs='   '.join(f"{i18n.t(RESOURCES[k])} {i18n.t(n) if isinstance(n,str) else n}" for k,n in totals.items())
        self.preview_cost.setText(i18n.t('各任务上限合计（非当前余额）')+'   '+costs)
        previous={r:sum(d.get(r,0) for d in j.cycles.used.values()) for r in RESOURCES}
        carry=i18n.t('前面各轮已消费')+'   '+'   '.join(f'{i18n.t(RESOURCES[r])} {n}' for r,n in previous.items())+'\n' if any(previous.values()) else ''
        titles={k:i18n.t(v) for k,v in TASKS.items()}
        self.receipts.setText(carry+j.accounts.report(titles,translate=i18n.t))
        for button in (self.charged,self.uncharged):
            button.setVisible(bool(j.accounts.pending))
            button.setEnabled(not (self.running or self.busy() or j.blocked))

    def reconcile(self,charged):
        book=self.j.accounts
        if self.busy() or self.running or not book.pending or self.j.blocked:return
        key,res,n=book.pending
        result='已扣除' if charged else '未扣除'
        if QMessageBox.question(self.p,i18n.t('人工核对账单'),
                i18n.t('{task} · {resource} {amount}。已在游戏内确认{result}？只更改本地记录，不点击游戏。',
                       task=i18n.t(TASKS[key]),resource=i18n.t(RESOURCES[res]),amount=n,result=i18n.t(result)),
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        def settle():
            if charged and self.j.cycles.history:
                last=self.j.cycles.history[-1]
                if last[1]==key and last[2]==self.j.cycles.index and last[4]=='暂停':
                    last[-1][res]=last[-1].get(res,0)+n
            book.settle(charged)
        if self.store(settle):
            self.show_plan('已记录'+result+'。继续队列将不再消费。')

    def progress(self,message):
        if not self.running or not self.j.active:return
        # Repeated waiting/status messages cannot keep a stalled task alive.
        text=message.split(' / ')[0]
        if text not in self.recent:
            self.recent.add(text)
            self.last_signal=time.monotonic()

    def hotel_recheck(self,event):
        """A fresh room observation can renew liveness without reporting progress."""
        if (not self.running or self.j.active!='hotel' or self.stopping or self.awaiting
                or self.j.blocked or not self.p.hotel_active):return
        version,ledger,target,observed=event
        worker=self.p.worker
        if (not worker.live or not worker.thread.is_alive() or worker.exit.is_set()
                or version!=worker.version or target!=worker.run_target
                or worker.run_hotel is None or worker.run_hotel.bill is not None
                or not 0<=time.monotonic()-observed<=10):return
        h,identity=target
        expected=self.rotation_ui.identity if self.account_mode else self.run_identity
        if (not expected or identity!=expected or locate()!=h or game_identity(h)!=identity
                or read_only(h)):return
        with self.j.accounts.lock:
            if (ledger is None or ledger is not self.ledger or ledger is not worker.ledger
                    or ledger is not self.j.accounts.current or self.j.accounts.pending is not None):return
            self.last_signal=max(self.last_signal,observed)

    def resolve_command(self,args):
        # Freeze the requested daily cap before queue accounting. A zero
        # explicitly supplied by the caller always overrides the checkbox.
        if not args or args.task!='daily' or hasattr(args,'budget_source'):return args
        request=copy(args)
        if args.budget_explicit:
            request.budget_source='命令行 --budget'
        elif args.exit and (problem:=self.p.manager_budget_problem()):
            request.budget=0
            request.budget_source=problem
        elif args.exit and self.p.manager_daily_budget.isChecked():
            request.budget=self.p.daily_limit()
            request.budget_source='管家沿用助手设置' if request.budget else '管家沿用助手设置，清体力已关闭'
        else:
            request.budget=0
            request.budget_source='管家默认，未指定预算' if args.exit else '命令行默认，未指定预算'
        return request

    def daily_budget_source(self):
        if not self.running:return '助手设置'
        if 'daily' in self.j.extra:return '队列插队，不消费'
        if self.cli:
            return self.cli.budget_source if self.cli.task=='daily' else '命令行队列，不消费'
        if not self.spending:return '队列不消费'
        return '任务队列与助手设置'

    def start(self,*,cli=None,rotation=None,spend=False):
        if getattr(self.p,'invalid_server',False):
            self.show_plan(self.p.config_warning)
            return False
        cli=self.resolve_command(cli)
        resume=self.j.can_resume_managed(cli)
        if self.busy() or self.running or (self.j.pending and not resume) or self.j.blocked or self.j.accounts.pending:
            self.show_plan('已有任务或未完成的队列')
            return False
        if getattr(self.p,'child_mode',False):
            if rotation is not None:
                self.show_plan('多账号轮换请在独立桌面内运行')
                return False
            return self.p.child_control.start('command' if cli else 'queue')
        if rotation is None:
            from game_start import before_queue
            if before_queue(self,cli,spend):return True
        self.cli=cli
        single=cli.task if cli is not None and cli.task!='queue' else None
        no_shop=getattr(cli,'no_shop',False)
        if rotation is not None:
            if not self.server.rotation_allowed:return False
            if cli or not self.store(lambda:self.j.begin_rotation(rotation)):return False
        elif resume:
            if no_shop and not self.j.no_shop:
                self.j.no_shop=True
                if not self.store(self.j.save):return False
            self.p.note('管家 · 继续上次未完成的'+TASKS[single]+'，保留已核对进度，本次不消费')
        elif not self.store(lambda:self.j.begin(single,managed_free=bool(single and cli.exit and cli.budget==0),
                                                no_shop=no_shop)):
            return False
        self.spending=spend if rotation else self.j.paid and cli is None
        self.coffee_run=self.coffee_exit=None
        self.run_identity=None
        self.recovering=resume and bool(self.j.active)
        self.resume_transfer=False
        self.running=True
        self.pause_after=False
        self.budgets={}
        if not self.configure_run():return False
        self.show_plan()
        if self.recovering and not self.hotel_target():self.launch(resume=True)
        else:self.prepare_next(first=True)
        return True

    def configure_run(self):
        if self.j.rotation:
            if not self.server.rotation_allowed:
                self.interrupt('当前区服配置不允许自动轮换账号')
                return False
            try:self.rotation_ui.apply()
            except (TypeError,KeyError,ValueError,OSError) as exc:
                self.interrupt('轮换方案无法应用 · '+str(exc))
                return False
        self.budgets={k:self.caps(k,self.spending,self.cli) for k in self.j.pending}
        self.original_budgets=self.budgets.copy()
        return True

    def prepare_next(self,first=False):
        self.first=first
        if not self.j.active:
            key=self.j.pending[0]
            wait=self.j.cycles.wait(key)
            if wait:
                self.coffee_exit=None
                self.cooling=True
                self.p.refresh_power()
                self.show_plan(f'间隔或冷却中 · {TASKS[key]} 还需等待 {wait} 秒')
                return
        self.cooling=False
        if self.j.rotation:self.request_world(initial=False)
        elif first and not self.hotel_target():self.launch()
        else:self.request_world(initial=first)

    def collect(self,status):
        if self.attempt is None:return
        key,start,before=self.attempt
        self.attempt=None
        with self.j.accounts.lock:
            spent=self.j.accounts.rows[key]['spent']
            delta={r:n-before.get(r,0) for r,n in spent.items()}
            self.j.cycles.record(key,status,time.monotonic()-start,delta)

    def limit(self,task,configured):
        if not self.running:return configured
        if task in self.j.extra:return 0
        if self.cli:return self.cli.budget
        if not self.spending:return 0
        if task!=self.j.active:return configured
        cap=self.budgets.get(task,{}).get('energy' if task in ('daily','hotel') else 'leisure',0)
        if configured==BY_BALANCE:return cap
        if cap==BY_BALANCE:return configured
        return min(cap,configured)

    def unresolved(self,task):
        if self.handoff:return True
        if self.running:return False
        if (self.j.active!=task and task not in self.j.pending
                and not self.j.accounts.pending and not self.j.blocked):return False
        if self.j.blocked:
            reason='计划记录异常，请检查 runtime/automation/queue.json'
        elif self.j.accounts.pending:
            reason='有消费待核对，请到「计划任务 → 资源与账单」核实扣除情况'
        else:
            reason='上次队列中的'+TASKS[task]+'未完成，请到「计划任务 → 运行与恢复」继续队列或核对后跳过当前项'
        self.show_plan(reason)
        if task=='daily':
            self.p.entry_note('未启动 · '+reason)
        elif task=='vine':
            text='红藤秘弈未启动 · '+reason
            self.p.set_vine_status(text)
            self.p.set_status(text)
            self.p.note(text)
        elif task=='coffee':
            text='咖啡工坊未启动 · '+reason
            self.p.set_status(text)
            self.p.note(text)
            if hasattr(self.p,'fee_hint'):self.p.fee_hint.setText(i18n.translate_event(text))
        elif task=='hotel':
            text='希尔伯特旅馆未启动 · '+reason
            self.p.set_hotel_status(text)
            self.p.set_status(text)
            self.p.note(text)
        else:
            self.p.switchTo(self.p.pages['schedule'])
        return True

    def shop_hint(self):
        j=self.j
        if j.blocked or not j.pending or not j.no_shop:return ''
        if 'vine' not in j.pending and not (j.cycles.index<j.cycles.count and 'vine' in j.run_order):return ''
        if self.running:return '本次红藤将跳过桌边购买和刷新。'
        return '恢复红藤时将跳过桌边购买和刷新。旧队列未记录购买设置时也会跳过。'

    def recovery_hint(self):
        """Explain only what the journal proves, independent of a manager exit code."""
        j=self.j
        if j.blocked:return '队列记录异常，请在计划任务中检查并修复'
        if j.accounts.pending:return '有消费待核对，请到「计划任务 → 资源与账单」核实扣除情况'
        if not (j.pending or j.active):return ''
        if j.accounts.vine_loss_pending:return VINE_LOSS_REVIEW
        if j.resumable_managed_task:
            return '管家单项未完成。用零预算（--budget 0）再次启动同一项可保留进度，无需清空队列。'
        if j.has_spending:
            return '未完成的队列有消费记录或预算授权。请先核对「计划任务 → 资源与账单」，再到「运行与恢复」不消费续跑。'
        if not j.active:
            return '队列仍有待执行项。请到「计划任务 → 运行与恢复」继续队列。确认放弃整轮时才选「清空待执行项」。'
        return '未完成的队列需手动处理。请到「计划任务 → 运行与恢复」继续队列或核对后跳过当前项。'

    def validate_daily_command(self,args):
        """Reject impossible plans before begin() leaves an authorized dispatch."""
        from daily_vision import Plan, DEFAULT_GROUP, DEFAULT_NAME
        p,goals=self.p,self.run_goals
        fixed=p.daily_group.currentData(),p.daily_name.currentData()
        mixed=goals.enabled and p.daily_spend.isChecked()
        plan=Plan(launch=p.daily_launch.isChecked(),estate=args.dispatch or p.daily_estate.isChecked(),
                  rewards=p.daily_rewards.isChecked(),budget=args.budget,
                  group=DEFAULT_GROUP if mixed else fixed[0],name=DEFAULT_NAME if mixed else fixed[1],
                  tier=p.daily_tier.currentIndex())
        if plan.launch or plan.estate or plan.rewards or not (goals.enabled or goals.needs_recheck):return
        # Training is the only requested activity. Check for an empty batch
        # without creating a reservation or changing the live goal model.
        preview=TrainingGoals(None,None,server=goals.server)
        preview.enabled,preview.needs_recheck=goals.enabled,goals.needs_recheck
        preview.role,preview.quota_week=goals.role,goals.quota_week
        preview.goals=[copy(goal) for goal in goals.goals]
        preview.apply(plan,fallback=fixed)

    def command_problem(self,args):
        if self.p.config_warning:return self.p.config_warning
        if self.j.blocked or self.j.accounts.pending:return self.recovery_hint()
        if self.running or self.busy():return '已有任务正在执行'
        args=self.resolve_command(args)
        if (self.j.pending or self.j.active) and not self.j.can_resume_managed(args):
            note='「不启用」只关闭定时启动，未完成的队列仍会保留。' if self.j.mode=='不启用' else ''
            return '上次队列 · '+'、'.join(TASKS[k] for k in self.j.pending)+' · '+note+self.recovery_hint()
        order=self.j.order if args.task=='queue' else [args.task]
        if not order:return '请先在计划任务中选择任务'
        if 'daily' in order:
            try:self.validate_daily_command(args)
            except ValueError as exc:return str(exc)
        if args.exit and 'hotel' in order:
            required={'hotel_start':'跑向沙漏并开战','hotel_route':'选卡和过门',
                      'auto_combat':'自动战斗','hotel_return':'通关后返回大世界'}
            missing=[title for key,title in required.items() if not self.p.buttons[key].isChecked()]
            if missing:return '旅馆无人值守需要先开启'+ '、'.join(missing)
            if order.index('hotel') and not self.p.hotel_choices['hotel_level'].currentData():
                return '连续执行需要在旅馆设置里指定关卡'
        if args.exit and 'vine' in order[1:] and not self.p.vine_enter.isChecked():
            return '连续执行需要开启红藤「自动进入牌桌」'
        return ''

    def command(self,args):
        args=self.resolve_command(args)
        self.command_result=self.command_problem(args) or None
        if self.command_result:
            self.p.note(self.command_result)
        elif not self.start(cli=args):
            self.command_result=self.command_result or '任务未启动，请检查队列保存状态'
            self.p.note(self.command_result)

    def review_required(self):
        if not self.j.accounts.pending:return False
        self.show_plan('有待核对消费。请先检查游戏余额，在「资源与账单」确认结果。')
        return True

    def resume(self):
        if self.running or self.busy() or not self.j.pending or self.j.blocked or self.review_required():return
        if self.j.accounts.vine_loss_pending:
            self.show_plan(VINE_LOSS_REVIEW)
            return
        if getattr(self.p,'child_mode',False):return self.p.child_control.start('resume')
        if self.j.managed_free:
            self.j.managed_free=''
            if not self.store(self.j.save):return
        self.spending=False
        self.pause_after=False
        self.cli=None
        self.running=True
        self.budgets={}
        self.original_budgets={}
        self.recovering=bool(self.j.active)
        self.resume_transfer=self.j.exit_from in TASKS
        self.coffee_run=self.coffee_exit=None
        self.run_identity=None
        if self.j.rotation:
            if not self.configure_run():return
            if self.j.active:self.request_world()
            else:self.prepare_next()
        elif not self.j.active:self.prepare_next(first=not self.j.exit_from)
        elif self.hotel_target() and not self.j.exit_from:self.request_world(initial=True)
        elif self.j.active:self.launch(resume=True)
        else:self.request_world()

    def skip(self):
        if self.running or self.busy() or self.j.blocked or not self.j.active or self.review_required():return
        self.j.cycles.record(self.j.active,'跳过',0,{})
        if self.store(lambda:self.j.advance(skipped=True)):self.show_plan('已跳过，请确认游戏画面再继续')

    def clear(self):
        if self.running or self.busy() or self.j.blocked or self.review_required():return
        self.j.end_rotation()
        self.j.pending=[]
        self.j.managed_free=''
        self.j.no_shop=False
        self.j.extra=[]
        self.j.active=self.j.exit_from=''
        self.j.accounts.current=None
        if self.store(self.j.save):
            self.rotation_ui.set_state_text('已清空待执行项')
            self.show_plan('已清空待执行项')

    def pause(self):
        if self.running:
            self.pause_after=True
            if self.awaiting or not self.j.active:self.interrupt()
            else:self.show_plan('本项结束后暂停')

    def interrupt(self,reason='队列已暂停'):
        self.command_result=self.stop_reason or reason
        self.vine_loss_exit=False
        self.coffee_run=self.coffee_exit=None
        self.stop_reason=''
        if self.handoff:self.handoff.stop.set()
        self.cooling=False
        if self.attempt is not None:
            self.collect('暂停')
            self.store(self.j.save)
        self.running=False
        self.awaiting=0
        with self.j.accounts.lock:self.j.accounts.current=None
        self.ledger=None
        self.p.refresh_power()
        self.show_plan(reason)

    def hotel_target(self):
        if self.j.pending and self.j.pending[0]=='hotel':
            return self.p.hotel_choices['hotel_level'].currentData()
        return ''

    def request_world(self,initial=False):
        self.initial=initial
        self.awaiting=time.monotonic()+(180 if self.account_mode else 90)
        self.p.refresh_power()
        self.show_plan('正在核对任务交接页面')

    def world(self,ok):
        if ok and self.running and self.awaiting>time.monotonic() and not self.busy():
            self.awaiting=0
            self.launch(resume=self.recovering)

    def round_settings(self,key,caps):
        p=self.p
        if key=='coffee':
            mode=(self.cli and self.cli.coffee_mode) or p.cafe_mode.currentData()
            if self.cli:return dict(mode=mode,rounds=self.cli.coffee_rounds or 1)
            if caps.get('leisure',0) or (self.spending and p.cafe_claim.isChecked() and key not in self.j.extra):
                return dict(mode=mode,rounds=None,reserve=p.cafe_reserve.value())
            return dict(mode=mode,rounds=1)
        if key=='vine':
            # Paid runs use the live balance or a CLI budget, not the unpaid round selector.
            return dict(mode=p.vine_mode.currentData(),
                        rounds=None if caps.get('leisure') else (p.vine_rounds.value() or 1))
        return {}

    def coffee_context(self):
        """Bind an unpaid result to this live client and rotation entry only."""
        if not self.running or self.j.skip_coffee is not True or not self.j.pending:return
        if self.account_mode:
            identity=self.rotation_ui.identity
            uid=self.j.rotation['entries'][0]['uid']
        else:
            identity=self.run_identity
            uid=''
        if identity:return self.j,identity,uid,self.j.pending[0]

    def launch(self,resume=False):
        self.vine_loss_exit=False
        self.coffee_run=self.coffee_exit=None
        if self.account_mode:
            identity=self.rotation_ui.identity
            if not identity or locate()!=identity[0] or game_identity(identity[0])!=identity:
                self.interrupt('未确认轮换游戏窗口，已暂停')
                return
        else:
            h=locate()
            if (h or self.run_identity) and not self.same_client(h):
                self.interrupt('任务启动前游戏窗口已变化，已暂停')
                return
        if self.busy() or (not resume and not self.store(self.j.dispatch)):
            self.interrupt()
            return
        self.resume_transfer=False
        key=self.j.active
        caps=self.budgets.get(key,self.caps(key,False))
        if not self.store(lambda:self.j.accounts.open(key,caps,self.round_settings(key,caps))):return
        self.ledger=self.j.accounts.current
        if key=='coffee':self.coffee_run=self.coffee_context()
        self.attempt=(key,time.monotonic(),self.ledger.row['spent'].copy())
        self.recent.clear()
        self.stopping=False
        self.last_signal=time.monotonic()
        self.missing_since=None
        self.window_seen=False
        self.stop_reason=''
        self.show_plan(('不消费续跑 · ' if resume else '开始 · ')+TASKS[key])
        self.launching=True
        try:
            p=self.p
            {'daily':p.start_daily,'coffee':p.toggle_coffee,'vine':p.start_vine,'hotel':p.toggle_hotel}[key]()
        except ValueError as exc:self.p.note(str(exc))
        finally:self.launching=False
        if self.running and not self.busy():self.interrupt()

    def finish(self,key,text,stopped=False):
        if not self.running or self.j.active!=key:return
        self.recovering=False
        # Only an unpaid, observed loss with a real successor is eligible.
        # Do not classify standalone defeat, an abort or an old receipt as success.
        j=self.j
        loss_exit=bool(key=='vine' and j.skip_vine_loss is True and not self.pause_after
                       and self.ledger and self.ledger.can_exit_vine_loss(text)
                       and (len(j.pending)>1 or j.cycles.index<j.cycles.count
                            or j.rotation and len(j.rotation['entries'])>1))
        if stopped or self.stopping or j.accounts.pending or not (loss_exit or success(key,text)):
            self.interrupt('已暂停 · '+text)
            if self.j.accounts.pending:self.review_required()
            return
        skip_coffee=bool(key=='coffee' and self.coffee_run and not self.pause_after
                         and self.coffee_run==self.coffee_context()
                         and self.ledger and self.ledger is j.accounts.current
                         and self.ledger.can_skip_coffee(text))
        self.coffee_run=None
        self.collect('跳过' if loss_exit else '完成')
        self.ledger=None
        cycle=self.j.cycles.index
        if not self.store(self.j.advance):return
        self.vine_loss_exit=loss_exit
        # advance() may have moved to the next account. Only the immediate
        # handoff to this specific successor may finish the previous result.
        self.coffee_exit=self.coffee_context() if skip_coffee and j.pending else None
        if self.account_mode and self.j.rotation['first']:
            if not self.configure_run():return
        elif self.j.cycles.index!=cycle:
            for k,cap in self.original_budgets.items():
                self.budgets[k]=self.j.cycles.remaining(k,cap)
        if not self.j.pending:
            self.command_result=''
            self.running=False
            self.p.refresh_power()
            self.show_plan('队列已完成')
            self.p.note('队列已完成')
        elif self.pause_after:self.interrupt()
        else:self.prepare_next()

    def same_client(self,h):
        # A relaunched client may reuse the same HWND. A fresh process needs
        # an explicit resume, including when it appears between two tasks.
        identity=game_identity(h) if h else None
        if not identity:return False
        if self.run_identity is None:self.run_identity=identity
        return self.run_identity==identity

    def transfer(self,h):
        # A running handoff has already consumed its one-shot authorization.
        # A read-only retry must never require a prior coffee run.
        if not self.handoff and getattr(self,'coffee_exit',None) and (not h or QApplication.activeModalWidget()):
            self.coffee_exit=None
        if self.running and self.awaiting and h and not self.account_mode and not self.same_client(h):
            self.interrupt('交接时游戏进程已变化，请核对后继续')
            return
        job=self.handoff
        now=time.monotonic()
        if (job and self.running and self.awaiting and now>=self.awaiting
                and not self.account_mode and not job.account and not self.stopping and not self.pause_after
                and not self.recovering and not self.j.active and not self.j.blocked and not self.j.accounts.pending
                and h and h==job.h and self.run_identity and job.identity==self.run_identity
                and not job.error and not job.stop.is_set() and job.recheck_until>now and not read_only(h)):
            # Retain this exact exit transaction and its sent-button history.
            # Also covers a verified result arriving just before this UI tick.
            self.awaiting=job.recheck_until
        if job and not job.thread.is_alive():
            self.handoff=None
            if not self.running or not self.awaiting:return
            if not job.verified or job.error or job.h!=h or job.stop.is_set():
                self.interrupt(job.error or '交接时游戏窗口已变化，已暂停')
            elif time.monotonic()<self.awaiting:
                self.world(True)
                return
        if not self.running or not self.awaiting:return
        if time.monotonic()>=self.awaiting:
            self.interrupt('交接超时，请核对游戏画面后继续')
        elif self.handoff:
            if h!=job.h:self.interrupt('交接时游戏窗口已变化，已暂停')
            else:self.show_plan(job.message)
        elif h and not self.busy() and not QApplication.activeModalWidget():
            p=self.p
            key=self.j.pending[0]
            # Validate the destination before leaving a reward page.
            if key=='hotel' and self.j.exit_from:
                if not self.hotel_target():
                    self.interrupt('连续执行需要在旅馆设置里指定关卡，设置后请继续队列')
                    return
                if not all(p.buttons[k].isChecked() for k in ('hotel_start','hotel_route','hotel_return')):
                    self.interrupt('请先开启旅馆自动开战、自动过门和通关返回，再继续队列')
                    return
            if key=='vine' and not p.vine_enter.isChecked():
                self.interrupt('请先开启红藤「自动进入牌桌」，再继续队列')
                return
            skip_coffee=bool(getattr(self,'coffee_exit',None) and self.j.exit_from=='coffee' and not self.resume_transfer
                             and not self.stopping and not self.pause_after and not self.j.accounts.pending
                             and not self.j.blocked and self.coffee_exit==self.coffee_context())
            self.coffee_exit=None
            self.handoff=Handoff(h,self.j.exit_from,skip_coffee,self.hotel_target(),
                                 self.initial,p.buttons['background'].isChecked(),p.cursor_sync,mouse_guard=p.mouse_guard)
            self.handoff.resume_transfer=self.resume_transfer
            self.handoff.skip_vine_loss=self.vine_loss_exit and self.j.skip_vine_loss
            self.handoff.verify_combat=bool(key=='hotel' and self.hotel_target()
                and p.buttons['auto_combat'].isChecked())
            self.handoff.identity=self.run_identity
            if self.account_mode:
                identity=game_identity(h)
                if not identity or not self.rotation_ui.bind(identity):
                    self.handoff=None
                    self.interrupt('轮换窗口已变化，请核对后继续')
                    return
                r=self.j.rotation
                item=r['entries'][0]
                self.handoff.identity=identity
                self.handoff.account=dict(phone=item['phone'],uid=item['uid'],allow_switch=r['first'],
                                          monthly=p.monthly_prompt.isChecked(),resume=self.recovering,profile=self.server)
            self.handoff.thread.start()

    def watchdog(self,h):
        if not self.running or not self.j.active or self.stopping or self.awaiting:return
        now=time.monotonic()
        # Daily owns its launcher and can legitimately have no window at first.
        changed=h and not self.account_mode and not self.same_client(h)
        if h:self.window_seen=True
        if h or (self.j.active=='daily' and not self.window_seen):self.missing_since=None
        elif self.missing_since is None:self.missing_since=now
        lost=self.missing_since is not None and now-self.missing_since>=30
        if not changed and not lost and now-self.last_signal<300:return
        self.stopping=True
        # Revoke the worker's ability to reserve while it winds down.
        # An unresolved reservation remains in the journal for review.
        with self.j.accounts.lock:self.j.accounts.current=None
        reason='游戏进程已变化' if changed else '游戏窗口已断开' if lost else '五分钟未识别到新进度'
        self.stop_reason=reason
        self.p.note('队列暂停 · '+reason+'，保留进度，请核对画面后继续')
        self.p.power()

    def tick(self,h):
        self.audio.tick(h)
        idle=not self.busy() and not self.running
        for key in ('training','bindings','profiles','axes','patrol'):
            self.p.pages[key].setEnabled(idle or (key=='patrol' and self.patrol.active))
        if not (getattr(self,'ready',False) or getattr(self.p,'executor',False)):return
        now=datetime.now()
        if not getattr(self.p,'executor',False) and not self.j.blocked and not self.p.config_warning and not getattr(self.p,'pending_command',False) and not getattr(self.p,'managed_task',False):
            try:scheduled=self.j.scheduled(now)
            except OSError:
                self.j.blocked=True
                self.show_plan()
                return
            if scheduled:
                if not idle or self.j.pending or self.p.updates.busy() or QApplication.activeModalWidget():
                    self.p.note('计划任务 · 当前忙碌，本次跳过')
                elif self.j.timed_rotation:
                    self.rotation_ui.scheduled_start()
                else:
                    try:self.plans.restore_temporary(self.j.timed_options)
                    except (ValueError,TypeError):
                        self.show_plan('定时方案设置不匹配，请核对后重新保存')
                        return
                    self.start()
        if self.running and self.cooling:
            if not self.busy() and not QApplication.activeModalWidget():self.prepare_next(self.first)
        self.refresh_accounts()
        self.transfer(h)
        self.watchdog(h)

    def close(self):
        self.running=False
        if self.handoff:
            self.handoff.stop.set()
            self.handoff.thread.join(2)
        self.patrol.stop()
        self.rotation_ui.release()
        self.audio.close()
