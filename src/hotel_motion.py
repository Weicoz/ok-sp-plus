"""Short-baseline feedback for hotel navigation. No inputs or game state changes.

All image measurements use the route's 1280 x 720 coordinates. Decisions can be
queried repeatedly. Only record() commits a delivered movement to the model.
"""
from heapq import heappop, heappush
from math import atan, hypot, radians, tan
from typing import NamedTuple

import cv2
import numpy as np

from hotel_optics import Optics, Reading, TurnProfile, scene_jump


class TrackHint(NamedTuple):
    """A single visual leg in 1280 x 720 coordinates, never an input."""
    x: int
    y: int
    confidence: float


class Feedback(NamedTuple):
    """Scene displacement in 1280 x 720 pixels. Yaw is a pinhole estimate.

    Positive yaw looks right. Positive image dx moves scenery to the right.
    The flow_* fields never contain commanded displacement or label offsets.
    """
    dx: float = 0.
    dy: float = 0.
    confidence: float = 0.
    still: bool = False
    progress: bool = False
    stale_turn: bool = False
    stale_side: bool = False
    stale_walk: bool = False
    move: str = ''
    bypass: bool = False
    calibrated: bool = False
    elapsed_ms: float = 0.
    spread: float = 0.
    optical: str = ''
    flow_dx: float = 0.
    flow_dy: float = 0.
    flow_spread: float = 0.
    flow_confidence: float = 0.
    yaw_deg: float | None = None
    invalidated: bool = False
    duration_ms: float = 0.
    coasting: bool = False
    side_direction: str = ''


# Avoid the quest HUD, buff row, compass, hero, combat hotkeys and screen edges.
# Half-size block matching gives a bounded cost even if the client is 4K.
def _view(g):
    return cv2.resize(g, (640, 360), interpolation=cv2.INTER_AREA)


def _motion(before, after, expected):
    """Track small textured regions on BOTH sides. Ignore ambiguous repeats.

    A large yaw can exceed a local optical-flow window. Use the label shift
    as one possible displacement, retaining zero as an independent hypothesis.
    """
    samples = []
    seed = max(-140, min(140, round(expected/2)))
    for x in (68, 152, 488, 572):
        for y in (134, 190, 246):
            patch = before[y-12:y+12, x-16:x+16]
            if cv2.meanStdDev(patch)[1][0, 0] < 6:
                continue
            lo = max(0, x-58+min(0, seed))
            hi = min(640, x+58+max(0, seed))
            scores = cv2.matchTemplate(after[y-26:y+26, lo:hi], patch, cv2.TM_CCOEFF_NORMED)
            _, peak, _, (u, v) = cv2.minMaxLoc(scores)
            if peak < .72:
                continue
            scores[max(0, v-2):v+3, max(0, u-2):u+3] = 0.
            if cv2.minMaxLoc(scores)[1] > peak-.055:
                continue
            dest = lo+u+16
            if 194 < dest < 446:  # an avatar animation is not camera motion
                continue
            samples.append((x, (dest-x)*2, (v-14)*2))
    sides = []
    for left in (True, False):
        values = [(dx, dy) for x, dx, dy in samples if (x < 320) == left]
        if len(values) < 2:
            return None
        dx, dy = np.median(values, axis=0)
        support = sum(abs(a-dx) <= 10 and abs(b-dy) <= 8 for a, b in values)
        if support < 2 or support*2 <= len(values):
            return None
        sides.append((float(dx), float(dy), support))
    (lx, ly, a), (rx, ry, b) = sides
    return (lx+rx)/2, (ly+ry)/2, float(a+b)/12, rx-lx, ry-ly


def _same_opening(before, after, start, end):
    """Require texture on BOTH sides of a hidden crest at the new position."""
    x, y = (int(p)//2 for p in start)
    u, v = (int(p)//2 for p in end)
    for gap in (-41, 41):
        template = before[y+8:y+26, x+gap-9:x+gap+9]
        area = after[v+2:v+32, u+gap-15:u+gap+15]
        if area.shape != (30, 30) or template.shape != (18, 18) or template.std() < 7:
            return False
        matches = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
        _, peak, _, (i, j) = cv2.minMaxLoc(matches)
        if peak < .79 or max(abs(i-6), abs(j-6)) > 4:
            return False
        matches[i-2:i+3, j-2:j+3] = 0.
        if cv2.minMaxLoc(matches)[1] > peak-.08:
            return False
    return True


def _project(before, after, origin, target, flow):
    """Transport the prior mark by *measured* pan and local expansion.

    The two strip centres are ~840 canvas pixels apart. Differential motion
    divided by that distance estimates a small local scale change. This is
    deliberately bounded to one step; a larger turn needs fresh recognition.
    """
    dx, dy, quality, spread, shear = flow
    if (quality < .40 or abs(shear) > 15 or abs(spread) > 105
            or max(abs(dx), abs(dy), abs(spread)) < 6):
        return
    x, y = origin
    scale = spread/840.
    u = x+dx+scale*(x-640)
    v = y+dy+scale*(y-360)+shear*(x-640)/840.
    if not (175 <= u <= 1105 and 18 <= v <= 385 and abs(u-x) <= 175 and abs(v-y) <= 56):
        return
    confidence = .62+.35*quality
    if target is not None:
        # Strong parallax or a new door of the same type can explain a jump.
        # Never bridge it using the commanded turn or the old walking speed.
        error = hypot(u-target[0], v-target[1])
        if error > 24 or (target[0]-x)*(u-x)+(target[1]-y)*(v-y) <= 0:
            return
        confidence -= error/200.
        u, v = .35*u+.65*target[0], .35*v+.65*target[1]
    else:
        if not _same_opening(before, after, origin, (u, v)):
            return
        confidence = min(confidence, .82)
    if confidence >= .7:
        return TrackHint(round(u), round(v), float(confidence))


def door_lane(x, aim=525):
    """A marker within half a 72 px lateral step stays in the centre lane."""
    return 0 if x is None else max(-2, min(2, round((x-aim)/72)))


def _route_side(offset, preferred, obstacles, near):
    """First lateral step of a short detour in local step units, not metres.

    Start facing a blocked approach. Keep the final lane open in front of
    the doorway, with an extra step for the door leaf. Discard the rest of
    the path after this decision: the route must observe the exit again.
    """
    front = 5 if near else 4
    target = (offset, front)
    origin = (0, 0)
    cost = {origin: 0.}
    queue = [(0., 0., origin, 0)]
    # All nodes lie on a 9 x 6 grid. Ties prefer the same side when mirrored.
    while queue:
        _, travel, node, side = heappop(queue)
        if travel > cost[node]:
            continue
        if node == target:
            return side
        x, y = node
        for dx, dy in ((-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)):
            i, j = step = x+dx, y+dy
            if abs(i) > 4 or j > front or (not side and dy):
                continue
            if i == 0 and 0 < j <= (2 if near else 1):
                continue
            # Approach the last part squarely. The planner only selects the
            # side; normal, freshly verified alignment controls actual entry.
            if j == front and (dx or i != offset):
                continue
            first = side or dx
            penalty = .25 if not side and first != preferred else 0.
            for age, (ox, oy) in enumerate(reversed(obstacles)):
                penalty += max(0., 3.-abs(i-ox)-abs(j-oy))*(.25**age)
            value = travel+hypot(dx, dy)+penalty
            if value >= cost.get(step, float('inf')):
                continue
            cost[step] = value
            heappush(queue, (value+hypot(i-offset, j-front), value, step, first))
    return preferred


class DoorMotion:
    """Frame pair and calibration for a single target. Keep retries room-local."""
    def __init__(self):
        self._room = None
        self._configuration = None
        self._optics = Optics()
        self._profile = TurnProfile(None, '', None)
        self.reset()

    def configure(self, config_dir, *, window=None, profile='', fov_deg=None):
        key = config_dir, window, profile, fov_deg
        if key != self._configuration:
            initial = self._configuration is None
            self._configuration = key
            self._optics = Optics(fov_deg)
            self._profile = TurnProfile(config_dir, profile,
                                        self._optics.fov if self._optics.fov == fov_deg else None)
            self.reset(keep_failures=initial)

    @property
    def fov_deg(self):
        """Horizontal field of view used by the projection (default model 90°)."""
        return self._optics.fov

    def reset(self, keep_failures=False):
        if not keep_failures:
            self._room = None
            self._obstacles = []
        self._key = self._frame = self._sent = self._marker = None
        self._seen_at = None
        self._gain = None
        self._relative = None
        self._calibrated_at = None
        self._last_side = None
        self._tracked = False
        self._coast = None

    def failures(self):
        """Copy only the attempted bypasses, not any old image or direction."""
        return tuple(self._obstacles)

    def restore_failures(self, room, failures):
        self.reset()
        self._room = room
        self._obstacles = list(failures[-3:])

    def relative(self, now):
        """Last observation projected onto the current frame, for alignment only."""
        if self._relative is not None:
            recorded, hint, _, _ = self._relative
            if 0 <= now-recorded <= .8:
                return hint
            self._relative = None

    def _retain(self, old, gap, now):
        """Bridge at most one missing mark without refreshing its deadline."""
        if self._relative is None:
            return
        at, hint, kind, hidden = self._relative
        self._relative = None
        if (not self._marker or not 0 < gap <= .8 or now-at > .8 or self._marker[0] != kind
                or abs(self._marker[1]-hint.x) > 12 or abs(self._marker[2]-hint.y) > 12
                or cv2.absdiff(old, self._frame).mean() > 5):
            return
        if hidden and not _same_opening(old, self._frame, hint[:2], self._marker[1:]):
            return
        self._relative = at, hint, kind, False

    def record(self, move, now, point=None, name='', *, duration_ms=0.):
        """The command point is the actual sent point, including turn scaling."""
        self._relative = None
        self._sent = None
        self._coast = None
        name = name or ''
        if (name == 'bypass' or name.startswith('sidestep_') and
                not name.startswith('sidestep_table_')) and move in ('left', 'right'):
            self.block(move)
        if move not in ('turn_left', 'turn_right', 'walk', 'back', 'left', 'right'):
            self.reset(keep_failures=True)
            return
        if self._frame is not None and 0 <= now-self._seen_at <= 2.:
            timed = (type(duration_ms) in (int, float) and
                     10 <= duration_ms <= min(1500., (now-self._seen_at)*1000+50))
            duration = float(duration_ms) if timed and name not in (
                'reframe','reframe_back','leaf_diagonal','grapple_shift') else 0.
            self._sent = move, now, point, name, duration

    def _glide(self, old, now, gap, mx, my, tail):
        """Residual motion needs the same visible marker and bilateral geometry."""
        move, release, duration, amplitude = tail
        side = move in ('left','right')
        if not (.065 <= gap <= .50 and 0 < now-release <= .85):
            return
        if side:
            if not (2 <= abs(mx) <= 64 and (mx > 0) == (move == 'left') and abs(my) <= 10):
                return
        elif not (2 <= abs(my) <= 32 and (my < 0) == (move == 'walk') and abs(mx) <= 25):
            return
        flow = self._optics.glide(old, self._frame, now)
        if not flow.source or flow.confidence < .8 or flow.yaw_deg is not None:
            return
        dx, dy, spread = flow.dx, flow.dy, flow.spread
        if side:
            if (not 3 <= abs(dx) <= min(76, .85*amplitude)
                    or dx*mx <= 0 or not .15 <= mx/dx <= 1.65
                    or abs(dy) > 10 or abs(spread) > max(8, abs(dx)*.42)):
                return
        elif (not 5 <= abs(spread) <= min(95, .70*amplitude)
              or spread*my >= 0 or abs(dx) > max(6, .35*abs(spread)) or abs(dy) > 16):
            return
        # No move/progress flags. The route must not account for another
        # key, bypass, or advance merely because this frame still moved.
        return Feedback(optical=flow.source, flow_dx=dx, flow_dy=dy, flow_spread=spread,
                        flow_confidence=flow.confidence, duration_ms=duration,
                        coasting=True, elapsed_ms=(now-release)*1000)

    def observe(self, g, now, *, background, room, kind='', point=None, size=None, window=None):
        """Only compare frames bracketing confirmed input in the same room."""
        if g is None or room is None or g.ndim != 2 or not g.size or g.dtype != np.uint8:
            self.reset(keep_failures=True)
            return Feedback(invalidated=True)
        configured = self._configuration[1] if self._configuration else None
        if window is None:
            window = configured
        key = (bool(background), tuple(size or g.shape[:2]), tuple(g.shape[:2]), window)
        interrupted = self._key is not None and (key != self._key or room != self._room or
                                                  not 0 < now-self._seen_at <= 2.)
        if self._key and key != self._key:
            self._profile.reset()
        if room != self._room:
            self.reset()
            self._room = room
        if self._key != key or interrupted:
            self.reset(keep_failures=True)
        self._key = key
        old, old_marker, sent = self._frame, self._marker, self._sent
        gap = now-self._seen_at if self._seen_at is not None else 0.
        self._frame, self._seen_at, self._sent = _view(g), now, None
        self._marker = (kind, *point) if kind and point is not None else None
        same = bool(old_marker and self._marker and old_marker[0] == kind)
        if not same or (self._calibrated_at is not None and now-self._calibrated_at > 4.):
            self._gain = None
        mx = point[0]-old_marker[1] if same else 0.
        my = point[1]-old_marker[2] if same else 0.
        self._retain(old, gap, now)
        tail, self._coast = self._coast, None
        if not sent or not .035 <= now-sent[1] <= 2.:
            if not sent and same and background and tail:
                residual = self._glide(old, now, gap, mx, my, tail)
                if residual is not None:
                    return residual
            changed = old is not None and scene_jump(old, self._frame)
            if sent or changed or abs(mx) > 48 or abs(my) > 40:
                self._gain = None
            return Feedback(invalidated=interrupted or changed)
        move, _, command, name, duration = sent
        turning = move in ('turn_right', 'turn_left')
        flow = _motion(old, self._frame, mx if turning else 0.)
        quiet = flow is not None and max(abs(flow[i]) for i in (0, 1, 3, 4)) <= 4
        wide = flow is None or max(abs(flow[0]), abs(flow[3])) >= 48
        approach = (background and move == 'walk' and same and abs(mx)<80 and -95<=my<=-6
                    and duration>=400 and gap<=2. and flow is None)
        optical = self._optics.measure(old, self._frame, now, turn=turning,
                                       quiet=quiet, wide=wide, approach=approach)
        if optical.source and flow is not None:
            # The legacy block matcher can find a repeated decoration.
            # Never promote a contradiction to trusted optical odometry.
            if (abs(flow[0]-optical.dx) > max(10., .32*abs(optical.dx))
                    or abs(flow[1]-optical.dy) > 13 or abs(flow[3]-optical.spread) > 28):
                optical = Reading()
        elif optical.source and max(abs(optical.dx), abs(optical.dy), abs(optical.spread)) > 4:
            flow = (optical.dx, optical.dy, optical.confidence, optical.spread, optical.shear)
        self._tracked = flow is not None
        if flow is None:
            if turning:
                self._gain = None
            # Unequal depth parallax may prove a shift without quantifying
            # it. Only a fresh background reframe can use this sign alone.
            direction=(move if background and name=='reframe' and not kind and not old_marker
                       and move in ('left','right') and move==optical.side_direction
                       and 0<gap<=1.5 else '')
            # Preserve the delivered action for diagnostics, but keep all
            # motion fields empty when the two pictures cannot be matched.
            return Feedback(move=move, elapsed_ms=(now-sent[1])*1000, duration_ms=duration,
                            side_direction=direction,
                            invalidated=not direction and scene_jump(old, self._frame))
        dx, dy, confidence, spread, shear = flow
        still = max(abs(dx), abs(dy), abs(spread), abs(shear)) <= 4
        if (background and not still and old_marker and 0 < gap <= 1.5
                and (same or (not kind and point is None))):
            hint = _project(old, self._frame, old_marker[1:], point, flow)
            if hint:
                self._relative = now, hint, old_marker[0], point is None
        progress = bool(same and move == 'walk' and not still and
                        abs(mx) < 80 and -95 <= my <= -6 and spread >= 8)
        stale = bool(turning and still and (not same or (abs(mx) <= 4 and abs(my) <= 4)))
        stale_side = bool(move in ('left', 'right') and still and
                          (not same or (abs(mx) <= 4 and abs(my) <= 4)))
        if turning and same and not still and command is not None and (not name or name == kind):
            error = command[0]-640
            observed = abs(mx)
            if optical.yaw_deg is None:
                agrees = (abs(dx-mx) <= max(8., abs(mx)*.35) and
                          abs(spread) <= max(12., abs(mx)*.4))
            else:
                # A pinhole yaw shifts peripheral features more than the
                # centre. Check the actual before/after door bearing, then
                # express gain as displacement at the optical axis.
                f = 640/tan(radians(self._optics.fov)/2)
                yaw = radians(optical.yaw_deg)
                theta = atan((old_marker[1]-640)/f)
                expected = f*tan(theta-yaw)+640
                agrees = (abs(expected-point[0]) <= max(6., abs(mx)*.22)
                          and yaw*error > 0)
                observed = abs(f*tan(yaw))
            # Marker and scenery must agree on direction and displacement.
            # Crossing from one door to another of the same type must not teach
            # a high sensitivity. Very small corrections are mostly quantization.
            if ((error > 0) == (move == 'turn_right') and
                    abs(error) >= 12 and abs(mx) >= 8 and mx*error < 0 and dx*mx > 0
                    and agrees and abs(my) <= 28 and abs(dy) <= 15):
                # actions.py limits the background delta to 29% of client
                # width and the foreground delta to 730 units on a 2x canvas.
                measured = observed/min(abs(error), 206 if background else 203)
                if .18 <= measured <= 4:
                    if (optical.yaw_deg is not None and optical.confidence >= .8 and
                            window == configured and size and gap <= 1.5):
                        self._profile.select(background, tuple(size), window)
                        measured = self._profile.confirm(measured, now)
                    self._gain = measured if self._gain is None else .6*self._gain+.4*measured
                    self._calibrated_at = now
                else:
                    self._gain = None
            else:
                self._gain = None
        elif turning:
            self._gain = None
        if progress:
            self._obstacles = self._obstacles[1:]
        if (background and duration and not turning and not still and same
                and optical.source and optical.confidence >= .8 and optical.yaw_deg is None
                and now-sent[1] < .76):
            side = move in ('left','right')
            if ((side and mx*optical.dx > 0 and abs(mx) >= 4 and abs(my) <= 20)
                    or progress or move == 'back' and my >= 4 and optical.spread <= -8):
                self._coast = move, sent[1], duration, abs(optical.dx if side else optical.spread)
        return Feedback(dx, dy, confidence, still, progress, stale, stale_side,
                        stale_walk=move == 'walk' and still, move=move,
                        bypass=name == 'bypass' or name.startswith('sidestep_'),
                        calibrated=self._gain is not None and self._calibrated_at == now,
                        elapsed_ms=(now-sent[1])*1000, spread=spread,
                        optical=optical.source, flow_dx=optical.dx, flow_dy=optical.dy,
                        flow_spread=optical.spread, flow_confidence=optical.confidence,
                        yaw_deg=optical.yaw_deg, duration_ms=duration)

    def turn_point(self, point, aim=640):
        """Keep direction, limit change, and leave room for a new observation."""
        if self._gain is None or self._marker is None:
            return point
        x, y = point
        factor = max(.38, min(1.35, .78/self._gain))
        return max(1, min(1279, aim+round((x-aim)*factor))), y

    def block(self, side=None):
        """A delivered bypass is only penalized if another bypass is requested."""
        side = side or self._last_side
        if side in ('left', 'right'):
            self._last_side = side
            self._obstacles.append((-1 if side == 'left' else 1, 1))
            self._obstacles = self._obstacles[-3:]

    def bypass(self, x=None, aim=525, preferred='right', *, near=False, repeat=False):
        if repeat and self._last_side:
            return self._last_side
        if not self._tracked and not self._obstacles:
            return preferred
        offset = door_lane(x, aim) if self._tracked else 0
        direction = -1 if preferred == 'left' else 1
        return 'left' if _route_side(offset, direction, self._obstacles, near) < 0 else 'right'
