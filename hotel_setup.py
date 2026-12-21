"""Verified pre-stay choices. All points here refer to the 1280 x 720 viewport."""
import unicodedata
import cv2
import numpy as np
from hotel_route import match

ROMAN=('', 'I','II','III','IV','V')
TIERS=('辉煌岁月层级','窃语与秘辛层级','摩登时代层级')
TEAMS=('首个可用推荐','推荐队伍 1','推荐队伍 2','推荐队伍 3','手动编队')


class StayRetry:
    """A retry belongs to one uninterrupted view of the same stay button."""
    def __init__(self):
        self.point=None
        self.presses=0

    def cancel(self):
        self.point=None

    def record(self,point,now):
        if self.presses==0:self.point=point
        self.presses+=1
        self.ready_at=now+3.
        self.confirm_at=None
        if self.presses>=3:self.cancel()

    def matches(self,point):
        return bool(self.point and point and max(abs(a-b) for a,b in zip(self.point,point))<=6)

    def poll(self,now,read_point):
        if not self.point:return
        point=read_point()
        if not self.matches(point):
            self.cancel()
            return
        if now<self.ready_at:return
        if self.confirm_at is None:self.confirm_at=now+.35
        elif now>=self.confirm_at:return point


def migrate_hotel(cfg,data):
    if data.get('hotel_glory') is True and 'hotel_level' not in data:
        cfg['hotel_level']=TIERS[0]


def names(v,img,rect,scale=2):
    return [unicodedata.normalize('NFKC',s) for s,_,_ in v.words(img,*rect,.75,scale)]


def header(v,img):
    text=names(v,img,(20,14,282,74))
    # At 1080p the second pass often restores 伯 in the title. Require
    # an exact read, and never discard a contradictory tier.
    if '希尔伯特旅馆' not in text and ('希尔怕特旅馆' in text or any(t in TIERS for t in text)):
        check=names(v,img,(20,14,282,74),1.5)
        if any(t in TIERS and t not in check for t in text):return []
        text=check
    return text if '希尔伯特旅馆' in text else []


def level_info(v,img):
    titles=header(v,img)
    if not titles:return None
    info=names(v,img,(932,58,1190,123))
    tiers=[t for t in titles if t in TIERS and t in info]
    labels=[t[2:] for t in info if t.startswith('难度')]
    if len(tiers)!=1 or len(labels)!=1:return None
    numeral=labels[0]
    # Scaled III can be read as IIIII. Only accept this ambiguity if the
    # three strokes AND the independently selected third tab agree.
    repeated=numeral in ('IIII','IIIII')
    if repeated:rank=3
    elif numeral in ROMAN[1:]:rank=ROMAN.index(numeral)
    else:return None
    # OCR confuses II with III. Verify the six-pixel spacing of the gold stems.
    if rank<=3:
        bars=img[95:110,990:1010].mean(axis=2)
        stems=[bool(((bars[:,x-1:x+2]>150).sum(axis=0)>5).any()) for x in (4,10,16)]
        rank=sum(stems)
        if not rank or stems!=[i<rank for i in range(3)]:return None
        if repeated and rank!=3:return None
    if not difficulty_point(img,rank):return None
    # Light under the active tab is independent of the OCR and the digit strokes.
    glow=[img[670:679,x-8:x+12].mean() for x in range(110,871,190)]
    if repeated and glow[2]<=max(glow[:2]+glow[3:])+4:return None
    if glow[rank-1]>=max(glow)-4:return tiers[0],rank


def tier_target(v,img,tier):
    if header(v,img)!=['希尔伯特旅馆'] or tier not in TIERS:return None
    rows=v.words(img,682,497,1275,690,.75,2)
    hits=[(x,y) for s,x,y in rows if s==tier]
    if len(hits)==1:return hits[0]


def difficulty_point(img,rank):
    if not 1<=rank<=5:return None
    x=110+(rank-1)*190
    # Unavailable tiers replace the difficulty caption with a dim padlock.
    block=img[627:675,x-60:x+60]
    if np.count_nonzero(block.min(axis=2)>160)<100:return None
    return x,654


def recommended_row(v,img,g,mode):
    # Read the active button, not the row number alone. A missing character
    # leaves the row visible with a grey 缺少主控 button.
    rows=v.words(img,725,219,884,509,.78,1.8)
    for i in range(3):
        if mode not in (0,i+1):continue
        y=264+i*102
        if match(g,'apply',0,i*102) and any(t=='应用' and abs(x-803)<11 and abs(u-y)<8 for t,x,u in rows):
            return i


def portraits(img,row):
    y=264+102*row
    return [img[y-15:y+15,x-15:x+15].copy() for x in (462,550,615,680)]


def team_matches(img,faces):
    if len(faces)!=4:return False
    for x,face in zip((993,1072,1137,1204),faces):
        area=img[571:617,x-23:x+23]
        if face.std()<10 or max(cv2.minMaxLoc(cv2.matchTemplate(
                area,cv2.resize(face,(s,s)),cv2.TM_CCOEFF_NORMED))[1]
                for s in (28,30,32,34,36,38,40))<.74:return False
    return True


def empty_party(g):
    # The main role and each partner show a white plus on a vacant slot.
    # Never replace even one assigned role just because the CTA is disabled.
    plus=np.zeros((18,18),np.uint8)
    plus[8:10,:]=plus[:,8:10]=255
    return all(cv2.minMaxLoc(cv2.matchTemplate(
        g[580:606,x-13:x+13],plus,cv2.TM_CCOEFF_NORMED))[1]>.78
        for x in (993,1072,1137,1204))


def configurable_drops(v,img):
    # Some levels only show fixed rewards. Only the rotating-arrows tile
    # next to the two books opens the seven-item selector.
    arrow=img[315:347,1166:1199]
    return (arrow.std(axis=(0,1)).mean()>12 and
            '住宿激励' in names(v,img,(943,265,1093,304)))


class StaySetup:
    """Plan one step at a time. Re-read the level before registration."""
    def __init__(self):
        self.context=None
        self.current_level=None
        self.faces=[]
        self.reason=''

    def block(self,reason):
        self.reason=reason
        return None

    def choose(self,v,img,g,cfg,sent,drops):
        from hotel_chest import drop_dialog,choose_drops
        self.reason=''
        self.current_level=None
        target=cfg.get('hotel_level','')
        rank=cfg.get('hotel_difficulty',0)
        team=cfg.get('hotel_team',0)
        if target not in ('',*TIERS) or rank not in range(len(ROMAN)) or team not in range(len(TEAMS)):
            return self.block('关卡、难度或队伍设置无效，请重新选择')
        if v is None:return None
        if drop_dialog(v,img):
            if drops and '打开通关奖励选择' in sent:
                return choose_drops(v,img,drops)
            if '取消' in names(v,img,(400,472,881,545)):return '返回层级核对奖励',(525,508)
            return None
        if match(g,'preset') and match(g,'main_badge'):
            if '打开推荐搭档' not in sent:
                return '返回层级核对阵容',(984,169)
            if any(k.startswith('应用推荐队伍') for k in sent):
                return self.block('推荐列表仍在，请手动核对阵容')
            row=recommended_row(v,img,g,team)
            if row is None:return self.block('没有符合设置的可用推荐队伍，未入住')
            self.faces=portraits(img,row)
            return f'应用推荐队伍 {row+1}',(803,264+102*row)
        if match(g,'roster') and match(g,'partners'):
            return '返回层级检查编队',(1227,41)
        info=level_info(v,img)
        self.current_level=info
        if not info:
            if target:
                p=tier_target(v,img,target)
                if p:return target,p
            return None
        tier,current=info
        if target and tier!=target:
            if self.context:return self.block('层级发生变化，已取消入住')
            return '返回旅馆大厅',(1231,43)
        if self.context and self.context!=info:
            return self.block('关卡或难度发生变化，已取消入住')
        if rank and current!=rank:
            p=difficulty_point(img,rank)
            if not p:return self.block(f'{tier} · 难度 {ROMAN[rank]} 未解锁或无法确认，未入住')
            return '选择难度 '+ROMAN[rank],p
        self.context=info
        buttons=[(s,(x,y)) for s,x,y in v.words(img,705,590,1275,702,.90,1.5)
                 if s in ('登记入住','续订客房','配置阵容') and 750<x<1240 and 610<y<685]
        if len(buttons)!=1:return None
        action,point=buttons[0]
        if action=='续订客房':
            if drops:return self.block('续订客房无法更换通关奖励')
            return action,point
        if drops and '确认通关奖励' not in sent and not configurable_drops(v,img):
            return self.block('当前难度未显示可选通关奖励，请沿用游戏所选')
        if self.faces and not team_matches(img,self.faces):
            return self.block('主控或协战与推荐队伍不符，未入住')
        if action=='配置阵容':
            if not empty_party(g):
                return self.block('保留已有角色，请手动补齐阵容，未入住')
            if team==4:return self.block('当前阵容为空，请手动编队')
            if '推荐搭档' in names(v,img,(944,508,1250,565)):
                return '打开推荐搭档',(1185,540)
            return None
        if drops and '确认通关奖励' not in sent:return '打开通关奖励选择',(1182,333)
        return action,point
