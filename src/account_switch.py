"""Switch only through the visible saved-login UI in the bound client."""
import monthly_ledger
from server_profile import DEFAULT as DEFAULT_SERVER
import time
import numpy as np

from account_vision import LoginView, detect, read_uid
from combat import active
import daily_vision as dv
import entry
from simple_combat import menu_gear


def power_point(img):
    y=menu_gear(dv.gray(img))
    if not y:return
    b,g,r=img[y-14:y+14,1078:1106].astype(np.int16).transpose(2,0,1)
    if np.count_nonzero((r>b+42)&(r>g+34))>=75:return (1092,y)


def return_dialog(rows):
    def at(label,x,y):
        return sum(t.rstrip('？?')==label and abs(u-x)<24 and abs(v-y)<14 for t,u,v in rows)==1
    if (len(rows)==4 and at('提示',640,277) and at('是否返回登录界面',640,353)
            and at('取消',525,427) and at('确认',754,427)):
        return (754,427)


def observe(img,reader,after_power=False):
    if after_power:
        point=return_dialog(reader.words(img,280,155,1000,560,.80,1.6))
        if point:return LoginView('return',point)
    state=dv.navigation(img)
    if state=='world' and not active(img):
        uid=read_uid(img,reader)
        if uid:return LoginView('world',account=uid)
        return
    if state=='menu':
        point=power_point(img)
        if point:return LoginView('menu',point)
        return
    view=detect(img,reader)
    if view.kind!='unknown':return view
    side=reader.words(img,1185,116,1280,432,.78,2)
    if any(t=='登出' for t,_,_ in side):
        if entry.recognize(img,False,reader).kind=='enter':
            return LoginView('title',(640,509))
    elif any(t=='登入' for t,_,_ in side):
        if any(t=='设置' for t,_,_ in side) and not reader.words(img,385,181,895,531,.75):
            return LoginView('signed_out',(1237,238))
    else:
        cue=entry.recognize(img,False,reader)
        if cue.kind in ('monthly','monthly_close') and cue.point:
            uid=read_uid(img,reader)
            return LoginView(cue.kind,cue.point,uid)


def switch(route,phone,uid,*,allow_switch,monthly=False,resume=False,profile=DEFAULT_SERVER):
    """Require two independent frames for every transition and final UID."""
    if not profile.rotation_allowed:raise RuntimeError("当前区服配置不允许自动轮换账号")
    if resume:
        value=route.stable(lambda img:read_uid(img,route.reader) or None,
                           '续跑前未读到 UID，请回到当前账号可见 UID 的页面',12)
        if value!=uid:raise RuntimeError('续跑账号不符，未退出当前进度，请手动切回')
        return
    sent=set()
    pages=set()
    monthly_at=None
    deadline=time.monotonic()+110
    while time.monotonic()<deadline:
        def read(img):
            view=observe(img,route.reader,'menu' in sent and 'return' not in sent and 'logout_ready' not in sent)
            if not view:return
            if view.kind=='world' and 'world' in sent and 'login' not in sent:return
            if view.kind!='world' and view.kind in sent:return
            if view.kind=='title' and (('signout' in sent and 'login' not in sent) or 'enter' in sent):return
            if view.kind=='list' and (view.incomplete or view.rows in pages):return
            if view.kind=='login' and view.account!=phone and 'expand' in sent and 'list' not in sent:return
            return view
        view=route.stable(read,'未确认切号页面或操作没有生效，请核对登录状态',
                          timeout=70 if 'enter' in sent else 22)
        kind=view.kind
        if kind=='blocked':raise RuntimeError('需要手动登录或验证，请处理后继续')
        if kind=='world' and view.account==uid:
            if monthly_at is not None:monthly_ledger.mark(uid,monthly_at,profile)
            route.note('已核对目标 UID')
            return
        if kind in entry.CARDS and not monthly:raise RuntimeError(entry.MONTHLY_DISABLED)
        if not allow_switch:raise RuntimeError('未能核对本轮账号，已暂停任务')
        if 'login' in sent and kind not in ('world','title','monthly','monthly_close'):
            raise RuntimeError('登录后画面异常，未继续操作')
        if kind=='world':
            if sent:raise RuntimeError('进入游戏后的 UID 与目标不符，未执行任务')
            route.note('返回游戏菜单')
            route.send('menu')
        elif kind=='menu':
            route.note('从菜单返回标题页')
            route.click(*view.point)
        elif kind=='title':
            if 'login' in sent:
                route.note('进入游戏，等待核对 UID')
                route.click(*view.point)
                sent.add('enter')
            elif 'signout' not in sent and 'logout_ready' not in sent:
                route.note('打开标题页的登出选项')
                route.click(1237,285)
                sent.add('signout')
            else:raise RuntimeError('登出未生效，已停止重复操作')
            continue
        elif kind=='list':
            matches=[point for name,point in view.rows if name==phone]
            if len(matches)>1:raise RuntimeError('脱敏号码重复，无法区分账号')
            if matches:
                route.note('选中保存的账号')
                route.click(*matches[0])
                sent.add('list')
            else:
                if view.at_bottom or len(pages)>=12:raise RuntimeError('未找到目标账号，请检查登录记录')
                route.note('向下查找已保存账号')
                pages.add(view.rows)
                route.send('scroll_down',view.scroll)
            continue
        elif kind=='login':
            if view.account!=phone:
                if 'list' in sent:raise RuntimeError('选中的号码未通过复核')
                route.note('展开已保存账号')
                route.click(*view.expand)
                sent.add('expand')
                continue
            route.note('号码已核对，点击一键登录')
            route.click(*view.point)
        elif kind in ('return','logout_unselected','logout_ready','signed_out'):
            route.note({'return':'确认返回标题页','logout_unselected':'选中保留登录记录',
                        'logout_ready':'已核对保留登录记录，退出当前账号','signed_out':'打开登入面板'}[kind])
            route.click(*view.point)
        elif kind in ('monthly','monthly_close'):
            if view.account!=uid:raise RuntimeError('请手动处理月卡并核对当前账号 UID')
            if kind=='monthly' and not monthly_ledger.needs_check(uid,profile):
                raise RuntimeError(entry.MONTHLY_RECORDED)
            route.note('目标 UID 已核对，处理登录月卡')
            route.click(*view.point)
            if monthly_at is None:monthly_at=time.time()
        else:raise RuntimeError('无法确认账号页面')
        sent.add(kind)
    raise RuntimeError('切换账号超时')
