"""Normal combat only. All input still goes through the worker's guarded dispatcher."""
import logging
import threading
import time

from actions import ComboHolds, InputAttempt, down
from combo_axis import ComboAxis
from role_policy import TEAM_NAME, parse_plan
from rotation_trial import (CINDERELLA, CinderellaRotation, DetectiveRotation,
                            active_slot, detective_resources, exhausted_slot, lit_skill, read_team)
from team_workshop import TEAMS, validate
from combat_resources import gauge
from combat_planner import SkillState, AdaptiveRotation
from local_axis import parse_axis
from vision import Seen
from ui_guard import UiOperation, VisualTrace


class Charge:
    """Cancelable E hold. Defense must not wait for a full charge."""
    def __init__(self):
        self.worker=None
        self.cancel=threading.Event()
        self.sent=False
        self.attempt=None

    def begin(self,dispatch,h,cfg,valid,shape):
        self.cancel.clear()
        self.sent=False
        self.attempt=cfg.get('attempt')
        def run():
            try:
                self.sent=dispatch(h,'trial_holdE',Seen('侦探蓄力','trial_holdE'),cfg,
                                   lambda:not self.cancel.is_set() and valid(),shape)
            except Exception:
                logging.exception('长 E 输入中断')
        self.worker=threading.Thread(target=run,daemon=True)
        self.worker.start()

    def release(self):
        self.cancel.set()
        if self.worker:
            self.worker.join()
            self.worker=None


class Director:
    def __init__(self,plan,journal,emit):
        self.roster_mode=plan.get('roster') is True
        if self.roster_mode:
            # The roster branch accepts any four distinct catalogued roles.
            self.plan=parse_plan(plan)
            self.plans={}
        else:
            self.plan=validate(plan.get('selected',plan))
            self.plans={k:validate(v) for k,v in plan.get('plans',{}).items()}
            if any(k!=v['team'] for k,v in self.plans.items()):raise ValueError('编队配置不匹配')
        if self.roster_mode:
            self.name,self.expected=TEAM_NAME,None
        else:
            self.name,self.expected=TEAMS[self.plan['team']]
        self.use_sound=plan.get('sound') is True
        self.round_base=max((v.get('round',0) for v in journal.snapshot()
                             if v.get('kind')=='rotation' and type(v.get('round')) is int),default=0)
        self.journal=journal
        self.emit=emit
        self.charge=Charge()
        self.holds=ComboHolds()
        self.last_window=None
        self.background=None
        self.skill_op=self.switch_op=None
        self.visual=VisualTrace()
        self.previous=None
        self.reset()

    def audio(self,assists,h,stamp):
        if not self.use_sound or not assists:return None
        audio=getattr(assists,'audio',None)
        if not audio or audio.stop.is_set():return None
        import win32process
        try:
            if win32process.GetWindowThreadProcessId(h)[1]!=audio.observer.pid:return None
        except Exception:return None
        return audio.observer.hint(stamp)

    def release_holds(self):
        self.holds.release()
        r=getattr(self,'rotation',None)
        if isinstance(r,ComboAxis):
            r.release_held()
            r.pending_release=()
            r.rejected()

    def reset(self):
        self.charge.release()
        self.release_holds()
        self.end_operations()
        if getattr(self,'rotation',None):
            self.round_base+=getattr(self.rotation,'rounds',0)+1
        self.blocked_until=0.
        self.rotation=None
        self.skills=None
        self.previous=None
        self.retry_after=None
        self.candidate=None
        self.roster=None
        self.check_at=0.
        self.verified=None
        self.recheck_until=None
        self.feedback=None
        self.meter=self.last_meter=self.meter_at_cast=None
        self.drop_frames=0
        self.q_animation=False
        self.last_seen=None

    def end_operations(self,*,keep_skill=False):
        if self.skill_op and not keep_skill:
            self.skill_op.finish('interrupted')
            self.skill_op=None
        if self.switch_op:
            self.switch_op.finish('interrupted')
            self.switch_op=None
        if self.visual.op and self.visual.op.step=='charge' and not self.visual.op.dispatched:
            self.visual.op.delivered(self.charge.sent,self.charge.attempt)
        self.visual.finish('interrupted')

    def trace(self,reason,key='',**data):
        r=self.rotation
        state=(reason,key,r.slot if r else None,r.step if r else None)
        if self.previous==state and (not key or key=='pending'):return
        self.previous=state
        if self.meter and self.last_meter and r and r.slot==self.last_meter[0]:
            data.update(resource=self.meter[0],sword=self.meter[1])
        if self.skills and r:
            data.update(self.skills.summary(r.slot,time.monotonic()))
        self.journal.add('rotation',team=self.plan['team'],reason=reason,key=key,
                         round=self.round_base+getattr(r,'rounds',0)+1,
                         slot=state[2],step=state[3],**data)
        if (key and key not in ('tap','pending')) or reason in ('编队不符，暂停打轴','已确认编队','切人未确认，改用普攻','已跳过力竭角色'):
            self.emit('本地打轴 · '+self.name+' · '+reason+(' · '+key if key else ''))

    def interrupt(self,now,*,lost=False,defense=''):
        self.charge.release()
        self.release_holds()
        # A burst animation can briefly hide the HUD. A focus or capture
        # interruption must instead invalidate any later visual attribution.
        self.end_operations(keep_skill=lost or bool(defense))
        r=self.rotation
        if lost and self.last_seen is not None and now-self.last_seen>5:
            self.reset()
            return
        if defense:self.last_seen=now
        self.meter=self.last_meter=None
        self.drop_frames=0
        self.retry_after=None
        if self.skills:self.skills.pending.clear()
        if self.feedback:
            self.feedback=(*self.feedback[:3],0)
            if lost and self.feedback[1]=='Q' and now-self.feedback[2]<=1.2:
                self.q_animation=True
        if not r:
            if not defense:self.candidate=None
            return
        if lost and hasattr(r,'hud_lost'):r.hud_lost(now)
        if defense:
            r.defend(now)
            self.trace('等待红光闪避' if defense=='pending' else '防御优先',defense)
        else:
            r.interrupt(now)
            if not lost:
                self.check_at=0.
                self.verified=None

    def match(self,img,now,*,fresh=False):
        if self.recheck_until is not None and now>self.recheck_until:
            self.reset()
        if not fresh and now<self.check_at:return self.rotation is not None and self.verified is not None
        found=read_team(img)
        self.check_at=now+.25
        if not found:
            self.candidate=None
            if not self.roster_mode and self.verified is not None and now-self.verified<4:return True
            if (self.verified is not None or
                    self.roster_mode and self.rotation is not None and self.recheck_until is None):
                # Pause the custom script on the first missing portrait. A Q
                # movie can hide it for several seconds. Keep the same step
                # across that gap without renewing the deadline on each miss.
                self.verified=None
                self.recheck_until=now+(5. if self.roster_mode else 1.)
                self.interrupt(now,lost=True)
            self.trace('等待四人头像')
            return False
        def matches(team):
            expected=TEAMS[team][1]
            return sorted(found)==sorted(expected) if expected==CINDERELLA else found==expected
        if self.roster_mode:
            team='roster' if (len(found)==4 and len(set(found))==4 and
                              all(rid in self.plan['policies'] for rid in found)) else None
        else:
            plans=self.plans or {self.plan['team']:self.plan}
            team=next((k for k in plans if matches(k)),None)
        if not team:
            self.reset()
            self.check_at=now+.6
            self.trace('编队不符，暂停打轴')
            return False
        if self.roster!=found:
            if self.candidate!=found:
                self.reset()
                self.check_at=now+.20
                self.candidate=found
                if self.roster_mode:self.recheck_until=now+1.
                return False
            self.roster=found
            if self.roster_mode:
                scripts={rid:self.plan['policies'][rid]['script'] for rid in found}
                policy=ComboAxis(found,scripts,self.plan.get('entry') or '',
                                 self.plan.get('opener') or 0)
            else:
                self.plan=plans[team]
                self.name,self.expected=TEAMS[team]
                self.skills=SkillState(found,self.plan.get('buffs',{}))
                if 'axis' in self.plan:
                    policy=parse_axis(self.plan['axis'],found)
                elif self.plan.get('adaptive'):
                    policy=AdaptiveRotation(self.skills)
                else:
                    cls=CinderellaRotation if self.expected==CINDERELLA else DetectiveRotation
                    policy=cls(found)
            self.rotation=policy.configure(found,self.plan)
            self.trace('已确认编队')
        self.recheck_until=None
        self.verified=now
        self.check_at=now+2
        return True

    def read_meter(self,img,slot,now):
        reading=gauge(img,self.roster[slot-1])
        last=self.last_meter
        self.last_meter=(slot,now,reading) if reading is not None else None
        self.meter=None
        if (last and reading and last[0]==slot and 0<now-last[1]<=.35
                and abs(reading[0]-last[2][0])<=15):
            self.meter=(reading[0],reading[1] and last[2][1])

    def skill_feedback(self,now,slot,e,q):
        # Observe the icon on the original character only. A dim icon alone
        # does not prove a hit, and a still-lit Q must never trigger a replay.
        if self.feedback is None:return
        owner,key,start,dim=self.feedback
        limit=5. if key=='Q' and self.q_animation else 1.5
        if (key=='E' and self.meter_at_cast and self.meter
                and self.meter_at_cast[0]-self.meter[0]>=15):
            self.drop_frames+=1
        else:
            self.drop_frames=0
        if owner!=slot or now-start>limit:
            reason='切人，停止复核' if owner!=slot else '未确认图标变化'
        elif self.drop_frames>=2:
            reason='资源条连续下降'
        elif (e if key=='E' else q):
            self.feedback=(owner,key,start,0)
            return
        elif not dim:
            self.feedback=(owner,key,start,1)
            return
        else:
            reason='图标已连续两帧变暗'
            if self.skills and key=='Q':self.skills.confirm_q(owner,start)
        self.finish_feedback(now,reason)

    def finish_feedback(self,now,reason):
        owner,key,start,_=self.feedback
        op,self.skill_op=self.skill_op,None
        if op:
            op.finish({'图标已连续两帧变暗':'icon_dim','资源条连续下降':'resource_drop',
                       '切人，停止复核':'character_changed','未确认图标变化':'timeout'}.get(reason,'unconfirmed'))
        self.journal.add('skill_feedback',slot=owner,key=key,reason=reason,team=self.plan['team'],
                         before=self.meter_at_cast[0] if self.meter_at_cast else None,
                         after=self.meter[0] if self.meter and self.last_meter and self.last_meter[0]==owner else None,
                         round=self.round_base+getattr(self.rotation,'rounds',0)+1,
                         elapsed_ms=round((now-start)*1000),**(op.link() if op else {}))
        self.feedback=self.meter_at_cast=None
        self.drop_frames=0

    def decide(self,img,now,reader):
        if self.last_seen is not None and now-self.last_seen>5:self.reset()
        self.last_seen=now
        if not self.match(img,now):
            self.charge.release()
            return None
        r=self.rotation
        slot=active_slot(img)
        if isinstance(r,ComboAxis) and (r.pending_release or not slot or r.slot and slot!=r.slot):
            self.release_holds()
        if not slot:
            self.meter=self.last_meter=None
            self.drop_frames=0
        if (hasattr(r,'skip_exhausted') and r.target and slot!=r.target
                and exhausted_slot(reader,img,r.target)):
            self.retry_after=None
            r.fallback=False
            r.skip_exhausted(now)
            self.trace('已跳过力竭角色')
            return 'idle'
        if r.fallback:
            self.trace('切人未确认，改用普攻')
            # A late slot change or a manual handoff can recover without
            # restarting the opener or blindly sending a third retry.
            if not r.target or not slot or slot==r.slot:
                self.retry_after=None
                return None
            if self.retry_after!=slot:
                self.retry_after=slot
                return None
            self.retry_after=None
            r.fallback=False
            r.interrupt(now)
            self.trace('已检测到换人，复核后续轴')
            return None
        if self.charge.worker:
            if self.charge.worker.is_alive() and slot in (None,1):
                if slot is None:
                    r.resources=None
                    r.observe(now,None,False,False)
                return 'idle'
            if slot and slot!=1:r.hold_until=0.
            self.charge.release()
            charge=self.visual.op
            if charge and charge.step=='charge':
                charge.delivered(self.charge.sent,self.charge.attempt)
                self.visual.start=now
            if not self.charge.sent and not getattr(self.charge.attempt,'pressed',False):
                r.hold_until=0.
                r.failures+=1
                self.trace('蓄力未按下，重新核对',**(charge.link() if charge else {}))
            else:
                self.trace('长 E 已松开，复核势能','holdE',sent=self.charge.sent,
                           pressed=getattr(self.charge.attempt,'pressed',False),**(charge.link() if charge else {}))
        if not slot:
            if isinstance(r,DetectiveRotation):r.resources=None
            if self.skills:self.skills.pending.clear()
            if self.feedback:self.feedback=(*self.feedback[:3],0)
            r.observe(now,None,False,False)
            self.trace('等待主控头像')
            return None
        if isinstance(r,DetectiveRotation):
            r.resources=detective_resources(img) if slot==1 else None
        if isinstance(r,ComboAxis):
            r.sample_resource(img,slot,now)
        e,q=(lit_skill(img,self.roster[slot-1],k,use_ring=self.roster_mode) for k in 'EQ')
        self.read_meter(img,slot,now)
        self.skill_feedback(now,slot,e,q)
        if self.skills:
            self.skills.observe(img,slot,now)
            if self.meter and self.roster[slot-1]=='1501':
                in_burst=(getattr(r,'burst_end',0)>now or
                          (isinstance(r,AdaptiveRotation) and r.burst_start is not None
                           and now-r.burst_start<12.5))
                if not in_burst and self.meter[0]<25:e=False
            self.skills.record_icons(slot,now,e,q)
            e=e and self.skills.ready(slot,'E',now)
            q=q and self.skills.ready(slot,'Q',now)
        before=r.switches
        key=r.observe(now,slot,e,q)
        if isinstance(r,ComboAxis):
            if r.pending_release or key and key.isdigit():self.release_holds()
            if not key and 'L' in r.held:key='idle'
            # Cached portraits bridge a short animation. They cannot authorize
            # a new input after a lineup change or an unreadable portrait.
            if (key and key!='idle' and not key.startswith(('trial_up:','trial_mup','trial_rup'))
                    and self.verified!=now and not self.match(img,now,fresh=True)):
                return 'idle'
        if r.switches>before:
            op,self.switch_op=self.switch_op,None
            if op:op.finish('slot_verified' if self.expected_slot==slot else 'character_changed')
            self.trace('切人已确认',**(op.link() if op else {}))
        elif self.switch_op and (r.fallback or r.target!=self.expected_slot):
            self.switch_op.finish('timeout' if r.fallback else 'unconfirmed')
            self.switch_op=None
        if key=='idle' or not key:
            self.trace(r.reason or ('复核技能' if key else '普攻衔接'),e=e,q=q)
        return key

    def control(self,img,stamp,reader,attack,dispatch,h,cfg,valid,shape,guard,move):
        # The caller owns HUD verification and the actual defensive input.
        if move in ('guard','dodge') and cfg.get(move):
            self.interrupt(stamp,defense=move)
            return False
        if guard.pending and cfg.get('dodge'):
            self.interrupt(stamp,defense='pending')
            attack.release()
            return True
        return self.tick(img,stamp,reader,attack,dispatch,h,cfg,valid,shape)

    def combo_edge(self,key,h,cfg,dispatch,valid,shape):
        """One bounded, window-owned edge. Timed holds never sleep in the combat loop."""
        attempt=InputAttempt()
        r=self.rotation
        opts=dict(cfg,attempt=attempt,verified_battle=True,combo_holds=self.holds,
                  combo_seconds=r.hold_span)
        try:
            sent=dispatch(h,key,Seen('本地打轴',key),opts,valid,shape)
        except Exception:
            if attempt.pressed:r.sent(time.monotonic(),key,uncertain=True)
            self.release_holds()
            raise
        now=time.monotonic()
        if sent or attempt.pressed:
            r.sent(now,key,uncertain=not sent)
        if not sent:
            self.interrupt(now)
            self.blocked_until=now+.18
        self.trace(r.reason if sent else '输入未确认',key,pressed=attempt.pressed,sent=bool(sent))
        return True

    def tick(self,img,stamp,reader,attack,dispatch,h,cfg,valid,shape):
        """Return True if this tick owns input. False yields to normal attacks."""
        if self.roster_mode:
            if self.last_window is not None and self.last_window!=h:self.reset()
            self.last_window=h
        if stamp<self.blocked_until:
            attack.release()
            return True
        expired=self.roster_mode and (time.monotonic()-stamp>=.16 or not valid())
        if not expired:
            self.visual.observe(img,stamp)
            key=self.decide(img,stamp,reader)
        if expired or time.monotonic()-stamp>=.16 or not valid():
            attack.release()
            self.interrupt(time.monotonic())
            self.trace('画面过期，重新核对')
            return True
        if not key:return False
        attack.release()
        # The active charge itself owns E. Do not cancel it on its own key-down.
        manual=(1,2,16,17,18,49,50,51,52,81,91,92)
        if key=='idle' and not self.charge.worker and not self.roster_mode:return True
        if any(down(k) for k in manual) or (not self.charge.worker and down(69)):
            self.interrupt(stamp)
            self.trace('手动操作，暂停打轴')
            return True
        if key=='idle':return True
        if isinstance(self.rotation,ComboAxis) and key.startswith('trial_'):
            return self.combo_edge(key,h,cfg,dispatch,valid,shape)
        action='attack' if key=='tap' else 'trial_'+key
        attempt=InputAttempt()
        opts=dict(cfg,attempt=attempt,verified_battle=True)
        if key=='tap':opts.update(quest=True,quest_fight=True)
        if key=='holdE':
            op=self.visual.begin('charge',self.background,img,stamp)
            self.charge.begin(dispatch,h,opts,valid,shape)
            self.rotation.sent(time.monotonic(),key)
            self.trace('势能已满，开始蓄力',key,**op.link())
            return True
        label='本地打轴'
        if key.isdigit():
            retry=self.switch_op
            if retry:retry.finish('no_response' if self.expected_slot==int(key) else 'unconfirmed')
            self.switch_op=None
            op=UiOperation('combat','switch','target_selected',self.background,
                           retry_of=retry.op_id if retry and self.expected_slot==int(key) else None)
        elif key=='tap':
            op=self.visual.op
            if not op or op.closed or op.step!='tap':op=self.visual.begin('tap',self.background,img,stamp)
        else:op=UiOperation('combat','skill_e' if key=='E' else 'skill_q','skill_ready',self.background)
        try:
            sent=dispatch(h,action,Seen(label,action),opts,valid,shape)
        except Exception:
            if isinstance(self.rotation,ComboAxis):
                if attempt.pressed:self.rotation.sent(time.monotonic(),key,uncertain=True)
                else:self.rotation.rejected()
            if attempt.pressed:op.dispatch('unknown')
            op.finish('error')
            raise
        if op.dispatched:
            if sent:op.reposts+=1
            else:
                self.visual.finish('unconfirmed')
                op=self.visual.begin('tap',self.background,img,stamp)
        op.delivered(sent,attempt)
        if key.isdigit() and sent:self.switch_op,self.expected_slot=op,int(key)
        # A focus change after key-down is not a reason to send a second Q.
        if sent or attempt.pressed:
            now=time.monotonic()
            if isinstance(self.rotation,ComboAxis):
                self.rotation.sent(now,key,uncertain=not sent)
            else:self.rotation.sent(now,key)
            if key in ('E','Q'):
                if self.feedback:self.finish_feedback(now,'下一技能已输入，结束复核')
                self.q_animation=False
                self.meter_at_cast=self.meter
                self.feedback=(self.rotation.slot,key,now,0)
                self.skill_op=op
        else:
            # An input rejected before key-down is not a cast. Re-read the
            # HUD after a short pause. Defense still preempts via control().
            self.blocked_until=time.monotonic()+.18
            if isinstance(self.rotation,ComboAxis):self.rotation.rejected()
            if key.isdigit():
                self.rotation.retry_at=self.blocked_until
            else:
                self.rotation.lit=None
        reason=self.rotation.reason or ('目标切换' if key.isdigit() else '技能或连击')
        self.trace(reason if sent else '输入未确认',key,pressed=attempt.pressed,sent=bool(sent),**op.link())
        return True
