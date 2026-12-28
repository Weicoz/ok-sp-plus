"""About screen with offline release notes and links to component projects."""
from pathlib import Path
from project_paths import ROOT
import re
import i18n
from PySide6.QtCore import Qt,QUrl,QSize
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLabel,QVBoxLayout,QGridLayout,QMessageBox,QHBoxLayout
from qfluentwidgets import CheckBox
import pyappify
from qfluentwidgets import ComboBox,FluentIcon as Icon
from panel_kit import Button,Glyph,label,caption,layout,scroll,surface,rule
from update_ui import MIRROR_URL,notes_text,rollback_target

PROJECTS=(
    ('ok-script','窗口采集','ok-oldking/ok-script'),
    ('sp-auto-coffee','咖啡工坊','Qian0318/sp-auto-coffee'),
    ('silverpalace-auto','红藤秘弈策略参考','Gloaming02/silverpalace-auto'),
    ('OK-WW','任务与界面参考','ok-oldking/ok-wuthering-waves'),
    ('OK-AP','任务调度参考','longer-sausage/ok-ap'),
    ('OK-NTE','设置与交互参考','BnanZ0/ok-nte'),
)


def notes_by_version(path):
    """Only display the local document's bullet points as plain text."""
    try:lines=path.read_text(encoding='utf-8-sig').splitlines()
    except (OSError,UnicodeError):return {}
    entries={}
    tag=None
    for line in lines:
        if line.startswith('## '):
            match=re.match(r'## OK-SP (v\d+\.\d+\.\d+(?:\.dev\d+)?)(?=\s|$)',line)
            tag=match.group(1) if match else None
        elif tag and line.startswith('- '):
            entries.setdefault(tag,[]).append(line[2:].replace('**','').replace('`',''))
    return entries


def build_about(p,edition,version=None,releases=None):
    area=scroll()
    p.pages['about']=area
    p.content.addWidget(area)
    body=layout(area.widget(),margins=(28,20,28,30),gap=12)
    body.setAlignment(Qt.AlignTop)

    def open_link(target):
        if callable(target):
            target=target()
        url=QUrl.fromLocalFile(str(target)) if isinstance(target,Path) else QUrl(target)
        if not QDesktopServices.openUrl(url):
            QMessageBox.information(p,i18n.t('无法打开'),i18n.t('请检查默认浏览器或文件关联。\n')+str(target))

    def link(title,icon,target):
        btn=Button('secondary',title,icon,lambda:open_link(target),32)
        if not callable(target):
            btn.setToolTip(str(target))
        return btn

    def heading(title):
        body.addSpacing(15)
        body.addWidget(label(title,17,True))

    def box(horizontal=False):
        widget=surface()
        body.addWidget(widget)
        return layout(widget,horizontal,(18,15,18,15),12)

    header=box(True)
    if p.brand_icon:
        logo=QLabel()
        logo.setPixmap(p.brand_icon.pixmap(QSize(56,56),p.devicePixelRatioF()))
        header.addWidget(logo)
    else:header.addWidget(Glyph(Icon.GAME,'manual',44))
    brand=QVBoxLayout()
    brand.setSpacing(5)
    brand.addWidget(label('OK-SP',21,True,tr=False))
    edition_label=label('',13,ink='dim',tr=False)
    def update_edition():
        from shiboken6 import isValid
        if not isValid(edition_label):
            return
        ed=i18n.t(edition)
        edition_label.setText((version+'  ·  ' if version else i18n.t('白银之城  ·  '))+ed)
    update_edition()
    p._about_edition_cb=update_edition
    i18n.on_change(p._about_edition_cb)
    brand.addWidget(edition_label)
    header.addLayout(brand)
    header.addSpacing(14)
    if releases:
        repo=releases.removesuffix('/releases')
        header.addWidget(link('GitHub',Icon.GITHUB,repo))
        header.addWidget(link('反馈问题',Icon.FEEDBACK,repo+'/issues/new'))
        def faq_url():
            return repo+('/blob/main/docs/en/faq.md' if i18n.get_language()=='en_US' else '/blob/main/docs/zh-CN/faq.md')
        faq_btn=link('常见问题',Icon.HELP,faq_url)
        faq_btn.setToolTip(faq_url())
        def update_faq_tip():
            from shiboken6 import isValid
            if isValid(faq_btn):
                faq_btn.setToolTip(faq_url())
        p._about_faq_cb=update_faq_tip
        i18n.on_change(p._about_faq_cb)
        header.addWidget(faq_btn)
    header.addWidget(link('使用说明',Icon.DOCUMENT,ROOT/'使用说明.md'))
    header.addStretch()

    if version:
        heading('应用更新')
        details=box()
        tools=QHBoxLayout()
        tools.setSpacing(10)
        details.addLayout(tools)
        tools.addWidget(caption('版本'))
        p.history=ComboBox()
        i18n.bind_attr(p.history, 'setAccessibleName', '选择版本，查看说明、更新或回退')
        p.history.setMinimumWidth(146)
        tools.addWidget(p.history)
        p.update_status=caption(i18n.t('可手动检查正式版更新。'),tr=False)
        p._update_status_raw='可手动检查正式版更新。'
        tools.addWidget(p.update_status,1)
        p.preview_updates=CheckBox('')
        i18n.bind_attr(p.preview_updates, 'setText', '检查测试版本')
        i18n.bind_attr(p.preview_updates, 'setToolTip', '仅影响本次手动检查，启动时仍只检查正式版')
        tools.addWidget(p.preview_updates)
        p.update_button=Button('secondary','检查更新',Icon.SYNC,lambda:p.updates.check(),34)
        tools.addWidget(p.update_button)
        p.install_choice=Button('go','当前版本',Icon.DOWNLOAD,lambda:p.updates.select_version(),34)
        tools.addWidget(p.install_choice)
        entries=notes_by_version(ROOT/'CHANGELOG.md')
        fallback_entries={}
        if version=='开发版':
            fallback_entries[version]='source'
        elif version not in entries and entries:
            latest=next(iter(entries))
            fallback_entries[version]=latest
        p.history_text=label('',13,wrap=True,tr=False)
        p.history_text.setObjectName('changelog_notes')
        p.history_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        p.history_text.setAttribute(Qt.WA_TransparentForMouseEvents,False)
        details.addWidget(p.history_text)
        footer=QHBoxLayout()
        footer.addWidget(caption('选择旧版可通过 GitHub 回退至 v0.2.15 及之后的兼容版本。Mirror酱高速下载需要 CDK。'),1)
        footer.addWidget(link('发布页',Icon.LINK,releases))
        footer.addWidget(link('Mirror酱下载',Icon.LINK,MIRROR_URL))
        details.addLayout(footer)

        def show_notes(*_):
            from shiboken6 import isValid
            if not isValid(p) or not isValid(p.history) or not isValid(p.history_text) or not isValid(p.install_choice):
                return
            tag=p.history.currentData()
            updater=getattr(p,'updates',None)
            remote=updater.available.get(tag) if updater else None
            body_text=notes_text(remote) if remote else ''
            if not body_text:
                if tag in fallback_entries:
                    marker=fallback_entries[tag]
                    if marker=='source':
                        body_text='•  '+i18n.t('当前从源码运行。请在下拉列表中选择要查看的版本。')
                    else:
                        head=i18n.t('当前源码版本 {version} 还没打版本 tag，以下为最新 {latest} 的更新说明：',version=tag,latest=marker)
                        body_text='\n'.join('•  '+i18n.t(s) for s in [head,*entries.get(marker,[])])
                elif tag in entries:
                    body_text='\n'.join('•  '+i18n.t(s) for s in entries.get(tag,[]))
                else:
                    body_text=i18n.t('暂无本地说明，可前往发布页查看。')
            p.history_text.setText(body_text)
            allowed=bool(updater and updater.can_select(tag))
            action='当前版本' if tag==version else '下载更新' if allowed else '仅查看'
            if rollback_target(tag) and updater and updater.packaged:
                action='回退版本' if pyappify.is_package_install() else '启动器管理'
            i18n.bind_attr(p.install_choice, 'setText', action)
            p.install_choice.setEnabled(allowed)
            if hasattr(p,'_update_status_raw'):
                p.update_status.setText(i18n.translate_event(p._update_status_raw))
            dev_idx=p.history.findData(version)
            if version=='开发版' and dev_idx>=0:
                p.history.setItemText(dev_idx,i18n.t(version))

        def refresh_versions(tags=(),selected=None):
            p.history.blockSignals(True)
            p.history.clear()
            for tag in dict.fromkeys([version,*tags,*fallback_entries,*entries]):
                p.history.addItem(i18n.t(tag) if tag=='开发版' else tag,userData=tag)
            p.history.setCurrentIndex(max(0,p.history.findData(selected or version)))
            p.history.blockSignals(False)
            show_notes()
        p.refresh_versions=refresh_versions
        p.history.currentIndexChanged.connect(show_notes)
        p._about_notes_cb=show_notes
        i18n.on_change(p._about_notes_cb)
        refresh_versions()
        previous=getattr(pyappify,'app_starting_version',None)
        if previous and previous!=version and pyappify.is_greater_version(version,previous):
            heading(f'更新成功  {previous} → {version}')
            changes=box()
            notes=pyappify.get_update_notes() or entries.get(version,[])
            changes.addWidget(label('\n'.join(i18n.t(s) for s in notes) or i18n.t('已切换到当前版本。'),13,wrap=True,tr=False))
    else:
        heading('本地版本')
        info=box()
        info.addWidget(caption('当前使用本地构建，功能与配置以本机为准。可在运行日志中查看任务进度。'))

    heading('免责声明')
    warning=box()
    for line in ('OK-SP 免费开源，独立维护，与《白银之城》官方无关。',
                 '游戏禁止第三方辅助、自动挂机和模拟操作，前台和后台运行均有账号受限或封禁风险。',
                 '画面识别错误可能导致误操作或消耗游戏资源。按 F8 可随时停止任务。'):
        warning.addWidget(label(line,13,True,ink='danger',wrap=True))

    heading('相关项目')
    grid=QGridLayout()
    grid.setSpacing(10)
    body.addLayout(grid)
    for i,(title,hint,slug) in enumerate(PROJECTS):
        url='https://github.com/'+slug
        item=surface('inset')
        row=layout(item,True,(16,12,10,12),6)
        text=QVBoxLayout()
        text.setSpacing(3)
        text.addWidget(label(title,14,True,tr=False))
        text.addWidget(label(url.removeprefix('https://'),12,ink='dim',elide=True,tr=False))
        row.addLayout(text,1)
        for icon,desc,target in [(Icon.GITHUB,'源码',url),(Icon.DOWNLOAD,'发布页',url+'/releases')]:
            if icon==Icon.DOWNLOAD and title in ('ok-script','sp-auto-coffee'):continue
            b=link('',icon,target)
            b.setFixedWidth(42)
            i18n.bind_attr(b, 'setAccessibleName', title+' '+desc)
            i18n.bind_attr(b, 'setToolTip', hint+' · '+desc)
            row.addWidget(b)
        grid.addWidget(item,i//2,i%2)
