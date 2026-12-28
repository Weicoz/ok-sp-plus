"""Supplementary evidence for a close hotel doorway, on a 1280 x 720 view.

The room controller owns the target identity and all inputs. A hint locates
a nearby opening for lateral alignment only. It is not permission to walk,
press a key, switch targets or mark a room as complete.
"""
from typing import NamedTuple

import cv2
import numpy as np


class GateHint(NamedTuple):
    x: int
    y: int
    width: int
    confidence: float


def _stationary(a, b):
    # Both outer strips need texture and quiet walls. Exclude the quest text,
    # avatar, central prompts and the skill controls at the edges.
    for x in (12, 246):
        old, current = a[59:119, x:x+46], b[59:119, x:x+46]
        if min(cv2.meanStdDev(t)[1][0, 0] for t in (old, current)) < 5:
            return False
        delta = cv2.absdiff(old, current)
        if delta.mean() > 1.5 or np.mean(delta > 7) > .035:
            return False
    return True


def _mist(a, b, c, centre):
    """A moving, bright band at the foot of the jambs in BOTH frame pairs."""
    # Use only the area clear of the player and the bottom and side HUDs.
    left = max(127, (centre-152)//4)
    right = min(250, (centre+152)//4)
    if right-left < 8:
        return
    a, b, c = (t[102:161, left:right].astype(np.int16) for t in (a, b, c))
    first, last = b-a, c-b
    bright = np.maximum(np.maximum(a, b), c) >= 125
    active = bright & (np.abs(last) >= 5)
    prev = bright & (np.abs(first) >= 5)
    # Permit neighbouring mist pixels, but reject a blinking highlight, a
    # repeated frame and a single flash followed by its exact inverse.
    nearby = cv2.dilate(prev.astype(np.uint8), np.ones((3, 3), np.uint8))
    moving = active & (nearby != 0)
    if moving.sum() < 14 or (moving & (np.abs(c-a) >= 5)).sum() < 8:
        return
    for shift in (first, last):
        if min((bright & (shift >= 5)).sum(), (bright & (shift <= -5)).sum()) < 4:
            return
    # A few stray lights must not widen or shift the band across the frame.
    ys, xs = np.nonzero(moving)
    # nonzero reports rows in increasing order.
    xs.sort()
    trim_x, trim_y = len(xs)*3//100, len(ys)//20
    x0, x1 = xs[trim_x], xs[-trim_x-1]
    y0, y1 = ys[trim_y], ys[-trim_y-1]
    if not (5 <= x1-x0 <= 55 and 3 <= y1-y0 <= 29):
        return
    return (int((left+x0)*4), int((left+x1+1)*4), int((102+y1)*4),
            min(1., len(xs)/48))


def _opening(g, centre, band):
    # Require two independently visible, tall borders on opposite sides
    # of the last verified label. The mist may end behind the character.
    lo, hi, bottom, coverage = band
    start = centre-156
    edge = np.abs(np.diff(g[150:462, start:centre+157].astype(np.int16), axis=1)) >= 9
    strength = edge.mean(axis=0)
    stable = (strength >= .30) & (edge[:64].mean(axis=0) >= .32)
    columns = np.flatnonzero(stable)+start
    left = columns[(columns < centre-35) & (columns <= lo+8)]
    right = columns[(columns > centre+35) & (columns >= hi-8) & (columns <= hi+22)]
    if not left.size or not right.size:
        return
    l = int(left[np.argmax(strength[left-start])])
    r = int(right[np.argmax(strength[right-start]-.01*abs(right-hi))])
    width, x = r-l, (l+r)//2
    if not 92 <= width <= 266 or abs(x-centre) > 48:
        return
    if max(strength[l-start], strength[r-start]) < .62:
        return
    confidence = .55+.2*coverage+.125*(strength[l-start]+strength[r-start])
    if confidence >= .75:
        return GateHint(x, bottom, width, float(confidence))


class GateEvidence:
    def __init__(self):
        self.reset()

    def reset(self):
        self._key = self._mark = self._time = None
        self._frames = []

    def observe(self, g, now, *, room, background, size=None, target=None, expected=None):
        """Feed a verified target (kind, x, y) or None, never a rejected raw hit.

        A missing mark requires a fresh approach to the same door. Motion,
        too few useful pixels, stale frames or a changed context fail closed.
        """
        if (not background or room is None or g is None or g.shape != (720, 1280)
                or g.dtype != np.uint8):
            self.reset()
            return
        key = room, tuple(size or g.shape)
        if self._key != key or (self._time is not None and not 0 < now-self._time <= 1.65):
            self.reset()
        self._key = key
        if target is not None:
            kind, x, y = target
            if kind not in ('normal', 'hard', 'final') or not (360 < x < 910 and 0 < y < 200):
                self.reset()
                return
            if self._mark and (kind != self._mark[0] or abs(x-self._mark[1]) > 34):
                self._frames.clear()
            self._mark = kind, int(x), now
        elif (not self._mark or expected is None or abs(expected-self._mark[1]) > 38
              or now-self._mark[2] > 3.):
            self.reset()
            return
        if self._time is not None and now-self._time < .055:
            return
        if self._time is not None and now-self._time > .8:
            self._frames.clear()
        self._time = now
        frame = cv2.resize(g, (320, 180), interpolation=cv2.INTER_AREA)
        if self._frames and not _stationary(self._frames[-1], frame):
            self._frames.clear()
        self._frames = (self._frames+[frame])[-3:]
        if len(self._frames) == 3 and _stationary(self._frames[0], frame):
            centre = self._mark[1]
            band = _mist(*self._frames, centre)
            if band:
                hint = _opening(g, centre, band)
                if hint:
                    # A moving character can supply a single straight edge.
                    # The visible outer frame must remain in place throughout.
                    u = (hint.x+hint.width//2)//4
                    wall = frame[40:96, u-3:u+6]
                    if all(cv2.absdiff(old[40:96, u-3:u+6], wall).mean() < 4
                           for old in self._frames[:-1]):
                        return hint
