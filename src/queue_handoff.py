"""Handoff between completed queue tasks. Only operate on verified exit pages."""
from types import SimpleNamespace
import threading
from time import monotonic

import pythoncom

from actions import BasicAttack
import affairs
from combat import active
from daily import Route, Ledger, F2, PASS, wait_observation
import daily_vision as dv
import return_navigation
import hotel_entry
import hotel
from screen import game_identity, locate, read_only
import vine


def _vine_defeat(g, img, reader):
    """An unpaid loss has its own exit, left of retry and the paid reward."""
    if not vine.match(g,'loss'):return
    if vine.match(g,'loss_continue') and not any(vine.match(g,key) for key in
             ('chest','loss_again','loss_reward','retry','claim','received')):
        # Use blank space above the next page's buttons. A late click on
        # the text at (640,666) would otherwise land on Retry.
        return ('vine_stats',(640,594))
    if vine.stage(g)!='lost_options' or vine.match(g,'loss_continue'):return
    # The standard two-button receipt uses a different horizontal position.
    # Locate the actual label and corroborate the word on the left button.
    hit=vine.find(g,'leave',.83,(282,622,533,701))
    if hit and 380<=hit[0]<=460 and 645<=hit[1]<=670:
        rows=reader.words(img,260,625,547,696,.80,2.25)
        if len(rows)==1:
            text,x,y=rows[0]
            if text.strip()=='退出' and abs(x-hit[0])<=12 and abs(y-hit[1])<=9:
                return ('vine_leave',tuple(map(int,hit)))
    return ('vine_review',())


def exit_step(img,reader,previous,skip_coffee,*,layout=None):
    """Return a stable, page-specific instruction; never infer an exit from Esc alone."""
    g=dv.gray(img)
    state=dv.navigation(img)
    if active(img):return
    if state=='world':return ('world',())
    if previous=='coffee':
        screen=affairs.service_screen(g,reader)
        if screen=='claim' and affairs.can_skip_exit(g):
            return ('skip',(414,659)) if skip_coffee is True else ('manual',())
        if screen in ('receipt','failed'):return ('receipt',(470,659))
        if screen in ('daily','peak'):return ('cafe',(1230,42))
        point=dv.cafe_exit_dialog(reader,img,layout)
        if point:return ('leave_cafe',point)
        point=affairs.coffee_skip_prompt(img,g,reader)
        if point:return ('confirm_skip',point) if skip_coffee is True else ('manual',())
    if previous=='vine':
        loss=_vine_defeat(g,img,reader)
        if loss:return loss
        if vine.retry_page(g) or (vine.loss_receipt(g) and vine.match(g,'retry') and vine.match(g,'leave')):
            return ('receipt',(467,659))
        if vine.character_page(g):return ('hero',())
        if all(vine.match(g,k) for k in ('game_title','difficulty','start')):return ('selection',())
    if previous=='daily' and state in ('menu',*F2,*PASS,'plan','estate_city','estate_list'):
        return ('home',())


def return_world(route,previous,skip_coffee,*,allow_login=False,allow_desk=False,skip_vine_loss=False):
    sent=set()
    last_back=None

    def coffee_authorized():
        return (skip_coffee is True and previous=='coffee'
                and getattr(getattr(route,'job',None),'paused',False) is not True)

    def current_step(img):
        return exit_step(img,route.reader,previous,coffee_authorized(),layout=vars(route).get('shape'))

    def vine_close(img):
        target=return_navigation.observe(img,reader=route.reader)
        if target and target[0]=='close':return target[1]

    for _ in range(7):
        def read(img):
            result=current_step(img)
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
            if (not result and 'home' not in sent and not sent.intersection(('vine_stats','vine_leave'))
                    and return_navigation.available(img,reader=route.reader)):
                return ('home',())
        name,point=wait_observation(route,read,'未确认安全出口，等待队列交接',18,key='handoff')
        if name in ('world','account','desk'):return name
        if name=='manual':raise RuntimeError('保留咖啡奖励，请自行处理并回到大世界后继续')
        if name=='vine_review':raise RuntimeError('未核实红藤失败页的退出按钮，已保留奖励，请手动处理')
        if name in ('vine_stats','vine_leave'):
            if skip_vine_loss is not True or previous!='vine':
                raise RuntimeError('已保留红藤失败奖励，请手动处理并回到大世界后继续')
            if name=='vine_stats' and 'vine_leave' in sent:
                raise RuntimeError('红藤结算画面已变化，未重复退出')
            def verify(img,expected=(name,point)):
                if exit_step(img,route.reader,previous,False)==expected:return expected[1]
            sent.add(name)
            route.note('红藤 · 查看失败结算' if name=='vine_stats' else '红藤 · 放弃失败奖励，选择左侧退出')
            # Refresh even if the last OCR read was fast. Never allow a
            # delayed summary click to land on the centre retry button.
            if not verify(route.frame()):raise RuntimeError('红藤结算画面已变化，未继续点击')
            route.click(*point,nav_check=verify)
            continue
        if name=='confirm_skip' and 'skip' not in sent:
            raise RuntimeError('非本次发起的跳过确认，已保留奖励')
        if previous=='coffee' and name in ('skip','confirm_skip','receipt','cafe','leave_cafe'):
            if name in ('skip','confirm_skip') and not coffee_authorized():
                raise RuntimeError('保留咖啡奖励，请自行处理并回到大世界后继续')
            def verify(img,expected=(name,point)):
                if current_step(img)==expected:
                    return expected[1]
            route.coffee_click(point,verify)
            sent.add(name)
            continue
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
    def landed(img):
        result=exit_step(img,route.reader,previous,skip_coffee)
        if result and result[0]=='world':return 'world'
    return wait_observation(route,landed,'等待回到大世界，不重复退出',18,key='return')


def navigate(route,previous,skip_coffee,hotel_target,initial=False,*,resume_transfer=False,verify_combat=False,skip_vine_loss=False):
    state='world'
    if initial:
        def identify(img):
            if hotel.room(dv.gray(img)) or hotel_entry.at_desk(img,route.reader):return 'inside'
            state=dv.navigation(img)
            if state in ('world','menu',*F2,*PASS) and not active(img):return state
            if return_navigation.available(img,state,reader=route.reader):return 'return_ui'
        state=wait_observation(route,identify,'未确认旅馆起点，请打开旅馆或返回大世界',12,key='hotel')
        if state=='inside':return
        if state=='return_ui':
            route.home()
            state='world'
    else:
        if return_world(route,previous,skip_coffee is True and not resume_transfer,
                        allow_desk=bool(hotel_target and resume_transfer),
                        skip_vine_loss=skip_vine_loss)=='desk':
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
        self.recheck_until=0.
        self.h=h
        self.identity=None
        self.resume_transfer=False
        self.verify_combat=False
        self.skip_vine_loss=False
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
            identity=self.identity or (self.h and game_identity(self.h))
            def check():
                if (self.stop.is_set() or not identity or locate()!=self.h or read_only(self.h)
                        or game_identity(self.h)!=identity):
                    raise RuntimeError('游戏窗口或权限已变化，请核对后继续')
            def recheck():
                # Only wait_observation invokes this guard after a stalled
                # read. Allow one more observation (up to 30s) and a UI tick.
                # No status text, input or account switch can refresh it.
                check()
                if not self.account:self.recheck_until=monotonic()+35.
            check()
            job=SimpleNamespace(plan=self.plan,stop=self.stop,attack=BasicAttack(),
                                book=Ledger(self.plan),progress=SimpleNamespace(emit=self.note),
                                handoff_check=recheck,paused=False)
            route=Route(job,self.h)
            try:
                if self.options[0]=='coffee':
                    route.frame_adapter=affairs.coffee_result_frame
                if self.account:
                    from account_switch import switch
                    previous,skip,target,_=self.options
                    skip=skip is True and not self.resume_transfer and not self.account.get('resume')
                    if previous:return_world(route,previous,skip,allow_login=self.account['allow_switch'],
                                             skip_vine_loss=self.skip_vine_loss)
                    check()
                    # After a wait, require the intended account to be visible.
                    # Do not issue logout/login commands based on an old page.
                    account=dict(self.account,allow_switch=False,resume=True) if job.paused else self.account
                    switch(route,**account)
                    check()
                    if target and not self.account['resume']:hotel_entry.travel(route)
                else:navigate(route,*self.options,resume_transfer=self.resume_transfer,
                              verify_combat=self.verify_combat,skip_vine_loss=self.skip_vine_loss)
            finally:route.cam.close()
            check()
            self.verified=not self.stop.is_set()
        except Exception as exc:
            self.error=str(exc) or type(exc).__name__
        finally:
            if initialized:pythoncom.CoUninitialize()
