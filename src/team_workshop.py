"""Local, data-only team presets. Imports never enable automatic input."""
import json
from copy import deepcopy
from pathlib import Path

from config_store import atomic_write_text
from rotation_trial import CINDERELLA, DETECTIVE, LONGWIND

TEAMS = {
    'cinderella': ('灰姑娘 · 库拉蒂', CINDERELLA),
    'detective': ('侦探 · 汀思黎', DETECTIVE),
    'longwind': ('侦探 · 汀思黎 · 梭闪 · 菲斯', LONGWIND),
}
FILE = 'team_workshop.json'


def preset(team):
    plan=dict(version=1, team=team, grace_ms=600, fast_support=False,
              roles={rid:'EQ' for rid in TEAMS[team][1]})
    if team=='cinderella':
        plan['buffs']={'1501':12}
    return plan


def automatic_rotation(*,instance=False):
    # The public selector only runs built-in plans, never an imported axis.
    plans={team:dict(preset(team),adaptive=True) for team in TEAMS}
    return dict(selected=plans['cinderella'], plans=plans, instances=instance, sound=False)


def validate(data):
    if not isinstance(data,dict) or type(data.get('team')) is not str or data['team'] not in TEAMS:
        raise ValueError('无法识别队伍')
    base=preset(data['team'])
    if (data.keys()-{'axis','buffs','adaptive'}!=(base.keys()-{'buffs'}) or type(data['version']) is not int or data['version']!=1
            or type(data['fast_support']) is not bool or type(data['grace_ms']) is not int
            or not 0<=data['grace_ms']<=1200 or not isinstance(data['roles'],dict)
            or data['roles'].keys()!=base['roles'].keys()
            or any(v not in ('EQ','E','Q','') for v in data['roles'].values())):
        raise ValueError('方案格式或角色不匹配，补放时间应在 0 到 1200 毫秒之间')
    buffs=data.get('buffs',{})
    if (type(data.get('adaptive',False)) is not bool or not isinstance(buffs,dict)
            or not buffs.keys()<=base['roles'].keys()
            or any(type(v) is not int or not 0<=v<=60 for v in buffs.values())):
        raise ValueError('增益时长应在 0 到 60 秒之间')
    if 'axis' in data:
        from local_axis import parse_axis
        parse_axis(data['axis'],TEAMS[data['team']][1])
        if data.get('adaptive'):raise ValueError('自定义轴和动态轮换只能选择一种')
    return deepcopy(data)


def read_json(path):
    with Path(path).open('rb') as f:
        raw=f.read(65537)
    if len(raw)>65536:raise ValueError('文件超过 64 KB')
    return json.loads(raw.decode('utf-8-sig'))


def write_json(path,data):
    atomic_write_text(Path(path),json.dumps(data,ensure_ascii=False,indent=2))


class Workshop:
    def __init__(self,folder):
        self.path=Path(folder)/FILE if folder else None
        self.plans={k:preset(k) for k in TEAMS}
        self.active=''
        self.auto_match=self.instances=self.sound=False
        self.error=''
        if self.path and self.path.exists():
            try:
                data=read_json(self.path)
                if not isinstance(data,dict) or set(data)-{'auto_match','instances','sound'}!= {'active','plans'}:
                    raise ValueError('配置损坏')
                plans=data['plans']
                if (not isinstance(plans,dict) or plans.keys()!=TEAMS.keys()
                        or any(validate(v)['team']!=k for k,v in plans.items())
                        or data['active'] not in ('',*TEAMS)):
                    raise ValueError('队伍不匹配')
                flags=[data.get(k,False) for k in ('auto_match','instances','sound')]
                if any(type(v) is not bool for v in flags):raise ValueError('配置损坏')
                self.auto_match,self.instances,self.sound=flags
                self.plans=plans
                self.active=data['active']
            except (ValueError,OSError,RecursionError):
                self.error='读取队伍配置失败，已关闭自动打轴'

    def selected(self):
        return validate(self.plans[self.active]) if self.active else None

    def runtime(self,instance=False):
        if not self.active or (instance and not self.instances):return None
        return dict(selected=self.selected(),sound=self.sound,instances=self.instances,
                    plans=deepcopy(self.plans) if self.auto_match else {})

    def save(self,plan,enabled,*,auto_match=False,instances=False,sound=False):
        plan=validate(plan)
        plans={**self.plans,plan['team']:plan}
        active=plan['team'] if enabled else ''
        if self.path is None:raise ValueError('未设置配置目录')
        self.path.parent.mkdir(parents=True,exist_ok=True)
        data=dict(active=active,plans=plans,auto_match=auto_match,instances=instances,sound=sound)
        if len(json.dumps(data,ensure_ascii=False,indent=2).encode('utf-8'))>65536:
            raise ValueError('方案合计超过 64 KB')
        write_json(self.path,data)
        self.auto_match,self.instances,self.sound=auto_match,instances,sound
        self.plans,self.active=plans,active
        self.error=''

    def build(self,body,journal=None):
        from PySide6.QtWidgets import QFileDialog
        from qfluentwidgets import ComboBox,SpinBox
        from shiboken6 import isValid as _qt_is_valid
        import i18n
        from panel_kit import Button,caption,label,layout,surface,toggle
        from silver_match import ROLES

        panel=surface('inset')
        body.addWidget(panel)
        box=layout(panel,margins=(14,12,14,12),gap=10)
        def row(*children):
            line=layout(None,True,gap=8)
            box.addLayout(line)
            for child in children:line.addWidget(child)
            line.addStretch()
            return line
        self.enable=toggle(bool(self.active),'启用本地打轴')
        self.team=ComboBox()
        team_entries=[(name,key) for key,(name,_) in TEAMS.items()]
        for title,key in team_entries:self.team.addItem(i18n.t(title),userData=key)
        i18n.bind_combo(self.team,team_entries)
        row(self.enable,label('本地打轴 · 试验',14,True),self.team)
        box.addWidget(caption('关闭游戏内简化战斗，选择「自动循环（测试）」。'
                              '使用默认 1–4、E、Q 键。灰姑娘队可调整站位，侦探队请按下方顺序编队。'))
        self.match_toggle=toggle(self.auto_match,'按四人头像匹配已保存的方案')
        self.instance_toggle=toggle(self.instances,'允许历练和周本战斗使用')
        self.sound_toggle=toggle(self.sound,'声音辅助')
        row(self.match_toggle,label('自动匹配三套编队',13),self.instance_toggle,label('历练和周本',13),
            self.sound_toggle,label('声音辅助',13))
        box.addWidget(caption('声音辅助需开启「游戏声音 → 观察声音」且样本通过验证，仅辅助判断红黄光。'))
        self.mode=ComboBox()
        mode_entries=[('固定轴','fixed'),('动态轮换','adaptive'),('本地 JSON 轴','axis')]
        for title,key in mode_entries:self.mode.addItem(i18n.t(title),userData=key)
        i18n.bind_combo(self.mode,mode_entries)
        self.axis_label=label('',12,tr=False)
        self._axis_raw='未载入'
        row(self.mode,Button('secondary','载入步骤',None,lambda:change('axis'),32),self.axis_label)
        self.roles=[]
        role_entries=[('E 和 Q','EQ'),('仅 E','E'),('仅 Q','Q'),('仅普攻','')]
        for i in range(4):
            name=label('',13,tr=False)
            name.setMinimumWidth(104)
            choice=ComboBox()
            for title,key in role_entries:choice.addItem(i18n.t(title),userData=key)
            i18n.bind_combo(choice,role_entries)
            self.roles.append((name,choice))
        for i in (0,2):row(*self.roles[i],*self.roles[i+1])
        self.buffs=[]
        for _ in self.roles:
            duration=SpinBox()
            duration.setRange(0,60)
            duration.setMinimumWidth(128)
            duration.setSuffix(' s')
            self.buffs.append(duration)
        row(label('Q 增益估时 · 按上方顺序',12),*self.buffs)
        box.addWidget(caption('0 表示不估时。动态轮换优先增益和可用技能，不沿用固定轴的蓄力与连击。'))
        self.grace=SpinBox()
        self.grace.setMinimumWidth(145)
        self.grace.setRange(0,1200)
        self.grace.setSingleStep(100)
        self.grace.setSuffix(' ms')
        self.fast=toggle(False,'辅助提前换人')
        row(label('防御后补放时限',13),self.grace,self.fast,label('辅助技能处理完后提前换人',13))
        self.summary=caption('',tr=False)
        self._summary_raw=''
        box.addWidget(self.summary)
        self.status=caption('',tr=False)
        self._status_raw=''
        def set_axis(text):
            self._axis_raw=text
            self.axis_label.setText(i18n.translate_event(text))
        def set_status(text):
            self._status_raw=text
            self.status.setText(i18n.translate_event(text))
        def retranslate():
            if not _qt_is_valid(panel):return
            self.summary.setText(i18n.translate_event(self._summary_raw))
            self.axis_label.setText(i18n.translate_event(self._axis_raw))
            self.status.setText(i18n.translate_event(self._status_raw))
        def show(plan):
            self._summary_raw='固定轴 · '+{
                'cinderella':'厄什栗起手，库拉蒂与队友铺垫，厄什栗爆发后由馨西亚接回。',
                'detective':'仅雾宁与汀思黎两人轮换，依照子弹和势能安排蓄力。下排两人仅用于编队核对。',
                'longwind':'四人轮换，雾宁首次短驻场保留蓄力，第二次驻场按势能释放。'
            }[plan['team']]
            self.summary.setText(i18n.translate_event(self._summary_raw))
            self.axis=plan.get('axis')
            set_axis(f"{len(self.axis['steps'])} 步" if self.axis else '未载入')
            self.mode.setCurrentIndex(2 if self.axis else int(plan.get('adaptive',False)))
            self.grace.setValue(plan['grace_ms'])
            self.fast.setChecked(plan['fast_support'])
            for i,((name,choice),rid) in enumerate(zip(self.roles,TEAMS[plan['team']][1]),1):
                self.buffs[i-1].setValue(plan.get('buffs',{}).get(rid,0))
                name.setText(f"{i} · {ROLES[rid]['name']}")
                choice.setCurrentIndex(('EQ','E','Q','').index(plan['roles'][rid]))
        def selection(*_):
            key=self.team.currentData()
            self.enable.setChecked(key==self.active)
            show(self.plans[key])
            set_status(self.error or ('已启用 · '+TEAMS[self.active][0] if self.active else '默认关闭。保存后下次启动助手任务生效。'))
        def draft():
            key=self.team.currentData()
            extra={}
            if self.mode.currentIndex()==1:extra['adaptive']=True
            if self.mode.currentIndex()==2:extra['axis']=self.axis
            buffs={rid:b.value() for rid,b in zip(TEAMS[key][1],self.buffs) if b.value()}
            if buffs:extra['buffs']=buffs
            return validate(dict(version=1,team=key,grace_ms=self.grace.value(),**extra,
                fast_support=self.fast.isChecked(),roles={rid:c.currentData() for rid,(_,c) in zip(TEAMS[key][1],self.roles)}))
        def change(action):
            try:
                if action=='save':
                    self.save(draft(),self.enable.isChecked(),auto_match=self.match_toggle.isChecked(),
                              instances=self.instance_toggle.isChecked(),sound=self.sound_toggle.isChecked())
                    set_status(('已启用 · '+TEAMS[self.active][0] if self.active else '已关闭自动打轴')+'，下次启动助手任务生效')
                elif action=='axis':
                    file,_=QFileDialog.getOpenFileName(panel,i18n.t('载入本地步骤'),'','JSON (*.json)')
                    if not file:return
                    from local_axis import parse_axis
                    data=read_json(file)
                    parse_axis(data,TEAMS[self.team.currentData()][1])
                    self.axis=data
                    set_axis(f"{len(data['steps'])} 步")
                    self.mode.setCurrentIndex(2)
                    self.enable.setChecked(False)
                    set_status('仅预览，核对步骤后开启并保存。')
                elif action=='import':
                    file,_=QFileDialog.getOpenFileName(panel,i18n.t('导入队伍方案'),'','JSON (*.json)')
                    if not file:return
                    plan=validate(read_json(file))
                    self.team.setCurrentIndex(list(TEAMS).index(plan['team']))
                    show(plan)
                    self.enable.setChecked(False)
                    set_status('仅预览，现有配置未改变。核对后开启并保存。')
                else:
                    file,_=QFileDialog.getSaveFileName(panel,i18n.t('导出队伍方案'),self.team.currentData()+'.json','JSON (*.json)')
                    if file:
                        if self.path and Path(file).resolve()==self.path.resolve():raise ValueError('请选择其他文件名')
                        write_json(file,draft())
                        set_status('已导出队伍方案，不含账号及启用状态')
            except (ValueError,OSError,RecursionError) as exc:
                set_status('操作失败 · '+str(exc))
        self.save_button=Button('go','保存方案',None,lambda:change('save'),32)
        buttons=row(self.save_button,Button('secondary','导入',None,lambda:change('import'),32),
            Button('secondary','导出',None,lambda:change('export'),32))
        if journal is not None:
            from combat_review import show_review
            buttons.insertWidget(3,Button('secondary','战斗复盘',None,
                lambda:show_review(panel,journal),32))
        box.addWidget(self.status)
        self._i18n_cb=retranslate
        i18n.on_change(self._i18n_cb)
        self.team.setCurrentIndex(list(TEAMS).index(self.active or 'cinderella'))
        self.team.currentIndexChanged.connect(selection)
        selection()
