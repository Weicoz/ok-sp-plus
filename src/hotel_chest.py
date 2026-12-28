"""Hotel lodging incentives. No inputs are issued by this module."""
import re
from itertools import combinations
from vision import Seen

BOOKS=('莫戈街惨案','荒岛生存记','奉承与真心','灰姑娘','红舞鞋','银中剑','最后一叶')
DROP_PAIRS={BOOKS[i]+' + '+BOOKS[j]:(i,j) for i,j in combinations(range(7),2)}


def drop_dialog(v,img):
    return any(t=='请选择通关奖励' for t,_,_ in v.words(img,309,174,471,211,.78,2))


def clean_selection(v,img):
    rows=v.words(img,507,216,707,265,.74,2)
    counts=[int(t[0]) for t,x,y in rows if re.fullmatch('[012]/2',t)]
    if len(counts)!=1 or not any(t=='选择数量' for t,x,y in rows):return None
    selected=set()
    for i in range(7):
        x=374+round(78.5*i)
        area=img[270:288,x-9:x+9]
        # Each selected book has an ivory disk with a dark tick cut out.
        white=(area.min(axis=2)>182).sum()
        if 150<=white<=272:selected.add(i)
        elif white>45:return None
    if len(selected)==counts[0]:return selected


def choose_drops(v,img,pair):
    if pair not in DROP_PAIRS:return None
    picked=clean_selection(v,img)
    if picked is None:return None
    wanted=set(DROP_PAIRS[pair])
    if picked-wanted:
        return '清空旧的通关奖励选择',(722,244)
    if wanted-picked:
        i=min(wanted-picked)
        return '选择'+BOOKS[i],(403+round(78.5*i),307)
    rows=v.words(img,400,472,881,545,.80,2)
    if (any(t=='取消' and abs(x-525)<15 for t,x,y in rows)
            and any(t=='确认' and abs(x-754)<15 for t,x,y in rows)):
        return '确认通关奖励',(754,508)


def panel(v,img):
    if not v:return False
    return (any(t=='住宿激励' and abs(x-363)<16 for t,x,y in v.words(img,300,170,465,214,.82,2))
            and any(t=='消耗精力获得住宿激励' and abs(x-640)<24
                    for t,x,y in v.words(img,500,335,780,391,.80,2)))


def price_page(v,img):
    rows=v.words(img,305,477,985,536,.80,2)
    for text,cx in [('放弃',411),('x60',577),('单倍领取',670),('x120',811),('双倍领取',904)]:
        if not any(t.lower().replace('×','x')==text and abs(x-cx)<=15 and abs(y-506)<=7
                   for t,x,y in rows):return None
    amounts=[int(m[1]) for t,x,y in v.words(img,1136,24,1252,58,.83,2)
             if (m:=re.fullmatch(r'(0|[1-9]\d{0,2})/240\+?',t)) and int(m[1])<=240]
    return amounts[0] if len(amounts)==1 else None


def optional_reward(v,img):
    return any('消耗精力换取奖励' in t or '消耗错力换取奖励' in t
               for t,_,_ in v.words(img,23,185,326,254,.74,2))


def marker(v,img):
    targets=[(x,y) for t,x,y in v.words(img,0,34,1280,420,.74,1.65)
             if t=='住宿激励' and y<348]
    if len(targets)==1:return targets[0]


def chest_prompt(v,img):
    from daily_vision import prompt
    from vision import interaction_badge
    if prompt(img,'take',v):return True
    rows=v.words(img,594,344,873,408,.80,2)
    return (any(t in ('住宿激励','领取奖励') and 657<x<780 and abs(y-375)<9 for t,x,y in rows)
            and interaction_badge(img,v,rows))


PREFIX='希尔伯特旅馆 · 住宿激励 · '


def offer(cfg,spent,balance):
    cap=cfg.get('hotel_budget',60)
    if not all(cfg.get(k) is True for k in ('hotel','hotel_start','hotel_route','hotel_claim')):return 0
    if type(cap)!=int or not 0<=cap<=240 or type(balance)!=int or not 0<=balance<=240:return 0
    available=min(cap-spent,balance)
    if available>=120 and cfg.get('hotel_double') is True:return 120
    return 60 if available>=60 else 0


class Chest:
    """One budget per stay. Keep the debit even on uncertain input delivery."""
    def __init__(self):
        self.new_stay()

    def new_stay(self,pair=''):
        self.pair=pair
        self.spent=0
        self.done=set()
        self.reset_room()

    def reset_room(self):
        self.floor=None
        self.phase=''
        self._reset_path()

    def _reset_path(self):
        self.retry_kind=''
        self.search_started=None
        self.aim=self.last_aim=None
        self.blocked_turns=0
        self.scans=self.widen_steps=0
        self.strafe_x=None
        self.last_marker=None
        self.obscured_steps=0
        self.still_strafes=self.bypasses=0
        self.turns=self.steps=0
        self.at=self.until=0
        self.interrupt()

    def resume_path(self):
        """Consume a navigation retry without reopening a claim or resetting the stay."""
        if (self.retry_kind!='chest_path' or self.phase or self.pending
                or not self.floor or self.floor in self.done):return False
        self._reset_path()
        return True

    @property
    def final_room(self):
        return self.floor in ('8/8','12/12')

    def interrupt(self):
        # Hotel interrupts inputs before resuming. The reason survives until
        # resume_path() or the next observation, never an old proposed action.
        self.last=self.pending=None
        self.halt=False

    def stop(self,text,*,path=False):
        self.retry_kind='chest_path' if (path and not self.phase and not self.pending
                and self.floor and self.floor not in self.done) else ''
        self.halt=True
        self.last=None
        self.phase=''
        return Seen(PREFIX+text)

    def confirm(self,name,text,move,point,fee=0):
        old=self.last
        self.last=(name,point,fee)
        if not old or old[0]!=name or old[2]!=fee or max(abs(p-q) for p,q in zip(old[1],point))>20:
            return Seen(PREFIX+'核对'+text)
        self.pending=(name,fee)
        return Seen(PREFIX+text,move,tuple(2*n for n in point))

    def payment(self,seen):
        """Only a verified single/double click can start a debit."""
        if not self.pending or self.pending[0]!='pay':return 0
        fee=self.pending[1]
        if (self.phase!='open' or not self.floor or self.floor in self.done
                or seen.action!='click' or fee not in (60,120)
                or seen.point!=(1808 if fee==120 else 1340,1012)):
            raise RuntimeError('住宿激励费用或房间已变化，未领取')
        return fee

    def payment_visible(self,v,img,fee):
        if self.phase!='open' or self.pending!=('pay',fee) or not panel(v,img):return False
        balance=price_page(v,img)
        return balance is not None and balance>=fee

    def receipt(self,seen):
        # Only confirm() on two consecutive got + dismiss observations
        # proposes this action. A return to the room is not a receipt.
        return (self.phase=='pay' and self.pending==('dismiss',0)
                and seen.action=='click' and seen.point==(1280,1320))

    def record(self,now):
        name,fee=self.pending
        self.interrupt()
        self.at=now
        self.until=now+.28
        if name=='open':self.phase='open'
        elif name in ('pay','close'):
            self.spent+=fee
            self.done.add(self.floor)
            self.phase=name
            self.until=now+.75
        elif name=='dismiss':self.phase='dismiss'
        elif name in ('walk','strafe','widen','bypass','uncover'):
            self.steps+=1
            if name=='uncover':self.obscured_steps+=1
            if name=='widen':self.widen_steps+=1
            if name=='strafe':
                stuck=self.strafe_x is not None and abs(self.strafe_x-self.aim)<8
                self.still_strafes=self.still_strafes+1 if stuck else 0
                self.strafe_x=self.aim
            else:
                self.strafe_x=None
                self.still_strafes=0
            if name=='bypass':self.bypasses+=1
        elif name=='scan':
            self.scans+=1
            self.turns+=1
        elif name=='align':
            self.turns+=1
            self.last_aim=self.aim
        else:self.turns+=1

    def observe(self,v,img,g,stage,cfg,now):
        from daily_vision import has
        self.retry_kind=''
        self.halt=False
        self.pending=None
        if now<self.until:return Seen(PREFIX+'等待画面更新')
        active=bool(offer(cfg,self.spent,240))
        if self.phase in ('pay','dismiss','close'):
            if now-self.at>14:return self.stop('未确认返回房间，已停止重复点击')
            if self.phase=='pay' and has(g,'got') and has(g,'dismiss',.68):
                return self.confirm('dismiss','关闭获得物品提示','click',(640,660))
            self.last=None
            if stage in ('doors','finish','lobby'):
                self.reset_room()
                return None
            return Seen(PREFIX+f'等待返回房间 · 已预留 {self.spent} 点')
        if self.phase=='open':
            if not active or now-self.at>10:return self.stop('未核对领取费用，未领取')
            if not panel(v,img):
                self.last=None
                return Seen(PREFIX+'等待住宿激励页')
            balance=price_page(v,img)
            if balance is None:
                self.last=None
                return Seen(PREFIX+'核对精力余额、单倍和双倍费用')
            fee=offer(cfg,self.spent,balance)
            if not fee:return self.confirm('close','精力不足，关闭奖励页','click',(966,193))
            return self.confirm('pay',f'领取{fee//60}份，消耗 {fee} 点','click',
                                (904 if fee==120 else 670,506),fee)
        if not stage and panel(v,img):
            return self.stop('检测到已打开的奖励页，请手动处理')
        if not active or stage not in ('doors','finish') or v is None:
            self.last=None
            return None
        if self.floor is None and not optional_reward(v,img) and not chest_prompt(v,img):return None
        if cfg.get('hotel_drops') and cfg['hotel_drops']!=self.pair:
            return self.stop('本局未核实指定掉落，请沿用游戏所选或从层级页启动')
        progress=''.join(t for t,_,_ in v.words(img,19,95,106,128,.75,2.5))
        m=re.fullmatch(r'([1-9]|1[0-2])/(8|12)',progress)
        if not m or int(m[1])>int(m[2]):
            self.last=None
            return Seen(PREFIX+'核对房间进度')
        if progress in self.done:
            self.last=None
            return None
        if self.floor!=progress:
            self.reset_room()
            if not optional_reward(v,img) and not chest_prompt(v,img):return None
            self.floor=progress
        if self.search_started is None:
            self.at=now
            self.search_started=now
        if self.turns>=72 or self.steps-self.widen_steps>=34 or now-self.search_started>70:
            return self.stop('未能靠近宝箱，未消耗体力',path=True)
        if chest_prompt(v,img):
            return self.confirm('open','查看领取费用','F',(632,375))
        target=marker(v,img)
        if not target and self.final_room and cfg.get('background'):
            # The character can obscure the label while approaching. The
            # floating gift guides movement only, never an interaction.
            from hotel import T
            from vision import locate
            icon=locate(g,T['lodging_icon'],(8,45,1272,342),.78)
            if icon:target=(icon[0],icon[1]+20)
        if not target:
            self.last_aim=None
            self.blocked_turns=0
            # The character can hide both the caption and icon. A short
            # sidestep clears the silhouette without undoing the approach.
            if self.last_marker and self.obscured_steps<2 and self.final_room and cfg.get('background'):
                x,y=self.last_marker
                return self.confirm('uncover','侧移避开角色遮挡','left' if x<585 else 'right',(x,y))
            # No save/re-enter at the end. Widen the view in short steps,
            # and require the interaction prompt as usual before opening.
            if cfg.get('background') and stage=='finish' and self.final_room and self.scans>=2:
                if self.widen_steps>=40:return self.stop('未找到通关宝箱，请手动对准，未退房',path=True)
                move='back' if self.widen_steps<14 else 'left' if self.widen_steps<24 else 'right'
                return self.confirm('widen','调整位置寻找通关宝箱',move,(640,360))
            return self.confirm('scan','寻找住宿激励','turn_right',(844,180))
        self.scans=0
        x,y=target
        self.last_marker=target
        self.obscured_steps=0
        if self.last_aim is not None:
            old=self.last_aim
            self.last_aim=None
            self.blocked_turns=self.blocked_turns+1 if abs(x-old)<8 else 0
        if abs(x-585)>(85 if cfg.get('background') and self.final_room else 56):
            if cfg.get('background') and (self.final_room or self.blocked_turns>=2):
                self.aim=x
                if self.final_room and self.still_strafes>=2 and abs(x-self.strafe_x)<8:
                    if self.bypasses>=5:return self.stop('侧移受阻，请手动对准通关宝箱，未退房',path=True)
                    return self.confirm('bypass','侧移受阻，向前绕开障碍','near',target)
                return self.confirm('strafe','侧移对准宝箱','left' if x<585 else 'right',target)
            self.aim=x
            return self.confirm('align','对准宝箱','turn_left' if x<585 else 'turn_right',(640+x-585,y))
        return self.confirm('walk','靠近宝箱','near',(x,y))
