"""Window-only navigation to the Red Vine table on the 1280 x 720 HUD."""
from project_paths import ASSETS

import cv2
import numpy as np

from affairs import gray720, interaction_key

from combat import active
from daily_vision import has,world_key
from simple_combat import menu_gear, page
from vision import locate, named_target
from vine_vision import BANK, match
from spcoffee.coffee_bot import BotError


with np.load(ASSETS / 'vine_access.npz',allow_pickle=False) as src:
    UI={name:src[name] for name in src.files}


def menu_target(g,reader=None):
    if not menu_gear(g):return None
    label=named_target(g,reader,'城中动向',UI['city_menu'],(235,339,366,445))
    icon=locate(g,UI['city_icon'],(156,317,298,446))
    if label and icon and 60<label[0]-icon[0]<86 and 5<label[1]-icon[1]<29:
        return label


def affairs_target(g,reader=None):
    if locate(g,UI['city_title'],(32,9,198,92)):
        return named_target(g,reader,'万能事务',UI['affairs'],(545,186,749,322))


def card_target(g,reader=None):
    if match(g,'menu',.77,(35,14,185,95)):
        return named_target(g,reader,'红藤秘弈',BANK['card'],(410,442,662,602))


def travel_target(g,reader=None):
    # The map side panel slides a few pixels before settling. Require the
    # same destination on the left and on the right, plus the travel button.
    if not locate(g,UI['destination'],(40,115,243,250),.74):return None
    if not match(g,'map',.76,(864,13,1131,107)):return None
    return named_target(g,reader,'快速移动',BANK['travel'],(950,580,1216,703),.74)


def world(g):
    if active(g):return False
    # After leaving the hotel the shortcut bar folds over bright scenery.
    # Require the same three world keycaps as daily navigation in that case.
    hud=page(g)
    # With the shortcuts expanded, Esc + F1 replace Alt. H and Tab can
    # appear as bare keycaps after a child desktop reconnect.
    if hud=='world':return world_key(g,'mini_h') or world_key(g,'mini_tab')
    if not hud and all(world_key(g,k) for k in ('mini_alt','mini_tab','mini_h')):return True
    if not has(g,'mini_h',.70):return False
    if not (has(g,'mini_tab',.70) or match(g,'venue',.85)):return False
    return has(g,'mini_alt',.70)


def movement_hud(g):
    # H may disappear over a bright background. The sign is checked separately.
    return world(g) or (not active(g) and has(g,'mini_tab',.70) and has(g,'mini_alt',.70))


def table_position(g):
    """An overhead sign authorizes a short step only, even at the top edge."""
    for key in ('venue_close','venue_front','venue_step','venue_mid','venue_far'):
        hit=locate(g,UI[key],(320,0,823,270),.73)
        if not hit:continue
        x,y=hit
        if not 360<=x<=755:continue
        if y<60 and key=='venue_close':return hit
        box=(x-35,max(0,y-68),x+35,y-6)
        if any(locate(g,UI[k],box,.66) for k in ('front_icon','near_icon','far_icon')):
            return hit


# The F row stays centred for both character heights. The overhead sign can
# be completely off screen. Reuse the lettering and icon at their HUD sizes.
TABLE_TEXT=cv2.resize(UI['venue_far'],None,fx=.77,fy=.77,interpolation=cv2.INTER_AREA)
TABLE_ICON=cv2.resize(UI['front_icon'],None,fx=.51,fy=.51,interpolation=cv2.INTER_AREA)


def marker(g,reader=None):
    if interaction_key(g,reader):
        if (locate(g,TABLE_TEXT,(698,360,775,392),.78)
                and locate(g,TABLE_ICON,(667,360,703,392),.76)
                and not active(g) and any(has(g,k,.70) for k in ('mini_h','mini_tab','mini_alt'))):
            return 'close'
        return None  # Different interaction or a partially rendered prompt.
    if movement_hud(g) and table_position(g):
        return 'near'


class Approach:
    """Allow slower characters extra short steps while the sign keeps moving."""
    def __init__(self,stall_limit):
        self.stall_limit=stall_limit
        self.steps=self.stalled=0
        self.anchor=None

    def advance(self,point):
        if point is None or self.steps>=10:return False
        if self.anchor is None or max(abs(a-b) for a,b in zip(self.anchor,point))>3:
            self.anchor=point
            self.stalled=0
        else:
            self.stalled+=1
        if self.stalled>=self.stall_limit:return False
        self.steps+=1
        return True


def same_entry(a,b):
    # OCR and template fallback can disagree by a pixel on the same label.
    if isinstance(a,tuple) and isinstance(b,tuple):
        return abs(a[0]-b[0])<=2 and abs(a[1]-b[1])<=2
    return bool(a) and a==b


def activate_entry(label,point,read_target,send,pause,report,*,retry=None):
    """Only for navigation labels and named F prompts. Never replay Esc or spending."""
    from screen import CaptureUnavailable,StaleFrame
    def read():
        try:return read_target()
        except (StaleFrame,CaptureUnavailable):return None

    # A label may be legible before the menu accepts input. Reacquire the
    # same page after the opening animation and use the latest stable point.
    for delay in (.5,.18,.18,.18,.18):
        pause(delay)
        current=read()
        if same_entry(current,point):break
        point=current
    else:
        raise BotError(f'「{label}」入口已变化，未操作')
    # A press interrupted after mouse-down, or a changed target during idle
    # recovery, is never eligible for the missed-click retry.
    if send(current) is False:return
    # Once the source disappears or even one observation is uncertain, only
    # wait for the destination. A missed click gets at most one retry.
    for delay in (.7,.75,.55):
        pause(delay)
        if not same_entry(read(),current):return
    report(f'「{label}」仍在原位，重试一次')
    (retry or send)(current)
    pause(.5)


def entrance(g,reader=None):
    if menu_target(g,reader):return 'game_menu'
    if affairs_target(g,reader):return 'city'
    if marker(g,reader):return 'venue'
    if world(g):return 'world'
    return ''


# Only the verified navigation buttons are eligible for a second click.
PATH={
    'world':('大世界 · 打开游戏菜单',None,'game_menu'),
    'game_menu':('游戏菜单 · 城中动向',menu_target,'city'),
    'city':('城中动向 · 万能事务',affairs_target,'affairs'),
    'affairs':('万能事务 · 红藤秘弈',card_target,'map'),
    'map':('红藤秘弈 · 快速移动到牌桌',travel_target,'venue'),
}


def reach_table(bot,state):
    while state in PATH:
        label,target,expected=PATH[state]
        if target is None:
            bot.wait(lambda a,g:entrance(g)=='world','未确认大世界，未发送菜单键',3)
            bot.report(label)
            bot.ui_gesture('world','prompt_verified',lambda:bot.b.interact('menu'))
            bot.pause(.4)
        else:
            point,_=bot.wait(lambda a,g:target(g,bot.v),f'未确认「{label}」入口，请检查游戏是否响应',12)
            bot.ui_finish('page_changed')
            bot.report(label)
            def current():
                return target(gray720(bot.sample()),bot.v)
            def send(p,offset=False):
                x,y=p
                if offset and state=='game_menu':x,y=x-38,y-17
                return bot.ui_click(state,'button_retry' if offset else 'prompt_verified',
                                    x,y,0,entry_check=lambda:same_entry(current(),p))
            activate_entry(label,point,current,send,bot.pause,bot.report,retry=lambda p:send(p,True))
            bot.report(f'已尝试「{label}」，等待目标页面')
        state=expected
    if state!='venue':
        raise BotError('未知的红藤入口')
    bot.report('等待牌桌标记 · 确认后靠近')
    bot.approach()
