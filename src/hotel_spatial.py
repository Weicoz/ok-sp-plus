"""Ephemeral hotel navigation in relative movement steps, never world metres.

A route owns one local coordinate system. Measurements may choose between
two already allowed sidesteps. They never authorize an input or room change.
"""
from heapq import heappop, heappush
from math import atan2, cos, degrees, hypot, isfinite, log1p, radians, sin, sqrt, tan
from typing import NamedTuple

import cv2
import numpy as np


DIRECTIONS = ((-1, 0), (1, 0), (0, 1), (0, -1),
              (-1, 1), (1, 1), (-1, -1), (1, -1))
AXES = {'left': (-1, 0), 'right': (1, 0), 'walk': (0, 1), 'back': (0, -1)}
ORIGIN = (0, 0)


class Contact(NamedTuple):
    door: int
    x: float
    y: float
    at: float
    confidence: float
    ux: float = 0.
    uy: float = 0.


class Plan(NamedTuple):
    side: str
    score: float
    path: tuple


class DoorPosition(NamedTuple):
    kind: str
    x: float
    y: float
    row: int
    at: float
    views: int
    horizon: float | None = None
    height: float = 0.


def triangulate(kind, rays, *, continuous=False):
    """Least squares intersection of independent horizontal sight lines.

    Each ray contains camera position, absolute bearing, HUD row and time.
    A position is useful only when three separated viewpoints agree. This
    deliberately refuses single-frame range estimates from the HUD row.
    """
    if len(rays)<3:return None
    ox,oy,_,row,now=rays[-1]
    if max(hypot(x-ox,y-oy) for x,y,*_ in rays)<1.75:return None
    a=b=c=d=e=0.
    for x,y,bearing,v,_ in rays:
        if abs(v-row)>(100 if continuous else 18):return None
        theta=radians(bearing)
        u,w=cos(theta),-sin(theta)
        a+=u*u
        b+=u*w
        c+=w*w
        d+=u*(u*x+w*y)
        e+=w*(u*x+w*y)
    det=a*c-b*b
    if det<.002*len(rays)**2:return None
    px,py=(c*d-b*e)/det,(a*e-b*d)/det
    depths=[]
    for x,y,bearing,_,_ in rays:
        distance=hypot(px-x,py-y)
        error=angle(degrees(atan2(px-x,py-y))-bearing)
        if not 1.5<=distance<=26 or abs(error)>1.25:return None
        depths.append(1./distance)
    # A badge moves up as the door gets closer. Fit the vertical projection
    # only after appreciable measured parallax. A row is never a range sensor.
    if continuous and max(depths)-min(depths)>.015:
        rows=[v for _,_,_,v,_ in rays]
        mean=sum(depths)/len(depths)
        average=sum(rows)/len(rows)
        slope=sum((u-mean)*(v-average) for u,v in zip(depths,rows))/sum((u-mean)**2 for u in depths)
        horizon=average-slope*mean
        if (100<=horizon<=500 and -2500<slope<-30 and
                all(abs(v-horizon-slope*u)<=9 for u,v in zip(depths,rows))):
            return DoorPosition(kind,px,py,row,now,len(rays),horizon,slope)
    if any(abs(v-row)>18 for _,_,_,v,_ in rays):return None
    return DoorPosition(kind,px,py,row,now,len(rays))


def detour_path(lane, preferred, blocked, costs, *, near=False, destination=None, edges=None,
                right_first=False):
    """Bounded eight-neighbour A*. Only the first lateral step may be used."""
    if destination is not None:
        lane,height=destination
        if not (type(lane)==type(height)==int and abs(lane)<=8 and 3<=height<=22):return ()
    else:
        if abs(lane)>2:return ()
        height = 5 if near else 4
    width=max(5,abs(lane)+2)
    goal = (lane, height)
    walls = set(blocked)
    walls.add((0, 1))
    if near:
        walls.add((0, 2))
    if goal in walls:
        return ()
    queue = [(0., 0., ORIGIN)]
    previous = {ORIGIN: None}
    distance = {ORIGIN: 0.}
    while queue:
        _, travelled, here = heappop(queue)
        if travelled > distance[here]:
            continue
        if here == goal:
            path = []
            while here != ORIGIN:
                path.append(here)
                here = previous[here]
            return tuple(reversed(path))
        x, y = here
        for dx, dy in DIRECTIONS:
            i, j = cell = (x+dx, y+dy)
            # A two-frame side proposal already exists. Never convert it into
            # W, retreat, a diagonal shortcut through a wall, or a door click.
            if (abs(i) > width or not -3 <= j <= height or cell in walls
                    or here == ORIGIN and (dy or right_first and dx != 1)
                    or j == height and (cell != goal or dx)
                    or dx and dy and ((x+dx, y) in walls or (x, y+dy) in walls)):
                continue
            penalty = .25 if here == ORIGIN and dx != preferred else 0.
            if edges:penalty += edges.get((here,cell),0.)
            score = travelled + (sqrt(2) if dx and dy else 1.) + costs.get(cell, 0.) + penalty
            if score >= distance.get(cell, float('inf')):
                continue
            previous[cell] = here
            distance[cell] = score
            heappush(queue, (score+hypot(lane-i, height-j), score, cell))
    return ()


def rotate(x, y, yaw):
    """Screen right and forward in a frame whose origin faces north."""
    angle = radians(yaw)
    return x*cos(angle)+y*sin(angle), y*cos(angle)-x*sin(angle)


def angle(deg):
    return (deg+180.) % 360.-180.


class RoomSpace:
    """One transient pose, door bearings and recently observed blocked steps."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.context = self.last = self.sample = self.sent = None
        self.stationary = False
        self.x = self.y = self.yaw = 0.
        self.bearings = {}
        self.rays = {}
        self.positions = {}
        self.distance = 0.
        self.contacts = []
        self.turns = 0
        self.focal = 640.
        self.timed = None
        self.speed = {}
        self.tail = None

    def record(self, move, now, door):
        # Registered after successful dispatch. The next independent picture
        # must still establish the response, including a stationary response.
        if (self.last is None or not 0 <= now-self.last <= 2. or self.sent
                or move not in (*AXES, 'turn_left', 'turn_right')):
            self.reset()
            return
        self.tail = None
        self.sent = move, now, door

    def observe(self, g, now, context, fb, fov_deg=90.):
        self.stationary = False
        if context is None or g is None or g.shape != (720, 1280):
            self.reset()
            return
        # Include the moving character to distinguish a blocked step from
        # identical WGC buffers. Match motion only with the independent optics.
        view = cv2.resize(g[150:555, 124:1156], (112, 44), interpolation=cv2.INTER_AREA)
        focal = 640./tan(radians(fov_deg)/2)
        # A parallax direction confirms a changed view, never a displacement.
        if (self.context != context or fb.invalidated or fb.side_direction or self.last is None
                or abs(focal-self.focal) > .1
                or not 0 < now-self.last <= (3. if self.sent else 2.)):
            self.reset()
        else:
            change = cv2.absdiff(view, self.sample)
            if self.sent:
                move, sent, door = self.sent
                if (move != fb.move or fb.coasting or not .035 <= now-sent <= 2.
                        or np.count_nonzero(change >= 3) < 8 or not self._measure(move, door, now, fb)):
                    self.reset()
            elif fb.coasting:
                if np.count_nonzero(change>=3)<8 or not self._glide(now,fb):
                    self.reset()
            elif change.mean() > 12:
                # An unsent camera cut or a manual movement has no pose.
                self.reset()
            else:self.tail=None
        self.contacts = [c for c in self.contacts if 0 <= now-c.at <= 60.]
        self.bearings = {k: v for k, v in self.bearings.items()
                         if 0 <= now-v[3] <= 6. and self.turns-v[4] <= 4}
        for key in list(self.rays):
            rays=[r for r in self.rays[key] if 0 <= now-r[4] <= (12. if self.timed else 6.)]
            if not rays:del self.rays[key]
            else:self.rays[key]=rays
            if len(rays)<3 or now-rays[-1][4]>(6. if self.timed else 3.):
                self.positions.pop(key,None)
        self.context, self.last, self.sample, self.sent = context, now, view, None
        self.focal = focal

    def _measure(self, move, door, now, fb):
        dx, dy, spread = fb.flow_dx, fb.flow_dy, fb.flow_spread
        if fb.still:
            # Sparse wallpaper can leave only half the patch samples. Require
            # a second, bilateral LK measurement before accepting those cases.
            if not all(abs(v) <= 4 for v in (fb.dx, fb.dy, fb.spread, dx, dy, spread)):
                return False
            score = fb.confidence
            if not .65 <= score <= 1.:
                if not (.5 <= score < .65 and fb.optical == 'lk' and .8 <= fb.flow_confidence <= 1.
                        and max(abs(dx), abs(dy), abs(spread)) < 2):
                    return False
                score = min(fb.flow_confidence, (score+fb.flow_confidence)/2)
            self.stationary = True
            if door and ((move == 'walk' and fb.stale_walk) or
                         (move in ('left', 'right') and fb.stale_side)):
                # A missed key and a physical obstruction look alike. A
                # single stationary response is only a soft cost.
                u, v = rotate(*AXES[move], self.yaw)
                self.contacts.append(Contact(door, self.x+u, self.y+v, now, score,u,v))
                self.contacts = self.contacts[-48:]
            return True
        if (fb.optical not in ('lk', 'sift') or not .65 <= fb.flow_confidence <= 1.
                or not all(isfinite(v) for v in (dx,dy,spread))):
            return False
        if move.startswith('turn_'):
            yaw = fb.yaw_deg
            if (fb.optical != 'sift' or yaw is None or not .3 <= abs(yaw) <= 45
                    or (yaw > 0) != (move == 'turn_right') or dx*yaw >= 0):
                return False
            self.yaw = angle(self.yaw+yaw)
            self.turns += 1
            return True
        if fb.yaw_deg is not None:return False
        sx, sy = AXES[move]
        if sx:
            if not 7 <= -dx*sx <= 180 or abs(dy) > 24 or abs(spread) > max(30, abs(dx)*.6):
                return False
        elif move == 'walk' and spread > 120:
            # A long background W pulse can expand the walls by >200 px.
            # Both must move outwards, with the same verified crest rising.
            if not (fb.optical == 'sift' and fb.yaw_deg is None and fb.progress
                    and fb.flow_confidence >= .8 and spread <= 300 and abs(dy) <= 40
                    and abs(dx) < .4*spread and abs(fb.spread-spread) <= 28):
                return False
        elif not 8 <= sy*spread <= 120 or abs(dx) > max(36, abs(spread)) or abs(dy) > 40:
            return False
        duration=fb.duration_ms
        if duration and not 10<=duration<=1500:return False
        # A timed unit is one 200 ms pulse. Calibrate only after the visual
        # gates above. Untimed replays retain the old one-pulse convention.
        # These two coordinate systems cannot be mixed in one pose.
        if self.timed is not None and self.timed!=bool(duration):return False
        self.timed=bool(duration)
        cells=1.
        if duration:
            cells=duration/200.
            axis='side' if sx else 'forward'
            signal=abs(dx) if sx else abs(840*log1p(spread/840))
            measured=signal/cells
            if not 7<=measured<=420:return False
            old=self.speed.get(axis)
            if old and now-old[1]<=3.:
                # Depth also affects pixels per step. Reject a gross mismatch;
                # otherwise let the local image velocity refine the timing.
                ratio=measured/old[0]
                if not .18<=ratio<=5.5:return False
                cells*=.65+.35*min(1.7,ratio)
                measured=.55*measured+.45*old[0]
            self.speed[axis]=measured,now
            self.tail=(move,self.sent[1],duration,signal,cells)
        self._advance(move,cells)
        return True

    def _glide(self,now,fb):
        tail,self.tail=self.tail,None
        if not tail or fb.move or fb.still or fb.yaw_deg is not None:return False
        move,release,duration,signal,cells=tail
        if (fb.duration_ms!=duration or not 0<now-release<=.85 or not .065<=now-self.last<=.50
                or fb.optical not in ('lk','sift') or not .8<=fb.flow_confidence<=1.):return False
        dx,dy,spread=fb.flow_dx,fb.flow_dy,fb.flow_spread
        if not all(isfinite(v) for v in (dx,dy,spread)):return False
        sx,sy=AXES[move]
        if sx:
            if not (3<=-sx*dx<=76 and abs(dy)<=10 and abs(spread)<=max(8,.42*abs(dx))):return False
            delta=abs(dx)
        else:
            if not (5<=sy*spread<=95 and abs(dy)<=16 and abs(dx)<=max(6,.35*abs(spread))):return False
            delta=abs(840*log1p(spread/840))
        length=cells*delta/signal
        if not 0<length<=min(cells*.85,1.5,(now-self.last)*6):return False
        self._advance(move,length)
        return True

    def _advance(self,move,cells):
        sx,sy=AXES[move]
        u,v=rotate(sx*cells,sy*cells,self.yaw)
        self.x+=u
        self.y+=v
        self.distance+=cells
        if sy and not self.timed:
            self.rays.clear()
            self.positions.clear()
        # Crossing a cell rules out a contact there. Bearings at a different
        # position cannot be extrapolated through unknown depth.
        def traversed(c):
            x,y=c.x-self.x,c.y-self.y
            t=max(0.,min(1.,-(x*u+y*v)/(cells*cells)))
            return hypot(x+t*u,y+t*v)<=.55
        self.contacts=[c for c in self.contacts if not traversed(c)]
        self.bearings.clear()

    def remember(self, uid, target):
        if not self.context or not uid or not target:
            return
        kind, x, y = target
        bearing = angle(self.yaw+degrees(atan2(x-640, self.focal)))
        if uid in self.bearings and self.bearings[uid][0]!=kind:
            self.rays.pop(uid,None)
            self.positions.pop(uid,None)
        if uid not in self.rays and len(self.rays)>=8:
            oldest=min(self.rays,key=lambda k:self.rays[k][-1][4])
            del self.rays[oldest]
            self.positions.pop(oldest,None)
        rays=self.rays.get(uid,[])
        # Repeated frames and pure rotation cannot increase the baseline.
        rays=[r for r in rays if hypot(self.x-r[0],self.y-r[1])>=.6]
        rays.append((self.x,self.y,bearing,y,self.last))
        self.rays[uid]=rays[-8:] if self.timed else rays[-5:]
        estimated=triangulate(kind,self.rays[uid],continuous=self.timed)
        if estimated:self.positions[uid]=estimated
        else:self.positions.pop(uid,None)
        self.bearings[uid] = kind, bearing, y, self.last, self.turns
        if len(self.bearings) > 8:
            del self.bearings[min(self.bearings, key=lambda k: self.bearings[k][3])]

    def project(self,uid):
        """Reproject a known door for identity checks only, never for input."""
        door=self.positions.get(uid)
        if not door:return None
        lateral,depth=rotate(door.x-self.x,door.y-self.y,-self.yaw)
        if depth<1.5:return None
        x=640+self.focal*lateral/depth
        row=door.row
        if door.horizon is not None:row=round(door.horizon+door.height/hypot(lateral,depth))
        if 0<=x<1280 and 0<=row<720:return door.kind,round(x),row

    def match(self, target):
        """Only associate a currently verified marker after measured camera turns."""
        kind, x, y = target
        bearing = angle(self.yaw+degrees(atan2(x-640, self.focal)))
        matches, excluded = [], set()
        for uid,position in self.positions.items():
            if position.kind!=kind:continue
            projected=self.project(uid)
            if not projected:
                # A different badge can occupy the old pixels after a turn.
                # Prevent the screen-distance fallback from assigning it the
                # identity of a well-localised door now outside the frustum.
                lateral,depth=rotate(position.x-self.x,position.y-self.y,-self.yaw)
                if depth<0 or depth>=1.5 and abs(self.focal*lateral)>(640+72)*depth:
                    excluded.add(uid)
                continue
            delta=abs(x-projected[1])
            if delta<=24 and abs(projected[2]-y)<=22:
                matches.append((degrees(atan2(delta,self.focal)),uid))
            elif delta>=72:excluded.add(uid)
        for uid, (old, azimuth, row, _, turns) in self.bearings.items():
            if kind != old or turns == self.turns or uid in self.positions:
                continue
            gap = abs(angle(azimuth-bearing))
            if gap <= 3. and abs(y-row) <= 42:
                matches.append((gap, uid))
            elif gap >= 5.:
                excluded.add(uid)
        matches.sort()
        if matches and (len(matches) == 1 or matches[1][0]-matches[0][0] >= 1.25):
            return matches[0][1], excluded
        return None, excluded

    def detour(self, now, door, lane, preferred, *, near=False, aim=525, right_first=False):
        """No usable map returns None. A blocked table route returns an empty plan."""
        if (self.last is None or self.sent or not door or not 0 <= now-self.last <= .5
                or preferred not in ('left', 'right')):
            return
        costs, hits, edges, confidence = {}, {}, {}, 0.
        destination=None
        # Plan in lateral step units only while the same door is freshly
        # confirmed. Never convert the planned forward distance into a hold.
        position=self.positions.get(door)
        if not near and position and position.at==self.last and self.project(door):
            dx,dy=rotate(position.x-self.x,position.y-self.y,-self.yaw)
            goal=round(dx+(640-aim)*dy/self.focal),round(dy)
            if abs(goal[0])<=8 and 3<=goal[1]<=22:destination=goal
        for contact in self.contacts:
            age=now-contact.at
            if not 0<=age<=60.:
                continue
            # One swallowed input is only a short-lived, per-target hint.
            # Sharing a cell across the room requires two separate responses
            # at the same physical location and comparable headings.
            shared=any(c is not contact and min(contact.confidence,c.confidence)>=.65
                       and .12<=abs(c.at-contact.at)<=12 and 0<=now-c.at<=60
                       and hypot(c.x-contact.x,c.y-contact.y)<=.42
                       and c.ux*contact.ux+c.uy*contact.uy>=.8 for c in self.contacts)
            if not shared and (contact.door!=door or age>10.):continue
            x, y = rotate(contact.x-self.x, contact.y-self.y, -self.yaw)
            i, j = cell = (round(x), round(y))
            if cell == ORIGIN or abs(i) > 10 or not -3 <= j <= 22:
                continue
            confidence = max(confidence, contact.confidence)
            hits[cell] = max(hits.get(cell,0),2 if shared else 1)
            weight = contact.confidence * (1.-age*(.01 if shared else .06))
            costs[cell] = costs.get(cell, 0.)+4.*weight
            # Penalise approaching on the same blocked heading. Passing the
            # other way gets only the local occupancy cost.
            ux,uy=rotate(contact.ux,contact.uy,-self.yaw)
            for dx, dy in DIRECTIONS:
                p = (i+dx, j+dy)
                costs[p] = costs.get(p, 0.)+.35*weight
                alignment=-(ux*dx+uy*dy)/hypot(dx,dy)
                if alignment>.5:
                    edge=p,cell
                    edges[edge]=edges.get(edge,0.)+1.5*weight*alignment
        if not hits:
            return
        blocked = {p for p, count in hits.items() if count >= 2}
        path = detour_path(lane, -1 if preferred == 'left' else 1, blocked, costs, near=near,
                           destination=destination,edges=edges,right_first=right_first)
        if path:
            return Plan('left' if path[0][0] < 0 else 'right', confidence, path)
        if right_first:
            return Plan('',confidence,())
