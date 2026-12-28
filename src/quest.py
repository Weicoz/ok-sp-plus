"""Follow the visible tracked objective. Analysis is local to the game client."""
import re
import time
from dataclasses import dataclass
from difflib import SequenceMatcher
import cv2
import numpy as np
import game_text
from project_paths import ASSETS
from resilience import PauseBackoff
from vision import Seen, match, interaction_label, keycap_text

with np.load(ASSETS / 'quest_hud.npz') as data:
    T={k:data[k] for k in data}
RISK=re.compile(r'支付|购买|消耗|解锁|充值|兑换|花费|放弃|删除|重置|退出|离开|分解|提交|交付|交出|上交|抽取|使用道具|不可|确认|确定|拒绝|接受委托|挑战|重试|传送|商店|出售|放入|回到现实')
TALK=re.compile('询问|交谈|对话|问问|打听|沟通|谈谈|搭话|聊聊|交涉|问候|找.{1,10}谈|^找.{1,10}送上鼓励')
WALK=re.compile('前往|追上|到达|寻找|找到|走到|靠近|前去|返回|赶往|调查|查看|检查|跟随|追踪|搜寻|搜集|收集|接近|追赶|赶到|探查|追逐|抵达|会合|汇合|取回|前进|去往|前来|赶去|听说|清除|清理|开启|打开|翻找|拾取|探索|点亮|激活|触碰|阅读')
MOVES={'walk','near','left','right','back','turn_left','turn_right'}
LABELS={'walk':'前进','near':'靠近','left':'向左','right':'向右','back':'后退',
        'turn_left':'左转','turn_right':'右转','attack':'普攻','F':'按 F','click':'点击'}
def score(gray,k,rect):
    x,y,r,b=rect
    return cv2.minMaxLoc(cv2.matchTemplate(gray[y:b,x:r],T[k],cv2.TM_CCOEFF_NORMED))[1]

def marker(gray,*,unique=False):
    # Exclude minimap, sidebar, party ring and bottom hotbar. Prefer the nearest
    # in-view objective to arrows clamped to the left/right screen margin.
    response=cv2.matchTemplate(gray[62:590,145:1140],T['target'],cv2.TM_CCOEFF_NORMED)
    candidates=[]
    for _ in range(6):
        _,prob,_,(x,y)=cv2.minMaxLoc(response)
        if prob<.72:break
        response[max(0,y-18):y+19,max(0,x-18):x+19]=0
        x,y=x+157,y+74
        if (x<255 and (y<233 or y>485)) or y>548:continue
        candidates.append((x,y))
        if unique and len(candidates)>1:return ()
    return min(candidates,key=lambda p:abs(p[0]-640),default=())

def cleaned(text):
    return text.translate(str.maketrans('（）：','():')).strip('·| ')

def meter(text):
    if text in ('已到达','已抵达'):return 0
    m=re.fullmatch(r'([0-9]{1,4})\s*(?:m|M|米)',text)
    return int(m[1]) if m else None

def complete(t):
    m=re.search(r'(\d+)/(\d+)',t)
    return bool(m and int(m[1])>=int(m[2])>0)

@dataclass
class Objective:
    title:str
    text:str
    distance:int|None
    @property
    def name(self):
        return ' · '.join(t for t in [self.title,self.text] if t)

def read_quest(v,img,*,strict=False):
    lines=v.words(img,54,151,472,247,.69,2.)
    def line(y,margin):
        return cleaned(''.join(t for t,x,cy in sorted(lines,key=lambda p:p[1]) if abs(cy-y)<margin))
    # Use an isolated crop. The detector occasionally prepends digits from the objective.
    distances=[meter(t) for t,x,y in v.words(img,57,206,139,229,.67,4.) if x<110]
    distances.extend(meter(t) for t,x,y in lines if x<110 and abs(y-216)<6)
    distance=next((d for d in distances if d is not None),None)
    if strict and any(d is not None and d!=distance for d in distances):distance=None
    text=line(198,9)
    if len(text)<3:
        text=cleaned(''.join(t for t,_,_ in v.words(img,55,182,465,211,.72,3.)))
    return Objective(line(170,10),text,distance)

def interaction(obj,text,point,*,require_name=False):
    """Match the selected F row to this objective, including named NPCs."""
    if not text or RISK.search(text+obj.text) or complete(obj.text):return False
    if require_name and re.search('领奖|领取|宝箱|拾取|采集|收取|交付',text):return False
    close=obj.distance is not None and obj.distance<=6
    if not close:return False
    if text in ('对话','交谈','询问','搭话','交互','谈话') and TALK.search(obj.text):
        return True
    if len(text)>=2 and text in obj.text:return True
    for words in ('调查 查看 检查 探查 搜寻','开启宝箱 打开宝箱 翻找','拾取 收集 搜集',
                  '激活 点亮 启动','阅读 查看信件'):
        vals=words.split()
        if text in vals and any(w in obj.text for w in vals):return True
    return bool(not require_name and TALK.search(obj.text) and point and abs(point[0]-640)<155 and point[1]<290
                and re.fullmatch(r'[\u4e00-\u9fff·]{2,10}',text)
                and not re.search('进入|打开|开启|挑战|使用|清除|交互|翻找|拾取|搭乘|骑乘|离开|完成|选择|兑换|查看',text))

def custom_badge(v,img,center,top,bottom):
    """A single, unambiguous keycap in the prompt column (720p)."""
    key=interaction_label().upper()
    if not key or v is None:return None
    tokens=[(keycap_text(s),x,y) for s,x,y in v.words(img,center-37,top,center+37,bottom,.84,3.)
            if abs(x-center)<12 and top<=y<bottom]
    if len(tokens)==1 and tokens[0][0]==key:
        return tokens[0][1:]


def option(v,img,g):
    """A single dialogue line, never a branch or a confirmation."""
    custom=interaction_label()!='F'
    f=0 if custom else score(g,'storykey',(730,280,810,590))
    speech=score(g,'speech',(790,278,865,608))
    second=score(g,'more',(785,485,875,632))
    if second>.72:return Seen('对话有多个选项 · 等待手动选择')
    if f<.64 and speech<.72:return None
    words=v.words(img,791,270,1180,577,.60,2.)
    rows={round(y/32) for t,x,y in words if len(t)>=2}
    text=''.join(t for t,x,y in sorted(words,key=lambda w:w[1]))
    if len(rows)>1:return Seen('对话有多个选项 · 等待手动选择')
    if speech<.79 or not rows or RISK.search(text) or len(text)>32:
        return Seen('等待手动确认对话选项')
    if custom:
        cap=custom_badge(v,img,770,270,590)
        if not cap or any(abs(y-cap[1])>13 for _,_,y in words):
            return Seen('等待核对单句对话交互键')
        return Seen('单句对话 · '+text,'F',(2*cap[0],2*cap[1]))
    if f<.78:return Seen('等待手动确认对话选项')
    return Seen('单句对话 · '+text,'F',(1540,930))

def menu(v,img):
    header=v.words(img,0,0,410,112,.84,2.)
    if not any(t in ('任务','任务列表','任务追踪','任务详情','委托任务','任务手册') for t,_,_ in header):
        return None
    buttons=v.words(img,625,492,1280,720,.90,1.7)
    hits=[(x,y) for t,x,y in buttons if t in ('追踪','追踪任务','任务追踪','开始追踪','追踪目标')]
    if len(hits)==1 and not any(RISK.search(t) for t,_,_ in buttons):
        x,y=hits[0]
        return Seen('任务列表 · 追踪当前选中任务','click',(2*x,2*y))
    return Seen('任务列表 · 等待选择或返回游戏')

class Quest:
    def __init__(self):
        self.last=None
        self.hits=0
        self.last_at=0
        self.until=0
        self.last_menu=-10
        self.last_point=()
        self.best=None
        self.stuck=0
        self.turns=0
        self.locked=False
        self.nav_pauses=PauseBackoff()
        self.nav_due=0.
        self.nav_label=''
        self.turn_origin=None
        self.fight_pauses=PauseBackoff()
        self.fight_due=0.
        self.fight_label=''
        self.fight_limit=self.recheck=None
        self.objective=None
        # The trace consumes only numeric, frame-stamped readings. A cached
        # objective or a reused combat counter cannot confirm a new movement.
        self.measurement=None
        self.objective_version=0
        self.pos=()
        self.scene=''
        self.guide_prompt=None
        self.interacted={}
        self.last_combat=-10
        self.goal=''
        self.since=0
        self.combat_hits=0

    def interrupt(self):
        self.measurement=None
        self.guide_prompt=None
        self.last=None
        self.last_point=()
        self.turn_origin=None
        self.recheck=None
        self.hits=0
        self.last_at=0
        self.pos=()
        self.goal=''
        self.combat_hits=0
        self.last_combat=-10

    def navigation(self,obj,point,background,now=None):
        now=time.monotonic() if now is None else now
        if now<self.nav_due:return Seen(self.nav_label)
        self.nav_pauses.recheck()
        prev=self.objective
        counters=lambda s:re.findall(r'\d+/\d+',s)
        if (prev is None or SequenceMatcher(None,prev.text,obj.text).ratio()<.70
                or counters(prev.text)!=counters(obj.text)):
            self.objective_version+=1
            self.best=None
            self.stuck=self.turns=0
            self.locked=False
            self.turn_origin=None
            self.nav_pauses.reset()
        self.objective=obj
        dist=obj.distance
        self.measurement=(now,'marker',self.objective_version,dist,abs(point[0]-640) if point else None)
        name=obj.text+(f' · {dist} 米' if dist is not None else '')
        if dist==0:return Seen(name+' · 已到达，等待交互')
        if not point or dist is None:return Seen(name+' · 等待目标标记和距离')
        if not self.locked and (self.best is None or dist<self.best):
            self.best=dist
            self.stuck=0
        x,y=point
        p=(x*2,y*2)
        offset=x-640
        if self.locked or self.stuck>=5 or self.turns>=8 or dist-self.best>=7:
            # A return from pause still needs two new matching proposals via
            # choose(). Keep the old limits until that move is actually sent.
            centered=(self.turns>=8 and self.stuck<5 and self.turn_origin is not None and abs(offset)<=100
                      and abs(self.turn_origin)-abs(offset)>=100 and dist<=self.best)
            if not self.locked or not (dist<self.best or centered):
                self.locked=True
                self.last=None
                self.last_point=()
                self.hits=0
                delay=self.nav_pauses.next('navigation',now,task='quest')
                self.nav_due=now+delay
                self.nav_label=self.nav_pauses.describe('跟随追踪',delay,name+' · 距离或朝向未改善')
                return Seen(self.nav_label)
        if abs(offset)>155:
            if background and abs(offset)<=430:
                action='right' if offset>0 else 'left'
            else:action='turn_right' if offset>0 else 'turn_left'
        elif dist<=2:
            return Seen(name+' · 等待目标交互')
        else:action='near' if dist<9 else 'walk'
        return Seen(name+' · '+LABELS[action],action,p)

    def scan(self,frame,v,cfg,now,bg,pending=False,probe=False):
        img=cv2.resize(frame,(1280,720),interpolation=cv2.INTER_AREA)
        gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        self.scene=''
        self.guide_prompt=None
        self.pos=()
        tracked=score(gray,'track',(8,135,85,209))>.60
        journal=score(gray,'j',(22,82,105,164))>.59
        outside=score(gray,'alt',(1178,32,1280,100))>.62 or score(gray,'hudkey',(170,0,295,80))>.68
        inside=max(score(gray,k,(0,0,115,99)) for k in ('inside','field'))>.71
        if tracked and journal and (outside or inside):
            self.fight_limit=self.recheck=None
            self.fight_due=0.
            self.fight_pauses.reset()
            if now<self.nav_due:
                self.scene=self.objective.name if self.objective else ''
                return Seen(self.nav_label)
            self.nav_pauses.recheck()
            guided=game_text.opening_enabled(cfg)
            obj=read_quest(v,img,strict=guided)
            self.scene=obj.name
            if len(obj.title)<2 or len(obj.text)<2:return Seen('任务文字不清 · 等待下一帧')
            goal=''
            if guided and re.match('[a-zA-Z]',obj.text):
                goal=game_text.opening_goal(obj.title,obj.text)
                if not goal:return Seen('未核实主线目标 · 等待手动处理')
            point=marker(gray,unique=guided)
            self.pos=point
            if guided and (not point or obj.distance is None):return Seen('等待唯一任务标记和距离')
            if RISK.search(obj.text):return Seen(obj.text+' · 等待手动处理')
            custom=interaction_label()!='F'
            if custom:
                cap=custom_badge(v,img,632,230,498) if obj.distance is not None and obj.distance<=6 else None
                prompt=(2*cap[0],2*cap[1]) if cap else None
            else:
                quality,(dx,dy)=match(cv2.resize(gray[230:498,580:670],(180,536)),'f')
                prompt=(1160+dx+18,460+dy+18) if quality>.76 else None
            if prompt:
                x,y=prompt
                options=v.words(img,x//2+73,y//2-23,x//2+269,y//2+23,.81,2.6)
                text=cleaned(''.join(t for t,cx,cy in options if abs(cy-y//2)<11))
                if guided:
                    # Bind the observed objective, keycap and row to this frame.
                    # A fresh scan replaces them before any guided input.
                    if len(options)!=1 or not text:return Seen('未核实任务交互 · 等待手动处理')
                    self.guide_prompt=(now,obj,point,text,prompt)
                if goal:
                    if obj.distance<=4 and abs(point[0]-640)<=160 and game_text.opening_prompt(goal,text):
                        return Seen('任务交互 · '+text,'F',(x,y))
                    return Seen('未核实任务交互 · 等待手动处理')
                if interaction(obj,text,point,require_name=custom):
                    return Seen('任务交互 · '+text,'F',(x,y))
                if not (cfg['navigate'] and obj.distance and obj.distance>6
                        and point and WALK.search(obj.text) and not complete(obj.text)):
                    return Seen(obj.text+' · 忽略无关交互 '+text)
            if complete(obj.text):
                return Seen(obj.text+' · 等待任务更新或手动处理')
            if not (goal or WALK.search(obj.text) or TALK.search(obj.text)):
                return Seen(obj.text+' · 等待明确指引')
            if TALK.search(obj.text) and point and abs(point[0]-640)<150 and point[1]<190 and obj.distance is not None and obj.distance<=4:
                if custom:return Seen('等待核对任务交互键 · '+interaction_label())
                return Seen('询问标记人物 · '+obj.text,'F',(point[0]*2,point[1]*2))
            if '休息至' in obj.text and obj.distance is not None and obj.distance<=2:
                return Seen(obj.text+' · 等待床边的休息提示')
            if not cfg['navigate']:return Seen(obj.text+' · 自动移动已关闭')
            return self.navigation(obj,point,bg,now)
        if not outside and not journal:
            pause=match(cv2.resize(gray[15:90,1115:1185],(140,150)),'pause')[0]
            arrows=match(cv2.resize(gray[15:90,1180:1270],(180,150)),'arrows')[0]
            if pause>.74 or arrows>.78:
                self.scene='剧情与对话'
                decision=option(v,img,gray)
                if decision:
                    if not cfg.get('talk',True) and decision.action:return Seen('对话推进已关闭')
                    return decision
            elif not pending and (probe or now-self.last_menu>=1.0 or self.last and self.last[0]=='click'):
                self.last_menu=now
                selection=menu(v,img)
                if selection:return selection
        return None

    def combat(self,small,v,now):
        self.turn_origin=None
        gray=cv2.cvtColor(small[:230,:120],cv2.COLOR_BGR2GRAY)
        if score(gray,'enemy',(0,137,94,226))<.54:
            self.combat_hits=0
            self.recheck=None
            return None
        if now<self.fight_due:return Seen(self.fight_label)
        self.fight_pauses.recheck()
        if now-self.last_combat>.65:
            if now-self.last_combat>1.35:self.recheck=None
            self.last_combat=now
            text=''.join(t for t,_,_ in v.words(small,42,155,407,217,.75,2.))
            valid=re.search(r'(?:击败|消灭|打败|击退|击倒).{0,14}?(\d+)/(\d+)',text)
            if valid:
                self.measurement=(now,'counter',int(valid[2]),int(valid[1]),None)
            if not valid or int(valid[1])>=int(valid[2]):
                self.goal=''
                self.combat_hits=0
                self.recheck=None
                return None
            progress=valid[1]+'/'+valid[2]
            if self.fight_limit:
                # An unchanged, regressed or unrelated counter cannot renew
                # the attack window. Confirm progress on two fresh OCR reads.
                count,total=self.fight_limit
                if int(valid[2])!=total or int(valid[1])<=count:return self._pause_combat(now)
                if progress!=self.recheck:
                    self.recheck=progress
                    return Seen('战斗任务 · 重新核对进度 '+progress)
                self.fight_limit=self.recheck=None
                self.fight_pauses.reset()
            if self.goal!=progress:
                self.since=now
                self.combat_hits=0
            self.goal=progress
        if self.fight_limit:return Seen('战斗任务 · 等待核对进度')
        if not self.goal:return None
        self.scene='战斗任务 · '+self.goal
        self.combat_hits+=1
        if now-self.since>15:
            self.fight_limit=tuple(map(int,self.goal.split('/')))
            return self._pause_combat(now)
        if self.combat_hits>1 and now>=self.until:
            return Seen(self.scene+' · 普攻','attack')
        return Seen(self.scene)

    def _pause_combat(self,now):
        self.combat_hits=0
        self.recheck=None
        delay=self.fight_pauses.next('combat',now,task='quest')
        self.fight_due=now+delay
        self.fight_label=self.fight_pauses.describe('跟随追踪',delay,'战斗任务无进展')
        return Seen(self.fight_label)

    def choose(self,seen,now):
        if not seen.action:
            self.last=None
            self.hits=0
            return None
        identity=(seen.action,seen.label if seen.action not in MOVES else self.objective.name)
        if seen.action=='F' and self.guide_prompt:identity+=(self.guide_prompt[1].name,)
        if self.locked and seen.action in MOVES:
            identity+=(self.objective.distance,)
        stable=not seen.point or not self.last_point or max(abs(a-b) for a,b in zip(seen.point,self.last_point))<200
        self.last_point=seen.point
        if self.last==identity and stable and 0<now-self.last_at<1.35:
            self.hits+=1
        else:self.hits=1
        self.last=identity
        self.last_at=now
        if self.hits<2 or now<self.until:return None
        if seen.action in ('F','click') and now<self.interacted.get(seen.label,0):return None
        return seen.action

    def record(self,seen,now):
        move=seen.action
        if move=='attack':
            self.until=now+.22
            return
        if move in MOVES:
            if self.locked:
                # A successful camera correction cannot buy more walk time.
                if self.objective.distance<self.best:self.stuck=0
                self.best=self.objective.distance
                self.locked=False
                self.turns=0
                self.nav_pauses.reset()
            if move in ('turn_left','turn_right'):
                self.turn_origin=seen.point[0]//2-640 if seen.point else None
                self.turns+=1
            else:
                self.turn_origin=None
                self.turns=0
                self.stuck+=1
            self.until=now+.10
        else:
            self.interacted[seen.label]=now+5
            self.hits=0
            self.until=now+.75
