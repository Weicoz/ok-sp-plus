"""Session-local rotation with explicit manual or scheduled authorization."""
import json
import re

from PySide6.QtWidgets import QDialog, QLineEdit, QMessageBox, QVBoxLayout
from qfluentwidgets import ComboBox
from shiboken6 import isValid as _qt_is_valid

import i18n
from config_store import atomic_write_text
from panel_kit import Button, caption, label, layout, surface, toggle
from plan_tools import decode
from task_plan import TASKS, validate_accounts
import screen


class AccountQueue:
    def __init__(self,q,row):
        self.q=q
        self.path=q.j.path.parent/'accounts.json'
        self.entries=[]
        self.original=None
        self.goals=None
        self.identity=None
        self.old_binding=None
        panel=surface()
        q.sessions.page.widget().layout().insertWidget(2,panel)
        box=layout(panel,margins=(16,16,16,16),gap=12)
        box.addWidget(label('多账号轮换',17,True))
        if not q.server.rotation_allowed:
            box.addWidget(caption('当前为国际服或已绑定 UID，请手动登录并选服。多个账号可分别使用子会话。'))
            outer=box
            editor=surface()
            editor.hide()
            outer.addWidget(editor)
            box=layout(editor)
        box.addWidget(caption('同一游戏窗口按顺序运行。先在「计划任务」保存方案，再按游戏登录列表填写手机号前 3 位和后 4 位。UID 见游戏左下角。仅在本机保存。'))
        self.phone=QLineEdit()
        i18n.bind_attr(self.phone,'setPlaceholderText','138****1234 或 1381234')
        self.phone.setMaxLength(11)
        self.uid=QLineEdit()
        i18n.bind_attr(self.uid,'setPlaceholderText','10 位 UID')
        self.uid.setMaxLength(10)
        self.names=ComboBox()
        self.names.setMinimumWidth(145)
        row(box,self.phone,self.uid,self.names,Button('secondary','刷新方案',None,self.reload))
        self.list=ComboBox()
        self.list.setMinimumWidth(310)
        box.addWidget(self.list)
        self.list.currentIndexChanged.connect(self.fill)
        for widget in (self.phone,self.uid):widget.setMinimumWidth(145)
        def edit(text,action):return Button('secondary',text,None,lambda:self.edit(action))
        row(box,edit('添加','add'),edit('更新所选','update'),edit('上移',-1),edit('下移',1),edit('移除','remove'))
        self.cost=toggle(False,'本次允许按各方案消费')
        row(box,self.cost,label('本次允许按各方案消费'),Button('go','开始轮换',None,self.start),
            Button('secondary','查看队列与恢复',None,lambda:q.p.switchTo(q.p.pages['schedule'])))
        row(box,Button('secondary','所选账号的培养目标',None,self.edit_goals))
        box.addWidget(caption('每个 UID 独立保存目标和库存，未启用培养时按方案指定副本。可在「计划任务」定时轮换。从大世界或登录页开始，退出时保留登录记录。F8 暂停，继续时不消费。'))
        self.state=label('',14,wrap=True,tr=False)
        self._state_raw=''
        box.addWidget(self.state)
        self._i18n_cb=self._retranslate
        i18n.on_change(self._i18n_cb)
        self.reload()
        try:
            data=decode(self.path)
            if data!=[]:validate_accounts(data)
            self.entries=data
            self.rebuild(0)
        except FileNotFoundError:pass
        except (OSError,TypeError,ValueError,RecursionError):
            self.set_state_text('账号配置异常，请核对 runtime/automation/accounts.json')
            panel.setEnabled(False)
        if q.j.rotation and not q.j.blocked:self.set_state_text('上次轮换未结束，请在「计划任务」核对后继续')

    def set_state_text(self,text,*,raw=True):
        self._state_raw=text if raw else self._state_raw
        self.state.setText(i18n.translate_event(text) if raw else text)

    def _retranslate(self):
        if not _qt_is_valid(self.state):return
        if self._state_raw:
            self.state.setText(i18n.translate_event(self._state_raw))

    def reload(self):
        name=self.names.currentData()
        self.q.plans.reload(self.q.plans.list.currentData() or '')
        self.names.clear()
        for i in range(self.q.plans.list.count()):
            value=self.q.plans.list.itemData(i)
            self.names.addItem(value,userData=value)
        self.names.setCurrentIndex(max(0,self.names.findData(name)))

    def fill(self,i):
        if 0<=i<len(self.entries):
            item=self.entries[i]
            self.phone.setText(item['phone'])
            self.uid.setText(item['uid'])
            index=self.names.findData(item['name'])
            self.names.setCurrentIndex(index)
            if index<0:self.set_state_text('原方案已移除，请另选方案并更新所选账号')

    def rebuild(self,i):
        self.list.clear()
        for n,item in enumerate(self.entries,1):
            self.list.addItem(f"{n}.  {item['phone']}   ·   UID …{item['uid'][-4:]}   ·   {item['name']}")
        if self.entries:
            self.list.setCurrentIndex(i)
            self.fill(i)
        else:
            self.phone.clear()
            self.uid.clear()

    def edit(self,action):
        try:
            self.q.plans.available()
            items=list(self.entries)
            i=self.list.currentIndex()
            if action!='add' and not 0<=i<len(items):return
            if action in ('add','update'):
                phone=self.phone.text().strip()
                if re.fullmatch('[0-9]{7}',phone):phone=phone[:3]+'****'+phone[3:]
                item=dict(phone=phone,uid=self.uid.text().strip(),name=self.names.currentData())
                if action=='add':
                    i=len(items)
                    items.append(item)
                else:items[i]=item
            elif action=='remove':
                items.pop(i)
                i=min(i,len(items)-1)
            elif 0<=i+action<len(items):
                items[i],items[i+action]=items[i+action],items[i]
                i+=action
            else:return
            if items:validate_accounts(items)
            self.path.parent.mkdir(exist_ok=True,parents=True)
            atomic_write_text(self.path,json.dumps(items,ensure_ascii=False,indent=2))
            self.entries=items
            self.rebuild(i)
            self.set_state_text(f'已保存 {len(items)} 个账号 · 移除只影响本机轮换列表')
        except (ValueError,OSError) as exc:self.set_state_text(str(exc))

    def account_goals(self,uid):
        from training_goals import TrainingGoals
        if not re.fullmatch('[0-9]{10}',uid):raise ValueError('UID 格式无效')
        goals=TrainingGoals(None,self.path.parent/'accounts'/uid,server=self.q.server)
        goals.account_uid=uid
        return goals

    def edit_goals(self):
        try:
            self.q.plans.available()
            i=self.list.currentIndex()
            if not 0<=i<len(self.entries):raise ValueError('请先添加并选中账号')
            uid=self.entries[i]['uid']
            goals=self.account_goals(uid)
            dialog=QDialog(self.q.p)
            dialog.setWindowTitle(i18n.t('轮换账号 · UID …{tail} · 独立培养目标与库存',tail=uid[-4:]))
            dialog.resize(980,680)
            QVBoxLayout(dialog).addWidget(goals.page)
            dialog.exec()
            dialog.deleteLater()
        except (OSError,ValueError) as exc:self.set_state_text(str(exc))

    def snapshot(self):
        validate_accounts(self.entries)
        entries=[]
        preview=[]
        for item in self.entries:
            plan=self.q.plans.check(decode(self.q.plans.path(item['name'])))
            plan['route']=None
            entries.append(dict(item,plan=plan))
            options=plan['widgets']
            if 'hotel' in plan['order'] and not all(options[k] for k in
                    ('hotel_level','hotel_start','hotel_route','hotel_return')):
                raise ValueError('旅馆轮换需要指定关卡、自动开战、过门和通关返回')
            if 'vine' in plan['order'] and not options['vine_enter']:
                raise ValueError('红藤轮换需要开启自动进入牌桌')
            title=' → '.join(i18n.t(TASKS[k]) for k in plan['order'])
            preview.append(f"…{item['uid'][-4:]}  ·  {item['name']}  ·  {title} × {plan['cycles']['repeat']}")
        return entries,preview

    def schedule_snapshot(self,mode,anchor,paid,skip_coffee,skip_vine_loss=False):
        self.q.plans.available()
        entries,preview=self.snapshot()
        warning=i18n.t('各账号按各自的方案预算消费。' if paid else '不消费体力、空闲行程或补活跃物品。')
        if skip_coffee:warning+=i18n.t('会跳过未领取的咖啡奖励。')
        if skip_vine_loss:warning+=i18n.t('交接时将放弃红藤失败奖励。')
        prompt=(f'{mode} · {anchor:%Y-%m-%d %H:%M}\n'+'\n'.join(preview)+'\n\n'+warning+
                '\n'+i18n.t('届时将退出当前账号并保留登录记录。需要游戏已启动。确认保存？'))
        if QMessageBox.question(self.q.p,i18n.t('定时轮换账号'),prompt,QMessageBox.Yes|QMessageBox.No,
                                QMessageBox.No)==QMessageBox.Yes:return entries

    def scheduled_start(self):
        q=self.q
        try:
            q.plans.available()
            entries,_=self.snapshot()
            if entries!=q.j.timed_rotation:
                raise ValueError('账号顺序或任务方案已变更，请重新保存计划')
            identity=screen.game_identity(screen.locate())
            if not identity or not self.bind(identity):raise ValueError('请先启动并绑定游戏窗口')
            try:return q.start(rotation=entries,spend=q.j.paid)
            finally:
                if not q.running:self.release()
        except (ValueError,OSError,KeyError,TypeError,RecursionError) as exc:
            msg='定时轮换已跳过 · '+str(exc)
            q.p.note(msg)
            q.show_plan(msg)
            self.set_state_text(msg)
            return False

    def start(self):
        q=self.q
        try:
            q.plans.available()
            entries,preview=self.snapshot()
            spend=self.cost.isChecked()
            warning=i18n.t('各账号分别按方案清体力、领奖和补活跃。' if spend else '本次不消费体力、空闲行程或补活跃物品。')
            if q.j.skip_coffee:warning+=i18n.t('交接时将跳过未领的咖啡奖励。')
            if q.j.skip_vine_loss:warning+=i18n.t('交接时将放弃红藤失败奖励。')
            identity=screen.game_identity(screen.locate())
            if not identity:raise ValueError('请先启动游戏并确认目标窗口')
            if QMessageBox.question(q.p,i18n.t('开始多账号轮换'),'\n'.join(preview)+'\n\n'+warning+
                    '\n'+i18n.t('将退出当前账号并保留登录记录，最后停在最后一个账号。继续？'),
                    QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            q.plans.available()
            if screen.game_identity(screen.locate())!=identity or not self.bind(identity):
                raise ValueError('确认期间游戏窗口已变化，请核对后重新开始')
            self.cost.setChecked(False)
            try:
                q.start(rotation=entries,spend=spend)
            finally:
                if not q.running:self.release()
        except (ValueError,OSError,KeyError,TypeError,RecursionError) as exc:
            self.set_state_text('未开始 · '+str(exc))

    def apply(self):
        q=self.q
        item=q.j.rotation['entries'][0]
        data=q.plans.check(item['plan'])
        if self.original is None:
            self.original=q.plans.snapshot(include_route=False)
            q.p.pages['tasks'].setEnabled(False)
        self.goals=self.account_goals(item['uid'])
        q.plans.apply_task_settings(data)
        q.profiles.set_run_rules(data['rules'])
        from simple_combat import forget_verified
        forget_verified()
        q.p.note('多账号轮换 · '+self.head())

    def head(self):
        r=self.q.j.rotation
        item=r['entries'][0]
        return f"账号 {r['total']-len(r['entries'])+1}/{r['total']} · UID …{item['uid'][-4:]} · {item['name']}"

    def bind(self,identity):
        if self.identity is not None:return self.identity==identity
        self.old_binding=screen.binding()
        if self.old_binding and self.old_binding!=identity:return False
        self.identity=identity
        screen.bind_game(identity)
        return True

    def release(self):
        if self.identity is not None:
            screen.bind_game(self.old_binding)
            self.identity=None

    def restore(self):
        if self.original is None:return
        self.release()
        self.goals=None
        self.q.profiles.set_run_rules(None)
        self.q.plans.apply_task_settings(self.original)
        self.q.p.pages['tasks'].setEnabled(True)
        self.original=None
