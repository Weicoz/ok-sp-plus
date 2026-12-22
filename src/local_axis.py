"""Data-only custom axis. JSON steps are validated, never executed as code."""
from rotation_trial import ObservedRotation


ACTIONS = ('E', 'Q', 'tap', 'basic')
TOP_KEYS = {'version', 'steps'}
STEP_KEYS = {'role', 'action', 'duration_ms'}


def _valid_roster(roster):
    return (type(roster) is tuple and len(roster) == 4
            and all(type(rid) is str and rid for rid in roster)
            and len(set(roster)) == 4)


def parse_axis(data, roster):
    """Validate decoded JSON against the whitelist and build a LocalAxis."""
    if not _valid_roster(roster):
        raise ValueError('自定义轴需要四个不同的角色 id')
    if type(data) is not dict or set(data) != TOP_KEYS:
        raise ValueError('自定义轴只能包含 version 和 steps')
    if type(data['version']) is not int or data['version'] != 1:
        raise ValueError('自定义轴版本必须为 1')
    steps = data['steps']
    if type(steps) is not list or not 1 <= len(steps) <= 64:
        raise ValueError('steps 必须包含 1 到 64 条')
    for step in steps:
        if type(step) is not dict or set(step) != STEP_KEYS:
            raise ValueError('每条步骤必须且只能包含 role、action、duration_ms')
        role, action, duration = step['role'], step['action'], step['duration_ms']
        if type(role) is not str or role not in roster:
            raise ValueError('步骤角色不在编队中')
        if type(action) is not str or action not in ACTIONS:
            raise ValueError('步骤动作不在白名单中')
        if type(duration) is not int or not 200 <= duration <= 8000:
            raise ValueError('duration_ms 必须是 200 到 8000 的整数')
    return LocalAxis(roster, steps)


class LocalAxis(ObservedRotation):
    """A finite looping list of role/action/duration steps."""
    def __init__(self, roster, steps):
        super().__init__()
        self.roster = tuple(roster)
        self.slots = {rid: i for i, rid in enumerate(self.roster, 1)}
        self.steps = tuple(
            (s['role'], s['action'], s['duration_ms']) if isinstance(s, dict)
            else (s[0], s[1], s[2]) for s in steps)
        self.step = 0
        self.rounds = 0
        self.lit = None
        self.visit = None
        self.exhausted = set()
        self.tap_next = None

    def skip_exhausted(self, now):
        self.exhausted.add(self.target)
        self.target = None
        self.interrupt(now)
        self._advance(now)

    def _advance(self, now):
        for _ in self.steps:
            self.step += 1
            if self.step == len(self.steps):
                self.step = 0
                self.rounds += 1
            if self.slots[self.steps[self.step][0]] not in self.exhausted:
                break
        else:
            self.fallback = True
        self.entered = now
        self.tried.clear()
        self.lit = None
        self.tap_next = None
        role, action, duration_ms = self.steps[self.step]
        return self.slots[role], action, duration_ms

    def sent(self, now, key):
        role, action, _ = self.steps[self.step]
        if key != action:
            return
        if action == 'tap':
            self._advance(now)
            if self.steps[self.step][1] == 'tap':
                self.tap_next = now + self.steps[self.step][2] / 1000
            return
        self._advance(now)
        if action in ('E', 'Q'):
            self.spent.add((self.slots[role], action))

    def decide(self, now, slot, e_visible, q_visible):
        visit = (slot, self.entered)
        if visit != self.visit:
            self.visit = visit
            self.lit = None
        role, action, duration_ms = self.steps[self.step]
        target = self.slots[role]
        if slot != target:
            self.lit = None
            self.reason = '切换目标角色'
            return str(target)
        stay = duration_ms / 1000
        deadline = stay + self.recovery(0, stay)
        if action == 'tap' and self.tap_next is not None and now >= self.tap_next:
            self.reason = '点按'
            return 'tap'
        if now - self.entered >= deadline:
            self.reason = '本步超时，跳过'
            target, _, _ = self._advance(now)
            return str(target) if target != slot else None
        if action == 'basic':
            self.reason = '普攻'
            return None
        if action == 'tap':
            if self.tap_next is not None:
                self.reason = '等待点按间隔'
                return None
            self.reason = '点按'
            return 'tap'
        if action not in self.skills.get(slot, 'EQ'):
            self.lit = None
            self.reason = '等待技能'
            return None
        visible = e_visible if action == 'E' else q_visible
        key = (slot, action)
        if key in self.spent:
            self.lit = None
            self.reason = '等待技能变暗'
            return None
        if not visible:
            self.lit = None
            self.reason = '等待技能'
            return None
        marker = (self.step, slot, action)
        if self.lit == marker:
            self.reason = '技能连续两帧可用'
            return action
        self.lit = marker
        self.reason = '技能复核'
        return None
