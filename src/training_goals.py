"""Training goals with offline item associations and user-reviewed stock."""
from dataclasses import dataclass, replace
from datetime import date
from server_profile import DEFAULT as DEFAULT_SERVER
from pathlib import Path
import json

from PySide6.QtCore import QObject, Qt, Slot
from PySide6.QtWidgets import QWidget
from qfluentwidgets import ComboBox, SpinBox
from shiboken6 import isValid as _qt_is_valid

import i18n
from config_store import atomic_write_text
from training_batch import TrainingBatch, TrainingProgress, WEEKLY
from silver_match import BY_ITEM, ITEMS, ROLES, TARGETS
from daily_vision import GROUPS, ALL_NAMES, target_label, training_unit
from panel_kit import Button, caption, label, layout, rule, scroll, surface, toggle


FILE='training_goals.json'
# Weekly attempts are shared between both bosses.
WEEKLY_LIMIT=3
MIN_UNIT=min(training_unit(group) for group in GROUPS)
MANUAL_HINT=('在背包的「养成材料」页扫描目标，核对结果后填入。未识别的材料请手动核对。'
             '两个周本共享 3 次领奖。跨周后自动核对难度页次数，未核实不领取。'
             '材料足够或次数用尽即停止，不补充体力。')
OPTIONS=tuple((f'{group} · {target_label(name)}',group,name)
              for group,names in GROUPS.items() for name in names)


@dataclass
class TrainingGoal:
    group: str
    name: str
    target: int=0
    actual: int=0
    drop: int=1
    remaining: int=0
    enabled: bool=True
    item: str=''

    def __post_init__(self):
        if self.group not in GROUPS or self.name not in GROUPS[self.group]:
            raise ValueError('请选择有效的历练分类和副本')
        if self.item!='' and (not isinstance(self.item,str) or BY_ITEM.get(self.item)!=self.name):
            raise ValueError('图鉴材料与副本不匹配')
        for title,value in (('目标库存',self.target),('实际库存',self.actual),
                            ('单份掉落保底',self.drop),('每周剩余次数',self.remaining)):
            if type(value) is not int or value<0:
                raise ValueError(f'{title}需为非负整数')
        if self.drop<1:
            raise ValueError('单份掉落保底需为正整数')
        if self.group==WEEKLY:self.remaining=min(self.remaining,WEEKLY_LIMIT)
        if type(self.enabled) is not bool:
            raise ValueError('启用状态需为布尔值')

    @property
    def gap(self):
        return max(0,self.target-self.actual)

    @property
    def unit(self):
        return training_unit(self.group)

    @property
    def runs_needed(self):
        return (self.gap+self.drop-1)//self.drop if self.gap else 0

    @property
    def label(self):
        return target_label(self.name)+(f' · {ITEMS[self.item]}' if self.item else '')


Goal=TrainingGoal


class TrainingGoals(QObject):
    """Build an ordered batch and reconcile its receipts on the UI thread."""
    def __init__(self,panel,folder:Path,*,server=None):
        super().__init__()
        self.panel=panel
        self.server=server or getattr(panel,"server_profile",DEFAULT_SERVER)
        self.folder=Path(folder) if folder is not None else None
        self.enabled=False
        self.goals=[]
        self.needs_recheck=False
        self.last_spent=0
        self._active=None
        self._page=None
        self._stock_raw='仅识别当前选中材料，不自动使用。'
        self._weekly_raw='请打开任一周本的难度页。读取后同步两个周本，不会进入战斗。'
        self._account_uid=self.server.uid
        self.load()

    @property
    def account_uid(self):
        return self._account_uid

    @account_uid.setter
    def account_uid(self,uid):
        self._account_uid=uid or ''
        self.candidate=None
        if self._page is not None:
            self.use_count.setEnabled(False)
            self._refresh()

    @property
    def path(self):
        return self.folder/FILE if self.folder is not None else None

    @property
    def page(self):
        if self._page is None:self._build()
        return self._page

    def load(self):
        self.auto_scan=False
        self.quota_week=self.server.week_start()
        self.drop_report=''
        self.role=''
        self.candidate=None
        self.batch=None
        self.breakdown=''
        self.enabled=False
        self.goals=[]
        self.needs_recheck=False
        self.last_spent=0
        self.pending=0
        self.review_name=''
        self._active=None
        self._budget=0
        path=self.path
        if path is None or not path.is_file():return
        try:
            data=json.loads(path.read_text(encoding='utf8'))
        except (OSError,ValueError,UnicodeError):
            return
        if not isinstance(data,dict):return
        self.auto_scan=data.get('auto_scan') is True
        if isinstance(data.get('drop_report'),str):self.drop_report=data['drop_report']
        try:self.quota_week=date.fromisoformat(data.get('quota_week','')).isoformat()
        except (TypeError,ValueError):pass
        if isinstance(data.get('role'),str) and data['role'] in ROLES:self.role=data['role']
        if type(data.get('enabled')) is bool:self.enabled=data['enabled']
        if type(data.get('needs_recheck')) is bool:self.needs_recheck=data['needs_recheck']
        spent=data.get('last_spent',0)
        if type(spent) is int and spent>=0:self.last_spent=spent
        pending=data.get('pending',0)
        if type(pending) is int and pending>0:
            self.pending=pending
            self.needs_recheck=True
        if data.get('review_name') in ALL_NAMES:self.review_name=data['review_name']
        if isinstance(data.get('breakdown'),str):self.breakdown=data['breakdown']
        rows=data.get('goals',[])
        if isinstance(rows,list):
            for row in rows:
                if not isinstance(row,dict):continue
                try:
                    goal=TrainingGoal(group=row.get('group'),name=row.get('name'),
                                      target=row.get('target',0),actual=row.get('actual',0),
                                      drop=row.get('drop',1),remaining=row.get('remaining',0),
                                      enabled=row.get('enabled',True),item=row.get('item',''))
                except (ValueError,TypeError):
                    continue
                self.goals.append(goal)
        # Older installations tracked each weekly boss independently. Never
        # restore attempts by choosing the more generous of two old values.
        self._sync_weekly(self._weekly_remaining())
        if self._page is not None:
            self._rebuild_goals()
            self._refresh()

    def save(self):
        path=self.path
        if path is None:return False
        # If the process exits between dispatch and settlement the next run
        # must wait for a manual check, even with no confirmed payment yet.
        data={'enabled':self.enabled,'role':self.role,'needs_recheck':self.needs_recheck or self._active is not None,
              'auto_scan':self.auto_scan,'quota_week':self.quota_week,'drop_report':self.drop_report,
              'last_spent':self.last_spent,'pending':self.pending,'review_name':self.review_name,'breakdown':self.breakdown,
              'goals':[{'group':g.group,'name':g.name,'target':g.target,'actual':g.actual,
                        'drop':g.drop,'remaining':g.remaining,'enabled':g.enabled,'item':g.item}
                       for g in self.goals]}
        try:
            self.folder.mkdir(parents=True,exist_ok=True)
            atomic_write_text(path,json.dumps(data,ensure_ascii=False,indent=2))
        except (OSError,TypeError,ValueError):
            return False
        return True

    def _weekly_remaining(self):
        return min((g.remaining for g in self.goals if g.group==WEEKLY),default=WEEKLY_LIMIT)

    def _sync_weekly(self,count):
        for goal in self.goals:
            if goal.group==WEEKLY:goal.remaining=count

    def add_goal(self,group,name=None,target=0,actual=0,drop=1,remaining=None,enabled=True,item=''):
        if name is None:
            if group not in ALL_NAMES:raise ValueError('请选择有效的历练副本')
            name=group
            group=next(g for g,names in GROUPS.items() if name in names)
        if remaining is None:remaining=self._weekly_remaining() if group==WEEKLY else 0
        goal=TrainingGoal(group,name,target,actual,drop,remaining,enabled,item)
        self.goals.append(goal)
        if group==WEEKLY:self._sync_weekly(self._weekly_remaining())
        self.save()
        if self._page is not None:
            self._rebuild_goals()
            self._refresh()
        return goal

    def update_goal(self,index,**changes):
        return self._edit(index,changes,rebuild=True)

    def _edit(self,index,changes,rebuild):
        if not 0<=index<len(self.goals):raise IndexError('培养目标不存在')
        old=self.goals[index]
        if changes.get('name',old.name)!=old.name:changes.setdefault('item','')
        if changes.get('item',old.item)!=old.item:
            # Never carry a count or a guaranteed yield to another material.
            for key,default in (('actual',0),('target',0),('drop',1)):
                changes.setdefault(key,default)
        if changes.get('group',old.group)!=old.group:
            changes.setdefault('remaining',self._weekly_remaining() if changes['group']==WEEKLY else 0)
        goal=replace(old,**changes)
        self.goals[index]=goal
        if goal.group==WEEKLY:
            self._sync_weekly(goal.remaining)
            if 'remaining' in changes:self.quota_week=self.server.week_start()
        self.save()
        if self._page is not None:
            if rebuild:self._rebuild_goals()
            self._refresh()
        return goal

    def remove_goal(self,index):
        if not 0<=index<len(self.goals):raise IndexError('培养目标不存在')
        del self.goals[index]
        if self._active is not None:
            if self._active==index:self._active=None
            elif self._active>index:self._active-=1
        self.save()
        if self._page is not None:
            self._rebuild_goals()
            self._refresh()

    def candidates(self):
        rows=[(i,g) for i,g in enumerate(self.goals) if g.enabled]
        if self.role:
            titles=ROLES[self.role]['targets']
            rows=[(i,g) for i,g in rows if g.name in titles]
            rows.sort(key=lambda pair:-pair[1].runs_needed)
        return rows

    def _batch(self,budget,priority=False):
        rows=self.candidates()
        bosses=sorted((i,g) for i,g in rows if g.group==WEEKLY)
        first=bosses[0][1].name if priority and bosses else ''
        if first:
            rows=sorted(bosses,key=lambda pair:not pair[1].gap)+[(i,g) for i,g in rows if g.group!=WEEKLY]
        refresh=self.quota_week!=self.server.week_start() and any(g.gap or first for _,g in bosses)
        if refresh:
            # Include exhausted bosses in navigation only. The saved zero
            # remains intact until a stable on-screen counter replaces it.
            rows=[(i,replace(g,remaining=WEEKLY_LIMIT) if g.group==WEEKLY else g) for i,g in rows]
        return replace(TrainingBatch.build(rows,budget,first),auto_scan=self.auto_scan,
                       account_uid=self.account_uid,refresh_weekly=refresh)

    def preview(self,budget,fallback=None):
        if self.needs_recheck:return '培养目标 · 上次消耗待核对，跳过历练'
        batch=self._batch(budget,bool(fallback))
        progress=TrainingProgress(batch)
        remaining=budget if fallback else batch.limit
        steps=[]
        name=batch.names[0] if batch.names else ''
        while name:
            amount=progress.allowance(name,remaining)
            if not amount:break
            runs=amount//batch.targets(name)[0].unit
            steps.append(f'{name} × {runs}')
            progress.record(name,runs,{},True)
            remaining-=amount
            target=progress.next_target(name,remaining)
            name=target[0].name if target else ''
        if fallback and self.candidates():
            group,name=fallback
            if remaining>=training_unit(group) and (group!=WEEKLY or self._weekly_remaining() and not steps):
                steps.append(f'剩余预算刷 {name}')
        return ('培养目标 · 预计 '+' → '.join(steps)+f' · 共用上限 {budget} 点'
                if steps else '培养目标 · 暂无可刷目标，跳过历练')

    def summary(self):
        if self.needs_recheck:
            status=[self.breakdown or self.review_name or '上次历练']
            if self.last_spent:status.append(f'已确认消耗 {self.last_spent} 点')
            if self.pending:status.append(f'{self.pending} 点待核对，这笔未扣次数')
            elif not self.last_spent:status.append('账单未核实')
            status.append('请再次核对游戏内库存和剩余次数，更新后点击「已核对库存」再规划')
            return ' · '.join(status)
        if not self.enabled:
            return '培养目标未启用 · 保持原每日任务设置'
        active=[g for _,g in self.candidates()]
        bosses=[g for _,g in sorted(self.candidates()) if g.group==WEEKLY]
        if self.quota_week!=self.server.week_start() and bosses:
            return '已跨周 · 下次历练先核对周本难度页，按游戏内实际剩余次数领取'
        if bosses and self._weekly_remaining():
            first=next((g for g in bosses if g.gap),bosses[0])
            return (f'下一目标 · {first.label} · 缺口 {first.gap} · 周本共享剩余 {self._weekly_remaining()} 次'
                    f' · 补齐后优先刷{bosses[0].name}，受每日预算限制')
        for goal in active:
            if goal.gap and goal.group!=WEEKLY:
                return (f'下一目标 · {goal.label} · 缺口 {goal.gap} · 每份保底 {goal.drop}'
                        f' · 预计 {goal.runs_needed} 份，受每日预算限制')
        if not active:
            return '未设置启用的培养目标 · 将跳过历练（不补充体力）'
        if any(g.gap for g in active):
            return '每周剩余次数已用尽 · 剩余预算按日常固定副本执行'
        return '所有培养目标材料已满足 · 剩余预算按日常固定副本执行'

    def apply(self,plan,*,fallback=None):
        self._active=None
        self.batch=None
        if not self.enabled and not self.needs_recheck:return replace(plan)
        batch=self._batch(plan.budget,bool(fallback))
        if fallback and not self.needs_recheck:
            group,name=fallback
            if name not in GROUPS.get(group,()):raise ValueError('请重新选择日常固定副本')
            unit=training_unit(group)
            if (not batch.needs and self.candidates() and plan.budget>=unit
                    and (group!=WEEKLY or self._weekly_remaining())):
                return replace(plan,group=group,name=name,budget=plan.budget//unit*unit,training=None)
            if batch.needs:
                batch=replace(batch,limit=plan.budget,fallback=(group,name,unit))
        if self.needs_recheck or not batch.needs:
            if not (plan.launch or plan.estate or plan.rewards):
                reason='上次消耗待核对' if self.needs_recheck else '当前缺口、次数和预算下没有可刷副本'
                raise ValueError('培养目标 · '+reason+'，未启动历练')
            return replace(plan,budget=0,training=None)
        first=batch.needs[0]
        amount=TrainingProgress(batch).allowance(first.name,batch.limit)
        result=replace(plan,group=first.group,name=first.name,budget=amount,training=batch)
        self._active=first.index
        self.batch=batch
        self._budget=amount
        self.review_name=first.name
        self.breakdown=''
        self.last_spent=self.pending=0
        if self.path is not None and not self.save():
            self._active=None
            self.batch=None
            raise ValueError('无法保存培养目标待核对记录，未启动历练')
        return result

    def finish(self,spent:int,*,pending=0,weekly_trial=False,progress=None):
        if any(type(n) is not int or n<0 or n%MIN_UNIT for n in (spent,pending)):
            if self._active is not None:self._require_review()
            raise ValueError('已确认或待核对的消耗与历练费用不符')
        if not spent and not pending and self._active is None:return
        if self.needs_recheck:
            raise RuntimeError('上次消耗尚未核对库存，未重复扣除')
        if self._active is None or not 0<=self._active<len(self.goals):
            raise RuntimeError('没有已应用的培养目标计划，未扣除次数')
        goal=self.goals[self._active]
        if progress is None:
            # Single-target callers, including an aborted launch.
            if spent%goal.unit or pending%goal.unit or spent+pending>self._budget:
                self._require_review()
                raise ValueError('历练账单与计划预算或单份费用不符，请核对')
            progress=TrainingProgress(self.batch)
            if spent:progress.record(goal.name,spent//goal.unit,{},True)
        batch=self.batch
        if (progress.batch!=batch or spent+pending>batch.limit or
                any(i.index>=len(self.goals) or (self.goals[i.index].name,self.goals[i.index].item)!=(i.name,i.item)
                    for i in batch.needs) or
                any(name not in batch.names or type(n) is not int or n<=0 or
                    n>(batch.weekly if name==batch.weekly_first else max(i.runs() for i in batch.targets(name)))
                    for name,n in progress.claims.items()) or
                sum(n for name,n in progress.claims.items() if batch.targets(name)[0].group==WEEKLY)>batch.weekly or
                (progress.fixed_spent and (not batch.fallback or not progress.on_fixed
                 or progress.fixed_spent<0 or progress.fixed_spent%batch.fallback[2])) or
                spent!=progress.fixed_spent+progress.unknown+sum(n*training_unit(batch.targets(name)[0].group)
                                            for name,n in progress.claims.items()) or progress.weekly<0):
            self._require_review()
            raise ValueError('培养目标分项账单与已确认消耗不符，请核对')
        if any(n.group==WEEKLY for n in batch.needs) and (not batch.refresh_weekly or progress.quota_checked):
            self._sync_weekly(0 if weekly_trial or progress.exhausted else progress.weekly)
            if progress.quota_checked:self.quota_week=self.server.week_start()
        stock,review,self.drop_report=progress.reconcile()
        for goal in self.goals:
            if goal.item in stock:goal.actual=stock[goal.item]
        self.breakdown=progress.summary()
        self.last_spent=spent
        self.pending=pending
        self.needs_recheck=bool(pending or (spent and review))
        self._active=None
        self.batch=None
        failed=not self.save() and self.path is not None
        if failed:self.needs_recheck=True
        if self._page is not None:
            self._rebuild_goals()
            self._refresh()
        if failed:raise OSError('无法保存本次账单，请手动核对')

    def _require_review(self):
        self._active=None
        self.needs_recheck=True
        self._refresh()

    def confirm_inventory(self):
        if self._active is not None:return
        self.needs_recheck=False
        prior=self.pending
        self.pending=0
        if not self.save() and self.path is not None:
            self.needs_recheck=True
            self.pending=prior
            if self._page is not None:
                self.summary_label.setText(i18n.t('无法保存核对结果，请检查文件夹写入权限后再试。'))
            return
        self._refresh()

    def _set_enabled(self,checked):
        self.enabled=bool(checked)
        self.save()
        self._refresh()

    def _set_auto_scan(self,checked):
        self.auto_scan=bool(checked)
        self.save()
        self._refresh()

    def _add_clicked(self,*_):
        used={(g.group,g.name) for g in self.goals}
        _,group,name=next((o for o in OPTIONS if (o[1],o[2]) not in used),OPTIONS[0])
        self.add_goal(group,name)

    def _confirm_clicked(self,*_):
        self.confirm_inventory()

    def _change_goal(self,index,**changes):
        if not 0<=index<len(self.goals):return
        try:
            self._edit(index,changes,rebuild='group' in changes or 'item' in changes)
        except ValueError:
            return

    def _choose_dungeon(self,index,combo):
        data=combo.currentData()
        if not data:return
        group,name=data
        self._change_goal(index,group=group,name=name)

    def _change_value(self,index,field,value):
        self._change_goal(index,**{field:int(value)})

    def _choose_role(self,*_):
        self.role=self.role_combo.currentData() or ''
        self.save()
        self._refresh()

    def _add_role(self,*_):
        if self.role:
            existing={g.name for g in self.goals}
            for title in ROLES[self.role]['targets']:
                if title not in existing:
                    ids=TARGETS[title]
                    self.add_goal(title,item=ids[0] if len(ids)==1 else '')

    def _set_stock_status(self,text):
        self._stock_raw=text
        if self._page is not None and _qt_is_valid(self.stock_status):
            self.stock_status.setText(i18n.translate_event(text))

    def _set_weekly_status(self,text):
        self._weekly_raw=text
        if self._page is not None and _qt_is_valid(self.weekly_status):
            self.weekly_status.setText(i18n.translate_event(text))

    def _retranslate(self):
        if self._page is None or not _qt_is_valid(self._page):return
        self._refresh()
        self.stock_status.setText(i18n.translate_event(self._stock_raw))
        self.weekly_status.setText(i18n.translate_event(self._weekly_raw))

    def _scan_weekly(self,*_):
        if self.account_uid:return
        worker=getattr(self.panel,'worker',None)
        if (worker is None or self._active is not None or worker.live or worker.preparing
                or worker.probe or getattr(worker,'inventory_scanning',False)):
            self._set_weekly_status('请先暂停任务，等待其他识别完成。')
            return
        self._set_weekly_status('正在核对周本难度页的剩余领奖次数…')
        worker.probe='weekly_quota'

    @Slot(object)
    def preview_weekly(self,result):
        if self._page is None or self.account_uid:return
        if not result or self._active is not None or not self._page.isEnabled():
            self._set_weekly_status('未更新次数。请暂停任务，停在任一周本的难度页再试。')
            return
        name,_,remaining=result
        if name not in GROUPS[WEEKLY] or type(remaining)!=int or not 0<=remaining<=WEEKLY_LIMIT:return
        status=f'{name} · 本周剩余 {remaining}/3 次'
        if not self.weekly_spins:
            self._set_weekly_status(status+' · 尚未添加周本目标')
            return
        old=self._weekly_remaining()
        old_week=self.quota_week
        self.quota_week=self.server.week_start()
        self._sync_weekly(remaining)
        if self.save():
            self._set_weekly_status(status+' · 已同步全部周本目标')
        else:
            self.quota_week=old_week
            self._sync_weekly(old)
            self._set_weekly_status('无法保存剩余次数，已保留原值。')
        self._refresh()

    def _scan(self,*_,batch=False):
        if getattr(self.panel,'child_mode',False):
            self._set_stock_status('手动读取背包需要在独立桌面内操作。')
            return
        if self.account_uid:return
        self.candidate=None
        self.use_count.setEnabled(False)
        worker=getattr(self.panel,'worker',None)
        if (worker is None or self._active is not None or worker.live or worker.preparing
                or worker.probe or getattr(worker,'inventory_scanning',False)):
            self._set_stock_status('请先暂停任务再读取背包。')
            return
        if batch:
            items=tuple(dict.fromkeys(g.item for _,g in self.candidates() if g.item))
            if not items:
                self._set_stock_status('请先为启用的目标选择图鉴材料。')
                return
            self._set_stock_status('正在逐格核对养成材料，按 F8 停止…')
            worker.inventory_items=items
            worker.inventory_version=getattr(worker,'version',0)
            worker.inventory_scanning=True
            worker.probe='inventory_scan'
        else:
            self._set_stock_status('正在读取背包右侧的材料名称和数量…')
            worker.probe='inventory'

    @Slot(object)
    def preview_inventory(self,result):
        if self._page is None or self.account_uid or self._active is not None:return
        # The scan itself disables this page until the next panel timer tick.
        # A batch is a preview only. It cannot edit inventory without confirmation.
        if not self._page.isEnabled() and not isinstance(result,dict):return
        if isinstance(result,dict):
            wanted={g.item for _,g in self.candidates() if g.item}
            result={k:n for k,n in result.items() if k in wanted and type(n)==int and 0<n<=99999}
            self.candidate=result
            self.use_count.setEnabled(bool(result))
            text='、'.join(f'{ITEMS[k]} × {n}' for k,n in result.items())
            self._set_stock_status(f'已核对 {len(result)}/{len(wanted)} 种 · '+(text or '请打开背包的养成材料页重试'))
            return
        self.candidate=result
        self.use_count.setEnabled(bool(result))
        if not result:
            self._set_stock_status('未核实材料和数量，请在背包中选中对应材料或手动录入。')
            return
        item,count=result
        matches=sum(g.item==item for g in self.goals)
        target=f'更新 {matches} 项' if matches else '新增未设目标数量的记录'
        self._set_stock_status(f'{ITEMS[item]} × {count} · {BY_ITEM[item]} · {target}')

    def _use_count(self,*_):
        if not self.candidate or self._active is not None or self.account_uid:return
        if isinstance(self.candidate,dict):
            stock=self.candidate
            old=self.goals
            self.goals=[replace(g,actual=stock[g.item]) if g.item in stock else g for g in old]
            if not self.save():
                self.goals=old
                self._set_stock_status('无法保存扫描结果，已保留原库存。')
                return
            self.candidate=None
            self.use_count.setEnabled(False)
            self._set_stock_status(f'已更新 {len(stock)} 种材料，未识别的材料保留原库存。')
            self._rebuild_goals()
            self._refresh()
            return
        item,count=self.candidate
        if any(g.item==item for g in self.goals):
            self.goals=[replace(g,actual=count) if g.item==item else g for g in self.goals]
        else:
            title=BY_ITEM[item]
            group=next(k for k,v in GROUPS.items() if title in v)
            self.goals.append(TrainingGoal(group,title,item=item,actual=count,
                              remaining=self._weekly_remaining() if group==WEEKLY else 0))
        saved=self.save()
        self.candidate=None
        self.use_count.setEnabled(False)
        self._set_stock_status(f'已填入 {ITEMS[item]} × {count}' if saved else '仅本次生效，未能写入配置')
        self._rebuild_goals()
        self._refresh()

    def _build(self):
        self._page=scroll()
        body=layout(self._page.widget(),margins=(22,19,22,24),gap=14)
        body.setAlignment(Qt.AlignTop)
        body.addWidget(label('培养目标',22,True))
        top=surface('inset')
        body.addWidget(top)
        box=layout(top,margins=(14,12,14,12),gap=10)
        row=layout(None,True,gap=10)
        box.addLayout(row)
        self.enable=toggle(self.enabled,'启用培养目标')
        self.enable.checkedChanged.connect(self._set_enabled)
        row.addWidget(self.enable)
        texts=layout(None,gap=2)
        row.addLayout(texts,1)
        texts.addWidget(label('按培养目标规划历练',14,True))
        texts.addWidget(caption('开启后，在每日任务勾选「按预算清体力」。每个目标完成后自动换本，直到缺口补齐或预算不足。结算无法辨认件数时按单份保底估算，整轮结束后核对库存。'))
        rule(box)
        role_row=layout(None,True,gap=8)
        box.addLayout(role_row)
        self.role_combo=ComboBox()
        self.role_combo.setMinimumWidth(236)
        role_entries=[('全部目标 · 按列表顺序','')]+[(r['name']+' · '+r['alias'],rid) for rid,r in ROLES.items()]
        for title,rid in role_entries:
            self.role_combo.addItem(i18n.t(title),userData=rid)
            if rid==self.role:self.role_combo.setCurrentIndex(self.role_combo.count()-1)
        i18n.bind_combo(self.role_combo,role_entries)
        self.role_combo.currentIndexChanged.connect(self._choose_role)
        role_row.addWidget(self.role_combo)
        self.add_role=Button('secondary','补齐角色目标',None,self._add_role,32)
        role_row.addWidget(self.add_role)
        role_row.addStretch()
        self.role_status=label('',13,wrap=True,tr=False)
        box.addWidget(self.role_status)
        auto=layout(None,True,gap=8)
        box.addLayout(auto)
        self.scan_toggle=toggle(self.auto_scan,'历练前后自动扫描')
        self.scan_toggle.checkedChanged.connect(self._set_auto_scan)
        auto.addWidget(self.scan_toggle)
        auto.addWidget(label('历练前后自动扫描 · 从大世界打开背包，逐格核对养成材料，不使用物品。未读到的材料跳过，掉落不一致时暂停复核。',13,wrap=True),1)
        stock=layout(None,True,gap=8)
        box.addLayout(stock)
        self.read_one=Button('secondary','读取所选材料',None,self._scan,32)
        self.read_all=Button('secondary','扫描目标库存',None,lambda *_:self._scan(batch=True),32)
        stock.addWidget(self.read_one)
        stock.addWidget(self.read_all)
        self.stock_status=label(i18n.t(self._stock_raw),13,wrap=True,tr=False)
        stock.addWidget(self.stock_status,1)
        self.use_count=Button('secondary','确认填入',None,self._use_count,32)
        self.use_count.setEnabled(False)
        stock.addWidget(self.use_count)
        weekly=layout(None,True,gap=8)
        box.addLayout(weekly)
        self.read_weekly=Button('secondary','读取周本次数',None,self._scan_weekly,32)
        weekly.addWidget(self.read_weekly)
        self.weekly_status=label(i18n.t(self._weekly_raw),13,wrap=True,tr=False)
        weekly.addWidget(self.weekly_status,1)
        self.hint_label=label(MANUAL_HINT,13,True,ink='danger',wrap=True)
        box.addWidget(self.hint_label)
        self.drop_status=label('',13,wrap=True,tr=False)
        box.addWidget(self.drop_status)
        status=layout(None,True,gap=10)
        box.addLayout(status)
        self.summary_label=label('',13,True,wrap=True,tr=False)
        status.addWidget(self.summary_label,1)
        self.needs_button=Button('secondary','已核对库存',None,self._confirm_clicked,32)
        status.addWidget(self.needs_button)
        head=layout(None,True,gap=10)
        body.addLayout(head)
        head.addWidget(label('副本目标与库存',15,True))
        head.addStretch()
        self.add_button=Button('secondary','添加副本目标',None,self._add_clicked,32)
        head.addWidget(self.add_button)
        self.goals_box=surface('inset')
        body.addWidget(self.goals_box)
        self.goals_layout=layout(self.goals_box,margins=(12,10,12,10),gap=8)
        self._rebuild_goals()
        self._refresh()
        self._i18n_cb=self._retranslate
        i18n.on_change(self._i18n_cb)

    def _refresh(self):
        if self._page is None:return
        self.drop_status.setText(i18n.translate_event(self.drop_report))
        self.drop_status.setVisible(bool(self.drop_report))
        for widget in (self.read_one,self.read_all,self.read_weekly):
            widget.setEnabled(not self.account_uid and self._active is None)
        if self.account_uid:
            self._set_stock_status('绑定或轮换账号仅在核对 UID 后自动读取，不能从当前窗口手动导入。')
            self._set_weekly_status('进本前自动核对账号的共享次数。')
        for spin in self.weekly_spins:
            blocked=spin.blockSignals(True)
            spin.setValue(self._weekly_remaining())
            spin.blockSignals(blocked)
        self.add_role.setEnabled(bool(self.role) and self._active is None)
        self.role_status.setText(i18n.translate_event('仅规划 '+'、'.join(ROLES[self.role]['targets'])+
            '。先刷周本，普通本按缺口所需份数从多到少刷，共用每日体力上限。')
            if self.role else i18n.t('选择角色后可按 SilverWiki 图鉴补齐潜质、手法和周本目标，新增目标默认数量为 0。'))
        self.summary_label.setText(i18n.translate_event(self.summary()))
        if self.panel is not None and hasattr(self.panel,'suite') and hasattr(self.panel,'training_preview'):
            self.panel.training_preview()
        self.needs_button.setEnabled(bool(self.needs_recheck))

    def _clear_goals(self):
        while self.goals_layout.count():
            item=self.goals_layout.takeAt(0)
            widget=item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _rebuild_goals(self):
        if self._page is None:return
        self.weekly_spins=[]
        self._clear_goals()
        if not self.goals:
            self.goals_layout.addWidget(caption('尚无培养目标，点击「添加副本目标」选择副本并手动录入目标库存、实际库存、单份掉落保底和每周剩余次数。'))
            return
        for index,goal in enumerate(self.goals):
            if index:rule(self.goals_layout)
            self.goals_layout.addWidget(self._goal_widget(index,goal))

    def _goal_widget(self,index,goal):
        widget=QWidget()
        box=layout(widget,gap=8)
        top=layout(None,True,gap=8)
        box.addLayout(top)
        combo=ComboBox()
        combo.setMinimumWidth(300)
        selected=0
        option_entries=[]
        for i,(title,group,name) in enumerate(OPTIONS):
            combo.addItem(i18n.t(title),userData=(group,name))
            option_entries.append((title,(group,name)))
            if (group,name)==(goal.group,goal.name):selected=i
        i18n.bind_combo(combo,option_entries)
        combo.setCurrentIndex(selected)
        combo.currentIndexChanged.connect(lambda _=0,i=index,c=combo:self._choose_dungeon(i,c))
        top.addWidget(combo,1)
        enabled=toggle(goal.enabled,'启用此目标')
        enabled.checkedChanged.connect(lambda checked,i=index:self._change_goal(i,enabled=bool(checked)))
        top.addWidget(label('启用',13))
        top.addWidget(enabled)
        remove=Button('small','移除',None,lambda *_,i=index:self.remove_goal(i),30)
        remove.setMinimumWidth(64)
        top.addWidget(remove)
        if goal.name in TARGETS:
            row=layout(None,True,gap=8)
            box.addLayout(row)
            row.addWidget(caption('图鉴材料'))
            items=ComboBox()
            items.setMinimumWidth(235)
            item_entries=[('手动记录 · 未绑定材料','')]+[(ITEMS[key],key) for key in TARGETS[goal.name]]
            for title,key in item_entries:
                items.addItem(i18n.t(title),userData=key)
                if key==goal.item:items.setCurrentIndex(items.count()-1)
            i18n.bind_combo(items,item_entries)
            items.currentIndexChanged.connect(lambda _,i=index,c=items:self._change_goal(i,item=c.currentData() or ''))
            row.addWidget(items)
            row.addWidget(label('切换材料后请重新填写库存、目标和保底。',12,ink='dim',wrap=True),1)
        bottom=layout(None,True,gap=10)
        box.addLayout(bottom)
        for title,field,value,lo,hi in (
                ('目标库存','target',goal.target,0,99999),
                ('实际库存','actual',goal.actual,0,99999),
                ('单份掉落保底','drop',goal.drop,1,9999),
                ('周本共享剩余','remaining',goal.remaining,0,999)):
            if field=='remaining' and goal.group!=WEEKLY:continue
            cell=layout(None,gap=2)
            cell.addWidget(caption(title))
            spin=SpinBox()
            if field=='remaining' and goal.group==WEEKLY:
                hi=WEEKLY_LIMIT
                self.weekly_spins.append(spin)
            spin.setRange(lo,hi)
            spin.setValue(value)
            spin.setMinimumWidth(104)
            spin.valueChanged.connect(lambda v,i=index,f=field:self._change_value(i,f,v))
            cell.addWidget(spin)
            bottom.addLayout(cell)
        bottom.addStretch()
        return widget
