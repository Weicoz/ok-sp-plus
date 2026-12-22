"""Read the game's account dialogs. All returned points use input-frame pixels."""
from dataclasses import dataclass
import re
import unicodedata

import cv2
import numpy as np


@dataclass(frozen=True)
class LoginView:
    kind: str = 'unknown'
    point: tuple | None = None
    account: str = ''
    rows: tuple = ()
    scroll: tuple | None = None
    expand: tuple | None = None
    at_bottom: bool = False
    incomplete: bool = False


def read_uid(img,reader,*,digits=10):
    """1280x720 task frame, before preview redaction. Never log OCR text."""
    for scale in (3,4):
        rows=reader.words(img,8,686,143+max(0,digits-10)*12,720,.82,scale)
        text=''.join(s for s,x,y in sorted(rows,key=lambda row:row[1]) if 698<=y<=715)
        match=re.fullmatch(r'UID[:：]?([0-9]+)',text,re.I)
        if match and len(match[1])==digits:return match[1]
    return ''


def _dialog(img):
    """Locate the plain grey account field or second logout option by its shape."""
    h,w = img.shape[:2]
    mask = cv2.inRange(img,(25,25,25),(30,30,30))
    for x,y,width,height,area in cv2.connectedComponentsWithStats(mask)[2][1:]:
        if width < .18*w or area < width*height*.65:
            continue
        cx,cy = x+width/2,y+height/2
        if abs(cx-w/2) > .09*w or abs(cy-h/2) > .2*h:
            continue
        # Normalize the panel independently of game resolution and UI scaling.
        if .095 < height/width < .12:
            ref,center_y,panel_h = 784,268,675
        elif .21 < height/width < .24:
            ref,center_y,panel_h = 798,479,770
        else:
            continue
        scale = width/ref
        left,top = cx-450*scale,cy-center_y*scale
        transform = np.array([[scale,0,left],[0,scale,top]])
        panel = cv2.warpAffine(img,transform,(900,panel_h),
                               flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
        return panel,lambda u,v: (round(left+u*scale),round(top+v*scale))


def _radio(gray,y):
    """Require both the ring and its centre. An ambiguous mark has no state."""
    patch = gray[y-20:y+21,66:107]
    dy,dx = np.ogrid[-20:21,-20:21]
    radius = np.hypot(dx,dy)
    ring = patch[(radius>13) & (radius<18)].mean()
    center = patch[radius<5].mean()
    gap = patch[(radius>8) & (radius<12)].mean()
    if center > 175 and ring > 85 and gap < 80:
        return True
    if center < 38 and 38 < ring < 72 and gap < 38:
        return False
    return None


def _label(words,text,u,v):
    return sum(t==text and abs(x-u)<25 and abs(y-v)<16 for t,x,y in words)==1


def _logout(gray,words,point):
    labels = [('退出登录',440,66),('退出并清除登录记录',272,250),
              ('退出并保留登录记录',272,444),('取消',248,674),('退出',640,674)]
    if not all(_label(words,*label) for label in labels):
        return LoginView()
    remove,keep = _radio(gray,279),_radio(gray,494)
    if remove is False and keep is True and gray[650:695,500:575].mean()>165:
        return LoginView('logout_ready',point(640,674))
    if remove is True and keep is False:
        return LoginView('logout_unselected',point(86,494))
    return LoginView()


def _account(words,y):
    hits = []
    for text,u,v in words:
        if abs(u-226)>24 or abs(v-y)>10:
            continue
        # OCR occasionally merges two adjacent stars. Never guess digits.
        match = re.fullmatch(r'(1[0-9]{2})\*{3,5}([0-9]{4})',text)
        if match:
            hits.append(match[1]+'****'+match[2])
    return hits[0] if len(hits)==1 else ''


def _login(panel,gray,words,point):
    if not _label(words,'登录其他账号',450,605):
        return LoginView()
    # Read the actual direction of the gold chevron. The login label can
    # remain faintly visible underneath the expanded list.
    y,x = np.where(cv2.inRange(panel[248:288,767:815],(50,110,125),(195,245,255)))
    middle,ends = y[abs(x-24)<6],y[abs(x-24)>10]
    if min(len(middle),len(ends))<20:
        return LoginView()
    direction = middle.mean()-ends.mean()
    account = _account(words,266)
    if direction>5 and account and gray[500:550,280:360].mean()>165:
        if any(_label(words,t,450,523) for t in ('一键登录','键登录')):
            return LoginView('login',point(450,523),account,expand=point(791,268))
    if direction>=-5:
        return LoginView()

    # Each complete row has a round phone icon. A clipped row can still
    # yield a perfectly legible number, especially at the lower edge.
    icons = cv2.inRange(gray[338:558,75:138],150,255)
    rows = []
    incomplete = False
    for _,y,w,h,_ in cv2.connectedComponentsWithStats(icons)[2][1:]:
        cy = 338+y+h//2
        if not (32<=w<=42 and 32<=h<=42 and 377<=cy<=519):
            continue
        phone = _account(words,cy-15)
        if phone:
            rows.append((phone,point(226,cy)))
        else:
            incomplete = True
    thumb = gray[340:558,820:830].max(axis=1)>110
    bottom = bool(thumb.sum()>8 and thumb[-5:].any())
    return LoginView('list',account=account,rows=tuple(rows),scroll=point(350,444),
                     at_bottom=bottom,incomplete=incomplete or not rows)


def detect(img,reader):
    if img is None or not img.size or reader is None:
        return LoginView()
    dialog = _dialog(img)
    if dialog:
        panel,point = dialog
    else:
        h,w = img.shape[:2]
        panel = img[h//6:5*h//6,w//4:3*w//4]
    words = [(unicodedata.normalize('NFKC',t),x,y)
             for t,x,y in reader.words(panel,0,0,panel.shape[1],panel.shape[0],.80)]
    if any(re.search('验证码|密码|安全验证|身份验证|人机验证|滑块|实名认证',t) for t,_,_ in words):
        return LoginView('blocked')
    if not dialog:
        return LoginView()
    gray = cv2.cvtColor(panel,cv2.COLOR_BGR2GRAY)
    if len(panel)==770:
        return _logout(gray,words,point)
    return _login(panel,gray,words,point)
