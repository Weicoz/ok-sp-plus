"""OK-SP task views and local tools for the Standard edition."""
import json
import os

import psutil
import i18n
from update_ui import VERSION, RELEASES
from actions import DEFAULTS
from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout
from qfluentwidgets import (FluentIcon as Icon, CheckBox, ComboBox, SpinBox, ListWidget,
                            Theme, setTheme, setThemeColor)
from panel_kit import (Button, Glyph, RunIcon, label, caption, layout, surface, scroll, toggle, rule)
from task_view import Tasks
from vine import VinePlan
from vine_rules import DEFAULT_STRATEGY,STRATEGIES

THEMES = {'dark':Theme.DARK, 'light':Theme.LIGHT, 'system':Theme.AUTO}
COMBAT_HINT = '跟随「后台运行」设置。最小化暂停，F8 停止。旅馆自动战斗固定使用简化模式。'


def line(container, space=12):
    row=QHBoxLayout()
    row.setSpacing(space)
    container.addLayout(row)
    return row


def card(stack):
    item=surface()
    stack.addWidget(item)
    return layout(item, margins=(18,15,18,15), gap=12)


def form(stack, icon, title, summary='', widget=None):
    row=line(stack,14)
    row.addWidget(Glyph(icon, 'manual', 19))
    labels=QVBoxLayout()
    labels.setSpacing(3)
    labels.addWidget(label(title,14,True))
    if summary:
        labels.addWidget(caption(summary))
    row.addLayout(labels,1)
    if widget is not None:
        row.addWidget(widget)
    return row


def control(icon, text, callback, primary=False):
    return Button('go' if primary else 'secondary',text,icon,callback,36)


def number(lo, hi, value, step=1, suffix=''):
    item=SpinBox()
    item.setRange(lo,hi)
    item.setSingleStep(step)
    item.setValue(value)
    item.setMinimumWidth(174 if suffix==' ms' else 142)
    if suffix:
        i18n.bind_attr(item, 'setSuffix', suffix)
    return item


def field(stack, title, hint, widget=None, *, warning=""):
    if stack.count():
        rule(stack)
    row=line(stack,12)
    row.setContentsMargins(16,11,15,11)
    labels=QVBoxLayout()
    labels.setSpacing(2)
    labels.addWidget(label(title,14,True,wrap=True))
    if hint:
        labels.addWidget(caption(hint))
    if warning:
        labels.addWidget(label(warning,13,True,ink='danger',wrap=True))
    row.addLayout(labels,1)
    if widget is not None:
        i18n.bind_attr(widget, 'setAccessibleName', title)
        row.addWidget(widget)


def page(p, key, title):
    area=scroll()
    body=layout(area.widget(), margins=(22,19,22,24), gap=14)
    body.setAlignment(Qt.AlignTop)
    body.addWidget(label(title,24,True))
    p.pages[key]=area
    p.content.addWidget(area)
    return body


def _populate_combo(box, items):
    for item in items:
        label_key, value = item if isinstance(item, tuple) else (item, item)
        box.addItem(i18n.t(label_key), userData=value)
    i18n.bind_combo(box, items)


def trigger_pages(p,cfg):
    tasks=p.tasks

    def add(key, details, options, extra=None, action=None, *, dynamic=False):
        def enable():
            master=p.buttons[key]
            master.setChecked(not master.isChecked())
        def reset():
            for name, _, _ in options:
                if name in p.buttons:
                    widget=p.buttons[name]
                    with QSignalBlocker(widget):
                        widget.setChecked(DEFAULTS[name])
            if key=='auto_combat':
                with QSignalBlocker(p.combat_mode):p.combat_mode.setCurrentIndex(0)
                with QSignalBlocker(p.buttons['assume_combat']):p.buttons['assume_combat'].setChecked(False)
            if extra:
                with QSignalBlocker(extra):
                    extra.setValue(DEFAULTS[options[-1][0]])
            if key=='hotel':
                for select in p.hotel_choices.values():
                    with QSignalBlocker(select):select.setCurrentIndex(0)
                with QSignalBlocker(p.hotel_budget):
                    p.hotel_budget.setValue(DEFAULTS['hotel_budget'])
                with QSignalBlocker(p.hotel_drops):
                    p.hotel_drops.setCurrentIndex(0)
            p.sync()
        body=tasks.detail_page(key,action or Button('go','启用任务',Icon.POWER_BUTTON,enable,36),reset)
        formbox=tasks.forms[key]
        for name, title, hint in options:
            if name=='combat_mode':
                item=p.combat_mode
                item.currentIndexChanged.connect(p.sync)
            elif key=='hotel' and name in p.hotel_choices:
                item=p.hotel_choices[name]
                item.currentIndexChanged.connect(p.sync)
            elif name=='hotel_drops':
                item=p.hotel_drops
                item.currentIndexChanged.connect(p.sync)
            elif name=='hotel_budget':
                item=p.hotel_budget
                item.valueChanged.connect(p.sync)
            elif name in ('hold','dodge_ms','hotel_click_ms'):
                item=extra
                item.valueChanged.connect(p.sync)
            else:
                item=toggle(cfg[name],title)
                p.buttons[name]=item
                item.checkedChanged.connect(p.sync)
            field(formbox,title,hint,item)
        info=caption(i18n.translate_event(details) if dynamic else details, tr=not dynamic)
        if dynamic:
            if key == 'hotel':
                p._hotel_status_raw = details
            elif key == 'auto_combat':
                p._combat_state_raw = details
        body.addWidget(info)
        return info

    p.delay=number(0,600,cfg['dodge_ms'],25,' ms')
    p.combat_mode=ComboBox()
    p.combat_mode.setMinimumWidth(196)
    _populate_combo(p.combat_mode,[('简化模式','simple'),('自动循环（测试）','rotation'),('自动合轴（测试）','roster')])
    p.combat_mode.setCurrentIndex(max(0,p.combat_mode.findData(cfg.get('combat_mode'))))
    p.combat_state=add('auto_combat',COMBAT_HINT,[
        ('combat_mode','战斗模式','简化模式使用游戏辅助并长按普攻。自动循环按队伍切人、放技能，请先在游戏中关闭简化模式。自动合轴按四人头像分别处理，不限定编队，在「排轴」中编辑并选用出招表，同样需先关闭简化模式。'),
        ('guard','辅助化解','检测到化解提示时优先按右键，随后恢复输出。'),
        ('dodge','辅助闪避','检测到闪避提示时优先按 Shift，随后恢复输出。'),
        ('combat_replay','异常战斗快照','仅在本机内存保留最近一次异常前 5 秒、后 2 秒的战斗区域。导出诊断包时附带图片，关闭即清空。'),
        ('dodge_ms','红光闪避延时','单独识别红光或自动循环时生效。屏幕按键提示会立即响应。')],p.delay,dynamic=True)
    skip=p.buttons['assume_combat']=CheckBox('')
    i18n.bind_attr(skip, 'setText', '跳过首次核对')
    skip.setChecked(cfg['assume_combat'])
    skip.toggled.connect(p.sync)
    field(tasks.forms['auto_combat'],'简化模式设置',
          '首次在大世界核对简化模式和五项辅助。跳过后沿用游戏设置，旅馆仍会单独核对。',skip)
    field(tasks.forms['auto_combat'],'自动循环（测试）',
          '支持灰姑娘队和两套侦探队，使用默认 1–4、E、Q 键。未匹配时只普攻和防御。适用于独立战斗和手动启动的历练。')
    add('talk','检测到跳过按钮、右上角快进或「剧情梗概」时自动点击并确认；遇到分支时等待。操作可能无法撤销。',[])
    add('quest','在游戏中追踪一个任务，再到「窗口采集」核对目标。开启自动战斗后，击敌任务普攻停用。',[
        ('navigate','跟随标记移动','分段调整方向，距离没有缩短时停步。'),
        ('onboarding','开局引导辅助（测试）','请同时开启「跟随追踪任务」，按当前移动设置跟随已追踪的中文或英文主线。要跳过剧情，请另开「跳过剧情」。分支、抽取、消费和账号操作需手动。不会创建或重置账号。'),
        ('quest_fight','击敌任务普攻','仅处理有未完成击敌计数的战斗。')])
    p.hotel_delay=number(40,400,cfg['hotel_click_ms'],20,' ms')
    p.hotel_budget=number(0,240,cfg['hotel_budget'],60,' 点')
    from hotel_chest import DROP_PAIRS
    from hotel_setup import ROMAN,TEAMS,TIERS
    p.hotel_choices={}
    for name,options in (
            ('hotel_mode',[('完整通关','full'),('首房周常','weekly'),('四层速刷','elite')]),
            ('hotel_runs',[(f'{n} 局',n) for n in (90,1,2,3,5,10,30,60,150)]),
            ('hotel_free',[('手动领取','manual'),('领取可领档位','claim')]),
            ('hotel_level',[('沿用当前关卡','')]+[(t.removesuffix('层级'),t) for t in TIERS]),
            ('hotel_difficulty',[('沿用当前难度',0)]+[('难度 '+s,i) for i,s in enumerate(ROMAN) if i]),
            ('hotel_team',[(s,i) for i,s in enumerate(TEAMS)])):
        box=ComboBox()
        box.setMinimumWidth(196)
        _populate_combo(box, options)
        for index,(_,value) in enumerate(options):
            if value==cfg[name]:box.setCurrentIndex(index)
        p.hotel_choices[name]=box
    p.hotel_drops=ComboBox()
    p.hotel_drops.setMinimumWidth(256)
    _populate_combo(p.hotel_drops, [('沿用游戏所选', '')] + [(pair, pair) for pair in DROP_PAIRS])
    if cfg['hotel_drops'] in DROP_PAIRS:
        p.hotel_drops.setCurrentIndex(1+list(DROP_PAIRS).index(cfg['hotel_drops']))
    p.hotel_go=control(RunIcon.PLAY,'运行任务',p.toggle_hotel,True)
    p.hotel_status=add('hotel','开启「自动战斗」后长按普攻，技能和大招由游戏简化模式释放。未开启时仅连点普攻和处理已启用的防御。房间内接手不改游戏设置。商店和事件由你操作，F8 停止。',[
        ('hotel_start','自动跑向沙漏并开战','分段靠近沙漏。开战提示持续存在时，最多补按一次交互键。'),
        ('hotel_route','自动选卡和过门（测试）','需开启自动开战。对战多个敌人时，若长时间没有击败且出现防御提示，会尝试短暂侧移，最多两次。按阵容、增益和等级选卡，识别不全时选中间卡。后台自定义选卡键优先。选普通或困难战斗，跳过随机事件和无限战斗。必经补给房只通过，终点打首领。'),
        ('hotel_grapple','过门时使用钩索（测试）','选定路线并确认 F 钩索提示后尝试一次，落地后重新找门。没有提示或使用其他交互键时步行。'),
        ('hotel_mode','运行模式','首房周常打完第 1 间结算。四层速刷在 5/12 精英房胜利后结算。速刷只新开客房，不领体力宝箱，功绩已满或未增长就停。'),
        ('hotel_runs','速刷最多局数','首房周常和四层速刷共用，达到局数就停。每局返回大厅复核周功绩，建议先试 1 局。'),
        ('hotel_free','每周免费报酬','仅速刷生效。可选领取功绩已达标且尚未领取的档位，领取后核对勾选状态。'),
        ('hotel_level','关卡选择','指定层级后可从大厅进入，沿用当前关卡时请先打开层级页。'),
        ('hotel_difficulty','难度选择','未解锁或无法核对时不入住。'),
        ('hotel_team','空队角色选择','保留当前关卡已有配队。四个位置全空时才用推荐搭档，指定队伍不可用时停止。'),
        ('hotel_return','通关后返回大世界','完整通关时处理完宝箱后退房，未领的宝箱无法补领。速刷时达到周上限或局数上限后从大厅返回大世界。'),
        ('hotel_claim','领取住宿激励','开启后寻找途中和通关宝箱，消耗精力领奖。关闭时跳过宝箱。'),
        ('hotel_drops','通关奖励','入住前从七种掉落中选两种。中途接手无法更换。'),
        ('hotel_budget','旅馆单局体力上限','途中和通关共用，独立于历练。每份 60 点，余额不足不补充。'),
        ('hotel_double','优先双倍领取','预算和余额都够 120 点时领双倍，否则只领一份。'),
        ('hotel_click_ms','点击延迟','登记入住和续订松键后至少等待 50 ms，再按设置归还空闲鼠标。也用于普通过门点击，漏点时可调高。')],p.hotel_delay,p.hotel_go,dynamic=True)


def daily_page(p,cfg):
    from daily_vision import GROUPS,TIER,DEFAULT_NAME,DEFAULT_BUDGET,MAX_BUDGET,target_label,training_unit,budget_limit
    tasks=p.tasks
    def combo(items,index=0):
        select=ComboBox()
        select.setMinimumWidth(181)
        _populate_combo(select, [(item, item) for item in items])
        select.setCurrentIndex(index)
        return select

    def reset():
        for option in (p.daily_launch,p.daily_rewards,p.daily_coffee,p.daily_food,p.daily_double):
            option.setChecked(True)
        p.daily_estate.setChecked(False)
        p.daily_exit.setChecked(False)
        p.daily_auto_combat.setChecked(True)
        p.daily_spend.setChecked(False)
        p.manager_daily_budget.setChecked(False)
        p.daily_group.setCurrentIndex(0)
        p.daily_name.setCurrentIndex(0)
        p.daily_tier.setCurrentIndex(0)
        p.daily_budget.setValue(DEFAULT_BUDGET)
        msg = '等待开始  ·  跟随「后台运行」设置，F8 停止'
        if hasattr(p, 'set_daily_status'):
            p.set_daily_status(msg)
        else:
            p.daily_status.setText(i18n.translate_event(msg))

    p.daily_go=control(RunIcon.PLAY,'运行任务',p.start_daily,True)
    p.daily_status=label(i18n.t('等待开始  ·  跟随「后台运行」设置，F8 停止'),13,True,wrap=True,tr=False)
    p._daily_status_raw='等待开始  ·  跟随「后台运行」设置，F8 停止'
    content=tasks.detail_page('daily',p.daily_go,reset)
    box=tasks.forms['daily']
    from PySide6.QtWidgets import QGridLayout, QWidget
    from qfluentwidgets import CheckBox
    p.daily_fee=caption(tr=False)

    choices=QWidget()
    i18n.bind_attr(choices,'setAccessibleName','每日任务内容')
    grid=QGridLayout(choices)
    grid.setContentsMargins(16,11,15,11)
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(6)
    grid.addWidget(label('每日任务内容',14,True),0,0,1,2)
    grid.addWidget(caption('先刷历练，再派遣、领奖。保留上次勾选。'),1,0,1,2)
    def check(title,value,index,tip,*,span=1):
        c=CheckBox('')
        # Qt otherwise treats a translated ampersand as a keyboard mnemonic.
        i18n.bind(c,lambda widget,text:widget.setText(text.replace('&','&&')),title)
        c.setChecked(value)
        i18n.bind_attr(c, 'setToolTip', tip)
        grid.addWidget(c,2+index//2,index%2,1,span)
        return c
    p.daily_launch=check('启动并进入游戏',cfg['daily_launch'],0,'游戏未运行时打开官方启动器。仅在国服未绑定 UID 且核实到唯一已保存账号时，尝试一次「一键登录」。其他登录、选服和验证请手动完成。')
    p.daily_spend=check('按预算清体力',cfg['daily_spend'],1,'记住勾选状态，按本次上限刷历练，不购买精力')
    p.daily_estate=check('一键派遣',cfg['daily_estate'],2,'先领左上角地产收益，再打开右侧协助并一键派遣。进行中不召回。')
    p.daily_rewards=check('领取日常奖励',cfg['daily_rewards'],3,'历练和派遣后检查城中漫游，再领侦探行令和阶段计划')
    p.manager_daily_budget=check('管家沿用助手体力设置',cfg['manager_daily_budget'],4,
        '仅管家单次每日任务生效。未传预算时沿用「按预算清体力」和本次体力上限。显式 --budget 优先，包括 0。不会开启咖啡或消耗品。',span=2)
    box.addWidget(choices)
    content.addWidget(p.daily_fee)
    targets=surface('inset')
    content.addWidget(targets)
    box=layout(targets)
    manual=surface('inset')
    box.addWidget(manual)
    manual_box=layout(manual)
    last=cfg.get('daily_name',DEFAULT_NAME)
    idx=next((i for i,names in enumerate(GROUPS.values()) if last in names),0)
    p.daily_group=combo(GROUPS,idx)
    p.daily_group.setMinimumWidth(204)
    field(manual_box,'刷什么','选择历练分类。',p.daily_group)
    p.daily_name=ComboBox()
    p.daily_name.setMinimumWidth(204)
    field(manual_box,'目标副本','勾选「按预算清体力」后才会刷本。',p.daily_name,
          warning='首次请手动跑到副本入口，解锁传送点后才能快速移动。')
    p.daily_coffee=toggle(cfg['daily_coffee'],'峰值营业补活跃')
    from affairs import ACTIVITY_CAP
    field(box,'用咖啡工坊补活跃',f'活跃不足 100、精力消耗不足 150 且空闲行程任务未完成时，做一局峰值营业，消耗 10 至 {ACTIVITY_CAP} 点空闲行程。未解锁时跳过。',p.daily_coffee)
    p.daily_food=toggle(cfg['daily_food'],'使用绿色消耗品')
    field(box,'使用绿色消耗品补活跃','活跃不足 100、精力消耗不足 150 且任务为 0/1 时，使用库存最多的绿色消耗品 1 个。',p.daily_food)
    p.daily_exit=toggle(False,'完成后退出')
    field(box,'完成后退出','本次任务完成后关闭游戏、白银之城启动器及相关进程，再退出助手。',p.daily_exit)
    area=card(content)
    area.addWidget(label('历练副本',16,True))
    p.daily_auto_combat=toggle(cfg['daily_auto_combat'],'历练自动战斗')
    form(area,Icon.GAME,'历练自动战斗','跟随「窗口采集 → 后台运行」。关闭此项后由你战斗，结束后助手继续领奖。',p.daily_auto_combat)
    p.daily_tier=combo(TIER,cfg['daily_tier'] if cfg['daily_tier'] in range(7) else 0)
    p.daily_budget=number(30,MAX_BUDGET,cfg['daily_budget'],30,' 点')
    p.daily_budget_preference=p.daily_budget.value()
    p.daily_double=toggle(cfg['daily_double'],'优先双倍')
    form(area,Icon.GAME,'难度','未解锁时停止。',p.daily_tier)
    form(area,Icon.SETTING,'本次体力上限','按余额自动刷整份，不购买或补充体力。',p.daily_budget)
    form(area,Icon.ADD,'优先领双倍','最后只够一份时改领单倍。',p.daily_double)
    area.addWidget(caption('手动启动历练时沿用「自动战斗」的战斗模式、化解和闪避设置。队列和管家不使用测试循环。'))
    p.daily_options=(p.daily_launch,p.daily_estate,p.daily_rewards,p.daily_spend,p.manager_daily_budget,p.daily_coffee,p.daily_food,
                     p.daily_group,p.daily_name,p.daily_tier,p.daily_budget,p.daily_double,p.daily_auto_combat,p.daily_exit)

    def summary(*_,persist=True):
        group=p.daily_group.currentData()
        name=p.daily_name.currentText()
        unit=training_unit(group)
        budget=p.daily_limit()
        if p.daily_spend.isChecked():
            goals=getattr(getattr(p,'suite',None),'run_goals',None)
            if goals and (goals.enabled or goals.needs_recheck):
                text=i18n.translate_event(goals.preview(budget,(group,p.daily_name.currentData())))+' · '+p.daily_tier.currentText()
                unit=30
            else:
                text=i18n.t('{group}  /  {name}  /  {tier}    ·    每份 {unit} 点，按余额最多刷 {budget} 点',
                            group=i18n.t(group),name=name,tier=p.daily_tier.currentText(),unit=unit,budget=budget)
            text+='  ·  '+i18n.t('自动战斗' if p.daily_auto_combat.isChecked() else '手动战斗')
            if budget%unit:text+=i18n.t('，请输入 {unit} 的倍数',unit=unit)
        else:text=i18n.t('已关闭「按预算清体力」，手动启动时跳过历练')
        rewards=p.daily_rewards.isChecked()
        if rewards and p.daily_coffee.isChecked():text+='  ·  '+i18n.t('空闲行程最多 {cap} 点',cap=ACTIVITY_CAP)
        if rewards and p.daily_food.isChecked():text+='  ·  '+i18n.t('绿色消耗品最多 1 个')
        for switch in (p.daily_coffee,p.daily_food):switch.setEnabled(rewards and not p.entering)
        if p.daily_exit.isChecked():text+='  ·  '+i18n.t('完成后退出游戏、启动器和助手')
        if p.manager_daily_budget.isChecked():p.manager_budget_reset=False
        if problem:=p.manager_budget_problem():text+='\n'+i18n.t(problem)
        elif p.manager_daily_budget.isChecked():
            text+='\n'+i18n.t('管家未指定预算时，沿用助手设置，历练上限 {budget} 点',budget=budget)
        else:text+='\n'+i18n.t('管家未指定预算时，历练预算为 0 点')
        area.parentWidget().setVisible(p.daily_spend.isChecked())
        p.daily_fee.setText(text)
        if persist and hasattr(p,'theme_selector'):
            tasks.refresh()
            p.save_config()

    def change_group(*_,initial=False):
        group=p.daily_group.currentData()
        names=GROUPS[group]
        with QSignalBlocker(p.daily_name):
            p.daily_name.clear()
            for name in names:
                p.daily_name.addItem(i18n.t(target_label(name)),userData=name)
            p.daily_name.setCurrentIndex(names.index(last) if initial and last in names else 0)
        i18n.bind_combo_map(p.daily_name, {name: target_label(name) for name in names})
        training_preview(persist=True)

    def training_preview(persist=False):
        group=p.daily_group.currentData()
        goals=getattr(getattr(p,'suite',None),'run_goals',None)
        mixed=bool(goals and goals.enabled)
        manual.setVisible(True)
        unit=30 if mixed else training_unit(group)
        # A 60-point dungeon can use only 180 of a 210-point cap. Switching
        # categories must not turn that rounding into a user preference.
        with QSignalBlocker(p.daily_budget):
            p.daily_budget.setRange(unit,MAX_BUDGET if mixed else budget_limit(group))
            p.daily_budget.setSingleStep(unit)
            p.daily_budget.setValue(max(unit,p.daily_budget_preference//unit*unit))
        summary(persist=persist)
    def edit_budget(value):
        p.daily_budget_preference=value
        summary()
    p.daily_group.currentIndexChanged.connect(change_group)
    p.daily_name.currentIndexChanged.connect(summary)
    p.daily_tier.currentIndexChanged.connect(summary)
    p.daily_budget.valueChanged.connect(edit_budget)
    for option in (p.daily_spend,p.manager_daily_budget,p.daily_rewards,p.daily_launch,p.daily_estate):
        option.toggled.connect(summary)
    for option in (p.daily_auto_combat,p.daily_coffee,p.daily_food,p.daily_double,p.daily_exit):
        option.checkedChanged.connect(summary)
    p.training_preview=training_preview
    change_group(initial=True)

    content.addWidget(caption('可从小月卡、历练、派遣或奖励页接手。接手当前历练时，单份费用相符才按预算领取，下一局刷所选副本。只开「启动并进入游戏」时，回到大世界后结束。'))


def manual_pages(p,cfg):
    daily_page(p,cfg)
    tasks=p.tasks
    def reset_vine():
        p.vine_mode.setCurrentIndex(0)
        p.vine_strategy.setCurrentIndex(list(STRATEGIES).index(DEFAULT_STRATEGY))
        p.vine_claim.setChecked(False)
        p.vine_rounds.setValue(1)
        for w in (p.vine_enter,p.vine_retry):
            w.setChecked(True)
        msg = '等待开始  ·  F8 停止'
        if hasattr(p, 'set_vine_status'):
            p.set_vine_status(msg)
        else:
            p.vine_status.setText(i18n.translate_event(msg))
    p.vine_go=control(RunIcon.PLAY,'自动闯关',lambda:p.start_vine(False),True)
    content=tasks.detail_page('vine',p.vine_go,reset_vine)
    box=tasks.forms['vine']
    p.vine_enter=toggle(cfg['vine_auto_enter'],'自动进入牌桌')
    field(box,'自动进入牌桌','从大世界打开城中动向，经万能事务传送，走近牌桌后按交互键。',p.vine_enter)
    p.vine_enter.checkedChanged.connect(p.save_config)
    p.vine_mode=ComboBox()
    _populate_combo(p.vine_mode, [('重复当前关卡', 'repeat'), ('逐关挑战 · 自动换角色', 'advance')])
    p.vine_mode.setMinimumWidth(204)
    field(box,'挑战模式','可中途接手。重复当前关卡：反复挑战当前角色的当前关卡，不自动换角色；逐关挑战自动往下一难度继续，当前角色 3/3 后自动切下一个角色。',p.vine_mode)
    p.vine_strategy=ComboBox()
    _populate_combo(p.vine_strategy, [(title, strategy) for strategy, title in STRATEGIES.items()])
    if cfg['vine_strategy'] in STRATEGIES:
        p.vine_strategy.setCurrentIndex(list(STRATEGIES).index(cfg['vine_strategy']))
    p.vine_strategy.setMinimumWidth(204)
    field(box,'打牌策略','默认同色优先。高分稳过会模拟补牌，优先达标，再争取拿到回合目标的 120%。孤行成长流买到「孤行之冠」后尝试五张散证，未买到时按综合速通出牌。',p.vine_strategy)
    p.vine_strategy.currentIndexChanged.connect(p.save_config)
    p.vine_rounds=number(0,VinePlan.MAX_ROUNDS,1)
    field(box,'开局次数',f'仅在不领奖时生效，0 表示最多 {VinePlan.MAX_ROUNDS} 局。',p.vine_rounds)
    p.vine_retry=toggle(True,'失败后自动重试')
    field(box,'失败后自动重试','失败后继续挑战原关卡。关闭后首败即停。',p.vine_retry)
    p.vine_claim=toggle(False,'领取奖励')
    field(box,'领取奖励','消耗空闲行程，每份 5 点。按余额自动调整倍数，不足一份时停止。',p.vine_claim)
    p.vine_fee=caption(tr=False)
    content.addWidget(p.vine_fee)
    reminder=label('若多次失败，请前往「内幕交换」购买道具。',13,ink='danger',wrap=True)
    reminder_font=reminder.font()
    reminder_font.setBold(True)
    reminder_font.setUnderline(True)
    reminder.setFont(reminder_font)
    content.addWidget(reminder)
    p.vine_claim.checkedChanged.connect(p.vine_hint)
    p.vine_claim.checkedChanged.connect(lambda:tasks.refresh())
    p.vine_mode.currentIndexChanged.connect(p.vine_hint)
    p.vine_retry.checkedChanged.connect(p.vine_hint)
    p.vine_rounds.valueChanged.connect(p.vine_hint)
    p.vine_hint()
    row=line(content)
    p.vine_status=caption(i18n.t('等待开始  ·  F8 停止'),tr=False)
    p._vine_status_raw='等待开始  ·  F8 停止'
    row.addWidget(p.vine_status,1)
    p.vine_tip=control(Icon.VIEW,'只看建议',lambda:p.start_vine(True))
    row.addWidget(p.vine_tip)
    p.vine_options=(p.vine_enter,p.vine_mode,p.vine_strategy,p.vine_retry,p.vine_rounds,p.vine_claim,p.vine_tip)

    def reset_coffee():
        p.cafe_claim.setChecked(False)
        p.cafe_entry_restore.setChecked(False)
        p.cafe_quick_finish.setChecked(False)
        p.cafe_mode.setCurrentIndex(0)
        p.cafe_reserve.setValue(0)
    p.brew=control(RunIcon.PLAY,'开始制作',p.toggle_coffee,True)
    content=tasks.detail_page('coffee',p.brew,reset_coffee)
    box=tasks.forms['coffee']
    p.cafe_claim=toggle(False,'领取奖励')
    field(box,'领取奖励','关闭后照常制作，不领取奖励，也不消耗空闲行程。',p.cafe_claim)
    p.cafe_mode=ComboBox()
    _populate_combo(p.cafe_mode, [('日常末关 · 理论与实践', 'daily'), ('峰值营业', 'peak')])
    p.cafe_mode.setMinimumWidth(204)
    field(box,'营业模式','可中途接手。先做完当前局，下一局按所选模式开局。',p.cafe_mode)
    p.cafe_reserve=number(0,2**31-1,0,1,' 点')  # QSpinBox native integer range
    field(box,'保留体力','按游戏显示的空闲行程余额领取，支持不同上限。设为 0 时尽量用完。',p.cafe_reserve)
    p.cafe_quick_finish=toggle(cfg['cafe_quick_finish'],'满 5 单快速结算')
    field(box,'满 5 单快速结算（测试）','仅限日常末关。确认完成 5 单后退出经营，按领奖设置处理奖励，不保证三星。',p.cafe_quick_finish)
    p.cafe_quick_finish.checkedChanged.connect(p.save_config)
    p.cafe_entry_restore=toggle(cfg['cafe_entry_restore'],'后台补点后归位')
    field(box,'后台补点后归位','入口、制作或续局漏点时，等鼠标空闲后补点归位。领奖除外。',p.cafe_entry_restore)
    p.cafe_entry_restore.checkedChanged.connect(p.save_config)
    p.fee_hint=caption(tr=False)
    content.addWidget(p.fee_hint)
    p.cafe_claim.checkedChanged.connect(p.cafe_hint)
    p.cafe_claim.checkedChanged.connect(lambda:tasks.refresh())
    p.cafe_mode.currentIndexChanged.connect(p.cafe_hint)
    p.cafe_reserve.valueChanged.connect(p.cafe_hint)
    p.cafe_hint()

def capture(p,cfg):
    stack=page(p,'capture','窗口采集')
    bar=card(stack)
    p.probe_button=control(Icon.CAMERA,'仅识别一次',p.probe,True)
    form(bar,Icon.GAME,'白银之城','建议 16∶9。16∶10 或超宽窗口如有偏差，请切回 16∶9。最小化时暂停采集。',p.probe_button)
    strip=line(stack)
    preview=card(strip)
    p.pic=QLabel()
    i18n.bind_attr(p.pic, 'setText', '点击「仅识别一次」查看游戏画面')
    p.pic.setAlignment(Qt.AlignCenter)
    p.pic.setFixedSize(480,270)
    p.pic.setStyleSheet('background:#101016;color:#abb9c8;border-radius:6px;font:14px "Microsoft YaHei UI"')
    preview.addWidget(p.pic,0,Qt.AlignCenter)
    preview.addWidget(caption('左下角 UID 已打码并标注「UID 已隐藏」；只影响预览，不影响识别。'))
    p.status=caption(i18n.t('已暂停  ·  不发送按键'),tr=False)
    p._status_raw='已暂停  ·  不发送按键'
    p.status.setMaximumWidth(480)
    preview.addWidget(p.status)
    side=card(strip)
    side.parentWidget().setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Preferred)
    background=toggle(cfg['background'],'后台运行')
    p.buttons['background']=background
    background.checkedChanged.connect(p.sync)
    form(side,Icon.VIDEO,'后台运行',widget=background)
    side.addWidget(caption('切出游戏后，各项任务继续向游戏窗口发送消息。请勿最小化游戏。点击顶部窗口栏可关闭鼠标同步。游戏可能忽略后台输入。'))
    p.ocr_result=caption(tr=False)
    p.ocr_result.setTextInteractionFlags(Qt.TextSelectableByMouse)
    p.ocr_result.setAttribute(Qt.WA_TransparentForMouseEvents,False)
    p.ocr_result.hide()
    stack.addWidget(p.ocr_result)
    rule(side)
    side.addWidget(label('当前任务',14,True))
    p.goal=caption(tr=False)
    side.addWidget(p.goal)
    p.capture_health=caption()
    side.addWidget(p.capture_health)
    side.addStretch()
    side.addWidget(control(Icon.HISTORY,'查看日志',lambda:p.switchTo(p.pages['logs'])))
    side.addWidget(control(Icon.SETTING,'任务设置',lambda:p.switchTo(p.pages['tasks'])))


def logs(p):
    stack=page(p,'logs','日志')
    p.task_state=caption(tr=False)
    stack.addWidget(p.task_state)
    p.log_health=caption()
    health_line=line(stack)
    health_line.addWidget(p.log_health,1)
    def review():
        from combat_review import show_review
        show_review(p,p.worker.journal)
    health_line.addWidget(control(Icon.HISTORY,'战斗复盘',review))
    def refresh_health():
        state=p.worker.health.snapshot()
        bg=state['background']
        if not p.worker.live:
            text=i18n.t('战斗监测 · 已暂停')
        elif bg is None:
            text=i18n.t('战斗监测')+' · '+i18n.translate_event(state['attack'])
        else:
            text=(i18n.t('后台' if bg else '前台')+' · '+i18n.translate_event(state['attack'])+
                  ' · '+i18n.t('防御')+' '+i18n.translate_event(state['defense']))
        count=p.worker.clips.count()
        if count:text+=i18n.t(' · 已缓存 {count} 张异常快照',count=count)
        for widget in (p.capture_health,p.log_health):
            if widget.text()!=text:widget.setText(text)
    p.health_timer=QTimer(p)
    i18n.on_change(refresh_health)
    p.health_timer.timeout.connect(refresh_health)
    p.health_timer.start(250)
    refresh_health()
    for name,attr in [('运行记录','events'),('万能事务记录','cafe_log')]:
        box=card(stack)
        entries=ListWidget()
        entries.setMinimumHeight(178)
        entries.setWordWrap(True)
        row=form(box,Icon.HISTORY,name)
        amount=number(1,100,20)
        amount.setMinimumWidth(72)
        i18n.bind_attr(amount, 'setToolTip', '复制最近多少条记录，1-100')
        i18n.bind_attr(amount, 'setAccessibleName', name+' · 复制条数')
        copy=Button('secondary','复制图片',Icon.COPY,
                    lambda checked=False,src=entries,n=amount:copy_log_image(p,src,n.value()),32)
        i18n.bind_attr(copy, 'setToolTip', '把最近记录渲染成图片放进剪贴板，字号 14')
        i18n.bind_attr(copy, 'setAccessibleName', name+' · 复制图片')
        export=Button('secondary','导出诊断包',Icon.DOWNLOAD,lambda checked=False:export_diagnostics(p),32)
        i18n.bind_attr(export, 'setToolTip', '等同于「开发 · 诊断」的导出诊断包')
        i18n.bind_attr(export, 'setAccessibleName', name+' · 导出诊断包')
        row.addWidget(amount)
        row.addWidget(copy)
        row.addWidget(export)
        row.addWidget(control(Icon.BROOM,'清空',entries.clear))
        box.addWidget(entries,1)
        stack.setStretchFactor(box.parentWidget(),1)
        setattr(p,attr,entries)


def log_image(rows,size=14):
    """Render log lines as a flat image so they can be pasted elsewhere."""
    lines=[str(row) for row in rows]
    face=QFont('Microsoft YaHei UI')
    face.setPixelSize(size)
    metrics=QFontMetrics(face)
    padding=16
    width=max([metrics.horizontalAdvance(line) for line in lines] or [240])+padding*2
    width=min(max(width,240),2000)
    height=metrics.height()*len(lines)+padding*2
    picture=QPixmap(width,height)
    picture.fill(QColor('#ffffff'))
    painter=QPainter(picture)
    painter.setFont(face)
    painter.setPen(QColor('#1a1a1a'))
    y=padding+metrics.ascent()
    for line in lines:
        painter.drawText(padding,y,metrics.elidedText(line,Qt.ElideRight,width-padding*2))
        y+=metrics.height()
    painter.end()
    return picture


def _tell(p,message):
    note=getattr(p,'note',None)
    if callable(note):note(message)


def copy_log_image(p,widget,count):
    rows=_log_rows(widget,count)
    if not rows:
        _tell(p,'没有可复制的日志')
        return
    QApplication.clipboard().setPixmap(log_image(rows))
    _tell(p,f'已复制最近 {len(rows)} 条日志到剪贴板')


def _log_rows(widget,count):
    if widget is None:
        return []
    try:
        total=min(widget.count(),count)
        return [widget.item(i).text() for i in range(total)]
    except Exception:
        return []


def export_diagnostics(p):
    tools=getattr(getattr(p,'suite',None),'tools',None)
    if tools is None:
        _tell(p,'诊断工具尚未就绪')
        return
    tools.export_diagnostics()


def settings(p,cfg):
    from preferences_ui import build_settings
    build_settings(p,cfg)
    from about_ui import build_about
    build_about(p,'标准版',VERSION,RELEASES)


def setup(p,cfg):
    setTheme(THEMES[cfg['theme']],save=False)
    setThemeColor('#0078d4',save=False)
    p.build_shell()
    p.versions=label(i18n.t('标准版' if not p.session else p.session)+'  '+VERSION,12,ink='chip',tr=False)
    p.titleBar.hBoxLayout.insertSpacing(5,8)
    p.titleBar.hBoxLayout.insertWidget(6,p.versions,0,Qt.AlignVCenter)
    p.tasks=Tasks(p,cfg)
    p.pages['tasks']=p.tasks
    p.content.addWidget(p.tasks)
    manual_pages(p,cfg)
    trigger_pages(p,cfg)
    p.tasks.filter('all')
    capture(p,cfg)
    logs(p)
    settings(p,cfg)
    from automation_ui import Suite
    p.suite=Suite(p)
    p.training_preview()
    p.build_navigation(p.suite.links)
    p.recolor()
