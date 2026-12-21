"""Window-scoped daily route. No arbitrary popup confirmation and no stamina refills."""
import re
import time
import cv2
from actions import BasicAttack, down, perform, background_input, background_combat
from combat import Guard, active
from affairs import service_screen
import daily_vision as dv
import daily_roam as roam
from viewport import Viewport, game_frame, task_frame
from entry import Entry, Cue, READY, PERMISSION, focus, owner, CARDS
from screen import Capture, CaptureUnavailable, StaleFrame, is_game, locate, read_only, w
from simple_combat import Setup, verified_this_run, remember_verified
from vision import Vision, Seen

clock=time.monotonic
F2=('roam','training','todo')
EVENTS=('events','first','opening')
PASS=('pass_tasks','pass_track')
START_PAGES={
    'world':'大世界','menu':'游戏菜单','todo':'待办事项','roam':'城中漫游','training':'历练列表',
    'plan':'阶段计划','pass_tasks':'侦探行令纪事','pass_track':'侦探行令行录','pass_up':'行令升级',
    'events':'城中大事','first':'城中大事','opening':'城中大事','got':'已获得',
    'estate_city':'城市地产','estate_list':'协助总览','estate_report':'协助报告','estate_team':'协助编队',
    'settings':'游戏设置','combat':'战斗设置','bag':'消耗品背包','map':'副本地图','detail':'历练详情',
    'party':'周本搭档','battle':'历练战斗','loot':'历练奖励点','weekly_loot':'周本奖励点',
    'claim':'历练领取页','result':'历练结算','cafe_menu':'咖啡营业菜单','cafe_exit':'退出咖啡工坊','pin':'思维图钉传送提示',
}
IN_PROGRESS=('party','battle','loot','weekly_loot','claim')


def start_stage(img,reader,plan):
    """Shared by the login watcher and the fresh two-frame check before acting."""
    state=dv.navigation(img)
    if not state:state=dv.pass_state(img,reader,'') or ''
    if plan.budget and state in ('','world'):
        if dv.weekly_complete(img):return 'weekly_loot'
        if active(img):return 'battle'
        if dv.prompt(img,'take') or (state=='world' and dv.marker(img)):return 'loot'
        if not state and plan.group=='重案回顾' and (dv.weekly_start(reader,img) or dv.weekly_no_reward(reader,img)):
            return 'party'
    if not state and service_screen(dv.gray(img)) in ('daily','peak'):return 'cafe_menu'
    if not state and dv.cafe_exit_dialog(reader,img):return 'cafe_exit'
    if state in ('','map') and plan.budget and dv.pin_dialog(reader,img):return 'pin'
    if state=='map':
        return state if plan.budget and dv.travel(reader,img,plan) else ''
    if state in ('claim','detail') and not plan.budget:return ''
    if state in ('estate_report','estate_team') and not plan.estate:return ''
    if not state and dv.has(dv.gray(img),'home') and roam.in_bag(img,reader):return 'bag'
    return state if state in START_PAGES else ''



def stable_detail(route,reason,wanted=0):
    evidence={}
    def read(img):
        info=dv.detail(route.reader,img,evidence)
        if info and wanted and info[0]==route.plan.name and info[1]!=wanted:
            evidence['wait']=f'仍显示{dv.TIER[info[1]]}，请核对{dv.TIER[wanted]}是否解锁'
            return None
        return info
    try:
        return route.stable(read,reason)
    except RuntimeError as exc:
        if str(exc)!=reason or not evidence:raise
        raise RuntimeError(reason+' · '+evidence['wait']) from exc


REWARD_UNSAFE=re.compile(
    r'需要手动|请手动|一键登录|手动登录|账号登录|验证码|月卡自动处理已关闭|协议|'
    r'仅可识别|权限较高|权限不足|相同权限|请先打开游戏|请先进入游戏大世界|未找到可见|'
    r'发现多个游戏窗口|多个游戏进程|窗口已变化|至少\s*1280|客户端已关闭|未找到官方启动器|'
    r'连续重试|已暂停|中止')


def safe_reward_text(text):
    return REWARD_UNSAFE.sub('状态异常',str(text))[:120]


def merge_reward_details(*parts):
    merged=[]
    for part in parts:
        for token in str(part).split('；'):
            token=token.strip()
            if token and token not in merged:merged.append(token)
    return '；'.join(merged)


class Ledger:
    """A payment in flight blocks all further payments, including after a timeout."""
    REWARD_STATUS={'claimed':'已领','no_red_dot':'无红点','capped':'本周经验已满',
                   'skipped':'跳过','failed':'失败','not_checked':'未检查','closed':'已关闭'}
    def __init__(self,plan):
        self.plan=plan
        self.limit=plan.budget
        self.confirmed=0
        self.leisure=0
        self.pending=0
        self.remaining=None
        self.pass_capped=False
        self.weekly_trial=False
        self.rewards={}
        self.pass_clicked=set()

    @property
    def left(self):
        return 0 if self.weekly_trial else self.limit-self.confirmed-self.pending

    def cap_to_balance(self,available):
        # Freeze the number of whole claims before travel. Regeneration cannot add a run.
        unit=self.plan.unit
        self.limit=min(self.limit,self.confirmed+available//unit*unit)

    def choice(self,b):
        if self.pending or not b or b.unit!=self.plan.unit:
            raise RuntimeError('历练费用不符或上一笔尚未确认')
        if self.remaining is not None and not self.remaining<=b.available<=self.remaining+3:
            raise RuntimeError('当前体力与上次结算预期不符，请核对')
        return b.choose(self.left,self.plan.double)

    def reserve(self,b):
        choice=self.choice(b)
        if not choice or choice!=b.selected:
            raise RuntimeError('余额不足或领取倍率不符，未确认领取')
        self.pending=b.unit*choice
        self.remaining=b.available-self.pending

    def settle(self,result):
        if not self.pending or result!=(self.plan.unit,self.pending//self.plan.unit):
            raise RuntimeError('结算费用或倍率不符，请手动核对')
        self.confirmed+=self.pending
        self.pending=0
        return min(self.left,self.remaining)>=self.plan.unit

    def summary(self):
        if not self.plan.budget:msg='未勾选清体力'
        elif not self.limit:msg='体力不足一份，已跳过历练'
        else:msg=f'历练 {self.confirmed}/{self.limit} 点'
        if self.leisure:msg+=f' · 咖啡 {self.leisure} 点空闲行程'
        if self.weekly_trial:msg+=' · 周本次数已用完，本场无奖励'
        if self.pending:msg+=f' · {self.pending} 点待核对，勿重复领'
        detail=self.reward_detail()
        if detail:msg+=' · '+detail
        return msg

    def reward(self,item,status,detail=''):
        old=self.rewards.get(item)
        if old:
            old_status=old['status']
            if status in ('no_red_dot','skipped','not_checked') and old_status in (
                    'claimed','capped','failed'):
                return
            if status=='no_red_dot' and old_status=='skipped':return
            if status=='failed' and old_status!='failed':
                prefix=old.get('detail') or self.REWARD_STATUS.get(old_status,old_status)
                detail=f'{prefix}；之后失败：{detail}' if detail else f'{prefix}；之后失败'
            elif status=='claimed' and old_status=='claimed':
                detail=merge_reward_details(old.get('detail',''),detail)
            elif status=='capped' and old_status=='claimed':
                status='claimed'
                detail=merge_reward_details(old.get('detail',''),'本周经验已满')
            elif status=='claimed' and old_status=='capped':
                detail=merge_reward_details(old.get('detail',''),detail)
        self.rewards[item]={'status':status,'detail':safe_reward_text(detail) if detail else ''}

    def reward_detail(self):
        if not self.rewards:return ''
        parts=[]
        for item,info in self.rewards.items():
            label=self.REWARD_STATUS.get(info['status'],info['status'])
            detail=info.get('detail') or ''
            parts.append(f'{item}={label}({detail})' if detail else f'{item}={label}')
        return '领奖明细['+'; '.join(parts)+']'


class MovementBlocked(RuntimeError):
    """No further movement until another frame confirms the destination."""


class PageRecognitionError(RuntimeError):
    """The expected page stayed unrecognized after bounded fresh-frame waits."""


def reward_failure(exc):
    """Short controlled failure text that cannot change CLI exit classification."""
    if isinstance(exc,PageRecognitionError):return '页面未识别'
    if isinstance(exc,(StaleFrame,CaptureUnavailable)):return '画面等待超时'
    text=str(exc)
    if '一键收取' in text or '红点' in text:return '未确认一键收取'
    if '重复点击' in text or '重复领' in text:return '领取状态未确认'
    if '结算' in text:return '结算未确认'
    if '活跃' in text:return '活跃状态未确认'
    if '页面' in text:return '页面状态未确认'
    if '窗口' in text or '权限' in text:return '画面状态异常'
    return '步骤异常'


class RewardApproach:
    """One dungeon fight. Turn first and re-check after every short step."""
    def __init__(self,weekly=False):
        self.weekly=weekly
        self.scan_right=True
        self.prior=None
        self.moves=self.turns=self.scans=0
        self.missing_since=None
        self.settle_until=0
        self.pending=0
        self.turn_origin=None
        self.static_turns=0
        self.strafe=False
        self.orb_seen=False
        self.back_steps=0
        self.recent_maps=[]
        self.blocked=0
        self.detour=[]
        self.detours=0

    def bypass(self,route,img,behind):
        """Detect a wall or a short left/right loop from the minimap."""
        tile=cv2.cvtColor(img[60:130,91:161],cv2.COLOR_BGR2GRAY)
        tile[22:48,22:48]=0  # exclude the rotating player marker
        if not self.detour:
            repeated=any(cv2.absdiff(tile,prior).mean()<3.5 for prior in self.recent_maps)
            self.recent_maps=(self.recent_maps+[tile])[-5:]
            self.blocked=self.blocked+1 if repeated else 0
            if self.blocked<3:return False
            if self.detours>=2:raise RuntimeError('奖励点附近仍有障碍，已停止移动')
            side='left' if not self.detours else 'right'
            self.detours+=1
            self.blocked=0
            self.recent_maps.clear()
            # Step away from the wall, then re-evaluate the target after sidestepping.
            self.detour=['near' if behind else 'back']+[side]*3
            route.note('历练 · 奖励点附近移动受阻，尝试绕行')
        route.send(self.detour[0],delay=.26)
        self.detour.pop(0)
        return True

    def step(self,route,img,elapsed):
        if elapsed>65:raise RuntimeError('未能靠近历练奖励点')
        try:
            return self.approach(route,img,elapsed)
        except MovementBlocked:
            self.prior=None
            self.pending=0
            route.note('历练 · 转向或移动受阻，等待游戏窗口和按键空闲后重新定位')
            route.wait(.45)
            return False

    def approach(self,route,img,elapsed):
        previous=self.prior
        self.prior=None
        if self.weekly and (not dv.weekly_complete(img) or dv.navigation(img)):
            self.missing_since=None
            self.pending=0
            route.wait(.12)
            return False
        if dv.prompt(img,'take'):
            self.pending=0
            if previous=='take':
                route.note('历练 · 已确认 F 领取奖励，核对体力和倍率')
                route.send('F')
                return True
            self.prior='take'
            self.settle_until=elapsed+.65
        elif elapsed<self.settle_until:
            # A prompt can flicker while the character brakes. No more steps
            # or turns until it settles. F still needs two consecutive hits.
            self.pending=0
            pass
        elif self.weekly or dv.navigation(img) in ('world',''):
            # A post-fight HUD can briefly fail the world template while the
            # white reward marker is still visible. Allow that unknown frame
            # to prove itself through the marker instead of freezing.
            pos=dv.weekly_marker(img) if self.weekly else dv.marker(img)
            if not pos:
                self.detour.clear()
                self.recent_maps.clear()
                self.blocked=0
                if self.missing_since is None:self.missing_since=elapsed
                # Ignore brief occlusions. Reacquire after walking as well as
                # after combat, but never walk on an old position.
                pause=.5 if self.weekly else 2.4
                if elapsed>3 and elapsed-self.missing_since>=pause and self.scans<42:
                    if not self.scans:route.note('历练 · 战斗结束，转动视角寻找白色奖励点')
                    self.scans+=1
                    # Keep turning past the character if the hat obscures the loop.
                    if self.scan_right:route.send('turn_right',(1040,180),.19)
                    else:route.send('turn_left',(240,180),.19)
                    return False
            else:
                self.missing_since=None
                stable=(isinstance(previous,tuple) and abs(previous[0]-pos[0])<60
                        and abs(previous[1]-pos[1])<50)
                if not stable:self.pending+=1
                # The marker animates slightly while turning. After two
                # position-reading frames without the strict pair, act on the
                # latest reading instead of freezing forever on prior checks.
                if stable or self.pending>=2:
                    self.pending=0
                    self.scans=0  # reset the search budget for either mode
                    self.scan_right=pos[0]>640
                    if not (self.moves or self.turns or self.back_steps):
                        route.note('历练 · 已找到白色奖励点，正在靠近')
                    background=route.plan.background is True and w.GetForegroundWindow()!=route.h
                    if background and not self.weekly:
                        if not self.orb_seen and img is not None:
                            orb=dv.weekly_marker(img)
                            if orb and abs(orb[0]-pos[0])<100 and orb[1]>=pos[1]:
                                self.orb_seen=True
                        # A clamped top arrow can also refer to an object
                        # behind the camera. Back up until the loop is visible.
                        behind=pos[1]>410 or (not self.orb_seen and pos[1]<=140 and abs(pos[0]-640)<190)
                        if (self.strafe or self.back_steps) and self.bypass(route,img,behind):return False
                        if behind:
                            if self.back_steps>=18:raise RuntimeError('未能靠近身后的奖励点')
                            self.back_steps+=1
                            route.send('back',delay=.26)
                            return False
                    if abs(pos[0]-640)>(48 if self.weekly else 86):
                        if self.turns>=96:raise RuntimeError('未能对准奖励点，已停止转向')
                        self.turns+=1
                        if background:
                            if self.turn_origin and abs(pos[0]-self.turn_origin[0])<9 and abs(pos[1]-self.turn_origin[1])<9:
                                self.static_turns+=1
                            else:self.static_turns=0
                            self.turn_origin=pos
                            if not self.strafe and self.static_turns>=3:
                                self.strafe=True
                                route.note('历练 · 后台镜头未转动，按奖励标记侧移对准')
                            if self.strafe:
                                if self.turns>=36:raise RuntimeError('侧移未能靠近奖励点，已停止移动')
                                route.send('left' if pos[0]<640 else 'right',pos,.32)
                                return False
                        route.send('turn_left' if pos[0]<640 else 'turn_right',pos,.12)
                    else:
                        self.turn_origin=None
                        if self.moves>=28:raise RuntimeError('未能靠近奖励点，已停止移动')
                        self.moves+=1
                        # The badge sticks to the top of the HUD arc at close
                        # range. A long stride here can cross the entire F zone.
                        if pos[1]<=135 or self.moves>2:
                            route.send('near',delay=.25)
                        else:
                            route.send('walk',delay=.17)
                    return False
                self.prior=pos
        route.wait(.10)
        return False


class Route:
    def __init__(self,job,h):
        self.job=job
        self.plan=job.plan
        self.book=job.book
        monthly=getattr(job,'monthly_card_status',None)
        if monthly:self.book.reward('小月卡',monthly[0],monthly[1])
        else:self.book.reward('小月卡','not_checked','从日常页面接手，未经过小月卡提示')
        self.stop=job.stop
        self.attack=job.attack
        self.h=h
        self.identity=owner(h)
        self.reader=Vision()
        self.cam=Capture()
        self.epoch=0
        self.free=0
        self.follow_pin=False
        self.at_detail=False
        self.note=job.progress.emit
        self.shape=None
        self.stamp=0

    def valid(self,allow_background=None):
        if allow_background is None:allow_background=self.plan.background
        return (not self.stop.is_set() and not down(0x77) and is_game(self.h)
                and owner(self.h)==self.identity and (allow_background or w.GetForegroundWindow()==self.h)
                and not w.IsIconic(self.h))

    def wait(self,seconds):
        if down(0x77) or self.stop.wait(seconds):
            self.stop.set()
            raise RuntimeError('已停止日常')

    def frame(self,allow_background=None):
        # A focus change while grabbing invalidates this frame, not the job.
        stale_since=None
        while True:
            if not self.valid(allow_background):
                self.wait_focus(allow_background)
            foreground=w.GetForegroundWindow()==self.h
            try:
                raw=self.cam.grab(self.h)
            except (StaleFrame, CaptureUnavailable) as exc:
                self.attack.release()
                if not self.valid(allow_background):raise
                if stale_since is None:
                    self.epoch+=1
                    stale_since=clock()
                    if isinstance(exc,StaleFrame):
                        self.note('历练画面暂停 · 已松开按键，等待新画面')
                    else:
                        self.note('采集画面暂时不可用 · 等待新画面')
                if clock()-stale_since>6:raise
                self.wait(.15)
                continue
            if foreground!=(w.GetForegroundWindow()==self.h):
                self.attack.release()
                self.epoch+=1
                self.wait(.05)
                continue
            self.stamp=clock()
            layout=Viewport.detect(raw)
            if self.shape is not None and self.shape!=layout:
                self.attack.release()
                self.epoch+=1
            self.shape=layout
            img=task_frame(layout.frame(raw))
            if self.valid(allow_background):return img
            self.wait_focus(allow_background)

    def refresh_capture(self):
        """Drop a degraded capture session once so the next frame starts fresh."""
        cam=getattr(self,'cam',None)
        if cam is not None:
            try:cam.close()
            except Exception:pass
        self.wait(.35)

    def wait_focus(self,allow_background):
        if not self.valid(allow_background):
            self.attack.release()
            self.epoch+=1
            self.note('日常暂停 · 请还原游戏窗口' if w.IsIconic(self.h) else '日常暂停 · 请切回游戏窗口')
            limit=clock()+90
            while not self.valid(allow_background):
                self.wait(.12)
                if clock()>limit or not w.IsWindow(self.h) or owner(self.h)!=self.identity:
                    raise RuntimeError('游戏窗口变化或长时间未返回')
            self.wait(.35)
            self.note('已回到游戏 · 重新识别')

    def stable(self,read,reason,timeout=7):
        # Independent captures, including a new OCR reading before a debit.
        previous=None
        epoch=self.epoch
        started=clock()
        end=started+timeout
        hard_end=started+timeout+min(timeout,8)
        extensions=0
        while True:
            now=clock()
            if now>=end or now>=hard_end:break
            img=self.frame()
            if self.epoch!=epoch:
                previous=None
                epoch=self.epoch
                if extensions<1:
                    extensions+=1
                    end=min(clock()+timeout,hard_end)
            value=read(img)
            key=(value,self.shape,self.epoch)
            if value is not None and key==previous and self.valid() and clock()-self.stamp<1.1:
                return value
            previous=key
            self.wait(.13)
        raise RuntimeError(reason)

    def page(self,*names,timeout=9,starting=False):
        pass_tabs=any(name in PASS for name in names)
        seen={'state':''}
        def check(img):
            s=start_stage(img,self.reader,self.plan) if starting else dv.navigation(img)
            if not s and pass_tabs and not starting:
                s=dv.pass_state(img,getattr(self,'reader',None),'') or ''
            if s:seen['state']=s
            return s if s in names else None
        try:
            return self.stable(check,'未识别到预期页面，已停止操作',timeout)
        except RuntimeError as exc:
            if str(exc)!='未识别到预期页面，已停止操作':raise
            cam=getattr(self,'cam',None)
            backend=getattr(cam,'method','') or '未知'
            raise PageRecognitionError(
                '未识别到预期页面，已停止操作 · 期望 '+ ' / '.join(names) +
                ' · 最近识别 '+(seen['state'] or '未知')+' · 采集 '+backend) from exc

    def send(self,move,point=(),delay=.56):
        seen=Seen('每日任务',move,tuple(2*v for v in point))
        bg=w.GetForegroundWindow()!=self.h
        if bg and not self.plan.background:
            raise RuntimeError('仅前台输入 · 游戏已切至后台，已取消本次操作')
        cfg=dict(prepare_combat=True,daily_nav=True,weekly_nav=self.plan.group=='重案回顾',background=bg,
                 cursor_sync=self.plan.cursor_sync,allow_covered_input=self.plan.background)
        if bg and cfg['weekly_nav'] and move=='click' and self.book.weekly_trial:
            shape=self.shape
            check={(754,427):dv.weekly_no_reward,(1143,659):dv.weekly_start,
                   (127,657):dv.weekly_exit,(754,426):dv.weekly_exit}.get(point)
            def same_prompt():
                img=self.frame()
                return self.shape==shape and check(self.reader,img)==point
            if check:cfg['weekly_confirm']=same_prompt
        dispatch=background_input if bg else perform
        if clock()-self.stamp>1.1 or not dispatch(self.h,move,seen,cfg,self.valid,self.shape):
            if move in ('turn_left','turn_right','walk','near','left','right','back'):
                raise MovementBlocked('移动未完成，请检查游戏窗口和手动按键')
            raise RuntimeError('输入未完成，请检查窗口、手动按键和权限')
        if delay:self.wait(delay)

    def click(self,x,y):
        self.send('click',(x,y))

    def home(self,timeout=14):
        def read(img):
            state=dv.navigation(img)
            if not state:state=dv.pass_state(img,self.reader,'')
            if state in ('world','menu'):return state
            if state=='estate_city':return 'home'  # estate_page already checked the home icon
            if state in (*EVENTS,*F2,*PASS,'plan','estate_list') and dv.has(dv.gray(img),'home'):return 'home'
        state=self.stable(read,'未找到返回大世界按钮',timeout)
        if state=='home':
            self.click(1182,41)
            state=self.page('world','menu',timeout=min(16,timeout))
        if state=='menu':
            self.send('menu')
            self.page('world',timeout=min(16,timeout))

    def leave_detail(self):
        """Back out of the weekly detail page after its Confirm screen."""
        refreshed=False
        def read(img):
            state=dv.navigation(img)
            if state in ('world','menu','detail',*F2):return state
            if not state and self.book.weekly_trial and dv.weekly_returned_to_detail(self.reader,img,self.plan.name):
                return 'detail'
        for _ in range(4):
            state=read(self.frame())
            if not state:
                # After a loading screen the fallback HDR capture can stay dim
                # even when we are already in the world. Never toggle Esc blindly.
                if not refreshed and self.cam.method=='WGC HDR':
                    self.cam.close()
                    refreshed=True
                    self.wait(.35)
                state=self.stable(read,'周本退出后未确认所在页面，已停止按键',15)
            if state=='world':return
            if state=='menu':
                self.send('menu')
                self.page('world')
                return
            self.send('menu')
            self.wait(.45)
        self.home()

    def menu(self,key):
        if self.page('world','menu')=='world':
            self.send('menu')
            self.page('menu')
        point=self.stable(lambda a:dv.menu_point(a,key,self.reader),'游戏菜单未显示目标入口')
        self.click(*point)
        self.wait(.45)

    def todo(self,target):
        state=self.page('world','menu',*F2)
        if state=='menu':
            point=self.stable(lambda a:dv.menu_point(a,'f2',self.reader),'游戏菜单未显示待办事项')
            self.click(*point)
        elif state=='world':self.send('todo')
        if state not in F2:
            self.wait(.46)
            state=self.page(*F2)
        if target=='training':
            self.open_training()
        elif state!=target:
            self.click(244,160)
            self.wait(.37)
            self.page(target)

    def open_training(self):
        if not self.valid():raise RuntimeError('历练 · 游戏窗口已变化')
        def read(img):
            if self.valid():return dv.training_tab(self.reader,img)
        point=self.stable(read,'历练 · 未确认顶部「历练」标签或副本列表')
        for attempt in range(2):
            if not point:break
            self.note('历练 · '+('再次点击' if attempt else '点击')+'顶部「历练」')
            self.send('click',point,1.35)
            after=self.stable(read,'历练 · 点击后未确认副本列表，请检查游戏画面')
            if after and max(abs(a-b) for a,b in zip(point,after))>5:
                raise RuntimeError('历练 · 标签位置变化，已停止重复点击')
            point=after
        if point:raise RuntimeError('历练 · 点击后仍停在待办事项，未能打开副本列表')
        self.note('历练 · 已进入副本列表，核对体力和所选分类')

    def received(self,source):
        # Character animation can show a transient copy of the event page.
        self.page('got',timeout=23)
        self.click(640,661)
        self.page(source)
        self.free+=1

    def estate(self,initial='world'):
        self.note('一键派遣 · 检查协助总览')
        if initial not in dv.ESTATE:
            self.menu('estate')
        sent=set()
        started=False
        collected=False
        for _ in range(12):
            def read(img):
                action=dv.estate_action(img,self.reader,'collect' in sent,
                                        'income' in sent and 'open' not in sent,started)
                if not action or action[0] in sent:return None
                # After dispatch, the only accepted transition is an active
                # countdown with 召回. Do not issue another team or repeat.
                if started and action[0] not in ('busy','verify'):return None
                return action
            op,x,y=self.stable(read,'一键派遣 · 未确认协助画面，未重复派遣或召回',timeout=15)
            if op=='open' and 'income' in sent:
                self.note('一键派遣 · 已检查左上角收益，继续右侧协助')
                if 'income_close' in sent:self.free+=1
            if 'collect' in sent and not collected and op in ('dismiss','offer','repeat','busy'):
                collected=True
                self.free+=1
            if op=='busy':
                self.note('一键派遣 · '+('派遣成功，已确认进行中' if started else '队伍正在协助，跳过'))
                self.home()
                return
            if op=='manual':
                if dv.navigation(self.frame())=='estate_list':
                    self.note('一键派遣 · 没有可确认的免费操作，跳过')
                    self.home()
                    return
                raise RuntimeError('一键派遣 · 需要手动确认角色或奖励，已暂停')
            labels={'income':'领取左上角地产收益','income_close':'关闭地产收益页',
                    'open':'打开右侧协助总览','collect':'领取已完成的协助奖励','dismiss':'关闭奖励页',
                    'offer':'打开空闲协助','pick1':'选择第一位可用角色','pick2':'选择第二位可用角色',
                    'begin':'确认两名角色，开始 12 小时协助','repeat':'使用游戏内的一键协助或派遣按钮',
                    'verify':'返回协助总览核对派遣状态'}
            if op not in labels or (op=='repeat' and 'offer' in sent):
                raise RuntimeError('一键派遣 · 协助页面发生变化，已暂停')
            self.note('一键派遣 · '+labels[op])
            sent.add(op)
            started=started or op in ('begin','repeat')
            delay=.14 if op.startswith('pick') else .9 if op=='income' else .38
            self.send('click',(x,y),delay)
        raise RuntimeError('一键派遣 · 未能确认派遣结果')

    def stages(self):
        self.note('日常奖励 · 阶段计划')
        self.menu('plan')
        self.page('plan')
        seen=set()
        for _ in range(6):
            pt=self.stable(dv.stage_reward,'阶段计划状态不稳定')
            if not pt or pt in seen:break
            seen.add(pt)
            self.click(*pt)
            self.received('plan')
            self.book.reward('阶段计划','claimed',f'已领 {len(seen)} 项')
        if seen:self.book.reward('阶段计划','claimed',f'已领 {len(seen)} 项')
        else:self.book.reward('阶段计划','no_red_dot')
        self.home()

    def pass_page(self,tab):
        # Page artwork can appear while tab switching is still disabled.
        for _ in range(2):
            if self.page(*PASS,timeout=8)==tab:break
            self.click(593 if tab=='pass_tasks' else 532,43)
            self.wait(.40)
        self.page(tab,timeout=6)
        return self.stable(lambda img:dv.pass_reward(img,tab,self.reader),'侦探行令有红点，但未确认「一键收取」，请手动查看')

    def close_capped_pass(self):
        self.book.pass_capped=True
        self.book.reward('侦探行令·纪事','capped','已达本周经验上限')
        self.book.reward('侦探行令·行录','skipped','纪事已达本周上限')
        self.note('大月卡 · 已达本周经验上限，关闭侦探行令')
        self.home()
        self.book.rewards.pop('侦探行令',None)

    def pass_finish(self,tab):
        # 纪事 can grant experience directly or show a level-up overlay.
        # 行录 can show 已获得. Never confirm a purchase or a choice dialog.
        for _ in range(3):
            state=self.page(*PASS,'pass_up','got',timeout=11)
            if state=='got':
                self.click(640,661)
            elif state=='pass_up':
                self.wait(1.2)
                if self.page(*PASS,'pass_up','got')=='pass_up':
                    self.click(640,555)
            else:
                if state==tab:
                    def settled(img):
                        status=dv.pass_reward(img,tab,self.reader)
                        if status in ((),dv.PASS_CAPPED):return status
                    if self.stable(settled,'侦探行令领取状态未刷新，不再重复点击',5)==dv.PASS_CAPPED:
                        return dv.PASS_CAPPED
                elif tab!='pass_tasks':
                    raise RuntimeError('行录页面已变化，请手动核对')
                self.free+=1
                return
        raise RuntimeError('侦探行令结算未结束')

    def battle_pass(self):
        self.book.rewards.pop('侦探行令',None)
        if self.book.pass_capped:return
        for attempt in range(2):
            if self.book.pass_capped:
                self.book.rewards.pop('侦探行令',None)
                return
            self.note('大月卡 · 侦探行令 · 核对纪事' if not attempt else
                      '大月卡 · 侦探行令 · 刷新画面后重试核对纪事')
            current='侦探行令'
            clicked=False
            try:
                self.menu('pass')
                for tab in PASS:
                    if self.book.pass_capped:
                        self.book.rewards.pop('侦探行令',None)
                        return
                    label='侦探行令·纪事' if tab=='pass_tasks' else '侦探行令·行录'
                    current=label
                    if tab=='pass_track':self.note('大月卡 · 侦探行令 · 核对行录等级奖励')
                    point=self.pass_page(tab)
                    if point==dv.PASS_CAPPED:
                        self.book.reward(label,'capped','已达本周经验上限')
                        return self.close_capped_pass()
                    if point:
                        if tab in self.book.pass_clicked:
                            self.book.reward(label,'failed','领取状态待确认，已停止重复点击')
                            raise RuntimeError('侦探行令领取状态未确认，已停止重复点击')
                        clicked=True
                        self.book.pass_clicked.add(tab)
                        self.click(*point)
                        if self.pass_finish(tab)==dv.PASS_CAPPED:
                            self.book.reward(label,'capped','已达本周经验上限')
                            return self.close_capped_pass()
                        self.book.reward(label,'claimed','已点「一键收取」')
                    else:
                        self.book.reward(label,'no_red_dot')
                self.home()
                self.book.rewards.pop('侦探行令',None)
                return
            except Exception as exc:
                retryable=isinstance(exc,(PageRecognitionError,StaleFrame,CaptureUnavailable))
                if retryable and not attempt and not clicked and not self.book.pass_capped:
                    self.note('侦探行令页面未识别，刷新画面后重试一次')
                    self.refresh_capture()
                    try:
                        state=self.page(*PASS,timeout=4)
                    except (PageRecognitionError, StaleFrame, CaptureUnavailable):
                        state=''
                    if state:
                        try:self.home(timeout=5)
                        except (PageRecognitionError, StaleFrame, CaptureUnavailable):pass
                    continue
                if self.book.pass_capped:
                    self.book.reward('侦探行令','failed',reward_failure(exc))
                else:
                    self.book.reward(current,'failed',reward_failure(exc))
                raise

    def collect_tiers(self):
        # Individual completed tasks award the points that unlock the gifts.
        # The next row slides into the same slot. Never click an unchanged title.
        done=set()
        tasks=[]
        def finish(tiers,full=False):
            detail=[]
            if tiers:detail.append('活跃 '+','.join(str(v) for v in sorted(tiers))+' 点')
            if tasks:detail.append('任务 '+','.join(tasks))
            if full:detail.append('已领至 100 点')
            if tasks or tiers:self.book.reward('城中漫游','claimed','；'.join(detail))
            else:self.book.reward('城中漫游','no_red_dot','当前无可领活跃档位')
            return full
        for _ in range(12):
            def read(img):
                task=roam.finished_task(img,self.reader)
                return None if task and task[0] in done else task
            row=self.stable(read,'未确认城中漫游任务进度，未重复领取')
            if not row:break
            name,x,y=row
            done.add(name)
            self.note('城中漫游 · 领取活跃 · '+name)
            self.click(x,y)
            tasks.append(name)
            self.wait(.38)
        seen=set()
        for _ in range(5):
            step=self.stable(dv.activity_step,'未能确认活跃奖励')
            if step=='complete':return finish(seen,True)
            if not step:return finish(seen)
            level,x,y=step
            if level in seen:raise RuntimeError('活跃奖励状态未刷新')
            seen.add(level)
            self.note(f'领取 {level} 点活跃奖励')
            self.click(x,y)
            self.received('roam')
            self.stable(lambda a:True if dv.collected(a,level) else None,'未见活跃档位领取标记')
            finish(seen)
            if level==100:return finish(seen,True)
        return finish(seen)

    def gifts(self):
        # Confirmed payouts are a lower bound even if the activity list lags.
        short=self.book.confirmed<dv.ENERGY_TARGET
        coffee=short and self.plan.coffee
        item=short and self.plan.consumable
        # At most one attempt per resource. Re-read activity after each change.
        for _ in range(3):
            self.note('日常活跃 · 城中漫游')
            self.todo('roam')
            full=self.collect_tiers()
            action=roam.next_task(self,coffee,item) if not full and (coffee or item) else ''
            if action=='item':
                item=False
                roam.use_food(self)
                continue
            self.home()
            if action=='coffee':
                coffee=False
                self.note('城中漫游 · 精力未满 150，峰值营业限一局、10 点空闲行程')
                if not self.valid():raise RuntimeError('游戏窗口变化，已取消咖啡')
                self.book.leisure=roam.run_coffee(self)
                if self.page('world','cafe_exit',timeout=20,starting=True)=='cafe_exit':
                    self.click(754,427)
                    self.page('world',timeout=60)
                continue
            self.note('100 点档已领' if full else '已检查当前可领档位，不等待活跃增长')
            return full

    def setup(self):
        if verified_this_run():
            self.note('历练 · 本次运行已核对简化模式，跳过重复检测')
            return
        self.note('历练 · 核对简化模式和战斗辅助')
        setup=Setup()
        # The native setup verifier normally expects the expanded F1/Esc bar.
        def needs_menu(img):
            state=dv.navigation(img)
            if state in ('settings','combat','menu'):return False
            if state=='world':return dv.compact(img)
        if self.stable(needs_menu,'未能确认大世界或战斗设置页'):
            self.send('menu')
            self.page('menu')
        end=clock()+46
        while clock()<end:
            frame=self.frame()
            step=setup.observe(frame,clock())
            if setup.ready:
                remember_verified()
                self.page('world')
                self.note('历练 · 已退出战斗设置，确认回到大世界')
                return
            if step and setup.propose(self.frame())==step:
                self.note('历练 · '+step.label)
                self.send(step.action,(step.x,step.y) if step.x else (),0)
                setup.record(step,clock())
            self.wait(.12)
        raise RuntimeError('未能核对自动战斗设置')

    def select(self):
        plan=self.plan
        self.note(f'历练 · {plan.group} / {dv.target_label(plan.name)} · 预算 {plan.budget} 点')
        def at_gate(img):
            if dv.navigation(img)!='world':return False
            if dv.prompt(img,'open'):return True
            return 'clock' if dv.clock_in_front(img) else False
        here=self.stable(at_gate,'未能核对当前位置')
        for step in range(3):
            if here!='clock':break
            if not step:self.note('历练 · 已识别历练入口（摆钟或沙漏），靠近并等待 F 开启历练')
            self.send('near',delay=.30)
            here=self.stable(at_gate,'未能重新定位历练入口')
        if here is True:
            self.note('历练 · 已在入口，先核对当前副本')
            self.send('F')
            name,_,fee,available=stable_detail(self,'无法确认入口对应的副本')
            if name==plan.name and fee==plan.unit and available is not None:
                self.book.cap_to_balance(available)
                if self.book.left:
                    self.at_detail=True
                    return True
                self.note('体力不足一份，跳过历练')
                self.send('menu')
                self.page('world')
                return False
            self.note('历练 · 当前入口与所选副本不同，返回历练列表')
            self.send('menu')
            self.page('world')
        self.todo('training')
        def read_list(img):
            return dv.training_choice(self.reader,img,plan.group,plan.name,plan.unit)
        try:
            pt,available=self.stable(read_list,'分类或当前体力无法核对')
        except RuntimeError:
            try:
                self.note('历练 · 未核对分类/体力：'+
                          dv.training_diagnostics(self.reader,self.frame()))
            except Exception:
                pass
            raise
        self.book.cap_to_balance(available)
        if not self.book.left:
            self.note('体力不足一份，跳过历练')
            self.home()
            return False
        self.note(f'历练 · 当前 {available} 点，本次计划消耗 {self.book.limit} 点')
        if pt:self.click(*pt)
        for index in range(6):
            def read_card(img):
                if dv.scene(img)=='training':return dv.destination(self.reader,img,plan.name) or ()
            target=self.stable(read_card,'副本列表未稳定')
            if target:break
            if index==5:raise RuntimeError(f'没有找到可前往的「{plan.name}」，请检查解锁状态')
            self.send('scroll_down',(935,411))
        self.click(*target)
        evidence={}
        def destination(img):
            # 重案回顾 can open the tier selector directly, without a map.
            if plan.group=='重案回顾' and dv.scene(img)=='detail':
                info=dv.detail(self.reader,img,evidence)
                if info and info[0]==plan.name and info[2]==plan.unit and info[3] is not None:
                    return 'detail',info
                if info:evidence['wait']='当前副本或单份消耗与设置不符'
                return None
            evidence.clear()
            return dv.travel(self.reader,img,plan)
        reason='未确认副本详情或地图上的副本名、费用和前往按钮'
        try:dest=self.stable(destination,reason)
        except RuntimeError as exc:
            if str(exc)!=reason or not evidence:raise
            raise RuntimeError('历练难度页未通过核对 · '+evidence['wait']) from exc
        if dest[0]=='detail':
            self.at_detail=True
            self.note(f'历练 · 已直接打开「{plan.name}」，核对难度和余额')
            return True
        action='快速移动' if dest==(1087,658) else '前往'
        self.note(f'历练 · 已核对{plan.name}，每份 {plan.unit} 点，点击{action}')
        self.click(*dest)
        if dest==(994,659):
            self.confirm_pin()
            self.follow_pin=True
        return True

    def confirm_pin(self):
        point=self.stable(lambda a:dv.pin_dialog(self.reader,a),'未确认快速移动到最近思维图钉的提示')
        self.note('历练 · 快速移动到最近的思维图钉并追踪目标')
        self.click(*point)

    def approach_wolf(self):
        self.note('历练 · 从思维图钉跟随狼头标记，等待开启历练')
        def read(img):
            if dv.prompt(img,'open') or dv.clock_in_front(img):return 'open'
            return dv.wolf_target(img,self.plan)
        # Stop on lost tracking or lack of progress. Never follow a quest distance.
        best=None
        stuck=turns=detours=moves=0
        for step in range(130):
            target=self.stable(read,'狼头标记消失，未找到开启历练提示',60 if not step else 5)
            if target=='open':return
            hud,mini=target
            distance=dv.wolf_distance(self.reader,self.frame(),hud)
            if mini:
                dx,dy=mini[0]-126,95-mini[1]
                radius=(dx*dx+dy*dy)**.5
            if hud:
                x,y=hud
            elif dy>0:
                x,y=640+int(520*dx/max(radius,1)),300
            else:raise RuntimeError('狼头标记不在前方，已停止移动')
            if abs(x-640)>78:
                if turns>=48:raise RuntimeError('未能对准狼头标记，已停止转向')
                turns+=1
                self.send('turn_right' if x>640 else 'turn_left',(x,y),.16)
                continue
            if distance is not None and (best is None or abs(distance-best)<=15) and (best is None or distance<best):
                best=distance
                stuck=0
                if moves%4==0:self.note(f'历练 · 狼王的狩猎 · 距离 {best} 米')
            # The pin is behind a fenced garden. The badge stays at the
            # minimap rim even while approaching, so check its printed metres.
            if stuck>=3 and detours<3 and best is not None and best>25 and distance==best and hud:
                detours+=1
                self.note(f'历练 · 距离 {best} 米没有缩短，尝试右侧绕行 {detours}/3')
                for _ in range(11):
                    img=self.frame()
                    if dv.prompt(img,'open'):return
                    if not dv.wolf_target(img,self.plan):break
                    self.send('right',delay=.06)
                stuck=0
                continue
            if stuck>=6 or moves>=74:raise RuntimeError('与狼头标记的距离没有缩短，已停止移动')
            stuck+=1
            moves+=1
            far=(distance is not None and distance>5) or (distance is None and mini and radius>18)
            self.send('walk' if far else 'near',delay=.23)
        raise RuntimeError('未到达狼王的狩猎入口，已停止移动')

    def enter(self,verified=None):
        plan=self.plan
        if not self.at_detail:
            self.open_gate()
            verified=None
        for attempt in range(2):
            if attempt or verified is None:
                verified=stable_detail(self,'无法确认历练和难度',plan.tier if attempt else 0)
            name,rank,fee,available=verified
            if name!=plan.name or fee!=plan.unit or available is None:
                raise RuntimeError('副本或消耗不符，请核对')
            if available<fee:raise RuntimeError('体力不足，未进本')
            if plan.tier in (0,rank):
                self.note(f'进入 {name} · {dv.TIER[rank]} · 现有 {available} 点')
                self.click(1110,660)
                if plan.group=='重案回顾':self.weekly_party()
                return
            if not attempt:
                self.note(f'历练 · {name} · 从{dv.TIER[rank]}切换到{dv.TIER[plan.tier]}')
                # Weekly instances have a remaining-attempts line above the tiers.
                top=116 if plan.group=='重案回顾' else 95
                self.click(106,top+54*(plan.tier-1))
        raise RuntimeError('指定难度未解锁或切换失败，未进本')

    def weekly_party(self):
        def read(a):
            return dv.weekly_start(self.reader,a) or dv.weekly_no_reward(self.reader,a)
        for attempt in range(3):
            point=self.stable(read,'未确认周本搭档和开始战斗按钮',20)
            if point!=(754,427):break
            if attempt==2:raise RuntimeError('周本无奖励提示未关闭，已停止重复确认')
            self.note('重案回顾 · 本周奖励次数已满，确认进入，仅挑战一场，不领奖')
            self.book.weekly_trial=True
            self.click(*point)
            self.wait(.85)
        self.note('重案回顾 · 沿用当前编队，开始战斗')
        self.click(*point)

    def open_gate(self):
        plan=self.plan
        missing='没有找到对应的历练入口'
        if self.follow_pin and plan.name!='狼王的狩猎':
            self.note(f'历练 · 仅传送到附近的思维图钉，请手动跑到「{plan.name}」入口解锁快速移动')
            missing=f'未找到「{plan.name}」入口，请手动跑到入口解锁快速移动后重试'
        else:
            self.note('历练 · 等待传送和入口提示')
            if self.follow_pin:self.approach_wolf()
        def entrance(img):
            if dv.prompt(img,'open'):return 'open'
            if dv.clock_in_front(img):return 'clock'
            if 0<attempt<=2 and dv.gate_glow(img):return 'clock'
            if dv.scene(img) in ('world',''):
                loc=dv.gate(self.reader,img,plan)
                if loc:return loc[0]//40
        for attempt in range(8):
            gate=self.stable(entrance,missing,60 if not attempt else 6)
            if gate=='open':
                self.send('F')
                break
            if gate=='clock':
                self.send('walk' if attempt==1 else 'near',delay=.24)
                continue
            if not 11<=gate<=20:raise RuntimeError('历练入口偏离视野，请手动靠近')
            if not attempt:self.note('历练 · 已找到目标入口，靠近并检查 F 开启历练')
            self.send('walk' if not attempt else 'near',delay=.22)
        else:raise RuntimeError('未出现「F 开启历练」，已停止移动')

    def battle(self,resume=''):
        auto=self.plan.auto_combat
        if not resume:
            self.note('历练 · 等待战斗界面，自动战斗已开启' if auto else '历练 · 请手动战斗，结束后将继续领奖')
        if auto:self.attack.end_battle()
        guard=Guard() if auto else None
        cfg=dict(auto_combat=auto,background=self.plan.background,
                 combat_background=self.plan.combat_background,guard=self.plan.guard,dodge=self.plan.dodge)
        permit=background_combat(cfg)
        def allowed():
            return permit and self.valid(True) and w.GetForegroundWindow()!=self.h
        previous_bg=False
        reported_hold=False
        weekly=self.plan.group=='重案回顾'
        started=clock()
        end=started+(690 if weekly else 270)
        # The initial HUD was already confirmed twice. The fight can finish
        # while the entry camera hands off to this route.
        seen=2 if resume else 0
        last=started if resume else 0
        if resume:weekly=self.book.weekly_trial or resume=='weekly_loot'
        reward=RewardApproach(weekly)
        epoch=self.epoch
        while clock()<end:
            img=self.frame(permit) if auto else self.frame()
            now=clock()
            if self.epoch!=epoch:
                epoch=self.epoch
                if guard:guard.reset()
                reported_hold=False
                reward=RewardApproach(weekly)
                last=now
            bg=permit and w.GetForegroundWindow()!=self.h
            if previous_bg!=bg:
                previous_bg=bg
                reported_hold=False
                self.attack.release()
                guard.reset()
                reward.prior=None
                self.note('历练 · 后台战斗' if bg else '历练 · 已切回前台')
                continue
            cue=guard.observe(img,now,prompts_only=True) if auto else None
            fighting=cue is not None if auto else active(img)
            if fighting:
                seen+=1
                last=now
                reward.prior=None
                if seen==2:self.note('历练 · 自动战斗中 · 简化模式' if auto else '历练 · 手动战斗中')
                if not auto:
                    self.wait(.12)
                    continue
                status,point,move=cue
                assists=getattr(getattr(self,'job',None),'assists',None)
                if move in ('guard','dodge') and assists and not assists.allow(img,move,self.plan.guard,self.plan.dodge):
                    move=''
                valid=allowed if bg else self.valid
                if clock()-self.stamp<.16:
                    holding=self.attack.update(self.h,bg,valid,self.shape,cfg)
                    if bg and holding and not reported_hold:
                        reported_hold=True
                        self.note('历练 · 已向后台游戏窗口发送普攻长按')
                    if move in ('guard','dodge') and getattr(self.plan,move) and clock()-self.stamp<.16:
                        dispatch=background_input if bg else perform
                        sent=dispatch(self.h,move,Seen(status,move,point),dict(cfg,holding_attack=holding),valid,self.shape)
                        self.note('历练 · '+status+(' · 已发送' if sent else ' · 输入忙，跳过本次'))
                else:self.attack.release()
                self.wait(.033)
                continue
            # Simplified mode hides the entire HUD during ultimate animations.
            # Never start an attack here or carry it onto a known page.
            if (auto and seen>=2 and not (weekly and dv.weekly_complete(img))
                    and not dv.navigation(img) and not dv.prompt(img,'take')
                    and clock()-self.stamp<.16
                    and self.attack.sustain(self.h,bg,allowed if bg else self.valid,self.shape,cfg)):
                self.wait(.05)
                continue
            self.attack.release()
            if weekly and self.book.weekly_trial and dv.weekly_complete(img):
                # The completion HUD may flash before the boss death cinematic.
                self.wait(3)
                self.stable(lambda a:True if dv.weekly_complete(a) else None,'未确认周本挑战完成',35)
                return
            if resume:
                if dv.scene(img)=='claim':return
                if not reward.weekly and dv.weekly_complete(img):reward=RewardApproach(True)
            if seen<2:
                if now>started+45:raise RuntimeError('未进入战斗，已停止')
                self.wait(.12)
                continue
            if reward.step(self,img,now-last):return
        raise RuntimeError('历练战斗超时')

    def leave_weekly_trial(self):
        self.note('重案回顾 · 无奖励挑战完成，退出副本')
        self.send('menu',delay=1.2)
        def read(a):
            state=dv.navigation(a)
            if state in ('world','detail'):return state
            if not state and dv.weekly_returned_to_detail(self.reader,a,self.plan.name):return 'detail'
            return dv.weekly_exit(self.reader,a)
        for _ in range(4):
            action=self.stable(read,'未确认周本退出画面',35)
            if action=='world':return
            if action=='detail':
                self.leave_detail()
                return
            self.click(*action)
            self.wait(1)
        self.page('world',timeout=60)

    def payout(self,resumed=False):
        if self.book.weekly_trial:
            self.leave_weekly_trial()
            return False
        b=self.stable(lambda a:dv.bill(self.reader,a),'未识别到奖励档位和体力余额')
        n=self.book.choice(b)
        if resumed:self.book.cap_to_balance(b.available)
        if not n:raise RuntimeError('剩余预算或体力不足一份，未领取')
        if n!=b.selected:
            self.click(876,319 if n==1 else 408)
            b=self.stable(lambda a:dv.bill(self.reader,a),'领取倍率未确认')
        if b.selected!=n:raise RuntimeError('领取倍率没有切换成功，未领取')
        self.book.reserve(b)
        self.note(f'历练 · {n} 倍 · 本次 {self.book.pending} 点 · 原有 {b.available} 点')
        # 重案回顾's single ×60 dialog has one fewer row, so its Claim Rewards
        # button sits slightly higher than the two-tier page's button.
        single=b.maximum==1
        self.click(754,502 if single else 510)
        if single:
            point=self.stable(lambda a:dv.weekly_receipt(self.reader,a),
                              '未确认周本结算页，停止重复领取',18)
            self.click(*point)
            def landed(a):
                if dv.navigation(a)=='world':return 'world'
                info=dv.detail(self.reader,a)
                if info and info[0]==self.plan.name:return 'detail'
            state=self.stable(landed,'未确认周本结算返回',20)
            self.at_detail=state=='detail'
            result=(self.plan.unit,self.book.pending//self.plan.unit)
            again=self.book.settle(result) and not resumed
            self.note('历练 · '+self.book.summary())
            if again and not self.at_detail:
                self.note('重案回顾 · 结算已返回大世界，重新选择副本并核对体力')
                return self.select()
            if not again and self.at_detail:
                self.leave_detail()
                self.at_detail=False
            return again
        result=self.stable(lambda a:dv.receipt(self.reader,a),'未见历练结算，停止重复领取',18)
        # The x2 badge is close to reward-count digits and can false-match on
        # a single-reward result. The printed cost is authoritative: once it
        # equals this pending debit, derive the multiplier from the debit.
        if result and result[0]==self.book.pending:
            result=(self.plan.unit,self.book.pending//self.plan.unit)
        # A resumed fight need not be the configured dungeon. Never retry it
        # blindly. Settle exactly one debit, then select the configured target.
        again=self.book.settle(result) and not resumed
        self.note('历练 · '+self.book.summary())
        self.click(810 if again else 470,660)
        return again

    def takeover(self,stage):
        """Finish the active screen before starting the selected daily steps."""
        for _ in range(7):
            self.note('日常接手 · '+START_PAGES[stage])
            if stage in ('got','pass_up'):
                self.click(640,661 if stage=='got' else 555)
            elif stage in ('settings','combat') and self.plan.auto_combat and self.book.left>=self.plan.unit:
                return stage,False
            elif stage in ('settings','combat','cafe_menu'):
                self.click(1230,42)
            elif stage=='cafe_exit':
                self.click(754,427)
            elif stage=='pin':
                # It may belong to an earlier target. Cancel only this exact free travel prompt.
                self.click(526,427)
            elif stage=='bag':
                # Never use the item currently selected by the player.
                self.click(1182,41)
            elif stage in (*PASS,*EVENTS,'plan'):
                if stage=='pass_tasks' and self.plan.rewards:
                    def capped(img):
                        if dv.pass_state(img,self.reader,dv.scene(img))=='pass_tasks':
                            return dv.pass_weekly_cap(img,self.reader)
                    if self.stable(capped,'未能核对侦探行令纪事'):
                        self.close_capped_pass()
                        return 'world',False
                self.home()
                return 'world',False
            elif stage in ('estate_report','estate_team'):
                self.estate(stage)
                return 'world',True
            elif stage=='detail':
                verified=stable_detail(self,'无法核对当前历练详情')
                name,_,fee,available=verified
                if name==self.plan.name and fee==self.plan.unit and available is not None and available>=fee:
                    self.book.cap_to_balance(available)
                    self.at_detail=True
                    # Just verified on two fresh frames, with no intervening input.
                    self.enter(verified)
                    self.battle()
                    self.payout(resumed=True)
                    self.page('world',timeout=60)
                    return 'world',False
                self.send('menu')
            elif stage=='result':
                # This is an old receipt, not a payment made by this run.
                self.stable(lambda a:dv.receipt(self.reader,a),'无法确认已完成的结算页')
                self.click(470,660)
                self.page('world',timeout=60)
                return 'world',False
            elif stage in IN_PROGRESS:
                if stage=='party':self.weekly_party()
                if stage!='claim':self.battle(resume='' if stage=='party' else stage)
                self.payout(resumed=True)
                self.page('world',timeout=60)
                return 'world',False
            else:
                return stage,False
            old=stage
            stage=self.page(*(s for s in START_PAGES if s!=old),timeout=60 if old=='cafe_exit' else 16,starting=True)
        raise RuntimeError('接手页面连续变化，已停止操作')

    def execute(self):
        try:
            initial=self.page(*START_PAGES,timeout=16,starting=True)
            dispatched=False
            if initial in START_PAGES and initial not in ('world','menu',*F2,'map','estate_city','estate_list'):
                initial,dispatched=self.takeover(initial)
            if self.plan.budget and self.book.left>=self.plan.unit:
                if initial=='map':
                    self.stable(lambda a:dv.travel(self.reader,a,self.plan),'当前地图与目标副本不符')
                    self.note('历练 · 从已选副本地图返回，重新核对余额和战斗设置')
                    self.send('menu')
                    initial=self.page('world','menu',*F2,timeout=12)
                if initial in F2:
                    self.note('历练 · 从待办事项直接接手，沿用当前游戏战斗设置')
                else:
                    if initial not in ('world','settings','combat'):self.home()
                    if self.plan.auto_combat:self.setup()
                if self.select():
                    self.enter()
                    while True:
                        self.battle()
                        if not self.payout():break
                        if self.plan.group=='重案回顾':self.enter()
                    self.page('world',timeout=60)
                # select() also returns to the world when funds are insufficient.
                initial='world'
            if self.plan.estate and not dispatched:
                if initial in F2:
                    self.home()
                    initial='world'
                self.estate(initial)
            if self.plan.rewards:
                if initial in dv.ESTATE and not self.plan.estate:self.home()
                for label,step in (('城中漫游',self.gifts),
                                   ('侦探行令',self.battle_pass),
                                   ('阶段计划',self.stages)):
                    try:step()
                    except Exception as exc:
                        recorded=getattr(self.book,'rewards',None)
                        failed_already=(label=='侦探行令' and isinstance(recorded,dict)
                                        and any(key.startswith('侦探行令')
                                                and info.get('status')=='failed'
                                                for key,info in recorded.items()))
                        if failed_already:
                            pass
                        else:
                            self.book.reward(label,'failed',reward_failure(exc))
                        raise
            return f'日常结束 · 共领奖 {self.free} 次 · '+self.book.summary()
        finally:
            self.attack.release()
            self.cam.close()


class Daily(Entry):
    def __init__(self):
        super().__init__()
        self.attack=BasicAttack()
        self.plan=dv.Plan()
        self.close_assistant=False
        self.book=Ledger(self.plan)

    def begin(self,plan,path,folder):
        if self.thread and self.thread.is_alive():return False
        self.plan=plan
        self.close_assistant=False
        self.book=Ledger(plan)
        self.monthly_card_status=None
        self.start(path,folder)
        return True

    def detect(self,img,launcher,reader):
        if not launcher:
            try:img=game_frame(img)
            except ValueError:return Cue('idle')
            if not self.plan.launch_only:
                state=start_stage(task_frame(img),reader,self.plan)
                if state and state!='world':return Cue('resume',stage=state)
        cue=super().detect(img,launcher,reader)
        if cue.kind in (*CARDS,'reward') and not self.plan.monthly_prompt:
            return Cue('manual_reward')
        return cue

    def stopped(self):
        return '日常已停止 · '+self.book.summary()

    def finish(self,h,identity,result):
        if not self.plan.exit_after:return result
        # One standard close request, only to the game used by this run.
        self.progress.emit('每日任务完成 · 3 秒后退出游戏和助手，F8 取消')
        for _ in range(30):
            if self.stop.wait(.1) or down(0x77):return result+' · 已取消退出'
        if not is_game(h) or owner(h)!=identity or read_only(h):
            return result+' · 游戏窗口变化，未退出'
        w.PostMessage(h,0x0010,0,0)  # WM_CLOSE
        for _ in range(120):
            if self.stop.wait(.1) or down(0x77):return result+' · 已取消退出助手'
            if not w.IsWindow(h) or owner(h)!=identity:
                self.close_assistant=True
                return result
        return result+' · 需要手动确认退出游戏，已保留助手'

    def loop(self,path,folder):
        msg=super().loop(path,folder)
        if msg!=READY or (self.plan.launch_only and not self.plan.exit_after):return msg
        h=locate()
        if not h:return '请先进入游戏大世界，或勾选启动游戏'
        if read_only(h):return PERMISSION
        if self.stop.is_set():return self.stopped()
        if not self.plan.background and not focus(h):self.progress.emit('日常暂停 · 请切回游戏窗口')
        try:
            if self.plan.launch_only:return self.finish(h,owner(h),READY)
            self.progress.emit('正在核对日常起点 · 允许后台运行' if self.plan.background else '正在核对日常起点 · 请保持游戏在前台')
            route=Route(self,h)
            result=route.execute()
            return self.finish(h,route.identity,result)
        except Exception as exc:
            if self.stop.is_set():return self.stopped()
            # Entry.run catches this and runs the whole task again after 5 s.
            raise
