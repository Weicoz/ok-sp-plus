"""Bounded hotel runs. Only a registration observed here can authorize early checkout."""
from datetime import datetime,timedelta,timezone
from time import monotonic
import re
import unicodedata

import cv2
import numpy as np

from hotel_setup import TIERS,ROMAN,header,level_info
from hotel_resume import weekly_overlay,pause_choice
from hotel_route import floor_number
from hotel_chest import marker,optional_reward
from hotel_stats import StayMeter
from ui_guard import StableRegion,trace_ui
from vision import Seen

PREFIX='希尔伯特旅馆 · '
MODES=('weekly','elite')
PAUSE_SPRINT=PREFIX+'速刷 · 核对提前结算，打开暂停菜单'
MAX_SECONDS=3*3600
DENY=('消耗','购买','兑换','精力','体力','放弃','清除','覆盖','续订','删除','重新挑战','终止并结算',
      '支付','扣除','花费','无法','失去','不能','不会','无奖励','不再','未能','丢失')
RECEIPT_TEXT=re.compile(
    r'(?:当前(?:进度|进度结算|结算|退出)|本次结算|立即结算)(?:时|后)?'
    r'(?:可(?:以)?|将)(?:获得|获取)(?:以上|以下|上述|如下)奖励[,。.]?是否(?:继续|结算|退出|确认)')
WEEKLY_SCORE=re.compile(
    r'(0|[1-9][0-9]{0,5}|[1-9][0-9]{0,2},[0-9]{3})/'
    r'([1-9][0-9]{2,5}|[1-9][0-9]{0,2},[0-9]{3})')
LABELS={'open':'打开每周报酬','close':'关闭每周报酬','back':'返回大厅核对周功绩',
        'quit':'退出本次速刷战斗','confirm':'确认本次速刷结算','exit':'退出住宿中止结算',
        'gift':'领取免费周报酬','dismiss':'关闭已获得提示','world':'返回大世界'}


def week_id():
    # The current recognition pack targets the Chinese server, reset Monday at 04:00.
    return (datetime.now(timezone(timedelta(hours=8)))-timedelta(hours=4)).isocalendar()[:2]


def rows(v,img,box,scale=2,threshold=.82):
    return [(unicodedata.normalize('NFKC',s).replace(' ',''),int(x),int(y))
            for s,x,y in v.words(img,*box,threshold,scale)]


def hall_score(v,img):
    """Require the weekly label AND its own fraction. Ignore membership and level XP."""
    if header(v,img)!=['希尔伯特旅馆']:return
    return _weekly_score(v,img)


def _weekly_score(v,img):
    scores=set()
    for scale in (2,3):
        area=rows(v,img,(35,190,159,248),scale)
        if sum(t=='每周报酬' and abs(x-84)<15 and abs(y-209)<8 for t,x,y in area)!=1:continue
        text=''.join(t for t,x,y in sorted(area,key=lambda w:w[1]) if abs(y-228)<9)
        value=WEEKLY_SCORE.fullmatch(text)
        if value:
            current,cap=(int(n.replace(',','')) for n in value.groups())
            if current>cap:return
            scores.add((current,cap))
    # A failed read can fall back to the other scale. Two plausible but
    # different values must never become a fabricated positive receipt.
    if len(scores)==1 and not weekly_overlay(v,img):return scores.pop()


def saved(v,img):
    buttons=rows(v,img,(670,584,1278,706),1.6,.72)
    text=''.join(t for t,_,_ in sorted(buttons,key=lambda w:w[1]))
    # A stale registration label can fall between 续订 and 客房 in the
    # horizontal sort. The destructive verb alone vetoes a new sprint.
    return '续订' in text or '终止' in text


def menu_exit(v,img,room,context):
    if not room or not context:return
    hit=pause_choice(v,img,room[0],context,total_rooms=room[1],require_rank=True)
    if not hit or hit[0]!=context:return
    screen=rows(v,img,(22,500,306,694))
    choices=[(x,y) for t,x,y in screen if t in ('退出战斗','退出旅馆') and 70<x<198 and abs(y-658)<20]
    if len(choices)==1 and not any(s in t for t,_,_ in screen for s in DENY):return choices[0]


def settlement(v,img,expected=None):
    # Never authorize a bare 确认 or a button behind a payment dialog.
    words=rows(v,img,(240,135,1040,690),1.55,.75)
    if expected and any(re.fullmatch(r'[1-9]\d?/(?:8|12)',s) and s!=f'{expected[0]}/{expected[1]}'
                        for s,_,_ in words):return
    body=''.join(s for s,_,_ in words)
    if any(w in body for w in DENY):return
    if '结算' not in body or not RECEIPT_TEXT.search(body):return
    cancel=[(x,y) for s,x,y in words if s=='取消' and 335<x<626 and 407<y<670]
    yes=[(x,y) for s,x,y in words if s in ('确认','确定','退出') and 654<x<938 and 407<y<670]
    if len(yes)==len(cancel)==1 and abs(yes[0][1]-cancel[0][1])<14:return yes[0]


def summary_exit(v,img,expected=None,context=None):
    title=''.join(t for t,_,_ in rows(v,img,(550,16,732,58)))
    if title not in ('住宿中止','退房离店'):return
    if rows(v,img,(311,175,417,217),2,.75):return
    if expected is not None:
        # A normal final checkout has the same buttons. For early departure
        # bind the interruption summary to the exact room and difficulty.
        if title!='住宿中止' or not context or not 0<context[1]<len(ROMAN):return
        line=''.join(t for t,_,_ in rows(v,img,(534,53,754,88)))
        if line!=f'难度{ROMAN[context[1]]}{expected[0]}/{expected[1]}':return
    elif title=='退房离店':
        room=''.join(t for t,_,_ in rows(v,img,(534,53,754,88)))
        if room not in ('8/8','12/12'):return
    words=rows(v,img,(397,618,895,702))
    leave=[(x,y) for t,x,y in words if t=='退出' and 437<x<575 and abs(y-659)<19]
    again=[x for t,x,y in words if t=='重新挑战' and 692<x<875 and abs(y-659)<19]
    if len(leave)==len(again)==1 and not any(s in t for t,_,_ in words for s in DENY if s!='重新挑战'):
        return leave[0]


def weekly_slots(img,points):
    """Use the six fixed reward cells only after independent overlay and score checks."""
    ready,done=[],set()
    for i,x in enumerate((392,491,592,691,791,889),1):
        if points<500*i:break
        cell=img[297:375,x-40:x+40].astype(np.int16)
        b,g,r=cv2.split(cell[14:64,16:64])
        if np.count_nonzero((g>148)&(g>r+21)&(g>b+52))>90:
            done.add(i)
        else:
            bar=img[269:281,x+22:x+39]
            if cv2.countNonZero(cv2.inRange(bar,(65,120,146),(181,228,255)))<70:continue
            gold=cv2.inRange(cell,(55,151,194),(255,255,255))
            if np.count_nonzero(gold[:14,:36])>16 and np.count_nonzero(gold[-12:,-36:])>18:
                ready.append((i,(x,335)))
    return ready,done


def reward_notice(v,img):
    words=rows(v,img,(273,51,1010,692),1.25)
    if not any(t=='已获得' and abs(x-640)<60 for t,x,y in words):return
    if any(s in t for t,_,_ in words for s in DENY):return
    hints=[(x,y) for t,x,y in words if t in ('点击空白处继续','点击空白区域关闭','点击空白处关闭')
           and abs(x-640)<75 and y>515]
    if len(hints)==1:return hints[0]


def room_id(v,img):
    if v is None:return
    return floor_number(cv2.cvtColor(img,cv2.COLOR_BGR2GRAY),img,v,with_total=True)


def ready_to_leave(v,img,expected):
    from hotel import room_objective,door_objective,score,timed_battle
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    if timed_battle(g) or room_id(v,img)!=expected:return False
    return (room_objective(g,v,img) in ('doors','lobby','') and
            (score(g,'doors')>.83 or door_objective(v,img,g)))


class Sprint:
    """Preflight -> new stay -> battle/choices -> verified exit -> measured receipt."""
    def __init__(self):
        self.phase='idle'
        self.mode=''
        self.assigned=None
        self.fought=False
        self.halted=False
        self.retry_kind=''
        self.pending=None
        self.probe=None
        self.stable=StableRegion(.22)
        self.start=None
        self.deadline=self.until=0.
        self.done=0
        self.before=None
        self.post=False
        self.room=None
        self.context=None
        self.tier=''
        self.need_reset=False
        self.claimed=set()
        self.free_checked=False
        self.awaiting=None
        self.end=''
        self.last_message=''
        self.week=None
        self.owned=False
        self.gained=0
        self.last_duration=0.
        self.crossed_elite=False
        self.registered_at=0.
        self.registration=self.paused_room=None
        self.recheck_room=False
        self.meter=StayMeter()

    def interrupt(self):
        self.recheck_room=self.phase=='room'
        self.pending=self.probe=None
        self.meter.candidate=None
        self.stable.reset()

    def enter(self,phase,now,seconds=30):
        self.interrupt()
        self.phase=phase
        self.set_timeout(now,seconds)
        self.until=now
        trace_ui('hotel','speedrun',phase)

    def set_timeout(self,now,seconds):
        self.deadline=now+seconds
        if self.start is not None:self.deadline=min(self.deadline,self.start+MAX_SECONDS)

    def current(self,now=None):
        if now is None:now=monotonic()
        return (not self.halted and self.start is not None and self.start<=now<self.deadline
                and now<self.start+MAX_SECONDS and week_id()==self.week)

    def stop(self,reason,*,retry_kind=''):
        self.interrupt()
        self.halted=True
        self.retry_kind=retry_kind
        self.last_message=reason
        trace_ui('hotel',self.phase,'stopped')
        return Seen(PREFIX+reason)

    def revoke(self,reason):
        # A later room can have exactly the same tier, rank and floor. Once
        # continuity is lost, none of the old fight may authorize its exit.
        self.owned=self.post=self.need_reset=False
        self.registration=self.paused_room=self.assigned=self.room=None
        self.fought=self.crossed_elite=False
        return self.stop(reason)

    def conflicting_stay(self,v,img,*,allow_hall=False):
        if self.owned and (saved(v,img) or not allow_hall and hall_score(v,img)):
            return self.revoke('当前页面与本轮入住进度不符，速刷已停止，请核对客房存档')

    def status(self,text):
        return Seen(PREFIX+text)

    def agree(self,key,now):
        old=self.probe
        self.probe=(key,now)
        return old is not None and key==old[0] and 0<now-old[1]<=2.

    def plan(self,key,point,now,token=None):
        self.pending=None
        if not point:
            self.probe=None
            return self.status('速刷 · 等待核对'+LABELS.get(key,'当前房间'))
        signature=(key,token)
        last=getattr(self,'last_point',None)
        self.last_point=point
        if (not self.agree(signature,now) or not last
                or max(abs(a-b) for a,b in zip(last,point))>6):
            return self.status('速刷 · 核对'+LABELS.get(key,'当前房间'))
        label=PAUSE_SPRINT if key=='pause' else PREFIX+LABELS[key]
        seen=Seen(label,'menu' if key=='pause' else 'click',tuple(2*n for n in point))
        self.pending=key,point,token,seen
        return seen

    def owns_exit(self):
        """A saved-room takeover or another run cannot reuse an old pause."""
        targets=((1,8),(1,12)) if self.mode=='weekly' else ((5,12),)
        return (self.mode in MODES and self.owned and self.before is not None
                and isinstance(self.context,tuple) and len(self.context)==2
                and self.context[0] in TIERS and self.context[0]==self.tier
                and self.context[1] in range(1,len(ROMAN))
                and self.registration==(self.mode,self.done,self.registered_at,self.context,self.before)
                and self.room in targets and self.assigned==self.room and self.fought
                and (self.paused_room is None if self.phase=='room' else self.paused_room==self.room)
                and self.post==(self.phase in ('preview','summary','score')))

    def still_valid(self,v,img,seen,now):
        if (not self.pending or self.pending[3]!=seen or v is None or img is None
                or not self.current(now)):return False
        # The last OCR pass can itself span a weekly reset or a deadline.
        started=monotonic()
        return self._same_target(v,img) and self.current(now+(monotonic()-started))

    def _same_target(self,v,img):
        key,point,token,_=self.pending
        if key in ('pause','quit','confirm','exit'):
            if self.conflicting_stay(v,img):return False
            valid=self.owns_exit()
            if valid and key=='pause':
                valid=self.phase=='room' and self.room==token and ready_to_leave(v,img,self.room)
            elif valid:
                actual=None
                if key=='quit' and self.phase=='paused':actual=menu_exit(v,img,self.room,self.context)
                if key=='confirm' and self.phase=='preview':actual=settlement(v,img,self.room)
                if key=='exit' and self.phase in ('preview','summary'):
                    actual=summary_exit(v,img,self.room,self.context)
                valid=actual and max(abs(a-b) for a,b in zip(actual,point))<=6
            if not valid:self.interrupt()
            return bool(valid)
        if self.phase=='score' and (self.post or self.owned) and not self.owns_exit():
            self.interrupt()
            return False
        if key=='back':return level_info(v,img)==token and not saved(v,img)
        elif key in ('world','open'):return hall_score(v,img)==token and not saved(v,img)
        elif key in ('gift','close'):
            blank=weekly_overlay(v,img)
            valid=False
            if blank and not self.awaiting:
                if key=='close' and token=='initial':
                    # A pre-score overlay is independent of an already checked grid.
                    valid=blank==point and (not self.free_checked or self.post)
                elif self.before:
                    ready,done=weekly_slots(img,self.before[0])
                    if key=='close':
                        valid=blank==point and len(done)==min(self.before[0]//500,6)
                    else:
                        valid=(self.claimed<=done and ready[:1]==[(token,point)])
            if not valid:self.probe=None
            return valid
        elif key=='dismiss':actual=reward_notice(v,img) if self.awaiting else None
        else:return False
        return bool(actual and max(abs(a-b) for a,b in zip(actual,point))<=6)

    def record(self,now):
        key,_,token,_=self.pending
        trace_ui('hotel',key,'dispatched')
        if key=='pause':self.paused_room=token
        if key=='gift':self.awaiting=token
        if key=='quit':
            self.post=True
            self.unchanged=None
        if key=='close' and token!='initial':self.free_checked=True
        phase={'pause':'paused','quit':'preview','confirm':'summary','exit':'score',
               'back':'score','open':'rewards','gift':'receipt','dismiss':'verify_gift',
               'close':'score','world':'world'}[key]
        self.enter(phase,now)
        self.until=now+.65

    def registered(self,context,now):
        if self.phase!='entry' or self.owned:return
        self.owned=True
        self.meter.registered(now)
        self.registered_at=now
        self.context=context
        self.registration=(self.mode,self.done,now,context,self.before)
        self.paused_room=None
        self.tier=context[0] if context else self.tier
        self.room=self.assigned=None
        self.fought=False
        self.elite=False
        self.crossed_elite=False
        self.enter('room',now,1200)
        self.until=now+.7

    def battle(self,kind,count):
        if self.phase!='room' or not self.owned:return
        if self.crossed_elite and not self.assigned and count and count[1]==1:
            # Provisional until a separate post-battle 5/12 read, reward marker,
            # door objective and the pause menu all agree.
            self.assigned=(5,12)
        if self.assigned:
            self.fought=True
            if kind=='boss' or count and count[1]==1:self.elite=True

    def crossed(self,room,kind):
        if self.phase=='room' and self.mode=='elite':
            self.crossed_elite=room==(4,12) and kind=='hard'
            self.assigned=None
            self.fought=self.elite=False
            self.probe=None

    def before_route(self,v,img,stage,now):
        if self.phase!='room':return
        if stage in ('result','finish'):return self.stop('速刷目标未核对，已保留结算页')
        if stage not in ('start','approach','doors','shop_exit'):
            self.probe=None
            return
        fraction=room_id(v,img)
        if not fraction:
            self.probe=None
            return self.status('速刷 · 等待完整房号')
        n,total=fraction
        if self.mode=='elite' and total!=12:
            return self.stop('四层速刷仅适用于 12 间路线，已保留本局')
        goal=1 if self.mode=='weekly' else 5
        if n>goal:return self.stop('已超过速刷目标房间，未结算')
        if stage in ('start','approach'):
            if self.assigned!=fraction:
                if not self.agree(('start',fraction),now):return self.status('速刷 · 核对开战房号')
                self.assigned=fraction
                self.crossed_elite=False
                self.fought=self.elite=False
                self.probe=None
            return
        if n<goal:return
        if stage!='doors' or not self.owned or not self.context or not self.fought or self.assigned!=fraction:
            return self.stop('未确认本次新开的目标房间战斗，未退出')
        if not ready_to_leave(v,img,fraction):
            self.probe=None
            return self.status('速刷 · 等待选门提示稳定')
        if self.mode=='elite' and not ((self.elite and not self.crossed_elite) or optional_reward(v,img) or marker(v,img)):
            return self.stop('第 5 间缺少精英战或住宿激励凭据，未退出')
        self.room=fraction
        if not self.owns_exit():return self.stop('无法核对本轮新开客房，未退出')
        return self.plan('pause',(0,0),now,fraction)

    def poll(self,v,img,battle,cfg,now,*,recovery=''):
        self.pending=None
        if self.halted:return self.status(self.last_message)
        if self.phase=='idle':
            self.week=week_id()
            self.mode=cfg.get('hotel_mode')
            self.limit=cfg.get('hotel_runs',90)
            self.tier=cfg.get('hotel_level','')
            self.free=cfg.get('hotel_free','manual')=='claim'
            self.start=now
            if not (self.mode in MODES and type(self.limit)==int and 1<=self.limit<=150
                    and self.tier in ('',*TIERS) and all(cfg.get(k) for k in ('hotel','hotel_start','hotel_route'))):
                return self.stop('速刷设置无效，请开启自动开战和自动选卡过门')
            if cfg.get('queue_resume_stay'):return self.stop('队列里已有未核实的入住记录，速刷未接管')
            self.enter('score',now)
        if self.mode!=cfg.get('hotel_mode'):return self.stop('速刷模式发生变化，已停止操作')
        if self.week!=week_id():return self.stop('本周已刷新，已暂停核对功绩')
        if now>=self.start+MAX_SECONDS:return self.stop('速刷已达到 3 小时时限')
        # A save may be visible only during a transition or on the frame
        # that would trigger a soft retry. Do not carry it across either.
        check_room=(self.phase=='room' and recovery not in ('save','tier','renew')
                    and (self.recheck_room or recovery or now<self.until or now>=self.deadline))
        if (check_room or self.phase in ('paused','preview','summary')) and not battle and v is not None and img is not None:
            self.recheck_room=False
            conflict=self.conflicting_stay(v,img,allow_hall=self.post)
            if conflict:return conflict
        if now>=self.deadline:return self.stop('速刷 · 等待'+{
            'room':'房间目标','paused':'暂停菜单','preview':'结算确认','summary':'住宿中止结算',
            'score':'旅馆大厅及周功绩','entry':'登记入住','world':'返回大世界'
        }.get(self.phase,'每周报酬')+'超时，已停止操作',retry_kind='sprint_timeout')
        if v is None or img is None or now<self.until:
            self.interrupt()
            return self.status('速刷 · 等待画面更新')
        if self.phase=='room':
            if battle:self.probe=None
            return
        if battle:return self.stop('速刷未确认当前对局归属，已停止接管')
        if self.phase=='entry':
            # Registration has not happened yet. The hall may still be open
            # while a tier click is being checked or retried.
            if header(v,img)==['希尔伯特旅馆']:
                if saved(v,img):return self.stop('检测到已有存档，未续订或终止')
                score=_weekly_score(v,img)
                if not score:return self.status('速刷 · 等待重新核对大厅周功绩')
                if score!=self.before or score[0]>=score[1]:
                    return self.stop('入住前周功绩已满或发生变化，未继续入住')
            return
        if self.phase in ('paused','preview','summary') and not self.owns_exit():
            return self.stop('无法核对本轮新开客房及退出进度，已停止操作')
        if self.phase=='paused':
            return self.plan('quit',menu_exit(v,img,self.room,self.context),now,self.room)
        if self.phase in ('preview','summary'):
            button=summary_exit(v,img,self.room,self.context)
            if button:return self.plan('exit',button,now)
            if self.phase=='preview':
                confirm=settlement(v,img,self.room)
                if confirm:return self.plan('confirm',confirm,now)
            if hall_score(v,img) or level_info(v,img):
                self.enter('score',now)
            else:
                self.probe=None
                return self.status('速刷 · 等待结算预览或住宿中止结果')
        if self.phase=='world':
            from daily_vision import navigation
            if navigation(img)=='world':
                if self.agree('world_seen',now):return self.stop(self.end+' · 已退房并返回大世界')
            else:self.probe=None
            return self.status('速刷 · 等待返回大世界')
        if self.phase in ('rewards','receipt','verify_gift'):
            return self.rewards(v,img,now)
        return self.score_page(v,img,cfg,now)

    def rewards(self,v,img,now):
        if self.phase=='receipt':
            p=reward_notice(v,img)
            if p:return self.plan('dismiss',p,now)
        blank=weekly_overlay(v,img)
        if not blank:
            self.probe=None
            return self.status('速刷 · 等待每周报酬页')
        ready,done=weekly_slots(img,self.before[0])
        if not self.claimed<=done:
            if any(i in self.claimed for i,_ in ready):
                return self.stop('已领取的周报酬状态变化，未重复领取')
            self.probe=None
            return self.status('速刷 · 核对已领取的周报酬')
        if self.awaiting:
            if self.awaiting not in done:
                self.probe=None
                return self.status('速刷 · 核对奖励勾选状态')
            if not self.agree(('done',self.awaiting),now):
                return self.status('速刷 · 核对奖励勾选状态')
            self.claimed.add(self.awaiting)
            self.awaiting=None
            self.enter('rewards',now)
            trace_ui('hotel','gift','confirmed')
        if ready:
            i,point=ready[0]
            return self.plan('gift',point,now,i)
        if len(done)<min(self.before[0]//500,6):
            self.probe=None
            return self.status('速刷 · 等待可领奖励金框')
        return self.plan('close',blank,now)

    def score_page(self,v,img,cfg,now):
        if (self.post or self.owned) and not self.owns_exit():
            return self.stop('无法核对本轮登记和已退出的房间，未记录功绩或重开')
        if saved(v,img):return self.revoke('检测到已有存档，未续订或终止')
        score=hall_score(v,img)
        if not score:
            self.stable.reset()
            blank=weekly_overlay(v,img)
            if blank:
                if self.free_checked and not self.post:
                    # The same grid can linger while the close is being processed.
                    # Never reissue a gift or downgrade this to a pre-score close.
                    _,done=weekly_slots(img,self.before[0])
                    if now-self.until<3. or len(done)<min(self.before[0]//500,6):
                        self.probe=None
                        return self.status('速刷 · 等待每周报酬页关闭')
                    return self.plan('close',blank,now)
                # The hall's own fraction is independent of any claimed checkmarks.
                return self.plan('close',blank,now,'initial')
            context=level_info(v,img)
            if context:
                self.meter.sample(v,img,'tier',now)
                if not self.tier:self.tier=context[0]
                return self.plan('back',(1231,43),now,context)
            self.probe=None
            return self.status('速刷 · 请打开旅馆大厅或层级页，不接管已有客房')
        if self.post or score[0]!=score[1]:
            self.meter.sample(v,img,'hall',now)
        if not self.stable.ready(img[218:240,42:150],now,key=score):
            self.probe=None
            return self.status('速刷 · 等待周功绩数字稳定')
        if not self.post and self.before is not None and self.before!=score:
            return self.stop('非结算期间周功绩发生变化，已暂停')
        value,cap=score
        if self.post:
            old,limit=self.before
            if limit!=cap or value<old:return self.stop('周功绩回退或上限发生变化，未重开')
            if value==old:
                if self.unchanged is None:self.unchanged=now
                if now-self.unchanged<6:return self.status('速刷 · 等待周功绩到账')
            receipt=self.meter.close(self,value,now)
            if receipt.decreased:
                return self.stop(f'速刷 · {receipt.balance_label}，余额下降，未重开，请核对精力')
            if value==old:
                return self.stop(f'速刷 · 结算后周功绩未增长（{value}/{cap}），未重开')
            self.gained=value-old
            self.last_duration=max(0,now-self.registered_at)
            self.done+=1
            self.post=self.owned=False
            self.registration=self.paused_room=None
            self.free_checked=False
            trace_ui('hotel','settlement','increased',elapsed_ms=self.last_duration*1000)
        self.before=score
        message=f'速刷 · {self.done} 局 · 周功绩 {value}/{cap}'
        if self.done:message+=f' · 上局 +{self.gained} · {self.last_duration:.0f} 秒'
        if self.free and not self.free_checked and cap==3000 and value>=500:
            return self.plan('open',(84,209),now,score)
        if value==cap or self.done>=self.limit:
            self.end=message+(' · 功绩已满' if value==cap else ' · 已到局数上限')
            if not cfg.get('hotel_return'):return self.stop(self.end)
            return self.plan('world',(1230,42),now,score)
        if not self.tier:return self.stop('速刷 · 请指定关卡或从层级页启动，未入住')
        self.need_reset=True
        self.enter('entry',now,100)
        return self.status(message+' · 准备新开客房')
