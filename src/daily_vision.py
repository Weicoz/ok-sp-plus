"""Silver Palace daily pages and F2 training checks. Coordinates use 1280 x 720."""
from dataclasses import dataclass
from difflib import SequenceMatcher
from training_batch import TrainingBatch
from project_paths import ASSETS
import re
import cv2
import numpy as np
from affairs import visible
from simple_combat import page
from vision import named_target,interaction_badge,interaction_label

# Cross-checked with the local HUD and the two public dungeon catalogues in 使用说明.md.
# Keep game titles as configuration keys and OCR targets. The material names
# are display labels, ordered left to right like the cards in F2.
PREP_TARGETS={'实战锻炼':'角色经验','动机分析':'武器经验','资金筹集':'盎司'}
GROUPS={
    '日常筹备':tuple(PREP_TARGETS),
    '潜质探索':('燃烧实验','凝结实验','电激实验','重力实验','辐射实验','纯化实验','腐化实验'),
    '行装整顿':('狼王的狩猎','督察的管制','乱党的骚动','滚石的炮火','异国的挑战','骑士的决斗','飞驰的灯影','逃犯的计谋'),
    '手法积累':('英雄的道路','护卫的刚韧','凶手的执意','亡者的谕示','救星的援手','证人的裁决'),
    '重案回顾':('永恒与瞬息','告别与焚毁')
}
TIER=('沿用游戏所选','一阶','二阶','三阶','四阶','五阶','六阶')
ALL_NAMES=sum(GROUPS.values(),())
DEFAULT_GROUP='日常筹备'
DEFAULT_NAME=GROUPS[DEFAULT_GROUP][0]
ENERGY_TARGET=150
MAX_BUDGET=210
DEFAULT_BUDGET=MAX_BUDGET

def training_unit(group):
    return 60 if group=='重案回顾' else 30

def budget_limit(group):
    unit=training_unit(group)
    return MAX_BUDGET//unit*unit

def target_label(name):
    return f'{PREP_TARGETS[name]} · {name}' if name in PREP_TARGETS else name

@dataclass(frozen=True)
class Plan:
    launch:bool=True
    rewards:bool=True
    group:str=DEFAULT_GROUP
    name:str=DEFAULT_NAME
    tier:int=0
    budget:int=0
    double:bool=True
    guard:bool=True
    dodge:bool=True
    dodge_ms:int=200
    auto_combat:bool=True
    combat_background:bool=True
    estate:bool=False
    coffee:bool=True
    consumable:bool=True
    exit_after:bool=False
    monthly_prompt:bool=True
    background:bool=True
    cursor_sync:bool=True
    training:TrainingBatch|None=None
    mouse_guard:bool=True
    assume_combat:bool=False

    @property
    def verify_combat(self):
        return self.auto_combat and not self.assume_combat

    @property
    def total_budget(self):
        return self.training.limit if self.training else self.budget

    @property
    def launch_only(self):
        return self.launch and not (self.estate or self.budget or self.rewards)

    @property
    def unit(self):
        return training_unit(self.group)

    def __post_init__(self):
        if self.name not in GROUPS.get(self.group,()) or self.tier not in range(7):
            raise ValueError('请重新选择历练分类、副本和难度')
        if type(self.budget)!=int or not 0<=self.budget<=MAX_BUDGET or self.budget%self.unit:
            raise ValueError(f'预算需为 {self.unit} 的倍数，最多 {budget_limit(self.group)} 点')
        if not any((self.launch,self.rewards,self.estate,self.budget)):
            raise ValueError('请至少开启一项日常内容')

with np.load(ASSETS / 'daily_hud.npz',allow_pickle=False) as data:
    T={k:data[k] for k in data}

# The scenery behind 功能轮盘 and the folded shortcut icons can be brighter than
# the lettering. The keycaps themselves stay opaque on both light and dark scenes.
_KEYCAPS={}
for key,(x1,y1,x2,y2) in {'mini_tab':(58,4,84,16),'mini_alt':(5,4,37,15),'mini_h':(40,5,53,19)}.items():
    _KEYCAPS[key]=T[key][y1:y2,x1:x2]
    _KEYCAPS['xy_'+key]=T['xy_'+key]+(x1,y1)

def has(g,key,q=.77,box=None):
    return visible(g,key,q,box,T)

def world_key(g,key):
    # After Esc from the battle-settings tabs the upper shortcut bar folds
    # away and the bottom-right Tab keycap is the noisiest cue: real folded
    # HUDs measured about 0.80, while an expanded bar can score 0.99. Alt+H
    # remain at 0.87 and gate the match; scanning 96 captures put non-folded
    # Tab scores at <=0.43 (expanded bar: H 0.997 but Alt only 0.398).
    # 0.68 accepts noisier Tab keycaps (down to about 0.70 measured) while
    # keeping the contextual Alt+H guard.
    threshold=.68 if key=='mini_tab' else .87
    return has(g,key,.70) or visible(g,key,threshold,bank=_KEYCAPS)

def locate(g,key,box,q=.73):
    x,y,r,b=box
    t=T[key]
    h,w=t.shape
    roi=g[y:b,x:r]
    _,score,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED))
    if score>=q and roi[v:v+h,u:u+w].std()>=max(4,.43*t.std()):
        return x+u+w//2,y+v+h//2

def gray(img):
    return cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)

def red(img,x,y,size=7):
    b,g,r=cv2.split(img[max(0,y-size):y+size+1,max(0,x-size):x+size+1])
    return np.count_nonzero((r>183)&(g<112)&(b<98))>=8

# The top-left timed income and right-hand assistance are separate rewards.
# The milestone panel below the income is not part of dispatch.
ESTATE=('estate_city','estate_list','estate_team','estate_report')
def estate_page(g):
    if has(g,'estate_report',.82) and has(g,'estate_close',.82):return 'estate_report'
    if has(g,'estate_title') and has(g,'estate_tab') and has(g,'home'):
        if g[87:111,44:72].mean()>115:return 'estate_list'
    if has(g,'estate_city') and (has(g,'home') or has(g,'estate_bright_home')):
        if has(g,'estate_icon') or has(g,'estate_done') or has(g,'estate_done_note'):
            return 'estate_city'
    if has(g,'estate_select') and has(g,'estate_squad') and has(g,'estate_time'):
        return 'estate_team'
    return ''


_REPEAT={'一键派遣','再次派遣','重新派遣','一键再次派遣','一键重新派遣','一键协助','再次协助',
         '重新协助','一键再次协助','一键重新协助','一键派出','再次派出','继续协助','一键再派遣'}
_COLLECT={'收取','领取','一键收取','一键领取','全部领取','领取奖励','收取奖励','领取协助奖励','完成协助'}
_COST=re.compile(r'购买|支付|花费|加速|扣除|消耗|补充|兑换|付费|解锁|召回|刷新|提前结束')


def estate_choice(rows,can_collect=True,receipt=False):
    # Never accept a generic confirmation or a substring (e.g. 花费...再次派遣).
    if any(_COST.search(s) for s,_,_ in rows):return None
    repeat,claim=[],[]
    for s,x,y in rows:
        s=re.sub(r'\s+','',s)
        bottom=90<=x<=1220 and 510<=y<=697
        on_row=not receipt and 1058<=x<=1208 and 185<=y<=239
        if bottom or on_row:
            # Quantize small OCR jitter so stable() can compare fresh readings.
            point=(round(x/6)*6,round(y/6)*6)
            if s in _REPEAT:repeat.append(('repeat',*point))
            if can_collect and s in _COLLECT:claim.append(('collect',*point))
    choices=claim or repeat
    return choices[0] if len(choices)==1 else None


def estate_roster(g):
    # A turn is accepted only if the right-hand seat and its matching order
    # badge on a character card agree. A dim Begin button isn't enough.
    seats=[bool(locate(g,'estate_plus',(x-27,183,x+28,246),.82)) for x in (1046,1126)]
    if seats==[True,False]:return None
    count=2-sum(seats)
    selected={}
    available=[]
    for i in range(9):
        dx,dy=282*(i%3),170*(i//3)
        badge=(298+dx,55+dy,342+dx,102+dy)
        badges=[n for n in (1,2) if locate(g,'estate_'+str(n),badge,.88)]
        if badges:
            if len(badges)!=1 or badges[0] in selected:return None
            selected[badges[0]]=i
            continue
        if locate(g,'estate_joined',(50+dx,65+dy,187+dx,112+dy),.70):continue
        if locate(g,'estate_available',(138+dx,157+dy,305+dx,205+dy),.79):
            available.append((178+dx,153+dy))
    if set(selected)!=set(range(1,count+1)):return None
    if count==2:
        if has(g,'estate_ready',.81) and g[650:671,976:1027].mean()>190:
            return ('begin',1083,659)
        return None
    if not available:return ('manual',0,0)
    return ('pick'+str(count+1),*available[0])


def _estate_income_visible(img,g,reader):
    if has(g,'estate_income',.82):return True
    if reader is None:return False
    try:
        rows=reader.words(img,160,50,330,102,.80,2)
        text=''.join(re.sub(r'\s+','',s) for s,_,_ in rows)
    except Exception:return False
    return '当前可领取' in text or ('可领取' in text and len(text)<=8)


def estate_action(img,reader,claimed=False,income_pending=False,started=False):
    g=gray(img)
    if income_pending and has(g,'got'):
        return ('income_close',640,661) if has(g,'dismiss',.68) else None
    state=estate_page(g)
    if state=='estate_report':
        # Clicking the completed icon can go straight to the report.
        # Require the report, its Close button and the exact gold action.
        if started or not has(g,'estate_again',.85):return None
        rows=reader.words(img,240,159,1044,693,.75,1.5)
        if any(_COST.search(s) for s,_,_ in rows):return ('manual',0,0)
        return ('repeat',810,659)
    if state=='estate_city':
        if _estate_income_visible(img,g,reader):
            return ('income',237,76)
        if started:
            if has(g,'estate_icon') and not has(g,'estate_done_note'):return ('verify',1225,110)
            return None
        return ('open',1225,110)
    if income_pending:return None
    if state=='estate_team':return estate_roster(g)
    receipt=claimed and has(g,'got')
    if state!='estate_list' and not receipt:
        if not claimed:return None
        # Some rewards have their own results header rather than 已获得.
        header=reader.words(img,323,33,960,244,.84,1.5)
        if not any(s in ('协助完成','协助结束','协助奖励','协助结算','获得奖励','已获得') for s,_,_ in header):
            return None
        receipt=True
    if not receipt and has(g,'estate_recall',.76):return ('busy',0,0)
    rows=list(reader.words(img,60,481,1244,705,.80,1.75))
    if not receipt:rows.extend(reader.words(img,994,145,1235,249,.79,2.5))
    else:rows.extend(reader.words(img,212,233,1060,480,.78,1.25))
    if any(_COST.search(s) for s,_,_ in rows):
        if any(s=='召回' for s,_,_ in rows):return ('busy',0,0)
        return ('manual',0,0)
    act=estate_choice(rows,not claimed,receipt)
    if act:return act
    if receipt:
        if has(g,'dismiss',.68):return ('dismiss',640,661)
        return None
    if has(g,'estate_free',.92) and has(g,'estate_offer',.79) and g[202:227,1068:1100].mean()<115:
        return ('offer',1131,214)
    # An unknown occupied row isn't a free slot, even if its state changed
    # between the animation and the next capture.
    return None


_PASS_OCR_EXCLUDE=re.compile(
    r'解锁|购买|支付|充值|付费|兑换|确认|取消|提示|协议|隐私|登录|验证|密码|月卡|'
    r'刷新|退出|提升|升级|前往|领取|收取|一键')


def pass_title_fallback(g):
    """Accept one unambiguous pass title while tab icons fade or use a new skin."""
    if not has(g,'home'):return ''
    titles=[key for key in ('pass_tasks','pass_track') if has(g,key,.82)]
    return titles[0] if len(titles)==1 else ''


def pass_state(img,reader=None,known=None):
    """Controlled pass-page fallback; never replaces an already known scene."""
    state=scene(img) if known is None else known
    if state:return state if state in ('pass_tasks','pass_track') else ''
    return pass_ocr(img,reader)


def pass_ocr(img,reader):
    """OCR fallback for the top-left pass title; never guesses from other text."""
    if img is None or reader is None:return ''
    try:
        g=gray(img) if getattr(img,'ndim',3)==3 else img
        if not has(g,'home'):return ''
        # Dimmed title text under a modal or purchase overlay must stay unknown.
        region=g[8:110,28:340]
        if region.size==0 or int(region.max())<150 or float(region.std())<18:return ''
        for box in ((48,14,230,86),(28,8,390,110)):
            rows=reader.words(img,*box,.78,2.2)
            text=''.join(re.sub(r'\s+','',s) for s,_,_ in rows if s)
            if _PASS_OCR_EXCLUDE.search(text):return ''
            if '侦探行令' not in text:continue
            tasks='纪事' in text
            track='行录' in text
            if tasks==track:continue
            return 'pass_tasks' if tasks else 'pass_track'
    except Exception:
        return ''
    return ''


MAP_REWARD_BOX=(904,489,1049,537)
MAP_TRAVEL_BOX=(1027,636,1148,679)


def scene(img):
    g=gray(img)
    if has(g,'got') and has(g,'dismiss',.68):return 'got'
    estate=estate_page(g)
    if estate:return estate
    if has(g,'pass_tasks') and has(g,'task_tab',.70):return 'pass_tasks'
    if has(g,'pass_track') and has(g,'track_tab',.70):return 'pass_track'
    if has(g,'pass_up',.79):return 'pass_up'
    if has(g,'reward') and has(g,'collect'):return 'claim'
    if has(g,'success') and has(g,'retry') and has(g,'exit'):return 'result'
    # The reward label and rapid-travel button may shift together by more
    # than the usual 5 px. Require both anchors for a weaker match.
    if (has(g,'map_reward',box=MAP_REWARD_BOX) or
            (has(g,'map_reward',.60,MAP_REWARD_BOX) and
             has(g,'travel',.68,MAP_TRAVEL_BOX))):return 'map'
    if has(g,'events'):
        if has(g,'first',.71):return 'first'
        if has(g,'opening',.71):return 'opening'
        return 'events'
    if has(g,'todo',.70):
        if has(g,'roam') and has(g,'levels',.68):return 'roam'
        if has(g,'training',.73) and has(g,'training_side',.63,(171,216,332,350)):return 'training'
        return 'todo'
    if has(g,'plan') and has(g,'plan_bar'):return 'plan'
    if has(g,'start',.78):return 'detail'
    state=page(g)
    return state if state else pass_title_fallback(g)

def compact(img):
    # Right-hand shortcuts fold away after a battle. Require all three exploration cues.
    g=gray(img)
    return all(world_key(g,k) for k in ('mini_alt','mini_tab','mini_h'))

def navigation(img):
    state=scene(img)
    if not state and compact(img):return 'world'
    return state

MENU_LABELS={'pass':'侦探行令','plan':'阶段计划','estate':'地产','f2':'待办事项','events':'城中大事'}


def menu_point(img,key,reader=None):
    if scene(img)!='menu':return None
    if key=='bag' and reader is not None:
        hits=[(x,y) for text,x,y in reader.words(img,245,230,980,578,.85,1.6)
              if text=='背包' and abs(x-372)<20 and abs(y-400)<14]
        return (372,400) if len(hits)==1 else None
    t=T['menu_'+key]
    x,y=map(int,T['xy_menu_'+key])
    h,w=t.shape
    return named_target(gray(img),reader,MENU_LABELS[key],t,(x-17,y-15,x+w+17,y+h+19),.74)

PASS_CAPPED='pass_capped'

def pass_weekly_cap(img,reader):
    """On 纪事, the toast fades but the full counter and claim dots remain."""
    toast=reader.words(img,546,90,734,121,.83,2)
    if '已达本周经验上限' in ''.join(t for t,_,_ in toast):return True
    rows=reader.words(img,926,158,1107,188,.83,2)
    progress=''.join(t for t,_,_ in rows)
    match=re.fullmatch(r'本周经验上限[:：]?([0-9]+)[/／]([0-9]+)',progress)
    return bool(match and int(match[1])==int(match[2])>0)

def pass_reward(img,tab,reader=None):
    # Ignore the nearby gold 解锁 and 等级购买 buttons and all individual items.
    if tab not in ('pass_tasks','pass_track'):return None
    state=pass_state(img,reader,scene(img))
    if state!=tab:return None
    if tab=='pass_tasks' and reader is not None and pass_weekly_cap(img,reader):return PASS_CAPPED
    dot=red(img,615 if tab=='pass_tasks' else 555,18,9)
    if not dot:return ()
    return locate(gray(img),'pass_all',(814,630,1266,688),.84)

def milestone(img):
    g=gray(img)
    if scene(img)!='roam':return None
    for i in range(5):
        y=459-round(i*57.5)
        if red(img,235,y-14) and has(g,'gift',.67,(194,y-23,245,y+24)):
            return (20*(i+1),219,y)
    return ()

def collected(img,tier):
    y=459-round((tier//20-1)*57.5)
    return scene(img)=='roam' and has(gray(img),'check',.73,(194,y-23,245,y+24)) and not red(img,235,y-14)

def activity_step(img):
    """Prefer any remaining red dot. The 100-point tick is final even above 100."""
    target=milestone(img)
    if target==() and collected(img,100):
        return 'complete'
    return target

def stage_reward(img):
    if scene(img)!='plan':return None
    pt=locate(gray(img),'plan_claim',(22,510,1245,615),.82)
    return pt if pt and red(img,pt[0]+101,pt[1]-269,12) else ()

def _prompt_word(g,key):
    # A partially covered native caption needs the separate key + stroke check.
    threshold=.74 if key=='open_dim' else .69
    scales=(1.15,1.25,1.35,1.5,.9,.8,1.65,1.8,2.)
    if key=='take':
        threshold=.50
        scales=(1.,.95,.9,.85,.8,1.05,1.1,1.15,1.2,1.25,1.3,1.35,
                1.4,1.5,1.6,1.65,1.7,1.8,1.9,2.,2.2)
    native=(710,360,789,393) if key=='open_dim' else (694,357,800,397)
    return (locate(g,key,native,threshold) or
            _scaled_match(g,key,(665,338,835,418),threshold,scales))


def _scaled_match(g,key,box,threshold,scales):
    """Match a prompt template across the HUD/keycap scales in current builds."""
    t0=T[key]; x,y,r,b=box; roi=g[y:b,x:r]
    for scale in scales:
        t=t0 if scale==1 else cv2.resize(t0,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
        h,w=t.shape
        if roi.shape[0]<h or roi.shape[1]<w:continue
        _,score,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED))
        if score>=threshold and roi[v:v+h,u:u+w].std()>=max(3,.30*t.std()):
            return x+u+w//2,y+v+h//2
    return None


def _keycap(g,box=(611,352,651,398),threshold=.58):
    """The reward/gate F can be larger and gold after a HUD scale change."""
    point=locate(g,'key',box,.70) or locate(g,'key_dim',box,.70)
    if point:return point
    x,y,r,b=box; roi=g[y:b,x:r]
    for name in ('key','key_dim'):
        t0=T[name]
        for size in range(14,41):
            t=t0 if size==t0.shape[0] else cv2.resize(t0,(size,size),interpolation=cv2.INTER_AREA)
            h,w=t.shape
            if roi.shape[0]<h or roi.shape[1]<w:continue
            _,score,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED))
            if score>=threshold and roi[v:v+h,u:u+w].std()>=max(3,.30*t.std()):
                return x+u+w//2,y+v+h//2
    return None


def _occluded_gate_f(img):
    # Quest distances and markers can cover the keycap border. Match the
    # gold letter itself with reduced weight on white overlay text.
    roi=img[357:395,611:651].astype(np.float32)
    gold=roi[:,:,2]-.7*roi[:,:,0]
    glyph0=T['key'][1:-1,4:15].astype(np.float32)
    for scale in (1.0,1.15,1.25,1.35,1.45,1.55,1.7,1.85):
        glyph=cv2.resize(glyph0,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
        h,w=glyph.shape
        if h>gold.shape[0] or w>gold.shape[1]:continue
        _,score,_,(x,y)=cv2.minMaxLoc(cv2.matchTemplate(gold,glyph,cv2.TM_CCOEFF_NORMED))
        if score>=.68 and gold[y:y+h,x:x+w].std()>=6:
            return 611+x+w//2,357+y+h//2

def open_prompt(img,reader=None):
    """Distinguish an unreadable key at the gate from a missing action."""
    g=gray(img)
    word=_prompt_word(g,'open') or _prompt_word(g,'open_dim')
    key=None
    if interaction_label()=='F':
        key=_keycap(g)
        if not word and not key:return None
        if word and not key:key=_occluded_gate_f(img)
    if not key and reader is not None and interaction_badge(img,reader):
        key=(632,375)
    if key and not word:
        # A tracked quest diamond can hide the lower strokes. Require both
        # the full action and its unobscured top at the same location.
        point=locate(g,'open',(694,357,800,397),.62)
        if point:
            x,y=point
            h,w=T['open'].shape
            top,left=y-h//2,x-w//2
            part=g[top+1:top+12,left:left+w]
            if cv2.matchTemplate(part,T['open'][1:12],cv2.TM_CCOEFF_NORMED)[0,0]>=.78:
                word=point
    # Keep OCR local to the interaction row. A lone F can be loot or an NPC.
    if key and not word and reader is not None:
        hits=[(x,y) for text,x,y in reader.words(img,684,352,811,401,.82,3)
              if text=='开启历练' and abs(x-747)<26 and abs(y-375)<12]
        if len(hits)==1:word=hits[0]
    if word:
        return 'open' if key and abs(key[1]-word[1])<=10 else 'check_key'


def prompt(img,kind,reader=None):
    if kind=='open':return open_prompt(img,reader)=='open'
    if kind!='take':return False
    g=gray(img)
    word=_prompt_word(g,kind)
    f=interaction_label()=='F'
    key=_keycap(g) if f else None
    if not word and f and key is not None:
        # The template score for 领取奖励 is highly sensitive to a 1-3 px
        # capture alignment change. Once the F keycap is confirmed, OCR is a
        # reliable second opinion for this short, fixed caption.
        try:rows=reader.words(img,660,338,840,418,.82,2) if reader is not None else ()
        except Exception:rows=()
        hits=[(x,y) for text,x,y in rows
              if re.sub(r'\s+','',text) in ('领取奖励','领取奖励。','领取奖励!','领取奖励！')]
        if len(hits)==1:word=hits[0]
    if not word:return False
    if not f:return interaction_badge(img,reader)
    return bool(key and abs(key[1]-word[1])<=10)

def weekly_complete(img):
    # The arena has no world minimap. Require both the objective and exit HUD.
    g=gray(img)
    return has(g,'weekly_esc',.81) and (has(g,'weekly_done',.76) or has(g,'weekly_done_alt',.76))

def weekly_marker(img):
    # The floating white loop grows with distance travelled. Search a pyramid
    # and compare the light trails without the surrounding arena brightness.
    g=gray(img)[:592]
    # Molten floors and flames can match the trail in luminance alone.
    # A white reward loop has a bright core in all three colour channels.
    if img.ndim==3:
        b,gc,r=cv2.split(img[:592,:,:3])
        g=cv2.min(g,cv2.add(cv2.min(cv2.min(b,gc),r),35))
    roi=g
    best=None
    score=.44
    for scale in (2,4,8):
        roi=cv2.resize(roi,None,fx=.5,fy=.5,interpolation=cv2.INTER_AREA)
        detail=_trails(roi)
        for t in (_WEEKLY_LOOPS+_WEEKLY_CLOSE if scale==8 else _WEEKLY_LOOPS):
            h,w=t.shape
            _,value,_,(x,y)=cv2.minMaxLoc(cv2.matchTemplate(detail,t,cv2.TM_CCOEFF_NORMED))
            if value<=score:continue
            cx,cy=x+w//2,y+h//2
            if roi[cy-2:cy+3,cx-2:cx+3].max()<200:continue
            best=(cx*scale,cy*scale)
            score=value
    return best or _weekly_blob(g)


def _weekly_blob(g):
    """Close-up ∞: a bright crossing with separated trails on both sides."""
    mask=(g>210).astype(np.uint8)
    n,labels,stats,cent=cv2.connectedComponentsWithStats(mask,8)
    best=None
    for i in range(1,n):
        x,y,w,h,area=map(int,stats[i])
        if area<5000 or w<120 or h<60 or w>=1000 or h>=500:continue
        if y+h<=70:continue  # the performance overlay strip is not the loop
        cx,cy=cent[i]
        if cy>430:continue
        if not 1.2<=w/h<=4.8 or area>.55*w*h:continue
        component=labels[y:y+h,x:x+w]==i
        if component[3*h//8:5*h//8,3*w//8:5*w//8].mean()<.18:continue
        # Count columns with a dark gap between upper and lower light trails.
        # A clipped loop can lose one wing at the edge of the frame.
        def split(wing):
            between=np.maximum.accumulate(wing,axis=0) & np.maximum.accumulate(wing[::-1],axis=0)[::-1]
            return ((between & ~wing).sum(axis=0)>=.06*h).mean()
        left=split(component[:,w//12:w//3])
        right=split(component[:,2*w//3:11*w//12])
        if max(left,right)<.45:continue
        if (x>0 and left<.20) or (x+w<g.shape[1] and right<.20):continue
        if best is None or area>best[0]:best=(area,int(round(cx)),int(round(cy)))
    return best[1:] if best else None

def _trails(g):
    return cv2.subtract(g,cv2.GaussianBlur(g,(0,0),2))

def _loop_sizes(key,widths):
    h,w=T[key].shape
    return tuple(_trails(cv2.resize(T[key],(n,round(n*h/w)),interpolation=cv2.INTER_AREA)) for n in widths)

_WEEKLY_LOOPS=_loop_sizes('weekly_light',(28,33,37,41,46,52))
_WEEKLY_CLOSE=_loop_sizes('weekly_close',(42,48,56,64,72,82,90))

def marker(img):
    # Only used immediately after a verified dungeon fight. Exclude the minimap.
    g=gray(img)
    box=(200,64,1130,409)
    point=(locate(g,'loot',box,.73) or locate(g,'loot_lit',box,.76)
           or locate(g,'loot_near',box,.72))
    if point:return point
    # A bright column behind the chest can bleach out its border. Both
    # references must then agree on the same small patch.
    point=locate(g,'loot',box,.64)
    if point:
        x,y=point
        if locate(g,'loot_lit',(x-15,y-12,x+16,y+12),.55):return point
    # The off-camera arrow runs around an ellipse, including the left
    # margin (x≈170) and the lower half when the reward is behind us.
    for edge in ((135,166,235,430),(1095,166,1155,430),(157,389,1123,634)):
        point=locate(g,'loot',edge,.73) or locate(g,'loot_lit',edge,.76) or locate(g,'loot_near',edge,.72)
        if point:
            x,y=point
            # The lower arc is flatter than the top one (bottom y≈548).
            ry=188 if y>360 else 244
            if .78<((x-640)/470)**2+((y-360)/ry)**2<1.18:return point

def number(text):
    return re.sub(r'\s+','',text).replace('×','x').replace('X','x').replace('：',':')

def energy(v,img,area):
    rects={'claim':((1125,20,1220,55),),'detail':((1056,26,1185,56),(1024,18,1195,61)),
           'training':((1005,24,1154,56),(950,10,1210,82))}[area]
    for rect in rects:
        try: rows=v.words(img,*rect,.76,3)
        except Exception: rows=()
        for s,_,_ in rows:
            text=number(s).replace('／','/').replace('＋','+')
            m=re.search(r'(?<!\d)(\d{1,3})/240(?!\d)\+?',text)
            if m and int(m[1])<=240:return int(m[1])

def detail_cost(v,img):
    anchored=False
    # At 3x the stamina icon can swallow the entire amount (告别与焚毁).
    # Retry the same box at 2x only for missing data, never a conflicting price.
    for scale in (3,2):
        rows=v.words(img,1030,595,1190,650,.75,scale)
        if not rows:continue
        if len(rows)>2:return None
        label,x,y=min(rows,key=lambda row:row[1])
        if len(rows)==1 and (m:=re.fullmatch(r'消耗:?[^0-9]?(30|60)',number(label))):
            return int(m[1])
        if abs(x-1094)>16 or abs(y-622)>6 or number(label) not in ('消耗','消耗:'):return None
        anchored=True
        if len(rows)==2:
            fee,u,t=max(rows,key=lambda row:row[1])
            if abs(u-1143)>12 or abs(t-y)>4:return None
            if m:=re.fullmatch(r'\D*(30|60)',number(fee)):return int(m[1])
            if re.search(r'[\d\u4e00-\u9fff]',fee):return None
    if anchored:
        # Insufficient stamina is drawn in red. The icon often merges with
        # the amount in full-line OCR. Keep the verified label as an anchor.
        digits=v.words(img,1131,609,1165,636,.83,5)
        if len(digits)==1:
            text,x,y=digits[0]
            if number(text) in ('30','60') and abs(x-1144)<=8 and abs(y-622)<=5:
                return int(number(text))
    return None

def cost(v,img,result=False):
    if not result:return detail_cost(v,img)
    rows=v.words(img,722,604,948,655,.75,3)
    for text,_,_ in rows:
        m=re.fullmatch(r'消耗:?[^0-9]?(30|60)',number(text))
        if m:return int(m[1])
    if result:
        # During the success animation OCR may split the fee across two
        # boxes. A wider crop preserves the whole line over the Retry button.
        rows=v.words(img,286,551,940,698,.75,2.5)
        if not any(s=='再来一次' and 776<=x<=845 and 648<=y<=670 for s,x,y in rows):return None
        amounts=[m[1] for s,x,y in rows if 777<=x<=844 and 614<=y<=635
                 and (m:=re.fullmatch(r'消耗:?(30|60)',number(s)))]
        if len(amounts)==1:return int(amounts[0])

_TIER_VALUE={'一':1,'—':1,'–':1,'二':2,'仁':2,'三':3,'四':4,'五':5,'六':6}


def _title_name(text):
    """Accept a unique near-match when OCR drops a stylised title glyph."""
    text=text.strip(' ·•.・-–—▪')
    if text in ALL_NAMES:return text
    ranked=sorted(((SequenceMatcher(None,text,name).ratio(),name) for name in ALL_NAMES),
                  reverse=True)
    if len(ranked)>=2 and ranked[0][0]>=.78 and ranked[0][0]-ranked[1][0]>=.20:
        return ranked[0][1]
    return None


def _parse_detail_title(title):
    # OCR also turns 二 into 仁, drops the thin 一/二, or uses a hyphen/dot.
    m=re.fullmatch(r'(.+?)[-–—·•.・▪]?(一|二|三|四|五|六|仁|—|–)阶',title.strip())
    if not m:return None
    # A lone dash may just be the separator with the tier lost.
    if m[2] in ('—','–') and m.start(2)==m.end(1):return None
    name=_title_name(m[1])
    tier=_TIER_VALUE.get(m[2])
    if name and tier:return name,tier
    return None


def detail_title(v,img):
    # Thin strokes of 一/二 can disappear during downsampling. Change the
    # sampling grid, but never infer the missing rank from the requested one.
    for box,scale in (((952,56,1192,113),2),((951,57,1210,105),2.5),((939,54,1254,109),4)):
        rows=sorted((x,y,number(s)) for s,x,y in v.words(img,*box,.75,scale)
                    if abs(y-81)<=13 and 955<=x<=1220)
        if not rows or len(rows)>3 or max(r[1] for r in rows)-min(r[1] for r in rows)>6:continue
        parsed=_parse_detail_title(''.join(r[2] for r in rows))
        if parsed:return parsed
    # The stylised 手 in 凶手的执意 can be skipped by the recogniser. A
    # contrast-enhanced pass restores it while keeping the same strict title
    # and tier checks (no guessing from the requested difficulty).
    if not isinstance(img,np.ndarray):return None
    for box in ((952,56,1192,113),(939,54,1254,109)):
        x,y,r,b=box
        roi=img[y:b,x:r]
        if not roi.size:continue
        try:enhanced=cv2.detailEnhance(roi,sigma_s=10,sigma_r=.15)
        except (AttributeError,cv2.error):return None
        for scale in (2,2.5):
            rows=sorted((x,y,number(s)) for s,x,y in
                        v.words(enhanced,0,0,roi.shape[1],roi.shape[0],.75,scale))
            if not rows or len(rows)>3 or max(r[1] for r in rows)-min(r[1] for r in rows)>8:continue
            parsed=_parse_detail_title(''.join(r[2] for r in rows))
            if parsed:return parsed

def detail(v,img,diagnostics=None):
    def missing(field):
        if diagnostics is not None:diagnostics['wait']=field
    if scene(img)!='detail':return missing('进入历练按钮')
    title=detail_title(v,img)
    if not title:return missing('副本名称和阶数')
    fee=cost(v,img)
    available=energy(v,img,'detail')
    if fee is None:return missing('单份消耗')
    if available is None:return missing('体力余额')
    if diagnostics is not None:diagnostics['wait']='两帧一致且画面有效'
    return *title,fee,available

def weekly_remaining(v,img,threshold=.78):
    """Read only the line above the weekly tiers. Zero is a valid result."""
    for box,scale in (((12,60,225,97),3),((10,61,219,97),5),((20,57,210,96),2.5)):
        row=sorted((x,y,number(s)) for s,x,y in v.words(img,*box,threshold,scale)
                   if 24<=x<=200 and abs(y-79)<=7)
        if not row or len(row)>4 or max(y for _,y,_ in row)-min(y for _,y,_ in row)>5:continue
        line=''.join(s for _,_,s in row).replace('／','/')
        match=re.fullmatch(r'本周可收取奖励次数:?([0-3])/3',line)
        if match:return int(match[1])


def weekly_snapshot(v,img):
    """Read-only probe on a weekly detail screen, including at zero stamina."""
    if scene(img)!='detail':return
    title=detail_title(v,img)
    if not title or title[0] not in GROUPS['重案回顾']:return
    count=weekly_remaining(v,img)
    if count is not None:return (*title,count)


def weekly_no_reward(v,img):
    """Only the exhausted weekly allowance prompt, never a purchase or refill."""
    rows=sorted(v.words(img,310,210,967,520,.80,2.4),key=lambda p:(p[2]//20,p[1]))
    expected=(('提示',640,276),('可获得奖励次数已满,通过无法获得奖励,是否确认进入',636,352),
              ('取消',525,427),('确认',754,427))
    if len(rows)!=len(expected):return None
    for (text,x,y),(label,u,t) in zip(rows,expected):
        if text.replace('，',',').rstrip('？?')!=label or abs(x-u)>12 or abs(y-t)>9:return None
    return (754,427)

def weekly_exit(v,img):
    """Only after a completed, explicitly rewardless run."""
    # Exclude the circular menu icons, sometimes read as a third OCR token.
    options=v.words(img,82,567,236,690,.7,2.5)
    if [s for s,x,y in options]==['继续','退出战斗']:
        _,x,y=options[-1]
        title=v.words(img,16,20,237,110,.7,2.5)
        if abs(x-127)<10 and abs(y-657)<8 and [s for s,x,y in title]==['暂停中']:
            return (127,657)
    rows=v.words(img,390,238,902,466,.7,2.5)
    if [s.rstrip('？?').replace('，',',') for s,x,y in rows]==[
            '战斗暂停中','将退出当前历练,是否确认','返回战斗','退出战斗']:
        _,x,y=rows[-1]
        if abs(x-754)<10 and abs(y-426)<8:return (754,426)

def weekly_returned_to_detail(v,img,name):
    # The fade after leaving can obscure the standard Start template.
    title=detail_title(v,img)
    if not title or title[0]!=name:return False
    if weekly_remaining(v,img,.72)!=0:return False
    return any(s=='进入历练' and abs(x-1112)<15 and abs(y-659)<9
               for s,x,y in v.words(img,970,620,1220,690,.8,2.5))

def weekly_start(v,img):
    # Only the existing party, never the adjacent quick team button.
    buttons=sorted(v.words(img,807,626,1258,687,.80,2),key=lambda row:row[1])
    if [s for s,_,_ in buttons]!=['快速编队','开始战斗']:return None
    (_,x,y),(_,u,t)=buttons
    if abs(x-918)>12 or abs(u-1143)>12 or max(abs(y-659),abs(t-659))>8:return None
    title=v.words(img,46,19,158,72,.80,2.5)
    if len(title)==1 and title[0][0]=='搭档':return (1143,659)


def training_tab(v,img):
    # Empty tuple means the list is already open. Never click an active tab
    # while its sidebar is still loading, or a task's 领取/前往 below it.
    state=scene(img)
    if state=='training':return ()
    if state not in ('roam','todo'):return None
    g=gray(img)
    if has(g,'training',.73):return None
    hits=[(x,y) for s,x,y in v.words(img,437,143,489,178,.76,3)
          if s=='历练' and abs(x-458)<=10 and abs(y-160)<=7]
    if len(hits)==1:return hits[0]


def category(v,img,group):
    if scene(img)!='training':return None
    # The sidebar moved slightly in the new Agenda layout and can be scrolled
    # or partially covered. Try the calibrated crop first, then a wider left
    # column; one exact match there is enough (we do not require a second group
    # to be readable at the same time).
    for box,threshold,scale in (((158,178,360,596),.73,3),
                                ((100,150,420,650),.70,2.5),
                                ((80,130,450,690),.64,2)):
        try: names=v.words(img,*box,threshold,scale)
        except Exception: continue
        matches=[(x,y) for s,x,y in names if s.replace(' ','')==group and x<420]
        if len(matches)==1:return matches[0]
    return None


def training_diagnostics(v,img):
    """Compact evidence for a failed training-list OCR read (never clicks)."""
    try:
        e=v.words(img,950,10,1210,82,.70,3)
        c=v.words(img,80,130,450,690,.62,2.5)
        return (f'场景={scene(img)!r}；体力={"|".join(s for s,_,_ in e)}；'
                f'分类={"|".join(s for s,_,_ in c)}')
    except Exception as exc:
        return f'诊断读取失败：{exc!r}'


def training_choice(v,img,group,name,unit):
    """Read the selected category + Vitality; or use an already visible target.

    The new Agenda can sit on the Training Target view, where the category
    sidebar is hidden but the wanted dungeon's 前往 link is already on screen.
    An empty category point means "do not click a category first".
    """
    if scene(img)!='training':return None
    funds=energy(v,img,'training')
    if funds is None:return None
    if funds<unit:return (),funds
    loc=category(v,img,group)
    if loc:return loc,funds
    if destination(v,img,name):return (),funds
    return None


def destination(v,img,name):
    if scene(img)!='training':return None
    # Cards show the name above and 前往 at their base. Some tabs instead list rows.
    # 日常筹备 / 潜质探索 use a compact grid of cards (3 across).
    grid=v.words(img,354,188,1119,583,.73,2)
    for s,x,y in grid:
        if s!=name:continue
        links=[(u,t) for text,u,t in grid if text=='前往' and abs(u-x)<54 and 69<t-y<109]
        if len(links)==1:return links[0]
    cards=v.words(img,354,188,1113,236,.73,3)
    for s,x,y in cards:
        if s!=name:continue
        buttons=v.words(img,354,526,1113,578,.75,3)
        dest=[(u,t) for text,u,t in buttons if text=='前往' and abs(u-x)<84]
        return dest[0] if len(dest)==1 else None
    rows=grid
    for s,x,y in rows:
        if s==name and x<720:
            dest=[(u,t) for text,u,t in rows if text=='前往' and u>840 and abs(t-y)<21]
            if len(dest)==1:return dest[0]

@dataclass(frozen=True)
class Bill:
    available:int
    unit:int
    selected:int
    maximum:int
    def choose(self,left,double):
        return min(self.maximum,2 if double else 1,min(left,self.available)//self.unit)

def bill(v,img):
    if scene(img)!='claim':return None
    g=gray(img)
    available=energy(v,img,'claim')
    if available is None:return None
    rows=v.words(img,446,293,697,442,.73,3)
    charges={}
    for s,x,y in rows:
        m=re.fullmatch(r'消耗[^0-9]{0,3}(\d{2,3})获取(2倍)?奖励',number(s))
        if m:
            slot=2 if m[2] else 1
            if abs(y-(320 if slot==1 else 408))>10 or slot in charges:return None
            charges[slot]=int(m[1])
    if charges.get(1) not in (30,60):return None
    checked=[i for i,y in ((1,319),(2,408)) if locate(g,'radio',(856,y-18,898,y+19),.88)]
    opt1=has(g,'opt1',.76)
    opt2=has(g,'opt2',.76)
    if 2 in charges or opt2:
        if not opt1 or not opt2 or charges.get(2)!=charges[1]*2:return None
        if len(checked)==1:return Bill(available,charges[1],checked[0],2)
        return None
    # 重案回顾 only offers a single 60-stamina claim tier; there is no ×2 row
    # or second radio. Requiring both tiers here made that reward unclaimable.
    # The selected blue row can also dim its ×1 contrast below has()'s std
    # check, so the OCR charge row and single tier are the authority here.
    if charges[1]!=60:return None
    if len(checked)==1 and checked[0]==1:return Bill(available,60,1,1)
    if not checked:return Bill(available,60,1,1)
    return None


def weekly_decline(v,img):
    """Only the left opt-out on a verified 60-energy single-tier weekly bill."""
    b=bill(v,img)
    if not b or b.unit!=60 or b.maximum!=1:return None
    labels=v.words(img,350,455,939,552,.70,3)
    if [s for s,x,y in labels]!=['放弃奖励','领取奖励']:return None
    if all(abs(x-u)<=10 and abs(y-509)<=9 for (_,x,y),u in zip(labels,(525,755))):
        return (525,509)


def weekly_decline_confirm(v,img):
    rows=v.words(img,382,244,897,480,.72,2.5)
    if len(rows)!=3:return None
    expected=(('将放弃奖励并退出当前历练,是否确认?',636,352),('取消',525,427),('确认',754,427))
    for (text,x,y),(label,u,t) in zip(rows,expected):
        if text.replace('，',',').replace('？','?')!=label or abs(x-u)>10 or abs(y-t)>9:
            return None
    return (754,427)


def map_line(rows,label):
    """Join only adjacent OCR fragments on one line in the map sidebar."""
    if not rows or ''.join(s for s,x,y in rows)!=label:return False
    ys=[y for s,x,y in rows]
    return max(ys)-min(ys)<=7 and all(8<=b[1]-a[1]<=90 for a,b in zip(rows,rows[1:]))


def map_cost(v,img,evidence=None):
    """Confirm one fee on this frame. Never resolve a contradiction by voting."""
    def read(label,box,scale,threshold):
        rows=v.words(img,*box,threshold,scale)
        if evidence is not None:
            detail=' '.join(f'{text[:14]}@{x},{y}' for text,x,y in rows[:4]) or '空'
            evidence.setdefault('cost_ocr',[]).append(f'{label} {detail}')
        return sorted((x,y,number(s)) for s,x,y in rows if abs(y-614)<=12)

    anchored=False
    seen=None
    for box,scale in (((973,588,1197,636),3),((993,594,1180,634),2)):
        rows=read(f'{scale}倍',box,scale,.76)
        if not rows:continue
        line=''.join(s for x,y,s in rows)
        amounts=re.findall(r'\d+',line)
        if amounts:
            if len(amounts)!=1 or amounts[0] not in ('30','60'):return None
            if seen and amounts[0]!=seen:return None
            seen=amounts[0]
        # Misaligned fragments or icon noise need a new observation. Keep
        # the numeric evidence above, including on a rejected line.
        if max(y for x,y,s in rows)-min(y for x,y,s in rows)>7:continue
        if re.fullmatch(r'消耗[精体]力:?[^0-9]?(30|60)',line):
            # Joining unrelated boxes across the icon can invent a fee.
            # Confirm split digits in the amount crop, keeping seen as a veto.
            if rows[-1][2].endswith(seen):return int(seen)
            if abs(rows[0][0]-1055)<=24:anchored=True
        if re.fullmatch(r'消耗[精体]力:?[^0-9]?',line) and abs(rows[0][0]-1055)<=24:
            anchored=True

    # Isolate the text and digits on opposite sides of the blue stamina icon.
    # Neither the plan nor a bare number can stand in for the missing label.
    if not anchored:
        label=read('标签',(997,588,1101,636),4,.82)
        if not label or not re.fullmatch(r'消耗[精体]力:?', ''.join(s for x,y,s in label)):return None
        if abs(label[0][0]-1055)>26:return None
    digits=read('金额',(1113,598,1153,631),5,.85)
    if len(digits)==2:
        (x,y,a),(u,t,b)=digits
        if len(a)!=1 or len(b)!=1 or abs(y-t)>4 or not 5<=u-x<=15:return None
        x,s=(x+u)/2,a+b
    elif len(digits)==1:
        x,y,s=digits[0]
    else:return None
    if seen and s!=seen:return None
    if s in ('30','60') and abs(x-1128)<=10:return int(s)


def travel(v,img,plan,evidence=None):
    def wait(reason):
        if evidence is not None:evidence['wait']=reason
    if evidence is not None:
        evidence.pop('wait',None)
        evidence.pop('cost_ocr',None)
    if scene(img)!='map':return wait('未识别到副本地图')
    titles=sorted(v.words(img,922,20,1209,66,.76,3),key=lambda p:p[1])
    if not titles:
        titles=sorted(v.words(img,915,14,1210,72,.76,2),key=lambda p:p[1])
    if not map_line(titles,plan.name):
        actual=''.join(s for s,x,y in titles)[:16] or '未读到'
        return wait(f'地图副本名称未匹配「{plan.name}」，识别为「{actual}」')
    fee=map_cost(v,img,evidence)
    if fee!=plan.unit:
        actual=f'{fee} 点' if fee is not None else '未读到完整费用'
        return wait(f'地图费用未匹配每份 {plan.unit} 点，{actual}')
    if evidence is not None:evidence.pop('cost_ocr',None)
    g=gray(img)
    if has(g,'travel',box=MAP_TRAVEL_BOX):return (1087,658)
    # Keep the one-button map distinct from the pair that leads to a nearby pin.
    buttons=sorted(v.words(img,910,637,1258,685,.80,2.5),key=lambda p:p[1])
    if map_line(buttons,'快速移动'):
        x=sum(len(s)*u for s,u,y in buttons)/4
        # A readable label can remain behind a dimmed modal.
        if (abs(x-1087)<20 and all(abs(y-658)<10 for s,u,y in buttons)
                and np.median(g[650:666,1041:1134])>=.74*np.median(T['travel'])):
            return (1087,658)
    elif len(buttons)==2:
        (left,x,y),(right,u,t)=buttons
        if (left=='前往' and right in ('追踪','取消追踪') and abs(x-994)<20
                and abs(u-1169)<20 and abs(y-660)<10 and abs(t-660)<10):
            return (994,659)
    return wait('未确认「快速移动」或「前往」与追踪按钮')

def cafe_exit_dialog(v,img):
    rows=sorted(v.words(img,370,242,921,472,.85,2),key=lambda p:(p[2]//40,p[1]))
    expected=(('结束经营',640,276),('是否退出咖啡工坊',636,352),('返回',526,427),('退出',754,427))
    return len(rows)==4 and all(s.rstrip('？?')==label and abs(x-u)<14 and abs(y-t)<10
                                for (s,x,y),(label,u,t) in zip(rows,expected))

def pin_dialog(v,img):
    # Only the free travel confirmation after 前往. Never accept generic dialogs.
    body=v.words(img,376,320,919,387,.85,2.5)
    if len(body)!=1:return None
    line,x,y=body[0]
    if line.rstrip('？?')!='是否快速移动到距离最近的思维图钉处并追踪目标' or abs(x-640)>15 or abs(y-352)>9:return None
    heading=v.words(img,428,253,852,309,.85,2.5)
    if [s for s,_,_ in heading]!=['提示']:return None
    buttons=sorted(v.words(img,430,397,848,462,.85,2.5),key=lambda p:p[1])
    if len(buttons)!=2:return None
    (left,x,y),(right,u,t)=buttons
    if (left,right)==('取消','确认') and abs(x-526)<12 and abs(u-754)<12 and abs(y-427)<10 and abs(t-427)<10:
        return (754,427)

def wolf_target(img,plan):
    """The tracked wolf badge, never the story quest diamond or the exit."""
    if plan.name!='狼王的狩猎' or navigation(img)!='world':return None
    g=gray(img)
    hud=locate(g,'wolf',(155,100,1130,580),.73)
    mini=locate(g,'wolf_mini',(63,31,192,160),.70)
    if mini and (mini[0]-126)**2+(mini[1]-95)**2>59**2:mini=None
    if hud or mini:return hud,mini

def wolf_distance(reader,img,hud):
    if not hud:return None
    x,y=hud
    words=reader.words(img,x-34,y+15,x+34,y+33,.80,3.5)
    if len(words)==1:
        match=re.fullmatch(r'(\d{1,3})[mM]',words[0][0])
        if match and int(match[1])<=160:return int(match[1])

def clock_mask(img):
    b,g,r=cv2.split(img)
    return ((b>209)&(g>164)&(r>143)&(cv2.subtract(b,r)>=12)).astype('uint8')


def intent_gate(img):
    """Find an aligned double-ring training dial on the world HUD."""
    if navigation(img)!='world':return None
    mask=clock_mask(img[125:615,330:950])
    if cv2.countNonZero(mask)<200:return None
    small=cv2.resize(mask.astype('f'),(310,245),interpolation=cv2.INTER_AREA)
    candidates=[]
    for r in range(24,95,2):
        center=r+4
        template=np.zeros((2*center+1,)*2,np.float32)
        for radius in (r,round(.52*r)):
            cv2.circle(template,(center,center),radius,1,max(2,r//12))
        _,score,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(small,template,cv2.TM_CCOEFF_NORMED))
        if score>=.34:candidates.append((score,2*(u+center),2*(v+center),2*r))
    # Even one isolated circle can score >0.6. Check angular coverage of
    # both bands independently, with a darker gap between them.
    theta=np.arange(72)*(np.pi/36)
    dx,dy=np.cos(theta),np.sin(theta)
    def coverage(x,y,radius):
        radii=radius+np.arange(-4,5)[:,None]
        return mask[np.rint(y+radii*dy).astype(int),np.rint(x+radii*dx).astype(int)].any(axis=0).mean()
    # A sharp inner ring can outrank the full gate at a different scale.
    for score,x,y,r in sorted(candidates,reverse=True):
        if abs(x+330-640)>110 or not 245<=y+125<=470:continue
        rings=min(coverage(x,y,.52*r),coverage(x,y,r))
        if rings<.45:continue
        # The lit spokes at 证人的裁决 occupy over half the gap. Require
        # nearly complete rings and a strong template match in that case.
        gap=coverage(x,y,.76*r)
        if gap<=.40 or (score>=.42 and rings>=.85 and gap<=.65):
            return x+330,y+125,r


def hourglass_center(mask):
    """Locate the paired rails independently of the horizontal ribbon of light."""
    joined=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
    # At close range the bright glass itself can join the rails. A wider
    # opening separates them again without losing distant silhouettes.
    hits=[]
    for width in (25,65):
        hits.extend(_hourglass_candidates(mask,joined,width))
    # One rail may split into several bright strips. Reject separate gates.
    if hits:
        xs,ys=zip(*hits)
        if max(xs)-min(xs)<=20 and max(ys)-min(ys)<=20:
            return sum(xs)//len(xs)


def _hourglass_candidates(mask,joined,width):
    rails=cv2.morphologyEx(joined,cv2.MORPH_OPEN,np.ones((3,width),np.uint8))
    bars=[(int(x+w//2),int(y+h//2),int(w)) for x,y,w,h,_ in
          cv2.connectedComponentsWithStats(rails)[2][1:] if w>=32 and h<=.48*w]
    centers=[]
    for x,y,w in bars:
        for u,v,b in bars:
            gap=v-y
            if not 56<=gap<=390 or abs(u-x)>.23*gap:continue
            if not (.43*gap<w<.84*gap and .43*gap<b<.84*gap and .68<w/b<1.5):continue
            cx=(x+u)//2
            dx=round(gap*.39)
            pad=round(gap*.09)
            if y<pad or v+pad>mask.shape[0] or cx<dx or cx+dx>mask.shape[1]:continue
            cut=mask[y-pad:v+pad,cx-dx:cx+dx]
            shape=cv2.resize(cut.astype('f'),(20,30),interpolation=cv2.INTER_AREA)
            if any(cv2.matchTemplate(view,T['hourglass_profile'],cv2.TM_CCOEFF_NORMED)[0,0]>.61
                   for view in (shape,shape[:,::-1])):
                centers.append((cx,(y+v)//2))
    return centers


def clock_center(img):
    """Find a single floating gate by its lit canopy, pillars and tapered foot.
    Side views have no dial. Ignore the quest diamond and the reward badge.
    """
    mask=clock_mask(img)
    joined=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((7,5),np.uint8))
    stats=cv2.connectedComponentsWithStats(joined)[2]
    candidates=[]
    for x,y,w,h,area in stats[1:]:
        if h<175 or not .17*h<=w<=.52*h or area<.20*w*h:continue
        shape=cv2.resize(mask[y:y+h,x:x+w].astype('f'),(16,40),interpolation=cv2.INTER_AREA)
        if not .18<shape.mean()<.64:continue
        if any(cv2.matchTemplate(shape,t,cv2.TM_CCOEFF_NORMED)[0,0]>.66 for t in T['gate_profiles']):
            candidates.append(int(x+w//2))
    if len(candidates)==1:return candidates[0]
    if not candidates:return hourglass_center(mask)


def clock_in_front(img,*,approaching=False):
    """Allow a short approach only on an aligned gate in the open world."""
    if navigation(img)!='world':return False
    center=clock_center(img)
    # A tall gate shifts left in third person as the character approaches.
    return center is not None and abs(center-640)<=(150 if approaching else 110)


def gate_glow(img):
    """Partial view after moving toward an already identified entrance."""
    if navigation(img)!='world':return False
    b,_,r=cv2.split(img[75:340,330:880])
    lit=(b>=190)&(r>=115)&(b.astype(np.int16)-r>=12)
    if not all(lit[i:i+60].mean()>.055 for i in range(0,210,60)):return False
    return 430<np.nonzero(lit)[1].mean()+330<835

def gate(v,img,plan):
    # A direct teleport can put the name right below the top HUD. On
    # illuminated walls the gold family line may disappear, so verify
    # the wolf badge immediately above its exact title instead.
    words=v.words(img,293,27,960,392,.73,2)
    for s,x,y in words:
        if s!=plan.name:continue
        if any(t==plan.group and abs(u-x)<30 and 10<b-y<45 for t,u,b in words):return x,y
        if s=='狼王的狩猎' and y>=45 and locate(gray(img),'wolf',(x-24,y-45,x+24,y-6),.72):return x,y

def reward_amounts(v,img,items):
    """Only explicit name × count lines on an independently verified receipt."""
    from silver_match import ITEMS,clean
    # Icon-only rewards and ambiguous duplicates use the user's configured
    # minimum instead. Never interpret the fee, multiplier or bag total.
    names={clean(ITEMS[k]):k for k in items}
    values={}
    rows=[(clean(t),x,y) for t,x,y in v.words(img,126,156,1154,545,.90,1.35)
          if 126<=x<=1154 and 156<=y<=545]
    for text,x,y in rows:
        if text in names:
            # Some OCR passes split the count from the name on one line.
            nearby=[t for t,u,b in rows if 25<=u-x<=135 and abs(y-b)<=7]
            if len(nearby)!=1 or not re.fullmatch(r'[×xX][1-9][0-9]{0,5}',nearby[0]):
                values[names[text]]=None
                continue
            text+=nearby[0]
        match=re.fullmatch(r'(.+?)[×xX]([1-9][0-9]{0,5})',clean(text))
        if match and match[1] in names:
            key=names[match[1]]
            values[key]=int(match[2]) if key not in values else None
    return {k:n for k,n in values.items() if n is not None}


def receipt(v,img):
    if scene(img)!='result':return None
    count=2 if has(gray(img),'x2',.72,(300,256,972,504)) else 1
    charge=cost(v,img,True)
    if charge:return charge,count


def weekly_receipt(v,img):
    """Single-tier 重案回顾 completion page (after the one ×60 claim).

    Unlike a normal gauntlet result it has no 再来一次/退出 buttons, only a
    centred Confirm button under the obtained rewards. OCR just that button;
    callers only use this after their own weekly claim.
    """
    if scene(img)=='result':return None
    for box,scale in (((440,560,840,710),2.5),((400,540,880,715),1.8)):
        try: words=v.words(img,*box,.68,scale)
        except Exception: words=[]
        hits=[(x,y) for t,x,y in words
              if t in ('确认','确定','完成','确认领取','确认奖励','确认完成','继续')
              or ('确认' in t and len(t)<=6)]
        if len(hits)==1:return hits[0]
