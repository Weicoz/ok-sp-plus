"""Image-only hotel odometry. Inputs are two normalized 640 x 360 luma frames.

No mouse delta, label displacement or remembered speed seeds a correspondence.
Only a horizontal pinhole camera model is available. Without a measured FOV
the reported yaw is a model estimate, not a physical angle read from the game.
"""
import json
import math
import os
from pathlib import Path
import tempfile
import time
from typing import NamedTuple

import cv2
import numpy as np


class Reading(NamedTuple):
    source: str = ''
    dx: float = 0.
    dy: float = 0.
    spread: float = 0.
    shear: float = 0.
    confidence: float = 0.
    yaw_deg: float | None = None
    side_direction: str = ''


def scene_jump(a, b):
    """Cheap independent check for unsolicited large changes on both walls."""
    for x in (29, 464):
        delta = cv2.absdiff(a[106:257:3, x:x+148:3], b[106:257:3, x:x+148:3])
        if delta.mean() < 15 or np.mean(delta > 20) < .27:
            return False
    return True


def _crop(g):
    # Camera geometry in the quarter-size view: principal point (160, 48).
    return cv2.resize(g[84:276], (320, 96), interpolation=cv2.INTER_AREA)


def _walls(points):
    x, y = points.T
    return ((x >= 13) & (x < 302) & ((x < 112) | (x >= 216))
            & (y >= 7) & (y < 88) & ((x > 65) | (y > 16)))


def _summary(a, b, source, angle=None):
    # Check both walls independently. A moving subject on one side or an
    # ambiguous repeating corridor cannot establish a camera displacement.
    d = (b-a)*4
    data = []
    for left in (True, False):
        rows = d[(a[:, 0] < 160) == left]
        if len(rows) < 4:
            return
        centre = np.median(rows, axis=0)
        support = np.max(np.abs(rows-centre), axis=1) <= (9 if angle is None else 22)
        n = int(support.sum())
        if n < 4 or n < .62*len(rows):
            return
        dx, dy = np.median(rows[support], axis=0)
        data.append((float(dx), float(dy), n, n/len(rows)))
    (lx, ly, nl, ql), (rx, ry, nr, qr) = data
    if abs(ry-ly) > 25 or abs(rx-lx) > 145 or max(abs(ly), abs(ry)) > 55:
        return
    confidence = min(1., .4*min(ql, qr)+.4*min(1., min(nl, nr)/7)+.2*min(1., (nl+nr)/20))
    if confidence >= .65:
        return Reading(source, (lx+rx)/2, (ly+ry)/2, rx-lx, ry-ly, confidence, angle)


def _lk(a, b):
    # Sample a bounded number of corners separately so textured wallpaper
    # cannot starve the opposite wall. Positions are in a 320 x 96 strip.
    corners = []
    for x in (20, 222):
        # Forward/backward tracking alone can agree on the wrong copy of a
        # periodic texture (one wallpaper period away). Reject repeated strips.
        strip = a[24:72, x:x+80]
        tile = strip[:, 31:49]
        if cv2.meanStdDev(tile)[1][0, 0] < 3:
            return
        scores = cv2.matchTemplate(strip, tile, cv2.TM_CCOEFF_NORMED)
        scores[:, 29:34] = 0
        if cv2.minMaxLoc(scores)[1] >= .97:
            return
        p = cv2.goodFeaturesToTrack(a[12:84, x:x+79], 32, .006, 5, blockSize=3)
        if p is None or len(p) < 4:
            return
        corners.append(p.reshape(-1, 2)+np.float32((x, 12)))
    p = np.vstack(corners)
    p = p[_walls(p)]
    if len(p) < 8:
        return
    kwargs = dict(winSize=(17, 17), maxLevel=2,
                  criteria=(cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 14, .03))
    q, valid, error = cv2.calcOpticalFlowPyrLK(a, b, p, None, **kwargs)
    back, ok, _ = cv2.calcOpticalFlowPyrLK(b, a, q, None, **kwargs)
    keep = ((valid.ravel() != 0) & (ok.ravel() != 0) & (error.ravel() < 17)
            & (np.max(abs(p-back), axis=1) < .75) & _walls(q))
    if keep.sum() < .28*len(p):
        return
    return _summary(p[keep], q[keep], 'lk')


def _matches(a, b, detector, mask, ratio):
    ka, da = detector.detectAndCompute(a, mask)
    kb, db = detector.detectAndCompute(b, mask)
    if min(len(ka), len(kb)) < 8:
        return
    matcher = cv2.BFMatcher(cv2.NORM_L2)
    reverse = {m.queryIdx:m.trainIdx for m, n in matcher.knnMatch(db, da, k=2)
               if m.distance < ratio*n.distance}
    rows = [(ka[m.queryIdx].pt, kb[m.trainIdx].pt)
            for m, n in matcher.knnMatch(da, db, k=2)
            if m.distance < ratio*n.distance and reverse.get(m.trainIdx) == m.queryIdx]
    if len(rows) < 8:
        return
    # SIFT can return multiple orientations for the identical corner.
    points = np.asarray(rows, dtype=np.float32)
    _, ids = np.unique(np.round(points[:, 0]/3), axis=0, return_index=True)
    if len(ids) >= 8:
        return points[ids, 0], points[ids, 1]


def _sift(a, b, detector, fov_deg):
    mask = np.zeros_like(a)
    mask[9:88, 16:110] = mask[9:88, 218:301] = 255
    mask[:17, :66] = 0
    pairs = _matches(a, b, detector, mask, .78)
    if pairs is None:
        return
    p, q = pairs
    # Right turns shift the scenery left. Check the pinhole reprojection
    # along both axes before interpreting a shift as yaw.
    f = 160/math.tan(math.radians(fov_deg)/2)
    u, v = (p[:, 0]-160)/f, (q[:, 0]-160)/f
    angles = np.degrees(np.arctan(u)-np.arctan(v))
    middle = np.median(angles)
    if not .38 <= abs(middle) <= 22:
        return
    ratio = np.sqrt((1+v*v)/(1+u*u))
    residual = abs((p[:, 1]-48)*ratio-(q[:, 1]-48))
    good = (abs(angles-middle) <= .78) & (residual <= 2.1)
    if good.sum() < max(8, .7*len(p)):
        return
    yaw = float(np.median(angles[good]))
    # A pure image translation or a flat foreground panel can give similar
    # horizontal bearings. Require the perspective model to explain the data
    # better than a simple 2-D shift before learning any angular gain.
    tangent = math.tan(math.radians(yaw))
    pred_x = 160+f*(u-tangent)/(1+u*tangent)
    pred_y = 48+(p[:, 1]-48)*math.hypot(1., tangent)/(1+u*tangent)
    rotation = np.hypot(pred_x-q[:, 0], pred_y-q[:, 1])[good]
    shift = (q-p)[good]
    translation = np.linalg.norm(shift-np.median(shift, axis=0), axis=1)
    if np.median(rotation) >= .8*np.median(translation):
        return
    return _summary(p[good], q[good], 'sift', yaw)


def _perspective_step(p, q):
    """Corroborate a long approach across walls at different depths.

    A single similarity transform does not fit a room with an angled wall.
    Each side may have its own scale, but must expand about the same horizon.
    Coordinates are on the 1280-wide canvas, independent of the camera key.
    """
    x = p[:, 0]-640
    u, v = (q-p).T
    lateral = (abs(x) > 65) & (abs(q[:, 0]-640) > 65)
    scale = np.divide(u, x, out=np.zeros_like(x), where=lateral)
    outward = lateral & (scale > .035) & (scale < .5)
    if outward.sum() < 10:
        return
    horizon = float(np.median(p[outward, 1]-v[outward]/scale[outward]))
    if not 225 <= horizon <= 390:
        return
    good = outward & (abs(v-scale*(p[:, 1]-horizon)) < 7)
    fraction = good.sum()/len(p)
    if fraction < .60 or np.any(np.ptp(p, axis=0) < (460, 95)):
        return
    rates = []
    for side in (x < 0, x > 0):
        subset = good & side
        if subset.sum() < max(4, .55*(side & lateral).sum()):
            return
        rate = float(np.median(scale[subset]))
        tight = subset & (abs(scale-rate) < .22*rate)
        if (tight.sum() < max(4, .68*subset.sum()) or
                np.ptp(p[tight], axis=0).max() < 80):
            return
        rates.append(rate)
    if min(rates) < .64*max(rates):
        return
    rate = sum(rates)/2
    dy = (360-horizon)*rate
    if rate*840 <= 300 and abs(dy) <= 36:
        return Reading('sift', 0., dy, rate*840, 0., float(.65+.30*fraction))


def _parallax_side(p, q):
    """Two textured walls moved horizontally at different speeds.

    Near rails can move several times faster than a distant arch. This
    establishes a direction only. It does not provide a scale or angle.
    """
    if len(p)<20:return ''
    medians=[]
    for left in (True,False):
        take=((p[:,0]<590)&(q[:,0]<610) if left else
              (p[:,0]>690)&(q[:,0]>670))
        dx,dy=(q-p)[take].T
        if len(dx)<6:return ''
        centre=float(np.median(dx))
        good=((dx*centre>0)&(abs(dx)>=12)&(abs(dx)<=190)&(abs(dy)<=6))
        if (good.sum()<max(6,.70*len(dx)) or abs(np.median(dy[good]))>3
                or np.any(np.ptp(p[take][good],axis=0)<(70,60))
                or np.any(np.ptp(q[take][good],axis=0)<(70,60))):
            return ''
        # A handful of isolated same-sign matches need not describe a wall.
        # Require a coherent cluster within each side even with parallax.
        median=float(np.median(dx[good]))
        if (abs(dx[good]-median)<=max(8,.20*abs(median))).sum()<max(3,.40*good.sum()):
            return ''
        medians.append(median)
    left,right=medians
    slow,fast=sorted(map(abs,medians))
    if left*right>0 and fast-slow>=20 and 1.35*slow<=fast<=4*slow:
        return 'left' if left>0 else 'right'
    return ''


def _wide_step(before, after, detector, *, detail=False):
    """Long holds can move a wall beyond LK's local search radius.

    Use the upper balcony in addition to the side strips. Exclude the
    character, objective, compass and central door label in BOTH frames.
    """
    mask = np.zeros((140,320),np.uint8)
    # Near floor tiles move much faster than the door and repeat at short
    # intervals. Exclude them before nearest-neighbour matching, so a floor
    # descriptor cannot displace a wall descriptor in the ratio test.
    mask[3:100, 57:277] = 255
    mask[54:100, 13:300] = 255
    mask[53:, 79:143] = 0
    mask[23:100, 143:181] = 0
    if detail:
        # Same feature mask plus 24 rows of descriptor context below it.
        a,b=before[:224],after[:224]
        mask=cv2.resize(mask[:112],(640,224),interpolation=cv2.INTER_NEAREST)
    else:
        a,b=(cv2.resize(g[:280],(320,140),interpolation=cv2.INTER_AREA)
             for g in (before,after))
    pairs = _matches(a, b, detector, mask, .82)
    if pairs is None:
        return
    p, q = (t*(2 if detail else 4) for t in pairs)
    # A strafe has some depth parallax, but each wall must independently
    # agree on the direction with several distinct landmarks.
    sides = []
    for left in (True, False):
        take = ((p[:, 0] < 590) & (q[:, 0] < 610) if left else
                (p[:, 0] > 690) & (q[:, 0] > 670))
        d = (q-p)[take]
        if len(d) < 4:
            return
        centre = np.median(d[:, 0])
        support = (abs(d[:, 0]-centre) <= max(12., .25*abs(centre))) & (abs(d[:, 1]) <= 14)
        if (support.sum() >= max(4, .55*len(d)) and
                np.ptp(p[take][support], axis=0).max() >= 80):
            sides.append(np.median(d[support], axis=0))
    if len(sides) == 2:
        (lx, ly), (rx, ry) = sides
        if (lx*rx > 0 and 6 < min(abs(lx), abs(rx)) and max(abs(lx), abs(rx)) <= 175
                and abs(rx-lx) <= max(15., .45*abs(lx))):
            return Reading('sift', float((lx+rx)/2), float((ly+ry)/2),
                           float(rx-lx), float(ry-ly), .8)
    direction=_parallax_side(p,q)
    if direction:
        return Reading(side_direction=direction)
    # Forward movement expands the far wall. Fit a similarity transform
    # on a broad, two-sided inlier set. Reject rotation, jumps and cuts.
    fit, keep = cv2.estimateAffinePartial2D(p, q, method=cv2.RANSAC,
                                           ransacReprojThreshold=7, maxIters=100)
    if fit is None or abs(fit[0, 1]) > .025:
        return
    points = p[keep.ravel() != 0]
    fraction = len(points)/len(p)
    if (fraction < .48 or len(points) < 10 or (points[:, 0] < 565).sum() < 4
            or (points[:, 0] > 715).sum() < 4 or np.any(np.ptp(points, axis=0) < (460, 95))):
        return _perspective_step(p, q)
    dx, dy = fit[:, :2] @ (640, 360)+fit[:, 2]-(640, 360)
    spread = (fit[0, 0]-1)*840
    if 8 <= abs(spread) <= 300 and abs(dx) <= 32 and abs(dy) <= 24:
        return Reading('sift', float(dx), float(dy), float(spread),
                       float(fit[1, 0]*840), .65+.3*fraction)


class Optics:
    """Bounded sampling. Never called from attack or defence detection."""
    def __init__(self, fov_deg=None):
        self.fov = float(fov_deg) if isinstance(fov_deg, (float, int)) and 45 <= fov_deg <= 140 else 90.
        self._last_sift = self._last_flow = -math.inf
        self._last_tail = -math.inf
        self._sift = self._step = self._detail = None

    def glide(self, before, after, now):
        """One independent pair after a measured step. Never fit a yaw here."""
        if (now-self._last_tail < .20 or before.shape != (360,640)
                or before.shape != after.shape):
            return Reading()
        self._last_tail = now
        a, b = _crop(before), _crop(after)
        if cv2.norm(a, b, cv2.NORM_L1) < 1.15*a.size:
            return Reading()
        try:
            flow = _lk(a, b)
            if flow is not None:
                return flow
            if self._step is None:
                self._step = cv2.SIFT_create(nfeatures=375, nOctaveLayers=3, contrastThreshold=.012)
            return _wide_step(before, after, self._step) or Reading()
        except (AttributeError, cv2.error):
            return Reading()

    def measure(self, before, after, now, *, turn, quiet=False, wide=False, approach=False):
        if (before is None or after is None or before.shape != (360, 640)
                or after.shape != before.shape or now-self._last_flow < .08):
            return Reading()
        self._last_flow = now
        a, b = _crop(before), _crop(after)
        if quiet:
            # A repeated WGC buffer cannot establish even a blocked step.
            if np.count_nonzero(cv2.absdiff(a[:, 78:143], b[:, 78:143]) >= 5) < 40:
                return Reading()
        elif cv2.norm(a, b, cv2.NORM_L1) < 1.15*a.size:
            return Reading()
        try:
            flow = _lk(a, b)
        except (AttributeError, cv2.error):
            flow = None
        if quiet:
            if (flow and flow.confidence >= .8 and
                    max(abs(flow.dx), abs(flow.dy), abs(flow.spread), abs(flow.shear)) < 2):
                return flow
            return Reading()
        if (turn or (wide and not flow)) and now-self._last_sift >= .65:
            self._last_sift = now
            try:
                if not turn:
                    if self._step is None:
                        self._step = cv2.SIFT_create(nfeatures=375, nOctaveLayers=3, contrastThreshold=.012)
                    step=_wide_step(before,after,self._step)
                    if step or not approach:return step or Reading()
                    # A narrow side wall can disappear at quarter resolution.
                    # Recover more landmarks, never weaken the bilateral fit.
                    if self._detail is None:
                        self._detail=cv2.SIFT_create(nfeatures=650,nOctaveLayers=3,contrastThreshold=.012)
                    step=_wide_step(before,after,self._detail,detail=True)
                    if (step and step.source=='sift' and step.yaw_deg is None and step.confidence>=.8
                            and 8<=step.spread<=300 and abs(step.dx)<.4*step.spread and abs(step.dy)<=40):
                        return step
                    return Reading()
                if self._sift is None:
                    self._sift = cv2.SIFT_create(nfeatures=230, nOctaveLayers=2, contrastThreshold=.018)
                yaw = _sift(a, b, self._sift, self.fov)
            except (AttributeError, cv2.error):
                yaw = None
            if yaw:
                if flow and abs(flow.dx-yaw.dx) > max(9, abs(yaw.dx)*.28):
                    return Reading()
                return yaw
        return flow or Reading()


_BACKENDS = {'WGC': 'wgc', 'WGC HDR': 'hdr', '窗口 RenderFull': 'gdi'}


class TurnProfile:
    """A weak prior, consulted only after a fresh SIFT and marker agreement.

    Only known capture/input modes, client size and lens model are durable.
    HWND, labels, coordinates and images never enter the JSON or filename.
    """
    def __init__(self, directory, profile, fov_deg):
        self.directory = directory
        self.profile = profile
        self.fov_deg = fov_deg
        self.key = None
        self.path = None
        self.reset()

    def reset(self):
        self.samples = []
        self.saved = 0.
        self.prior = None
        self.path = self.key = None

    def select(self, background, size, window):
        key = background, size, window
        if key == self.key:
            return
        self.reset()
        self.key = key
        if not self.directory or not window or not size or len(size) != 2:
            return
        width, height = size
        if not all(type(v) is int and 320 <= v <= 16384 for v in size):
            return
        backend, _, input_mode = self.profile.rpartition('-')
        mode = 'bg' if background else 'fg'
        if (backend not in _BACKENDS or input_mode != ('PostMessage' if background else 'SendInput')):
            return
        fov = f'{self.fov_deg:.2f}' if self.fov_deg else 'model90'
        filename = f'settings_hotel_turn_{_BACKENDS[backend]}_{mode}_{width}x{height}_{fov}.json'
        self.path = Path(self.directory)/filename
        try:
            with self.path.open('r', encoding='utf-8') as f:
                rec = json.loads(f.read(1024))
            if (isinstance(rec, dict) and rec['version'] == 1 and 3 <= rec['samples'] <= 7
                    and 0 <= time.time()-rec['updated'] < 14*86400
                    and .18 <= rec['gain'] <= 4):
                self.prior = float(rec['gain'])
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            pass

    def confirm(self, value, now):
        """A stale or disagreeing prior has zero influence on the new window."""
        if self.path is None or not .18 <= value <= 4:
            return value
        if self.prior is not None and abs(self.prior-value) > .2*value:
            self.prior = None
        if self.samples and abs(np.median(self.samples)-value) > .2*value:
            self.samples = []
        self.samples = (self.samples+[float(value)])[-7:]
        if len(self.samples) >= 3 and (not self.saved or now-self.saved >= 45):
            self.saved = now
            self._save(float(np.median(self.samples)))
        return value if self.prior is None else .8*value+.2*self.prior

    def _save(self, gain):
        tmp = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=self.path.parent,
                                             prefix='.hotel_turn_', delete=False) as f:
                tmp = Path(f.name)
                json.dump(dict(version=1, samples=len(self.samples), updated=int(time.time()),
                               gain=round(gain, 6)), f, allow_nan=False)
            os.replace(tmp, self.path)
            tmp = None
        except OSError:
            pass
        finally:
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
