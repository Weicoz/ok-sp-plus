"""Read fresh combat frames only. Never send input or change window focus."""
from collections import deque
from dataclasses import dataclass
from threading import Lock
import time

import cv2
import numpy as np

from combat import simple_hud_state
from ui_guard import UiOperation


class IncidentBuffer:
    """One opt-in incident per worker. Encode only at explicit export."""
    def __init__(self):
        self.lock = Lock()
        self.enabled = False
        self.history = deque(maxlen=40)
        self.incident = None
        self.frames = []
        self.next_sample = 0.

    def enable(self, enabled):
        with self.lock:
            self.enabled = enabled is True
            if not self.enabled:
                self.history.clear()
                self.incident = None
                self.frames.clear()
                self.next_sample = 0.

    def cut(self):
        # Do not splice unrelated battles into one recording.
        with self.lock:
            self.history.clear()
            self.next_sample = 0.
            if self.incident:
                self.incident['closed'] = True

    def sample(self, img, stamp, bg, force=False):
        with self.lock:
            if not self.enabled or (not force and stamp < self.next_sample):
                return
            if img.shape[:2] != (720, 1280):
                return
            # Keep only the central playfield. The entire UID strip, chat,
            # names in the corners and the desktop are outside the crop.
            crop = cv2.resize(img[90:630, 160:1120], (480, 270), interpolation=cv2.INTER_AREA)
            item = (stamp, time.time(), bool(bg), crop)
            while self.history and self.history[0][0] < stamp-5:
                self.history.popleft()
            self.history.append(item)
            self.next_sample = stamp + .2
            if self.incident and not self.incident['closed']:
                if stamp <= self.incident['stamp'] + 2 and len(self.frames) < 56:
                    self.frames.append(item)
                else:
                    self.incident['closed'] = True

    def trigger(self, event, stamp):
        with self.lock:
            if not self.enabled or not self.history:
                return
            if self.incident and not self.incident['closed'] and stamp <= self.incident['stamp'] + 2:
                return
            frames = [f for f in self.history if 0 <= stamp-f[0] <= 5]
            if frames:
                self.frames = frames
                self.incident = dict(seq=event['seq'], time=event['time'], reason=event['reason'],
                                     stamp=stamp, closed=False)

    def snapshot(self):
        with self.lock:
            if not self.enabled or not self.incident:
                return None
            return dict(self.incident), list(self.frames)

    def count(self):
        with self.lock:
            return len(self.frames)


@dataclass
class Pending:
    move: str
    seq: int
    start: float
    bg: bool
    attempts: int = 1
    clear: int = 0
    seen: int = 0
    warned: bool = False
    operation: object = None


class HoldWatch:
    """Recheck a quiet player while the rest of the battle keeps moving.

    A posted button-down does not confirm the game accepted the hold.
    Require new motion for every retry, even during a single long stall.
    """
    QUIET_FOR = 2.4
    RETRY_INTERVAL = 8.

    def __init__(self):
        self.next_retry = 0.
        self.changes = deque(maxlen=3)
        self.reset()

    def reset(self):
        # Keep the cooldown across HUD loss, defense and focus handoffs.
        self.last = self.reference = None
        self.changes.clear()
        self.moving = 0
        self.check_mode_at = 0.
        self.reported = False
        self.status = '等待长按'

    def observe(self, img, stamp):
        if self.last is not None:
            if not 0 < stamp - self.last <= .45:
                self.reset()
            elif stamp - self.last < .14:
                return None
        # Compare with the start of the quiet interval, not just the last frame.
        center = img[196:420:8, 448:832:8].copy()
        sides = img[120:520:10, 240:1040:10][:, np.r_[0:16, 64:80]].copy()
        if self.last is None:
            self.start = stamp
            self.reference = center
            self.status = '长按中，等待画面'
        elif np.mean(cv2.absdiff(center, self.reference)) >= 3.:
            self.moving += 1
            self.start = stamp
            self.reference = center
            self.changes.clear()
            if self.moving >= 3:
                self.reported = False
                self.status = '长按中，角色区域有变化'
        else:
            self.moving = 0
            if np.mean(cv2.absdiff(sides, self.sides)) >= 2.:
                self.changes.append(stamp)
        self.last, self.sides = stamp, sides
        if stamp-self.start < self.QUIET_FOR:
            return None
        # An earlier warning suppresses duplicate logs, never later checks.
        if len(self.changes) < 3 or stamp-self.changes[0] > self.QUIET_FOR:
            if self.reported:
                return None
            self.reported = True
            self.status = '画面变化不足，未补按'
            return 'scene_still'
        if self.changes[-1] != stamp or stamp < max(self.next_retry, self.check_mode_at):
            return None
        self.status = '角色区域静止，普攻未确认'
        if simple_hud_state(img) is not True:
            self.check_mode_at = stamp + .45
            if self.reported:
                return None
            self.reported = True
            return 'hold_uncertain'
        self.next_retry = stamp + self.RETRY_INTERVAL
        self.changes.clear()
        self.reported = False
        self.start, self.reference = stamp, center
        return 'retry_hold'


class HoldTrace:
    """Group an actual hold and its automatic button-down refreshes.

    The regular keep-alive returns True without posting anything. Track
    transitions and the dispatcher's refresh counter, never its tick count.
    """
    def __init__(self):
        self.op = self.candidate = self.reference = None
        self.next_report = 0.

    def link(self):
        return self.op.link() if self.op else {}

    def stop(self, reason):
        if self.candidate:self.candidate.finish(reason)
        if self.op:self.op.finish(reason)
        self.__init__()

    def before(self, attack, bg, stamp, *, retry=False, reacting=False, waiting=False):
        self.refreshes = getattr(attack,'refreshes',0)
        self.was_active = bool(attack.held or attack.posted)
        if reacting:
            self.stop('interrupted')
            return
        if waiting or (isinstance(attack.defend_until,(int,float)) and stamp<attack.defend_until):return
        if (attack.held or attack.posted) and not (retry or attack.defend_until):return
        if not retry and not attack.defend_until and not getattr(attack,'hits',0) and not getattr(attack,'resume_target',None):
            return
        if not retry and stamp<self.next_report:return
        reason = 'hold_retry' if retry else 'hold_resume' if attack.defend_until else 'battle_confirmed'
        self.candidate = UiOperation('combat','hold',reason,bg,
                                     retry_of=self.op.op_id if self.op and retry else None)

    def after(self, attack, holding, img, bg, stamp):
        candidate,self.candidate = self.candidate,None
        if not holding:
            if candidate:
                candidate.delivered(False,None)
                self.next_report = stamp+1.
            return
        if candidate is None and self.op and not self.op.closed:
            if type(self.refreshes) is int and getattr(attack,'refreshes',0)>self.refreshes:self.op.reposts+=1
            return
        if not candidate:
            # A watchdog handoff can re-arm inside update(). Only an actual
            # transition into a new hold can supply a missing decision.
            if self.was_active or not (attack.posted or attack.held):return
            candidate=UiOperation('combat','hold','battle_confirmed',bg)
        if self.op:self.op.finish('unconfirmed')
        self.op=candidate
        self.op.dispatch('sent')
        self.start=self.last=stamp
        self.reference=self.sample(img)
        self.changes=self.samples=0
        self.next_report=0.

    @staticmethod
    def sample(img):
        if isinstance(img,np.ndarray) and img.shape[:2]==(720,1280):
            return img[196:420:12,448:832:12].copy()

    def observe(self, img, stamp):
        if not self.op or self.op.closed or stamp-self.last<.12:return
        self.last=stamp
        sample=self.sample(img)
        if sample is not None and self.reference is not None:
            self.samples+=1
            if cv2.absdiff(self.reference,sample).mean()>=3.:self.changes+=1
        # Allow all three automatic refreshes to join this single operation.
        if stamp-self.start>1.25 and self.changes>=2:self.op.finish('player_change')
        elif stamp-self.start>=3.:
            self.op.finish('visual_still' if self.samples>=3 and not self.changes else 'no_measurement')
        if self.op.closed:self.reference=None


class CombatHealth:
    """Worker-owned decisions. The UI reads only the published value."""
    def __init__(self, journal, clips, notify):
        self.journal = journal
        self.clips = clips
        self.notify = notify
        self.hold = HoldWatch()
        self.holds = HoldTrace()
        self.pending = None
        self.last = None
        self.route = None
        self.feedback = '等待提示'
        self.published = {}
        self.last_notice = -100.
        self.pause('等待战斗')

    def publish(self, attack):
        self.published = dict(background=self.route, defense=self.feedback, attack=attack,
                              updated=time.monotonic())

    def snapshot(self):
        row = self.published.copy()
        if row['background'] is not None and time.monotonic()-row['updated'] > 1.:
            row.update(attack='等待新帧', defense='暂停复核')
        row.pop('updated')
        return row

    def pause(self, reason, *, cut=True):
        self.holds.stop('interrupted')
        if self.pending:
            self.finish('interrupted', self.last)
        if cut:
            self.clips.cut()
        self.route = self.last = None
        self.hold.reset()
        self.feedback = '等待提示'
        self.publish(reason)

    def lost_capture(self, stamp):
        if self.last is not None:
            row = self.journal.add('attack_feedback', background=self.route, reason='capture_lost',**self.holds.link())
            self.clips.trigger(row, stamp)
        self.holds.stop('unavailable')
        if self.pending and self.pending.operation:self.pending.operation.finish('unavailable')
        self.pause('等待新画面')

    def warn(self, row, stamp, message):
        self.clips.trigger(row, stamp)
        if stamp - self.last_notice >= 3:
            self.last_notice = stamp
            self.notify(('后台' if self.route else '前台') + ' · ' + message)

    def finish(self, reason, stamp):
        p = self.pending
        self.pending = None
        self.feedback = {
            'cleared': '连续两帧未见提示', 'changed': '提示已切换',
            'persistent': '提示持续，效果未确认', 'interrupted': '复核中断',
            'rearmed': '已出现新提示', 'uncertain': '提示不稳定，效果未确认'
        }[reason]
        if p.operation:
            p.operation.finish({'cleared':'prompt_cleared','persistent':'prompt_persistent',
                                'changed':'prompt_changed','rearmed':'prompt_rearmed',
                                'interrupted':'interrupted','uncertain':'unconfirmed'}[reason])
        row = self.journal.add('defense_feedback', move=p.move, input_seq=p.seq,
                               background=p.bg, attempts=p.attempts, reason=reason,
                               elapsed_ms=round(1000 * max(0., stamp-p.start)),
                               **(p.operation.link() if p.operation else {}))
        if reason in ('persistent', 'uncertain'):
            self.warn(row, stamp, self.feedback)
            p.warned = True
            self.pending = p

    def observe(self, img, stamp, bg, cue, decision, *, check_hold=False):
        if self.last is not None and (self.route != bg or not 0 < stamp-self.last <= .45):
            self.pause('重新确认战斗', cut=False)
        self.route, self.last = bg, stamp
        self.holds.observe(img,stamp)
        self.clips.sample(img, stamp, bg, force=decision in ('first','repeat'))
        p = self.pending
        if not p and decision == 'latched' and cue:
            self.feedback = '原提示仍在，不重复发送'
        elif not p and not cue and self.feedback == '原提示仍在，不重复发送':
            self.feedback = '等待提示'
        if p:
            if cue and cue != p.move:
                self.finish('changed', stamp)
            elif cue and decision == 'first':
                self.finish('rearmed', stamp)
            else:
                p.clear = 0 if cue else p.clear + 1
                p.seen += int(bool(cue))
                if p.clear >= 2:
                    self.finish('cleared', stamp)
                elif not p.warned and stamp-p.start >= .9:
                    self.finish('persistent' if p.seen >= 3 and cue else 'uncertain', stamp)
        if not check_hold or cue or self.pending:
            self.hold.reset()
            self.publish('防御中' if cue or self.pending else '等待长按')
            return False
        reason = self.hold.observe(img, stamp)
        self.publish(self.hold.status)
        if reason:
            if self.holds.op:self.holds.op.finish('no_response' if reason=='retry_hold' else reason)
            row = self.journal.add('attack_feedback', background=bg, reason=reason,**self.holds.link())
            self.warn(row, stamp, self.hold.status)
        return reason == 'retry_hold'

    def dispatched(self, row, stamp, decision, operation=None):
        if row['result'] != 'sent':
            self.feedback = '未发送' if row['result']=='not_sent' else '投递结果未知'
        elif decision in ('first','repeat'):
            if decision == 'repeat' and self.pending and self.pending.move == row['move']:
                if self.pending.operation:self.pending.operation.finish('prompt_persistent')
                self.pending.attempts += 1
            else:
                if self.pending and self.pending.operation:self.pending.operation.finish('interrupted')
                self.pending = Pending(row['move'], row['seq'], stamp, row['background'])
            self.pending.operation=operation
            self.feedback = '已投递，等待画面' if row['background'] else '已发送，等待画面'
            if self.pending.warned:
                self.feedback = '提示持续，已补按，效果未确认'
        else:
            if operation:operation.finish('no_measurement')
            self.feedback = '已发送，无按键提示可复核'
        self.publish('防御中')

    def held(self, holding, retry=False):
        if retry:
            self.hold.status = '普攻已重新投递' if holding else '补按未发送'
            self.journal.add('attack_feedback', background=True,
                             reason='reposted' if holding else 'retry_refused',**self.holds.link())
        if self.pending:
            self.publish('普攻已重新按下' if holding else '防御中')
        elif not holding:
            self.publish('等待长按')
        else:
            self.publish('已按下普攻' if self.hold.last is None else self.hold.status)
