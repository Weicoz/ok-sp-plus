"""Standalone 排轴 page: named combo scripts for 自动合轴（测试）.

Each axis is one ``<轴名>.json`` under ``runtime/automation/axes/``; the chosen
one is recorded in ``active.json`` and is what the fight reads. The editor
itself was moved here from ``combat_profiles.py`` so the 角色方案 page only
carries portrait templates and guard/dodge rules.
"""
import i18n
from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import QLineEdit, QWidget
from qfluentwidgets import ComboBox, FluentIcon as Icon

from panel_kit import Button, caption, label, layout, rule, scroll, surface
from role_policy import (DEFAULT_AXIS, EXAMPLES, OPENERS,
                         clean_axis_name, clean_script)


class AxisPage(QWidget):
    """The 排轴 settings page, backed by ``role_policy.Policies``."""

    def __init__(self, policies):
        super().__init__()
        self.policies=policies
        self.policy_rows={}
        self.policy_lines={}
        self.policy_show_all=True
        self._pending_axis=None
        self._build()
        self._poll_policy_file()
        i18n.on_change(self._retranslate)
        self._retranslate()

    def _build(self):
        outer=layout(self,margins=(22,19,22,24),gap=14)
        outer.setAlignment(Qt.AlignTop)
        outer.addWidget(label('排轴',24,True))
        outer.addWidget(caption(
            '「战斗模式」选择「自动合轴（测试）」时按四人头像分别处理，不限定编队，'
            '按「使用中」的轴执行。每行一个出招表，角色上场后按它执行，执行完从头循环；'
            '留空表示该角色只普攻、不切人。完整语法见工作目录「自动合轴说明.md」。'))

        # Axis file management: the row that selects which named axis is active.
        card=surface('inset')
        outer.addWidget(card)
        box=layout(card,margins=(14,12,14,12),gap=10)
        box.addWidget(label('轴文件',15,True))
        box.addWidget(caption(
            '每个轴单独保存为 runtime/automation/axes/<轴名>.json；'
            '可保存多份并命名，同一时刻只有「使用中」的一份供给战斗。'))
        pick=layout(None,True,gap=8)
        box.addLayout(pick)
        pick.addWidget(label('使用中',13,True))
        self.axis_select=ComboBox()
        self.axis_select.setFixedWidth(200)
        pick.addWidget(self.axis_select)
        self.axis_select.currentIndexChanged.connect(self._axis_selected)
        pick.addWidget(Button('secondary','新建',None,self._create_axis,30))
        pick.addWidget(Button('secondary','另存为',None,self._duplicate_axis,30))
        pick.addWidget(Button('secondary','重命名',None,self._rename_axis,30))
        pick.addWidget(Button('secondary','删除',None,self._delete_axis,30))
        pick.addStretch()
        self.axis_status=label('',12,ink='dim',wrap=True)
        box.addWidget(self.axis_status)
        self._fill_axis_names()

        # The editor itself, in a second card.
        policy=surface('inset')
        outer.addWidget(policy)
        eb=layout(policy,margins=(14,12,14,12),gap=10)
        eb.addWidget(label('出招表',15,True))
        help_row=layout(None,True,gap=10)
        eb.addLayout(help_row)
        help_row.addWidget(caption(
            '指令：E(秒) / Q / holdE(秒) / attack(秒) / wait(秒) / switch(1-4) / '
            'l_click / r_click / l_hold(秒) / r_hold(秒) / jump / walk(方向, 秒) / '
            'keydown(键) / keyup(键) / mousedown / mouseup / arc'))
        help_row.addStretch()
        self.policy_example=ComboBox()
        self.policy_example.setFixedWidth(300)
        i18n.bind_combo(self.policy_example,[('查看示例…','')]+[(tip,text) for text,tip in EXAMPLES])
        help_row.addWidget(self.policy_example)
        eb.addWidget(caption(
            '条件：if_(条件, 指令…) 与 until(条件, 指令)。条件可以是 E、Q、'
            'spend(等待秒, 下降百分点, 资源槽名)、full、empty、slot(百分比, 资源槽名)。'
            'full/empty 看反应釜；slot/spend 看在场角色自己的资源槽，未校准角色不能配置资源槽条件。'
            'if_ 可嵌套，最多三层。'))

        rows=surface('inset')
        eb.addWidget(rows)
        grid=layout(rows,margins=(12,10,12,10),gap=6)
        # The starting slot. Its own setting, so it works even with no scripts.
        open_row=layout(None,True,gap=8)
        grid.addLayout(open_row)
        open_row.addWidget(label('初始切人',13,True))
        self.policy_opener=ComboBox()
        self.policy_opener.setFixedWidth(120)
        i18n.bind_combo(self.policy_opener,[(name,slot) for slot,name in OPENERS])
        self.policy_opener.currentIndexChanged.connect(self._opener_changed)
        open_row.addWidget(self.policy_opener)
        open_row.addWidget(caption('开战时先切到这个槽位，再执行入场与各角色出招表'))
        open_row.addStretch()
        rule(grid)
        # The opener script, which runs once before any role script.
        head=layout(None,True,gap=8)
        grid.addLayout(head)
        head.addWidget(label('入场脚本',13,True))
        self.policy_entry=QLineEdit()
        i18n.bind_attr(self.policy_entry,'setPlaceholderText','例如 switch(4) —— 开战时先切到 4 号位，留空则不切')
        self.policy_entry.textEdited.connect(self._entry_edited)
        head.addWidget(self.policy_entry,1)
        self.policy_entry_mark=label('',12,ink='dim')
        self.policy_entry_mark.setFixedWidth(26)
        head.addWidget(self.policy_entry_mark)
        rule(grid)
        # The role table lives in the page's own scroller. A nested ScrollArea
        # would swallow the wheel and stop the whole page from moving, so the
        # rows are added straight to this layout instead.
        table=layout(None,gap=4)
        grid.addLayout(table)
        for rid,row in self.policies.table():
            line=layout(None,True,gap=8)
            table.addLayout(line)
            name=label(row['name'],13,True)
            name.setFixedWidth(112)
            line.addWidget(name)
            tag=label(row['role'],12,ink='dim')
            tag.setFixedWidth(112)
            line.addWidget(tag)
            edit=QLineEdit(row['script'])
            i18n.bind_attr(edit,'setPlaceholderText','留空 = 只普攻')
            edit.textEdited.connect(lambda text,r=rid:self._script_edited(r,text))
            line.addWidget(edit,1)
            mark=label('',12,ink='dim')
            mark.setFixedWidth(26)
            line.addWidget(mark)
            self.policy_rows[rid]=(edit,mark)
            # Every widget the row owns, so it can be hidden as a unit.
            widgets=[line.itemAt(i).widget() for i in range(line.count())]
            self.policy_lines[rid]=[w for w in widgets if w is not None]
        self.policy_status=label('',12,ink='dim',wrap=True)
        eb.addWidget(self.policy_status)

        foot=layout(None,True,gap=10)
        eb.addLayout(foot)
        # Hiding unconfigured roles keeps a long table readable. The filter
        # never hides a row the user is editing, or one with an error.
        self.policy_hide=Button('secondary','只看已配置',None,self._toggle_hide,30)
        i18n.bind_attr(self.policy_hide,'setToolTip','隐藏没有出招表的角色，再点一次显示全部')
        foot.addWidget(self.policy_hide)
        foot.addWidget(Button('secondary','清空全部',None,self._clear_policies,30))
        foot.addWidget(Button('go','保存出招表',Icon.ACCEPT,self._save_policies,30))
        foot.addWidget(Button('secondary','重新读取文件',None,self._reload_policies,30))
        foot.addStretch()
        self.policy_example.currentIndexChanged.connect(self._insert_example)
        # Hand edits to the JSON show up here without restarting the app.
        self.policy_watch=QTimer(self)
        self.policy_watch.setInterval(2000)
        self.policy_watch.timeout.connect(self._poll_policy_file)
        self.policy_watch.start()
        self._fill_policy_widgets()

    # --- axis management ---
    def _axis_names(self):
        names=self.policies.axis_names()
        # A draft can outlive its source file. Never show another file as
        # active while plan() still reads this editor's saved rotation.
        if self.policies.name not in names and (names or self.policies.dirty):
            names.insert(0,self.policies.name)
        return names

    def _fill_axis_names(self):
        names=self._axis_names()
        with QSignalBlocker(self.axis_select):
            self.axis_select.clear()
            for name in names:
                self.axis_select.addItem(i18n.t(name) if name==DEFAULT_AXIS else name,userData=name)
            self.axis_select.setCurrentIndex(self.axis_select.findData(self.policies.name))
        self.axis_select.setEnabled(bool(names))

    def _axis_selected(self,*_):
        name=self.axis_select.currentData()
        if not name or name==self.policies.name:
            return
        error=self.policies.select(name)
        if error:
            i18n.bind_attr(self.axis_status,'setText',error)
            self._fill_axis_names()
            return
        self._fill_policy_widgets()
        i18n.bind_attr(self.axis_status,'setText','已切换至「{name}」，战斗将使用这份轴',name=name)

    def _prompt_name(self,title,default=''):
        from PySide6.QtWidgets import QInputDialog
        text,ok=QInputDialog.getText(self,i18n.t(title),i18n.t('轴名：'),text=default)
        return text if ok else None

    def _create_axis(self,*_):
        text=self._prompt_name('新建轴')
        if text is None:return
        error=self.policies.create(text)
        if error:
            i18n.bind_attr(self.axis_status,'setText',error)
            return
        self._fill_axis_names()
        self._fill_policy_widgets()
        i18n.bind_attr(self.axis_status,'setText','已新建「{name}」并设为使用中',name=clean_axis_name(text)[0])

    def _duplicate_axis(self,*_):
        # A rejected keystroke leaves the last *valid* prefix in Policies.
        # Never turn that prefix into a new active rotation.
        if not self._editing_current_axis() or self._retranslate():return
        source=self._editor_roles
        text=self._prompt_name('另存为',self._editor_axis)
        if text is None or self._editor_roles is not source or not self._sync_draft():return
        error=self.policies.duplicate(text)
        if error:
            i18n.bind_attr(self.axis_status,'setText',error)
            return
        self._fill_axis_names()
        self._fill_policy_widgets()
        i18n.bind_attr(self.axis_status,'setText','已另存为「{name}」并设为使用中',name=clean_axis_name(text)[0])

    def _rename_axis(self,*_):
        if not self._editing_current_axis():return
        source=self._editor_roles
        old=self.policies.name
        text=self._prompt_name('重命名轴',old)
        if text is None or self._editor_roles is not source or not self._editing_current_axis():return
        error=self.policies.rename(old,text)
        if error:
            i18n.bind_attr(self.axis_status,'setText',error)
            return
        # Renaming preserves the draft, including rejected text in the editor.
        self._editor_axis=self.policies.name
        self._fill_axis_names()
        i18n.bind_attr(self.axis_status,'setText','已重命名为「{name}」',name=clean_axis_name(text)[0])
        self._poll_policy_file()

    def _delete_axis(self,*_):
        if not self._editing_current_axis():return
        source=self._editor_roles
        name=self.policies.name
        if name==DEFAULT_AXIS:
            i18n.bind_attr(self.axis_status,'setText','默认轴不能删除')
            return
        from PySide6.QtWidgets import QMessageBox
        if QMessageBox.question(self,i18n.t('删除轴'),i18n.t('确认删除「{name}」？',name=name))!=QMessageBox.Yes:
            return
        if self._editor_roles is not source or not self._editing_current_axis():return
        error=self.policies.delete(name)
        if error:
            i18n.bind_attr(self.axis_status,'setText',error)
            return
        self._fill_axis_names()
        self._fill_policy_widgets()
        i18n.bind_attr(self.axis_status,'setText','已删除「{name}」，已切换至「{active}」',
                       name=name,active=self.policies.name)

    # --- the editor ---
    def _poll_policy_file(self):
        changed=self.policies.reload_if_changed()
        current=self.policies.name
        names=self._axis_names()
        if names!=self._shown_names() or (names and current!=self.axis_select.currentData()):
            self._fill_axis_names()
        other=self.policies.active_name() if self.policies.dirty else current
        if self.policies.issue:
            self._pending_axis=None
            i18n.bind_attr(self.axis_status,'setText',self.policies.issue)
        elif other!=current:
            self._pending_axis=other
            self._show_pending_axis()
        elif changed or not self._same_source():
            # plan() may already have reloaded the selection before our timer.
            self._fill_policy_widgets()
            i18n.bind_attr(self.axis_status,'setText','检测到文件被外部修改，已重新读取')
        elif self._pending_axis is not None:
            self._pending_axis=None
            i18n.bind_attr(self.axis_status,'setText','')

    def _show_pending_axis(self):
        def display(name):
            return i18n.t(name) if name==DEFAULT_AXIS else name
        i18n.bind_attr(self.axis_status,'setText',
            '外部已切换至「{other}」。当前仍使用「{current}」的已保存脚本，保存草稿或重新读取后切换。',
            other=display(self._pending_axis),current=display(self.policies.name))

    def _shown_names(self):
        return [self.axis_select.itemData(i) for i in range(self.axis_select.count())]

    def _reload_policies(self,*_):
        if not self.policies.load():
            i18n.bind_attr(self.axis_status,'setText',self.policies.issue)
            return
        i18n.bind_attr(self.axis_status,'setText','')
        self._fill_axis_names()
        self._fill_policy_widgets()
        i18n.bind_attr(self.policy_status,'setText','已重新读取文件')

    def _fill_policy_widgets(self):
        self._editor_axis=self.policies.name
        # Policies.load replaces the table even on same-name reloads. Edits
        # and saves mutate it in place, so they should never reset the fields.
        self._editor_roles=self.policies.roles
        self._pending_axis=None
        i18n.bind_attr(self.policy_status,'setText','')
        with QSignalBlocker(self.policy_entry):
            self.policy_entry.setText(self.policies.entry)
        self.policy_entry_mark.setText('')
        self.policy_entry_mark.setToolTip('')
        self.policy_entry_mark.setStyleSheet('')
        with QSignalBlocker(self.policy_opener):
            self.policy_opener.setCurrentIndex(
                max(0,self.policy_opener.findData(self.policies.opener)))
        for rid,row in self.policies.table():
            widgets=self.policy_rows.get(rid)
            if widgets is None:
                continue
            edit,mark=widgets
            with QSignalBlocker(edit):
                edit.setText(row['script'])
            mark.setText('')
            mark.setToolTip('')
            mark.setStyleSheet('')
        self._retranslate()
        self._filter_policy_rows()

    def _retranslate(self):
        # Never refill an editor on a language change: it may contain unsaved
        # invalid input. Only its validation marker and tooltip are localized.
        for i in range(self.axis_select.count()):
            if self.axis_select.itemData(i)==DEFAULT_AXIS:
                self.axis_select.setItemText(i,i18n.t(DEFAULT_AXIS))
        if self._pending_axis is not None:
            self._show_pending_axis()
        errors=[]
        for rid,(edit,mark) in [(None,(self.policy_entry,self.policy_entry_mark)),*self.policy_rows.items()]:
            error=clean_script(edit.text(),rid=rid)[1]
            mark.setText('!' if error else '')
            mark.setStyleSheet('color:#d9534f' if error else '')
            mark.setToolTip(i18n.translate_event(error) if error else '')
            if error:
                name=i18n.t(self.policies.roles[rid]['name'] if rid else '入场脚本')
                errors.append(name+' · '+i18n.translate_event(error))
        if errors:
            i18n.bind_attr(self.policy_status,'setText',' · '.join(errors[:2]))
        return errors

    def _toggle_hide(self,*_):
        self.policy_show_all=not self.policy_show_all
        i18n.bind_attr(self.policy_hide,'setText','显示全部' if self.policy_show_all else '只看已配置')
        self._filter_policy_rows()

    def _filter_policy_rows(self):
        """Hide rows with nothing configured, keeping the ones being edited.

        A row stays visible when it has a script, when the user has typed in it
        without saving, or when it shows a validation error, so the filter can
        never hide work in progress.
        """
        show_all=getattr(self,'policy_show_all',False)
        for rid,widgets in getattr(self,'policy_lines',{}).items():
            edit,mark=self.policy_rows[rid]
            configured=bool((edit.text() or '').strip())
            invalid=bool(mark.text())
            visible=show_all or configured or invalid
            for w in widgets:
                w.setVisible(visible)

    def _opener_changed(self,*_):
        if not self._editing_current_axis():return
        slot=self.policy_opener.currentData()
        self.policies.set_opener(slot)
        i18n.bind_attr(self.policy_status,'setText',
            '初始切人已修改，点「保存出招表」写入文件' if slot
            else '初始切人：不切，点「保存出招表」写入文件')

    def _entry_edited(self,text):
        if not self._editing_current_axis():return
        self._draft_edited(self.policies.set_entry(text))

    def _script_edited(self,rid,text):
        if not self._editing_current_axis():return
        self._draft_edited(self.policies.set_script(rid,text))

    def _draft_edited(self,error):
        if error and not self.policies.dirty:
            # Even a first, invalid paste is an unsaved edit. Keep the current
            # opener in the draft so plan() and the timer both defer reloads.
            self.policies.set_opener(self.policy_opener.currentData())
        if not self._retranslate():
            i18n.bind_attr(self.policy_status,'setText','已修改，点「保存出招表」写入文件')

    def _insert_example(self,*_):
        text=self.policy_example.currentData()
        self.policy_example.setCurrentIndex(0)
        if not text:
            return
        i18n.bind_attr(self.policy_status,'setText','示例：{script}',script=text)

    def _same_source(self):
        return self._editor_axis==self.policies.name and self._editor_roles is self.policies.roles

    def _editing_current_axis(self):
        if not self._same_source():
            self._poll_policy_file()
            return False
        return True

    def _sync_draft(self):
        if not self._editing_current_axis() or self._retranslate():return False
        if self.policy_opener.currentData()!=self.policies.opener:
            self.policies.set_opener(self.policy_opener.currentData())
        if self.policy_entry.text().strip()!=self.policies.entry:
            self.policies.set_entry(self.policy_entry.text())
        for rid,(edit,mark) in self.policy_rows.items():
            if edit.text().strip()!=self.policies.roles[rid]['script']:
                self.policies.set_script(rid,edit.text())
        return True

    def _save_policies(self,*_):
        if not self._sync_draft():return
        ok=self.policies.save()
        i18n.bind_attr(self.policy_status,'setText',
                       '已保存至「{name}」，下次启动助手任务生效' if ok else '保存失败，请检查文件状态',
                       name=self.policies.name)
        self._poll_policy_file()
        self._filter_policy_rows()

    def _clear_policies(self,*_):
        from PySide6.QtWidgets import QMessageBox
        if not self._editing_current_axis():return
        source=self._editor_roles
        if QMessageBox.question(self,i18n.t('清空全部'),i18n.t('确认清空当前轴的所有出招表？'))!=QMessageBox.Yes:
            return
        if self._editor_roles is not source or not self._editing_current_axis():return
        ok=self.policies.clear()
        self.policy_entry.clear()
        self.policy_entry_mark.setText('')
        for rid,(edit,mark) in self.policy_rows.items():
            edit.clear()
            mark.setText('')
            mark.setToolTip('')
            mark.setStyleSheet('')
        i18n.bind_attr(self.policy_status,'setText','已清空全部出招表' if ok else '清空失败，请检查文件状态')
        self._poll_policy_file()
        self._filter_policy_rows()
