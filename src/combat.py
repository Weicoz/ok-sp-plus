"""Combat HUD cues, normalized to 720p. No game input is sent here."""
import json
import cv2
import numpy as np
from project_paths import ASSETS
ANCHORS=dict(np.load(ASSETS / 'combat_hud.npz'))
TUTORIAL=np.load(ASSETS / 'tutorial_hud.npz')['title']
with np.load(ASSETS / 'simple_hud.npz',allow_pickle=False) as _data:
    SIMPLE_HUD=_data['mode_hud']
    SIMPLE_TRAINING=_data['lesson']
KEYCODES={'E':69,'Q':81,'One':49,'Two':50,'Three':51,'Four':52,'MB':4}
def hud_scores(img):
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY) if img.ndim==3 else img
    rois=(g[330:477,1110:],g[330:477,1110:],g[568:630,1110:],g[624:695,1040:1185],
          g[642:700,490:600],g[147:247,:82])
    return np.array([cv2.matchTemplate(r,ANCHORS[k],cv2.TM_CCOEFF_NORMED).max()
                     for k,r in zip(('guard','dash','e','q','hp','task'),rois)],dtype='f')

def defense_keys(img):
    """Verify both the action label and its binding on the combat HUD."""
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY) if img.ndim==3 else img
    roi=g[330:477,1110:]
    keys={}
    for name,move,key in (('guard','guard','鼠标右键'),('dash','dodge','Shift')):
        t=ANCHORS[name]
        _,score,_,(x,y)=cv2.minMaxLoc(cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED))
        if score<.58:continue
        h,w=t.shape
        patch=roi[y:y+h,x:x+w]
        if (cv2.matchTemplate(patch[:,:28],t[:,:28],cv2.TM_CCOEFF_NORMED)[0,0]>.58 and
                cv2.matchTemplate(patch[:,30:],t[:,30:],cv2.TM_CCOEFF_NORMED)[0,0]>.65):
            keys[move]=key
    return keys

def combat_frame_limit(move):
    # Allow a little more processing time for defense, never for ordinary attacks.
    return .20 if move in ('guard','dodge') else .16


def defense_strip(raw,layout):
    """On native 16:10 the cue follows the bottom HUD, not the scaled middle band."""
    h,w=raw.shape[:2]
    if len(layout.logical)!=6 or abs(w/h-1.6)>.01:return None
    scale=w/1280
    band=raw[h-round(286*scale):h-round(200*scale),round(598*scale):round(682*scale)]
    return cv2.resize(band,(84,86),interpolation=cv2.INTER_AREA)


def _detail(a,sigma=2.):
    gray=a.astype(np.float32)
    return gray-cv2.GaussianBlur(gray,(0,0),sigma)


# Origins relative to the right-hand legend strip on the 720p HUD.
_BOSS_LEGENDS=tuple((x,y,_detail(t,1.5)) for x,y,t in (
    (29,17,SIMPLE_HUD),(52,72,ANCHORS['guard']),(27,100,ANCHORS['dash'])))


def _timed_boss_hud(gray):
    """Recover faint legends on bright arenas only with timer and a boss bar."""
    from hotel import score
    if score(gray,'clock')<=.64:return False
    for top,bottom,inset in ((48,57,3),(61,66,2)):
        bar=gray[top:bottom+1,470:810].astype(np.float32)
        rim=(bar[0]+bar[-1])*.5
        inside=bar[inset:-inset].mean(axis=0)
        if np.count_nonzero(np.abs(rim-inside)>32)>.48*rim.size:break
    else:return False
    side=_detail(gray[315:450,1180:1280],1.5)
    scores=[]
    for x,y,t in _BOSS_LEGENDS:
        h,w=t.shape
        scores.append(cv2.matchTemplate(side[y-3:y+h+3,x-7:x+w+4],t,cv2.TM_CCOEFF_NORMED))
    # Require the labels to agree on the same offset, even during skill effects.
    simple,guard,dash=scores
    pos=cv2.minMaxLoc(simple+dash+.6*guard)[3]
    x,y=pos
    return bool(max(simple[y,x],guard[y,x])>.26 and dash[y,x]>.39)


def _edges_match(patch,template):
    return cv2.matchTemplate(_detail(patch),_detail(template),cv2.TM_CCOEFF_NORMED).max()


def defense_prompt(img,*,strip_override=None,stats=None):
    """The transient key and caption are stacked below the player at 720p.
    The legend on the right is always present and cannot trigger an action.
    """
    # Tolerate small offsets in the short-lived pair during aerial attacks.
    # Keep both elements tied together, well clear of the permanent legend.
    left,top=598,434
    center=img[top:520,left:682] if strip_override is None else strip_override
    g=cv2.cvtColor(center,cv2.COLOR_BGR2GRAY) if center.ndim==3 else center
    matches=[]
    for move in ('guard','dodge'):
        # Match the growing keycap and its caption at the same animation scale.
        for icon,text in zip(ANCHORS['key_'+move],ANCHORS['text_'+move]):
            h,w=icon.shape
            # Search only the player-centred strip. A brighter effect outside
            # this strip must not win the match and mask a valid key.
            start=640-left-w//2-20
            strip=g[:66,start:start+w+40]
            _,score,_,(x,y)=cv2.minMaxLoc(cv2.matchTemplate(strip,icon,cv2.TM_CCOEFF_NORMED))
            x+=start
            patch=g[y:y+h,x:x+w]
            if score<.56 or patch.std()<16:continue
            cx=x+w//2
            label=g[y+19:y+38,cx-14:cx+14]
            caption=cv2.matchTemplate(label,text,cv2.TM_CCOEFF_NORMED).max()
            # Keep the original pair, or let a strong cue support a faded one.
            direct=((score>=.72 and caption>=.53) or (score>=.66 and caption>=.60)
                    or (score>=.80 and caption>=.48))
            # A bright gradient may wash out both cues. Require strong local
            # detail in *both* patches instead of lowering the global thresholds.
            enhanced=(not direct and caption>=.43 and _edges_match(patch,icon)>=.78
                      and _edges_match(label,text)>=.70)
            if stats is not None and (direct or enhanced or (not matches and score>stats.get('icon',0))):
                stats.update(candidate=move,icon=round(score,3),caption=round(float(caption),3),
                             enhanced=bool(enhanced),bottom=strip_override is not None)
            if direct or enhanced:
                # At the smallest scale, 化解 can partially match 闪避.
                other='text_dodge' if move=='guard' else 'text_guard'
                if any(cv2.matchTemplate(label,t,cv2.TM_CCOEFF_NORMED).max()>=max(.60,caption)
                       for t in ANCHORS[other]):
                    continue
                matches.append((move,(left+cx,top+y+h//2)))
                break
    return matches[0] if len(matches)==1 else ('',())


def active(img,*,allow_hotel=False,confirmed_prompt=False):
    gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY) if img.ndim==3 else img
    guard,dash,e,q,hp,task=hud_scores(gray)
    # Slow-motion effects can wash out both right-hand labels. Only the
    # paired transient key + caption permits weaker legend and skill scores.
    if confirmed_prompt and hp>.80 and max(guard,dash)>.40 and max(e,q)>.40:
        return True
    # The simplified HUD dims skills while the preset combo is playing.
    if hp>.70 and max(guard,dash)>.49:
        label=cv2.matchTemplate(gray[310:388,1110:1260],SIMPLE_HUD,cv2.TM_CCOEFF_NORMED).max()
        if label>.70 and (min(guard,dash)>.46 or
                cv2.matchTemplate(gray[140:215,:235],SIMPLE_TRAINING,cv2.TM_CCOEFF_NORMED).max()>.68):
            return True
    if allow_hotel and hp>.80 and min(guard,dash)>.40 and max(guard,dash)>.46:
        # Dimmed key legends after a focus change are weak evidence by
        # themselves. Require the hotel timer, exit icon and enemy objective.
        from hotel import timed_battle
        if timed_battle(gray):return True
    if hp>.62 and _timed_boss_hud(gray):return True
    if not ((guard>.60 and dash>.55) or (guard>.46 and dash>.72 and task>.64)):
        return False
    if sum([e>.58,q>.56,hp>.70,task>.62])>=2:return True
    # The dodge lesson hides both skills. Its title and health bar remain visible.
    return bool(hp>.65 and cv2.matchTemplate(gray[130:250,:280],TUTORIAL,cv2.TM_CCOEFF_NORMED).max()>.67)



def simple_hud_state(img):
    # Check the simplified attack label above the two permanent legends.
    # A missing label alone is not proof, especially during skill animations.
    if (not isinstance(img,np.ndarray) or img.dtype!=np.uint8
            or img.shape not in ((720,1280),(720,1280,3))):return None
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY) if img.ndim==3 else img
    strip=g[310:383,1110:1280]
    label=cv2.matchTemplate(strip,SIMPLE_HUD,cv2.TM_CCOEFF_NORMED).max()
    if label>.68:return True
    detail=cv2.matchTemplate(_detail(strip,1.5),_BOSS_LEGENDS[0][2],cv2.TM_CCOEFF_NORMED).max()
    if detail>.40:return True
    if label>.44 or detail>.29:return None
    guard,dash,e,q,hp,_=hud_scores(g)
    if min(guard,dash)>.67 and hp>.78 and max(e,q)>.60 and min(e,q)>.42:
        return False
    return None


class SimpleModeWatch:
    """Passive check only. Three clear samples, one notice until a confirmed recovery."""
    def __init__(self):
        self.next_at=0.
        self.last=None
        self.hits=0
        self.warned=False

    def observe(self,img,now):
        if now<self.next_at:return False
        if now-self.next_at>1.:self.hits=0
        self.next_at=now+.35
        state=simple_hud_state(img)
        self.hits=self.hits+1 if state is self.last else 1
        self.last=state
        if state is None or self.hits<3:return False
        notify=not state and not self.warned
        self.warned=not state
        return notify


def star(img):
    """Detect a light cross and measure its core and warm halo in the 720p HUD."""
    roi=img[36:612,128:1152]
    b,g,r=cv2.split(roi)
    bright=((r>235)&(g>217)&(b>95)).astype(np.float32)
    # Require intersecting rays, not just warm pixels.
    line_x=cv2.boxFilter(bright,-1,(309,1),borderType=cv2.BORDER_CONSTANT)
    line_y=cv2.boxFilter(bright,-1,(1,277),borderType=cv2.BORDER_CONSTANT)
    score=cv2.dilate(line_x,np.ones((7,1),np.uint8))*cv2.dilate(line_y,np.ones((1,7),np.uint8))
    _,strength,_,(x,y)=cv2.minMaxLoc(score)
    if strength<.023:return np.zeros(8,dtype='f'),()
    xx,yy=np.ogrid[-128:129,-128:129]
    radius=xx*xx+yy*yy
    mask=radius<128**2
    crop=roi[max(0,y-128):y+129,max(0,x-128):x+129]
    m=mask[max(0,128-y):max(0,128-y)+crop.shape[0],max(0,128-x):max(0,128-x)+crop.shape[1]]
    bh,gh,rh=[c.astype('i') for c in cv2.split(crop)]
    warm=(rh>224)&(gh>178)&(rh-bh>36)&(rh-gh<54)
    white=(bh>218)&(gh>245)&(rh>245)
    orange=(rh>220)&(rh-gh>62)
    gold=(rh>235)&(gh>211)&(rh-bh>32)&(rh-gh<42)
    def frac(a):return np.count_nonzero(a&m)/m.sum()
    rows=line_x[max(0,y-4):y+5,x].max()
    cols=line_y[y,max(0,x-4):x+5].max()
    features=np.array([strength,rows,cols,frac(warm),frac(white),frac(orange),frac(gold),frac(gold)/(frac(orange)+.03)],'f')
    return features,(x+128,y+36)


def red_features(img):
    # Bright red-pink halo around the white cross. Ignore warm orange sparks.
    roi=img[36:612,128:1152]
    b,g,r=cv2.split(roi)
    mask=cv2.inRange(roi,(56,0,211),(226,185,255))
    mask &= (cv2.subtract(r,g)>64).astype('uint8')
    if cv2.countNonZero(mask)<500:return np.zeros(8,'f'),()
    horiz=cv2.boxFilter(mask,cv2.CV_32F,(321,1),borderType=cv2.BORDER_CONSTANT)
    vert=cv2.boxFilter(mask,cv2.CV_32F,(1,291),borderType=cv2.BORDER_CONSTANT)
    score=cv2.dilate(horiz,np.ones((15,1),np.uint8))*cv2.dilate(vert,np.ones((1,15),np.uint8))
    _,s,_,(x,y)=cv2.minMaxLoc(score)
    if s<.02:return np.zeros(8,'f'),()
    l=mask[max(0,y-16):y+17,max(0,x-170):max(0,x-35)]
    rt=mask[max(0,y-16):y+17,x+35:x+171]
    top=mask[max(0,y-155):max(0,y-35),max(0,x-16):x+17]
    bot=mask[y+35:y+156,max(0,x-16):x+17]
    arms=[(a.max(axis=k)>0).sum()/n if a.size else 0 for a,k,n in [(l,0,135),(rt,0,136),(top,1,120),(bot,1,121)]]
    core=roi[max(0,y-54):y+55,max(0,x-54):x+55]
    glint=cv2.inRange(core,(155,144,241),(255,255,255))
    fs=[s,max(horiz[max(0,y-7):y+8,x]),max(vert[y,max(0,x-7):x+8]),min(arms),np.mean(arms),cv2.countNonZero(glint)/10000,sorted(arms)[1],max(arms)]
    return np.array(fs,'f'),(x+128,y+36)

def red_rays(img,xy):
    """Look for two pink rays near the detected intersection, not orange fire."""
    x,y=xy
    top=max(0,y-136)
    roi=img[top:y+137,x-120:x+121]
    b,g,r=cv2.split(roi)
    pink=(r>220)&(b>85)&(cv2.subtract(b,g)>10)
    # The cross can be a single pixel wide late in the animation.
    vertical=pink[:,100:141].mean(axis=0).max()
    horizontal=pink[y-top-20:y-top+21].mean(axis=1).max()
    return vertical>.29 and horizontal>.32


def predict(f,model):
    x=np.array(f,dtype=float)
    x[7]=min(x[7],10.)
    w=np.array(model['weights'])
    z=(x-model['mean'])/model['std']
    return float(1/(1+np.exp(-np.clip(z@w[:-1]+w[-1],-35,35))))

class _BackgroundRetries:
    """Two late chances for one continuously visible, already sent key prompt."""
    LIMIT=2
    INTERVAL=.9

    def __init__(self,stamp):
        self.due=stamp+self.INTERVAL
        self.expires=stamp+3.
        self.count=0
        self.previous=None

    def check(self,img,now):
        # Compare the action above the key, excluding the animated prompt.
        # A small moving character during slow motion is sufficient.
        sample=img[196:418:8,448:832:8]
        previous=self.previous
        self.previous=sample.copy()
        if now<self.due or previous is None:return 0
        if np.mean(cv2.absdiff(previous,sample)>12)<.01:return 0
        self.count+=1
        self.due=now+self.INTERVAL
        return self.count


class Guard:
    def __init__(self):
        self.model=json.loads((ASSETS / 'combat_model.json').read_text())
        self.red_model=json.loads((ASSETS / 'red_model.json').read_text())
        self.reset()

    def reset(self):
        self.ready=0
        self.previous=None
        self.pending=None
        self.latched=''
        self.last_seen=0
        self.prompt=''
        self.prompt_seen=0
        self.prompt_gaps=0
        self.handoff_until=0
        self.repeat_until=0
        self.motion_sample=None
        self.bg_retries=None
        self.details={}
        self.last_trace=('',0.)
        self.audio_hint=None

    def trace(self,journal,stamp,now,bg,capture_ms):
        """Record recognition separately from dispatch, without saving images."""
        reason=self.details.get('decision','pair_rejected')
        if reason not in ('first','repeat'):
            if reason==self.last_trace[0] and stamp-self.last_trace[1]<1:return
            if reason=='pair_rejected' and self.details.get('caption',0)<.35:return
        self.last_trace=(reason,stamp)
        return journal.add('defense',**dict(self.details,decision=reason),background=bool(bg),
                           capture_ms=capture_ms,processing_ms=round((now-stamp)*1000))

    def switch_focus(self):
        """Discard timed actions across Alt+Tab, retaining only a recent QTE latch."""
        prompt,seen=self.prompt,self.prompt_seen
        self.reset()
        if prompt:
            self.prompt,self.prompt_seen=prompt,seen
            self.handoff_until=seen+.75

    def unsent_prompt(self,move):
        """A stale frame was dropped before dispatch. Require a fresh QTE."""
        self.bg_retries=None
        if move and self.prompt==move and self.details.get('decision')!='repeat':
            self.prompt=''

    def prompt_result(self,move,background,sent):
        # Only a confirmed initial delivery arms the late retries. A repeat
        # must never start a new budget, including after a refused dispatch.
        if not background or not sent:
            self.bg_retries=None
            if background:self.repeat_until=0
        elif self.details.get('decision')=='first' and move==self.prompt:
            self.bg_retries=_BackgroundRetries(self.prompt_seen)

    def retry_label(self):
        n=self.details.get('persistent_retry')
        if n:return f' · 提示持续，后台补按 {n}/{_BackgroundRetries.LIMIT}'
        return ' · 补按' if self.details.get('decision')=='repeat' else ''

    def is_red(self,f):
        return bool(f[3]>.21 and f[4]>.52 and predict(f,self.red_model)>=.53)

    def is_gold(self,f):
        # Purple counterattacks can have an almost identical white core. Require a
        # real gold halo and a tall ray to exclude them and the player's reticle.
        return bool(f[1]>.54 and f[2]>.55 and f[3]>.025 and f[6]>.009 and predict(f,self.model)>=.60)

    def cue(self,img):
        f,xy=red_features(img)
        if xy and f[3]>.21 and f[4]>.52 and red_rays(img,xy):
            if self.is_red(f):
                return 'dodge',xy
            if getattr(self,'audio_hint',None)=='dodge' and predict(f,self.red_model)>=.49:
                self.details['audio']='dodge'
                return 'dodge',xy
        f,xy=star(img)
        if xy and self.is_gold(f):
            return 'guard',xy
        if (xy and getattr(self,'audio_hint',None)=='guard' and f[1]>.54 and f[2]>.55
                and f[3]>.025 and f[6]>.009 and predict(f,self.model)>=.56):
            self.details['audio']='guard'
            return 'guard',xy
        # In a high-angle boss attack the 277px cross extends outside the
        # search strip. Normalize only a strong, clipped upper ray in trials.
        if (getattr(self,'upper_ray',False) and xy and 42<=xy[1]<130 and
                f[1]>.73 and f[2]>.38 and f[3]>.035 and f[6]>.02 and f[5]<.03):
            f[2]=min(1.,f[2]*277/(139+xy[1]-36))
            f[0]=f[1]*f[2]
            if self.is_gold(f):return 'guard',xy
        return '',()

    def _repeat(self,img,now,move,first):
        """At most one follow-up on a continuous, changing combat scene."""
        if first:
            self.repeat_after=now+(.16 if move=='guard' else .24)
            self.repeat_until=self.repeat_after+.20
        elif (not self.repeat_until or now>self.repeat_until or self.prompt_gaps
              or now-self.prompt_seen>.18):
            self.repeat_until=0
            return False
        # Sample the action above the cue. Changes to the key animation alone
        # cannot prove that the fight advanced. Never retransmit a frozen frame.
        sample=img[196:418:8,448:832:8]
        previous=self.motion_sample
        self.motion_sample=sample.copy()
        if first or now<self.repeat_after or previous is None:return False
        if np.mean(cv2.absdiff(previous,sample))<2.:return False
        self.repeat_until=0
        return True

    def observe(self,img,now,delay_ms=200,*,prompts_only=False,allow_hotel=False,strip_override=None,background=False):
        """Return status, point and a one-shot action. Never sleep on a pending dodge."""
        self.details={}
        move,xy=defense_prompt(img,strip_override=strip_override,stats=self.details)
        if not active(img,allow_hotel=allow_hotel,confirmed_prompt=bool(move)):
            self.repeat_until=0
            self.bg_retries=None
            if move:self.details['decision']='hud_missing'
            self.prompt_gaps=0
            # Keep tracking an already handled key+caption even if a flare
            # hides the side HUD. Never arm or fire a new action here.
            if move and move==self.prompt and (now-self.prompt_seen<=.30 or now<=self.handoff_until):
                self.prompt_seen=now
            elif background and not move and now-self.prompt_seen>.50 and now>self.handoff_until:
                self.prompt=''
            self.pending=None
            self.previous=None
            self.latched=''
            return None
        if move:
            # Two clear combat frames between prompts can separate rapid hits.
            # A single missing frame needs a longer gap.
            gap=now-self.prompt_seen
            # Slow background capture alone is not evidence of a new prompt.
            # Require an observed absence before reopening the retry budget.
            rearmed=((gap>.50 and not background) or (self.prompt_gaps>=2 and gap>=.12)
                     or (self.prompt_gaps>=1 and gap>=.20))
            fire=move!=self.prompt or (rearmed and now>self.handoff_until)
            repeat=(prompts_only or getattr(self,'repeat_prompts',False)) and self._repeat(img,now,move,fire)
            if self.bg_retries:
                if (not background or fire or self.prompt_gaps or not 0<gap<=.45
                        or now>self.bg_retries.expires):
                    self.bg_retries=None
                else:
                    number=self.bg_retries.check(img,now)
                    if number:
                        self.details['persistent_retry']=number
                        repeat=True
                        if number>=self.bg_retries.LIMIT:self.bg_retries=None
            self.details['decision']='first' if fire else 'repeat' if repeat else 'latched'
            self.prompt_gaps=0
            self.handoff_until=0
            self.prompt=move
            self.prompt_seen=now
            self.pending=None
            self.ready=now+.45
            title='按键提示 · 右键化解' if move=='guard' else '按键提示 · Shift 闪避'
            return title,tuple(i*2 for i in xy),move if fire or repeat else ''
        self.repeat_until=0
        self.bg_retries=None
        if self.prompt:
            self.prompt_gaps=min(2,self.prompt_gaps+1)
        if prompts_only:
            self.pending=None
            return '战斗中',(),''
        # Standalone assists can still run in classic mode without a QTE.
        if self.previous is not None and now-self.previous>.24:
            self.pending=None
        self.previous=now
        if self.pending:
            due,point=self.pending
            if now<due:return '红光 · 等待闪避',point,''
            self.pending=None
            if now-due<=.14 and 'dodge' in defense_keys(img):
                return '红光 · 闪避',point,'dodge'
            return '战斗中',(),''
        kind,xy=self.cue(img)
        if not kind:
            if now-self.last_seen>.18:self.latched=''
            return '战斗中',(),''
        point=tuple(i*2 for i in xy)
        fire=kind!=self.latched and now>=self.ready
        self.latched=kind
        self.last_seen=now
        if fire and kind not in defense_keys(img):
            self.latched=''
            return '战斗中',(),''
        if fire:
            self.ready=now+.88
            if kind=='dodge' and delay_ms>0:
                self.pending=(now+min(delay_ms,600)/1000,point)
                return '红光 · 等待闪避',point,''
        title='红光 · 闪避' if kind=='dodge' else '黄光 · 化解'
        return title,point,kind if fire else ''
