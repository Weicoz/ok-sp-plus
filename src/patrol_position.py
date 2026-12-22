"""Local landmarks for timed movement. No raw frame or identifying HUD is saved."""
from base64 import b64encode,b64decode
import cv2
import numpy as np


INTERVAL_MS=2500
SIDE=48
Y,X=np.ogrid[:SIDE,:SIDE]
RADIUS=(Y-23.5)**2+(X-23.5)**2
RING=(RADIUS>=7**2)&(RADIUS<=23**2)
OPPOSITE={'W':'S','S':'W','A':'D','D':'A'}
CLOCKWISE={'W':'D','D':'S','S':'A','A':'W'}


def signature(frame):
    """Contrast on the minimap ring and coarse edges beside the character."""
    def gray(tile,shape):
        small=cv2.resize(tile[:,:,:3],shape,interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(small,cv2.COLOR_BGR2GRAY).astype(np.float32)
    tile=gray(frame[47:143,78:174],(SIDE,SIDE))
    edges=tile-cv2.GaussianBlur(tile,(0,0),2)
    edges[~RING]=0
    sides=[np.diff(gray(frame[180:510,x:x+240],(17,8)),axis=1) for x in (110,840)]
    data=np.concatenate([edges.ravel(),*(s.ravel() for s in sides)])
    return np.clip(np.rint(data/3),-12,12).astype(np.int8)


def encode(data):
    return b64encode(data.tobytes()).decode('ascii')


def decode(text):
    if not isinstance(text,str) or len(text)>3500:raise ValueError('定位数据格式错误')
    data=np.frombuffer(b64decode(text,validate=True),dtype=np.int8)
    if data.size!=SIDE*SIDE+256 or data.min()<-12 or data.max()>12:
        raise ValueError('定位数据无效')
    return data


def camera_match(reference,current):
    a,b=(s[SIDE*SIDE:].astype(np.float32) for s in (reference,current))
    scale=np.linalg.norm(a)*np.linalg.norm(b)
    return scale>=100 and float(a@b)/scale>=.48


def yaw_error(reference,current):
    """Signed horizontal parallax, only when both flanks agree independently."""
    a,b=(s[SIDE*SIDE:].reshape(2,8,16).astype(np.float32) for s in (reference,current))
    shifts=[]
    for left,right in zip(a,b):
        scores=[]
        for dx in range(-4,5):
            x=left[:,max(0,-dx):min(16,16-dx)]
            y=right[:,max(0,dx):min(16,16+dx)]
            energy=np.linalg.norm(x)*np.linalg.norm(y)
            scores.append((float(np.sum(x*y)/energy) if energy>=100 else 0.,dx))
        (score,shift),(other,_)=sorted(scores,reverse=True)[:2]
        if score<.68 or score-other<.12:return None
        shifts.append(shift)
    return shifts[0] if shifts[0]==shifts[1] else None


def offset(before,after):
    """Translation of terrain from before to after. Reject blank or repeated patterns."""
    a,b=(s[:SIDE*SIDE].reshape(SIDE,SIDE).astype(np.float32) for s in (before,after))
    for tile in (a,b):
        # A lone fixed HUD symbol must not be mistaken for navigable terrain.
        quadrants=tile.reshape(2,SIDE//2,2,SIDE//2).std(axis=(1,3))
        if tile.std()<.65 or np.count_nonzero(quadrants>.45)<3:return None
    # Each overlap uses the intersection of both masks to exclude the player
    # icon even after moving. Compare only the same part of both map tiles.
    scores=[]
    for dy in range(-8,9):
        for dx in range(-8,9):
            src=np.s_[max(0,-dy):min(SIDE,SIDE-dy),max(0,-dx):min(SIDE,SIDE-dx)]
            dst=np.s_[max(0,dy):min(SIDE,SIDE+dy),max(0,dx):min(SIDE,SIDE+dx)]
            keep=RING[src]&RING[dst]
            x,y=a[src][keep],b[dst][keep]
            energy=float((x@x)*(y@y))
            if energy>0:scores.append((float(x@y)/energy**.5,dx,dy))
    if not scores:return None
    best,x,y=max(scores)
    if best<.73 or any(s>best-.09 and max(abs(u-x),abs(v-y))>1 for s,u,v in scores):
        return None
    return x,y


def basis(previous,target,steps,velocity=None):
    """Return a measured terrain displacement, its timing and the held direction."""
    moves={step['keys'] for step in steps}
    if len(moves)!=1 or len(next(iter(moves)))!=1:return None
    if velocity:
        dx,dy,duration=velocity
    else:
        motion=offset(previous,target)
        if motion is None:return None
        dx,dy=motion
        duration=sum(step['ms'] for step in steps)
    if dx*dx+dy*dy<9:return None
    return next(iter(moves))[0],dx,dy,duration


def along(measured,delta,*,sideways=False):
    if delta is None:return False
    _,dx,dy,_=measured
    if sideways:dx,dy=-dy,dx
    x,y=delta
    dot=dx*x+dy*y
    return dot>0 and dot*dot>=.8*(dx*dx+dy*dy)*(x*x+y*y)


def correction(previous,target,error,steps,velocity=None,*,lateral=False):
    """A single bounded pulse on the dominant axis of a straight segment."""
    measured=basis(previous,target,steps,velocity)
    if not measured:return None
    key,dx,dy,duration=measured
    x,y=error
    dot=dx*x+dy*y
    distance=dx*dx+dy*dy
    if not lateral and dot*dot<.90*distance*(x*x+y*y):return None
    across=dx*y-dy*x
    if lateral and abs(across)>abs(dot):
        key=CLOCKWISE[key]
        dot=across
    if not dot:return None
    return (key if dot>0 else OPPOSITE[key]),min(250,max(60,round(duration*abs(dot)/distance)))


def section(steps,start,end):
    """Cut exactly at landmark times, including positions inside held keys."""
    result=[]
    at=0
    for step in steps:
        stop=at+step['ms']
        ms=min(stop,end)-max(at,start)
        if ms>0:result.append(dict(keys=tuple(step['keys']),ms=ms))
        at=stop
        if at>=end:break
    return result
