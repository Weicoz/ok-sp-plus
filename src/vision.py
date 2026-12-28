"""Pixel-only Silver Palace tasks. All locations refer to a 2560 x 1440 canvas."""
from dataclasses import dataclass
import re
import unicodedata
import game_text
from project_paths import ASSETS
import cv2
from viewport import game_frame
import numpy as np

ANCHORS = dict(np.load(ASSETS / 'anchors.npz'))
cv2.setNumThreads(2)


def interaction_label():
    """Use the live binding, including after switching profiles or resetting keys."""
    from actions import VIRTUAL
    vk=VIRTUAL['F']
    if 48<=vk<=57 or 65<=vk<=90:return chr(vk)
    if 112<=vk<=123:return f'F{vk-111}'
    return {16:'Shift',32:'Space'}.get(vk,'')


def keycap_text(s):
    """Normalize a single OCR token without guessing visually similar keys."""
    text=unicodedata.normalize('NFKC',s).strip().upper()
    if (text[:1],text[-1:]) in (('[',']'),('【','】'),('(',')')):
        text=text[1:-1].strip()
    return {'空格':'SPACE','空格键':'SPACE','左SHIFT':'SHIFT'}.get(text,text)


def interaction_badge(img,reader,rows=()):
    """Verify only the keycap beside the interaction row on a 720p frame."""
    key=interaction_label().upper()
    if not key:return False
    def badges(words):
        return [keycap_text(s) for s,x,y in words if abs(x-632)<10 and abs(y-375)<9]
    found=badges(rows)
    if not found and reader is not None:
        found=badges(reader.words(img,590,352,671,399,.82,4))
    return found==[key]

@dataclass(frozen=True)
class Seen:
    label: str
    action: str = ""
    point: tuple = ()
    can_grab: bool = False

def match(g, k):
    _, score, _, pos = cv2.minMaxLoc(cv2.matchTemplate(g, ANCHORS[k], cv2.TM_CCOEFF_NORMED))
    return score, pos

def locate(g,t,box,threshold=.78):
    x,y,r,b=box
    h,w=t.shape
    roi=g[y:b,x:r]
    if roi.shape[0]<h or roi.shape[1]<w:return None
    score=cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED)
    _,q,_,(u,v)=cv2.minMaxLoc(score)
    if q>=threshold and roi[v:v+h,u:u+w].std()>.65*t.std():
        return x+u+w//2,y+v+h//2


def named_target(g,reader,name,template,box,threshold=.78):
    """Find a bright, unambiguous label inside an already verified page."""
    x,y,r,b=box
    if reader is not None:
        words=reader.words(g,x,y,r,b,.80,2.5)
        hits=[(u,v) for text,u,v in words if text==name and x<=u<r and y<=v<b]
        if hits:
            if len(hits)!=1:return None
            u,v=hits[0]
            patch=g[max(y,v-8):min(b,v+9),max(x,u-22):min(r,u+23)]
            if patch.max()>=template.max()*.74 and patch.std()>.45*template.std():
                return u,v
            return None
    # Viewport preserves the HUD but compresses the intervening bands on
    # taller displays. Match the lettering at its native width in those bands.
    for scale in (1.,.70,.85,.55):
        t=template if scale==1 else cv2.resize(template,None,fx=1,fy=scale,interpolation=cv2.INTER_AREA)
        point=locate(g,t,box,threshold)
        if point:return point


def normalized(frame):
    frame = game_frame(frame)
    h, w = frame.shape[:2]
    return frame if (w,h)==(2560,1440) else cv2.resize(frame, (2560,1440))

def story_cursor(img):
    """Find the game's gold pointer in a 720p capture, never the desktop cursor."""
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    pointer=ANCHORS['story_cursor']
    h,w=pointer.shape
    rows,cols=g.shape[0]-h+1,g.shape[1]-w+1
    if rows<=0 or cols<=0:return False
    # Sparse samples from the bright upper wing, hollow centre and shadow
    # avoid a full-screen template search on every dialogue frame.
    def plane(x,y):return g[y:y+rows,x:x+cols]
    candidates=((plane(13,9)>205)&(plane(8,6)>190)&(plane(14,13)>186)
                &(plane(11,13)<141)&(plane(13,6)<180)&(plane(16,13)<185))
    if not 0<cv2.countNonZero(candidates)<=1000:return False
    yy,xx=np.nonzero(candidates)
    b,green,r=img[yy[:,None]+[6,8,10,13],xx[:,None]+[8,11,13,14],:3].mean(1).T
    gold=(r>211)&(r-b>=10)&(r-b<60)&(green-b>6)&(abs(r-green)<19)
    for x,y in zip(xx[gold],yy[gold]):
        if cv2.matchTemplate(g[y:y+h,x:x+w],pointer,cv2.TM_CCOEFF_NORMED)[0,0]>=.66:
            return True
    return False

STORY_RISK=re.compile(game_text.SPENDING.pattern+'|'+game_text.DIALOG_SPENDING.pattern+
                      r'|付出|代币|金币|钻石|损失|放弃|[删刪]除|重置|提交|交付|出售|[领領]取|claim|collect',re.I)
_CN_SKIP=re.compile(r'跳过.{0,8}(?:剧情|对话|动画)')


def _story_conflict(rows):
    text=game_text.warning_text(rows)
    return (STORY_RISK.search(text) or game_text.dialog_conflict(rows,'story') or
            re.search(r'[选選][择擇][奖獎][励勵]|[抽招][取募]|破幕|summon|recruit',text))


def _mixed_questions(rows):
    # Check each OCR pass on its own. A second question must not inherit
    # approval from a nearby skip label or from the previous frame.
    text=game_text.lines(rows)
    return (text.count('是否')>1 or len(_CN_SKIP.findall(text))>1
            or re.search(r'是否(?!(?:确认|确定|要)?跳过)',text))


@dataclass(frozen=True)
class StoryConfirmation(Seen):
    rows:tuple=()

    def same_dialog(self,other):
        # OCR can jitter slightly. Bind to the original words and positions,
        # not to the generic label or a drifting sequence of adjacent buttons.
        return (isinstance(other,StoryConfirmation) and bool(self.rows) and len(self.rows)==len(other.rows)
                and len(self.point)==len(other.point)==2 and all(abs(x-y)<=12 for x,y in zip(self.point,other.point))
                and all(t==u and abs(x-a)<=12 and abs(y-b)<=12
                        for (t,x,y),(u,a,b) in zip(self.rows,other.rows)))


def _english_confirmation(wide, mid):
    """Only called during our own pending skip. Preserve raw rows for the next frame."""
    blocked=Seen('未核实跳过剧情确认框，等待手动处理')
    panel=[(game_text.token(t),x,y) for t,x,y in mid]
    if len(panel)!=3:return blocked
    questions=[(t,x,y) for t,x,y in panel if game_text.skip_question(t)]
    cancel=[(x,y) for t,x,y in panel if t=='cancel']
    yes=[(x,y) for t,x,y in panel if t in ('confirm','ok','confirmskip')]
    if len(questions)!=1 or len(cancel)!=1 or len(yes)!=1:return blocked
    _,x,y=questions[0]
    left,ly=cancel[0]
    right,ry=yes[0]
    if not (770<=x<=1790 and 390<=y<min(ly,ry)-40 and 710<ry<1110
            and 500<=left<1240 and 1320<right<=2060 and abs(ly-ry)<=24):return blocked
    # The larger crop can expose a different question, a third button or a
    # charge warning outside the panel. No second reading can add authority.
    observed=set()
    for text,u,v in wide:
        key=game_text.token(text)
        if key=='notice' and 980<=u<=1580 and v<y:continue
        if key in observed or not any(key==t and abs(u-a)<=28 and abs(v-b)<=20 for t,a,b in panel):
            return blocked
        observed.add(key)
    return StoryConfirmation("确认跳过剧情","confirm",yes[0],rows=tuple(sorted(mid)+sorted(wide)))


def story(top, bottom, mid, cfg, pending):
    # A confirmation is valid only after our own skip operation.
    english=game_text.opening_enabled(cfg) and cfg.get('talk') is True
    if pending:
        if english and any(game_text.token(t) in ('confirm','cancel','ok','confirmskip')
                           or game_text.skip_question(t) for t,_,_ in mid+top):
            return _english_confirmation(top,mid)
        msg = "".join(t for t,_,_ in mid)
        yes = [(x,y) for t,x,y in mid if t in ("确定","确认","确认跳过")]
        cancel = [(x,y) for t,x,y in mid if t=="取消"]
        if _story_conflict(mid) or _story_conflict(top) or _mixed_questions(mid) or _mixed_questions(top):
            return Seen('剧情弹窗含其他操作，等待手动确认')
        if (len(yes)==len(cancel)==1 and 710<yes[0][1]<1110 and cancel[0][0]<1280<yes[0][0]
                and sum(t in ("确定","确认","确认跳过") for t,_,_ in top)<=1
                and sum(t=="取消" for t,_,_ in top)<=1
                and abs(yes[0][1]-cancel[0][1])<=24
                # Neither crop can introduce a third action or move a button.
                and all(any(t==key and abs(x-u)<=28 and abs(y-v)<=20 for key,u,v in mid
                            if key in ("取消","确定","确认","确认跳过"))
                        for t,x,y in top+mid if abs(y-yes[0][1])<=24 or t in ("取消","确定","确认","确认跳过"))
                and _CN_SKIP.search(msg)):
            return StoryConfirmation("确认跳过剧情","confirm",yes[0],rows=tuple(sorted(mid)+sorted(top)))
        if yes or cancel:return Seen('未核实跳过剧情确认框，等待手动处理')
        return Seen("等待跳过提示")
    skip = [(x,y) for t,x,y in top if t in ("跳过","跳过剧情","跳过动画","跳过对话","跳过Esc","Esc跳过")]
    if english:
        if game_text.control_conflict(top+bottom+mid,'story'):return Seen('剧情弹窗含其他操作，等待手动确认')
        controls={game_text.token(t) for t,_,_ in top}
        history=bool(controls & {'dialoguehistory','dialoguelog','storylog','dialoguerecord','autodialogue'}
                     or {'auto','history'}<=controls)
        skip.extend((x,y) for t,x,y in top if 0<y<235 and (0<x<860 or 1630<x<2560)
                    and (game_text.token(t) in ('skipstory','skipdialogue','skipcutscene','skipanimation')
                         or history and game_text.token(t) in ('skip','skipesc','escskip')))
        if len(skip)>1:return Seen('等待手动确认剧情控件')
        if history and not skip:
            advance=[(x,y) for t,x,y in bottom if 1020<y<1440 and 340<=x<=2540
                     and game_text.token(t) in ('continuedialogue','clicktocontinue','taptocontinue','nextline')]
            if any(len(t)>=2 and x>1440 for t,x,y in mid):return Seen('可能有选项，等待手动选择')
            if len(advance)==1:return Seen('推进剧情','next',advance[0])
            return Seen('对话中，等待提示')
    if (cfg['skip'] or cfg['talk']) and len(skip)==1:
        return Seen("跳过剧情","skip",skip[0])
    dialogue = any(t in ("自动","自动播放","对话记录","历史对话","回顾","对话回顾","对话历史","自动对话") for t,_,_ in top)
    cont = [(x,y) for t,x,y in bottom if t in ("继续对话","点击继续","点击屏幕继续","点击空白处继续","下一句","点击推进")]
    if cfg['talk'] and (dialogue or skip) and cont:
        return Seen("推进剧情","next",cont[0])
    if cfg['talk'] and dialogue and any(len(t)>=4 and y>1050 for t,x,y in bottom):
        if any(len(t)>=2 and x>1440 for t,x,y in mid):
            return Seen("可能有选项，等待手动选择")
        return Seen("对话字幕","space")
    return Seen("等待剧情控件" if not dialogue else "对话中，等待提示")


def story_summary(words, cfg):
    """The summary page shown after a story skip: 剧情梗概 + 继续观看/跳过剧情."""
    if not (cfg.get('skip') or cfg.get('talk')):return None
    if (_story_conflict(words) or '是否' in game_text.warning_text(words)
            or any(game_text.token(t) in ('确定','确认','取消','確認','確定',
            'confirm','ok','yes','no','cancel') for t,_,_ in words)):
        return None
    title=[(x,y) for t,x,y in words if t.startswith('剧情梗概')]
    watch=[(x,y) for t,x,y in words if t=='继续观看']
    skip=[(x,y) for t,x,y in words if t=='跳过剧情']
    if game_text.opening_enabled(cfg) and cfg.get('talk') is True:
        controls=[(game_text.token(t),x,y) for t,x,y in words]
        heading=[(x,y) for t,x,y in controls if t in ('storysummary','storysynopsis','storyrecap','plotsummary')]
        if heading:
            if (title or watch or skip or game_text.control_conflict(words,'story')
                    or any(t in ('confirm','ok','yes','no','确认') for t,_,_ in controls)
                    or sum(y>=1020 for _,_,y in controls)!=2):return None
            title=heading
            if not (750<=title[0][0]<=1810 and 350<=title[0][1]<=900):return None
            watch=[(x,y) for t,x,y in controls if t in ('continuewatching','keepwatching')]
            skip=[(x,y) for t,x,y in controls if t in ('skipstory','skipdialogue','skipcutscene','skip')]
    if len(title)!=1 or len(watch)!=1 or len(skip)!=1:return None
    tx,ty=title[0]
    wx,wy=watch[0]
    sx,sy=skip[0]
    # The two buttons share a row; the skip button is the right-hand one.
    # The rough layout is stable at the 2560x1440 reference size.
    if ty>=sy-40 or abs(wy-sy)>20 or wx>=sx:return None
    if sum(abs(y-sy)<=24 for _,_,y in words)!=2:return None
    if not (1380<=sx<=1950 and 1020<=sy<=1215):return None
    if not (500<=wx<=1180):return None
    return sx,sy


class Vision:
    def __init__(self):
        from ocr_runtime import acquire
        self.ocr = acquire()

    def read_digits(self,roi):
        """Read an already localized number. The detector often skips one digit."""
        if roi.size==0:return ''
        rows=self.ocr.ocr(np.ascontiguousarray(roi),det=False,cls=False)[0] or []
        if len(rows)!=1:return ''
        text,confidence=rows[0]
        return text if confidence>=.95 and re.fullmatch('[0-9]+',text) else ''

    def words(self, img, x, y, r, b, threshold=.83, scale=1.):
        roi = img[y:b,x:r]
        if roi.ndim==2:
            roi = cv2.cvtColor(roi,cv2.COLOR_GRAY2BGR)
        if scale != 1:
            roi = cv2.resize(roi,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
        rows = self.ocr.ocr(np.ascontiguousarray(roi),cls=False)[0] or []
        out=[]
        for box,(t,p) in rows:
            if p>=threshold:
                dx,dy=np.mean(box,axis=0)/scale
                out.append((re.sub(r"\s+","",t),x+round(dx),y+round(dy)))
        return out

    def scan(self, frame, cfg, pending=False):
        a = normalized(frame)
        g = cv2.cvtColor(a,cv2.COLOR_BGR2GRAY)
        world = match(g[90:190,1710:1850],"hud")[0]>.77 and match(g[90:190,2340:2540],"esc")[0]>.77
        if world:return Seen("探索中")
        if not (cfg['skip'] or cfg['talk']):return Seen("等待探索界面")
        arrows,(sx,sy)=match(g[30:180,2360:2540],"arrows")
        pause,_=match(g[30:180,2230:2370],"pause")
        tip,(tx,ty)=match(g[1250:1400,1210:1350],"tip")
        # The fast-forward/skip control is the double arrow at the top right.
        # Do not require the unrelated "..." tip alongside it: real dialogue
        # frames can have a ~0.99 arrow with tip only ~0.5. For a weaker arrow,
        # the adjacent pause button is enough corroboration; only clear
        # matches are used as click points.
        arrow_ok=arrows>=.68 or (arrows>=.55 and pause>=.65)
        arrow_point=locate(g,ANCHORS['arrows'],(2360,30,2540,180),.64) if arrow_ok else None
        if arrow_ok and arrow_point is None:
            h,w=ANCHORS['arrows'].shape
            arrow_point=(2360+sx+w//2,30+sy+h//2)
        if arrow_point:
            if cfg["skip"] or cfg["talk"]:
                return Seen("跳过剧情","skip",arrow_point)
            return Seen("剧情播放中")
        if pending:
            # A missed click leaves the fast-forward icon in place. Only
            # search for confirmation after the icon actually disappears.
            words=self.words(a,380,250,2220,1240,scale=.65)
            if STORY_RISK.search(''.join(t for t,_,_ in words)):
                return Seen('剧情弹窗含其他操作，等待手动确认')
            target=story_summary(words,cfg)
            if target:return Seen("剧情梗概 · 跳过剧情","skip",target)
            if any("剧情梗概" in t or "继续观看" in t for t,_,_ in words):
                return Seen("等待跳过提示")
            if (game_text.opening_enabled(cfg) and cfg.get('talk') is True and len(words)==3
                    and any(game_text.skip_question(t) for t,_,_ in words)):
                # A complete, isolated wide panel needs no second OCR pass on
                # this frame. Gate and worker still require fresh matching frames.
                return _english_confirmation([],words)
            return story(words,[],self.words(a,500,390,2060,1110,scale=.75),cfg,True)
        if pause>.78 and tip>.79 and cfg['talk']:
            return Seen("推进剧情","next",(1228+tx,1270+ty))
        top=self.words(a,0,0,860,235,scale=.8)+self.words(a,1630,0,2560,235,scale=.8)
        first=story(top,[],[],cfg,False)
        if not first.action and first.label=="等待剧情控件" and (cfg['skip'] or cfg['talk']):
            # A summary page has no top-right arrows or top skip text; its
            # title and buttons are lower in the frame.
            target=story_summary(self.words(a,380,250,2220,1240,scale=.65),cfg)
            if target:return Seen("剧情梗概 · 跳过剧情","skip",target)
        if first.action or not cfg['talk'] or first.label=="等待剧情控件" and not any('跳过' in t for t,_,_ in top):
            return first
        bottom=self.words(a,340,1020,2540,1440,scale=.69)
        mid=self.words(a,1340,490,2480,1030,scale=.65)
        return story(top,bottom,mid,cfg,False)
