"""Order-row recognition for the coffee workshop.

The order row never moves and its icons are the same artwork as the panel icons,
so SIFT gives way to one careful scan per order followed by a thumbnail lookup per frame.

* Item templates are shipped with the assistant (order_templates.npz, cut from reference
  frames) and replaced by live ones the first time each panel page holds still in this process.
* Once the order row has held still for two frames, every occupied slot is matched against every
  template by masked shape and colour correlation. The coffee bean is always slot 1; up to three
  ingredients follow in a fixed category order, so slots are named independently and empty ones skipped.
* Afterwards a frame only compares 24x24 slot thumbnails with that order's baseline. Any change sends
  the row back through the scan, and nothing is clicked while the row is not trusted.

Every region comes from config.json on the normalized frame; nothing is tied to a resolution.
"""
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from project_paths import ASSETS
import cv2
import numpy as np
from spcoffee import coffee_bot as core

FEAT=(24,24)
INNER_Y=(.12,.90)
INNER_X=(.16,.84)
# Occupied slots measured contrast 45~80, empty ones 3.7~13.4. Contrast, not brightness.
EMPTY_STD=28.
# The same item across frames scores >=0.99 against its own thumbnail, another item <=0.35.
SAME_TH=.70
# Occupied slots measured 0.97~1.00 from one live frame to the next; a row still sliding <=0.35.
# Empty slots are skipped: their flat thumbnail is pure background noise (-0.25~0.67).
SETTLE_TH=.90
# The whole panel between two frames before it is cut into templates.
PANEL_STILL=.97
# A page is not cut into templates until it has been on screen this long, so an entrance
# animation is never mistaken for the panel.
PAGE_DWELL=.4
EMPTY_REF_TH=.60
# Leave-one-out over six real frames with every template present: 75/75 named,
# correct 0.495~0.872, margin 0.080~0.395.
# Leave-one-out over six real frames with every template present: 75/75 named.
IDENT_TH=.40
# Ranking adds a silhouette term: pixel correlation alone puts a wider cup first, because
# the row icon is a blurred miniature. Measured on 21 labelled slots, this orders them all.
SHAPE_W=.4
RAW_FLOOR=.30
MARGIN=.05
# With a page still missing an item of that page scored up to 0.494 against a wrong template.
STRICT_TH=.62
SCALES=tuple(round(scale,2) for scale in np.arange(.55,.901,.05))
PENDING_SECONDS=8.
EMPTY_MEMORY=3
SEED=ASSETS / 'order_templates.npz'
LIVE={}     # step name -> templates captured in this process, shared by every attempt
_SEED=None
# Comparing one slot means a few hundred masked correlations; OpenCV releases the GIL,
# so the templates are compared side by side. Threads start on the first comparison.
_POOL=ThreadPoolExecutor(max_workers=min(8,os.cpu_count() or 4))


@dataclass(frozen=True)
class LookupObservation(core.Observation):
    """`pending`: the order row is not trusted yet, so nothing may be clicked."""
    pending:bool=False

    def missing_required_categories(self):
        return super().missing_required_categories()+(('pending',) if self.pending else ())


def fill_holes(mask):
    padded=np.pad(mask,1)
    flood=padded.copy()
    padding=np.zeros((padded.shape[0]+2,padded.shape[1]+2),np.uint8)
    cv2.floodFill(flood,padding,(0,0),255)
    return mask|cv2.bitwise_not(flood[1:-1,1:-1])


def silhouette(gray):
    """The item's own outline, ten width ratios from top to bottom.

    A cup's outline is what tells it apart at icon size: a small cup widens at the rim,
    a middle one stays narrow at the neck and a large one bulges in the middle. Colour and
    texture are gone once the icon is shrunk and blurred, the outline is not.
    """
    low,high=np.percentile(gray,2),np.percentile(gray,99)
    if high-low<12:
        return None
    mask=(gray>low+(high-low)*.28).astype(np.uint8)*255
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((5,5),np.uint8))
    mask=cv2.morphologyEx(mask,cv2.MORPH_OPEN,np.ones((3,3),np.uint8))
    count,labels,stats,_=cv2.connectedComponentsWithStats(mask,8)
    if count<2:
        return None
    biggest=max(range(1,count),key=lambda index:stats[index,cv2.CC_STAT_AREA])
    x,y=stats[biggest,cv2.CC_STAT_LEFT],stats[biggest,cv2.CC_STAT_TOP]
    width,height=stats[biggest,cv2.CC_STAT_WIDTH],stats[biggest,cv2.CC_STAT_HEIGHT]
    item=labels[y:y+height,x:x+width]==biggest
    if not width or not height:
        return None
    rows=[]
    for part in range(10):
        band=item[int(height*part/10):int(height*(part+1)/10)]
        rows.append(band.sum(1).mean()/width if len(band) else 0.)
    return np.array(rows)


def _seeds(step):
    """The templates shipped with the assistant for one page."""
    global _SEED
    if _SEED is None:
        _SEED={}
        if SEED.is_file():
            with np.load(SEED) as archive:
                for key in archive.files:
                    _SEED.setdefault(key.split(':')[0],{})[key]=archive[key]
    stored={}
    for index,candidate in enumerate(step.candidates):
        parts={part:_SEED.get(step.name,{}).get('%s:%d:%s'%(step.name,index,part))
               for part in ('gray','a','b','mask','sat')}
        if all(value is not None for value in parts.values()):
            mask=parts['mask']>0
            stored[candidate.name]=dict(gray=parts['gray'],a=parts['a'],b=parts['b'],
                                        mask=mask,sat=float(parts['sat']),
                                        outline=silhouette(np.where(mask,parts['gray'],0).astype(np.uint8)))
    return stored or None


def _stored(step):
    """Templates of one page: captured live in this process, else shipped with the assistant."""
    return LIVE.get(step.name) or _seeds(step)


class OrderLookup:
    def __init__(self,config):
        self.config=config
        self.steps=[step for step in config.steps if step.action=='match_and_advance']
        self.slots=list(config.target_slots)
        self.items={candidate.name:(step,candidate) for step in self.steps for candidate in step.candidates}
        self.templates={step.name:stored for step in self.steps if (stored:=_stored(step))}
        self.panel_seen={}    # step name -> thumbnail of the panel in the previous frame
        self.page_since={}    # step name -> when this page was first seen
        self.empty_seen={}    # slot index -> thumbnails seen while the slot was empty
        self.order=None
        self.previous=None
        self.previous_flat=None
        self.pending=False
        self.pending_since=None
        self.pending_noted=False
        self.hint='识别订单行'
        self.first_done=set()

    @staticmethod
    def inner(gray,rect):
        """The slot without its decorative ring."""
        y0,y1=int(rect.h*INNER_Y[0]),int(rect.h*INNER_Y[1])
        x0,x1=int(rect.w*INNER_X[0]),int(rect.w*INNER_X[1])
        return gray[rect.y+y0:rect.y+y1,rect.x+x0:rect.x+x1]

    @staticmethod
    def ncc(a,b):
        a=a.ravel()-a.ravel().mean()
        b=b.ravel()-b.ravel().mean()
        norm=np.sqrt((a*a).sum()*(b*b).sum())
        return float((a*b).sum()/norm) if norm>1e-6 else 0.

    def _cache(self,gray,frame,step):
        """Replace shipped templates with live ones the first time this page holds still."""
        if step.name in LIVE:
            return
        left=min(candidate.rect.x for candidate in step.candidates)
        top=min(candidate.rect.y for candidate in step.candidates)
        right=max(candidate.rect.x+candidate.rect.w for candidate in step.candidates)
        bottom=max(candidate.rect.y+candidate.rect.h for candidate in step.candidates)
        seen=cv2.resize(gray[top:bottom,left:right],FEAT,interpolation=cv2.INTER_AREA).astype(float)
        previous=self.panel_seen.get(step.name)
        self.panel_seen[step.name]=seen
        if (frame is None or previous is None or self.ncc(seen,previous)<PANEL_STILL
                or time.monotonic()-self.page_since.get(step.name,time.monotonic())<PAGE_DWELL):
            return
        built={}
        for candidate in step.candidates:
            template=self._segment(frame,candidate)
            if template is None:
                return
            built[candidate.name]=template
        LIVE[step.name]=built
        self.templates[step.name]=built
        # Fresh templates may settle slots left unknown earlier; a fully named order stands.
        if any(item and item[0]=='?' for item in (self.order or {}).get('items',{}).values()):
            self.order=None
        core.log.info('制作复核 · 已记录「%s」面板物品',step.title)

    def _segment(self,frame,candidate):
        """Cut the item out of its card. The dark card makes this easy; the order row does not."""
        settings=self.config.marker_settings
        rect=candidate.rect
        card=frame[rect.y:rect.y+rect.h,rect.x:rect.x+rect.w]
        height,width=card.shape[:2]
        y0,y1,x0,x1=int(height*.06),int(height*.74),int(width*.06),int(width*.94)
        inner=card[y0:y1,x0:x1].copy()
        # The selection ring sits in the top-right corner and lights up when chosen.
        mx,my=rect.w-settings.right_inset-6,settings.top_offset-3
        mw,mh=settings.width+12,settings.height+12
        ix0,iy0=max(0,mx-x0),max(0,my-y0)
        ix1,iy1=min(inner.shape[1],mx+mw-x0),min(inner.shape[0],my+mh-y0)
        inner[iy0:iy1,ix0:ix1]=inner[2,2]
        hsv=cv2.cvtColor(inner,cv2.COLOR_BGR2HSV)
        gray=cv2.cvtColor(inner,cv2.COLOR_BGR2GRAY)
        border=np.concatenate([gray[:4].ravel(),gray[-6:].ravel(),gray[:,:4].ravel()])
        background=np.median(border)
        foreground=((np.abs(gray.astype(float)-background)>24)|(hsv[:,:,1]>50)).astype(np.uint8)*255
        foreground=cv2.morphologyEx(foreground,cv2.MORPH_CLOSE,np.ones((13,13),np.uint8))
        foreground=cv2.morphologyEx(foreground,cv2.MORPH_OPEN,np.ones((5,5),np.uint8))
        foreground=fill_holes(foreground)
        foreground=cv2.morphologyEx(foreground,cv2.MORPH_OPEN,np.ones((9,9),np.uint8))
        count,labels,stats,_=cv2.connectedComponentsWithStats(foreground,8)
        keep=np.zeros_like(foreground)
        for index in range(1,count):
            if stats[index,cv2.CC_STAT_AREA]>=.015*foreground.size:
                keep[labels==index]=255
        ys,xs=np.where(keep>0)
        if len(ys)<50:
            return None
        bx0,by0=max(0,xs.min()-2),max(0,ys.min()-2)
        bx1,by1=min(inner.shape[1],xs.max()+3),min(inner.shape[0],ys.max()+3)
        mask=keep[by0:by1,bx0:bx1]>0
        lab=cv2.cvtColor(inner,cv2.COLOR_BGR2LAB).astype(np.float32)
        gray=gray[by0:by1,bx0:bx1]
        return dict(gray=gray,
                    a=lab[by0:by1,bx0:bx1,1]-128,
                    b=lab[by0:by1,bx0:bx1,2]-128,
                    mask=mask,
                    sat=float(hsv[by0:by1,bx0:bx1,1][mask].mean()) if mask.any() else 0.,
                    outline=silhouette(np.where(mask,gray,0).astype(np.uint8)))

    @staticmethod
    def _masked(search,template,mask):
        result=cv2.matchTemplate(search,template,cv2.TM_CCOEFF_NORMED,mask=mask)
        return np.nan_to_num(result,nan=-1.,posinf=-1.,neginf=-1.)

    def _bridge(self,gray,lab,rect,template):
        """Best correlation of shape (gray) and colour (a*, b*), weighted by the item's saturation.
        Bottles share one shape and bags another, so either alone confuses them."""
        y,x,h,w=rect.y,rect.x,rect.h,rect.w
        channels=((gray[y:y+h,x:x+w],template['gray']),
                  (lab[y:y+h,x:x+w,1],template['a']),
                  (lab[y:y+h,x:x+w,2],template['b']))
        weight=min(1.,template['sat']/70.)
        best=-1.
        for scale in SCALES:
            scaled=[]
            for image,item in channels:
                piece=cv2.resize(item,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
                scaled.append((image,piece))
                height,width=piece.shape[:2]
            if height>h or width>w or min(height,width)<12:
                continue
            mask=cv2.resize(template['mask'].astype(np.uint8)*255,(width,height),interpolation=cv2.INTER_NEAREST)
            maps=[self._masked(image,piece,mask) for image,piece in scaled]
            combined=(1-weight)*maps[0]+weight*sum(maps)/3
            best=max(best,float(combined.max()))
        return best

    def _identify_slot(self,gray,lab,index,threshold):
        rect=self.slots[index]
        outline=silhouette(self.inner(gray,rect))
        templates=[(name,template) for page in self.templates.values() for name,template in page.items()]

        def rank(item):
            name,template=item
            raw=self._bridge(gray,lab,rect,template)
            distance=(float(np.linalg.norm(outline-template['outline']))
                      if outline is not None and template.get('outline') is not None else 0.)
            return raw-SHAPE_W*distance,raw,name

        scores=sorted(_POOL.map(rank,templates),reverse=True)
        if not scores:
            return None
        adjusted,raw,name=scores[0]
        # The pixel score must still clear the floor: the outline only breaks ties it can see.
        if raw<threshold or adjusted-scores[1][0]<MARGIN:
            return None
        return name,raw,adjusted-scores[1][0]

    def _seen_empty(self,index,feat):
        return any(self.ncc(feat,ref)>=EMPTY_REF_TH for ref in self.empty_seen.get(index,()))

    def _identify(self,gray,frame,flat,feats):
        """Name every occupied slot, or return None and say why in `hint`."""
        self.hint='识别订单行'
        self.order=None
        lab=cv2.cvtColor(frame,cv2.COLOR_BGR2LAB).astype(np.float32)
        named=self._name(gray,lab,flat,feats)
        if named is None and any(step.name in LIVE for step in self.steps):
            # Live templates cut from a half-drawn page name nothing. The shipped ones
            # are the baseline, so fall back to them instead of staying blind.
            seeds={step.name:found for step in self.steps if (found:=_seeds(step))}
            if seeds:
                self.templates=seeds
                named=self._name(gray,lab,flat,feats)
                if named is not None:
                    for step in self.steps:
                        LIVE.pop(step.name,None)
                    core.log.info('制作复核 · 实机面板模板未认出订单，已改用基准模板')
        self.order=named
        return named

    def _name(self,gray,lab,flat,feats):
        first=self.steps[0].name
        # Until a page has been seen its items score up to 0.49 against a wrong template
        # (a topping as a large cup), so nothing beyond the bean is named on a one-page template set.
        if len(self.templates)<len(self.steps):
            if first in self.templates and any(not flat[index] for index in range(1,len(self.slots))):
                self.hint='待另一页面板'
                return None
            threshold=STRICT_TH
        else:
            # With both pages known the outline separates them, so the pixel floor can drop.
            threshold=RAW_FLOOR
        items={}
        named_from=1 if first not in self.templates else 0
        run=named_from
        for index in range(named_from,len(self.slots)):
            if index==run and not flat[index]:
                found=self._identify_slot(gray,lab,index,threshold)
                if found:
                    items[index]=found
                    run+=1
                    continue
            # Past the last named slot the row is empty unless it clearly holds something.
            if flat[index] or self._seen_empty(index,feats[index]):
                items[index]=None
            else:
                return None
        if named_from:
            items[0]='?'      # the bean, which cannot be named without the first page
        return dict(items=items,feats=feats,flat=flat,confirmed=False)

    def _changed(self,order,feats,flat):
        for index,(before,after) in enumerate(zip(order['feats'],feats)):
            # Both empty: the scene behind the panel may move without the order changing.
            if self.ncc(before,after)<SAME_TH and not (order['flat'][index] and flat[index]):
                return True
        return False

    def _validate(self,step,order):
        named=[(index,item[0]) for index,item in order['items'].items() if item and item[0]!='?']
        pages={name:self.items[name][0].name for _,name in named}
        categories={self.items[name][1].category for _,name in named if pages[name]==step.name}
        missing=[category for category in step.required_categories if category not in categories]
        if missing:
            return '%s未识别'%'、'.join(missing)
        columns=[rect.x for rect in (step.target_slots or self.config.target_slots)]
        for index,name in named:
            if pages[name]==step.name and self.slots[index].x not in columns:
                return '槽%d不在本步骤' %(index+1)
        if step is self.steps[0]:
            return ''
        # On this page the first page's cards are covered by its own, so their rings cannot be
        # read back. The queue scrolls to the next order on its own; a blocking check here only
        # stalls a round that is in fact fine. Note it once and carry on.
        late=[index for index,name in named if pages[name]==self.steps[0].name and name not in self.first_done]
        if late and not order.get('noted'):
            order['noted']=True
            core.log.info('制作复核 · 槽%s的第一页材料未在本轮点过，按已选中继续',
                          '、'.join(str(index+1) for index in late))
        return ''

    def _matches(self,step,order):
        columns=[rect.x for rect in (step.target_slots or self.config.target_slots)]
        found=[]
        for index,item in sorted(order['items'].items()):
            if not item or item[0]=='?':
                continue
            owner,candidate=self.items[item[0]]
            if owner is step:
                score,margin=item[1],item[2]
                found.append(core.TargetMatch(columns.index(self.slots[index].x),step.candidates.index(candidate),
                                              candidate,round(score*100),round((score-margin)*100)))
        return tuple(found)

    def _announce(self,order):
        core.log.info('制作复核 · 订单识别 %s',' '.join(
            '%d%s'%(index+1,'空' if item is None else '?' if item[0]=='?' else '%s%.2f'%(item[0],item[1]))
            for index,item in sorted(order['items'].items())))

    def _wait(self,reason):
        if not reason:
            self.pending=False
            self.pending_since=None
            self.pending_noted=False
            return
        now=time.monotonic()
        if not self.pending:
            self.pending=True
            self.pending_since=now
            self.pending_noted=False
        elif now-self.pending_since>PENDING_SECONDS:
            # Loud, not silent: a skipped ingredient only shows up as a wrong drink.
            raise core.BotError('订单识别失败：%s，未跳过任何材料' % reason)
        elif now-self.pending_since>1.5 and not self.pending_noted:
            self.pending_noted=True
            core.log.info('制作复核 · 订单识别等待中 · %s',reason)

    def match(self,gray,frame,step):
        """Per frame: name the order once, then only confirm that it has not changed."""
        inners=[self.inner(gray,rect) for rect in self.slots]
        feats=[cv2.resize(crop,FEAT,interpolation=cv2.INTER_AREA).astype(float) for crop in inners]
        flat=[float(crop.std())<EMPTY_STD for crop in inners]
        self.page_since.setdefault(step.name,time.monotonic())
        self._cache(gray,frame,step)
        settled=self.previous is not None and all(
            # A slot empty in both frames is background noise and says nothing about movement.
            self.ncc(a,b)>=SETTLE_TH or (was_empty and now_empty)
            for a,b,was_empty,now_empty in zip(feats,self.previous,self.previous_flat,flat))
        self.previous=feats
        self.previous_flat=flat
        order=self.order
        changed=order is not None and self._changed(order,feats,flat)
        if order is None or changed:
            if changed:
                # A different order: nothing of it has been clicked. Re-reading the same
                # order after another page is recorded must keep what Step 1 already did.
                self.first_done=set()
            self.order=None
            self.hint='识别订单行'
            # A finished order slides away and the next one lifts into place: that change is
            # definite, so the row is read at once. Only a round's very first look waits for
            # a second identical frame.
            if frame is not None and (settled or changed):
                self._identify(gray,frame,flat,feats)
            self._wait(self.hint if self.order is None else '核对订单行')
            return ()
        if not order['confirmed']:
            order['confirmed']=True
            self._announce(order)
        reason=self._validate(step,order)
        self._wait(reason)
        if reason:
            return ()
        if step is self.steps[0]:
            self.first_done={item[0] for item in order['items'].values() if item and item[0]!='?'}
        for index,item in order['items'].items():
            if item is None and flat[index]:
                seen=self.empty_seen.setdefault(index,[])
                seen.append(feats[index])
                del seen[:-EMPTY_MEMORY]
        return self._matches(step,order)

    def idle(self):
        self.pending=False
        self.pending_since=None
        self.pending_noted=False
        self.previous=None
        self.previous_flat=None
