"""Handoff between completed queue tasks. Only operate on verified exit pages."""
from types import SimpleNamespace
import threading
from time import monotonic

import pythoncom

from actions import BasicAttack
import affairs
from combat import active
from daily import Route, Ledger, F2, PASS
import daily_vision as dv
import return_navigation
import hotel_entry
import hotel
from screen import game_identity, locate, read_only
import vine


def exit_step(img,reader,previous,skip_coffee):
    """Return a stable, page-specific instruction; never infer an exit from Esc alone."""
    g=dv.gray(img)
    state=dv.navigation(img)
    if active(img):return
    if state=='world':return ('world',())
    if previous=='coffee':
        screen=affairs.service_screen(g,reader)
        if screen=='claim' and affairs.can_skip_exit(g):
            return ('skip',(414,659)) if skip_coffee else ('manual',())
        if screen in ('receipt','failed'):return ('receipt',(470,659))
        if screen in ('daily','peak'):return ('cafe',(1230,42))
        if dv.cafe_exit_dialog(reader,img):return ('leave_cafe',(754,427))
        point=affairs.coffee_skip_prompt(img,g,reader)
        if point:return ('confirm_skip',point) if skip_coffee else ('manual',())
    if previous=='vine':
        if vine.retry_page(g) or (vine.loss_receipt(g) and vine.match(g,'retry') and vine.match(g,'leave')):
            return ('receipt',(467,659))
        if vine.character_page(g):return ('hero',())
        if all(vine.match(g,k) for k in ('game_title','difficulty','start')):return ('selection',())
    if previous=='daily' and state in ('menu',*F2,*PASS,'plan','estate_city','estate_list'):
        return ('home',())


def return_world(route,previous,skip_coffee,*,allow_login=False,allow_desk=False):
    sent=set()
    last_back=None

    def vine_close(img):
        target=return_navigation.observe(img,reader=route.reader)
        if target and target[0]=='close':return target[1]

    for _ in range(7):
        def read(img):
            result=exit_step(img,route.reader,previous,skip_coffee)
            if result and result[0] not in sent:return result
            # The first Esc can land during a portrait/level transition.
            # A repeated, stable selection screen may still have a usable X.
            if (previous=='vine' and result and last_back and result[0]==last_back[0]
                    and 'vine_close' not in sent and monotonic()-last_back[1]>=1.5):
                point=vine_close(img)
                if point:return ('vine_close',point)
            # Travel may already have reached the desk before a crash in
            # the gap between the final verified frame and queue dispatch.
            if (allow_desk and not sent and not result and not active(img)
                    and hotel_entry.at_desk(img,route.reader)):
                return ('desk',())
            # A paused switch may already have left the previous task and world.
            # Hand control back without clicking. The switcher must verify again.
            if allow_login and not result:
                from account_switch import observe
                view=observe(img,route.reader)
                if view and view.kind in ('title','signed_out','logout_ready','logout_unselected','login','list','blocked','monthly','monthly_close'):
                    return ('account',view.kind)
            if not result and 'home' not in sent and return_navigation.available(img,reader=route.reader):
                return ('home',())
        name,point=route.stable(read,'未确认安全出口，请返回大世界后继续队列',timeout=18)
        if name in ('world','account','desk'):return name
        if name=='manual':raise RuntimeError('保留咖啡奖励，请自行处理并回到大世界后继续')
        if name=='confirm_skip' and 'skip' not in sent:
            raise RuntimeError('非本次发起的跳过确认，已保留奖励')
        sent.add(name)
        if name=='home':route.home()
        elif name=='vine_close':
            def recheck(img):
                if exit_step(img,route.reader,previous,skip_coffee)==(last_back[0],()):
                    return vine_close(img)
            route.note('红藤 · 返回后仍在选择页，已复核右上角关闭按钮')
            route.click(*point,nav_check=recheck)
        elif point:route.click(*point)
        else:
            route.send('menu')
            if name in ('hero','selection'):last_back=(name,monotonic())
    raise RuntimeError('未返回大世界，停止重复退出')


def navigate(route,previous,skip_coffee,hotel_target,initial=False,*,resume_transfer=False,verify_combat=False):
    state='world'
    if initial:
        def identify(img):
            if hotel.room(dv.gray(img)) or hotel_entry.at_desk(img,route.reader):return 'inside'
            state=dv.navigation(img)
            if state in ('world','menu',*F2,*PASS) and not active(img):return state
            if return_navigation.available(img,state,reader=route.reader):return 'return_ui'
        state=route.stable(identify,'未确认旅馆起点，请打开旅馆或返回大世界',timeout=12)
        if state=='inside':return
        if state=='return_ui':
            route.home()
            state='world'
    else:
        if return_world(route,previous,skip_coffee,allow_desk=bool(hotel_target and resume_transfer))=='desk':
            return
    if hotel_target:
        # Combat settings cannot be verified from the hotel desk or a room.
        if verify_combat:
            if state not in ('world','menu'):route.home()
            route.setup('旅馆')
        hotel_entry.travel(route)


class Handoff:
    def __init__(self,h,previous,skip_coffee,hotel_target,initial,background,cursor_sync,*,mouse_guard=True):
        self.stop=threading.Event()
        self.message='正在核对大世界'
        self.error=''
        self.verified=False
        self.h=h
        self.identity=None
        self.resume_transfer=False
        self.verify_combat=False
        self.options=previous,skip_coffee,hotel_target,initial
        self.account=None
        self.plan=dv.Plan(background=background,cursor_sync=cursor_sync,mouse_guard=mouse_guard,rewards=False,coffee=False,consumable=False)
        self.thread=threading.Thread(target=self.run,name='QueueHandoff',daemon=True)

    def note(self,message):
        self.message=message

    def run(self):
        initialized=False
        try:
            pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
            initialized=True
            if (self.stop.is_set() or not self.h or locate()!=self.h or read_only(self.h)
                    or (self.identity and game_identity(self.h)!=self.identity)):
                raise RuntimeError('游戏窗口或权限已变化，请核对后继续')
            job=SimpleNamespace(plan=self.plan,stop=self.stop,attack=BasicAttack(),
                                book=Ledger(self.plan),progress=SimpleNamespace(emit=self.note))
            route=Route(job,self.h)
            try:
                if self.account:
                    from account_switch import switch
                    previous,skip,target,_=self.options
                    if previous:return_world(route,previous,skip,allow_login=self.account['allow_switch'])
                    switch(route,**self.account)
                    if target and not self.account['resume']:hotel_entry.travel(route)
                else:navigate(route,*self.options,resume_transfer=self.resume_transfer,
                              verify_combat=self.verify_combat)
            finally:route.cam.close()
            self.verified=not self.stop.is_set()
        except Exception as exc:
            self.error=str(exc) or type(exc).__name__
        finally:
            if initialized:pythoncom.CoUninitialize()
