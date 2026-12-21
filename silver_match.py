"""Offline, read-only SilverWiki facts. Account counts only come from the game."""
from functools import lru_cache
from dataclasses import dataclass
from pathlib import Path
import json
import re
import unicodedata
from zipfile import BadZipFile

import cv2
import numpy as np

DATA=json.loads(Path(__file__).with_name('silver_index.json').read_bytes())
ITEMS=DATA['items']
TARGETS=DATA['targets']
ROLES=DATA['roles']
BY_ITEM={item:title for title,ids in TARGETS.items() for item in ids}
CENTRES={'gift':(342,640,938),'cards':(332,640,948)}


def clean(text):
    return ''.join(unicodedata.normalize('NFKC',text).split())


def _cards(stage):
    index={}
    for cid,(title,attr) in DATA[stage].items():
        key=clean(title)
        # A name shared by different catalysts is not a stable identity.
        if key in index:
            index[key]=None
            continue
        score=attr if stage=='gift' else {
            '主控 · 增益':4,'主控 · 特效':3,'协战 · 增益':2,'协战 · 生存':1
        }.get(attr,0)
        index[key]=(cid,title,score)
    return index


CARD_INDEX={s:_cards(s) for s in CENTRES}


@dataclass(frozen=True)
class Offer:
    stage:str
    cid:str
    title:str
    base:int
    level:int=0
    previous:int=0

    @property
    def tags(self):
        return DATA['hotel_effects'][self.stage][self.cid]


def read_offers(stage,reader,img,*,retry=False):
    """Identify three cards. Same-name catalysts need both badges in their own column."""
    if stage not in CENTRES or reader is None:return None
    xs=CENTRES[stage]
    y1,y2=(265,305) if stage=='gift' else (264,325)
    slots=[[],[],[]]
    levels=[[],[],[]]
    scale=(3. if retry else 2.) if stage=='gift' else 1.75
    for text,x,y in reader.words(img,205,y1,1075,y2,.80,scale):
        if not y1<=y<y2:continue
        i=min(range(3),key=lambda j:abs(xs[j]-x))
        if abs(xs[i]-x)>60:continue
        text=clean(text)
        if stage=='cards' and abs(y-281)<10:
            lv=re.fullmatch(r'Lv([1-3])(?:[>›→]Lv([2-3]))?',text,re.I)
            if not lv:return None
            a,b=lv.groups()
            if b and int(b)!=int(a)+1:return None
            levels[i].append((int(b or a),int(a) if b else 0))
        else:
            # The recognizer mixes traditional and simplified glyphs on this row.
            if stage=='cards':text=text.replace('煙','烟')
            slots[i].append(text)
    if any(len(slot)!=1 for slot in slots):return None
    titles=[slot[0] for slot in slots]
    if len(set(titles))!=3:return None
    if stage=='gift' or not any(levels):
        cards=[CARD_INDEX[stage].get(t) for t in titles]
        # A thin stroke in 鸣铳 disappears at 2x on some frames. Use a fresh
        # full row at 3x only if the other two identities are unchanged.
        if stage=='gift' and not retry and cards.count(None)==1:
            other=read_offers(stage,reader,img,retry=True)
            if other and all(not card or card[0]==new.cid for card,new in zip(cards,other)):
                return other
        if not all(cards):return None
        return tuple(Offer(stage,*item) for item in cards)
    if not all(len(l)==1 for l in levels):return None
    # At the last upgrade the two badges move up to make room for the icons.
    rows=reader.words(img,205,420,1075,492,.80,1.75)
    result=[]
    for i,x in enumerate(xs):
        badges=sorted((u,y,clean(t)) for t,u,y in rows if abs(u-x)<115)
        if len(badges)!=2:return None
        (u,y,a),(v,z,b)=badges
        if abs(u-x+49)>20 or abs(v-x-49)>20 or abs(y-z)>6 or min(abs(y-443),abs(y-474))>9:
            return None
        matches=[(cid,name) for cid,(name,tag) in DATA['cards'].items()
                 if clean(name)==titles[i] and clean(tag)==a+'·'+b]
        if len(matches)!=1:return None
        result.append(Offer(stage,*matches[0],30,*levels[i][0]))
    return tuple(result)


class HotelBuild:
    """Per-stay evidence. Never carry a recognizer guess across stays."""
    def __init__(self):
        self.team=()
        self.sample=None
        self.next_scan=0.
        self.buffs={}
        self.interrupt()

    def interrupt(self):
        self.sample=None
        self.offers=self.picked=self.confirmed=None

    def observe_party(self,img,now):
        if now<self.next_scan or not isinstance(img,np.ndarray) or img.shape!=(720,1280,3):return
        # These are the hotel HUD slots, not the selected recommendation.
        # Only use known portraits seen twice. Empty slots add no affinity.
        ids=[]
        for x,y,s in ((130,534,21),(196,589,18),(149,658,18),(79,607,18)):
            crop=img[y-s:y+s,x-s:x+s]
            hit=portrait_hint(cv2.resize(crop,(42,43)),runtime=True)
            ids.append(hit[0] if hit else None)
        seen=tuple(ids)
        self.next_scan=now+.25
        if not seen[0] or len(set(filter(None,seen)))!=sum(bool(k) for k in seen):
            self.sample=None
            return
        if seen==self.sample:
            self.team=seen
            self.next_scan=now+5.
        elif self.team!=seen:self.team=()
        self.sample=seen

    def remember(self,offer,level):
        self.buffs[offer.stage,offer.cid]=level

    def observe_page(self,stage):
        # A click alone does not grant a buff. Require a delivered confirmation
        # followed by a different verified page. Ignore transient blank frames.
        if not stage:
            self.offers=self.picked=None
            return
        if self.confirmed and stage!=self.confirmed.stage:
            if stage in ('gift','cards','card_notice','souvenir','doors','shop_exit','approach','start'):
                self.remember(self.confirmed,self.confirmed.level or 1)
            self.confirmed=None
        if self.picked and stage!=self.picked.stage:self.picked=None
        if self.offers and stage!=self.offers[0].stage:self.offers=None

    def choose(self,offers):
        if not offers:return None
        traits={}
        for (stage,cid),level in self.buffs.items():
            for tag in DATA['hotel_effects'][stage][cid]:
                traits[tag]=max(level,traits.get(tag,0))
        # The upgrade row also proves existing buffs on mid-stay takeover.
        for card in offers:
            if card.previous:
                for tag in card.tags:traits[tag]=max(card.previous,traits.get(tag,0))
        main=ROLES[self.team[0]] if self.team else None
        partners=[ROLES[k] for k in self.team[1:] if k]
        def score(card):
            tags=card.tags
            value=card.base
            owner=DATA['exclusive'].get(card.cid) if card.stage=='gift' else None
            if owner:
                if not main or owner not in self.team:return -1
                value+=65 if owner==self.team[0] else 24
            if main:
                if main['element'] in tags:value+=28
                if any(p['element'] in tags for p in partners):value+=12
                if '技能' in tags and '战技' in main['role']:value+=8
                if '谐振' in tags and '谐振' in main['role']:value+=8
                if '奇袭技' in tags:value+=4*len(partners)
            # Prefer finishing an upgrade and reinforcing a mechanic in use.
            # Never count the offered next level as an already held buff.
            value+=9*card.previous+3*card.level
            linked=max((traits.get(t,0) for t in tags if t in ('高频','低频','破韧','持续')),default=0)
            if linked:value+=(45+15*linked if card.stage=='gift' else 8*linked)
            if any(t in traits for t in tags if t in ('普攻','技能','绝技','暴击','护盾','治疗')):value+=10
            return value
        scores=list(map(score,offers))
        best=max(range(3),key=lambda i:(scores[i],i==1))
        return best if scores[best]>0 else None


def card_choice(stage,reader,img,build=None):
    """Return a position only after all three identities have been resolved."""
    build=build or HotelBuild()
    offers=read_offers(stage,reader,img)
    if offers and offers==build.offers:
        for card in offers:
            if card.previous:build.remember(card,card.previous)
    build.offers=offers
    best=build.choose(offers)
    if best is None:return None
    return CENTRES[stage][best],offers[best].title


def read_inventory(reader,img):
    """Read the selected item's detail panel twice at different OCR scales."""
    header={clean(t) for t,_,_ in reader.words(img,0,0,190,80,.80,2.)}
    if '背包' not in header:return None
    by_name={clean(n):k for k,n in ITEMS.items()}
    readings=[]
    for scale in (2.,3.):
        rows=reader.words(img,925,85,1215,226,.86,scale)
        # The book title and tier often arrive as two boxes on one line.
        # Require the full item name, including its tier, at both scales.
        parts=sorted((x,y,clean(t)) for t,x,y in rows if 94<=y<=127 and x<1110 and clean(t)!='养成材料')
        if not parts or max(p[1] for p in parts)-min(p[1] for p in parts)>6:return None
        title=''.join(p[2] for p in parts)
        title=re.sub(r'^[《(]?万物研究》','《万物研究》',title)
        item=by_name.get(title)
        counts=[clean(t) for t,x,y in rows if 185<=y<=221 and x<1060]
        if not item or len(counts)!=1:return None
        m=re.fullmatch(r'[xX×]([1-9][0-9]{0,4})',counts[0])
        if not m:return None
        readings.append((item,int(m[1])))
    return readings[0] if readings[0]==readings[1] else None


@lru_cache(maxsize=1)
def _heads():
    with np.load(Path(__file__).with_name('silver_heads.npz'),allow_pickle=False) as data:
        return {s:data[s] for s in data.files}


def portrait_hint(crop,*,runtime=False):
    """Rank every known skin, including roles with no configured override."""
    if (not isinstance(crop,np.ndarray) or crop.shape!=(43,42,3)
            or crop.dtype!=np.uint8 or crop.std()<10):return None
    try:heads=_heads()
    except (OSError,ValueError,BadZipFile,EOFError):return None
    # The hero thumbnail in the right-hand slot and the top slot differs
    # slightly in scale. Compare a skin's best score, never two copies of it.
    variants=[cv2.resize(crop,(w,w+1),interpolation=cv2.INTER_AREA) for w in (21,23)]
    scores=[]
    for rid,r in ROLES.items():
        for sid in r['skins']:
            ref=heads.get(sid)
            if ref is None or ref.shape!=(15,15,3) or ref.dtype!=np.uint8:return None
            best=-2.
            for small in variants:
                _,corr,_,(x,y)=cv2.minMaxLoc(cv2.matchTemplate(small,ref,cv2.TM_CCOEFF_NORMED))
                delta=cv2.absdiff(small[y:y+15,x:x+15],ref).mean()
                best=max(best,corr-delta/255)
            scores.append((best,rid,sid))
    if len(scores)<2:return None
    first,second=sorted(scores,reverse=True)[:2]
    threshold,margin=(.56,.12) if runtime else (.46,.10)
    if first[0]<threshold or first[0]-second[0]<margin:return None
    _,rid,sid=first
    return rid,sid
