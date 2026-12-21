"""城中漫游. All coordinates are relative to the normalized game viewport."""
from dataclasses import dataclass
from contextlib import contextmanager
import re
import cv2
import numpy as np

import daily_vision as dv


class ReviewRequired(RuntimeError):
    """Entry.run must not restart after an uncertain debit or write failure."""
    final=True


def resource_ledger(route):
    return getattr(vars(route).get('job'),'ledger',None)


def checkpoint(route,step):
    ledger=resource_ledger(route)
    if ledger is None:return
    try:ledger.checkpoint(step)
    except RuntimeError as exc:
        raise ReviewRequired(f'日常进度保存失败，已暂停 · {exc}') from exc


@contextmanager
def payment(route,resource,amount):
    """A receipt validated by the caller is the only path to commit."""
    ledger=resource_ledger(route)
    if ledger is not None:
        try:ledger.reserve(resource,amount)
        except RuntimeError as exc:
            raise ReviewRequired(f'日常消费未执行，已暂停 · {exc}') from exc
    try:
        yield
        if ledger is not None:ledger.commit(resource,amount)
    except Exception as exc:
        raise ReviewRequired(f'日常账单待核对，停止重复操作 · {exc}') from exc


TARGETS={f'累计消耗{dv.ENERGY_TARGET}点精力':('energy',dv.ENERGY_TARGET),'累计消耗10点空闲行程':('leisure',10),
         '使用任意1个消耗品':('item',1),'领取1次房产证券':('estate',1)}


@dataclass(frozen=True)
class Tasks:
    score:int
    entries:tuple
    go:tuple
    position:tuple


def parse_rows(score,rows,buttons):
    """Join title, progress and action by row, never by OCR result order."""
    found={}
    go=()
    for name,_,y in rows:
        if name not in TARGETS:continue
        key,total=TARGETS[name]
        amounts=[]
        for s,_,py in rows:
            m=re.fullmatch(r'进度(\d{1,3})/(\d{1,3})',s)
            if m and 39<=py-y<=55 and int(m[2])==total and int(m[1])<=total:
                amounts.append(int(m[1]))
        if len(amounts)!=1:continue
        if key in found:return None
        found[key]=amounts[0]
        if key=='item' and not amounts[0]:
            pts=[(1028,round(by/4)*4) for s,x,by in buttons
                 if s=='前往' and 1008<=x<=1048 and 14<=by-y<=28]
            if len(pts)==1:go=pts[0]
    position=tuple(sorted((s,round(y/8)) for s,x,y in rows if not s.startswith('进度')))
    return Tasks(score,tuple(sorted(found.items())),go,position)


def tasks(a,v):
    if dv.scene(a)!='roam':return None
    if dv.collected(a,100):return Tasks(100,(),(),())
    nums=[int(s) for s,x,y in v.words(a,204,511,307,572,.85,2.4) if re.fullmatch(r'\d{1,3}',s)]
    if len(nums)!=1:return Tasks(-1,(),(),())
    if nums[0]>=100:return Tasks(nums[0],(),(),())
    # An OCR reading lower than a tier already checked off is inconsistent.
    if any(nums[0]<t and dv.collected(a,t) for t in (20,40,60,80)):return Tasks(-1,(),(),())
    rows=v.words(a,350,191,628,577,.81,2)
    buttons=v.words(a,964,193,1090,577,.83,1.8) if any(s=='使用任意1个消耗品' for s,_,_ in rows) else []
    return parse_rows(nums[0],rows,buttons)


def finished_task(img,reader):
    """Match a completed row before spending any time on optional activities."""
    if dv.scene(img)!='roam':return None
    g=dv.gray(img)
    # A "前往" button occupies the same position as "领取" before completion.
    scores=cv2.matchTemplate(g[193:575,990:1066],dv.T['roam_claim'],cv2.TM_CCOEFF_NORMED)
    hits=np.where(scores.max(axis=1)>=.83)[0]
    if not len(hits):return ()
    y=int(hits[0])+193+dv.T['roam_claim'].shape[0]//2
    if not 231<=y<=532 or g[y-13:y+14,1004:1052].mean()<140:return None
    if not dv.locate(g,'roam_pts',(815,y-23,872,y+24),.80):return None
    rows=reader.words(img,354,y-48,697,y+48,.78,2.5)
    names=[s for s,x,v in rows if 12<=y-v<=32 and 362<=x<636]
    progress=[dv.number(s) for s,x,v in rows if 17<=v-y<=38 and 365<=x<530]
    if len(names)!=1 or len(progress)!=1:return None
    if not re.fullmatch(r'进度([1-9]\d{0,2})/\1',progress[0]):return None
    return names[0],1028,round(y/4)*4


def needs_coffee(score,found):
    return (0<=score<100 and 0<=found.get('energy',-1)<dv.ENERGY_TARGET and 0<=found.get('leisure',-1)<10)


def next_task(route,coffee,item):
    """Re-read the current row just before clicking. Never reuse a scrolled point."""
    if not (coffee or item):return ''
    read=lambda a:tasks(a,route.reader)
    seen={}
    score=None
    # Start where the player left the list. Seek its top, then scan down.
    direction='scroll_up'
    previous=None
    targets=['精力']+(['空闲行程'] if coffee else [])+(['消耗品'] if item else [])
    visited=set()
    for step in range(30):
        page=route.stable(read,'城中漫游任务列表未稳定')
        if not 0<=page.score<100 or (score is not None and page.score!=score):return ''
        score=page.score
        for k,n in page.entries:
            if k in seen and seen[k]!=n:return ''
            seen[k]=n
        energy=seen.get('energy')
        if energy is not None and energy>=dv.ENERGY_TARGET:return ''
        if coffee and needs_coffee(score,seen):return 'coffee'
        if item and energy is not None and page.go and dict(page.entries).get('item')==0:
            route.note('城中漫游 · 使用任意 1 个消耗品 · 前往背包')
            route.click(*page.go)
            return 'item'
        if (not coffee or seen.get('leisure')==10) and (
                not item or seen.get('item')==1):return ''
        if page.position==previous or (direction,page.position) in visited:
            if direction=='scroll_down':break
            direction='scroll_down'
        if step==14:direction='scroll_down'
        if not step:route.note(f'城中漫游 · 活跃 {score}/100，滚动核对'+ '、'.join(targets)+'任务')
        visited.add((direction,page.position))
        previous=page.position
        route.send(direction,(735,401),.32)
    route.note('城中漫游 · 未核对到可补活跃任务，停止滚动')
    return ''


def words(a,v,box):
    return [s for s,_,_ in v.words(a,*box,.82,2)]


def in_bag(a,v):
    return ('消耗品' in words(a,v,(0,0,158,74)) and
            words(a,v,(1044,627,1174,689))==['使用'])


def marked(a,x,y):
    return all((a[y-42:y+45,i:i+6].min(axis=2)>175).mean()>.16 for i in (x-47,x+41))


def green_food(a):
    # Rarity is the strip below the item, independent of the effect badge.
    hsv=cv2.cvtColor(a,cv2.COLOR_BGR2HSV)
    for y in range(135,630,110):
        for x in range(76,890,96):
            band=hsv[y+24:y+33,x-35:x+27]
            # The dark count strip excludes empty slots over a green backdrop.
            strip=hsv[y+37:y+46,x-34:x-15,2]
            if (cv2.countNonZero(cv2.inRange(band,(57,55,46),(86,180,172)))>285
                    and np.median(strip)<76):
                yield x,y


def stack_size(a,v,x,y):
    for scale in (3,4):
        values=[s for s,u,_ in v.words(a,x-33,y+35,x+33,y+52,.85,scale) if abs(u-x)<10]
        if len(values)==1 and re.fullmatch(r'[1-9]\d{0,3}',values[0]):
            return int(values[0])


def choose_food(a,v):
    if not in_bag(a,v):return None
    candidates=[]
    for x,y in green_food(a):
        n=stack_size(a,v,x,y)
        if n is None:return ()  # Unknown quantity might be the largest stack.
        candidates.append((x,y,n))
    if not candidates:return ()
    x,y,n=max(candidates,key=lambda p:p[2])
    return (x,y,n,marked(a,x,y),len(candidates))


def food_details(a,v,point):
    x,y,count,_,_=point
    if not in_bag(a,v) or not marked(a,x,y) or (x,y) not in green_food(a):return None
    line=cv2.cvtColor(a[226:233,952:1144],cv2.COLOR_BGR2HSV)
    if cv2.countNonZero(cv2.inRange(line,(38,66,94),(83,225,255)))<150:return None
    title=words(a,v,(929,91,1145,151))
    amount=words(a,v,(929,180,1026,226))
    if (len(title)==2 and title[1]=='消耗品' and len(amount)==1
            and re.fullmatch('[xX×]'+str(count),amount[0]) and stack_size(a,v,x,y)==count):
        return title[0]


def food_dialog(a,v,food):
    if food not in words(a,v,(232,122,590,264)):return None
    effect=''.join(words(a,v,(410,356,870,437)))
    if not effect or re.search('数量|购买|支付|兑换|出售|丢弃|分解|消耗金币|全部使用',effect):return None
    buttons=v.words(a,380,434,884,585,.82,2)
    if len(buttons)!=2:return None
    (left,x,y),(right,u,t)=sorted(buttons,key=lambda row:row[1])
    if ((left,right)==('取消','确认') and 492<=x<=554 and 725<=u<=792
            and abs(y-t)<6 and 446<=y<=562):
        # Centered modals shift relative to the HUD on 16:10.
        return ((round(x/4)*4,round(y/4)*4),(round(u/4)*4,round(t/4)*4))


def spent_one(a,v,point):
    x,y,n,_,slots=point
    if not in_bag(a,v):return False
    greens=list(green_food(a))
    if n==1:return len(greens)==slots-1
    return (x,y) in greens and stack_size(a,v,x,y)==n-1


def use_food(route):
    v=route.reader
    point=route.stable(lambda a:choose_food(a,v),'无法确认消耗品背包')
    if point:
        if not point[3]:route.click(*point[:2])
        food=route.stable(lambda a:food_details(a,v,point),'未确认绿色品质和物品数量，未使用')
        route.note(f'城中漫游 · {food} 有 {point[2]} 个，使用 1 个')
        # Some items are consumed immediately, without a confirmation dialog.
        with payment(route,'item',1):
            route.click(1108,659)
            def dialog(a):
                if spent_one(a,v,point):return ()
                return food_dialog(a,v,food)
            buttons=route.stable(dialog,'未确认物品弹窗或数量变化，不会重复使用')
            if buttons:
                route.click(*buttons[1])
                def after(a):
                    current=food_dialog(a,v,food)
                    if current:return current[0]
                    if in_bag(a,v):return ()
                cancel=route.stable(after,'使用结果待核对，不会重复确认')
                if cancel:route.click(*cancel)
            route.stable(lambda a:True if spent_one(a,v,point) else None,'库存未确认减少 1 个，不会重复使用')
        route.book.item_used=True
        checkpoint(route,'item')
        route.note(f'已核对 {food} · {point[2]} → {point[2]-1}')
    else:
        route.note('没有绿底物品或库存无法核对，跳过')
    route.stable(lambda a:True if in_bag(a,v) and dv.has(dv.gray(a),'home') else None,
                 '未确认背包的返回按钮')
    route.click(1182,41)
    route.page('world',timeout=15)


def run_coffee(route):
    """Run on the daily thread and share its stop event and game window."""
    from affairs import Affairs,CafeBot,Plan,screen_name,gray720,click720,ACTIVITY_CAP
    from coffee import Bridge,CONFIG,core
    cfg=core.load_config(CONFIG)
    route.cam.close()
    bridge=Bridge(route.h,cfg,route.stop,route.plan.background,lambda _:None,cursor_sync=route.plan.cursor_sync,
                  mouse_guard=route.plan.mouse_guard)
    old_stop=core.esc_pressed
    try:
        core.esc_pressed=lambda:not route.valid()
        bridge.coffee_click=True
        bot=CafeBot(cfg,retry_cursor=route.plan.cursor_sync)
        bot.screen=bot.input=bridge
        task=Affairs(bridge,bot,route.note,Plan('peak',1,ACTIVITY_CAP,daily_activity=True,
                                              retry_cursor=route.plan.cursor_sync),route.reader)
        # Affairs owns the actual claim click and verifies both coins and balance.
        task.ledger=resource_ledger(route)
        try:
            route.note(task.run())
        finally:
            if 10<=task.spent<=ACTIVITY_CAP:
                route.book.leisure=task.spent
                checkpoint(route,'coffee')
        # The reward page's exit returns to the business menu first.
        stage,frame=task.wait({'daily','peak','world'},15,'咖啡结算后未确认营业菜单')
        if stage!='world':
            if screen_name(gray720(frame))!=stage:raise RuntimeError('营业菜单状态变化')
            click720(bridge,1230,42)
        return task.spent
    finally:
        core.esc_pressed=old_stop
        bridge.close()
