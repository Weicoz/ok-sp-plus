"""Four-slot rotations shared by the opt-in normal combat mode and weekly trial."""
from functools import lru_cache
import cv2
import numpy as np

from project_paths import ASSETS
from silver_match import portrait_hint

# Active portrait expands and gains a light rim. The inactive portraits
# retain their number badges. Slot order is top, left, bottom, right.
CENTERS=((130,534),(78,606),(149,659),(196,589))
_BADGES=((-7,18),(-7,18),(-9,15),(-7,17))
_Y,_X=np.nonzero(abs(np.hypot(*np.ogrid[-27:28,-27:28])-25)<1.8)
_Y-=27
_X-=27


def active_slot(frame):
    if not isinstance(frame,np.ndarray) or frame.shape!=(720,1280,3) or frame.dtype!=np.uint8:
        return None
    # The expanded portrait drifts slightly toward the hub. Dark scenes
    # can dim its white border while the other three rims stay dark.
    rims=[tuple(frame[y+dy+_Y,x+dx+_X].min(axis=1) for dx,dy in ((0,0),offset))
          for (x,y),offset in zip(CENTERS,((0,1),(1,1),(2,-2),(-1,0)))]
    scores=[max((rim>130).mean() for rim in pair) for pair in rims]
    first,second=sorted(scores,reverse=True)[:2]
    if first>=.42 and first-second>=.20:
        return scores.index(first)+1
    # Pale stone can fill the outer band of the smaller portraits. Require
    # the same clear winner at a brighter threshold and independent badge
    # evidence. A missing or covered badge alone never establishes the slot.
    if first<.75 or second<.50 or first-second<.03:return None
    winner=scores.index(first)
    white=[max((rim>175).mean() for rim in pair) for pair in rims]
    if white[winner]<.55 or white[winner]-max(v for i,v in enumerate(white) if i!=winner)<.30:
        return None
    for i,((x,y),(dx,dy)) in enumerate(zip(CENTERS,_BADGES)):
        badge=frame[y+dy-5:y+dy+6,x+dx-5:x+dx+6].min(axis=2)
        dark=(badge<=60).mean()
        if i==winner:
            if dark>.35:return None
        elif dark<.55 or (badge>85).mean()<.06:
            return None
    team=read_team(frame)
    if team and len(team)==len(set(team))==4:
        return winner+1


class Rotation:
    """An observed change of slot commits a switch, never the key press."""
    def __init__(self):
        self.slot=self.candidate=self.target=None
        self.count=self.switches=self.retries=0
        self.entered=self.retry_at=self.resume=0.
        self.tried=set()
        self.fallback=False
        self.defended_at=-100.
        self.grace=.6
        self.skills={}
        self.fast_support=False
        self.reason=''

    def defend(self,now):
        # Only a defense can extend a missed skill opportunity. Never move
        # the real expiry of a buff, nor replay taps that already elapsed.
        self.defended_at=now
        self.interrupt(now)

    def recovery(self,start,end):
        age=self.defended_at-self.entered
        return self.grace if age>=0 and start-.35<=age<=end+self.grace else 0.

    def configure(self,roster,plan):
        self.grace=plan['grace_ms']/1000
        self.fast_support=plan['fast_support']
        self.skills={i:plan['roles'][rid] for i,rid in enumerate(roster,1)}
        return self

    def interrupt(self,now):
        self.candidate=None
        self.count=0
        self.resume=now+.35

    def observe(self,now,slot,e_visible,q_visible):
        self.reason=''
        if self.fallback:return
        if not slot or slot!=self.candidate:
            self.candidate=slot
            self.count=1 if slot else 0
            return
        self.count+=1
        if now<self.resume:
            self.reason='中断后复核主控'
            return
        if self.target:
            if slot==self.target:
                self.switches+=1
                self.target=None
            elif slot==self.slot:
                if now<self.retry_at:return
                if self.retries>=2:
                    self.fallback=True
                    return
                self.retries+=1
                self.retry_at=now+1.7
                return str(self.target)
            else:
                # Unplanned handoff: rebase without counting a successful switch.
                self.target=None
        if slot!=self.slot:
            self.slot=slot
            self.entered=now
            self.tried.clear()
            return
        policy=self.skills.get(slot,'EQ')
        key=self.decide(now,slot,e_visible and 'E' in policy,q_visible and 'Q' in policy)
        if key and key.isdigit():
            self.target=int(key)
            self.retries=0
            self.retry_at=now+1.7
        return key

    def decide(self,now,slot,e_visible,q_visible):
        age=now-self.entered
        if age>=3.4:return str(slot%4+1)
        # E/Q labels authorize a single probe per visit, not a claim that
        # the corresponding action succeeded or a cooldown has expired.
        for key,visible,start,end in (('E',e_visible,.6,1.5),('Q',q_visible,1.9,2.8)):
            if visible and start<=age<end and key not in self.tried:
                self.tried.add(key)
                return key


class ObservedRotation(Rotation):
    """Track spent skills across steps, including time spent on basic attacks."""
    def __init__(self):
        super().__init__()
        self.lit = None
        self.spent = set()
        self.dim = set()

    def interrupt(self, now):
        super().interrupt(now)
        self.lit = None
        self.dim.clear()

    def observe(self, now, slot, e_visible, q_visible):
        if not slot or slot != self.candidate or self.target or now < self.resume:
            self.lit = None
            self.dim.clear()
        elif self.slot == slot:
            dark = {(slot, k) for k, bright in (('E', e_visible), ('Q', q_visible))
                    if not bright and k in self.skills.get(slot, 'EQ')}
            self.spent -= self.dim & dark
            self.dim = dark & self.spent
        previous = self.slot
        result = super().observe(now, slot, e_visible, q_visible)
        if self.slot != previous:
            # E may cool down off field. A still-lit Q can end the ultimate
            # early, so it always requires evidence from its own HUD.
            self.spent.discard((previous, 'E'))
        return result


# Exact roster and skill references for this experiment only.
TEAM=('1501','1509','1502','1505')
DETECTIVE=('1001','1509','1011','1505')
LONGWIND=('1001','1509','1013','1014')
CINDERELLA=('1501','1011','1505','1502')


def read_team(frame):
    if not isinstance(frame,np.ndarray) or frame.shape!=(720,1280,3) or frame.dtype!=np.uint8:
        return None
    result=[]
    for x,y in CENTERS:
        for radius in (21,17,15):
            crop=frame[y-radius:y+radius+1,x-radius:x+radius]
            hint=portrait_hint(cv2.resize(crop,(42,43),interpolation=cv2.INTER_CUBIC),runtime=True)
            if hint:
                result.append(hint[0])
                break
        else:return None
    return tuple(result)


@lru_cache(maxsize=1)
def _icon_bank():
    # The roster branch can field any catalogued role, so keep the whole bank.
    with np.load(ASSETS/'silver_skill_icons.npz',allow_pickle=False) as archive:
        return {k:cv2.resize(archive[k],(38,38),interpolation=cv2.INTER_AREA)
                for k in archive.files}


@lru_cache(maxsize=None)
def _icon(key):
    return _icon_bank().get(key)


def _icons():
    """Keyed skill icons. Callers index by role id plus the icon slot digit."""
    return _icon_bank()


# The HUD is translucent. A red floor or a burst can saturate the entire
# region even when the character's skill glyph is plainly dark. Only a
# distinct annulus can supplement an inconclusive glyph in roster mode.
RING_BAND=(16,29)
RING_SAT=110
RING_SHARE=.72


def _ring_ready(frame,x,y):
    patch=frame[y-37:y+38,x-37:x+38]
    if patch.shape!=(75,75,3):return False
    hsv=cv2.cvtColor(patch,cv2.COLOR_BGR2HSV)
    lit=(hsv[...,1]>=RING_SAT)&(hsv[...,2]>=60)
    share=lit[_BAND].mean()
    return bool(share>=RING_SHARE and share-lit[_OUTER].mean()>=.30
                and share-lit[_CENTRE].mean()>=.12
                and all(lit[q].mean()>=.48 for q in _QUARTERS))


_DIST=np.hypot(*np.ogrid[-37:38,-37:38])
_BAND=(_DIST>=RING_BAND[0])&(_DIST<RING_BAND[1])
_OUTER=(_DIST>=31)&(_DIST<=36)
_CENTRE=_DIST<=13
_Y_RING,_X_RING=np.ogrid[-37:38,-37:38]
_QUARTERS=tuple(_BAND&(i*_Y_RING>0)&(j*_X_RING>0) for i in (-1,1) for j in (-1,1))


def lit_skill(frame,rid,key,*,use_ring=False):
    """Keep existing team rotations on the calibrated glyph reader."""
    if key not in ('E','Q') or not isinstance(frame,np.ndarray) or frame.shape!=(720,1280,3):
        return False
    x,y,k=(1202,589,'2') if key=='E' else (1130,651,'3')
    template=_icon(rid+k)
    if template is None:
        return False
    patch=cv2.cvtColor(frame[y-22:y+22,x-22:x+22],cv2.COLOR_BGR2GRAY)
    _,score,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(patch,template,cv2.TM_CCOEFF_NORMED))
    if score<.56:
        return bool(use_ring and _ring_ready(frame,x,y))
    glyph=patch[v:v+38,u:u+38]
    return bool(np.mean(glyph[template>180]>180)>.52)


class TeamRotation(Rotation):
    """Support first, then a protected damage window. Times are trial bounds."""
    NEXT={3:4,4:2,2:1,1:3}
    # First opportunity, last opportunity. Never wait forever for a dark icon.
    WINDOWS={3:(('Q',.35,1.25),('E',1.45,3.4)),
             4:(('Q',.35,1.25),('E',1.45,3.3)),
             2:(('E',.65,2.0),('Q',2.5,4.3)),
             1:(('Q',.45,2.7),('E',2.9,10.8))}
    STAY={3:4.,4:4.4,2:5.,1:6.}

    def __init__(self):
        super().__init__()
        self.opening=True
        self.burst_end=0.
        self.last_cast=-10.
        self.lit=None

    def observe(self,now,slot,e_visible,q_visible):
        if not slot or slot!=self.candidate:
            self.lit=None
        return super().observe(now,slot,e_visible,q_visible)

    def interrupt(self,now):
        super().interrupt(now)
        self.lit=None

    def sent(self,now,key):
        if key not in ('E','Q'):return
        self.last_cast=now
        self.tried.add(key)
        if self.slot==1 and key=='Q':
            # A second Q ends the ultimate early, even after a manual handoff.
            self.burst_end=now+12.5

    def decide(self,now,slot,e_visible,q_visible):
        age=now-self.entered
        if self.opening:
            if slot!=3:return '3'
            self.opening=False
        if now-self.last_cast<.85:return
        protected=slot==1 and now<self.burst_end
        if age>=self.STAY[slot] and not protected:return str(self.NEXT[slot])
        previous,self.lit=self.lit,None
        for key,start,end in self.WINDOWS[slot]:
            if key in self.tried or not start<=age<=end:continue
            if key=='Q' and protected:continue
            if (e_visible if key=='E' else q_visible):
                self.lit=(slot,key)
                if self.lit==previous:return key
                break


def exhausted_slot(reader,frame,slot):
    if slot not in (1,2,3,4):return False
    x,y=CENTERS[slot-1]
    portrait=frame[y-11:y+11,x-11:x+11]
    if cv2.cvtColor(portrait,cv2.COLOR_BGR2HSV)[:,:,1].mean()>23:return False
    return any(s=='角色已经力竭，无法继续战斗' and abs(cx-640)<20 and abs(cy-105)<10
               for s,cx,cy in reader.words(frame,470,80,815,130,.62,2))


def burst_taps(elapsed, taps):
    # Skip attacks missed during defense instead of replaying a whole group.
    if .7 <= elapsed < 3.85:
        return taps, 4
    if 6.2 <= elapsed < 9.7:
        return max(taps, 4), 8
    return taps, 0


class CinderellaRotation(TeamRotation):
    """Map tutorial roles to the actual four portrait slots."""
    # Role, minimum visit length, skill opportunities relative to confirmed entry.
    # The first sweep is never replayed on later loops.
    START=(1,1.65,(('E',.20,1.0),))
    PREP=((4,3.1,(('Q',.18,1.2),('E',1.35,2.65))),
          (2,3.1,(('Q',.18,1.25),)),
          (4,2.35,()),
          (3,3.65,(('Q',.18,1.15),('E',1.8,3.15))),
          (2,1.45,()),
          (1,7.2,(('Q',.85,3.0),('E',5.6,9.3))))
    RETURN=(3,2.1,())

    def __init__(self,roster):
        super().__init__()
        if sorted(roster)!=sorted(CINDERELLA):raise ValueError('灰姑娘队角色不匹配')
        self.slots={i:roster.index(rid)+1 for i,rid in enumerate(CINDERELLA,1)}
        self.steps=(self.START,)+self.PREP+(self.RETURN,)
        self.step=0
        self.rounds=0
        self.taps=0
        self.next_tap=0.
        self.burst_start=0.
        self.arrival=None
        self.cast_slot=None
        self.cutscene=False
        self.blackout=None
        self.paused=0.
        self.exhausted=set()

    def skip_exhausted(self,now):
        if not self.target:return
        self.exhausted.add(self.target)
        self.target=None
        self.retries=0
        self.interrupt(now)
        self.advance(now)

    def advance(self,now):
        for _ in self.steps:
            self.step+=1
            if self.step==len(self.steps):
                self.step=1
                self.rounds+=1
            target=self.slots[self.steps[self.step][0]]
            if target in self.exhausted:continue
            if target!=self.slot:return str(target)
            # Two adjacent visits may collapse onto the same surviving role.
            self.entered=now
            self.tried.clear()
            return
        self.fallback=True

    def hud_lost(self,now):
        # A focus switch, dodge or a dim icon alone is not an ultimate movie.
        if self.cast_slot and self.blackout is None and 0<=now-self.last_cast<=1.2:
            self.cutscene=True
            self.blackout=now

    def observe(self,now,slot,e_visible,q_visible):
        if slot:self.hud_returned(now)
        return super().observe(now,slot,e_visible,q_visible)

    def hud_returned(self,now):
        if self.blackout is None:return
        # Close on the first live HUD frame, even when defense wins this tick.
        # The visit already budgets 400 ms for casting the ultimate.
        delay=min(4.,max(0.,now-max(self.blackout,self.last_cast+.4)))
        if self.cast_slot==self.slot:self.paused+=delay
        if self.cast_slot==self.slots[1]:
            self.burst_start+=delay
            self.burst_end+=delay
        self.blackout=None
        self.cutscene=False
        self.cast_slot=None

    def sent(self,now,key):
        if key=='tap':
            self.taps+=1
            self.next_tap=now+.28
            return
        if key not in ('E','Q'):return
        self.last_cast=now
        self.tried.add(key)
        self.blackout=None
        self.cast_slot=self.slot if key=='Q' else None
        self.cutscene=False
        if self.slot==self.slots[1] and key=='Q':
            self.burst_start=now
            self.burst_end=now+12.5

    def decide(self,now,slot,e_visible,q_visible):
        role,stay,windows=self.steps[self.step]
        target=self.slots[role]
        if slot!=target:return str(target)
        if self.arrival!=self.entered:
            self.arrival=self.entered
            self.taps=0
            self.next_tap=0.
            self.paused=0.
        if self.cast_slot and (now-self.last_cast>1.2 or slot!=self.cast_slot):
            self.cast_slot=None
        age=now-self.entered-self.paused
        if now-self.last_cast<.65:return 'idle'
        protected=role==1 and now<self.burst_end
        policy=self.skills.get(slot,'EQ')
        slots=[(key,start,end,self.recovery(start+self.paused,end+self.paused))
               for key,start,end in windows if key in policy and key not in self.tried]
        if (self.fast_support and role!=1 and windows and not slots and age>=1.25
                and not self.cast_slot):
            self.reason='辅助技能已处理，提前换人'
            return self.advance(now)
        deadline=max([stay]+[end+extra for _,_,end,extra in slots if extra])
        if age>=deadline and not protected:
            self.reason='本段结束，切换下一位'
            return self.advance(now)
        previous,self.lit=self.lit,None
        for key,start,end,extra in slots:
            if not start<=age<=end+extra:continue
            if protected and key=='Q':continue
            if (e_visible if key=='E' else q_visible):
                self.lit=(slot,key)
                self.reason='防御后补放' if age>end else '技能亮起'
                return key if previous==self.lit else 'idle'
            self.reason=key+' 未亮，继续普攻'
        # Taps are timed probes, not proof of hits. Between groups yield to
        # the held attack driver. Defense can preempt either on every frame.
        target_taps=0
        if protected:
            self.taps,target_taps=burst_taps(now-self.burst_start,self.taps)
        elif self.step==3 and age>=.95:target_taps=2
        elif self.step==len(self.steps)-1:target_taps=4
        if self.taps<target_taps:
            return 'tap' if now>=self.next_tap else 'idle'


def detective_resources(frame):
    """Read the six bullet marks, gravity bar and HOLD hint in a 720p frame."""
    bullets=frame[639:650,533:605].min(axis=2)>185
    marks=bullets.reshape(11,6,12).sum(axis=(0,2))>13
    # Bright effects can create spurious bullets or cover the gauge.
    if np.any(marks[1:] & ~marks[:-1]) or bullets.mean()>.61:return None
    gauge=frame[654:659,533:747].min(axis=2).mean(axis=0)>121
    fill=int(gauge.sum())
    if np.count_nonzero(~gauge[:fill])>8:return None
    label=frame[640:648,790:810].min(axis=2)
    charged=(fill>=209 and 12<=(label>=126).sum()<=65 and (label<80).sum()>=20)
    return int(marks.sum()),round(fill*100/len(gauge)),bool(charged)


class DetectiveRotation(TeamRotation):
    """Use observed ammo and charge. Never spend F or dodge for animation cancels."""
    def __init__(self,roster=DETECTIVE):
        super().__init__()
        # On the observed weekly team only the two core roles were used.
        # The tutorial's supports are distinct and need separate visits.
        self.exhausted=set()
        self.sequence=(2,4,3,2,3,4,2,1,2,1) if roster==LONGWIND else (1,2)
        self.loop=(4,)+self.sequence if roster==LONGWIND else self.sequence
        self.step=0
        self.origin=None
        self.resources=None
        self.pending_shot=None
        self.next_input=0.
        self.hold_until=0.
        self.finish_until=0.
        self.shots=0
        self.failures=0
        self.discharges=0
        self.rounds=0

    def defend(self,now):
        # A defensive reaction can interrupt the animation, not erase a
        # previously sent shot. Re-read ammo/energy before another E.
        self.defended_at=now
        # The key has been released by the driver. Allow a short resource
        # recheck before deciding whether a cancelled hold actually discharged.
        if self.hold_until:
            self.hold_until=min(self.hold_until,now+.85)
        super().interrupt(now)
        self.resources=None

    def interrupt(self,now):
        super().interrupt(now)
        self.pending_shot=None
        self.shots=0
        self.resources=None
        self.hold_until=0.
        self.finish_until=0.

    def sent(self,now,key):
        if key.isdigit():return
        self.next_input=now+.5
        if self.slot!=1 or key=='Q':
            self.tried.add(key)
            self.next_input=now+.9
        elif key=='holdE':
            # In the weekly replay the gauge briefly flickers at 2.94 s
            # and is consistently empty at 3.31 s. Keep checking every frame.
            self.hold_until=now+3.6
            self.next_input=now+.3
        elif key=='E':
            self.pending_shot=self.resources

    def skip_exhausted(self,now):
        if not self.target:return
        self.exhausted.add(self.target)
        self.target=None
        self.interrupt(now)
        self.advance()

    def advance(self):
        for _ in self.loop:
            self.step+=1
            if self.step==len(self.sequence):
                self.rounds+=1
                self.sequence=self.loop
                self.step=0
                self.opening=False
            target=self.sequence[self.step]
            if target not in self.exhausted and target!=self.slot:return str(target)
        self.fallback=True

    def decide(self,now,slot,e_visible,q_visible):
        if self.origin!=self.entered:
            self.origin=self.entered
            self.shots=self.failures=0
            self.pending_shot=None
            self.lit=None
            self.hold_until=self.finish_until=0.
        if slot!=self.sequence[self.step]:return str(self.sequence[self.step])
        age=now-self.entered
        previous,self.lit=self.lit,None
        if now<self.next_input:
            self.reason='等待动作反馈'
            return
        def stable(key):
            self.lit=(slot,key)
            if self.lit==previous:return key
        def advance():
            return self.advance()
        if slot!=1:
            # Leave E/Q for the longer support visits, including the last 2.
            if len(self.sequence)>2 and (
                    (slot==2 and self.step!=len(self.sequence)-2) or
                    (slot in (3,4) and self.sequence[self.step+1]==2)):
                return advance() if age>=1.25 else None
            stay={2:5.8,3:3.2,4:4.2}[slot]
            if (self.fast_support and age>=1.25 and set(self.skills.get(slot,'EQ'))<=self.tried):
                self.reason='辅助技能已处理，提前换人'
                return advance()
            if age>=stay+self.recovery(0,stay):return advance()
            first,second=('Q','E') if slot==4 else ('E','Q')
            for key,at in ((first,1.35 if slot==4 and self.opening else .55),(second,2.15)):
                if age>=at and key not in self.tried and (e_visible if key=='E' else q_visible):
                    return stable(key)
            return
        # A short prep visit before slot 2's burst must not expend the charge.
        if self.step+1<len(self.sequence) and len(self.sequence)>2:
            if age>=2.6 or self.failures>=2:return advance()
            if not self.resources or self.resources[2]:return advance() if age>=.7 else None
        if not self.resources:
            self.reason='子弹或势能不明，等待复核'
            return advance() if age>11 else None
        ammo,energy,charged=self.resources
        if self.hold_until:
            if energy<20:
                if not stable('empty'):return
                self.discharges+=1
                self.finish_until=now+1.6
                self.hold_until=0.
                self.shots=0
            elif now<self.hold_until:return
            else:
                self.hold_until=0.
                self.failures+=1
        if self.pending_shot:
            before,level,_=self.pending_shot
            if ammo<before or energy>=level+5:
                if not stable('shot'):return
                self.shots+=1
                self.failures=0
            elif now<self.next_input+.32:return
            else:self.failures+=1
            self.pending_shot=None
            if self.shots>=2 and not charged:
                # Yield to BasicAttack for the fifth normal and recover bullets.
                self.shots=0
                self.next_input=now+.56
                return
        if age>12 or self.failures>=2:return advance()
        if charged and e_visible:
            self.reason='势能和蓄力提示已确认'
            return stable('holdE')
        finish=self.finish_until-self.entered
        if (self.finish_until and now<self.finish_until+self.recovery(finish-1.6,finish)
                and 'Q' in self.skills.get(slot,'EQ') and 'Q' not in self.tried):
            self.reason='势能清空，衔接终结技'
            return stable('Q') if q_visible else None
        if age>=8 or (age>4 and energy>=85 and not charged):return advance()
        if age>=.32 and ammo and energy<97 and e_visible:
            self.reason=f'子弹 {ammo} · 势能 {energy}%'
            return stable('E')
