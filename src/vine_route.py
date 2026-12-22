"""Red Vine progression only advances through a verified clear or an unlocked portrait."""
import re
import cv2
from vine_vision import BANK, match, corr
from spcoffee.coffee_bot import BotError


def character_page(g):
    if not (match(g,'role_heading') and match(g,'role_next') and match(g,'challenge')):
        return False
    # On entry the challenge button appears before the portrait animation
    # finishes. The first character has all three numbered portraits on the right.
    if match(g,'hero'):
        return all(match(g,'role_'+str(i),.75) for i in (2,3,4))
    return True


def actor(reader,a,g,menu):
    rect=(72,178,190,296) if menu else (210,470,336,615)
    for scale in (1.1,1.6,2.3):
        hits=[int(t) for t,_,_ in reader.words(a,*rect,.76,scale)
              if re.fullmatch(r'0?[1-5]',t.replace(' ',''))]
        if len(hits)==1:return hits[0]
    if match(g,'hero' if menu else 'hero_label'):return 1


def progress(reader,a,g):
    if not character_page(g):return None
    for scale in (2.3,4.0,1.6,3.0):
        label=''.join(t for t,_,_ in reader.words(a,1040,642,1210,686,.74,scale))
        m=re.search(r'(\d{1,2})\s*[/／]\s*(\d{1,2})',label)
        if m:
            cleared,total=int(m[1]),int(m[2])
            if 0<=cleared<=total and 1<=total<=12:return cleared,total
    return None


def _visible_roles(g):
    hits=[]
    for number in range(2,6):
        key='role_'+str(number)
        if key not in BANK:continue
        t=BANK[key]
        response=cv2.matchTemplate(g[55:160,20:1240],t,cv2.TM_CCOEFF_NORMED)
        _,score,_,(left,top)=cv2.minMaxLoc(response)
        if score>=.81:hits.append((number,float(score),left+20,top+55))
    # A blank/partial card can let one digit template light up at another
    # digit's slot; keep only the best-scoring role per location.
    at={}
    for number,score,x,y in hits:
        key=(x,y)
        if key not in at or score>at[key][1]:at[key]=(number,score,x,y)
    return [(number,x,y) for number,_,x,y in at.values()]


def current_from_cards(g):
    """Fallback for a character whose large number OCR was missed."""
    hits=sorted(number for number,_,_ in _visible_roles(g))
    return max(1,hits[0]-1) if hits else 0


def overview(reader,a,g,hero_hint=None):
    if not character_page(g):return
    hero=actor(reader,a,g,True)
    if not hero:hero=current_from_cards(g)
    if not hero and hero_hint:hero=hero_hint
    result=progress(reader,a,g)
    if not result:return
    return hero,result[0],result[1]


def next_portrait(g,current,max_role=4):
    """Request only a preview. A separate challenge button and clear count prove availability."""
    for number in range(current+1,max_role+1):
        if 'role_'+str(number) not in BANK:continue
        t=BANK['role_'+str(number)]
        response=cv2.matchTemplate(g[55:160,20:1240],t,cv2.TM_CCOEFF_NORMED)
        _,score,_,(left,top)=cv2.minMaxLoc(response)
        if score<.81:raise BotError(f'未认清角色 {number:02d} 的编号，未切换')
        x,y=left+38,top+71
        if x+86>=1280:raise BotError('未识别完整的角色卡片')
        lock=corr(g[y+377:y+435,x+19:x+86],BANK['role_lock'])
        if lock>.76:continue
        if lock>.53:raise BotError('角色锁定标志不确定，未切换')
        return number,x+39,y+190
    return (0,0,0)


def arrow_point():
    x,y=BANK['xy_role_next']
    h,w=BANK['role_next'].shape
    return int(x+w//2),int(y+h//2)


def _locked_text(reader,a):
    for box,scale,threshold in (((380,470,900,720),1.8,.76),((0,0,1280,720),1.2,.74)):
        words=reader.words(a,*box,threshold,scale)
        text=''.join(t for t,_,_ in words)
        if '未解锁' in text or '解锁条件' in text:return True
    return False


def _advance_progress(bot,hero,cleared,total):
    """New-style role page: read 已通关 x/y for each role, switch via right arrow.

    The newer game has five roles with three difficulties each and no level list.
    The 挑战 -> 开始竞秘 flow auto-selects the next uncleared difficulty.
    """
    reader=bot.v
    target=total
    arrow_retry=0
    for _ in range(10):
        if cleared>=target:
            old,old_cleared=hero,cleared
            expected=old+1
            bot.click(*arrow_point(),.8)
            def next_hero(a,g):
                info=overview(reader,a,g,expected)
                if not info:return
                who,count,den=info
                if den==8 or who==old:return
                return who,count,den
            try:
                (hero,cleared,total),img=bot.wait(next_hero,'未确认下一个角色',8)
            except BotError:
                raw=bot.sample()
                if _locked_text(reader,raw):return False
                if arrow_retry<1:
                    arrow_retry+=1
                    bot.report('角色页右箭头未生效 · 重试一次')
                    continue
                raise
            arrow_retry=0
            bot.report(f'角色 {old:02d} 已通关 {old_cleared}/{total}，切换到角色 {hero:02d}')
            continue
        def is_start(a,g):
            if match(g,'start'):return True
            words=reader.words(a,950,600,1250,700,.78,1.5)
            return any('开始竞秘' in t.replace(' ','') for t,_,_ in words)
        # The post-victory hero page can still be animating. Make sure the
        # challenge button is actually on a stable hero page, then retry a
        # missed click once if the page is unchanged.
        try:
            bot.wait(lambda a,g:character_page(g) and match(g,'challenge'),
                     '未确认角色页挑战按钮',5)
        except BotError:
            pass
        bot.click(1107,632,.65)
        for attempt in range(2):
            try:
                bot.wait(lambda a,g:'start' if is_start(a,g) else None,'未确认开始竞秘页面',10)
                break
            except BotError:
                raw=bot.sample()
                g=cv2.cvtColor(raw,cv2.COLOR_BGR2GRAY)
                if attempt==0 and character_page(g) and match(g,'challenge'):
                    bot.report('角色页挑战按钮未生效 · 重试一次')
                    bot.click(1107,632,.8)
                    continue
                raise
        bot.wait(is_start,'未确认开始竞秘按钮')
        bot.click(1118,660,.45)
        if hero:bot.current_level=(hero,cleared)
        bot.difficulty=cleared
        bot.report(f'逐关挑战 · 角色 {hero:02d} · 已通关 {cleared}/{total} · 目标 {target}/{total}')
        return True
    raise BotError('没有找到可继续的角色')


def level_y(i):
    return round(120+73.5*i)


def cleared(g):
    checks=[]
    for i in range(8):
        y=level_y(i)
        patch=g[y-17:y+17,39:90]
        checks.append(corr(patch,BANK['done_mark'])>.76)
    n=sum(checks)
    if checks!=[True]*n+[False]*(8-n):return None
    return n


def locked(g,i):
    y=level_y(i)
    return corr(g[y-17:y+17,39:90],BANK['level_lock'])>.61


def start_next(bot,initial,stage,selected):
    """Return False at the end. first is the next unplayed zero-based difficulty."""
    reader=bot.v
    previous=bot.current_level
    expected=None
    screen=initial
    if screen=='start':
        try:
            g=cv2.cvtColor(bot.sample(),cv2.COLOR_BGR2GRAY)
            if selected(g) is None and match(g,'start') and getattr(bot,'advance_total',None)!=8:
                bot.click(1118,660,.45)
                return True
        except (AttributeError,cv2.error):
            pass
    for _ in range(6):
        if screen=='hero':
            def menu(a,g):
                info=overview(reader,a,g,previous[0] if previous else None)
                if not info:return
                if expected is not None and info[0]!=expected:return
                if previous and expected is None:
                    if info[0]!=previous[0] or info[1]!=previous[1]+1:return
                return info
            (hero,first,total),img=bot.wait(menu,'角色或已通关数量未更新，未开局',12)
            if total!=8:
                bot.advance_total=total
                return _advance_progress(bot,hero,first,total)
            if first==8:
                def portrait(a,g):
                    if menu(a,g)==(hero,first,total):return next_portrait(g,hero)
                (next_id,x,y),_=bot.wait(portrait,'未确认下一名可用角色')
                if not next_id:return False
                bot.report(f'角色 {hero:02d} 已通关，切换到角色 {next_id:02d}')
                bot.click(x,y,.8)
                expected=next_id
                continue
            expected=hero
            bot.click(1107,632,.65)
        else:
            first=None

        def choice(a,g):
            active=selected(g)
            if active is None:return
            who=actor(reader,a,g,False)
            count=cleared(g)
            if who is None or count is None:return
            if expected is not None and who!=expected:return
            if first is not None and count!=first:return
            if previous and who==previous[0] and count!=previous[1]+1:return
            if previous and expected is None and who!=previous[0]:return
            if count<8 and locked(g,count):return
            return who,count,active
        (hero,index,active),img=bot.wait(choice,'未能确认下一关已解锁，未开局',10)
        if index==8:
            bot.wait(lambda a,g:choice(a,g)==(hero,index,active) and match(g,'level_back'),
                     '未确认关卡返回按钮')
            bot.click(1230,40,.65)
            expected=hero
            screen='hero'
            continue
        if active!=index:bot.click(106,level_y(index),.55)
        bot.wait(lambda a,g:choice(a,g)==(hero,index,index),'角色或目标关卡不一致，未开局')
        bot.current_level=(hero,index)
        bot.difficulty=index
        bot.report(f'逐关挑战 · 角色 {hero:02d} · 第 {index+1}/8 关')
        bot.click(1118,660,.5)
        return True
    raise BotError('没有找到可继续的关卡')
