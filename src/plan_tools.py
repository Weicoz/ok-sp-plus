"""Session-local queue presets, portable task settings and run reports."""
from datetime import datetime
import csv
import json
from pathlib import Path
import re

from PySide6.QtWidgets import QFileDialog, QLineEdit, QMessageBox
from qfluentwidgets import ComboBox, SpinBox
from shiboken6 import isValid as _qt_is_valid
import i18n
from config_store import atomic_write_text
from panel_kit import Button, caption, label, toggle
from queue_cycles import FIELDS, settings
from queue_ledger import RESOURCES
from task_plan import TASKS
from run_details import RunDetails
from daily_vision import GROUPS, TIER

# Do not serialize worker.cfg. It also contains machine-specific preferences.
SWITCHES=('daily_launch daily_estate daily_spend daily_rewards daily_double daily_auto_combat '
          'daily_coffee daily_food vine_enter vine_retry vine_claim cafe_claim cafe_quick_finish').split()
BUTTONS='guard dodge assume_combat hotel_start hotel_route hotel_grapple hotel_return hotel_claim hotel_double'.split()
NUMBERS='delay hotel_delay hotel_budget cafe_reserve vine_rounds'.split()
COMBOS='combat_mode hotel_drops cafe_mode vine_mode vine_strategy'.split()
TEMPORARY='cafe_claim cafe_mode cafe_reserve vine_claim vine_mode vine_rounds vine_retry'.split()
# A schedule also captures the claim switches. Never include those in startup preferences.
TASK_PREFERENCES=dict(cafe_mode='daily',cafe_reserve=0,vine_mode='repeat',vine_rounds=1,vine_retry=True)
LIMIT=524288


def migrate_coffee(values):
    if isinstance(values,dict) and 'vine_budget' in values:
        values=values.copy()
        old=values.pop('vine_budget')
        if type(old)!=int or old<5 or old%5 or type(values.get('vine_claim'))!=bool:
            raise ValueError('旧版红藤设置无效')
        # Never promote a previously capped plan to spending the entire balance.
        if values.get('vine_rounds')!=0:values['vine_claim']=False
    # A legacy spending cap cannot be interpreted as an amount to keep.
    if isinstance(values,dict) and {'rounds','budget'}<=values.keys() and 'cafe_reserve' not in values:
        values=values.copy()
        rounds,budget=values.pop('rounds'),values.pop('budget')
        unit=2 if values.get('cafe_mode')=='peak' else 20
        if (type(rounds)!=int or rounds<1 or type(budget)!=int
                or budget<unit or budget%unit or type(values.get('cafe_claim'))!=bool):
            raise ValueError('旧版咖啡设置无效')
        values.update(cafe_reserve=0,cafe_claim=False)
    return values


def validate_name(name):
    if not isinstance(name,str) or not re.fullmatch(r'[\w\u4e00-\u9fff -]{1,32}',name) or name!=name.strip():
        raise ValueError('方案名限 1 至 32 个汉字、字母、数字、空格、短横线或下划线')
    return name


def decode(path):
    if path.stat().st_size>LIMIT:raise ValueError('方案文件超过 512 KiB')
    def obj(pairs):
        if len(dict(pairs))!=len(pairs):raise ValueError('方案存在重复字段')
        return dict(pairs)
    return json.loads(path.read_text(encoding='utf-8-sig'),object_pairs_hook=obj)


def checked_combo(combo,value):
    for i in range(combo.count()):
        if type(combo.itemData(i))==type(value) and combo.itemData(i)==value:return i
    raise ValueError('选项与当前助手版本不匹配')


class PlanTools:
    def __init__(self,q,fields,row):
        self.q=q
        self.before_timed=None
        self.folder=q.j.path.parent/'plans'
        self.details=RunDetails(q.j.path.parent)
        self.spins={}
        for key,(low,high) in FIELDS.items():
            spin=SpinBox()
            spin.setRange(low,high)
            spin.setValue(q.j.cycles.options[key])
            spin.setMinimumWidth(114)
            self.spins[key]=spin
        self._message_raw=''
        self._wininfo_raw=''
        self._detail_raw=''
        self._i18n_cb=self._retranslate
        i18n.on_change(self._i18n_cb)
        row(fields,label('轮数'),self.spins['repeat'],label('轮间隔（秒）'),self.spins['interval'])
        row(fields,label('同一任务冷却（秒）'),self.spins['cooldown'])
        fields.addWidget(caption('各轮共用任务预算。冷却从上次成功结束算起。暂停或重启后，手动继续默认不消费。'))

    def options(self):
        return {k:v.value() for k,v in self.spins.items()}

    def build(self,body,card,row):
        def btn(text,fn):
            return Button('secondary',text,None,lambda:self.run(fn))
        box=card(body,'任务方案','每个子会话独立保存。方案包含队列、循环、四项任务设置和内置角色规则。定时与消费授权需单独设置。')
        self.list=ComboBox()
        self.list.setMinimumWidth(190)
        self.name=QLineEdit()
        self.name.setMaxLength(32)
        i18n.bind_attr(self.name,'setPlaceholderText','新方案名称')
        self.name.setMinimumWidth(190)
        self.include=toggle(False,'附带选中路线')
        row(box,self.name,btn('另存当前方案',self.create))
        row(box,self.list,btn('应用',self.apply),btn('更新',self.update),btn('删除',self.delete))
        row(box,self.include,label('保存时附带选中路线（仅方向和时长）',13))
        self.restore_claims=toggle(False,'应用时还原领取开关')
        row(box,self.restore_claims,label('本次应用保留方案中的清体力、领奖和补活跃开关',13))
        row(box,btn('导入 JSON',self.read),btn('导出所选方案',self.write))
        self.message=caption('',tr=False)
        box.addWidget(self.message)
        self.reload()
        box=card(body,'Windows 定时启动','仅默认会话。登录 Windows 后按已保存时间打开助手。已运行时不会重复启动。修改定时后请重新注册。')
        if not self.q.p.session:
            row(box,btn('注册或更新启动任务',lambda:self.windows(False)),btn('取消定时启动',lambda:self.windows(True)))
        self._wininfo_raw='子会话需先绑定游戏窗口。' if self.q.p.session else '使用当前用户权限，不唤醒睡眠中的电脑。'
        self.wininfo=caption(i18n.t(self._wininfo_raw),tr=False)
        box.addWidget(self.wininfo)
        box=card(body,'运行统计','仅统计本会话队列内的任务，保留最近 500 项。耗时不含轮间等待，待核对消耗暂不计入。')
        self.report=label('',14,wrap=True,tr=False)
        box.addWidget(self.report)
        row(box,btn('导出记录 CSV',self.csv))
        box=card(body,'副本、房间与收益','包含单独启动和队列任务，保留最近 500 条明细。历练计已确认领奖份数，材料仅计核实掉落。完整通关包含找门和续订，速刷按房号汇总多局房内用时和次数。')
        self.detail_report=label('',14,wrap=True)
        box.addWidget(self.detail_report)
        row(box,btn('导出明细 CSV',self.details_csv),btn('导出速刷记录 CSV',self.sprints_csv))
        box.addWidget(caption('速刷另存最近 500 局，按整轮时间计算功绩效率。精力只比较同一界面的前后读数，净变化包含自然恢复。'))

    def _set_message(self,text):
        self._message_raw=text
        if hasattr(self,'message') and _qt_is_valid(self.message):
            self.message.setText(i18n.translate_event(text))

    def _set_wininfo(self,text):
        self._wininfo_raw=text
        if hasattr(self,'wininfo') and _qt_is_valid(self.wininfo):
            self.wininfo.setText(i18n.translate_event(text))

    def _retranslate(self):
        if not hasattr(self,'report') or not _qt_is_valid(self.report):return
        if self._message_raw:self.message.setText(i18n.translate_event(self._message_raw))
        if self._wininfo_raw:self.wininfo.setText(i18n.translate_event(self._wininfo_raw))
        self.refresh()

    def record(self,**kwargs):
        try:
            self.details.add(**kwargs)
            self._detail_raw=self.details.summary()
            self.detail_report.setText(i18n.translate_event(self._detail_raw))
        except Exception:
            # A report failure must never block queue settlement.
            import logging
            logging.exception('运行明细记录失败')
            self._detail_raw='本次明细无法记录，请查看日志'
            self.detail_report.setText(i18n.t(self._detail_raw))

    def details_csv(self):
        file,_=QFileDialog.getSaveFileName(self.q.p,i18n.t('导出运行明细'),'OK-SP 运行明细.csv','CSV (*.csv)')
        if file:self.details.export(file)

    def sprints_csv(self):
        file,_=QFileDialog.getSaveFileName(self.q.p,'导出速刷记录','OK-SP 旅馆速刷.csv','CSV (*.csv)')
        if file:self.details.sprints.export(file)

    def refresh(self):
        titles={k:i18n.t(v) for k,v in TASKS.items()}
        self.report.setText(i18n.translate_event(self.q.j.cycles.summary(titles)))
        self._detail_raw=self.details.summary()
        self.detail_report.setText(i18n.translate_event(self._detail_raw))

    def available(self):
        q=self.q
        if (q.running or q.busy() or q.j.pending or q.j.blocked or q.j.accounts.pending
                or q.p.config_write_blocked or getattr(q.p,'pending_command',False)):
            raise ValueError('请先结束任务并核对队列和配置')

    def run(self,fn):
        try:
            if fn not in (self.csv,self.details_csv,self.sprints_csv):self.available()
            fn()
        except (OSError,ValueError,KeyError,TypeError,RecursionError) as exc:
            self._set_message('未完成 · '+str(exc))
            self.q.p.note('任务方案 · '+str(exc))

    def reload(self,name=''):
        self.list.clear()
        if self.folder.is_dir():
            for path in sorted(self.folder.glob('*.json')):
                if path.is_symlink() or not path.is_file():continue
                try:validate_name(path.stem)
                except ValueError:continue
                self.list.addItem(path.stem,userData=path.stem)
        self.list.setCurrentIndex(max(0,self.list.findData(name)))

    def path(self,name):
        name=validate_name(name)
        path=self.folder/(name+'.json')
        if path.is_reserved() or path.is_symlink() or path.resolve().parent!=self.folder.resolve():
            raise ValueError('方案文件名不可用')
        return path

    def controls(self):
        p=self.q.p
        flags={k:getattr(p,k) for k in SWITCHES}
        flags.update({k:p.buttons[k] for k in BUTTONS})
        combos={k:getattr(p,k) for k in COMBOS}
        combos.update(p.hotel_choices)
        return flags,{k:getattr(p,k) for k in NUMBERS},combos

    def widgets(self):
        flags,numbers,combos=self.controls()
        return {**{k:w.isChecked() for k,w in flags.items()},**{k:w.value() for k,w in numbers.items()},
                **{k:w.currentData() for k,w in combos.items()}}

    def temporary(self):
        values=self.widgets()
        return {k:values[k] for k in TEMPORARY}

    def bind_preferences(self,cfg):
        flags,numbers,combos=self.controls()
        for key,default in TASK_PREFERENCES.items():
            try:self.set_widgets({key:cfg[key]},apply=True)
            except ValueError:self.set_widgets({key:default},apply=True)
            if key in flags:signal=flags[key].checkedChanged
            elif key in numbers:signal=numbers[key].valueChanged
            else:signal=combos[key].currentIndexChanged
            signal.connect(self.q.p.save_config)

    def preferences(self):
        values=self.before_timed or self.temporary()
        return {k:values[k] for k in TASK_PREFERENCES}

    def set_widgets(self,data,*,apply=False):
        flags,numbers,combos=self.controls()
        for k in sorted(data,key=lambda name:name in numbers):
            v=data[k]
            if k in flags:
                if type(v)!=bool:raise ValueError('开关值无效')
                if apply:flags[k].setChecked(v)
            elif k in numbers:
                widget=numbers[k]
                if type(v)!=int or not widget.minimum()<=v<=widget.maximum():raise ValueError('数值超出范围')
                unit=60 if k=='hotel_budget' else 1
                if v%unit:raise ValueError('预算必须按整份填写')
                if apply:widget.setValue(v)
            elif k in combos:
                index=checked_combo(combos[k],v)
                if apply:combos[k].setCurrentIndex(index)
            else:raise ValueError('包含未知控件')

    def restore_temporary(self,data):
        if not data:return
        data=migrate_coffee(data)
        if not isinstance(data,dict) or set(data)!=set(TEMPORARY):raise ValueError('计划设置不完整')
        self.set_widgets(data)
        if self.before_timed is None:self.before_timed=self.temporary()
        self.set_widgets(data,apply=True)

    def finish_timed(self):
        if self.before_timed is None:return
        self.set_widgets(self.before_timed,apply=True)
        self.before_timed=None

    def snapshot(self,*,include_route=True):
        q=self.q
        p=q.p
        route=None
        if include_route and self.include.isChecked():
            from patrol import export_route
            route=export_route(q.patrol.folder,q.patrol.route_combo.currentData())
        return dict(format='ok-sp-plan-1',order=[q.order.itemData(i) for i in range(q.order.count())],
                    cycles=self.options(),widgets=self.widgets(),daily=p.daily_name.currentData(),
                    tier=p.daily_tier.currentIndex(),budget=p.daily_budget_preference,
                    rules=q.profiles.export_rules(),route=route)

    def check(self,data):
        if (not isinstance(data,dict) or set(data)!={'format','order','cycles','widgets','daily','tier',
                'budget','rules','route'} or data['format']!='ok-sp-plan-1'):raise ValueError('方案格式无效')
        order=data['order']
        if (not isinstance(order,list) or not order or len(order)>4 or any(k not in TASKS for k in order)
                or len(set(order))!=len(order)):raise ValueError('队列顺序无效')
        settings(data['cycles'])
        values=migrate_coffee(data['widgets'])
        if isinstance(values,dict):
            values={'combat_mode':'simple','hotel_grapple':False,'cafe_quick_finish':False,
                    'hotel_mode':'full','hotel_runs':90,'hotel_free':'manual',**values}
        if values is not data['widgets']:data=dict(data,widgets=values)
        if not isinstance(values,dict) or values.keys()!=self.widgets().keys():raise ValueError('任务设置不完整')
        self.set_widgets(values)
        if (not any(data['daily'] in names for names in GROUPS.values()) or type(data['tier'])!=int
                or data['tier'] not in range(len(TIER)) or type(data['budget'])!=int
                or data['budget'] not in range(30,211,30)):raise ValueError('历练设置不正确')
        self.q.profiles.import_rules(data['rules'])
        if data['route'] is not None:
            from patrol import import_route
            if not isinstance(data['route'],dict) or data['route'].get('version')!=1:raise ValueError('只支持分享移动路线')
            import_route(self.q.patrol.folder,data['route'])
        return data

    def store(self,name,data,overwrite=False):
        path=self.path(name)
        self.check(data)
        text=json.dumps(data,ensure_ascii=False,indent=2)
        if len(text.encode())>LIMIT:raise ValueError('方案文件过大')
        self.folder.mkdir(exist_ok=True,parents=True)
        if path.exists() and not overwrite:raise ValueError('方案名称已存在，请改名或使用更新')
        atomic_write_text(path,text)
        self.reload(name)
        self.name.clear()
        self._set_message('已保存 '+name+' · 应用后才会切换当前配置')

    def create(self):
        self.store(self.name.text().strip(),self.snapshot())

    def confirm(self,title,body):
        if QMessageBox.question(self.q.p,i18n.t(title),i18n.translate_event(body),QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return False
        self.available()
        return True

    def update(self):
        name=validate_name(self.list.currentData())
        if self.confirm('更新方案','用当前页面设置覆盖「'+name+'」？'):self.store(name,self.snapshot(),True)

    def delete(self):
        name=validate_name(self.list.currentData())
        if self.confirm('删除方案','删除本会话中的「'+name+'」？'):
            self.path(name).unlink()
            self.reload()
            self._set_message('已删除 '+name)

    def read(self):
        file,_=QFileDialog.getOpenFileName(self.q.p,i18n.t('导入任务方案'),'',i18n.t('OK-SP 方案 (*.json)'))
        if file:
            self.available()
            self.store(self.name.text().strip() or Path(file).stem,decode(Path(file)))

    def write(self):
        name=validate_name(self.list.currentData())
        data=self.check(decode(self.path(name)))
        file,_=QFileDialog.getSaveFileName(self.q.p,i18n.t('导出任务方案'),name+'.json',i18n.t('OK-SP 方案 (*.json)'))
        if file:
            atomic_write_text(Path(file),json.dumps(data,ensure_ascii=False,indent=2))
            self._set_message('已导出 '+name+' · 不含密钥、背包、账单、头像或定位图')

    def apply(self):
        name=validate_name(self.list.currentData())
        data=self.check(decode(self.path(name)))
        text=' → '.join(i18n.t(TASKS[k]) for k in data['order'])
        restore=self.restore_claims.isChecked()
        warning=i18n.t('会还原方案里的领取开关，单独运行任务可能消耗游戏资源。' if restore else '清体力、付费领取和补活跃开关将关闭。')
        body=(f'{name} · {text} · '+i18n.t('{count} 轮',count=data["cycles"]["repeat"])+'\n'
              +i18n.t('将替换任务设置和内置角色规则。保留本机校准与培养目标。')+'\n'
              +i18n.t('关闭定时、队列消费和跳过奖励。')+warning)
        if self.confirm('应用方案',body):
            self.restore_claims.setChecked(False)
            self.activate(data,restore=restore)
            self._set_message('已应用 '+name+' · 请核对任务设置和预算。原 Windows 计划如不再使用可取消。')

    def activate(self,data,*,restore=False):
        self.available()
        data=self.check(data)
        q=self.q
        p=q.p
        if data['route'] is not None:
            from patrol import import_route
            route=import_route(q.patrol.folder,data['route'],save=True)
            q.patrol._reload_routes(select=route)
        q.profiles.import_rules(data['rules'],save=True)
        q.order.clear()
        for key in data['order']:q.order.addItem(i18n.t(TASKS[key]),userData=key)
        for key,spin in self.spins.items():spin.setValue(data['cycles'][key])
        q.mode.setCurrentIndex(0)
        q.paid.setChecked(False)
        q.skip_coffee.setChecked(False)
        q.skip_vine_loss.setChecked(False)
        values=data['widgets'].copy()
        if not restore:
            for key in ('daily_spend','daily_coffee','daily_food','hotel_claim','vine_claim','cafe_claim'):
                values[key]=False
        p.daily_exit.setChecked(False)
        self.apply_task_settings(dict(data,widgets=values))
        q.save()
        if p.config_write_blocked or q.j.blocked:raise ValueError('应用时写入失败，请检查权限及当前配置')

    def apply_task_settings(self,data):
        p=self.q.p
        values=data['widgets']
        group=next(g for g,names in GROUPS.items() if data['daily'] in names)
        p.daily_group.setCurrentIndex(list(GROUPS).index(group))
        p.daily_name.setCurrentIndex(p.daily_name.findData(data['daily']))
        p.daily_tier.setCurrentIndex(data['tier'])
        p.daily_budget_preference=data['budget']
        self.set_widgets(values,apply=True)
        p.training_preview()
        p.sync()

    def windows(self,remove):
        from windows_schedule import manage
        q=self.q
        if q.p.session:raise ValueError('只支持默认会话')
        msg=i18n.t('取消本安装的 Windows 定时启动？') if remove else (
            i18n.t('将使用 Windows 任务计划程序打开此助手。')+f'\n{i18n.t(q.j.mode)} · {q.j.anchor:%Y-%m-%d %H:%M}\n'
            +i18n.t('仅在当前用户登录时启动，并按已保存的队列与消费设置执行。确认注册？'))
        if self.confirm('Windows 定时启动',msg):
            try:self._set_wininfo(manage(q.j.mode,q.j.anchor,remove,q.j.weekdays))
            except Exception as exc:self._set_wininfo('操作失败 · '+str(exc))

    def csv(self):
        file,_=QFileDialog.getSaveFileName(self.q.p,i18n.t('导出运行记录'),'OK-SP 运行记录.csv','CSV (*.csv)')
        if not file:return
        with open(file,'w',encoding='utf-8-sig',newline='') as f:
            out=csv.writer(f)
            out.writerow(['本地时间','任务','轮次','耗时（秒）','结果',*RESOURCES.values()])
            for at,k,index,seconds,status,costs in self.q.j.cycles.history:
                out.writerow([datetime.fromtimestamp(at).isoformat(),TASKS[k],index,seconds,status,
                              *(costs.get(r,0) for r in RESOURCES)])
