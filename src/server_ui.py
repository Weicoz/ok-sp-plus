"""Per-session profile editor. Reuse session switching to reload the entire task workspace."""
from PySide6.QtCore import QTime
from PySide6.QtWidgets import QDialog, QHBoxLayout, QMessageBox, QTimeEdit
from qfluentwidgets import ComboBox, LineEdit
from panel_kit import Button, caption, colors, label, layout
from server_profile import ServerProfile
from screen import binding
import i18n

DAYS=('周一','周二','周三','周四','周五','周六','周日')


def zone_name(minutes):
    if minutes is None:return i18n.t('跟随电脑')
    hours,rest=divmod(abs(minutes),60)
    return f"UTC{'+' if minutes>=0 else '-'}{hours:02}:{rest:02}"


def summary(profile):
    h,m=divmod(profile.reset,60)
    return i18n.t('{label} · {zone} · 每日 {hour:02}:{minute:02}，{day}同一时间换周',
                  label=profile.label,zone=zone_name(profile.offset),
                  hour=h,minute=m,day=i18n.t(DAYS[profile.weekday]))


class ServerDialog(QDialog):
    def __init__(self,parent,profile):
        super().__init__(parent)
        i18n.bind_attr(self,'setWindowTitle','OK-SP · 区服设置')
        self.setObjectName('serverSettings')
        self.setStyleSheet('#serverSettings {background:'+colors()['canvas']+'}')
        self.setFixedWidth(490)
        body=layout(self,margins=(22,20,22,18),gap=13)
        body.addWidget(label('游戏区服与刷新时间',19,True))
        body.addWidget(caption('每个子会话单独保存。区服名用于区分本地记录，游戏内仍需手动选服。助手语言不改变游戏语言。英文游戏界面仅支持部分场景。'))

        def row(title,widget):
            line=QHBoxLayout()
            line.addWidget(label(title,14),1)
            widget.setFixedWidth(254)
            line.addWidget(widget)
            body.addLayout(line)
            return widget

        self.channel=row('客户端',ComboBox())
        i18n.bind_combo(self.channel,[('国服','cn'),('国际服','global')])
        self.channel.setCurrentIndex(int(profile.international))
        self.server=row('区服名（可选）',LineEdit())
        self.server.setMaxLength(24)
        i18n.bind_attr(self.server,'setPlaceholderText','按游戏内服务器填写')
        self.server.setText(profile.server)
        self.uid=row('日常绑定 UID（可选）',LineEdit())
        i18n.bind_attr(self.uid,'setPlaceholderText','留空不绑定')
        self.uid.setText(profile.uid)
        body.addWidget(caption('绑定后，日常接管和月卡领取前会核对 UID。国际服或已绑定 UID 时，助手不会自动点击「一键登录」或轮换手机号。'))
        self.zone=row('服务器时区',ComboBox())
        self.offsets=[None,*range(-720,841,15)]
        i18n.bind_combo(self.zone,[('跟随电脑' if offset is None else zone_name(offset),offset) for offset in self.offsets])
        self.zone.setCurrentIndex(self.offsets.index(profile.offset))
        self.reset=row('每日刷新',QTimeEdit(QTime(*divmod(profile.reset,60))))
        self.reset.setProperty('automation',True)
        self.reset.setDisplayFormat('HH:mm')
        self.weekday=row('每周刷新',ComboBox())
        i18n.bind_combo(self.weekday,[(day,index) for index,day in enumerate(DAYS)])
        self.weekday.setCurrentIndex(profile.weekday)
        body.addWidget(caption('请按游戏实际刷新时间设置。周本换周后会重新核对剩余次数。计划任务仍按电脑时间启动。'))
        body.addWidget(caption('切换区服或绑定 UID 后会加载独立的队列、方案和培养记录。原数据保留，切回可恢复。'))
        self.error=label('',13,True,ink='danger',wrap=True)
        self.error.hide()
        body.addWidget(self.error)
        buttons=QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(Button('flat','取消',slot=self.reject))
        buttons.addWidget(Button('go','保存并重载助手',slot=self.save))
        body.addLayout(buttons)

    def save(self):
        stamp=self.reset.time()
        try:
            self.profile=ServerProfile('global' if self.channel.currentIndex() else 'cn',
                self.server.text().strip(),self.offsets[self.zone.currentIndex()],
                stamp.hour()*60+stamp.minute(),self.weekday.currentIndex(),self.uid.text().strip())
        except ValueError as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        self.accept()


def edit_profile(p):
    def blocked():
        updates=p.updates
        return (p.suite.running or p.suite.busy() or p.worker.probe or p.config_write_blocked
                or updates.busy() or updates.job or updates.stage or getattr(updates,'check_job',None)
                or getattr(p,'pending_command',False) or p.suite.temporary_plan)
    def unavailable():
        QMessageBox.information(p,i18n.t('区服设置'),i18n.t('请先结束任务、检查或更新，并确认配置可以保存。'))
    if blocked():return unavailable()
    dialog=ServerDialog(p,p.server_profile)
    try:
        if dialog.exec()!=QDialog.Accepted or dialog.profile==p.server_profile:return
        if blocked():return unavailable()
        old=p.server_profile
        p.server_profile=dialog.profile
        p.save_config()
        if p.config_write_blocked or p.config_check:
            p.server_profile=old
            return unavailable()
        p.reload_profile=True
        p.next_session=(p.session,binding())
        if not p.close():
            p.next_session=None
            p.reload_profile=False
            p.server_profile=old
            p.save_config()
    finally:
        dialog.deleteLater()
