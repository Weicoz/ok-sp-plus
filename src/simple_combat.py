"""Verify Silver Palace's built-in simplified combat mode through the window."""
from project_paths import ASSETS
from dataclasses import dataclass
import cv2
import numpy as np
from vision import Seen

with np.load(ASSETS / 'simple_hud.npz',allow_pickle=False) as src:
    T={k:src[k] for k in src}
NAMES=('操作模式','辅助化解','进攻辅助','自动释放处决','自动释放大招','自动释放切人')
EXPANSIONS={'展开'+name:('选择简化模式' if i==0 else '开启'+name) for i,name in enumerate(NAMES)}
ARROW_X=1221
VERIFIED='简化模式及五项辅助已确认 · 按 Esc 退出战斗设置'
LEAVE_MENU='按 Esc 关闭游戏菜单，返回大世界'


_verified_this_run=False


def verified_this_run():
    """A successful check covers the rest of this assistant process only."""
    return _verified_this_run


def remember_verified():
    """Remember a successful check until the assistant is restarted."""
    global _verified_this_run
    _verified_this_run=True


def forget_verified():
    """Reset the session mark (tests and an explicit in-process reset)."""
    global _verified_this_run
    _verified_this_run=False


def find(g,name,x,y,dx=5,dy=5,threshold=.76,contrast=.34):
    t=T[name]
    h,w=t.shape
    left=max(0,x-w//2-dx)
    top=max(0,y-h//2-dy)
    roi=g[top:y+h//2+dy+1,left:x+w//2+dx+1]
    if roi.shape[0]<h or roi.shape[1]<w:return 0
    _,score,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED))
    if score>=threshold and roi[v:v+h,u:u+w].std()>max(7,contrast*t.std()):
        return top+v+h//2
    return 0


def menu_gear(g):
    # A centred 16:10 menu can shift both top decorations together.
    title=find(g,'menu',238,202,dx=16,dy=55)
    gear=find(g,'gear',1039,217,dx=16,dy=55)
    if not title or not gear or abs(gear-title-15)>6:return 0
    return gear


SWITCH_TAB='切换战斗设置'
# Use only the outer selection ring, independent of the icon inside.
TAB_RING=T['tab_on'].copy()
cv2.circle(TAB_RING,(26,25),18,20,-1)


def selected_tab(g):
    strip=g[12:74,320:930]
    scores=cv2.matchTemplate(strip,TAB_RING,cv2.TM_CCOEFF_NORMED)
    xs=np.where(scores>=.54)[1]
    if not xs.size or np.ptp(xs)>6:return 0
    y,x=np.unravel_index(scores.argmax(),scores.shape)
    if strip[y:y+50,x:x+52].std()<.34*TAB_RING.std():return 0
    return int(320+x+26)


def combat_tab(g):
    # The strip shifts with the available tabs. Match the swords inside
    # the selected icon, excluding the surrounding selection ring.
    icon=T['tab_on'][11:39,12:40]
    strip=g[24:63,650:950]
    scores=cv2.matchTemplate(strip,icon,cv2.TM_CCOEFF_NORMED)
    xs=np.where(scores>=.73)[1]
    if not xs.size or np.ptp(xs)>6:return 0
    y,x=np.unravel_index(scores.argmax(),scores.shape)
    if strip[y:y+28,x:x+28].std()<.34*icon.std():return 0
    return int(650+x+14)


def page(g):
    if find(g,'config',50,43) and find(g,'close',1230,42):
        x=combat_tab(g)
        if not x:return ''
        selected=find(g,'tab_on',x,43)
        title=find(g,'combat',91,51)
        if selected and title:return 'combat'
        if not selected and not title:return 'settings'
        return ''
    if menu_gear(g):return 'menu'
    if find(g,'esc',1225,69,threshold=.69) and find(g,'f1',889,69,threshold=.67):return 'world'
    return ''


@dataclass(frozen=True)
class Step:
    label:str
    action:str=''
    x:int=0
    y:int=0

    def seen(self):
        return Seen(self.label,self.action,(2*self.x,2*self.y) if self.x else ())


def row_y(g,i):
    # Search by label. The scroll offset can be fractional.
    return find(g,'label'+str(i),80 if i<3 else 96,365,7,279,.78)


def inspect_settings(g,*,verified=False):
    y=row_y(g,0)
    if not y:
        if row_y(g,4) or row_y(g,5):return Step('上滚至操作模式','scroll_up',686,412)
        return None
    classic=find(g,'classic',1087,y)
    simple=find(g,'simple',1087,y)
    if bool(classic)==bool(simple):return None
    if classic:
        if find(g,'open',1221,y):
            if (find(g,'classic',1087,y+58,dy=7) and find(g,'selected',1220,y+58,dy=7)
                    and (opt:=find(g,'simple',1087,y+107,dy=8))):
                return Step('选择简化模式','click',1087,opt)
            return None
        if find(g,'shut',1221,y):return Step('展开操作模式','click',1087,y)
        return None
    if find(g,'open',1221,y):return Step('收起操作模式','click',1087,y)
    if not find(g,'shut',1221,y):return None
    # Handle an already open dropdown before scrolling. At the top of
    # the list the last row is still below the bottom of the viewport.
    rows=[row_y(g,i) for i in range(1,6) if y+65*i<=643]
    if any(abs(r-y-65*i)>4 for i,r in enumerate(rows,1)):return None
    # A dropdown can also open above its row, near the bottom of the list.
    opened=[i for i,r in enumerate(rows,1) if find(g,'open',1221,r)]
    if opened:
        if len(opened)!=1:return None
        idx=opened[0]
        r=rows[idx-1]
        on,off=find(g,'on',1087,r),find(g,'off',1087,r)
        if bool(on)==bool(off):return None
        for offset in (58,-107):
            up=find(g,'on',1087,r+offset,dy=10,threshold=.76,contrast=.24)
            if not up:continue
            down=find(g,'off',1087,up+49,dy=6,contrast=.24)
            if not down:continue
            selected_on=find(g,'selected',1220,up,dy=7)
            selected_off=find(g,'selected',1220,down,dy=7)
            if bool(selected_on)!=bool(on) or bool(selected_off)!=bool(off):continue
            if on:return Step('收起'+NAMES[idx],'click',1087,r)
            return Step('开启'+NAMES[idx],'click',1087,up)
        return None
    # A missed exit can reset the scroll position. Only a previous full
    # check permits a retry with the bottom row hidden.
    if len(rows)<5 and not verified:return Step('下滚检查自动释放切人','scroll_down',686,412)
    if len(rows)<4:return None
    # Verify defense last so opening its dropdown cannot cover unverified rows.
    for idx in (2,3,4,5,1):
        if idx>len(rows):continue
        r=rows[idx-1]
        if not find(g,'shut',1221,r):return None
        on,off=find(g,'on',1087,r),find(g,'off',1087,r)
        if bool(on)==bool(off):return None
        if not on:return Step('展开'+NAMES[idx],'click',1087,r)
    return Step(VERIFIED,'menu')


class SettingsUnchanged(RuntimeError):
    """Restarting the entry loop would otherwise reset the same click limit."""
    final=True


class Setup:
    """One transition per confirmed page. Never toggle a second time on a stale image."""
    def __init__(self):
        self.verified=False
        self.ready=False
        self.history=[]
        self.last=None
        self.count=0
        self.next_at=0
        self.deadline=None

    def suspend(self):
        self.deadline=None
        self.last=None
        self.count=0

    def preempt(self):
        """Drop an unfinished check when a story/dialogue page takes over."""
        self.deadline=None
        self.last=None
        self.count=0
        self.history=[]

    def propose(self,img):
        g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        state=page(g)
        if not state:
            # The game can collapse F1/Esc after loading or leaving combat.
            from daily_vision import compact
            if compact(img):state='world'
        if self.verified:
            if state=='world':return Step('自动战斗就绪')
            if state=='menu':return Step(LEAVE_MENU,'menu')
            if state=='combat' and self.history and self.history[-1].label==VERIFIED:
                step=inspect_settings(g,verified=True)
                if step and step.label==VERIFIED:return step
            # The final Esc from the game menu already returns to the world.
            # Do not gate progress on recognizing the (possibly folded) world
            # HUD again. If the menu is still visible it is handled above.
            if not state and self.history and self.history[-1].label==LEAVE_MENU:
                return Step('自动战斗就绪')
            return None
        if self.history and self.history[-1].label in EXPANSIONS:
            # A posted click is not proof the dropdown opened. Only a matching
            # option with its selection mark, or the same still-closed row,
            # can authorize another click. Never follow a shifted row.
            previous=self.history[-1]
            if state!='combat':return None
            current=inspect_settings(g)
            if current and current.label==EXPANSIONS[previous.label]:return current
            if current and current.label==previous.label and abs(current.y-previous.y)<=3:
                return Step(current.label,'click',ARROW_X,current.y)
            return None
        if state=='world':return Step('打开游戏菜单','menu')
        if state=='menu':return Step('打开游戏设置','click',1039,menu_gear(g))
        if state=='settings':
            current=selected_tab(g)
            if not current:return None
            # Tabs can scroll as a group. Use relative distance as the page
            # identity, and never send a key during an ambiguous transition.
            delta=combat_tab(g)-current
            remaining=round(abs(delta)/60)
            if not 1<=remaining<=9 or abs(abs(delta)-60*remaining)>12:return None
            key,action=('E','settings_next') if delta>0 else ('Q','settings_prev')
            return Step(f'{SWITCH_TAB} · {key} 键 · 相距 {remaining} 页',action)
        if state=='combat':return inspect_settings(g)
        return None

    def observe(self,img,now,step=None):
        if self.deadline is not None and now>self.deadline:
            if self.verified:raise RuntimeError('战斗设置已确认，但退出后未识别到大世界，请检查游戏画面')
            raise RuntimeError('未能核对简化模式和战斗辅助，请检查游戏界面和窗口权限')
        if now<self.next_at:return None
        if step is None:step=self.propose(img)
        if not step:
            self.last=None
            self.count=0
            return None
        if self.deadline is None:self.deadline=now+35
        self.count=self.count+1 if step==self.last else 1
        self.last=step
        if self.count<2:return None
        if not step.action:
            self.ready=True
            return step
        if self.history and self.history[-1].label==step.label and now<self.next_at+1.2:return None
        if step.action.startswith('scroll'):
            if sum(p.action.startswith('scroll') for p in self.history)>=5:
                raise RuntimeError('无法完整显示五项战斗设置，已暂停')
        elif step.label in (VERIFIED,LEAVE_MENU):
            # Esc is a toggle in the world. Retry only the same visible
            # layer, once, and allow a late return to the world after that.
            if step in self.history:
                if self.history[-1]!=step or self.history.count(step)>=2:return None
                if now<self.next_at+1.7:return None
        elif step.label.startswith(SWITCH_TAB):
            # A missed key may be retried once on the same stable tab.
            # A return to an earlier tab indicates a cycle, not a missed key.
            if self.history.count(step)>=2 or (step in self.history and self.history[-1]!=step):
                raise RuntimeError('Q/E 未能切到战斗设置，请检查游戏窗口 · '+step.label)
            if step in self.history and now<self.next_at+1.7:return None
        elif step.label in EXPANSIONS and any(x.label==step.label for x in self.history):
            if self.history[-1].label!=step.label or self.history[-1].x==ARROW_X:
                raise SettingsUnchanged('战斗设置 · '+step.label+'未生效，已暂停，请检查该下拉框')
        elif any(x.label==step.label for x in self.history):
            raise RuntimeError('操作后画面未按预期变化，已暂停 · '+step.label)
        return step

    def record(self,step,now):
        if step.label==VERIFIED and not self.verified:
            self.verified=True
            self.deadline=now+14
        self.history.append(step)
        self.next_at=now+.55
        self.last=None
        self.count=0
