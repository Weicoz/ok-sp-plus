"""Local HUD measurements and optional free-order combat policy."""
from functools import lru_cache

import numpy as np

from project_paths import ASSETS
from rotation_trial import CINDERELLA, ObservedRotation, burst_taps


@lru_cache(maxsize=1)
def _digits():
    with np.load(ASSETS / 'skill_cd.npz', allow_pickle=False) as bank:
        return bank['digits'], bank['features']


def read_seconds(patch):
    """White HUD countdown in a centered 36 x 18 crop. Reject partial labels."""
    if patch.shape != (18, 36, 3):
        return None
    mask = patch.min(axis=2).astype(np.float32)
    # During the ultimate animation the three digits shift 3 px left.
    # Try the full label first: its last two digits alone also match 8.0.
    for dot, starts in ((21, (5, 12, 24)), (18, (2, 9, 21)), (17, (9, 20))):
        if (mask[11:14, dot:dot+2].max() < 160 or
                mask[12, dot:dot+2].mean() - mask[5:10, dot:dot+2].mean() < 55):
            continue
        labels, bank = _digits()
        total = 0
        for x in starts:
            v = mask[3:14, x:x+8].flatten()
            if v.max() < 175 or np.ptp(v) < 70:
                break
            v -= v.mean()
            scores = bank @ v / np.linalg.norm(v)
            best = scores.argmax()
            digit = int(labels[best])
            if scores[best] < .76 or scores[best] - scores[labels != digit].max() < .04:
                break
            total = total * 10 + digit
        else:
            if 0 < total <= 600 and (len(starts) == 2 or total >= 100):
                return total / 10
    return None


class SkillState:
    """Keep observed cooldowns separate from estimated Q buff windows."""
    def __init__(self, roster, buffs):
        self.duration = {i: buffs.get(rid, 0) for i, rid in enumerate(roster, 1)}
        self.pending = {}
        self.ends = {}
        self.buffs = {}
        self.icons = {}

    def record_icons(self, slot, now, e, q):
        for key, lit in (('E', e), ('Q', q)):
            self.icons[slot, key] = now, bool(lit)

    def icon(self, slot, key, now):
        when, lit = self.icons.get((slot, key), (-10., None))
        return lit if 0 <= now - when <= 4. else None

    def observe(self, img, slot, now):
        if img is None:
            return
        for key, x, y in (('E', 1202, 589), ('Q', 1130, 651)):
            sec = read_seconds(img[y-9:y+9, x-18:x+18])
            pair = slot, key
            last = self.pending.pop(pair, None)
            if sec is None:
                continue
            if last and 0 < now-last[0] <= .35 and abs(last[1] - now - sec) <= .25:
                self.ends[pair] = now + sec
            self.pending[pair] = now, now + sec

    def confirm_q(self, slot, stamp):
        if self.duration.get(slot):
            self.buffs[slot] = stamp + self.duration[slot]

    def ready(self, slot, key, now):
        pair = slot, key
        end = self.ends.get(pair, 0)
        if end > now:
            return False
        # Off-field unknowns can be inspected, never cast without a live icon.
        when, lit = self.icons.get(pair, (-10., None))
        return (end > 0 and when < end) or self.icon(slot, key, now) is not False

    def summary(self, slot, now):
        def remaining(key):
            end = self.ends.get((slot, key), 0)
            return round(end-now, 1) if end > now else None
        return dict(cd_e=remaining('E'), cd_q=remaining('Q'),
                    buff={i: round(t-now, 1) for i,t in self.buffs.items() if t > now})


class AdaptiveRotation(ObservedRotation):
    """Rank each role by its best action. Always confirm the active skill again."""
    def __init__(self, state):
        super().__init__()
        self.state = state
        self.step = self.rounds = 0
        self.visited = set()
        self.exhausted = set()
        self.next_cast = 0.
        self.carry = None
        self.support = {}
        self.knight = None
        self.burst_start = self.blackout = self.cast_at = None
        self.taps = 0
        self.next_tap = 0.
        self.last_switch = -10.
        self.last_visit = {}
        self.probes = 0
        self.dark_slot = None
        self.dark_taps = 0
        self.opening_setup = False

    def configure(self, roster, plan):
        if sorted(roster) == sorted(CINDERELLA):
            self.carry = roster.index(CINDERELLA[0]) + 1
            self.knight = roster.index(CINDERELLA[3]) + 1
            self.support = {i: int(rid != CINDERELLA[0])
                            for i, rid in enumerate(roster, 1)}
        else:
            self.carry = None
            self.support = {i: 0 for i in range(1, len(roster) + 1)}
        return super().configure(roster, plan)

    def hud_lost(self, now):
        if (self.cast_at is not None and self.blackout is None
                and 0 <= now-self.cast_at <= 1.2):
            self.blackout = now

    def hud_returned(self, now):
        if self.blackout is not None:
            self.burst_start += min(4., max(0., now-max(self.blackout, self.burst_start+.4)))
            self.blackout = self.cast_at = None

    def score(self, slot, key, now):
        if key not in self.skills[slot] or not self.state.ready(slot, key, now):
            return 0
        if key == 'Q':
            if (slot, key) in self.spent or self.state.buffs.get(slot, 0) > now + .5:
                return 0
            return 4 if self.state.duration[slot] else 3
        return 2

    def best_action(self, slot, now):
        return max((self.score(slot, k, now)
                    for k in self.skills.get(slot, '')), default=0)

    def priority(self, slot, now, origin):
        # A fresh lit action is stronger evidence than an unobserved icon.
        def value(key):
            score = self.score(slot, key, now)
            return score + int(bool(score and self.state.icon(slot, key, now)))
        weight = max(map(value, self.skills[slot]), default=0)
        if not weight:
            return 0, 0, 0
        available = set(self.skills) - self.exhausted
        if self.carry in available:
            last_carry = self.last_visit.get(self.carry, -1.)
            setup = {i for i in available if self.last_visit.get(i, -1.) > last_carry}
            if slot == self.carry:
                # Bring the carry back after setup, not between two unvisited supports.
                remaining = available - setup - {self.carry}
                ready_support = any(self.best_action(i, now) for i in remaining)
                weight += -2 if ready_support else 3
            elif slot == self.knight and origin == self.carry and self.opening_setup:
                weight += 2
        if slot in self.visited:
            weight -= 2
        return max(1, weight), -self.last_visit.get(slot, -1.), -((slot-origin) % 4)

    def sent(self, now, key):
        if key == 'tap':
            self.taps += 1
            self.next_tap = now + .28
        if key in ('E', 'Q'):
            self.probes = 0
            self.dark_slot = None
            self.dark_taps = 0
            if key == 'Q':
                self.spent.add((self.slot, key))
                if self.slot == self.carry:
                    self.burst_start = self.cast_at = now
                    self.blackout = None
                    self.taps = 0
                    self.next_tap = now
            self.tried.add(key)
            self.next_cast = now + .85
            self.lit = None

    def skip_exhausted(self, now):
        if not self.target:
            return
        self.exhausted.add(self.target)
        self.target = None
        self.step += 1
        self.reason = '跳过力竭角色'
        self.interrupt(now)

    def _stay(self, now, slot, reason):
        if slot != self.dark_slot:
            self.dark_slot = slot
            self.dark_taps = 0
        self.reason = reason
        if self.dark_taps < 2 and now >= self.next_tap:
            self.dark_taps += 1
            self.next_tap = now + .28
            return 'tap'
        return

    def decide(self, now, slot, e_visible, q_visible):
        if now < self.next_cast:
            self.reason = '技能后摇，等待'
            return 'idle'
        protected = (self.burst_start is not None and slot == self.carry
                     and now-self.burst_start < 12.5)
        self.opening_setup = (slot == self.carry and self.burst_start is None
                              and not self.visited and now-self.entered < 3.
                              and any(self.best_action(i,now) for i in self.support
                                      if i != slot and i not in self.exhausted))
        if self.opening_setup:
            # Start with the short E, leaving the one-shot Q for the return.
            q_visible = False
        if protected:
            elapsed = now-self.burst_start
            self.taps, target = burst_taps(elapsed, self.taps)
            if self.taps < target:
                self.reason = '灰姑娘爆发连击'
                return 'tap' if now >= self.next_tap else 'idle'
            e_visible = e_visible and elapsed >= 5.
            q_visible = False
        if e_visible or q_visible:
            self.probes = 0
            self.dark_slot = None
            self.dark_taps = 0
        usable = [(self.score(slot, k, now), k) for k, lit in (('E', e_visible), ('Q', q_visible))
                  if lit and k not in self.tried]
        weight, choice = max(usable, default=(0, None))
        previous, self.lit = self.lit, None
        if weight:
            self.lit = slot, choice
            self.reason = '技能就绪，优先级 ' + str(weight)
            return choice if self.lit == previous else 'idle'
        if protected:
            return
        available = set(self.skills) - self.exhausted
        others = available - {slot}
        if not others:
            return self._stay(now, slot, '仅剩当前角色，留场普攻')
        candidates = {i for i in others if self.best_action(i, now)}
        if not candidates:
            return self._stay(now, slot, '技能全暗，留场普攻')
        if now-self.entered < (1.25 if self.fast_support or self.opening_setup else 2.4):
            self.reason = '刚切入，等待技能'
            return
        if now - self.last_switch < .85:
            self.reason = '切人防抖等待'
            return 'idle'
        if self.probes >= 2:
            if now - self.last_switch < 4.:
                return self._stay(now, slot, '暂未见亮，留场普攻')
            self.probes = 0
        self.visited.add(slot)
        self.last_visit[slot] = now
        if not available - self.visited:
            self.visited = {slot}
            self.rounds += 1
        self.step = len(self.visited)
        target = max(candidates, key=lambda i:self.priority(i,now,slot))
        self.probes += 1
        self.last_switch = now
        kind = '辅助铺垫' if self.support.get(target) else '主输出接回' if self.carry else '切换角色'
        self.reason = f'{kind}，最佳动作评分 {self.priority(target, now, slot)[0]}'
        return str(target)
