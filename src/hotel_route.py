"""Optional hotel run. Decisions use a normalized 1280 x 720 client."""
from project_paths import ASSETS
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import re

import cv2
import numpy as np

from vision import Seen,interaction_badge,interaction_label
from silver_match import CENTRES,HotelBuild,card_choice
from hotel_motion import DoorMotion,door_lane
from hotel_gate import GateEvidence
from hotel_spatial import RoomSpace
from ui_guard import emit_motion,trace_ui

with np.load(ASSETS / 'hotel_route.npz',allow_pickle=False) as archive:
    T=dict(archive)

PREFIX='希尔伯特旅馆 · '
DOORS={'normal':'普通战斗','hard':'困难战斗','final':'首领战斗','supply':'补给商店','event':'随机事件'}
CAPTIONS={name:kind for kind,name in DOORS.items()}
MOTION_STEPS={'walk':'door_walk','back':'door_back','turn_left':'door_turn_left',
              'turn_right':'door_turn_right','left':'door_side_left','right':'door_side_right'}
BYPASS_STEPS={'left':'door_bypass_left','right':'door_bypass_right'}
CAPTIONS.update({'战斗':'normal','精英战斗':'hard','战斗困难':'hard'})
# Route waits have no outer deadline. Turn a long wait into a manual prompt
# instead of polling silently forever.
WAIT_TIMEOUT=3.
UNCOVER_LIMIT=3
# Slow navigation OCR may trigger a fresh check, never an old input.
NAV_RECHECK_MAX=2.0

# Count confirmed attempts across consecutive selection and upgrade pages.
# Hotel.observe revalidates the page before every click and confirmation.
CARD_ROUNDS=7
CARD_POINT=(640,222)   # Middle illustration, above the clickable keyword tooltips.
# Wait for selection and then for the confirmation animation.
CARD_PICK_DELAY=0.5    # short settle so the selection registers before F
CARD_F_DELAY=3.0       # longer wait after F for the page/upgrade animation


def card_rounds_open(rounds):
    """Whether to keep clicking+F. Replace this single function to change the
    stop criterion without touching the action layer."""
    return rounds < CARD_ROUNDS


def match_at(g,key,dx=0,dy=0,*,pad_y=4):
    if g is None or g.ndim!=2:return None
    x,y=T['xy_'+key]
    x,y=x+dx,y+dy
    needle=T[key]
    h,w=needle.shape
    x0,y0=max(0,x-4),max(0,y-pad_y)
    roi=g[y0:y+h+pad_y,x0:x+w+4]
    if roi.shape[0]<h or roi.shape[1]<w:return None
    _,q,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,needle,cv2.TM_CCOEFF_NORMED))
    if q>.78 and roi[v:v+h,u:u+w].std()>.6*needle.std():
        return int(x0+u),int(y0+v),w,h
    return None


def match(g,key,dx=0,dy=0):
    return match_at(g,key,dx,dy) is not None


def lit(g,key):
    x,y=T['xy_'+key]
    return match(g,key) and g[y:y+22,x-45:x-7].mean()>186


def card_row(g,stage):
    keys=('gift1','gift2','gift3') if stage=='gift' else ('one','two','three')
    return all(match(g,key) for key in keys)


def recast_page(g,reader=None,img=None):
    # The title overlaps the ordinary three-card page. Require independent
    # evidence from the instruction above the two panels.
    if not match(g,'recast'):return False
    if match(g,'recast_hint'):return True
    if reader is None or img is None or not match(g,'recast_arrow') or card_row(g,'cards'):
        return False
    try:
        words=reader.words(img,500,15,780,70,.78,2.)
        title=''.join(re.sub(r'\s+','',s) for s,x,y in sorted(words,key=lambda w:w[1]))
    except (ValueError,TypeError,RuntimeError,cv2.error):
        return False
    return title=='请选择1个催化剂进行重塑'


def recast_confirm_point(g,reader=None,img=None):
    # The button shifts vertically on some clients. Check illumination
    # relative to the detected label, never relative to its nominal position.
    if not match(g,'recast_arrow') or not recast_page(g,reader,img):return None
    box=match_at(g,'recast_ok',pad_y=10)
    if not box:return None
    x,y,w,h=box
    strip=g[y:y+22,x-45:x-7]
    if strip.shape!=(22,38) or strip.mean()<=186:return None
    return x+w//2,y+h//2


def same_recast_point(a,b):
    return a is not None and b is not None and max(abs(a[0]-b[0]),abs(a[1]-b[1]))<=3


def recast_panels(g):
    # Compare both sides of the arrow. Leave the button hover and footer out.
    return cv2.resize(g[130:530,140:1140],(200,80),interpolation=cv2.INTER_AREA)


def same_recast_panels(a,b):
    # A local change in either panel must not disappear into a full-frame mean.
    diff=cv2.absdiff(a,b).reshape(8,10,20,10).mean(axis=(1,3))
    return bool(diff.mean()<8 and diff.max()<30)


def same_recast_view(previous,current,reader=None):
    if previous is None or current is None or current.shape!=previous.shape:return False
    a=cv2.cvtColor(previous,cv2.COLOR_BGR2GRAY)
    b=cv2.cvtColor(current,cv2.COLOR_BGR2GRAY)
    return (same_recast_point(recast_confirm_point(a,reader,previous),
                              recast_confirm_point(b,reader,current))
            and same_recast_panels(recast_panels(a),recast_panels(b)))


def same_card_view(previous,current,stage,confirm):
    """Recheck a decision after OCR or waiting for the desktop pointer."""
    if stage not in CENTRES or current.shape!=previous.shape:return False
    g=cv2.cvtColor(current,cv2.COLOR_BGR2GRAY)
    if not card_row(g,stage) or lit(g,'ok')!=confirm:return False
    if stage=='cards' and (match(g,'recast_hint') or match(g,'recast_arrow')):return False
    # Compare the three titles independently. An unchanged column alone
    # does not prove that a refresh or a new selection page hasn't appeared.
    for x in CENTRES[stage]:
        roi=(slice(264,325),slice(x-92,x+92))
        if max(cv2.mean(cv2.absdiff(previous[roi],current[roi])))>8:return False
    return True


def floor_number(g,img=None,reader=None,*,with_total=False):
    # Read the full fraction first. The old digit templates can match the
    # first digit of 10/12, 11/12 and 12/12 as floor 1.
    if reader is not None and img is not None:
        ambiguous=False
        for scale in (2.5,3.5):
            text=''.join(t for t,_,_ in reader.words(img,19,95,106,128,.65,scale))
            value=re.fullmatch(r'([1-9]|1[0-2])/(8|12)',text.replace(' ',''))
            if value:
                current,total=map(int,value.groups())
                if current>total:return None
                return (current,total) if with_total else current
            if text:ambiguous=True
        if ambiguous:return None
    if with_total:return None
    roi=g[96:126,29:52]
    scores=[cv2.minMaxLoc(cv2.matchTemplate(roi,T[f'floor{i}'],cv2.TM_CCOEFF_NORMED))[1]
            for i in range(1,9)]
    best,second=sorted(scores,reverse=True)[:2]
    if best>.80 and best-second>.07:return scores.index(best)+1


def markers():
    result=[]
    for k,sizes in (('normal',(26,30,33)),('normal_small',(19,21,23)),
                    ('hard',(22,25)),('supply',(16,18,20,22,24,27)),('final',(14,15,16,17,19,21,24,27,31)),('event',(19,22,26))):
        for size in sizes:
            result.append((k.split('_')[0],cv2.resize(T[k],(size,size))))
    return result


MARKERS=markers()
BATTLE_MARKERS=[m for m in MARKERS if m[0] in ('normal','hard')]
OTHER_MARKERS=[m for m in MARKERS if m[0] not in ('normal','hard')]
SMALL_SWORDS=[cv2.resize(T['hard'],(s,s)) for s in (11,12,14,16,18)]
CAPTION_PATCHES=[cv2.resize(T['battle_text'],(s,round(s*15/26))) for s in range(14,41,2)]


def battle_caption(g,x,y,size):
    # In both 精英战斗 and 首领战斗 the final two characters sit one
    # character to the right of the crest (the 'hard' caption layout).
    if x<44 or x+44>=g.shape[1]:return None
    roi=g[y+size//2:y+size//2+44,x-44:x+44]
    best=None
    for patch in CAPTION_PATCHES:
        h,w=patch.shape
        if not .78*size<=w<=1.75*size:continue
        _,q,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,patch,cv2.TM_CCOEFF_NORMED))
        offset=u+w/2-44
        if q<(.49 if size<=18 else .57) or v>size*.64:continue
        if abs(offset)<=max(3,w*.21):
            kind='normal'
        elif .30*w<=offset<=.68*w and (roi[v:v+h,u-w:u]>145).sum()>=8:
            kind='hard'
        else:continue
        if not best or q>best[0]:best=q,kind
    if best:return best[1]


def covered_battle_label(g,event_y):
    """A visible 战 beside the avatar is a cue to sidestep, never to enter."""
    # On a renewed double-door floor the event crest fixes the caption row.
    # The hat can hide the sword and all of 斗. Reject a complete caption so
    # the normal door/OCR checks still decide which door to approach.
    strip=g[event_y+5:event_y+40,320:535]
    for patch in CAPTION_PATCHES:
        h,w=patch.shape
        half=w//2
        _,q,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(strip,patch[:,:half],cv2.TM_CCOEFF_NORMED))
        if q<.80 or u+w>strip.shape[1]:continue
        label=strip[v:v+h,u:u+w]
        if np.count_nonzero(label[:,:half]>145)<15 or np.count_nonzero(label[:,half:]>145)>8:continue
        if cv2.matchTemplate(label,patch,cv2.TM_CCOEFF_NORMED)[0,0]>.55:
            return True
    return False


def marker_hits(roi,templates):
    # Full searches use independent template scales. Keep the original order
    # and only return peaks, not one full-size score map per template.
    if roi.size<200000:
        yield from _marker_hits(roi,templates)
        return
    with ThreadPoolExecutor(max_workers=4,thread_name_prefix='HotelDoor') as pool:
        for hits in pool.map(lambda item:list(_marker_hits(roi,(item,))),templates):
            yield from hits


def _marker_hits(roi,templates):
    # Two doors can share the same sword glyph. Keep separate peaks so a
    # small score change cannot hide the ordinary door behind the harder one.
    for kind,t in templates:
        scores=cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED)
        for _ in range(3 if kind in ('normal','hard') else 1):
            _,q,_,(u,v)=cv2.minMaxLoc(scores)
            if q<.60:break
            yield kind,t,q,u,v
            if kind not in ('normal','hard') or q<.73:break
            radius=len(t)
            scores[max(0,v-radius):v+radius+1,max(0,u-radius):u+radius+1]=-1


def ranked_door(candidates,alternatives):
    # Multiple scales can produce peaks on the same crest. Never retry one
    # rejected door as another type. Limit additional OCR to two physical doors.
    first=next(candidates)
    if alternatives is not None:
        locations=[first[1:]]
        for kind,x,y in candidates:
            if kind not in ('normal','hard','final','supply'):continue
            if any(abs(x-u)<42 and abs(y-v)<42 for u,v in locations):continue
            alternatives.append((kind,x,y))
            locations.append((x,y))
            if len(alternatives)>=2:break
    return first


def distant_battle(g,alternatives=None):
    # The large hall after an elite fight can put a 12px door across the
    # room from the player. Never walk on the small crest alone (lamps, chest).
    roi=g[90:350,45:1235]
    options=[]
    for _,patch,q,u,v in marker_hits(roi,(('hard',p) for p in SMALL_SWORDS)):
        size=len(patch)
        if q<.77 or (roi[v:v+size,u:u+size]>130).sum()<size*size*.13:continue
        x,y=u+45+size//2,v+90+size//2
        kind=battle_caption(g,x,y,size)
        if kind:options.append((kind!='normal',-q,kind,x,y))
    if options:return ranked_door((option[2:] for option in sorted(options)),alternatives)


def door_handle(img):
    """Tall brass latch on a dark wood leaf, close enough to hide the crest."""
    hsv=cv2.cvtColor(img[:395],cv2.COLOR_BGR2HSV)
    brass=cv2.inRange(hsv[255:390],(10,93,171),(24,210,255))
    brass=cv2.morphologyEx(brass,cv2.MORPH_CLOSE,np.ones((14,3),np.uint8))
    for x,y,w,h,area in cv2.connectedComponentsWithStats(brass)[2][1:]:
        if not (4<=w<=32 and 42<=h<=96 and h>=2*w and area>145):continue
        centre=int(x+w//2)
        if not 20<centre<1130:continue
        wood=hsv[120:270,max(0,centre-114):centre-8]
        if np.count_nonzero(cv2.inRange(wood,(2,140,15),(18,255,132)))>.55*wood.shape[0]*wood.shape[1]:
            return centre


def supply_opening(img):
    """Locate the shop between its two wall lamps when the crest is above the frame."""
    hsv=cv2.cvtColor(img[:600],cv2.COLOR_BGR2HSV)
    lights=cv2.inRange(hsv[75:260],(9,10,231),(38,175,255))
    lamps=[(int(x+w//2),int(y+75+h//2)) for x,y,w,h,a in
           cv2.connectedComponentsWithStats(lights)[2][1:]
           if 15<=w<=50 and 12<=h<=46 and a>120]
    if not lamps:return
    # The avatar can mask either end of the sill. Measure the centre from
    # the lamps, not the visible sliver of gold beside the player's feet.
    gold=cv2.inRange(hsv,(14,65,165),(26,177,255))
    wood=cv2.inRange(hsv,(2,115,15),(20,255,153))
    hits=[]
    for left,y in lamps:
        for right,v in lamps:
            span=right-left
            if not 320<=span<=710 or abs(v-y)>24:continue
            cx,cy=(left+right)//2,(y+v)//2
            sill=cy+round(span*.63)
            if not 412<=sill<=575:continue
            half=span//6
            if np.count_nonzero(gold[sill-42:sill+42,cx-half:cx+half])<400:continue
            if (wood[cy-24:cy+8,cx-half:cx+half]>0).mean()<.24:continue
            if (wood[cy+22:cy+155,cx-span//3:cx-half]>0).mean()<.55:continue
            hits.append(cx)
    if len(hits)==1:return hits[0]


def front_opening(img):
    """Close open door seen straight on, with the avatar hiding the sill."""
    hsv=cv2.cvtColor(img[:399,:860],cv2.COLOR_BGR2HSV)
    brass=cv2.inRange(hsv[255:390,60:335],(10,93,171),(24,210,255))
    brass=cv2.morphologyEx(brass,cv2.MORPH_CLOSE,np.ones((14,3),np.uint8))
    for x,y,w,h,area in cv2.connectedComponentsWithStats(brass)[2][1:]:
        if not (8<=w<=26 and 54<=h<=106 and h>=3*w and area>300):continue
        latch=int(60+x+w//2)
        # Require the open leaf to the right of its latch, upper lintel,
        # opposite upright and a pale view through the opening.
        wood=cv2.inRange(hsv,(3,165,30),(14,255,140))
        if np.count_nonzero(wood[105:240,latch+36:latch+120])<5800:continue
        cols=np.flatnonzero(np.count_nonzero(wood[120:330],axis=0)>174)
        cols=cols[(cols>latch+325)&(cols<latch+450)]
        for band in np.split(cols,np.flatnonzero(np.diff(cols)>1)+1):
            if not 8<=len(band)<=28:continue
            right=int(band[0])
            if np.count_nonzero(np.count_nonzero(wood[:133,right-210:right],axis=1)>185)<10:continue
            if np.count_nonzero(hsv[143:285,right-204:right-10,1]<85)<8400:continue
            centre=right-114
            if 410<=centre<=570:return centre
    # At the shop exit the dark latch has a horizontal lever. Check its
    # vertical stem, lintel, both wooden sides and the desaturated opening.
    metal=cv2.inRange(hsv[245:,80:355],(6,25,77),(27,149,245))
    metal=cv2.morphologyEx(metal,cv2.MORPH_CLOSE,np.ones((13,3),np.uint8))
    for x,y,w,h,area in cv2.connectedComponentsWithStats(metal)[2][1:]:
        if not (30<=w<=52 and 83<=h<=138 and 800<area<2400):continue
        shape=metal[y:y+h,x:x+w]>0
        if shape[:,:17].sum(axis=0).max()<.75*h or shape[h//3:2*h//3].sum(axis=1).max()<.75*w:continue
        latch=int(80+x+7)
        if not 168<=latch<=313:continue
        wood=cv2.inRange(hsv,(2,120,12),(22,255,155))
        if any((wood[t:b,latch+l:latch+r]>0).mean()<.81
               for t,b,l,r in ((105,241,35,108),(105,241,364,407),(2,35,150,350))):continue
        if (hsv[94:200,latch+151:latch+330,1]<85).mean()>.82:return latch+245


def portal_lintel(img,*,with_width=False):
    """Match a luminous lintel to either exposed end of the obscured sill."""
    top=cv2.inRange(cv2.cvtColor(img[:196],cv2.COLOR_BGR2HSV),(11,70,78),(25,200,226))
    top=cv2.morphologyEx(top,cv2.MORPH_CLOSE,np.ones((1,13),np.uint8))
    top=cv2.morphologyEx(top,cv2.MORPH_OPEN,np.ones((1,110),np.uint8))
    for x,y,w,h,a in cv2.connectedComponentsWithStats(top)[2][1:]:
        if not (175<x<705 and 195<=w<=440 and 5<=h<=30 and a>4*w):continue
        # At point blank range the right end of the threshold can lie
        # below the health bar. Exclude the UID overlay at bottom left.
        bottom=cv2.inRange(cv2.cvtColor(img[445:720],cv2.COLOR_BGR2HSV),(14,60,151),(26,175,255))
        bottom[228:,:355]=0
        bottom=cv2.morphologyEx(bottom,cv2.MORPH_CLOSE,np.ones((7,11),np.uint8))
        for u,v,b,k,area in cv2.connectedComponentsWithStats(bottom)[2][1:]:
            if not (33<=b<=180 and 19<=k<=105 and area>480):continue
            if not 1.28*w<445+v+k//2-y<1.96*w:continue
            if min(abs(u-x),abs(u+b-x-w))<47:
                centre=int(x+w//2)
                return (centre,int(w)) if with_width else centre


def low_sill(img,g):
    """Point-blank event portal. The character can split the light in two."""
    gold=cv2.inRange(cv2.cvtColor(img[550:673,:930],cv2.COLOR_BGR2HSV),
                     (14,63,163),(25,172,255))
    gold=cv2.morphologyEx(gold,cv2.MORPH_CLOSE,np.ones((9,11),np.uint8))
    bands=[tuple(map(int,row)) for row in cv2.connectedComponentsWithStats(gold)[2][1:]
           if row[4]>1400 and row[3]>=40]
    if len(bands)==2:
        (l,y,w,_,a),(x,t,b,_,_)=sorted(bands)
        end=x+b
        if 320<end-l<510 and 125<x-l-w<265 and abs(y-t)<32 and a>3500:
            trim=cv2.inRange(cv2.cvtColor(img[:160,l:end],cv2.COLOR_BGR2HSV),
                             (11,71,76),(25,196,237))
            if ((trim>0).sum(axis=0)>7).mean()>.65:return (l+end)//2
    if len(bands)==1:
        x,y,w,h,a=bands[0]
        if x<36 and 225<w<426 and h>=52 and a>7900:
            # Shop entrance at the left screen edge. Check the tall brass
            # handle directly over the right end, not a reflection alone.
            end=x+w
            handle=cv2.cvtColor(img[235:418,end-29:end+30],cv2.COLOR_BGR2HSV)
            brass=cv2.inRange(handle,(10,75,157),(28,246,255))
            if np.count_nonzero(np.count_nonzero(brass,axis=0)>=35)>=3:
                return (x+end)//2
        if x<45 and 245<w<410 and y>25 and y+h>=120 and a>9500:
            # Off-centre portal cropped on the left. Require the dark left
            # post and the paired vertical edges of the opposite jamb.
            edge=np.abs(np.diff(g[65:245,390:585].astype(np.int16),axis=1))
            peaks=np.flatnonzero((edge>10).sum(axis=0)>95)+390
            if len(peaks)>=3 and np.ptp(peaks)>28 and np.median(g[236:438,:26])<38:
                return int((x+peaks[0])//2)


def close_arch(img):
    """An open wooden leaf and opposite jamb, with bright mist on the floor."""
    hsv=cv2.cvtColor(img[:635,:860],cv2.COLOR_BGR2HSV)
    wood=cv2.inRange(hsv[:200],(2,105,13),(23,255,150))
    cols=np.flatnonzero((wood>0).mean(axis=0)>.79)
    runs=[s for s in np.split(cols,np.flatnonzero(np.diff(cols)>7)+1) if len(s)>=65]
    for leaf,jamb in zip(runs,runs[1:]):
        l,r=int(leaf[-1]),int(jamb[0])
        if l<185 or len(leaf)<125 or not 218<=r-l<=350:continue
        gap=hsv[88:200,l+16:r-16]
        pale=((gap[:,:,1]<85)&(gap[:,:,2]>46)).mean()
        if pale<.36:
            # Gold portal instead of a translucent view of the next room.
            light=cv2.inRange(hsv[:200,l:r],(12,61,145),(28,213,255))
            if np.count_nonzero(light)<1300:continue
        mist=cv2.inRange(hsv[460:635,l-35:r+35],(13,54,157),(26,177,255))
        if any(47<w<220 and 15<h<106 and a>1100
               for x,y,w,h,a in cv2.connectedComponentsWithStats(mist)[2][1:]):
            return (l+r)//2


def open_leaf(img):
    """The side-on wooden door can hide all but one end of the gold sill."""
    hsv=cv2.cvtColor(img[:620,250:830],cv2.COLOR_BGR2HSV)
    mist=cv2.inRange(hsv,(13,54,157),(26,177,255))
    for x,y,w,h,area in cv2.connectedComponentsWithStats(mist)[2][1:]:
        if not (385<y<555 and 28<w<117 and 12<h<98 and area>=460):continue
        mid=int(x+w//2)
        if not 145<mid<480:continue
        # Thin, dark wooden jamb, a pale opening to its left and a tall
        # dark leaf projecting towards the camera. Reject plain floor trim.
        jamb=hsv[y-290:y-30,mid-12:mid+32]
        wood=cv2.inRange(jamb,(3,158,22),(15,255,114))
        if np.count_nonzero(np.any(wood,axis=1))<218:continue
        inside=hsv[y-260:y-55,mid-42:mid-5]
        if np.count_nonzero((inside[:,:,1]<78)&(inside[:,:,2]>28))<1300:continue
        leaf=hsv[80:230,mid-145:mid-52]
        if np.count_nonzero(cv2.inRange(leaf,(2,158,12),(18,255,105)))<4300:continue
        if np.count_nonzero(hsv[:65,mid-100:mid+45,2]>188)>55:continue
        return 250+mid


def side_sill(img,g):
    """Oblique open door with the avatar covering the right-hand leaf."""
    hsv=cv2.cvtColor(img[:645,:445],cv2.COLOR_BGR2HSV)
    gold=cv2.inRange(hsv[450:,155:],(14,66,170),(26,178,255))
    mask=cv2.morphologyEx(gold,cv2.MORPH_CLOSE,np.ones((7,9),np.uint8))
    for x,y,width,height,area in cv2.connectedComponentsWithStats(mask)[2][1:]:
        if not (85<width<185 and 35<height<125 and area>2200 and y<100):continue
        centre=int(155+x+width//2)
        if not 225<centre<385:continue
        # A vertical gold jamb and a dark, densely patterned lattice must
        # both be present immediately above the light on the floor.
        trim=cv2.inRange(hsv[125:485,centre:centre+60],(10,94,70),(24,220,245))
        if np.count_nonzero(trim,axis=0).max()<90:continue
        leaf=g[154:450,centre-100:centre+8]
        if leaf.mean()<98 and np.count_nonzero(cv2.Canny(leaf,45,108))>4200:
            # The ballroom's amber parquet and distant lattice can form
            # the same shape while the doors are still across the room.
            floor=cv2.cvtColor(img[435:625,700:1080],cv2.COLOR_BGR2HSV)
            if np.mean(cv2.inRange(floor,(7,85,90),(24,235,255))>0)>.75:continue
            return centre


def right_open_sill(img,x):
    """A wide gold sill directly under a close, labelled doorway."""
    if not 610<=x<=760:return None
    patch=img[440:610,x-170:x+170]
    mask=cv2.inRange(cv2.cvtColor(patch,cv2.COLOR_BGR2HSV),(12,65,164),(26,194,255))
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((9,9),np.uint8))
    for a,b,w,h,n in cv2.connectedComponentsWithStats(mask)[2][1:]:
        centre=int(x-170+a+w//2)
        if (190<=w<=290 and 28<=h<=82 and 24<=b<=112 and n>=3500
                and abs(centre-x)<=24 and 610<=centre<=760):
            return centre

def white_sill(img,g,approach_x):
    """Right jamb of a white-mist doorway after walking to a close battle crest."""
    hsv=cv2.cvtColor(img[:,250:760],cv2.COLOR_BGR2HSV)
    mist=cv2.inRange(hsv[450:662,75:450],(0,0,174),(179,42,255))
    mist=cv2.morphologyEx(mist,cv2.MORPH_CLOSE,np.ones((7,9),np.uint8))
    for x,_,w,h,area in cv2.connectedComponentsWithStats(mist)[2][1:]:
        if not (65<=w<=190 and 45<=h<=145 and area>=2400):continue
        right=int(x+w)+325
        if not (500<=right<=645 and abs(approach_x-right)<120):continue
        # Mist must end at a pair of tall vertical edges. Require wood on
        # both sides and a clear opening above the player, not just glare.
        edges=np.abs(np.diff(g[155:505,right-8:right+48].astype(np.int16),axis=1))
        peaks=np.flatnonzero((edges>9).mean(axis=0)>.6)-8
        if not (np.any(abs(peaks)<=6) and np.any((peaks>=14)&(peaks<=40))):continue
        wood=cv2.inRange(hsv[150:410],(1,94,10),(25,255,150))
        col=right-250
        if ((wood[:,col+1:col+45]>0).mean()>=.70
                and (wood[:,max(0,col-320):col-200]>0).mean()>=.50
                and (hsv[180:230,col-110:col-15,1]<90).mean()>=.65):
            return right


def threshold_center(img):
    """The crest scrolls off screen at an open door. Require both gold edges."""
    hsv=cv2.cvtColor(img,cv2.COLOR_BGR2HSV)
    # At the large hall exit the character hides the middle of the mist.
    # Require a clipped battle caption above two separated, level gold bands.
    mist=cv2.inRange(hsv[408:594,170:1110],(15,65,164),(25,174,255))
    columns=np.flatnonzero(np.count_nonzero(mist,axis=0)>10)
    if 48<=len(columns)<=185:
        bands=np.split(columns,np.flatnonzero(np.diff(columns)>8)+1)
        bands=[b for b in bands if len(b)>=20]
        if len(bands)==2 and 60<bands[1][0]-bands[0][-1]<175:
            pos=[np.nonzero(mist[:,b])[0] for b in bands]
            centre=int((bands[0][0]+bands[1][-1])//2)+170
            if abs(np.median(pos[0])-np.median(pos[1]))<22 and all(np.ptp(np.percentile(p,[5,95]))<60 for p in pos):
                top=cv2.cvtColor(img[:92,centre-70:centre+70],cv2.COLOR_BGR2GRAY)
                for patch in CAPTION_PATCHES[-4:]:
                    _,q,_,(u,_)=cv2.minMaxLoc(cv2.matchTemplate(top,patch,cv2.TM_CCOEFF_NORMED))
                    if q>.64 and abs(u+patch.shape[1]//2-70)<42:return centre
    ground=cv2.inRange(hsv[450:670,110:1170],(16,68,190),(24,162,255))
    # A long diagonal stripe in the ballroom floor can be the same gold.
    # The mist at the foot of an open door occupies a short horizontal band.
    rows=np.flatnonzero(np.count_nonzero(ground,axis=1)>12)
    if not len(rows) or rows[-1]-rows[0]>135:return None
    cols=np.flatnonzero(np.count_nonzero(ground,axis=0)>16)+110
    if len(cols)<95:
        # Oblique views of the supply door have a narrow, dimmer light band.
        gold=cv2.inRange(hsv[407:670,130:1170],(15,65,164),(25,174,255))
        narrow=np.flatnonzero(np.count_nonzero(gold,axis=0)>10)+130
        if not 75<=len(narrow)<=290 or np.count_nonzero(ground[:,narrow-110])<420:return None
        a,b=np.percentile(narrow,[5,95])
        if b-a>=1.65*len(narrow):
            # A small detached reflection on the tiles can pull the mist's
            # midpoint far outside the door. Reject competing large bands.
            bands=np.split(narrow,np.flatnonzero(np.diff(narrow)>8)+1)
            main=max(bands,key=len)
            if len(main)<75 or len(narrow)-len(main)>20:return None
            if np.count_nonzero(ground[:,main-110])<420:return None
            narrow=main
            a,b=np.percentile(narrow,[5,95])
        if not 65<b-a<1.65*len(narrow):return None
        upper=cv2.inRange(hsv[:205],(11,70,78),(22,187,207))[:,narrow]
        if np.count_nonzero(upper,axis=1).max()<len(narrow)*.40:return None
        if np.count_nonzero(upper)/len(narrow)<10:return None
        return round((a+b)/2)
    if len(cols)>570:return None
    left,right=np.percentile(cols,[5,95])
    if not 132<right-left<min(620,2.2*len(cols)):return None
    lintel=cv2.inRange(hsv[:165],(12,90,96),(22,187,207))[:,cols]
    density=np.count_nonzero(lintel)/len(cols)
    if density<4:return None
    if np.count_nonzero(lintel,axis=1).max()<len(cols)*.27:
        # Seen obliquely, the lintel spans several rows. Require a dense
        # trim and broad coverage in the same narrow band above the mist.
        if density<8 or not any(np.any(lintel[y:y+20],axis=0).mean()>=.68
                                for y in range(0,146,5)):return None
    return round((left+right)/2)


def supply_caption(g,x,y,size,crest_score=0.):
    # A warm wall behind a translucent crest can remove its blue tint. Check
    # the caption directly below that crest, not the best match in the room.
    if x<48 or x+48>=g.shape[1]:return False
    roi=g[y+size//2:y+size//2+34,x-48:x+48]
    for width in (42,48,53,56,59,65):
        if not 1.9*size<=width<=2.9*size:continue
        t=cv2.resize(T['supply_text'],(width,round(width*15/42)))
        _,q,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED))
        offset=abs(u+width//2-48)
        if q>=.61 and offset<=5 and v<=10:return True
        # The grapple prompt can obscure the first character. A weaker text
        # match must sit directly below a strong, independently matched crest.
        if crest_score>=.73 and q>=.54 and offset<=2 and v<=6:return True
    return False


def supply_door(g,roi,x0=15,y0=0):
    # A grapple prompt can partially cover the crest. Require the caption
    # and a luminous supply glyph immediately above that same caption.
    for width in (56,42,52,59):
        caption=cv2.resize(T['supply_text'],(width,round(width*15/42)))
        _,q,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,caption,cv2.TM_CCOEFF_NORMED))
        x,y=u+x0+width//2,v+y0-round(12*width/42)
        if q<.55 or y<14 or np.count_nonzero(g[y-8:y+8,x-8:x+8]>155)<24:continue
        crest=g[y-14:y+14,x-14:x+14]
        if any(cv2.minMaxLoc(cv2.matchTemplate(crest,t,cv2.TM_CCOEFF_NORMED))[1]>(.50 if q>.74 else .62)
               for k,t in MARKERS if k=='supply'):
            return 'supply',x,y


def healing_prompt(img,reader):
    return reader is not None and any(
        text=='恢复生命值' and 690<=cx<=810 and abs(cy-376)<=18
        for text,cx,cy in reader.words(img,640,340,862,411,.73,1.6))


def grapple_prompt(img,g,target,reader=None):
    """A lit hook has a violet diamond and a separate F 钩索 keycap above it."""
    from hotel import score
    if interaction_label()!='F' or score(g,'key')>.60:return None
    _,dx,dy=target
    if not 146<=dy<=340:return None
    # The anchor is over a single door or between two doors. The inactive
    # ring is also purple, but has neither the four white chevrons nor a key.
    x0,x1=max(310,dx-410),min(970,dx+410)
    y0,y1=max(45,dy-138),dy+54
    patch=T['grapple_target']
    _,q,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(g[y0:y1,x0:x1],patch,cv2.TM_CCOEFF_NORMED))
    if q<.76:return None
    x,y=x0+u+16,y0+v+16
    hsv=cv2.cvtColor(img[y-16:y+17,x-16:x+17],cv2.COLOR_BGR2HSV)
    if cv2.countNonZero(cv2.inRange(hsv,(117,55,95),(161,255,255)))<120:return None
    header=g[y-49:y-25,x-24:x+26]
    key=T['grapple_key']
    _,q,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(header,key,cv2.TM_CCOEFF_NORMED))
    if q<.65:return None
    glyph=header[v+1:v+14,u+1:u+14]
    if cv2.minMaxLoc(cv2.matchTemplate(glyph,key[2:13,2:13],cv2.TM_CCOEFF_NORMED))[1]<.66:return None
    if interaction_badge(img,reader) or healing_prompt(img,reader):return None
    return x,y


def doorway(img,g,reader=None,*,hint=None,focus='',alternatives=None):
    # A purple grapple prompt alone is never evidence of a door.
    options=[]
    # After an elite fight the camera can pitch up and put both swords
    # below the usual search area, beside the optional lodging chest.
    roi=g[:450,15:1265]
    x0=y0=0
    view=roi
    # Follow a committed event through a strafe, but never promote an
    # unconfirmed event over the higher-priority sword markers.
    event_hint=bool(hint and hint[0]==focus=='event')
    if hint and hint[0]!='normal' and not event_hint:hint=None
    if hint:
        # Recheck the crest, caption and colour on fresh pixels, including
        # after a small turn. A miss falls back to the full search below.
        kind,hx,hy=hint
        radius=150 if event_hint else 78
        x0,y0=max(0,hx-15-radius),max(0,hy-78)
        view=roi[y0:hy+78,x0:hx-15+radius]
    def candidates():
        if event_hint:
            yield from marker_hits(view,((k,t) for k,t in OTHER_MARKERS if k=='event'))
            return
        yield from marker_hits(view,BATTLE_MARKERS)
        # Both sword families can resolve to normal, all other doors rank lower.
        if not hint and (focus=='event' or not any(o[-1]=='normal' for o in options)):
            yield from marker_hits(view,OTHER_MARKERS)
    for kind,t,q,u,v in candidates():
        u+=x0
        v+=y0
        if v+len(t)>370 and kind not in ('normal','hard'):continue
        if kind=='supply' and q>=.68 and supply_caption(g,u+15+len(t)//2,v+len(t)//2,len(t),q):
            options.append((list(DOORS).index(kind),-q,u+15+len(t)//2,v+len(t)//2,kind))
            continue
        if q<.73:
            if kind not in ('normal','hard') or q<.60:continue
            text=g[v+len(t):v+len(t)+24,u:u+len(t)+30]
            if cv2.minMaxLoc(cv2.matchTemplate(text,T['battle_text'],cv2.TM_CCOEFF_NORMED))[1]<.72:continue
        size=len(t)
        x,y=u+15+size//2,v+size//2
        icon=img[v:v+size,u+15:u+15+size]
        light=roi[v:v+size,u:u+size]>130
        if light.sum()<size*size*.15:continue
        b,_,r=icon[light].mean(axis=0)
        if kind=='final' and (q<.80 or not 4<r-b<40):continue
        # Across the ballroom the crown is only 14–19 pixels wide. Lamps
        # can resemble it, so also require 战斗 below the distant crest.
        if kind=='final' and size<21 and battle_caption(g,x,y,size)!='hard':continue
        if kind in ('supply','event') and b-r<4:continue
        if kind in ('normal','hard'):
            caption=battle_caption(g,x,y,size)
            if v+size>370 and not caption:continue
            # From an angle a blue shop crest can outscore the sword.
            # Veto only the colour fallback at this caption. An independent
            # shop hit is still required and other swords keep their rank.
            if not caption and supply_caption(g,x,y,size):continue
            kind=caption or ('hard' if b-r>6 else 'normal')
        if kind=='event' and reader is not None:
            # The optional lodging chest has a bright crest and label that can
            # resemble an event door. Its label is explicit evidence; never
            # treat that patch as a door.
            near=reader.words(img,max(0,x-65),max(0,y),min(1280,x+65),
                              min(720,y+size*2+12),.74,1.65)
            if any(t=='住宿激励' and abs(wx-x)<=30 for t,wx,wy in near):
                continue
        # Amber wall lamps have a similar silhouette, but no white caption.
        letters=img[y+size//2:y+size*2,x-15:x+16]
        if np.count_nonzero(letters.min(axis=2)>145)<12:continue
        options.append((list(DOORS).index(kind),-q,x,y,kind))
    if hint:
        if options:
            _,_,x,y,kind=min(options)
            if kind==hint[0] and abs(x-hx)<=(130 if event_hint else 40) and abs(y-hy)<=(60 if event_hint else 42):
                return kind,x,y
        return doorway(img,g,reader,focus=focus,alternatives=alternatives)
    # At a distance the blue event crest also matches a weaker hard sword.
    # Keep a verified event door through a strafe when a second door comes
    # out from behind the avatar. Never navigate on the old position alone.
    events=[o for o in options if o[-1]=='event' and o[1]<-.84]
    if events:
        options=[o for o in options if o[-1]!='hard' or not any(
            abs(o[2]-e[2])<12 and abs(o[3]-e[3])<12 and o[1]>e[1] for e in events)]
        if focus=='event':
            _,_,x,y,kind=min(events)
            return kind,x,y
    if not options or all(o[-1] in ('supply','event') for o in options):
        small=distant_battle(g,alternatives)
        if small:return small
    if not options or all(o[-1]=='event' for o in options):
        supply=supply_door(g,roi[:370])
        if supply:return supply
        if not options and reader is not None:
            # A distant door may be smaller than the smallest crest template.
            # Require an exact caption and a luminous glyph directly above it.
            for text,x,y in reader.words(img,28,0,1252,370,.82,1.25):
                if text not in CAPTIONS or y<26 or x<40 or x>1240:continue
                if np.count_nonzero(g[max(0,y-38):y-8,x-15:x+15]>155)<24:continue
                kind=CAPTIONS[text]
                options.append((list(DOORS).index(kind),0,x,y-22,kind))
        if not options:return None
    return ranked_door(((k,x,y) for _,_,x,y,k in sorted(options)),alternatives)


def nearby_battle(g,kind,x,y):
    # Near the lodging chest the sword can grow beyond the 11–18 px
    # distant templates. Require both the glyph and its own caption.
    if not (44<=x<g.shape[1]-44 and 26<=y<g.shape[0]-70):return False
    roi=g[y-26:y+27,x-26:x+27]
    for _,patch in BATTLE_MARKERS:
        _,score,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,patch,cv2.TM_CCOEFF_NORMED))
        if score<.82:continue
        size=len(patch)
        dx,dy=u+size//2-26,v+size//2-26
        if abs(dx)<=5 and abs(dy)<=5 and battle_caption(g,x+dx,y+dy,size)==kind:
            return True
    return False


def combat_target(target,img,g,reader,floor):
    """Filter before walking. A distant event can hide a second sword."""
    if not target:return None
    kind,x,y=target
    if kind=='supply' and floor in (3,9):return target
    if kind=='final':
        if floor not in (7,11):return None
        if reader is not None:
            hud=''.join(t for t,_,_ in reader.words(img,19,95,106,128,.65,2.5))
            if hud.replace(' ','')!=f'{floor}/{floor+1}':return None
        return target
    if kind in ('normal','hard'):
        if reader is not None:
            labels=reader.words(img,max(0,x-95),max(0,y-4),min(1280,x+95),min(720,y+75),.65,1.65)
            if any(any(s in t for s in ('无限','无尽','随机事件','补给商店','首领'))
                   and abs(u-x)<55 for t,u,_ in labels):return None
            # The chest floats below the sword after an elite fight. Require
            # the independent sword + caption match before walking past it.
            if any('住宿激励' in t and abs(u-x)<55 for t,u,_ in labels):
                if not nearby_battle(g,kind,x,y):
                    sword=distant_battle(g)
                    if not sword or sword[0]!=kind or abs(sword[1]-x)>8 or abs(sword[2]-y)>8:return None
        return target
    if reader is None:return None
    options=[]
    rows=reader.words(img,28,0,1252,370,.78,1.5)
    for text,u,v in rows:
        name=CAPTIONS.get(text)
        if name not in ('normal','hard') or v<26 or not 40<=u<=1240:continue
        if abs(u-x)<55 or np.count_nonzero(g[max(0,v-38):v-8,u-15:u+15]>155)<24:continue
        if any(('无限' in t or '无尽' in t) and abs(cx-u)<92 and abs(cy-v)<25 for t,cx,cy in rows):continue
        options.append((name!='normal',name,u,v-22))
    return min(options)[1:] if options else None


class PhoneEvent:
    """Approach the marked phone, then verify the separate dialogue UI."""
    EXITS={'挂断电话','结束通话','挂断','免费离开','离开（免费）','离开(免费)'}
    MEALS=('食肉者狂欢','减脂沙拉')
    LUGGAGE=('华贵行李箱','破旧行李箱')
    GUEST=('无能为力','建议住下')
    FRIEND=('低风险的债券','中风险的指数','高风险的期货')
    FRIEND_LINE='很显然，你并不认识这位“老朋友”，他的投资建议，自然也要慎重看待。'
    GUEST_LINE='求求你帮帮我，带我出去吧，我要出去！快！'
    QUIZ_INTRO='只要您能连续答对题目，丰厚的奖励将不断送到您的房间！'
    QUIZ=('参与竞答','反向竞答')
    MENU_LINE=('第一种是肉香四溢，能让您的灵魂都颤抖的“食肉者狂欢”套餐！'
               '第二种是清爽利落，能让头脑保持清醒的“减脂沙拉”套餐。您的选择是？')
    BLOCKED=('消耗','确认','购买','兑换','支付','奖励','领取','花费','扣除','放弃',
             '交易','代价','选择','挂断','离开','结束通话')

    def __init__(self):
        self.floor=None
        self.sent=set()
        self.retry=None
        self.exited=False
        self.until=0.
        self.pending=None
        self.point=None
        self.next_check=0.
        self.visible=False
        self.target=None
        self.steps=self.presses=self.back_steps=0
        self.chosen=False

    def enter(self,floor):
        if self.floor==floor:return
        self.floor=floor
        self.sent.clear()
        self.retry=self.pending=self.target=None
        self.exited=self.chosen=False
        self.steps=self.presses=self.back_steps=0

    @staticmethod
    def phone_crest(img,g):
        # Hair can cover the caption but leave the blue centre intact.
        # Callers must separately verify the objective or dialogue HUD.
        roi=g[45:305,245:1035]
        hits=[]
        for size in range(31,61,4):
            patch=cv2.resize(T['event'],(size,size))
            _,score,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,patch,cv2.TM_CCOEFF_NORMED))
            if score<.84:continue
            x,y=u+245+size//2,v+45+size//2
            b,_,red=img[y-4:y+5,x-4:x+5].mean(axis=(0,1))
            if b-red>28:hits.append((score,x,y))
        if not hits:return
        _,x,y=max(hits)
        if all(abs(a-x)<9 and abs(b-y)<9 for _,a,b in hits):return x,y+43

    def approach(self,img,g,reader,now,key_score,*,background=False):
        # The label over the phone remains in the same place during dialogue.
        # Only the full room objective authorizes movement or the opening key.
        previous,self.target=self.target,None
        self.pending=None
        self.visible=False
        if now<self.until:return Seen(PREFIX+'等待电话交互更新')
        floor=floor_number(g,img,reader)
        if not floor:return Seen(PREFIX+'核对事件房间进度')
        self.enter(floor)
        rows=reader.words(img,596,345,823,404,.82,2)
        if any(t=='开启事件' and abs(x-734)<20 and abs(y-375)<10 for t,x,y in rows):
            # A clearly different key overrides a matching keycap border.
            default=(interaction_label()=='F' and key_score>.78
                     and not any(x<=655 for t,x,y in rows))
            if ([t for t,x,y in rows if x>655]!=['开启事件']
                    or not (default or interaction_badge(img,reader,rows))):
                return Seen(PREFIX+'等待核对开启事件的交互键')
            if self.presses>=2:return Seen(PREFIX+'电话未接通，请手动检查')
            move,label,x,y='F','开启事件',630,375
        else:
            if rows or key_score>.55 or self.presses:
                return Seen(PREFIX+'等待开启事件提示')
            labels=[(x,y) for t,x,y in reader.words(img,100,55,1255,321,.8,1.3)
                    if t=='随机事件' and 128<x<1210 and 66<=y<315]
            if not labels:
                crest=self.phone_crest(img,g)
                if crest:labels=[crest]
            if not labels and background and self.back_steps<2 and self.steps<15:
                # An event NPC can spawn directly in our path. The crossing
                # pulse may carry us past its prompt. Never blind-press F.
                self.target=(floor,'back',640,360,now)
                if not previous or previous[:2]!=(floor,'back') or now-previous[4]>1.:
                    return Seen(PREFIX+'核对事件交互位置')
                return Seen(PREFIX+'短退寻找事件交互提示','back',(1280,720))
            if len(labels)!=1:return Seen(PREFIX+'等待随机事件标志')
            x,y=labels[0]
            roi=g[max(0,y-94):y-6,x-43:x+43]
            if not any(cv2.minMaxLoc(cv2.matchTemplate(roi,cv2.resize(T['event'],(s,s)),
                           cv2.TM_CCOEFF_NORMED))[1]>.78 for s in range(19,60,4)):
                return Seen(PREFIX+'等待核对电话标志')
            if self.steps>=15:return Seen(PREFIX+'未能靠近电话，请手动检查')
            if background and not 462<=x<=654:
                move,label=('left' if x<462 else 'right'),'侧移对准事件目标'
                x+=86
            elif not background and abs(x-590)>75:
                move,label=('turn_left' if x<590 else 'turn_right'),'对准事件电话'
                x+=50
            else:move,label='near','靠近事件目标'
        self.target=(floor,move,x,y,now)
        if (not previous or previous[:2]!=(floor,move) or now-previous[4]>1.
                or abs(previous[2]-x)>32 or abs(previous[3]-y)>24):
            return Seen(PREFIX+'核对'+label)
        return Seen(PREFIX+label,move,(2*x,2*y))

    def record_approach(self,now):
        if not self.target:return
        if self.target[1]=='F':
            self.presses+=1
            self.until=now+1.4
        else:
            self.steps+=1
            if self.target[1]=='back':self.back_steps+=1
            self.until=now+(.45 if self.target[1]=='back' else .18)
        self.target=None

    @staticmethod
    def title(t,x,y):
        return t=='随机事件' and abs(x-546)<30 and abs(y-256)<16

    @staticmethod
    def guest_dialogue(img,reader):
        if reader is None or not isinstance(img,np.ndarray):return False
        # The in-person guest has no phone crest. Require a small gold
        # continue indicator and independently verify the speaker's name.
        hsv=cv2.cvtColor(img[658:683,629:652],cv2.COLOR_BGR2HSV)
        mask=cv2.inRange(hsv,(11,36,143),(35,179,255))
        if not 10<=np.count_nonzero(mask)<=112:return False
        names=reader.words(img,380,536,611,582,.86,2)
        if len(names)!=1:return False
        name,x,y=names[0]
        # The other speaker is the player, whose display name is variable.
        if 388<x<515 and abs(y-567)<8 and re.fullmatch(r'[一-龥A-Za-z0-9_·]{1,18}',name):
            return name
        return False

    def observe(self,img,g,reader,now):
        if reader is None:
            self.pending=None
            return
        if now<self.next_check:return Seen(PREFIX+'核对随机事件') if self.visible else None
        if now<self.until:return Seen(PREFIX+'等待事件对白更新')
        old=self.pending if now-self.next_check<1.0 else None
        old_point=self.point
        self.next_check=now+.25
        self.pending=None
        crest=None
        guest=False
        guest_options=()
        if not old:
            title=reader.words(img,477,230,618,287,.78,2.)
            self.visible=any(self.title(*row) for row in title)
            if not self.visible and isinstance(img,np.ndarray):
                if g is None:g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
                crest=self.phone_crest(img,g)
                if crest and 360<crest[0]<670 and 160<crest[1]<300:self.visible=True
            if not self.visible:
                guest=self.guest_dialogue(img,reader)
                self.visible=guest
            if not self.visible:return
        # Dialogue shifts the room fraction up by eight pixels. Read the
        # entire fraction, never an ambiguous single-digit template.
        hud=reader.words(img,19,87,106,128,.78,2.5)
        value=re.fullmatch(r'([1-9]|1[0-2])/(8|12)',''.join(t for t,_,_ in hud))
        if (crest or guest) and (not value or len(hud)!=1 or abs(hud[0][2]-103)>4):
            self.visible=False
            return
        if not value or int(value[1])>int(value[2]):
            return Seen(PREFIX+'随机事件 · 等待房间进度')
        floor=int(value[1])
        if floor!=self.floor:
            self.enter(floor)
            old=None
        rows=reader.words(img,330,155,1260,686,.70,1.)
        manual=Seen(PREFIX+'随机事件有选项、费用或未能核实，请手动处理')
        if not any(self.title(*row) for row in rows):
            if old and isinstance(img,np.ndarray) and len(hud)==1 and abs(hud[0][2]-103)<=4:
                if g is None:g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
                crest=self.phone_crest(img,g)
            if not crest or not (360<crest[0]<670 and 160<crest[1]<300):
                if old:guest=self.guest_dialogue(img,reader)
                if not guest or len(hud)!=1 or abs(hud[0][2]-103)>4:
                    self.visible=False
                    return
                guest_options=tuple(t for t,_,_ in reader.words(img,775,265,1260,547,.7,1.5))
                if guest_options and guest_options not in (self.GUEST,self.QUIZ):return manual
                if not any(t==guest and 552<y<582 for t,x,y in rows):return manual
            # Accept only a clipped suffix directly below the crest. Keep
            # the same checks on speaker, dialogue, prices and choices.
            if not guest:
                x,y=crest
                rows=[row for row in rows if not (row[0] in ('随机事件','机事件','事件','件')
                      and abs(row[1]-x)<52 and abs(row[2]-y)<18)]
        elif sum(self.title(*row) for row in rows)!=1:return manual
        speaker=exit_row=None
        menu=[]
        line=''
        for t,x,y in rows:
            if self.title(t,x,y):continue
            if t in self.MEALS+self.LUGGAGE+self.GUEST+self.QUIZ+self.FRIEND and 866<x<965 and 319<y<423:
                menu.append((t,x,y))
                continue
            if 805<x<1220 and 280<y<535 and t in self.EXITS and exit_row is None:
                exit_row=t,x,y
                continue
            if 388<x<935 and 582<=y<636:
                line+=t
                if t.isdigit():return manual
                continue
            if any(s in t for s in self.BLOCKED) or t.isdigit():return manual
            if 380<x<515 and 552<y<582 and speaker is None:speaker=t
            else:return manual  # includes prices, extra choices and unknown overlays
        if guest and (exit_row or speaker!=guest or bool(guest_options)!=bool(menu)):return manual
        if not speaker or len(line)<(2 if guest else 5):
            return Seen(PREFIX+'随机事件 · 等待完整对白')
        quiz_intro=guest=='主持人' and line==self.QUIZ_INTRO and not exit_row
        if not menu and not quiz_intro and any(s in line for s in self.BLOCKED):return manual
        if menu:
            if self.chosen or exit_row:return manual
            choices=tuple(row[0] for row in menu)
            index=0
            if quiz_intro and choices==self.QUIZ:
                index=1
                choice_label='竞答方式'
            elif guest:
                if choices!=self.GUEST or speaker!='迷路的客人' or line!=self.GUEST_LINE:return manual
                index=1
                choice_label='客人去向'
            elif choices==self.FRIEND and speaker=='希尔伯特旅馆' and line==self.FRIEND_LINE:
                choice_label='老朋友的建议'
            elif choices==self.MEALS and speaker=='地狱厨神' and line==self.MENU_LINE:
                choice_label='免费套餐'
            elif (choices==self.LUGGAGE and speaker=='行李寄存处'
                  and re.fullmatch(r'[一-]?件是镶嵌着家徽浮雕的华贵行李箱，[一-]?件是用厚重牛皮包裹的破旧行李箱。请问您丢的是哪一件[？?]',line)):
                # OCR can split either initial 一 off a line or read it as a dash.
                line='华贵行李箱和破旧行李箱'
                choice_label='行李箱'
            else:return manual
            verify=reader.words(img,775,265,1260,547,.86,1.5)
            if len(verify)!=len(menu):return manual
            centres=(325,371,416) if choices==self.FRIEND else (347,393)
            for (t,x,y),(word,u,v),cy in zip(menu,verify,centres):
                if t!=word or abs(x-u)>6 or abs(y-v)>6 or abs(y-cy)>10:return manual
            exit_row=menu[index]
            self.point=(2*exit_row[1],2*exit_row[2])
            action='选择'+choice_label+' · '+exit_row[0]
        elif exit_row:
            if self.exited:return Seen(PREFIX+'事件出口未变化，请手动检查')
            t,x,y=exit_row
            # Recheck the entire choice column at a different scale. Never use
            # a fixed button position or infer an exit from a narrative line.
            verify=reader.words(img,775,265,1260,547,.86,2.5)
            if len(verify)!=1 or verify[0][0]!=t or abs(verify[0][1]-x)>6 or abs(verify[0][2]-y)>6:
                return manual
            self.point=(2*x,2*y)
            action='结束事件通话'
        else:
            self.point=(1282,1338)
            action='继续事件对白'
        self.pending=(speaker,line,exit_row[0] if exit_row else '')
        repeat=self.pending in self.sent
        if (repeat and self.pending!=self.retry) or (len(self.sent)>=(20 if guest else 10) and not exit_row):
            return Seen(PREFIX+'事件对白未变化，请手动检查')
        if old!=self.pending or max(abs(a-b) for a,b in zip(old_point,self.point))>12:
            return Seen(PREFIX+('核对'+choice_label if menu else '核对事件出口' if exit_row else '核对事件对白'))
        if repeat:
            if now<self.until+1:return Seen(PREFIX+'等待事件对白更新')
            action='事件对白未更新，补点一次'
        return Seen(PREFIX+action,'click',self.point)

    def still_valid(self,img,reader):
        # Waiting for the cursor to become idle can outlast a dialogue.
        # Reparse independently without advancing this event's retry state.
        if not self.pending or not self.point:return False
        check=PhoneEvent()
        check.observe(img,None,reader,1.)
        return bool(check.floor==self.floor and check.pending==self.pending and check.point
                    and max(abs(a-b) for a,b in zip(check.point,self.point))<=12)

    def record(self,now):
        if not self.pending:return
        self.retry=None if self.pending in self.sent or self.pending[2] else self.pending
        if self.pending[2] in self.MEALS+self.LUGGAGE+self.GUEST+self.QUIZ+self.FRIEND:self.chosen=True
        elif self.pending[2]:self.exited=True
        self.sent.add(self.pending)
        self.pending=None
        self.until=now+1.05


def room_view(g):
    """Two small crops clear of the progress HUD, prompt, avatar and controls."""
    return cv2.resize(np.hstack((g[230:430,32:352],g[230:430,890:1210])),
                      (96,30),interpolation=cv2.INTER_AREA)


def open_aisle(g):
    """Look for a broad lit floor below a darker wall, not an exit."""
    floor=cv2.resize(g[368:576,548:1052],(12,6),interpolation=cv2.INTER_AREA)
    wall=g[130:295,548:1052]
    return (floor.min()>=48 and floor.std()>=8 and floor.mean()>wall.mean()+38
            and wall.std()>=5)


def left_event_gap(img,x,y):
    """Return the offset of a lone violet ring left of a distant event.

    This is only scenery for a lateral search. It is never a grapple,
    a battle marker, or a reason to approach either door.
    """
    if not (155<=x<=545 and 190<=y<=325):return
    left=max(10,x-260)
    roi=img[y-23:y+32,left:x-100]
    purple=cv2.inRange(cv2.cvtColor(roi,cv2.COLOR_BGR2HSV),(113,50,52),(165,255,255))
    if cv2.countNonZero(purple)<90:return
    _,_,stats,centres=cv2.connectedComponentsWithStats(cv2.dilate(purple,None))
    rings=[]
    for (u,v,w,h,count),(a,b) in zip(stats[1:],centres[1:]):
        if (13<=w<=33 and 13<=h<=33 and 145<=count<=710 and .70<=w/h<=1.45
                and abs(b-23)<=15 and u>0 and u+w<purple.shape[1]):
            rings.append(x-left-round(a))
    if len(rings)==1 and 125<=rings[0]<=230:return rings[0]


def measured_left(fb):
    return (fb.move=='left' and not (fb.invalidated or fb.still or fb.stale_side)
            and fb.optical in ('lk','sift') and .8<=fb.flow_confidence<=1.
            and 12<=fb.flow_dx<=180 and abs(fb.flow_dy)<=24
            and abs(fb.flow_spread)<=max(30,fb.flow_dx*.6))


def pillar_over_lane(g,x,side):
    """A nearby post spans wall AND floor. Exclude the avatar and screen edges."""
    dark=cv2.compare(g[135:600],29,cv2.CMP_LT)
    bands=cv2.resize(dark,(80,1),interpolation=cv2.INTER_AREA)[0]>194
    for a,b in np.flatnonzero(np.diff(np.r_[0,bands,0])).reshape(-1,2):
        lo,hi=16*a,16*b
        if not (64<=hi-lo<=224 and 32<=lo and hi<=1248 and (hi<312 or lo>520)):
            continue
        # After moving right the old crest is somewhere to the left of x.
        offset=x-(lo+hi)//2 if side=='right' else (lo+hi)//2-x
        if (-12<=offset<=150 and g[380:560,lo-32:lo].mean()>35
                and g[380:560,hi:hi+32].mean()>35):
            return True
    return False


@dataclass
class Passage:
    room: tuple
    sent: float
    marker: tuple | None
    scene: np.ndarray
    near: bool
    battle: float | None=None

    def changed(self,now,scene):
        # WGC can repeat a buffer, briefly go black, or repaint only the HUD.
        # A far walk counts only if a confirmed battle followed it.
        if self.battle is None:
            if not self.near or not 0<now-self.sent<=12:return False
        elif not 0<=now-self.battle<=60:return False
        if scene.std()<2 or scene.max()<12:return False
        delta=cv2.absdiff(self.scene,scene)
        return min(delta[:,:48].mean(),delta[:,48:].mean())>5

    def old_door(self,candidates,vendor):
        if not self.marker or self.battle is not None:return False
        kind,x,y=self.marker
        # The merchant shares the entrance crest. A separate shop-exit
        # objective is needed before treating that crest as the vendor.
        if kind=='supply' and vendor:return False
        # A closer marker rises and may be almost clipped off the top.
        return any(t and t[0]==kind and abs(t[1]-x)<=64 and t[2]<=y+48
                   for t in candidates)


class Route:
    def __init__(self,build=None):
        self.build=build or HotelBuild()
        self.motion=DoorMotion()
        self.move_ms=0.
        self.gate=GateEvidence()
        self.space=RoomSpace()
        self.quiet_turn=None
        self.strafe_window=None
        self.window=None
        self.passage=self.scene=None
        self.total=self.marker_room=None
        self.door_id=0
        self.markers={}
        self.client_size=None
        self.confirmed_room=None
        self.view_key=None
        self.background=False
        self.grapple_enabled=False
        self.grapple_floors=set()
        self.vendor=False
        self.card=self.card_stage=''
        self.now=0.
        self.waiting=''
        self.wait_since=0.
        self.card_rounds=0
        self.card_clicks=0
        self.notices=0
        self.card_action=''
        self.in_menu=False
        self.click_ms=100
        self.until=0.
        self.pending=None
        self.reset_door()
        self.interrupt()

    def renewed(self):
        """A verified renewal changes the camera, not the room or tried sides."""
        route=Route(self.build)
        route.background=self.background
        route.grapple_floors=self.grapple_floors
        route.client_size=self.client_size
        route.window=self.window
        # Reset all geometry on re-entry. The same client's recent lack
        # of camera response may still guide a *visible* door adjustment.
        route.strafe_window=self.strafe_window
        route.confirmed_room=self.confirmed_room
        if self.confirmed_room and self.marker_room==self.confirmed_room:
            route.marker_room=self.marker_room
            route.markers=self.markers.copy()
            route.door_id=self.door_id
            if self.door_id in self.markers:
                route.motion.restore_failures((*self.marker_room,self.door_id),self.motion.failures())
        return route

    def battle_seen(self,now):
        """A confirmed fight may outlast the walk, animations and card screens."""
        if self.passage:
            p=self.passage
            since=p.sent if p.battle is None else p.battle
            if p.room==self.confirmed_room and 0<=now-since<=60:p.battle=now
            else:self.passage=None
        self.reset_door()

    def interrupt(self):
        self.clear_stall()
        self.quiet_turn=None
        self.motion.reset(keep_failures=True)
        self.gate.reset()
        self.space.reset()
        self.gate_hint=None
        self.motion_log=None
        self.room_probe=self.preview=None
        self.lost_mark=None
        self.after=None
        self.side_attempt=False
        self.dispatched_point=None
        self.build.interrupt()
        self.grapple_check=None
        self.grapple_settle=0.
        self.grapple_shifts=0
        self.grapple_side=''
        self.uncover_anchor=None
        self.card_action=''
        self.recast_view=self.recast_point=None
        self.choice=None
        self.last=None
        self.corrections=[]
        self.searching=False
        self.door_hint=None
        self.supply_view=None
        self.search_view=None
        self.static_views=0
        self.pending=None
        self.waiting=''
        self.cross_until=0.
        # Reacquire the marker in this view, retaining room and retry limits.
        self.clear_approach_evidence()
        self.recover_at=0.
        self.back_steps=0

    def clear_approach_evidence(self):
        self.observed_marker=False
        self.best_y={}
        self.progress_door=self.walked_door=None
        self.walk_at=self.approach_x=None
        self.walk_still=False
        self.reached_sill=self.door_progress=False

    def reset_door(self):
        self.clear_stall()
        self.quiet_turn=None
        self.motion.reset(keep_failures=True)
        self.gate.reset()
        self.space.reset()
        self.gate_hint=None
        self.motion_log=None
        self.room_probe=self.preview=None
        self.dispatched_point=None
        self.lost_mark=None
        self.resights=0
        self.side_attempt=False
        self.alternatives=[]
        self.floor=None
        self.grapple_check=None
        self.grapple_settle=0.
        self.grapple_shifts=0
        self.grapple_side=''
        self.clear_approach_evidence()
        self.corrections=[]
        self.realignments=0
        self.search_view=None
        self.static_views=self.reframes=0
        self.pillar_used=False
        self.door_hint=None
        self.supply_view=None
        self.inside_shop=False
        self.near_door=False
        self.steps=self.stalls=self.searches=self.reposition_steps=0
        self.after=None
        self.cross_until=0.
        self.walks=0
        self.threshold_turns=0
        self.sidesteps=0
        self.backed_from_table=False
        self.uncover_steps=0
        self.uncover_anchor=None
        self.stale_turns=self.align_steps=0
        self.leaf_steps=0
        self.cross_steps=0
        self.recover_at=0.
        self.back_steps=self.recoveries=0
        self.approaching=False
        self.focus_kind=''
        self.lost_at=None

    def clear_stall(self):
        self.recovery_reason=''
        self.retreat_probe=self.returned_crest=None
        self.move_ms=0.
        self.pillar=self.probe_view=None
        self.edge_scan=self.edge_seed=None
        self.back_unchanged=False
        self.sent_step=self.reframe_at=self.reframe_scan_end=None
        self.failed_scans=self.table_blocks=0

    def stalled(self,reason,fallback):
        # A request expires with this observation. Only the normal recovery
        # watchdog may issue Esc, after independently checking the objective.
        if (self.confirmed_room and self.observed_floor==self.confirmed_room[0]
                and self.room_probe and self.room_probe[0]==self.confirmed_room
                and 0<self.now-self.room_probe[1]<=NAV_RECHECK_MAX
                and not self.door_progress and not self.finishing_crossing(self.now)):
            self.recovery_reason=reason
            self.last=self.pending=None
            return Seen(PREFIX+reason+'，等待核对暂停恢复')
        return self.wait(fallback)

    def wait(self,label):
        self.last=None
        if label!=self.waiting:
            self.waiting=label
            self.wait_since=self.now
        if self.now-self.wait_since>=WAIT_TIMEOUT and '请手动' not in label:
            return Seen(PREFIX+label+' · 已停滞，请手动处理')
        return Seen(PREFIX+label)

    def propose(self,name,label,point,move='click',*,continued_scan=False):
        old=self.last
        self.waiting=''
        self.last=(name,move,point)
        # Match raw observations. Only the dispatched yaw is calibrated.
        command=self.motion.turn_point(point) if name in DOORS and move.startswith('turn_') else point
        pt=(command[0]*2,command[1]*2)
        matched=(old and old[:2]==(name,move) and abs(point[0]-old[2][0])<=40
                 and abs(point[1]-old[2][1])<=42)
        if not matched and not (name=='search' and continued_scan):
            return Seen(PREFIX+'核对'+label,point=pt)
        self.pending=name
        self.dispatched_point=command
        # A reflection on the floor can resemble the sill for one frame.
        # Unlike a labelled door, require two matching geometric observations.
        if name in ('leaf_walk','leaf_diagonal','leaf_clear','cross','threshold'):
            self.observed_marker=True
        # Two agreeing frames, only after a delivered forward step. A/D
        # oscillation and reacquiring the same crest are not progress.
        advanced=not self.walk_still and self.walk_at is not None and 0<=self.now-self.walk_at<=4
        if name in DOORS:
            y=max(point[1],old[2][1])
            # A different sword can be much higher on screen. It did not
            # move closer in response to a walk towards the original one.
            key=name,self.door_id
            # A distant shop sign moves just 5-7 px per delivered step at
            # 720p. Only count smaller *new lows* after a full 20 px gain
            # on this same marker. A turn, stale walk or bob cannot renew it.
            slow=(advanced and name=='supply' and self.floor in (3,9)
                  and self.confirmed_room==(self.floor,self.total) and self.door_id
                  and self.walked_door==self.progress_door==key)
            if key not in self.best_y:self.best_y[key]=y
            elif y<=self.best_y[key]-(6 if slow else 20):
                self.best_y[key]=y
                self.door_progress=advanced
                if advanced and self.walked_door==key:self.progress_door=key
        elif (name in ('cross','leaf_walk','threshold') and label!='穿过已对准的房门'
              and self.observed_marker and not self.reached_sill):
            self.reached_sill=True
            self.door_progress=advanced
        return Seen(PREFIX+label,move,pt)

    def probe_pair(self,g,limit=5):
        # These corrections require a fresh, settled pair. A duplicate WGC
        # buffer or the tail of the previous slide is not confirmation.
        frame=cv2.resize(g[120:620,190:1110],(184,100),interpolation=cv2.INTER_AREA)
        old,self.probe_view=self.probe_view,(self.now,frame)
        if not old or not 0<self.now-old[0]<=NAV_RECHECK_MAX:return False
        delta=cv2.absdiff(old[1],frame)
        return np.count_nonzero(delta>=3)>=12 and delta.mean()<=limit

    def probe(self,g,name,label,point,move):
        # A nearby post can sweep across the edge even when the distant
        # label settles. Check the label more strictly than the usual 40 px.
        shifted=move=='walk' and self.last and (
            abs(point[0]-self.last[2][0])>20 or abs(point[1]-self.last[2][1])>8)
        if not self.probe_pair(g,16 if move=='walk' else 5) or shifted:
            self.last=None
        return self.propose(name,label,point,move)

    def unmarked_step(self,g,name,label,point,move):
        # With the crest out of sight two identical background buffers are
        # not an independent check of the corridor or the player's position.
        if self.background and self.confirmed_room:
            return self.probe(g,name,label,point,move)
        return self.propose(name,label,point,move)

    def narrow_lintel_step(self,g,centre,width):
        # Keep narrow openings distinct from every other leaf_walk source.
        # Both observations must see the same span after the slide settles.
        old=self.last
        fresh=self.probe_pair(g,12)
        if (fresh and old and old[:2]==('narrow_lintel','walk')
                and abs(old[2][0]-centre)<=15 and abs(old[2][1]-width)<=18):
            self.last=('leaf_walk','walk',(old[2][0],80))
            return self.propose('leaf_walk','穿过近处门槛',(centre,80),'walk')
        self.last=('narrow_lintel','walk',(centre,width))
        self.pending=None
        return Seen(PREFIX+'核对近处门楣和门槛',point=(centre*2,160))

    def uncover_edge(self,img,g,now,raw,target,fb):
        """A rejected event and a midpoint ring can expose the paired sword."""
        scan,self.edge_scan=self.edge_scan,None
        if (not scan or not self.background or not self.window or self.vendor or self.inside_shop
                or self.focus_kind or self.approaching or self.walks or self.recover_at
                or self.grapple_side or self.grapple_settle or self.markers
                or self.reframe_scan_end is None or self.searches>=self.reframe_scan_end
                or self.uncover_steps>=UNCOVER_LIMIT or self.align_steps>=10
                or target or not raw or raw[0]!='event' or self.alternatives
                or not self.room_probe or self.confirmed_room!=(self.floor,self.total)
                or self.room_probe[0]!=self.confirmed_room or not 0<now-self.room_probe[1]<=NAV_RECHECK_MAX
                or fb.invalidated):
            return
        u,v,old_gap,at,dx=scan
        _,x,y=raw
        if not .035<=now-at<=NAV_RECHECK_MAX or abs(y-v)>12:return
        if dx is None:
            if not measured_left(fb):return
            dx=fb.flow_dx
        # The event must move right *with* the room. Allow the camera to
        # coast after release, but don't bridge to an unrelated caption.
        if not (12<=x-u<=160 and abs(x-u-dx)<=max(40,.65*dx)):return
        gap=left_event_gap(img,x,y)
        if not gap or (old_gap and abs(gap-old_gap)>35) or x-2*gap>150:return
        self.edge_scan=u,v,old_gap or gap,at,dx
        if now-at<.45:return self.wait('等待侧移后视角稳定')
        self.edge_seed=x,y,gap
        return self.probe(g,'uncover_edge','侧移复核画面左侧战斗门',(x,y),'left')

    def clear_pillar(self,g,now,raw,target,previous,fb):
        """Undo one delivered strafe if a foreground post hid a distant marker."""
        room=(self.floor,self.total)
        if (not self.background or not self.window or self.confirmed_room!=room
                or not self.room_probe or self.room_probe[0]!=room
                or not 0<now-self.room_probe[1]<=NAV_RECHECK_MAX
                or self.vendor or self.inside_shop or self.approaching or self.recover_at
                or self.focus_kind not in ('normal','hard','final','supply')
                or self.stale_turns<2 or self.grapple_side or self.grapple_settle
                or fb.invalidated or fb.stale_side or self.alternatives):
            self.pillar=None
            return
        if self.pillar is None:
            if (raw or self.pillar_used or self.align_steps>=10 or not previous
                    or previous[0]!=self.focus_kind or not self.after or fb.still
                    or fb.move not in ('left','right') or self.after[1]!=fb.move
                    or not 190<=previous[2]<=340
                    or not 95<abs(previous[1]-610)<=215):
                return
            self.pillar=previous,fb.move,now
            self.probe_view=self.last=None
        marker,side,since=self.pillar
        kind,x,y=marker
        if 0<=now-since<=NAV_RECHECK_MAX:
            if not self.pillar_used and not raw and pillar_over_lane(g,x,side):
                reverse='left' if side=='right' else 'right'
                return self.probe(g,'pillar_clear','反向侧移复核被立柱遮挡的门标',(x,y),reverse)
            if self.pillar_used:
                # A post never authorizes forward motion. Both frames must
                # independently pass the usual per-door vetoes and show the
                # same distant crest above a now unobstructed walking lane.
                if (target and target==raw and target[0]==kind and abs(target[1]-x)<=48
                        and abs(target[2]-y)<=14 and target[2]>=185
                        and 95<abs(target[1]-610)<=195 and self.stalls<4):
                    lane=g[360:588,min(535,target[1]):max(640,target[1]+32)]
                    if cv2.resize(lane,(8,3),interpolation=cv2.INTER_AREA).min()>32:
                        return self.probe(g,kind,'短步绕过立柱复核门标',target[1:],'walk')
                if not raw and now-since<1.2:return self.wait('侧移后复核立柱旁门标')
        self.pillar=self.probe_view=self.last=None

    def find_door(self,img,g,now,reader):
        self.alternatives=[]
        hint=self.door_hint if self.last and (self.last[0] in DOORS or self.last[0]=='sidestep_supply') else None
        # A remote sword can outscore a partly covered near one. Re-read
        # the recovered crest locally once, never use it as a movement vote.
        returned,self.returned_crest=self.returned_crest,None
        if (returned and not hint and self.focus_kind=='normal'
                and 0<now-returned[1]<=NAV_RECHECK_MAX):
            hint=returned[0]
        # A small foreground turn on a low-sensitivity client can move the
        # committed sword by only a few pixels. Recheck it locally first.
        if (not self.background and self.after and self.after[1] in ('turn_left','turn_right')
                and self.door_hint and self.door_hint[0]==self.focus_kind=='normal'
                and 0<=now-self.until<=NAV_RECHECK_MAX):
            hint=self.door_hint
        previous,self.supply_view=self.supply_view,None
        # Only accelerate the second observation of a stationary doorway.
        # Ignore the pulsing hook directly above the crest, which we
        # revalidate below. Changes elsewhere can reveal a battle door.
        if hint and hint[0]=='supply' and previous and now-previous[0]<1.5:
            _,x,y=hint
            if 70<=x<=1210 and 14<=y<=310:
                delta=cv2.absdiff(g[:370],previous[1])
                delta[max(0,y-40):y+4,x-24:x+24]=0
                if cv2.resize(delta,(80,24),interpolation=cv2.INTER_AREA).max()<10:
                    target=supply_door(g,g[y:y+60,x-70:x+70],x-70,y)
                    if target:return target
        target=doorway(img,g,reader,hint=hint,focus=self.focus_kind,alternatives=self.alternatives)
        if target and target[0]=='supply':
            self.supply_view=now,g[:370].copy()
        return target

    def verified_door(self,raw,img,g,reader,floor):
        target=combat_target(raw,img,g,reader,floor)
        if target or not raw or raw[0] not in ('normal','hard','final'):return target
        # A higher scoring endless or blocked sword must not hide a valid one.
        # Keep every per-door veto and never cross to another kind mid-approach.
        for option in self.alternatives:
            if self.focus_kind and self.focus_kind!=option[0]:continue
            target=combat_target(option,img,g,reader,floor)
            if target:return target

    def bind_marker(self,target,now,fb):
        """Keep a small room-local list, never move to a remembered bearing."""
        kind,x,y=target
        tracked,excluded=self.space.match(target)
        if tracked in self.markers and self.markers[tracked][0][0]==kind:return tracked
        hint=self.motion.relative(now)
        matches=[]
        for uid,(old,_) in self.markers.items():
            if old[0]!=kind or uid in excluded:continue
            dx,dy=abs(old[1]-x),abs(old[2]-y)
            if uid==self.door_id:
                if (fb.calibrated or fb.progress or
                        hint and hint.confidence>=.7 and abs(hint.x-x)<=36 and abs(hint.y-y)<=32):
                    return uid
            if dx<=64 and dy<=72:matches.append((dx+dy,uid))
        if matches:return min(matches)[1]
        uid=max(self.markers,default=0)+1
        if len(self.markers)>=8:
            del self.markers[next(k for k in self.markers if k!=self.door_id)]
        return uid

    def note_camera(self,now,fb,sent):
        """Remember two unanswered yaw commands briefly, never a synthetic angle."""
        if not self.background or not self.window or not self.client_size:
            self.quiet_turn=self.strafe_window=None
            return
        if fb.invalidated:
            self.quiet_turn=None
            return
        if not sent:return
        previous,self.quiet_turn=self.quiet_turn,None
        if fb.move not in ('turn_left','turn_right'):return
        if fb.calibrated or fb.yaw_deg is not None or (not fb.still and fb.confidence>=.65):
            self.strafe_window=None
            return
        if not (fb.stale_turn and self.space.stationary and fb.optical in ('lk','sift')
                and .8<=fb.flow_confidence<=1. and self.confirmed_room==(self.floor,self.total)
                and sent[0] in (*DOORS,'search')):return
        context=(self.window,self.client_size)
        key=(context,self.confirmed_room,sent,fb.move)
        self.quiet_turn=(key,now)
        if previous and previous[0]==key and .035<=now-previous[1]<=2.:
            if not self.prefer_strafe(now):
                trace_ui('hotel','door_camera','no_response',score=fb.flow_confidence)
            self.strafe_window=(context,now)

    def prefer_strafe(self,now):
        # Never authorizes an unmarked step or a turn in another window.
        return bool(self.background and self.strafe_window and
                    self.strafe_window[0]==(self.window,self.client_size)
                    and 0<=now-self.strafe_window[1]<60.)

    def feedback(self,g,now,target=None):
        self.feedback_seen=True
        room=(self.floor,self.total)
        if room!=self.marker_room:
            self.markers.clear()
            self.marker_room=room
            self.door_id=0
        if self.focus_kind and target and target[0]!=self.focus_kind:target=None
        def observe(key):
            return self.motion.observe(g,now,background=self.background,room=key,
                                       kind=target[0] if target else '',
                                       point=target[1:] if target else None,size=self.client_size,
                                       window=self.window)
        key=(*room,self.door_id)
        fb=observe(key)
        context=(room,self.window,self.client_size) if self.background and self.confirmed_room==room else None
        self.space.observe(g,now,context,fb,self.motion.fov_deg)
        sent,self.sent_step=self.sent_step,None
        self.note_camera(now,fb,sent)
        if target or fb.invalidated:
            self.back_unchanged=False
        elif sent and sent[0]=='reframe_back':
            # A close wall recedes faster than an open hall. For a wider
            # contraction require a confident, symmetric SIFT measurement.
            # This evidence can shorten the wait for the recovery watchdog
            # only. It never authorizes movement, yaw calibration or Esc.
            receding=(fb.optical=='sift' and .85<=fb.flow_confidence<=1.
                      and not fb.still and -120<=fb.flow_spread<-80
                      and abs(fb.flow_spread-fb.spread)<=12 and abs(fb.flow_dx)<=12
                      and abs(fb.flow_dy)<=15 and abs(fb.dx-fb.flow_dx)<=8)
            self.back_unchanged=(fb.move=='back' and .40<=fb.confidence<=1.
                                 and abs(fb.dx)<=45 and abs(fb.dy)<=15
                                 and (-85<=fb.spread<=5 or receding) and fb.yaw_deg is None)
        if target:
            uid=self.bind_marker(target,now,fb)
            if uid!=self.door_id:
                key=(*room,uid)
                self.motion.restore_failures(key,self.markers.get(uid,(None,()))[1])
                self.door_id=uid
                fb=observe(key)
            self.markers[uid]=(target,self.motion.failures())
            self.space.remember(uid,target)
        if target:
            self.failed_scans=0
            self.reframe_at=self.reframe_scan_end=None
        elif (sent and sent[0]=='reframe' and self.reframe_at is not None and self.failed_scans>=2
              and self.background and self.confirmed_room==room and self.room_probe
              and self.room_probe[0]==room and 0<now-self.room_probe[1]<=NAV_RECHECK_MAX
              and .035<=now-self.reframe_at<=1.5
              and (measured_left(fb) or (
                    fb.move=='left' and not (fb.invalidated or fb.still or fb.stale_side or fb.optical)
                    and fb.side_direction=='left'))):
            # A verified left reframe moved both walls right. Failed scans
            # before it no longer describe this view. Strong parallax can
            # confirm direction alone. It cannot authorize another strafe.
            self.failed_scans=0
            self.reframe_scan_end=min(self.searches+2,60)
        elif sent and sent[0]=='search':
            self.failed_scans=(self.failed_scans+1 if self.space.stationary and fb.stale_turn else 0)
        if not target or not sent and fb.invalidated:
            self.table_blocks=0
        elif sent:
            blocked=(sent[0].startswith('sidestep_table_') and sent[1]==self.door_id
                     and self.space.stationary and fb.stale_side)
            self.table_blocks=self.table_blocks+1 if blocked else 0
        self.gate_hint=self.gate.observe(g,now,room=key,background=self.background,
                                         size=self.client_size,target=target,expected=self.approach_x)
        # The motion estimator consumes a delivered command once. Do not log
        # pending proposals, missing evidence, coordinates or door captions.
        step=(BYPASS_STEPS if fb.bypass else MOTION_STEPS).get(fb.move)
        if step and fb.confidence>0:
            result=('calibrated' if fb.calibrated else 'still' if fb.still else
                    'approaching' if fb.progress else 'scene_changed')
            emit_motion(step,result,fb.confidence,fb.elapsed_ms)
            if (not self.motion_log or self.motion_log[:2]!=(step,result)
                    or now-self.motion_log[2]>=1.):
                trace_ui('hotel',step,result,score=fb.confidence,elapsed_ms=fb.elapsed_ms)
                self.motion_log=step,result,now
        if fb.stale_walk:
            self.walk_still=True
            self.door_progress=False
        if self.side_attempt and fb.stale_side and target and target[0]==self.focus_kind:
            # The last sidestep was swallowed. Re-evaluate another side under
            # the existing three-attempt limit rather than walking into it.
            self.stalls=max(self.stalls,4)
        self.side_attempt=False
        return fb

    def recent_approach(self,now):
        # A two-frame shop crossing can still fail the worker's live camera
        # check as the grapple settles. Leave one recheck window for the
        # same visible sill. Never extend the age of an input frame.
        retry=(self.focus_kind=='supply' and self.reached_sill and self.last
               and self.last[:2]==('leaf_walk','walk'))
        return self.walk_at is not None and 0<=now-self.walk_at<=3+(NAV_RECHECK_MAX if retry else 0)

    def finishing_crossing(self,now):
        """Only a recent near-door walk can still be awaiting its crossing or transition."""
        if self.walk_still or not (self.approaching and self.near_door and self.recent_approach(now)):
            return False
        if self.focus_kind=='supply':
            return bool(self.confirmed_room==(self.floor,self.total) and self.floor in (3,9)
                        and not self.inside_shop and not self.vendor
                        and ((self.last and self.last[:2]==('leaf_walk','walk'))
                             or (self.leaf_steps and now<self.recover_at)))
        if self.focus_kind not in ('normal','hard','final'):return False
        return bool((self.last and self.last[:2]==('cross','walk'))
                    or (self.cross_steps==1 and now<self.recover_at))

    def wait_room(self,label):
        self.clear_stall()
        self.room_probe=self.preview=self.grapple_check=None
        self.motion.reset(keep_failures=True)
        self.gate.reset()
        self.space.reset()
        self.gate_hint=None
        self.cross_until=0.
        self.walk_at=self.after=self.lost_mark=None
        self.side_attempt=False
        return self.wait(label)

    def navigate(self,img,g,now,reader=None):
        self.searching=False
        self.recovery_reason=''
        key=(self.background,self.client_size,self.window)
        if self.view_key is not None and self.view_key!=key:
            self.interrupt()
            self.strafe_window=None
            self.passage=None
            if self.view_key[2]!=self.window:
                self.markers.clear()
                self.door_id=0
                self.motion.reset()
        self.view_key=key
        value=floor_number(g,img,reader,with_total=reader is not None)
        self.observed_floor=None
        if not value or (self.confirmed_room and not isinstance(value,tuple)):
            return self.wait_room('等待房间进度清晰')
        if isinstance(value,tuple):
            floor,total=value
            if self.background and g[130:540,120:1160].max()<=8:
                return self.wait_room('等待房间画面恢复')
            if self.confirmed_room:
                previous,limit=self.confirmed_room
                if total!=limit or floor not in (previous,previous+1):
                    return self.wait_room('房间进度不连续，等待核对')
            # Verify the whole fraction alongside the two normal door frames.
            # A single OCR fluctuation must not reset the current room budget.
            paired=bool(self.room_probe and self.room_probe[0]==value and
                        0<now-self.room_probe[1]<=NAV_RECHECK_MAX)
            conflict=self.room_probe is not None and self.room_probe[0]!=value
            self.total=total
            self.scene=room_view(g)
            candidates=None
            moving=bool(self.confirmed_room and value!=self.confirmed_room)
            if moving:
                p=self.passage
                if not p or p.room!=self.confirmed_room or not p.changed(now,self.scene):
                    return self.wait_room('等待确认已通过房门')
                if paired and self.preview and np.array_equal(self.preview.scene,self.scene):
                    # Use the same timeout across duplicate frames and
                    # a restarted pair, even on very slow captures.
                    return self.wait('核对下一房间进度')
                # A fresh full scan can reveal the previous marker even when a
                # stronger alternative occupied the first slot in the new frame.
                options=[]
                raw=doorway(img,g,reader,hint=None,focus='',alternatives=options)
                if p.old_door([raw,*options],self.vendor):
                    return self.wait_room('原房门仍然可见，等待核对')
                candidates=raw,options
            if not paired:
                self.clear_stall()
                self.last=self.grapple_check=self.search_view=None
                self.preview=None
                if moving:
                    # A shop can lead directly to another door. Stage its first
                    # observation separately, leaving the live retry counters intact.
                    preview=Route()
                    preview.now=now
                    preview.total=total
                    preview.scene=self.scene
                    preview.background=self.background
                    preview.client_size=self.client_size
                    preview.window=self.window
                    preview.vendor=self.vendor
                    preview.grapple_enabled=self.grapple_enabled
                    preview.grapple_floors=self.grapple_floors.copy()
                    preview._navigate_room(img,g,now,reader,floor,candidates)
                    seen=self.wait_room('核对下一房间进度')
                    self.preview=preview
                    self.room_probe=value,now
                    return seen
            else:
                if moving:self.passage=None
                self.confirmed_room=value
            if (self.passage and self.walk_at is not None and
                    np.array_equal(self.passage.scene,self.scene)):
                self.walk_still=True
            seen=self._navigate_room(img,g,now,reader,floor,candidates)
            self.room_probe=value,now
            if conflict:
                # The recovery watchdog must not authorize Esc on a stable
                # numerator when the room counts keep alternating.
                self.observed_floor=None
                self.observed_marker=False
            if not paired and seen.action:
                self.pending=None
                return Seen(PREFIX+'核对房间进度')
            return seen
        # Pixel-only tools without an OCR reader can still use single digits.
        return self._navigate_room(img,g,now,reader,value)

    def _navigate_room(self,img,g,now,reader,floor,candidates=None):
        self.feedback_seen=False
        seen=self._choose_door(img,g,now,reader,floor,candidates)
        if not self.feedback_seen:self.feedback(g,now)
        return seen

    def recheck_retreat(self,img,g,now,reader,floor):
        """Cancel a pending or ongoing retreat when the nearby crest is back."""
        old,self.retreat_probe=self.retreat_probe,None
        room=(floor,self.total)
        if (reader is None or not self.approaching or (not self.background and self.focus_kind!='normal')
                or self.vendor or self.inside_shop or self.approach_x is None
                or self.focus_kind not in ('normal','hard','final','supply')
                or self.confirmed_room!=room or not self.room_probe or self.room_probe[0]!=room
                or not 0<now-self.room_probe[1]<=NAV_RECHECK_MAX):return
        raw=self.find_door(img,g,now,reader)
        if not raw:return
        if self.alternatives:
            # A second door outside the old approach corridor cannot
            # explain the crest returning directly over our last walk.
            # If two could match, keep the original bounded detour.
            nearby=[d for d in (raw,*self.alternatives) if abs(d[1]-self.approach_x)<=240]
            if len(nearby)!=1 or nearby[0][0]!='normal':return
            raw=nearby[0]
        tolerance=240 if self.background and not self.alternatives else 40
        if (raw[0]!=self.focus_kind or abs(raw[1]-self.approach_x)>tolerance
                or not 295<=raw[1]<=760 or not 32<=raw[2]<155
                or self.verified_door(raw,img,g,reader,floor)!=raw):return
        self.retreat_probe=(raw,now,self.scene)
        if (not old or old[0][0]!=raw[0] or not .035<=now-old[1]<=NAV_RECHECK_MAX
                or abs(old[0][1]-raw[1])>28 or abs(old[0][2]-raw[2])>20
                or np.array_equal(old[2],self.scene)):
            return self.wait('核对重新出现的门标')
        # Charge the recovery just like a full detour. Neither a new walk nor
        # a floor transition is authorized until fresh observations follow.
        self.finish_detour()
        self.walk_at=self.passage=None
        self.focus_kind=raw[0]
        self.near_door=False
        self.door_hint=None
        if self.alternatives:self.returned_crest=raw,now
        self.cross_until=0.
        return self.wait('已重新定位门标')

    def finish_detour(self):
        self.retreat_probe=None
        self.recover_at=0.
        self.back_steps=0
        self.approach_x=None
        self.recoveries+=1
        self.align_steps=0
        self.cross_steps=0
        self.after=None
        self.focus_kind=''
        self.stalls=0
        self.lost_at=None
        self.approaching=False
        self.walks=3

    def _choose_door(self,img,g,now,reader,floor,candidates=None):
        self.observed_floor=floor
        if floor!=self.floor:
            entered_shop=(self.focus_kind=='supply' and self.approaching
                          and self.floor is not None and floor==self.floor+1)
            preview=self.preview
            self.reset_door()
            self.last=None
            if preview and preview.floor==floor:
                self.last=preview.last
                self.door_hint=preview.door_hint
                self.grapple_check=preview.grapple_check
            self.floor=floor
            self.inside_shop=entered_shop
        # Reserve up to two 3-back + 2-side recoveries separately. Never
        # reset the approach budget when we reacquire the same room.
        if self.steps-self.searches-min(10,self.reposition_steps)>=46:
            return self.stalled('过门步数已达上限','选门无进展，请手动过门')
        # A golden threshold is shared by all doors. It can only complete
        # a verified approach, never decide which room to enter.
        geometry=self.inside_shop or (self.approaching and self.focus_kind in ('normal','hard','final','supply'))
        # In the foreground the sign can scroll above the frame on the last
        # step. Only finish straight ahead, following a verified close shop
        # approach in the current room. Lamps alone must not select a door.
        close_shop=(self.focus_kind=='supply' and self.approaching and self.near_door
                    and self.confirmed_room==(floor,self.total) and self.approach_x is not None
                    and not self.walk_still and self.recent_approach(now))
        if ((self.background or close_shop) and floor in (3,9) and not self.vendor and not self.inside_shop
                and self.focus_kind in ('','supply') and now>=self.recover_at and self.leaf_steps<3):
            centre=supply_opening(img)
            if centre is not None and (self.background or
                    (390<=centre<=555 and abs(self.approach_x-centre)<=95)):
                if 390<=centre<=555:
                    return self.propose('leaf_walk','直穿补给商店门槛',(centre,80),'walk')
                if 555<centre<=655:
                    return self.propose('leaf_walk','向右斜穿金色门槛',(centre,80),'walk')
                if 190<centre<390:
                    return self.propose('leaf_diagonal','斜穿金色门槛',(centre,460),'walk')
                return self.align_threshold(centre,465,75)
        if geometry and self.background and self.leaf_steps<3 and now>=self.recover_at:
            # The door crest still gives a more accurate bearing than a
            # partial reflection until the caption scrolls off the screen.
            centre=low_sill(img,g) or close_arch(img)
            tolerance=55
            if centre is None and not (self.door_hint and self.door_hint[2]>=105):
                lintel=portal_lintel(img,with_width=True)
                if lintel:
                    centre,width=lintel
                    # A/D overshoots when the player is already between
                    # the posts. Only widen after a confirmed approach.
                    if self.approaching and self.near_door and width>=330:tolerance=82
                    # A short D pulse can overshoot an already open arch.
                    # Require the previous labelled battle crest beneath the
                    # same arch, a recent forward approach and two lintel hits.
                    elif (self.approaching and self.near_door and 200<=width<330
                          and self.focus_kind in ('normal','hard','final') and self.door_hint
                          and self.door_hint[0]==self.focus_kind and self.door_hint[2]<100
                          and abs(self.door_hint[1]-centre)<=46 and 516<=centre<=542
                          and self.walk_at is not None and 0<now-self.walk_at<=2.
                          and not self.walk_still and not self.vendor and not self.inside_shop):
                        return self.narrow_lintel_step(g,centre,width)
            if centre is not None:
                if abs(centre-460)>tolerance:return self.align_threshold(centre,460,tolerance)
                return self.propose('leaf_walk','穿过近处门槛',(centre,80),'walk')
            centre=front_opening(img)
            if centre is not None:
                return self.propose('leaf_walk','穿过正面敞开的房门',(centre,80),'walk')
        if geometry and self.background and not self.vendor and not self.inside_shop and self.leaf_steps<3:
            if now>=self.recover_at:
                centre=None if self.door_hint and self.door_hint[2]>170 else side_sill(img,g)
                if centre is not None:
                    return self.propose('leaf_diagonal','斜穿金色门槛',(centre,460),'walk')
            latch=door_handle(img)
            if latch is not None:
                centre=threshold_center(img)
                if now<self.recover_at:return self.wait('核对是否过门')
                if centre is not None and 55<centre-latch<245 and 95<centre<391:
                    return self.propose('leaf_diagonal','斜穿金色门槛',(centre,460),'walk')
                if 515<latch<920 and np.count_nonzero(g[:53,latch-90:latch+36]>180)>32:
                    return self.propose('leaf_clear','侧移对准门扇右侧',(640+max(80,(latch-400)//2),360),'right')
            elif self.leaf_steps:
                centre=threshold_center(img)
                if centre is not None and 95<centre<391 and now>=self.recover_at:
                    return self.propose('leaf_diagonal','斜穿金色门槛',(centre,460),'walk')
            edge=open_leaf(img)
            if edge is not None and edge<585:
                if now<self.recover_at:return self.wait('核对是否过门')
                if self.leaf_steps==0 and edge>478 and not (self.door_hint and self.door_hint[2]>150):
                    return self.propose('leaf_clear','侧移对准门扇右侧',(705,360),'right')
                if 375<edge<560 and not (self.door_hint and self.door_hint[2]>150):
                    return self.propose('leaf_walk','通过门扇和金色门槛',(edge,80),'walk')
        if self.recover_at:
            if now<self.recover_at:return self.wait('核对是否过门')
            # A side approach can reach the aisle before the actual doorway.
            # Reacquire a visible crest before backing away from it.
            if self.background and self.leaf_steps and not self.back_steps and not self.cross_steps:
                fresh=self.find_door(img,g,now,reader)
                fresh=self.verified_door(fresh,img,g,reader,floor)
                if fresh and fresh[2]<155 and 295<=fresh[1]<=760 and (
                        not self.focus_kind or fresh[0]==self.focus_kind):
                    self.recover_at=0.
                    self.after=None
            if not self.recover_at:return self.wait('已重新定位门标')
            centre=threshold_center(img)
            if self.cross_steps==1 and centre is not None and abs(centre-525)<=82:
                return self.propose('cross','继续穿过金色门框',(640,80),'walk')
            if self.recoveries>=2:return self.stalled('两次绕门后仍未通过','选门无进展，请手动过门')
            if self.back_steps<=3:
                recovered=self.recheck_retreat(img,g,now,reader,floor)
                if recovered:return recovered
            # With a side approach the open door leaf can hide the threshold.
            # Reverse far enough to clear the leaf, then change the line of
            # approach. Reacquire the door instead of reusing the old bearing.
            if self.back_steps<3:
                return self.unmarked_step(g,'retreat','退出门框重新对准',(640,360),'back')
            # Choose the detour and its length in the same units as the planner.
            offset=door_lane(self.approach_x)
            if self.back_steps<(4 if self.background and offset else 5) and centre is None:
                # An outward-opening leaf is usually on the left. With no
                # camera rotation, clear it on the right before approaching.
                side='right' if (self.recoveries==0)==self.background else 'left'
                if self.background and offset:
                    side='left' if offset<0 else 'right'
                self.feedback(g,now)
                return self.detour('bypass','侧移绕开门扇',(640,360),self.approach_x,
                                   preferred=side,near=True,repeat=self.back_steps>3)
            self.finish_detour()
        # Geometry is useful only after choosing the door on this floor.
        # Avoid the full-room OCR pass while a verified close door scrolls
        # above the frame. Both the floor and sill are re-read on each step.
        if geometry and self.background and ((self.approaching and self.near_door and self.focus_kind)
                                or self.threshold_turns or self.last and self.last[0]=='threshold'):
            centre=threshold_center(img)
            if centre is not None and 160<centre<890:
                return self.align_threshold(centre)
        if candidates is None:raw=self.find_door(img,g,now,reader)
        else:raw,self.alternatives=candidates
        # Do not yaw back to the same occluded view after a rightward scan.
        # Require two fresh observations of the paired doors before moving
        # sideways. No old bearing or partial label may authorize W or F.
        covered=shifted=lost_left=False
        if raw and raw[0]=='event' and raw[1]>650 and self.focus_kind in ('','normal'):
            if 190<raw[2]<350 and not self.approaching and not self.inside_shop:
                covered=covered_battle_label(g,raw[2])
            if self.focus_kind=='normal' and self.after:
                (x,y),move=self.after
                lost_left=move in ('left','turn_left') and x<550 and y>190 and abs(raw[2]-y)<18
            # While the avatar completely hides the label, a short left
            # step must move the right-hand crest right on the same row.
            if self.uncover_anchor:
                x,y,when=self.uncover_anchor
                shifted=0<=now-when<2.5 and 6<raw[1]-x<=120 and abs(raw[2]-y)<18
        else:
            self.uncover_anchor=None
        target=None if covered and self.uncover_steps<UNCOVER_LIMIT else self.verified_door(raw,img,g,reader,floor)
        if raw and self.focus_kind=='normal' and (not target or target[0]!=self.focus_kind):
            # A different or rejected marker invalidates the old approach,
            # even if it disappears again on the next frame.
            self.approach_x=None
            self.cross_until=0.
        if not target and (covered or shifted or lost_left):
            self.cross_until=0.
            self.door_hint=None
            if self.uncover_steps>=UNCOVER_LIMIT:
                return self.stalled('侧移后战斗门仍被遮挡','战斗门仍被遮挡，等待门标露出')
            return self.propose('uncover','侧移复核遮挡的战斗门',raw[1:],'left')
        if raw and not target:
            self.cross_until=0.
            geometry=False
        previous_target=self.door_hint
        self.door_hint=target
        if self.vendor:self.inside_shop=True
        if (raw and raw[0]=='supply') or (target and target[0]=='supply'):
            # The merchant and the entrance share a name and crest. A healing
            # station or vendor prompt proves we are already inside this shop.
            if not self.inside_shop and reader is not None:
                self.inside_shop=any(t in ('恢复生命值','购买') for t,_,_ in
                                     reader.words(img,25,75,1255,411,.73,1.4))
            if self.inside_shop and target and target[0]=='supply':target=None
        self.observed_marker=target is not None
        feedback=self.feedback(g,now,target)
        if self.edge_scan:
            edge=self.uncover_edge(img,g,now,raw,target,feedback)
            if edge:return edge
        correction=self.clear_pillar(g,now,raw,target,previous_target,feedback)
        if correction:return correction
        # The avatar can cover the gold band on the left. A fresh shop
        # crest just above the opening still fixes the direction of travel.
        if (self.background and target and target[0]=='supply' and self.focus_kind in ('','supply')
                and not self.inside_shop and not self.vendor and not self.recover_at and self.leaf_steps<3
                and 85<=target[2]<=118 and 360<=target[1]<445):
            return self.propose('leaf_diagonal','向左斜穿补给商店门槛',(target[1],460),'walk')
        # At point blank range a partially clipped crest can still match.
        # Prefer a verified, aligned threshold directly under that same crest.
        if target and target[2]<105 and (not self.focus_kind or self.focus_kind==target[0]):
            # At close range even a tapped strafe can jump across the whole
            # opening. Blend a short right step into the forward movement.
            if (self.background and not self.vendor and not self.inside_shop and
                    not self.recover_at and self.leaf_steps<3):
                sill=right_open_sill(img,target[1])
                if sill is not None:
                    return self.propose('leaf_walk','向右斜穿金色门槛',(sill,80),'walk')
            centre=threshold_center(img)
            if centre is not None and abs(centre-target[1])<95 and abs(centre-525)<=82 and (
                    not self.background or 472<=target[1]<=575):
                return self.propose('cross','穿过金色门框',(640,80),'walk')
        if geometry and not target and (self.approaching or not self.searches or self.threshold_turns):
            centre=threshold_center(img)
            if centre is not None:
                # Never interact near a door. Rotate towards its opening, then
                # walk once and check for a room transition before moving again.
                return self.align_threshold(centre)
            # A 4K capture can outlast the short crest-loss window. Verify
            # the white portal on two new frames before one last forward step.
            if (not raw and self.focus_kind=='normal' and self.near_door and self.approaching
                    and not self.cross_steps and self.approach_x is not None
                    and self.walk_at is not None and 0<=now-self.walk_at<=3):
                jamb=white_sill(img,g,self.approach_x)
                if jamb is not None:
                    return self.propose('cross','穿过白雾门槛',(jamb,550),'walk')
            # Mist can refine a recent approach sideways. It never chooses
            # a door, authorizes a forward step or overrides a static sill.
            gate=self.gate_hint
            if (not raw and self.background and gate and gate.confidence>=.75 and
                    self.focus_kind in ('normal','hard','final') and self.near_door and
                    self.approaching and self.approach_x is not None and not self.cross_steps and
                    self.walk_at is not None and 0<=now-self.walk_at<=3 and
                    abs(gate.x-self.approach_x)<=48 and 160<gate.x<890 and abs(gate.x-525)>95):
                return self.align_threshold(gate.x)
        if not target or self.focus_kind and target[0]!=self.focus_kind:
            self.corrections=[]
            # Count a loss only after a delivered correction or walk. Flicker
            # during a stationary two-frame check cannot consume retries.
            if self.after and previous_target and self.focus_kind==previous_target[0]:
                self.lost_mark=previous_target
                self.after=None
            # Reorient once after landing between two doors. Only a fresh
            # sighting of the chosen door can authorize a forward step.
            if (self.grapple_side and now-self.until<1.5 and self.grapple_enabled
                    and not self.inside_shop and not self.vendor and self.focus_kind):
                side=self.grapple_side
                if self.background:
                    return self.propose('grapple_shift','钩索落地，侧移寻找'+DOORS[self.focus_kind]+'门',
                                        (440 if side=='left' else 840,200),side)
                return self.propose('grapple_turn','钩索落地，寻找'+DOORS[self.focus_kind]+'门',
                                    (440 if side=='left' else 840,200),'turn_'+side)
            if not target and now<self.cross_until:
                return self.unmarked_step(g,'cross','穿过已对准的房门',(640,80),'walk')
            if self.focus_kind:
                if self.lost_at is None:self.lost_at=now
                if now-self.lost_at<1.4:
                    return self.wait('重新核对'+DOORS[self.focus_kind]+'门标')
                if self.near_door and not target:
                    # Back up enough to recover the clipped caption instead of
                    # turning away from the threshold to scan the whole room.
                    self.near_door=False
                    self.recover_at=now+.1
                    return self.wait('门标已出画，准备重新对准')
                # Reacquire on this floor without walking on an old reading
                # or replenishing the search/step budget.
                self.focus_kind=''
                self.after=self.last=None
                self.approaching=False
                self.stalls=self.stale_turns=0
                self.walks=0
                self.lost_at=None
                return self.wait('重新寻找房门标记')
            # Low sensitivity can require more than 29 steps for a full turn.
            # Keep scanning and walking on separate, finite budgets.
            self.searching=not self.inside_shop and not self.approaching and self.after is None
            if not self.approaching and self.searches<60 and self.after is None:
                continued=False
                if self.searching:
                    # Compare the scenery on both sides, away from the avatar
                    # and HUD, once per delivered scan. Never press F to search.
                    view=cv2.resize(np.hstack((g[230:430,30:355],g[230:430,820:1210])),(80,24))
                    if self.search_view is not None and self.search_view[0]!=self.searches:
                        count,previous,background=self.search_view
                        delta=cv2.absdiff(previous,view)
                        self.static_views=self.static_views+1 if background and self.background and delta.mean()<4 else 0
                        # A delivered yaw and new scenery on both sides already
                        # give us two distinct empty scans of the same room.
                        # Walking and alignment still require a second sighting.
                        continued=(count+1==self.searches and background==self.background
                                   and 0<=now-self.until<.65 and not self.last
                                   and delta[:,:36].mean()>7 and delta[:,36:].mean()>7)
                    self.search_view=(self.searches,view,self.background)
                if self.background and self.searching:
                    if not raw and self.reframe_at is not None and self.failed_scans>=2:
                        if now-self.reframe_at<.45:return self.wait('等待侧移后视角稳定')
                        return self.stalled('后台转向无响应，侧移后仍未找到房门','等待清晰的房门标记')
                    if self.reframe_scan_end is not None:
                        if now-self.reframe_at<.45:return self.wait('等待侧移后视角稳定')
                        if self.searches>=self.reframe_scan_end:
                            self.last=None
                            if raw or self.alternatives or not open_aisle(g):
                                self.back_unchanged=False
                            # The first post-release observation comes after
                            # 650 ms. Require another live, stable pair before
                            # the independent recovery watchdog can even arm.
                            if (self.back_unchanged and self.probe_pair(g)
                                    and 1.05<=now-self.reframe_at<=3.5):
                                return self.stalled('后撤后仍朝向原墙面，未发现门标','等待清晰的房门标记')
                            return Seen(PREFIX+'调整视野后等待清晰的房门标记')
                        # A/D moved both walls, but two posted turns did not.
                        # Try the reverse camera reset once instead of turning
                        # in place again. Never use this when a crest was lost.
                        if (not raw and not self.alternatives and not self.markers
                                and self.window and not self.vendor and not self.grapple_settle
                                and not self.walks and not self.align_steps and not feedback.invalidated
                                and now-self.reframe_at<=2.5 and open_aisle(g)):
                            return self.probe(g,'reframe_back','后撤重置视角寻找门标',(640,360),'back')
                    if self.static_views>=2 and view.std()>9:
                        # A client can accept A/D but ignore mouse yaw. Do not
                        # oscillate or blindly walk. Keep scanning for a crest
                        # until DoorRecovery verifies the original room.
                        if self.reframes:
                            if not self.backed_from_table and healing_prompt(img,reader):
                                return self.unmarked_step(g,'back_from_table','后退避开回血桌，重新找门',(640,360),'back')
                            self.last=None
                            return Seen(PREFIX+'后台镜头未转动，继续识别门标，超时后核对恢复选项')
                        self.edge_seed=None
                        if raw and raw[0]=='event' and 90<=raw[1]<=430 and not self.alternatives:
                            self.edge_seed=(*raw[1:],None)
                        return self.unmarked_step(g,'reframe','侧移寻找门标',
                                                  raw[1:] if self.edge_seed else (640,360),'left')
                return self.propose('search','尝试转动视角寻找门标',(930,200),'turn_right',
                                    continued_scan=continued)
            if self.searches>=60:return self.stalled('多次转向后仍未找到房门','等待清晰的房门标记')
            return self.wait('等待清晰的房门标记')
        self.lost_at=None
        kind,x,y=target
        if self.lost_mark:
            old_kind,u,v=self.lost_mark
            self.lost_mark=None
            same=kind==old_kind and abs(x-u)<=32 and abs(y-v)<=15
            self.resights=self.resights+1 if same else 0
            if self.resights>=3:
                self.stalls=max(self.stalls,4)
                self.resights=0
        # The landing camera can slide another 300 px while both doors are
        # already readable. Do not spend the no-progress budget on that slide.
        if self.grapple_settle:
            if now<self.grapple_settle and (
                    not previous_target or previous_target[0]!=kind
                    or abs(previous_target[1]-x)>9 or abs(previous_target[2]-y)>6):
                self.last=None
                return self.wait('等待钩索落地后门标稳定')
            self.grapple_settle=0.
            if self.background:self.stale_turns=2
        self.grapple_side=''
        if (self.grapple_enabled and floor not in self.grapple_floors and not self.vendor
                and not self.inside_shop and not self.near_door and not self.recover_at):
            hook=grapple_prompt(img,g,target,reader)
            if hook:
                side=('left' if x<hook[0] else 'right') if abs(x-hook[0])>=110 else ''
                previous=self.grapple_check
                self.grapple_check=(floor,kind,side,x,y,now)
                if not (previous and previous[:3]==(floor,kind,side) and abs(previous[3]-x)<=40
                        and abs(previous[4]-y)<=42 and 0<now-previous[5]<=NAV_RECHECK_MAX):
                    self.last=None
                result=self.propose('grapple','使用钩索靠近'+DOORS[kind]+'门',hook,'F')
                # A failed or stale send may never call record(). Do not
                # keep issuing F even if OCR briefly reports another floor.
                if result.action:self.grapple_floors.add(floor)
                return result
        if self.background and self.static_views>=2:
            self.stale_turns=2
        self.search_view=None
        self.static_views=0
        self.cross_until=0.
        # The camera sits over the character's right shoulder. Progressively
        # align with the walking line, especially near a door that opens outward.
        aim=max(548,610-17*self.walks)
        if self.background and y<135:
            # Aim just right of the crest so the left leaf clears the player.
            aim=(520 if kind=='supply' else 508) if y<100 else 550
        error=abs(x-aim)
        # A delayed strafe can finish after we already counted the last
        # stationary frame. A newly aligned crest still needs two sightings.
        if (self.stalls>=4 and not self.approaching and previous_target
                and previous_target[0]==kind and abs(previous_target[1]-aim)>95 and error<=55):
            self.stalls=0
        if self.after:
            old,action=self.after
            self.after=None
            turning=action.startswith('turn')
            if turning:
                unchanged=abs(x-aim-(old[0]-640))<6 and abs(y-old[1])<6
                self.stale_turns=self.stale_turns+1 if unchanged or feedback.stale_turn else 0
            if turning or action in ('left','right'):
                better=(not feedback.still and error<abs(old[0]-640)-max(5,abs(old[0]-640)*.08))
            else:
                # A walking target rises as we approach. Four pixels of idle
                # bob, or a marker drifting down and away, cannot clear a stall.
                better=not self.walk_still and (feedback.progress or (
                    not feedback.still and old[1]-y>=8 and abs(x-old[0])<90))
            self.stalls=0 if better else self.stalls+1
            if better:self.resights=0
        label=DOORS[kind]+'门'
        # Count delivered changes of direction, never duplicate OCR frames.
        # Back off once and reacquire this door instead of unlocking the camera.
        if (not self.inside_shop and len(self.corrections)==4 and now-self.corrections[0][0]<=4.5
                and error>65 and y>=135):
            if self.realignments>=2:return self.stalled('重新对准后反复偏离门标','反复偏离门标，请手动对准房门')
            return self.propose('realign','后退重新对准'+label,(x,y),'back')
        # On renewal the shop can look like a normal door room. The healing
        # table blocks the straight path even with a centred sword marker.
        # Match its interaction text, never activate it. Recheck both the
        # table and the same exit before each bounded step to its right.
        if (self.background and self.approaching and self.walks>=2 and (self.stalls>=2 or self.table_blocks)
                and (self.sidesteps<3 or self.table_blocks) and kind in ('normal','hard','final')
                and 135<=y and 0<=x-aim<=(95 if y>=185 else 85) and healing_prompt(img,reader)):
            if self.table_blocks>=2 or self.sidesteps>=3:
                return self.stalled('多次侧移仍被回血桌挡住','回血桌挡路，等待重新对准房门')
            plan=self.space.detour(now,self.door_id,door_lane(x,aim),'right',aim=aim,right_first=True)
            if plan is not None and (not plan.path or plan.side!='right'):
                return self.stalled('回血桌右侧通路受阻','回血桌挡路，等待重新对准房门')
            seen=self.propose('sidestep_table_'+kind,'向右绕过回血桌',(x,y),'right')
            if seen.action and plan is not None:
                trace_ui('hotel','door_detour_right','spatial_path',score=plan.score)
            return seen
        if self.stalls>=4:
            # A table can block lateral alignment before the first walk.
            # Back off once, never interact, and read the crest again.
            if (self.background and not self.backed_from_table and self.stale_turns>=2
                    and self.align_steps>=2 and kind in ('normal','hard','final')
                    and y>=135 and error>95 and healing_prompt(img,reader)):
                return self.unmarked_step(g,'back_from_table','后退避开回血桌，重新对准'+label,(x,y),'back')
            # A merchant's table can block a straight path. Move sideways
            # only while two fresh frames still show the same centred door.
            if self.sidesteps<3 and self.approaching and error<=55 and y>=135:
                return self.detour('sidestep_'+kind,'侧移绕过障碍',(x,y),x,aim=aim)
            return self.stalled('多次调整仍未接近房门','选门无进展，请手动过门')
        near=self.background and y<135
        tolerance=72 if near and y>=100 else (65 if not self.walks else 36)
        # Distant crests stay near screen centre while the walking line
        # shifts towards the shoulder. Defer small corrections until closer.
        if self.background and y>=135:
            tolerance=max(tolerance,95 if y>=185 else 85)
        no_yaw=self.stale_turns>=2 or self.prefer_strafe(now)
        if self.background and no_yaw:
            # A minimum strafe can move the marker by over 100px. Advance
            # when it is already within the opening instead of oscillating.
            tolerance=max(tolerance,72 if y<135 else 58)
        # At point blank a minimum strafe can overshoot the opening.
        if self.background and y<100:
            # The avatar hides the sill at a wide, head-on shop entrance.
            # Two matching readings of the labelled crest suffice here.
            wide_shop=kind=='supply' and y<60
            lower,upper=(405,630) if wide_shop else (455 if kind=='supply' else 440,610)
            if lower<=x<=upper:
                return self.propose(kind,'走向'+label,(x,y),'walk')
            if self.align_steps<14 and 400<=x<=640:
                return self.propose(kind,'侧移对准'+label,(640+x-aim,y),'left' if x<aim else 'right')
        if error>tolerance:
            # Some clients ignore posted mouse motion. Use the same two-frame
            # door check and a short A/D step, only while the marker is visible.
            avoid_yaw=self.uncover_steps and kind=='normal' and x<aim and y>190 and not self.approaching
            if (no_yaw or avoid_yaw) and 36<error<530 and self.align_steps<(14 if near else 10):
                return self.propose(kind,'侧移对准'+label,(640+x-aim,y),'left' if x<aim else 'right')
            return self.propose(kind,'对准'+label,(640+x-aim,y),'turn_left' if x<aim else 'turn_right')
        return self.propose(kind,'走向'+label,(x,y),'walk')

    def detour(self,name,label,point,x,*,aim=525,preferred='right',near=False,repeat=False):
        side=self.motion.bypass(x,aim=aim,preferred=preferred,near=near,repeat=repeat)
        plan=self.space.detour(self.now,self.door_id,door_lane(x,aim),side,near=near,aim=aim)
        seen=self.propose(name,label,point,plan.side if plan else side)
        if seen.action and plan:
            trace_ui('hotel','door_detour_'+plan.side,'spatial_path',score=plan.score)
        return seen

    def align_threshold(self,centre,aim=525,tolerance=82):
        self.lost_at=None
        if self.background and aim==525:tolerance=95
        if abs(centre-aim)<=tolerance:
            return self.propose('cross','穿过金色门框',(640,80),'walk')
        if self.threshold_turns>=9:return self.stalled('多次侧移仍未对准门框','门框未对准，请手动过门')
        if self.background and 160<centre<890:
            return self.propose('threshold','侧移对准金色门框',(640+centre-aim,80),
                                'left' if centre<aim else 'right')
        return self.propose('threshold','对准金色门框',(640+centre-aim,80),
                            'turn_left' if centre<aim else 'turn_right')

    def confirm_recast(self,g,point):
        self.build.interrupt()
        self.card_action=''
        if point is None:
            self.recast_view=None
            return self.wait('等待重塑结束或手动选择催化剂')
        if self.card=='recast_retry':
            return self.wait('重塑已再次确认，页面仍在，请手动检查')
        view=recast_panels(g)
        same=(self.recast_view is not None and same_recast_point(self.recast_point,point)
              and same_recast_panels(self.recast_view,view))
        if self.card=='recast':
            if not same:
                self.recast_view=None
                return self.wait('重塑页面已变化或复核中断，请手动检查')
            if interaction_label()=='F':
                return self.propose('recast','重塑确认仍在，补按交互键',point,'F')
            return self.propose('recast','重塑确认仍在，补点确认按钮',point)
        if not same:self.last=None
        self.recast_view,self.recast_point=view,point
        return self.propose('recast','确认当前催化剂重塑',point)

    def observe(self,img,g,stage,now,reader=None):
        self.now=now
        self.recovery_reason=''
        # The ordinary catalyst header and its OK button can survive a fade.
        # A partial recast screen may wait, but never select a regular card.
        if stage=='cards' and ((g is None and self.card_stage=='recast')
                or match(g,'recast_hint') or match(g,'recast_arrow')
                or (lit(g,'recast_ok') and not card_row(g,stage))):
            stage='recast'
        self.build.observe_page(stage)
        if stage in ('approach','start','doors','lobby','shop_exit'):
            self.build.observe_party(img,now)
        self.door_progress=False
        self.observed_floor=None
        self.observed_marker=False
        self.vendor=stage=='shop_exit'
        if self.vendor:stage='doors'
        self.pending=None
        self.in_menu=stage in ('cards','recast','gift','souvenir')
        # Invalidate the retry even if the changed frame occurs while the
        # first confirmation is still settling. Never replay the old press.
        point=recast_confirm_point(g,reader,img) if stage=='recast' else None
        if stage!='recast' or (self.card=='recast' and self.recast_view is not None
                and now<self.until and (not same_recast_point(self.recast_point,point) or
                                       not same_recast_panels(self.recast_view,recast_panels(g)))):
            self.recast_view=None
        if stage=='card_notice':
            self.card_action=''
            if now<self.until:return self.wait('等待卡片提示关闭')
            if self.notices>=3:return self.wait('卡片提示仍在，请手动处理')
            return self.propose('dismiss_card','点击空白处关闭卡片提示',(640,593))
        if stage in ('doors','start','approach','result'):self.notices=0
        if stage=='doors' and self.card_stage:
            # A fresh room objective supersedes the post-card animation delay.
            # Navigation still requires two matching door observations.
            self.until=0.
        # A brief unrecognised frame cancels the pending key, not the safety cap.
        if not self.in_menu:
            self.card_action=''
            self.last=None if self.card_stage else self.last
            if stage:
                self.card_clicks=self.card_rounds=0
                self.card=self.card_stage=''
        elif stage!=self.card_stage:
            self.card_stage=stage
            self.card=self.card_action=''
            self.last=None
        if self.in_menu or stage in ('approach','start','buy','shop','result'):
            self.reset_door()
        if stage!='doors':
            self.clear_stall()
            self.space.reset()
            self.room_probe=self.preview=None
            self.grapple_side=''
            self.searching=False
            self.uncover_anchor=None
            self.cross_until=self.recover_at=0.
            self.walk_at=self.approach_x=None
            self.back_steps=0
        if not stage:
            self.in_menu=False
        if now<self.until:return self.wait('等待界面更新')
        if stage=='recast':return self.confirm_recast(g,point)
        if self.in_menu:
            # A lit confirmation also permits takeover after a manual selection.
            if not card_rounds_open(self.card_rounds):
                return Seen(PREFIX+f'选卡已尝试 {self.card_rounds} 次 · 请手动处理')
            ready_to_confirm=lit(g,'ok')
            if ready_to_confirm:
                # The enabled button shows the interaction shortcut. Prefer it
                # to moving the user's cursor. Retry only while still enabled.
                if self.card_action=='check_exit' and stage in CENTRES:
                    return self.propose('card_f','点击已亮起的确认按钮',(1143,659))
                return self.propose('card_f','按交互键确认选卡',CARD_POINT,'F')
            if self.card_clicks>=CARD_ROUNDS:
                return Seen(PREFIX+'选卡次数已达上限，请手动处理')
            point=CARD_POINT
            label='点击卡片'
            detail=''
            move='click'
            previous=self.build.offers
            self.choice=None
            if stage in ('cards','gift'):
                # Do not use a previous row's title while the panel is fading.
                ready=card_row(g,stage)
                if not ready:return self.wait('等待选卡快捷键')
                from actions import VIRTUAL,card_key
                default=VIRTUAL['hotel_card']==ord('2')
                if default:
                    choice=card_choice(stage,reader,img,self.build)
                    if choice:
                        x,title=choice
                        point=(x,CARD_POINT[1])
                        self.choice=self.build.offers[CENTRES[stage].index(x)]
                        detail=' · '+title
                        if self.choice.level:detail+=f' Lv{self.choice.level}'
                else:self.build.offers=None
                # The same column may now contain another card after a refresh.
                if self.build.offers!=previous:
                    self.last=None
                    self.card_action=''
                if self.card_action=='confirm' and default:
                    label='快捷键未选中，复核后'+label
                else:
                    move='hotel_card'
                    key=chr(card_key((2*point[0],444))) if default else '自定义快捷键'
                    label='按 '+key+' 选卡'
            return self.propose('card_pick',label+detail,point,move)
        if stage=='doors':return self.navigate(img,g,now,reader)
        self.last=None
        return None

    def track_passage(self,move,now):
        """Keep a pre-walk reference for later visual checks, never a crossing."""
        name=self.pending
        if move=='walk' and self.confirmed_room and self.scene is not None:
            explicit=name in ('cross','leaf_walk','leaf_diagonal')
            marker=self.markers.get(self.door_id,(None,()))[0]
            if explicit or marker and name in DOORS and name==marker[0]:
                self.passage=Passage(self.confirmed_room,now,marker,self.scene,explicit or marker[2]<168)
        elif move in ('back','left','right','turn_left','turn_right') or name=='grapple':
            self.passage=None

    def record(self,move,now):
        name=self.pending
        duration,self.move_ms=self.move_ms,0.
        if not name:return False
        self.retreat_probe=self.returned_crest=None
        self.motion.record(move,now,point=self.dispatched_point,name=name,duration_ms=duration)
        self.sent_step=name,self.door_id
        self.walked_door=self.sent_step if move=='walk' and name in DOORS else None
        # A camera reset is not a lateral collision. A dedicated healing
        # table or grapple correction must not bias the next doorway plan.
        if name in ('reframe','reframe_back'):
            self.reframe_at=now
            self.space.reset()
        else:
            related=not name.startswith('sidestep_table_') and name not in ('uncover','uncover_edge','grapple_shift')
            self.space.record(move,now,self.door_id if related else 0)
        if self.door_id in self.markers:
            self.markers[self.door_id]=(self.markers[self.door_id][0],self.motion.failures())
        self.track_passage(move,now)
        self.dispatched_point=None
        self.probe_view=None
        self.edge_scan=((*self.edge_seed,now,None) if self.edge_seed and
                        name in ('reframe','uncover_edge') and move=='left' else None)
        self.edge_seed=None
        self.back_unchanged=False
        if name!='pillar_clear':self.pillar=None
        if name=='dismiss_card':
            self.notices+=1
            self.last=self.pending=None
            self.until=now+1.5
            return True
        if name=='card_pick':
            self.card=''
            self.build.picked=self.choice
            self.build.confirmed=None
            self.card_clicks+=1
            self.card_action='confirm' if move=='hotel_card' else ''
        elif name=='card_f':
            self.card=''
            if self.build.picked:self.build.confirmed=self.build.picked
            self.build.picked=None
            self.card_action='check_exit' if move=='F' else ''
            self.card_rounds+=1
        elif name=='recast':self.card='recast_retry' if self.card=='recast' else 'recast'
        else:
            self.steps+=1
            self.uncover_anchor=None
            self.walk_at=now if move=='walk' else None
            self.walk_still=False
            if move=='walk' and name in DOORS:
                self.approach_x=self.last[2][0] if self.last[2][1]<168 else None
            if name in DOORS and move in ('left','right','turn_left','turn_right'):
                side=move.removeprefix('turn_')
                if self.corrections and self.corrections[-1][1]==side:
                    self.corrections.clear()
                self.corrections=(self.corrections+[(now,side)])[-4:]
            else:self.corrections.clear()
            if name=='grapple':
                self.focus_kind,self.grapple_side=self.grapple_check[1:3]
                self.grapple_check=None
                self.after=self.door_hint=self.search_view=self.supply_view=None
                self.approach_x=self.lost_at=None
                self.reached_sill=False
                self.stalls=self.stale_turns=self.static_views=self.walks=self.align_steps=0
                self.grapple_settle=now+4.
                self.approaching=False
                self.cross_until=self.recover_at=0.
            elif name=='grapple_shift':
                self.grapple_shifts+=1
                if self.grapple_shifts>=3:self.grapple_side=''
                self.after=None
                self.door_hint=None
                self.stale_turns=2
            elif name=='grapple_turn':
                self.grapple_side=''
            elif name=='realign':
                self.realignments+=1
                self.stale_turns=self.stalls=0
                self.after=self.door_hint=None
                self.cross_until=0.
            elif name in ('uncover','uncover_edge'):
                self.after=None
                self.uncover_steps+=1
                if name=='uncover':self.uncover_anchor=(*self.last[2],now)
                self.lost_at=None
                self.align_steps+=1
            elif name=='search':
                self.searches+=1
            elif name=='back_from_table':
                self.backed_from_table=True
                self.static_views=self.stalls=0
                self.search_view=self.after=self.door_hint=None
                self.cross_until=0.
            elif name=='reframe':
                self.reframes+=1
                # A strafe invalidates the previous scenery. Probe yaw again
                # before deciding the camera is still stuck.
                self.static_views=0
                self.search_view=None
            elif name=='reframe_back':
                # This is still a physical step, not free yaw. Retain the
                # search cap and let a fresh marker or the watchdog take over.
                self.reframe_scan_end=self.searches
                self.static_views=0
                self.search_view=self.after=self.door_hint=None
            elif name=='pillar_clear':
                self.pillar_used=True
                if self.pillar:self.pillar=(*self.pillar[:2],now)
                self.align_steps+=1
                self.after=self.lost_at=self.door_hint=None
            elif name in ('leaf_clear','leaf_walk','leaf_diagonal'):
                self.leaf_steps+=1
                self.after=None
                self.cross_until=0.
                if name=='leaf_clear':
                    self.recover_at=0.
                    self.cross_until=now+1.85
                else:
                    self.recover_at=now+1.15
            elif name.startswith('sidestep_'):
                self.side_attempt=not name.startswith('sidestep_table_')
                self.stalls=0
                self.sidesteps+=1
                self.after=None
                self.cross_until=0.
            elif name=='threshold':
                self.threshold_turns+=1
                self.cross_until=0.
            elif name=='cross':
                self.cross_steps+=1
                self.cross_until=0.
                self.recover_at=now+1.25
            elif name in ('retreat','bypass'):
                self.back_steps+=1
                self.reposition_steps+=1
            else:
                point=self.last[2]
                self.after=point,move
                self.focus_kind=name
                if move in ('left','right'):self.align_steps+=1
                if move=='walk':
                    self.walks+=1
                    self.approaching=True
                    self.near_door=point[1]<135
                    if point[1]<168:self.cross_until=now+1.35
        self.last=self.pending=None
        self.waiting=''
        if name=='card_pick':
            # Click -> short settle, then F.
            self.until=now+CARD_PICK_DELAY
        elif name in ('card_f','recast'):
            # Allow the selection or recast animation to finish.
            self.until=now+CARD_F_DELAY
        elif name=='grapple':
            self.until=now+2.35
        elif name=='reframe':
            self.until=now+.22
        elif name=='reframe_back':
            self.until=now+.65
        elif move.startswith('turn_'):
            self.until=now+(.06 if name=='search' else .10)
        elif name=='uncover' or self.background and move in ('left','right','back'):
            # Wait out the camera follow-through before measuring the next error.
            self.until=now+.46
        else:
            self.until=now+(max(40,min(400,self.click_ms))/1000 if move in ('click','hotel_card') else .10)
        return True
