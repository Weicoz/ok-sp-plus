"""Resumable executor for combo scripts.

Upstream ok-nte runs a combo to completion inside ``do_perform``. oksp decides
one frame per tick, so the same script is compiled to a flat step list and
resumed by a program counter: every call to ``decide`` advances at most one
step and returns a single key, or ``None`` to keep holding the attack.

``if_(spend(n), ...)`` is the resource-spend trigger. The frame freezes the bar
as it read just before our own cast, waits at most n seconds for it to fall,
and runs the branch only when that fall was observed.
"""
from combo_engine import DEFAULT_DROP, WALK_KEYS, compile_combo

# A script loops from its first step once the last one is done.
POST_CAST=.55      # settle before the next key, as the adaptive policy does
BASELINE_AGE=1.5   # a pre-cast reading is trusted this long
MAX_LOOP=8         # synchronous steps per frame, so a script cannot spin
REPEAT_EVERY=.40   # until() resends its key on this cadence
REPEAT_LIMIT=40    # and gives up after this many presses, so a script ends
KEY_WAIT=1.5       # a plain key step waits this long for its icon, then gives up
SWITCH_SETTLE=.7   # a switch animation washes the icons out this long

KEEP=object()      # the step finished at once; read the next one


class _Frame:
    """One if_ activation. ``phase`` is 'spend' while the trigger is armed."""
    __slots__=('branch','index','phase','window','drop','baseline','armed_at','slot')

    def __init__(self,branch,window=0.,drop=DEFAULT_DROP,baseline=None,slot=None):
        self.branch=branch
        self.index=0
        self.phase='run' if not window else 'spend'
        self.window=window
        self.drop=drop
        self.baseline=baseline
        # Which bar this trigger watches, by name, or None for the primary one.
        self.slot=slot
        self.armed_at=None


class ComboAxis:
    """Drive one role's script. Unreadable input keeps the current step."""

    def __init__(self,roster,scripts,entry='',opener=0):
        self.roster=tuple(roster)
        self.combos={}
        self.errors={}
        for rid,text in (scripts or {}).items():
            steps,error=compile_combo(text,rid=rid)
            if error:
                # A broken script must never stop the fight. That role is left
                # without one, so it just holds the attack.
                self.errors[rid]=error
            elif steps:
                self.combos[rid]=steps
        # The entry script runs once, before any role script, which is how a
        # fixed opener such as "switch to slot 4" is expressed.
        entry_steps,entry_error=compile_combo(entry)
        if entry_error:self.errors['entry']=entry_error
        self.entry=tuple(entry_steps) if entry_error is None else ()
        # A starting slot chosen in the settings page. It runs before the entry
        # script and works even when no role has a script, so the party always
        # opens from the slot the player picked. It is a synthetic switch step.
        self.opener=int(opener) if type(opener) is int and 1<=opener<=4 else 0
        if self.opener:
            self.entry=(('switch',self.opener),)+self.entry
        self.entry_done=not self.entry
        self.entry_step=0
        self.slot=self.candidate=self.target=None
        self.count=self.switches=0
        self.entered=0.
        self.resume=0.
        self.retry_at=0.
        self.retries=0
        self.fallback=False
        self.defended_at=-100.
        self.grace=.6
        self.fast_support=False
        self.reason=''
        self.lit=None
        self.tried=set()
        self.uncertain=set()
        self.dim=set()
        self.step=0
        self.rounds=0
        self.stack=[]
        self.sent_at=-10.
        self.pre_cast=None
        self.wait_until=0.
        self.attack_until=0.
        self._until_round=-1.
        self._loops=0
        self.resource=None
        self.resource_full=None
        self.resource_level=None
        # The on-field character's own resource bar, and whose bar it is.
        self.slot_meter=None
        self.slot_rid=None
        self.slots={}
        self.timed=None
        self.hold_span=10.
        self.until_watch=None
        self._ack=None
        # Keys this script is holding right now. Each entry is a move name that
        # releases it, so a failed frame can undo them without guessing.
        self.held={}
        # Moves the driver still has to send to release a hold. Set when a step
        # ends or the party changes, read and cleared on the next frame.
        self.pending_release=()
        # A switch animation washes the skill icons out and they fade back in.
        # Until this moment the icons are not trustworthy, so a condition that
        # reads "not lit" keeps waiting instead of skipping its branch.
        self.settle_until=0.
        # Deadline for a plain key step whose icon is dark. A script must never
        # stall on one unreadable icon, or everything behind it never runs.
        self.key_wait=0.
        # The key condition currently being watched: (name, deadline) or None.
        self.if_watch=None
        self.failures=0

    # --- the interface the driver already calls on every policy ---
    def configure(self,roster,plan):
        self.grace=plan.get('grace_ms',600)/1000
        self.fast_support=bool(plan.get('fast_support',False))
        return self

    def release_held(self):
        """Ask for every key this script still holds to come up.

        The moves are returned rather than sent, because only the driver owns
        the dispatcher. ``interrupt`` and the end of a script both call this,
        so a hold can never outlive the step that started it.
        """
        moves=tuple(self.held.values())
        self.held.clear()
        self.timed=None
        return moves

    def interrupt(self,now):
        self.candidate=None
        self.count=0
        self.resume=now+.35
        self.lit=None
        self.dim.clear()
        self.wait_until=0.
        self.pre_cast=self.until_watch=None
        self.pending_release=self.release_held()
        self._ack=None
        if any(frame.phase=='spend' for frame in self.stack):
            self.stack.clear()
            self._advance()

    def defend(self,now):
        self.defended_at=now
        self.interrupt(now)

    def recovery(self,start,end):
        age=self.defended_at-self.entered
        return self.grace if age>=0 and start-.35<=age<=end+self.grace else 0.

    def _timed(self,key,seconds,*,advance=True):
        # The driver posts just one edge and returns immediately, so defense
        # can preempt any duration (including E on a non-first party slot).
        if key in self.held or (self.slot,key) in self.uncertain:
            if advance:self._advance()
            return 'idle'
        press,release={'L':('trial_mdown','trial_mup'),'R':('trial_rdown','trial_rup')}.get(
            key,('trial_down:'+key,'trial_up:'+key))
        self.hold_span=max(.01,seconds)
        self._ack=(key,press,release,advance)
        return press

    def rejected(self):
        # A key-down rejected by the guard cannot arm a timer or a release.
        self._ack=None

    def sent(self,now,key,*,uncertain=False):
        self.sent_at=now
        if key.isdigit():
            # A proposed switch can still lose to a guard or stale capture.
            # Only an actual key-down starts the slot verification window.
            self.retries=self.retries+1 if self.target==int(key) else 0
            self.target=int(key)
            self.retry_at=now+1.7
            return
        if self._ack and key==self._ack[1]:
            name,_,release,advance=self._ack
            self._ack=None
            if advance is None:
                if release:self.held[name]=release
                else:self.held.pop(name,None)
                self._advance()
                return
            if release:
                self.timed=(now+self.hold_span,name,release)
                self.held[name]=release
            if advance:self._advance()
            key=name
        if key in ('E','Q'):
            if uncertain:self.uncertain.add((self.slot,key))
            self.tried.add(key)
            # Freeze every bar as it read before this cast, so the spend
            # trigger still sees the fall even though the next frame is 0.55 s
            # later. It is the slot meters: those are what a cast drains.
            self.pre_cast=(now,{**self.slots,None:self.slot_meter})

    def sample_resource(self,img,slot,now):
        """Read the meters for the role whose script is running.

        The reactor is the shared party charge; the slot meters are the bars the
        on-field character carries. A role may have more than one, as 雾宁 does
        with ammo marks above and a charge bar below, so every calibrated bar is
        read and kept by name. ``self.slot_meter`` stays the role's primary bar,
        which is what a script without an explicit slot name sees.
        """
        from combat_resources import (reactor, reactor_state, slot_meter,
                                      slot_names)
        reading=reactor(img)
        if reading is None:
            self.resource=None
            self.resource_full=None
            self.resource_level=None
        else:
            self.resource,self.resource_full=reading
            self.resource_level=reactor_state(reading)
        rid=self.roster[slot-1] if slot and 0<slot<=len(self.roster) else None
        self.slot_rid=rid
        names=slot_names(rid)
        self.slots={name:slot_meter(img,rid,name) for name in names}
        self.slot_meter=self.slots[names[0]] if names else None

    def slot_reading(self,name=None):
        """The percent of one bar, by name, or the role's primary bar.

        A script that names a bar on a role that has only one of a different
        name gets None, which reads as "condition not met" rather than a guess.
        """
        if name is None:
            return self.slot_meter
        return self.slots.get(name)

    def observe(self,now,slot,e_visible,q_visible):
        self.reason=''
        self.hold_span=10.
        # Losing focus after key-down does not prove a miss. A later loop
        # must see this slot's icon go dark twice before it can cast again.
        if self.uncertain:
            if (not slot or slot!=self.slot or slot!=self.candidate or self.target
                    or now<max(self.resume,self.settle_until)):
                self.dim.clear()
            else:
                dark={(slot,k) for k,lit in (('E',e_visible),('Q',q_visible)) if not lit}
                self.uncertain-=self.dim & dark
                self.dim=dark & self.uncertain
            e_visible=e_visible and (slot,'E') not in self.uncertain
            q_visible=q_visible and (slot,'Q') not in self.uncertain
        if self.fallback:
            return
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
                if now<self.retry_at:
                    return
                if self.retries>=2:
                    self.fallback=True
                    return
                return str(self.target)
            else:
                # An unplanned handoff rebases without counting a switch.
                self.target=None
        if slot!=self.slot:
            self.slot=slot
            self.entered=now
            self.pre_cast=self.until_watch=None
            self.tried.clear()
            # The party changed, so the skill icons are about to be washed out
            # white by the switch animation and fade back in. Until then a dark
            # icon is not evidence that the skill is unavailable.
            self.settle_until=now+SWITCH_SETTLE
            self.key_wait=0.
            # The entry script keeps its place across the switch it performs.
            if self.entry_done:
                self.step=0
            self.stack.clear()
            self.wait_until=self.attack_until=0.
            # A hold belongs to the step that started it. A switch ends it.
            self.pending_release=self.release_held()
            self.lit=None
            return
        if self.timed:
            deadline,name,move=self.timed
            if now<deadline:return 'idle'
            self.timed=None
            self.held.pop(name,None)
            return move
        return self.decide(now,slot,e_visible,q_visible)

    # --- program counter ---
    def _steps(self):
        if not self.entry_done:
            return self.entry
        return self.combos.get(self.roster[self.slot-1]) if self.slot else None

    def _advance(self):
        """Move past the current step, unwinding finished branches."""
        self._loops=0
        self.until_watch=None
        self._until_round=-1.
        self.key_wait=0.
        if self.stack:
            frame=self.stack[-1]
            frame.index+=1
            if frame.index<len(frame.branch):
                return
            self.stack.pop()
            self._advance()
            return
        if not self.entry_done:
            # The entry script runs once. Hand over to the on-field role after.
            self.entry_step+=1
            if self.entry_step>=len(self.entry):
                self.entry_done=True
                self.step=0
                self.tried.clear()
                self.reason='入场动作完成'
                if self.held and not self.timed:self.pending_release=self.release_held()
            return
        steps=self.combos.get(self.roster[self.slot-1]) if self.slot else None
        if not steps:
            return
        self.step+=1
        if self.step>=len(steps):
            self.step=0
            self.rounds+=1
            self.tried.clear()
            if self.held and not self.timed:self.pending_release=self.release_held()

    def _current(self):
        """The step to run now, or None when there is nothing to do."""
        if self.stack:
            frame=self.stack[-1]
            if frame.index<len(frame.branch):
                return frame.branch[frame.index]
        if not self.entry_done:
            if self.entry_step<len(self.entry):
                return self.entry[self.entry_step]
            self.entry_done=True
            self.step=0
        steps=self.combos.get(self.roster[self.slot-1]) if self.slot else None
        if not steps or self.step>=len(steps):
            return None
        return steps[self.step]

    def _baseline(self,now,name=None):
        # The pre-cast reading is the only reliable "before" value: the frame
        # that carries the fall arrives one settle later.
        if self.pre_cast and 0<=now-self.pre_cast[0]<=BASELINE_AGE:
            base=self.pre_cast[1]
            return base.get(name) if isinstance(base,dict) else base
        return self.slot_reading(name)

    def _spent(self,frame,name=None):
        """True when the character's bar has fallen far enough.

        This reads the slot meter, not the reactor. The reactor is a party-wide
        charge that only ever fills and empties, so a fall threshold means
        nothing on it; the per-character bar is what a cast actually drains.
        """
        value=self.slot_reading(name)
        if value is None:
            return False
        base=frame.baseline
        if base is None:
            base=self._baseline(frame.armed_at or 0.,name)
        if base is None:
            return False
        return base-value>=frame.drop

    # --- one frame ---
    def decide(self,now,slot,e_visible,q_visible):
        if not self.roster or slot is None:
            self.reason='等待主控头像'
            return
        # The entry script runs even for a party nobody configured, because it
        # is what puts the intended opener on field in the first place.
        if self.entry_done and not self.combos.get(self.roster[slot-1]):
            self.reason='无出招表，留场普攻'
            return
        # The settle delay only gates new keys. A spend watcher must keep
        # running through it, because that is exactly when the bar falls.
        settled=now-self.sent_at>=POST_CAST
        for _ in range(MAX_LOOP):
            frame=self.stack[-1] if self.stack else None
            if frame is not None and frame.phase=='spend':
                if self._spent(frame,frame.slot):
                    frame.phase='run'
                    frame.index=0
                    self.reason='资源已消耗，执行分支'
                    continue
                if frame.armed_at is None:
                    frame.armed_at=now
                if now-frame.armed_at>=frame.window:
                    self.stack.pop()
                    self._advance()
                    self.reason='资源未下降，跳过分支'
                    continue
                self.reason=f'等待资源条下降（{now-frame.armed_at:.1f}/{frame.window:g}s）'
                return 'idle'
            step=self._current()
            if step is None:
                self.reason='无出招表，留场普攻'
                return
            if not settled and step[0] in ('key','hold'):
                self.reason='技能后摇，等待'
                return 'idle'
            out=self._run(step,now,e_visible,q_visible)
            if out is KEEP:
                continue
            return out
        self.reason='出招表空转，等待'
        return 'idle'

    def _run(self,step,now,e_visible,q_visible):
        kind=step[0]
        if kind=='until':
            return self._until(step,now,e_visible,q_visible)
        if kind=='if':
            condition=step[1]
            if condition[0]=='spend':
                # condition: ('spend', window, drop, slot name or None)
                name=condition[3] if len(condition)>3 else None
                watch=_Frame(step[2],condition[1],condition[2],self._baseline(now,name),name)
                watch.armed_at=now
                self.stack.append(watch)
                self.reason='等待资源条下降' if name is None else f'等待 {name} 下降'
                return 'idle'
            if condition[0]=='level':
                # full / empty read the meter as it stands, no waiting. Half is
                # its own state: it must satisfy neither condition.
                want='full' if condition[1] else 'empty'
                have=self.resource_level
                if have==want:
                    self.stack.append(_Frame(step[2]))
                    self.reason=f'条件 {want}，执行分支'
                    return 'idle'
                self.reason=(f'条件 {want} 未满足，跳过' if have is not None
                             else '反应釜读不到，跳过')
                self._advance()
                return KEEP
            if condition[0]=='slot':
                # condition: ('slot', limit, slot name or None)
                limit=condition[1]
                which=condition[2] if len(condition)>2 else None
                have=self.slot_reading(which)
                label=which or '资源槽'
                if have is not None and have<=limit:
                    self.stack.append(_Frame(step[2]))
                    self.reason=f'{label} {have:.0f}% ≤ {limit:g}%，执行分支'
                    return 'idle'
                if have is None:
                    self.reason=f'{self.slot_rid or "该角色"}无 {label} 读数，跳过'
                else:
                    self.reason=f'{label} {have:.0f}% > {limit:g}%，跳过'
                self._advance()
                return KEEP
            lit_name=condition[1]
            lit=e_visible if lit_name=='E' else q_visible
            if lit:
                self.stack.append(_Frame(step[2]))
                self.reason=f'条件 {lit_name} 已亮，执行分支'
                return 'idle'
            # Right after a switch the icons are washed out white and fade back
            # in, so "not lit" means nothing yet. Waiting costs a fraction of a
            # second; skipping would throw the whole branch away.
            if self.settle_until and now<self.settle_until:
                self.reason=f'切人动画，等待 {lit_name} 判据恢复'
                return 'idle'
            self.reason=f'条件 {lit_name} 未亮，跳过'
            self._advance()
            return KEEP
        if kind=='wait':
            if self.wait_until==0.:
                self.wait_until=now+step[1]
                self.reason=f'等待 {step[1]:g}s'
                return 'idle'
            if now<self.wait_until:
                self.reason=f'等待 {step[1]:g}s'
                return 'idle'
            self.wait_until=0.
            self._advance()
            return KEEP
        if kind=='switch':
            target=step[1]
            if target!=self.slot:
                self.reason=f'切至 {target} 号位'
                return str(target)
            self._advance()
            return KEEP
        if kind=='attack':
            if self.attack_until==0.:
                self.attack_until=now+step[1]
                self.reason='长按普攻'
                return None
            if now<self.attack_until:
                self.reason='长按普攻'
                return None
            self.attack_until=0.
            self._advance()
            return KEEP
        if kind=='hold':
            self.reason='长按 E'
            return self._timed('E',step[2])
        if kind=='keyhold':
            return self._keyhold(step,now)
        if kind=='mousehold':
            return self._mousehold(step,now)
        if kind=='tap':
            self.reason=step[1]
            return self._timed(step[1][0].upper(),step[2])
        if kind=='press':
            self.reason=step[1]
            return self._timed('SPACE' if step[1]=='jump' else 'E',.06)
        if kind=='walk':
            key=next(k for k,v in WALK_KEYS.items() if v==step[1])
            self.reason='移动'
            return self._timed(key,step[2])
        if kind=='key':
            name=step[1]
            if name in self.tried:
                self._advance()
                return KEEP
            lit=e_visible if name=='E' else q_visible
            if not lit:
                # A switch animation washes the icon out. That is not a "no".
                if self.settle_until and now<self.settle_until:
                    self.reason=f'切人动画，等待 {name} 判据恢复'
                    return 'idle'
                # One unreadable icon must not stall the script: the steps
                # behind it, such as the switch that rotates the party, would
                # never run. Wait a bounded time, then skip it.
                if not self.key_wait:
                    self.key_wait=now+KEY_WAIT
                    self.reason=f'等待 {name} 亮起'
                    return
                if now<self.key_wait:
                    self.reason=f'等待 {name} 亮起'
                    return
                self.key_wait=0.
                self.reason=f'{name} 一直未亮，跳过'
                self._advance()
                return KEEP
            self.reason='技能图标可用'
            if step[2]:return self._timed(name,step[2])
            # Unlike a timed edge the dispatcher owns both down and up.
            # Keep the current branch until it reports a press.
            self._ack=(name,name,None,True)
            return name
        self.reason='未知步骤'
        self._advance()
        return KEEP

    def _manual(self,key,down,press,release):
        # Arm no release until the guard confirms that a press left the app.
        if down==(key in self.held):
            self._advance()
            return KEEP
        move=press if down else release
        self.reason=('按住 ' if down else '松开 ')+('左键' if key=='L' else key)
        self._ack=(key,move,release if down else None,None)
        return move

    def _keyhold(self,step,now):
        _,name,key=step
        return self._manual(key,name=='keydown',f'trial_down:{key}',f'trial_up:{key}')

    def _mousehold(self,step,now):
        return self._manual('L',step[1]=='mousedown','trial_mdown','trial_mup')

    def _until(self,step,now,e_visible,q_visible):
        """Repeat a key until the condition holds, or the loop budget runs out.

        The condition is re-read every frame. The key is resent on a short
        cadence, because one press rarely empties a full bar. The inner command
        is sent directly: going through the step machine would let its
        two-frame icon check advance the outer program counter.
        """
        condition,branch=step[1],step[2]
        if ((condition[0] in ('slot','spend') and self.slot_reading(condition[-1]) is None)
                or (condition[0]=='level' and self.resource_level is None)):
            self.reason='资源不可读，跳过循环'
            self._advance()
            return 'idle'
        if condition[0]=='spend':
            if self.until_watch is None:
                name=condition[3]
                self.until_watch=_Frame((),condition[1],condition[2],self._baseline(now,name),name)
                self.until_watch.armed_at=now
            if now-self.until_watch.armed_at>=self.until_watch.window:
                self.reason='资源未下降，结束循环'
                self._advance()
                return KEEP
        if self._satisfied(condition,now,e_visible,q_visible):
            self.reason='条件已满足，结束循环'
            self._until_round=-1.
            self._advance()
            return KEEP
        if self.attack_until and now<self.attack_until:return None
        self.attack_until=0.
        if now<self._until_round:
            self.reason='循环等待下一次按键'
            return 'idle'
        self._until_round=now+REPEAT_EVERY
        self._loops+=1
        if self._loops>REPEAT_LIMIT:
            self.reason='循环次数用完，继续下一步'
            self._advance()
            return KEEP
        inner=branch[0]
        if inner[0]=='key':
            name=inner[1]
            lit=e_visible if name=='E' else q_visible
            if not lit:
                self.reason=f'循环等待 {name} 亮起'
                return 'idle'
            self.reason=f'循环第 {self._loops} 次'
            return self._timed(name,inner[2],advance=False) if inner[2] else name
        if inner[0]=='hold':
            self.reason='循环内长按'
            return self._timed('E',inner[2],advance=False)
        if inner[0]=='tap':
            return self._timed(inner[1][0].upper(),inner[2],advance=False)
        self.reason='循环内长按普攻'
        self.attack_until=now+inner[1]
        return None

    def _satisfied(self,condition,now,e_visible,q_visible):
        if condition[0]=='level':
            want='full' if condition[1] else 'empty'
            return self.resource_level==want
        if condition[0]=='slot':
            # An unreadable bar never satisfies the loop, so a missing reading
            # ends on the press budget rather than spinning forever.
            which=condition[2] if len(condition)>2 else None
            have=self.slot_reading(which)
            return have is not None and have<=condition[1]
        if condition[0]=='key':
            return e_visible if condition[1]=='E' else q_visible
        if condition[0]=='spend':
            frame=self.until_watch
            return bool(frame is not None and self._spent(frame,frame.slot))
        return False
