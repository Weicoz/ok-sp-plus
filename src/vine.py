"""One round set of 红藤秘弈 through the existing window-only input bridge."""
import logging
import re
import time
from collections import Counter
from dataclasses import dataclass
import cv2
import numpy as np
from spcoffee import coffee_bot as core
from affairs import click720,color720,balance,fraction,digits,leisure_charge,round_checkpoint,ticket_cost
from vision import interaction_label
from screen import CaptureUnavailable,StaleFrame
from vine_rules import DEFAULT_STRATEGY,STRATEGIES,FACE_CARDS,Rules,mark_key,plan
from vine_roles import role_policy,apply_role_weights
from vine_entry import (PATH, Approach, activate_entry, entrance, marker, table_position,
                        reach_table, card_target, travel_target)
from vine_route import actor,character_page,cleared,locked,start_next
from vine_vision import (blank_prompt,counters,find,hand_size,informants,levels,lifted,match,positions,preview,
                         read_hand,quill_marks,shop_funds,shop_slot_empty,shop_refresh,store_offers,stamps,table,
                         stamp_symbol,stamp_caption,stamp_cards,unraised_cards)


@dataclass(frozen=True)
class VinePlan:
    MAX_ROUNDS=99
    MAX_SHARES=15
    rounds:int=1
    shop:bool=True
    shares:int=0
    claim:bool=False
    advice:bool=False
    cursor_sync:bool=False
    advance:bool=False
    retry_loss:bool=True
    budget:int=0
    auto_enter:bool=True
    strategy:str=DEFAULT_STRATEGY

    @property
    def until_empty(self):
        return self.claim and not self.shares and (not self.budget or self.rounds==0)

    @property
    def auto_shares(self):
        return self.claim and not self.shares

    @property
    def max_starts(self):
        if self.until_empty:return None
        # Each completed budgeted round must confirm at least one five-point share.
        return self.budget//5 if self.budget else self.rounds or self.MAX_ROUNDS

    def __post_init__(self):
        if self.strategy not in STRATEGIES:raise ValueError('未知红藤打法')
        if type(self.rounds)!=int or not 0<=self.rounds<=self.MAX_ROUNDS:
            raise ValueError(f'开局次数需为 0 至 {self.MAX_ROUNDS}')
        if type(self.budget)!=int or not 0<=self.budget<=300 or self.budget%5:
            raise ValueError('体力预算请填 5 至 300 的 5 的倍数')
        if type(self.shares)!=int or not 0<=self.shares<=self.MAX_SHARES:
            raise ValueError(f'选择 0 至 {self.MAX_SHARES} 份')
        if self.claim!=bool(self.budget or self.shares or self.until_empty) or (self.advice and self.claim):
            raise ValueError('领取设置与体力预算不一致')
        if self.shares and (self.budget or not self.rounds):raise ValueError('按份数领取时需指定开局次数，不能同时指定总预算')


# Purchases only use the temporary 秘密线索 shown at the card table.
COST={'孤行之冠':8,'三位之冠':4,'同心拉格':3,'五月拉格':3,'烟熏拉格':3,'双料拉格':3,
      '承继之冠':4,'赋权':3,'血亲之冠':4,'生息':2,'节俭':5,'偶数至上':6,
      '趋光':2,'长风之冠':5,'同谋':4,'三花拉格':3,
      '双射之冠':5,'饱和集':7,'首秀':5,'众者之冠':4,'流淌之冠':4,'四彩拉格':3,'琥珀拉格':3,'孤独拉格':3,
      '穷途之冠':5,'镜中之冠':5,'偶合之冠':4,'节律之冠':5,'完美拉格':3,
      '储君之冠':5,'安可':6,'公信之冠':6,
      '同盟':7,'挑剔':7,'同乐之冠':4,'金月之冠':8,'霜雪之冠':5,'血蔷之冠':5,
      '二进之冠':4,'苦修':10,'加冕':8,'辐射':3,'上流阶层':4,'孪生之冠':3,'双子之冠':3,
      '最后一战':11,'顺与从':8,'跳跃':7,'奇数至上':10,'特权':4,'默契之冠':9,
      '高等教育':5,'笼络':5,'偏爱之冠':7,'弃子之冠':3,'互斥集':3,'奇巧之冠':4,
      '白银生长':6,'全成就者':10,'守财奴':6,'强盗':6,'蛰伏者':7,'亲与爱':99}
# These shop effects commute. Track confirmed purchases even before we have
# matching in-hand icons for the new informants.
SHOP_EFFECTS={'同盟':'alliance','挑剔':'extra_draw','同乐之冠':'flush_mult',
              '金月之冠':'gold_moon','霜雪之冠':'snow','血蔷之冠':'rose_bonus',
              '储君之冠':'heir','安可':'encore','公信之冠':'trust',
              '穷途之冠':'spare','镜中之冠':'two_pair_mult','偶合之冠':'even_mult','节律之冠':'rhythm',
              '双射之冠':'pair_mult','饱和集':'five_mult','首秀':'debut','众者之冠':'triple_mult','流淌之冠':'run_mult'}
SHOP_EFFECTS.update({'三位之冠':'crown','承继之冠':'chain','血亲之冠':'blood',
                     '偶数至上':'even','节俭':'saving','同谋':'partners','长风之冠':'wind',
                     '二进之冠':'two_in','加冕':'coronation','上流阶层':'elite',
                     '孪生之冠':'twin','双子之冠':'pairs_plus','最后一战':'last_stand',
                     '顺与从':'straight_x3','奇数至上':'odd','默契之冠':'rapport',
                     '亲与爱':'love_flush','互斥集':'mutual','苦修':'kuxiu','辐射':'radiate',
                     '跳跃':'jump','特权':'hand_limit','高等教育':'education','笼络':'networking',
                     '偏爱之冠':'preferred','弃子之冠':'discard_child','奇巧之冠':'odd_chips',
                     '白银生长':'income','全成就者':'achiever','守财奴':'miser','强盗':'robber',
                     '蛰伏者':'dormant','孤行之冠':'orphan'})
SLOTS=set(SHOP_EFFECTS)
SEALS={'生息','趋光','赋权','升格','振翅','炼金','结晶','溢流','嬗变','衰变','献礼',
       '威慑','机遇','取悦','矫饰','结品','熄迹'}
# Only these three have tray icons, action templates and a known effect path.
# Buying an unmodelled seal would waste a slot: the stamp flow could not select it.
SUPPORTED_SEALS=('趋光','生息','赋权')

# Current-version informant ratings. Unmodelled or economy-only cards are left
# out until their effect is read reliably; buying them blind wastes slots.
INFORMANT_WEIGHTS={'双射之冠':16,'节俭':14,'二进之冠':13,'加冕':13,'同盟':12,
                   '穷途之冠':12,'孪生之冠':11,'饱和集':10,'同谋':10,'最后一战':10,
                   '上流阶层':9,'同乐之冠':9,'双子之冠':8,'顺与从':8,'储君之冠':8,'默契之冠':8,
                   '安可':7,'血亲之冠':7,'偶合之冠':7,'金月之冠':7,'霜雪之冠':7,
                   '长风之冠':7,'血蔷之冠':7,'首秀':7,'偶数至上':6,'奇数至上':6}


ROUND_STAGES={
    'begin':'回合开始','interlude':'回合过场','win':'回合胜利','shop':'桌边服务',
    'table':'牌桌','rules':'牌型表','stamp_popup':'印章详情','stamp_target':'印章选牌',
    'final_choice':'末回合结算选择',
    'informant_popup':'知情者详情',
    'loss':'失败结算','lost_options':'失败奖励','victory':'通关统计','claim':'通关奖励','skip_pending':'跳过奖励确认',
}


def stamp_popup(g,name):
    return (match(g,name+'_use',.80,(827,228,1068,277)) and
            match(g,'use',.78,(970,248,1179,292)))


OVERLAYS=('informant_popup','stamp_popup','stamp_target')


def table_overlay(g):
    if not (match(g,'hand8',.74) or match(g,'table',.80) or match(g,'table_suit',.90)):return ''
    names=('rose','moon','quill')
    if match(g,'stamp_back') and (stamp_symbol(g) or any(match(g,k+'_text',.87) for k in names)):
        return 'stamp_target'
    # The rules icon dims when the game loses focus. The stamp name and
    # Use button together remain readable on both rank and suit layouts.
    if table(g):
        if any(stamp_popup(g,k) for k in names):return 'stamp_popup'
        if not match(g,'rules_icon',.75):return ''
        if match(g,'sell',.84,(302,103,374,340)):return 'informant_popup'
        if match(g,'sell',.82,(1030,205,1174,258)) and match(g,'use',.78,(970,248,1179,292)):
            return 'stamp_popup'
    return ''


SIDE_PAGES={
    'roam_item':('红藤名束详情',966,165),
    'roam_got':('红藤漫游已获得道具',640,660),
    'roam':('红藤漫游',1230,40),
}


@dataclass(frozen=True)
class ExchangeGuide:
    x:int
    y:int


def guide_frame(g):
    # The illustration can animate. Check the two tall gold rails, not its contents.
    return all(np.mean(g[202:400:3,x-6:x+6].max(axis=1)>150)>.86 for x in (347,933))


def exchange_guide(reader,img,g):
    if not guide_frame(g):return None
    title=reader.words(img,357,85,590,189,.83,2)
    if len(title)!=1:return None
    text,x,y=title[0]
    if text not in ('红藤秘弈-内幕交换','红藤秘弈－内幕交换','红藤秘弈—内幕交换'):return None
    if not (432<=x<=489 and 105<=y<=171):return None
    caption=''.join(t for t,_,_ in reader.words(img,353,445,925,554,.80,1.65))
    if '可以前往内幕交换' not in caption or '桌边服务' not in caption:return None
    labels=reader.words(img,555,590,724,706,.83,2.5)
    if len(labels)!=1:return None
    text,x,y=labels[0]
    if text!='确定' or not (628<=x<=652 and 619<=y<=687):return None
    if np.mean(g[y-12:y+13,x-77:x+77]>155)<.75:return None
    return ExchangeGuide(x,y)


def final_buttons(g):
    # Both buttons sit on the same row as the ordinary blank-area prompt.
    # This only identifies a candidate. Read the captions before clicking.
    for x in (466,813):
        button=g[634:659,x-80:x+80]
        if np.mean(button<75)<.68 or np.count_nonzero(button>170)<30:return False
    return True


def settlement_target(reader,img,g):
    if stage(g)!='final_choice':return None
    rounds=[fraction(t[2:]) for t,x,y in reader.words(img,198,313,402,420,.80,2.5)
            if t.startswith('回合') and 366<=y<=405]
    if len(rounds)!=1 or not rounds[0] or rounds[0][0]!=rounds[0][1]:return None
    labels=reader.words(img,333,604,945,691,.80,2.5)
    left=[(x,y) for t,x,y in labels if t=='结算' and 417<=x<=515 and 634<=y<=658]
    right=[(x,y) for t,x,y in labels if t=='红藤尽头' and 760<=x<=866 and 634<=y<=658]
    if len(left)==len(right)==1 and abs(left[0][1]-right[0][1])<=5:
        return left[0]


def round_begin(g):
    # A 900p sub-session can shift the two captions by different amounts
    # when resampled. Only relax the title with both independent anchors.
    if match(g,'begin') and match(g,'foe'):return True
    return bool(find(g,'foe',.78,(842,327,944,375))
                and find(g,'begin',.59,(237,322,366,375))
                and blank_prompt(g) and not final_buttons(g))


def stage(g,reader=None):
    if match(g,'loss'):
        if match(g,'loss_again') and match(g,'loss_reward') and match(g,'chest'):return 'lost_options'
        if match(g,'loss_info') and match(g,'loss_continue'):return 'loss'
        # Newer failure statistics page has no old loss_info/buttons, only
        # the 竞秘失败 title and 点击空白处继续 prompt.
        if match(g,'loss_continue'):return 'loss'
        if loss_receipt(g):return 'loss_receipt'
        return ''
    if match(g,'success'):
        # The rewritten three-button victory page shifts 领取奖励 right by
        # ~56 px while 跳过并退出 / 重新挑战 take the old spots.  Locate the
        # button in the bottom band instead of requiring its old fixed xy.
        if match(g,'chest') and find(g,'claim',.78,(730,625,1000,700)):return 'claim'
        if retry_page(g):return 'receipt' if match(g,'received') else 'skipped'
        if match(g,'win_info') and match(g,'loss_continue') and not any(
                match(g,k) for k in ('claim','chest','retry','leave','skip')):return 'victory'
        return ''
    if round_begin(g):return 'begin'
    if match(g,'shop') and match(g,'next'):return 'shop'
    if match(g,'round') and match(g,'prize'):
        return 'final_choice' if final_buttons(g) else 'win'
    if match(g,'board') and match(g,'rules'):return 'rules'
    overlay=table_overlay(g)
    if overlay:return overlay
    if table(g):return 'table'
    if card_target(g,reader):return 'affairs'
    if travel_target(g,reader):return 'map'
    if character_page(g):return 'hero'
    if match(g,'game_title') and match(g,'difficulty') and match(g,'start'):return 'start'
    if match(g,'start'):return 'start'
    if match(g,'desk') and match(g,'blanks'):return 'interlude'
    if match(g,'roam_title') and match(g,'roam_label') and match(g,'roam_back'):return 'roam'
    if match(g,'vine_item') and match(g,'item_label') and match(g,'item_back'):return 'roam_item'
    if match(g,'roam_got') and match(g,'roam_card') and match(g,'roam_close'):return 'roam_got'
    if match(g,'loading_title') and match(g,'loading_corner',.68):return 'loading'
    return ''

def retry_page(g):
    # 重新挑战 and 领取 occupy the same coordinates on different panels.
    return (match(g,'success') and match(g,'retry') and match(g,'leave')
            and not match(g,'claim') and not match(g,'skip') and not match(g,'chest'))


def loss_receipt(g):
    return (match(g,'loss') and match(g,'received') and
            not any(match(g,k) for k in ('chest','loss_reward','claim','loss_continue')))


def skip_dialog(text):
    question=''.join(t for t,_,y in text if y<405)
    if '奖励' not in question or not any(t in question for t in ('放弃','跳过')):
        return None
    if any(t in question for t in ('购买','消耗','花费','确认领取','是否领取','支付','兑换')):
        return None
    choices=[(x,y) for t,x,y in text if t in ('确定','确认','跳过','放弃领取')
             and 425<=y<=534 and 480<=x<=924]
    if len(choices)==1:return ('skip',*choices[0])


def same_round_prompt(before,after):
    # The blank-area prompt stays in place while the round banner fades in.
    old,new=stage(before),stage(after)
    if old not in ('interlude','begin','win'):return False
    if new==old:return True
    if old=='interlude' and new=='begin':
        return match(before,'blanks') and blank_prompt(after) and not final_buttons(after)
    return (old=='interlude' and new in ('begin','win') and
            match(before,'blanks') and match(after,'blanks') and match(after,'desk'))


SUBMIT_POINTS={'play':(817,462),'discard':(461,462)}
SUBMIT_PIXELS={(2*x,2*y):action for action,(x,y) in SUBMIT_POINTS.items()}


def check_table_button(before,after,action):
    """A gold shimmer changes the fill while the lettering stays fixed."""
    from vine_vision import corr
    label='出牌' if action=='play' else '弃牌'
    if not all(match(g,action,.73) for g in (before,after)):
        return label+'按钮未核实',True
    x,_=SUBMIT_POINTS[action]
    # Compare the remaining count apart from the static button lettering.
    # Both images must have real text, not two matching blank regions.
    for title,region in ((label+'次数',np.s_[455:468,x+10:x+21]),
                         ('回合',np.s_[49:65,1094:1155]),
                         ('牌型预览',np.s_[65:83,590:693])):
        a,b=before[region],after[region]
        if min(a.std(),b.std())<12 or corr(b,a)<.94:
            return title+'变化或未核实',True
    return '',False


def delayed_click_check(a,b,pixel):
    """Return an explanation and whether a fresh frame can resolve uncertainty."""
    ga,gb=gray(a),gray(b)
    page=stage(ga) or entrance(ga)
    now=stage(gb) or entrance(gb)
    if pixel==(1280,1292) and page in ('interlude','begin','win') and same_round_prompt(ga,gb):
        return '',False
    if page!=now:
        if not now:return '暂时未识别到原页面',True
        return f'页面变化（{page or "未知"} → {now}）',False
    action=SUBMIT_PIXELS.get(pixel)
    if action and page!='table':return '未核实提交前牌桌',False
    if not page and guide_frame(ga):
        if not (1256<=pixel[0]<=1304 and 1238<=pixel[1]<=1374):
            return '教学页只能关闭提示',False
        title=np.s_[99:174,363:560]
        if not guide_frame(gb) or np.mean(cv2.absdiff(ga[title],gb[title])>40)>.03:
            return '内幕交换教学页已变化',False
    if page=='final_choice':
        if not (834<=pixel[0]<=1030 and 1268<=pixel[1]<=1316):
            return '末回合只能选择左侧结算',False
        if cv2.absdiff(ga[632:661,760:866],gb[632:661,760:866]).mean()>=14:
            return '末回合选项变化',True
    if page=='stamp_target' and pixel==(1610,1320):
        symbol=stamp_symbol(ga)
        if not symbol or stamp_symbol(gb)!=symbol:return '印章类型变化或未核实',True
        cards,picks=stamp_cards(a,ga)
        if not cards or not picks or stamp_cards(b,gb)!=(cards,picks):return '印章目标牌变化',True
        if not match(ga,'stamp_confirm') or not match(gb,'stamp_confirm'):return '印章确认按钮变化',True
        return '',False
    if pixel==(1604,1292) and page=='shop':
        return ('',False) if same_shop_next(ga,gb) else ('桌边商品或下一回合按钮未核实',True)
    if pixel==(2236,1320) and page=='start':
        return ('',False) if same_start_target(ga,gb) else ('角色或关卡未核实',True)
    x,y=pixel[0]//2,pixel[1]//2
    if page=='table':
        picked=lifted(ga)
        if picked!=lifted(gb):return '选牌状态变化',False
        original=read_hand(a,allow_selected=True)
        if not original:return '原手牌不完整',False
        cards=read_hand(b,allow_selected=True)
        if not cards:return '未重新读齐八张手牌',True
        if original!=cards:return '手牌变化',False
        if action:
            if not picked:return '没有选中的牌',False
            return check_table_button(ga,gb,action)
        # A hover animates the card under the pointer. Match the actual hand
        # and the lift state of the intended slot instead of its artwork.
        n=len(original)
        for j,left in enumerate(positions(n)):
            if (x,y)==(left+(29 if n==10 else 36),557 if j in picked else 588):
                return '',False
    crop=(slice(max(0,y-18),y+18),slice(max(0,x-45),x+45))
    if cv2.absdiff(ga[crop],gb[crop]).mean()>=14:return '点击位置画面变化',True
    return '',False


def same_shop_next(before,after):
    from vine_vision import corr
    if stage(before)!='shop' or stage(after)!='shop':return False
    # Ignore the gold gradient on Next only. Check its lettering, balance
    # and the four offer slots independently while the cursor was busy.
    for x,y,r,b in ((237,29,271,55),(770,635,838,655)):
        a=before[y:b,x:r]
        if a.std()<8 or corr(after[y:b,x:r],a)<.94:return False
    for x in (295,655):
        for y in (189,338):
            tile=np.s_[y:y+128,x:x+97]
            if np.mean(cv2.absdiff(before[tile],after[tile])>34)>.035:return False
    return True


def same_start_target(before,after):
    """The gold glint animates even while the same Start button is idle."""
    from vine_vision import corr
    level=selected_difficulty(before)
    if level is None or selected_difficulty(after)!=level:return False
    count=cleared(before)
    if count is None or cleared(after)!=count or locked(before,level) or locked(after,level):return False
    # Both frames already match the start button. Recheck character and stage title.
    return all(before[y:b,x:r].std()>8 and corr(after[y:b,x:r],before[y:b,x:r])>.88
               for x,y,r,b in ((210,470,474,612),(966,65,1190,114)))


def selected_difficulty(g):
    if stage(g)!='start':return None
    found=[i for i in range(8) if match(g,'edge',.76,
           (26,round(119+73.5*i),70,round(160+73.5*i)))]
    return found[0] if len(found)==1 else None


def bill(v,img,failed=False):
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    # Loss has three buttons, placing the fee and claim 64 px farther right.
    dx=64 if failed else 0
    if stage(g)!=('lost_options' if failed else 'claim'):return None
    # New reward page shifts the cost label right; old layout still matches.
    if not match(g,'fee',.75,(730+dx,600,980+dx,650)):return None
    pair=fraction(digits(v,img,(585,388,692,415)))
    money=balance(v,img)
    if not pair or money is None:return None
    n,limit=pair
    # The updated page allows up to 15 reward shares (old pages capped at 6).
    if not 1<=n<=limit<=VinePlan.MAX_SHARES:return None
    if digits(v,img,(590,481,689,505))!=str(n*5000):return None
    # The two-button layout also supports 7–15 shares. Its cost is left of
    # the three-button OCR box and outside the six old templates.
    fee=ticket_cost(v,img,g,790+dx,924+dx)
    if fee:
        return (n,limit,money) if fee==str(n*5) else None
    # The single digit 5 often disappears from the OCR detector.
    from vine_vision import BANK,corr
    scores=sorted(((corr(g[612:638,793+dx:856+dx],BANK['cost'+str(k)]),k) for k in range(1,7)),reverse=True)
    old_ok=(scores[0][1]==n and scores[0][0]>=.86 and scores[0][0]-scores[1][0]>=.018
            and (n<=1 or digits(v,img,(830+dx,612,868+dx,640))==str(n*5)))
    # New page: 消耗：<cost> at x≈865..940, cost is always n×5 (75 for 15).
    new_ok=False
    try:
        fee=digits(v,img,(865,608,940,642))
        new_ok=bool(re.fullmatch(r'\d{1,3}',fee)) and int(fee)==n*5
    except Exception:
        pass
    if not (old_ok or new_ok):return None
    return n,limit,money


LAGERS={'族中秘闻':'完美拉格','同族':'同心拉格','三二互证':'烟熏拉格','四家族':'四彩拉格',
        '连环':'五月拉格','三方':'三花拉格','双发':'双料拉格','成对':'琥珀拉格','散证':'孤独拉格'}
CLASSIC_SHOP=('公信之冠','同谋','节俭','偶数至上','首秀','储君之冠','安可','双射之冠','流淌之冠','众者之冠','饱和集',
               '穷途之冠','偶合之冠','镜中之冠','节律之冠','长风之冠','血亲之冠','三位之冠','承继之冠',
               '同心拉格','五月拉格','烟熏拉格','双料拉格','三花拉格',
               '琥珀拉格','四彩拉格','孤独拉格','完美拉格')


def route_lagers(played):
    """Only upgrade patterns the run actually plays; never collect every lager."""
    main=[name for name,_ in played.most_common(2) if name in LAGERS and played[name]>=2]
    if len(main)<2:
        for name in ('同族','成对','双发'):
            if name not in main:main.append(name)
            if len(main)>=2:break
    return tuple(LAGERS[name] for name in main if name in LAGERS)


def informant_limit(v,img):
    """Read the live 知情者上限 from the HUD (05 can show 4/4 or 4/5)."""
    try:
        text=''.join(t for t,_,_ in v.words(img,118,116,390,194,.78,3)).replace(' ','')
        m=re.search(r'知情者(\d+)[/／](\d+)',text)
        return int(m.group(2)) if m else None
    except Exception:
        return None


# Growth routes use actual offers and prices. Difficulty is zero-based in the UI.
GROWTH_PRIORITIES={
    1:('上流阶层','血亲之冠','二进之冠','双射之冠','偶合之冠','同心拉格','烟熏拉格','琥珀拉格'),
    2:('二进之冠','穷途之冠','双射之冠','同谋','储君之冠','长风之冠','琥珀拉格','烟熏拉格','双料拉格','同心拉格'),
    3:('同乐之冠','饱和集','默契之冠','节俭','长风之冠','同心拉格','烟熏拉格','双料拉格','血蔷之冠'),
    4:('血亲之冠','双射之冠','储君之冠','烟熏拉格','同心拉格','双料拉格','琥珀拉格'),
    5:('同乐之冠','同谋','同盟','同心拉格','琥珀拉格','烟熏拉格','饱和集','双射之冠','穷途之冠','偶合之冠','金月之冠'),
}


def shop_order(strategy,played,owned=(),hero=None,difficulty=None):
    if strategy=='classic':return CLASSIC_SHOP
    if strategy=='growth':
        priority=GROWTH_PRIORITIES.get(hero,())
        if hero==5 and difficulty==2:
            priority=('饱和集','同谋','同乐之冠','同盟','金月之冠','同心拉格','琥珀拉格','烟熏拉格')
        fallback=shop_order('smart',played,owned,hero)
        return tuple(dict.fromkeys(n for n in ('孤行之冠',)+priority+fallback if n not in SEALS))
    held=set(owned or ())
    weights=dict(INFORMANT_WEIGHTS)
    # Prefer a coherent pair or flush package once its core is owned.
    if '双射之冠' in held:
        weights.update({'双子之冠':13,'孪生之冠':13,'默契之冠':13,'二进之冠':13})
    if '同盟' in held:
        weights.update({'血亲之冠':12,'同乐之冠':12,'金月之冠':10,'霜雪之冠':10,
                        '长风之冠':10,'血蔷之冠':10})
    if '加冕' in held:weights['安可']=13
    if '上流阶层' in held:weights['首秀']=11
    weights=apply_role_weights(weights,hero)
    priority=sorted(weights,key=lambda name:(-weights[name],list(weights).index(name)))
    route=route_lagers(played)
    policy=role_policy(hero)
    primary=route
    if policy and policy.lagers:primary=tuple(dict.fromkeys(policy.lagers+route))
    if strategy=='flush':
        primary=tuple(dict.fromkeys(('同心拉格','完美拉格')+primary))
    lagers=primary
    if strategy=='smart':
        lagers=tuple(dict.fromkeys(primary+('同心拉格','烟熏拉格')))
    extras=[name for name in lagers if name not in primary]
    core=[name for name in (policy.core if policy else ()) if name in priority]
    rest=[name for name in priority if name not in core]
    # Score upgrades come before general informants once the hand's route is
    # known: the route lagers are cheap and multiply every later play, while
    # seals were previously missing from the order altogether.
    return tuple(dict.fromkeys(tuple(core)+tuple(primary)+tuple(SUPPORTED_SEALS)
                               +tuple(extras)+tuple(rest)))


def shop_pick(v,img,bought,order=CLASSIC_SHOP):
    cash=shop_funds(v,img)
    if not cash:return None
    options=store_offers(v,img)
    slot_cache={}
    def slot_text(name):
        if name in slot_cache:return slot_cache[name]
        if name in SLOTS:
            boxes=(((148,136,289,173),3),((118,116,390,194),3),
                   ((118,116,390,194),2.5),((118,116,390,194),4))
            pattern=r'知情者(\d+)[/／](\d+)'
        else:
            boxes=(((1000,266,1162,307),3),((970,246,1210,328),3))
            pattern=r'火漆印章(\d+)[/／](\d+)'
        for box,scale in boxes:
            text=''.join(t for t,_,_ in v.words(img,*box,.78,scale)).replace(' ','')
            slot_cache[name]=text
            if re.search(pattern,text):return text
        return slot_cache.get(name,'')
    # Do not replace or sell an existing informant. Buy only the current
    # version's high-value informants and on-route lagers from shop_order.
    for name in order:
        for title,cost,x,y in options:
            # Use the price actually read from the current game screen; the
            # card database can lag behind a patch (e.g. 11 vs 12).
            if title!=name or not 1<=cost<=18 or cash<cost or name in bought:continue
            if name in SLOTS|SEALS:
                text=slot_text(name)
                m=re.search(r'知情者(\d+)[/／](\d+)',text) if name in SLOTS else re.search(r'火漆印章(\d+)[/／](\d+)',text)
                if not m:continue
                have,cap=map(int,m.groups())
                if not 0<=have<cap or not 1<=cap<=8:continue
            return name,x,y,cash,cost
    return None


def gray(a):
    return cv2.cvtColor(a,cv2.COLOR_BGR2GRAY)


def require(ok,reason):
    if not ok:raise core.BotError(reason)


RECHECK_DELAY=.6
RECHECK_NOTE=f'识别复核 · 等待 {RECHECK_DELAY:g} 秒，画面稳定后自动继续'
RESUME_NOTE='识别复核 · 连续两帧已核实，继续当前步骤'


class FrameTimeout(core.BotError):
    """No stable match, distinct from a stop request or an input failure."""


class ResumablePageChange(core.BotError):
    """A click was blocked because an accidental touch changed the page.

    Vine's state loop can re-read the new screen and continue. No click was
    sent by this attempt, so it is safe to resume from the recognized page.
    """


class Vine:
    def __init__(self,bridge,report,options,reader):
        self.name = '红藤秘弈'
        self.b=bridge
        self.report=report
        self.b.vine_report=report
        self.b.unpaid_vine=not options.claim and not options.advice
        self.skipped_seals=set()
        self.exchange_closed=False
        self.opt=options
        if options.cursor_sync and not options.advice:self.b.cursor_sync=True
        self.v=reader
        self.done=self.spent=self.started=0
        self.rhythm_runs=0
        self.upgrades=0
        self.seen=set()
        self.played=Counter()
        self.current_level=None
        self.difficulty=None
        self.owned=set()
        self.unscored=0
        self.pending_growth=None
        self.marks={}
        self.last_play=None

    def pause(self,t):
        if self.b.stop.wait(t):raise core.AbortRequested('已停止红藤秘弈')

    def sample(self):
        raw=self.b.raw()
        require(raw.shape[1]>=1280,'红藤秘弈需要至少 1280 × 720')
        return color720(raw)

    def poll(self,probe,timeout,stable):
        end=time.monotonic()+timeout
        last=None
        hits=0
        missing=False
        extended=False
        while True:
            now=time.monotonic()
            # A WGC + HDR fallback can spend 3 s obtaining just one frame.
            # Finish an interrupted read or a pending match, never replay input.
            if now>=end:
                if now>=end+6 or not (missing or hits):break
                if not extended:
                    self.report('识别复核 · 等待采集恢复并核对连续画面')
                    extended=True
            self.pause(.075)
            try:a=self.sample()
            except (StaleFrame,CaptureUnavailable):
                hits=0
                missing=True
                continue
            missing=False
            result=probe(a,gray(a))
            if extended and hits and result!=last:break
            hits=hits+1 if result and result==last else int(bool(result))
            if hits>=stable:return result,a
            last=result
        return None

    def wait(self,probe,reason,timeout=5,stable=2):
        # This one-time tutorial can interrupt entry, settlement or level selection.
        # Resume the same wait after dismissal without replaying its preceding action.
        if not self.opt.advice and not self.exchange_closed:
            def observe(a,g):
                return probe(a,g) or exchange_guide(self.v,a,g)
            found=self.wait_stable(observe,reason,timeout,stable)
            guide=found[0]
            if not isinstance(guide,ExchangeGuide):return found
            self.report('关闭「红藤秘弈-内幕交换」教学提示，继续当前步骤')
            self.exchange_closed=True
            self.click(guide.x,guide.y,.45)
        return self.wait_stable(probe,reason,timeout,stable)

    def wait_stable(self,probe,reason,timeout,stable):
        found=self.poll(probe,timeout,stable)
        if found:return found
        # Repeat only the read, never the action that led here. Discard all
        # earlier hits. F8, invalid windows and spending guards still abort.
        self.report(RECHECK_NOTE)
        self.pause(RECHECK_DELAY)
        found=self.poll(probe,3,max(2,stable))
        if not found:raise FrameTimeout(reason)
        self.report(RESUME_NOTE)
        return found

    def click(self,x,y,delay=.19,*,entry_check=None):
        sent=click720(self.b,x,y,**({'entry_check':entry_check} if entry_check else {}))
        self.pause(delay)
        return sent

    def continue_round(self,page,img):
        original=gray(img)
        current=gray(self.sample())
        if not same_round_prompt(original,current):
            self.report('识别复核 · 回合画面已变化，取消旧点击并重新识别')
            return False
        if page=='begin':self.report('识别复核 · 回合开始，点击空白处继续')
        self.click(640,646,.45,entry_check=lambda:same_round_prompt(original,gray(self.sample())))
        if page!='begin':return True
        # Only the same opening banner may be tapped twice. Never repeat
        # the shop, a play, a reward or a settlement to recover a missed tap.
        def banner(g):
            return (blank_prompt(g) and not final_buttons(g)
                    and cv2.absdiff(original[368:402,240:380],g[368:402,240:380]).mean()<10)
        def unchanged():
            g=gray(self.sample())
            return stage(g)=='begin' and banner(g)
        # The two titles can fade in before the blank-area hint. A single
        # unavailable or transitional frame should not cost the entire turn.
        hits=0
        for delay in (0,.28,.18,.18,.18,.18):
            if delay:self.pause(delay)
            try:g=gray(self.sample())
            except (StaleFrame,CaptureUnavailable):
                hits=0
                continue
            page=stage(g)
            if page and page!='begin':return True
            hits=hits+1 if page=='begin' and banner(g) else 0
            if hits>=2:break
        else:return True
        self.report('识别复核 · 回合开始仍在原位，补点空白处一次')
        self.click(640,646,.45,entry_check=unchanged)
        return True

    def approach(self):
        def position(a,g):
            if stage(g) in ('hero','start'):return 'entered'
            return marker(g,self.v)

        walk=Approach(stall_limit=5)
        while True:
            state,img=self.wait(position,f'未确认红藤秘弈牌桌标记或 {interaction_label()} 提示，请面向牌桌重试',
                                45 if not walk.steps else 4)
            if state=='entered':return
            if state=='close':
                self.report(f'已靠近红藤秘弈牌桌 · 按 {interaction_label()} 进入')
                activate_entry(f'{interaction_label()} 红藤秘弈',True,lambda:marker(gray(self.sample()),self.v)=='close',
                               lambda _:self.b.interact('F'),self.pause,self.report)
                self.wait(lambda a,g:stage(g) in ('hero','start'),
                          '未进入角色或关卡页，请走近牌桌后重试',12)
                return
            if not walk.advance(table_position(gray(img))):
                raise core.BotError('未出现红藤秘弈交互提示，已停止前进')
            self.report(f'正在走向牌桌 · 第 {walk.steps} 步')
            self.b.interact('near')
            self.pause(.35)

    def same_difficulty(self,state):
        if state=='hero':
            require(stage(gray(self.sample()))=='hero','未确认红蔷薇入口')
            self.click(1107,632,.5)
        def here(a,g):
            current=selected_difficulty(g)
            if current is None or cleared(g) is None or locked(g,current):return
            who=actor(self.v,a,g,False)
            if not who or (self.current_level and who!=self.current_level[0]):return
            if self.difficulty is not None and locked(g,self.difficulty):return
            return who,current
        (who,current),_=self.wait(here,'未识别原角色和所选难度')
        if self.difficulty is None:
            # A mid-round start has no earlier level screen to restore.
            self.difficulty=current
            self.current_level=(who,current)
            self.report(f'沿用游戏当前选中关卡 · 角色 {who:02d} · 第 {current+1}/8 关')
        if current!=self.difficulty:
            self.click(106,round(120+73.5*self.difficulty),.4)
        self.wait(lambda a,g:here(a,g)==(who,self.difficulty),'未能恢复本局难度，未开局')
        self.click(1118,660,.5)

    def settlement(self,failed=False):
        opt=self.opt
        require(not failed or opt.auto_shares,'未开启自动领奖，不领取失败奖励')
        if not opt.claim:
            point=None
            def skip(a,g):
                nonlocal point
                if stage(g)!='claim':return None
                point=find(g,'skip',.78,(300,625,1000,700))
                return point
            point,_=self.wait(skip,'未确认跳过按钮，未领取')
            # New page's 跳过并退出 sits left of the old slot; keep the old
            # click for the old layout and use the located centre for the new.
            self.click(*(point if point[0]<430 else (468,659)),.35)
            self.report('已选择跳过体力奖励')
            return
        cap=None if opt.until_empty else opt.budget or opt.rounds*opt.shares*5
        def read(a):return bill(self.v,a,failed) if failed else bill(self.v,a)
        def probe(a,g):
            current=read(a)
            # A disabled claim button may hide the fee or the share selector.
            if current is None and opt.auto_shares and stage(g)==('lost_options' if failed else 'claim'):
                money=balance(self.v,a)
                if money is not None and money<5:return 0,0,money
            return current
        reason='未核对到份数、费用、奖励和余额，未领取'
        current,img=self.wait(probe,reason)
        n,limit,money=current
        if opt.auto_shares and money<5:return money
        available=money if cap is None else min(money,cap-self.spent)
        desired=min(limit,available//5) if opt.auto_shares else opt.shares
        require(1<=desired<=limit and available>=desired*5,'份数上限或空闲行程不足，未领取')
        if n>desired:self.report(f'空闲行程可用 {available} 点 · 领取倍数从 {n} 调至 {desired}')
        more=n<desired
        for _ in range(abs(desired-n)):
            require(match(gray(img),'more' if more else 'less',.74),'未确认加减按钮，未领取')
            require(read(self.sample())==current,'账单变化，未调节份数')
            self.click(753 if more else 530,350,.27,entry_check=lambda:read(self.sample())==current)
            current,img=self.wait(probe,reason)
            n+=1 if more else -1
            require(current==(n,limit,money),'份数或余额未按预期变化，未领取')
        require(n==desired and (cap is None or self.spent+n*5<=cap),'超过本次领取上限')
        require(read(self.sample())==current,'账单变化，未领取')
        self.report(f'核对完成 · {n} 份 · 消耗 {n*5} 点 · {n*5000:,} 银币')
        # The cursor may wait for the user to finish moving. If delayed, check
        # the entire bill again in the bridge, not just the button graphic.
        claim_point=(872 if failed else 808,659)
        if not failed:
            found=find(gray(self.sample()),'claim',.78,(730,625,1000,700))
            if found and found[0]>840:claim_point=found
        def paid(a,g):
            return ((loss_receipt(g) if failed else stage(g)=='receipt') and balance(self.v,a)==money-n*5 and
                    any(t==str(n*5000) for t,_,_ in self.v.words(a,340,382,935,425,.76,3)))
        with leisure_charge(getattr(self,'ledger',None),n*5,protect_receipt=True):
            self.b.payment_check=lambda frame:read(frame)==current
            try:
                self.click(*claim_point,.4,entry_check=lambda:read(self.sample())==current)
            finally:self.b.payment_check=None
            self.wait(paid,'已点击领取，未确认到账。请手动核对，不会重复领取',12)
        self.spent+=5*n
        spend=str(self.spent) if cap is None else f'{self.spent}/{cap}'
        self.report(f'已核对到账 · 累计消耗 {spend} 点 · 剩余 {money-n*5} 点')
        return money-n*5

    def set_selection(self,cards,chosen,goal):
        # Only ordinary card toggles can be retried. Identify all eight
        # faces and lifted slots, independent of hover and scenery animation.
        n=len(cards)
        require(n in (8,10) and len(set(goal))==len(goal) and all(0<=i<n for i in goal),
                '未核实八张手牌或目标牌位，未选牌')
        xs=positions(n)
        off=29 if n==10 else 36
        def selection(a,g):
            page=stage(g)
            if page in OVERLAYS:raise ResumablePageChange('选牌期间打开道具详情，取消原点击')
            if page=='table' and read_hand(a,allow_selected=True,known=cards)==cards:
                return lifted(g)
        _,img=self.wait(lambda a,g:selection(a,g)==chosen,'手牌或选牌与计划不符，未操作',3)
        removals=[j for j in reversed(chosen) if j not in goal]
        additions=[j for j in goal if j not in chosen]
        for j in removals+additions:
            remove=j in chosen
            target=tuple(i for i in chosen if i!=j) if remove else tuple(sorted((*chosen,j)))
            img=self._toggle_card(j,xs[j]+off,chosen,target,selection)
            chosen=target
        return img

    def _toggle_card(self,j,x,chosen,target,selection):
        """Use one retry policy for fully read hands and lift-only recovery."""
        remove=j in chosen
        action='取消选择' if remove else '选中'
        last=None
        def result(a,g):
            nonlocal last
            last=seen=selection(a,g)
            if seen==target:return 'done'
            if seen==chosen and time.monotonic()>=retry_at:return 'missed'
        def already_done(a):
            return selection(a,gray(a))==target
        for attempt in range(3):
            if attempt:
                # A slow release can land between the timeout and the retry.
                status,img=self.wait(result,'补点前手牌或选择已变化，未继续',1.5)
                if status=='done':break
                self.report(f'选牌复核 · 第 {j+1} 张未{action}，手牌和选中位置未变，准备补点 {attempt}/2')
            self.b.card_retry=already_done if attempt else None
            def unchanged():
                a=self.sample()
                return selection(a,gray(a))==chosen
            try:self.click(x,557 if remove else 588,.23,entry_check=unchanged)
            finally:self.b.card_retry=None
            # A delayed success is valid throughout the wait. Only two
            # stable reads of the original state after the grace period
            # permit another toggle. Unknown and changed hands never do.
            retry_at=time.monotonic()+.75
            try:
                status,img=self.wait(result,f'第 {j+1} 张{action}后未核对到原手牌或预期选择，未继续',4)
            finally:
                logging.getLogger('oksp.vine').info(
                    '红藤选牌 slot=%d attempt=%d before=%s expected=%s observed=%s',
                    j+1,attempt+1,chosen,target,last)
            if status=='done':break
        else:
            raise core.AbortRequested(f'第 {j+1} 张未能{action}，补点两次仍无响应，未提交')
        return img

    def select_stamp(self,name,cards,idx):
        chosen=()
        def selected(a,g):
            if stamp_symbol(g)!=name or stamp_cards(a,g)!=(cards,chosen):return False
            if chosen and len(chosen)<len(idx):return True
            if chosen and not match(g,'stamp_confirm'):return False
            return stamp_caption(self.v,a,g,name)
        self.wait(selected,'未核实印章选择页和目标牌，未确认')
        for j in idx:
            self.click(positions()[j]+36,557,.23)
            chosen=tuple(sorted((*chosen,j)))
            self.wait(selected,'印章目标未确认',2)

    def dismiss_overlay(self,page):
        """Close details using empty felt only. Never use or sell an item."""
        if page not in OVERLAYS:raise ValueError(page)
        def unchanged():
            return stage(gray(self.sample()))==page
        def changed(a,g):
            state=stage(g)
            return state if state=='table' or state in OVERLAYS else None
        points=((471,659),) if page=='stamp_target' else ((700,347),(416,368))
        for i,point in enumerate(points):
            if not unchanged():return
            if i:self.report('道具详情仍打开，复核后补点牌桌空白处')
            sent=self.click(*point,.35,entry_check=unchanged)
            if sent is False:return
            found=self.poll(changed,1.5,2)
            if found and found[0]!=page:return
            if not found:break
            self.pause(.25)
        if self.poll(lambda a,g:stage(g)=='table',2,2):return
        raise core.AbortRequested('未确认道具详情关闭，已暂停，未使用或出售道具')

    def recover_stamp(self,name,cards):
        """Only before confirmation. Never toggle a target or use a seal twice."""
        def original(a,g):
            if stage(g)=='table' and read_hand(a)==cards:
                return counters(self.v,a)
        def location(a,g):
            if stamp_symbol(g)==name:return 'cancel'
            if stage(g)=='stamp_popup' and stamp_popup(g,name):return 'dismiss'
            if stage(g)=='table' and read_hand(a)==cards:return 'table'
        found=self.poll(location,3,2)
        if not found:return False
        if found[0]=='cancel':self.click(471,659,.35)
        elif found[0]=='dismiss':self.dismiss_overlay('stamp_popup')
        settled=self.poll(original,5,2)
        if not settled or settled[0][0]!=self.round:return False
        self.skipped_seals.add(name)
        self.report('印章复核 · 未提交，已核实原手牌，本回合跳过该印章继续出牌')
        return True

    def stamp(self,name,x,choice,cards):
        self.click(x,177)
        try:
            self.wait(lambda a,g:stamp_popup(g,name),'未确认印章名称或使用按钮')
            self.click(x,268,.34)
            self.select_stamp(name,cards,choice.picks)
        except FrameTimeout as exc:
            self.report(f'印章复核 · {exc}，正在核对能否安全返回牌桌')
            if self.recover_stamp(name,cards):return
            raise
        # After this click only verify the result, never retry the action.
        self.click(805,660,.45)
        self.confirm_stamp(name,cards,choice.picks)

    def confirm_stamp(self,name,cards,picks):
        # The tray can still contain a second copy of the same seal. Verify
        # the effect on the target cards before crediting any bonus.
        targets={mark_key(cards,j) for j in picks}
        suit={'moon':'Y','rose':'R'}.get(name)
        expected=sorted(c[0]+suit if suit and j in picks else c for j,c in enumerate(cards))
        def applied(a,g):
            if stage(g)!='table':return
            hand=read_hand(a)
            if not hand or sorted(hand)!=expected:return
            if name=='quill':
                if any(isinstance(k,int) for k in targets) and hand!=cards:return
                if not targets.issubset(quill_marks(g,hand)):return
            return hand
        try:
            self.wait(applied,'未确认印章生效后的手牌，未出牌',2)
        except FrameTimeout:
            # The use was submitted once. If the original table is stable
            # again, replan without this seal for the rest of the round.
            def original(a,g):
                if stage(g)=='table' and read_hand(a)==cards:
                    return counters(self.v,a)
            stable=self.poll(original,3,2)
            if not stable or stable[0][0]!=self.round:raise
            self.skipped_seals.add(name)
            self.report('印章复核 · 已回到原牌桌，本回合跳过该印章，按当前手牌继续')
            return
        if name=='quill':
            self.marks.update(dict.fromkeys(targets,name))
        self.report('印章复核 · 已核实目标牌，按当前手牌继续')

    def shop(self,img):
        if self.opt.shop:
            purchased=set()
            rerolls=0
            hero=self.current_level[0] if self.current_level else None
            policy=role_policy(hero)
            reroll_min=policy.reroll_min if policy else 23
            max_rerolls=policy.max_rerolls if policy else 3
            reroll_through=policy.reroll_through if policy else 8
            growth=self.opt.strategy=='growth'
            if growth:
                reroll_min,max_rerolls=14,5
            for _ in range(7):
                order=shop_order(self.opt.strategy,self.played,self.owned,hero,
                                 self.current_level[1] if self.current_level else None)
                seen_offers=[]
                count=''
                try:
                    seen_offers=[o[0] for o in store_offers(self.v,img)]
                    count=''.join(t for t,_,_ in self.v.words(img,118,116,390,194,.78,3)).replace(' ','')
                    self.report(f'桌边服务 · 候选 {seen_offers} · 知情者计数 {count!r}')
                except Exception:
                    pass
                # While the last informant slot is free and a core informant is
                # missing, spend clues on rerolls before cheap lagers drain the
                # refresh budget. The cap is read live because 05 can show 4/4
                # or 4/5 depending on the room effect.
                core_items=('孤行之冠',) if growth else (policy.core if policy else ())
                missing=[c for c in core_items if c not in self.owned]
                m=re.search(r'知情者(\d+)[/／](\d+)',count)
                cap=int(m.group(2)) if m else None
                cash=None
                if missing and cap and cap-1<=len(self.owned)<cap and not growth:
                    cash=shop_funds(self.v,img)
                if (cash is not None and cash>=reroll_min and missing and cap
                        and cap-1<=len(self.owned)<cap
                        and rerolls<max_rerolls and not any(c in seen_offers for c in missing)
                        and shop_refresh(self.v,img)):
                    self.report(f'桌边服务 · 找核心刷新商品 · 秘密线索 {cash}')
                    self.click(499,645,.8)
                    def core_refreshed(a,g):
                        if stage(g)!='shop':return
                        now=shop_funds(self.v,a)
                        if now is not None and now!=cash:return now
                    try:
                        after,img=self.wait(core_refreshed,'更换商品未确认，继续当前商店',5)
                        rerolls+=1
                        self.report(f'桌边服务 · 已更换商品 · 秘密线索 {cash} → {after}')
                        continue
                    except FrameTimeout:
                        self.report('桌边服务 · 更换商品未确认，按当前商品继续')
                for _ in range(4):
                    offer=shop_pick(self.v,img,purchased|self.owned,order)
                    if not offer:break
                    name,x,y,cash=offer[:4]
                    cost=offer[4] if len(offer)>4 else COST[name]
                    current=self.sample()
                    if stage(gray(current))!='shop' or offer!=shop_pick(self.v,current,purchased|self.owned,order):
                        self.report('桌边服务 · 商品或余额变化，跳过本轮剩余购买')
                        break
                    expected=cash-cost
                    self.report(f'桌边服务 · 购买{name} · 秘密线索 {cash} → {expected}')
                    self.click(x,y,.65)
                    observed=None
                    def updated(a,g):
                        nonlocal observed
                        if stage(g)!='shop':return
                        observed=shop_funds(self.v,a)
                        if observed==expected:return 'balance'
                        if shop_slot_empty(self.v,a,x,y):return 'empty'
                    try:
                        result,img=self.wait(updated,'未核实桌边商品或余额',8)
                    except FrameTimeout:
                        amount='未读到' if observed is None else str(observed)
                        self.report(f'桌边服务 · {name}未确认，余额{amount}，不补点，跳过本轮剩余购买')
                        break
                    purchased.add(name)
                    if name in SLOTS:self.owned.add(name)
                    if name not in SLOTS|SEALS:self.read_levels=True
                    if name.endswith('拉格'):self.upgrades+=1
                    if result=='empty':
                        self.report(f'桌边服务 · {name}所在商品位已空，余额未核实，跳过本轮剩余购买')
                        break
                    self.report(f'桌边服务 · 已核实{name}扣款，剩余 {expected} 条秘密线索')
                # Early shops with a large unspent clue balance can search for
                # an actually useful informant instead of buying irrelevant lagers.
                if rerolls>=max_rerolls or (not growth and getattr(self,'round',0)>reroll_through):break
                if not shop_refresh(self.v,img):break
                cash=shop_funds(self.v,img)
                threshold=reroll_min
                if growth and cap and 2<=len(self.owned)<cap and '孤行之冠' not in self.owned:
                    threshold=12
                if cash is None or cash<threshold:break
                self.report(f'桌边服务 · 更换商品 · 秘密线索 {cash}')
                self.click(499,645,.8)
                def refreshed(a,g):
                    if stage(g)!='shop':return
                    now=shop_funds(self.v,a)
                    if now is not None and now!=cash:return now
                try:
                    after,img=self.wait(refreshed,'更换商品未确认，继续当前商店',5)
                except FrameTimeout:
                    self.report('桌边服务 · 更换商品未确认，按当前商品继续')
                    break
                rerolls+=1
                purchased=set()
                self.report(f'桌边服务 · 已更换商品 · 秘密线索 {cash} → {after}')
        # Only the recognized shop has a Next button. If the game has moved
        # on, give control back to the round loop without another click.
        def destination(a,g):
            page=stage(g)
            return page if page in ('shop','begin','table') else None
        page,source=self.wait(destination,'未确认桌边下一回合按钮或新牌局，未点击',8)
        if page!='shop':return
        original=gray(source)
        def unchanged():
            return same_shop_next(original,gray(self.sample()))
        # Once we reach Next, never rerun purchases to recover a missed gesture.
        for attempt in range(2):
            if attempt:self.report('桌边服务 · 商品与余额未变，补点下一回合一次')
            sent=self.click(802,646,.5,entry_check=unchanged)
            def advanced(a,g):
                return stage(g) in ('begin','table','interlude','loss','victory')
            if self.poll(advanced,1.25,2):
                self.report('桌边服务 · 已进入下一回合')
                return
            if attempt or sent is False or not unchanged():break
            self.pause(.18)
            if not unchanged():break
        if self.poll(advanced,5,2):
            self.report('桌边服务 · 已进入下一回合')
            return
        raise core.AbortRequested('未确认进入下一回合，已暂停，未重复购买或更换商品')

    def clear_selection(self,img):
        cards=read_hand(img,allow_selected=True)
        picked=lifted(gray(img))
        require(picked,'未确认选牌，未操作')
        self.report(f'已选 {len(picked)} 张 · 取消选择后重新计算')
        if cards:return self.set_selection(cards,picked,())
        # The raised card face could not be read (e.g. hovered/enlarged at a
        # non-16:9 scale). Deselect by verified lift positions only.
        original=unraised_cards(img,picked)
        require(original,'未确认选牌，未操作')
        g=gray(img); n=hand_size(g)
        require(n in (8,10),'未确认选牌，未操作')
        xs=positions(n); off=29 if n==10 else 36
        def selection(a,g):
            page=stage(g)
            if page in OVERLAYS:
                raise ResumablePageChange('取消选牌期间打开道具详情，取消原点击')
            if page=='table' and hand_size(g)==n:
                raised=lifted(g)
                if not raised:return raised
                visible=unraised_cards(a,raised)
                if visible and all(old==new for i,(old,new) in enumerate(zip(original,visible))
                                   if i not in picked and i not in raised):
                    return raised
        chosen=picked
        steps=0
        while chosen and steps<len(picked)+6:
            steps+=1
            j=chosen[-1]
            target=tuple(i for i in chosen if i!=j)
            live=self.sample()
            seen=selection(live,gray(live))
            require(seen is not None,'取消选择前手牌或选中位置异常，未继续')
            if seen!=chosen:
                # User/game changed the selection; replan from the verified
                # live state instead of marking an unclicked card as removed.
                chosen=seen
                continue
            self._toggle_card(j,xs[j]+off,chosen,target,selection)
            chosen=target
        require(not chosen,'取消选择状态反复变化，未继续')
        def hand_back(a,g):
            return stage(g)=='table' and not lifted(g) and read_hand(a)
        _,img=self.wait(hand_back,'取消选择后未重新读齐手牌',5)
        return img

    def confirm_growth(self,current,plays):
        if self.pending_growth is None:return
        old_round,old_plays=self.pending_growth
        if current>old_round or (current==old_round and plays<old_plays):
            self.unscored+=4
            self.pending_growth=None

    def play(self,img):
        cards=read_hand(img,allow_selected=self.opt.advice)
        require(cards,'未读到完整的 8 张手牌')
        g=gray(img)
        nums=counters(self.v,img)
        if not nums and not self.opt.advice:
            # The last eight cards can stay visible while scores animate, even
            # after there are no plays left. Let the next panel take over.
            def actionable(a,g):
                page=stage(g)
                if page and page!='table':return 'transition'
                if page=='table' and read_hand(a):return counters(self.v,a)
            nums,img=self.wait(actionable,'未能核对回合、弃牌次数或双方分数',8)
            if nums=='transition':return
            cards=read_hand(img)
            g=gray(img)
        require(nums,'未能核对回合、弃牌次数或双方分数')
        current,ours,target,discards,plays,total=nums
        self.confirm_growth(current,plays)
        if plays<=0 or ours>=target:
            # The last play/target can leave the table visible while scores
            # animate, or wait on the final-choice panel. Do not select cards
            # again; let the run loop handle the next page.
            reason=('出牌次数已用尽，未确认回合结算' if plays<=0
                    else '已达成回合目标，未确认回合结算')
            self.wait(lambda a,g:stage(g) if stage(g) not in ('table','','rules') else None,
                      reason,12)
            return
        if current!=self.round:
            self.skipped_seals.clear()
            self.seen.clear()
            self.round=current
            self.last_play=None
        if self.read_levels:
            require(not self.opt.advice and match(g,'rules_icon',.75),'未确认牌型按钮')
            check=self.sample()
            require(stage(gray(check))=='table' and read_hand(check)==cards,'读取牌型前画面变化，未点击')
            self.click(96,38,.32)
            _,panel=self.wait(lambda a,g:stage(g)=='rules','未确认牌型表，已停止')
            self.levels=levels(self.v,panel)
            require(stage(gray(self.sample()))=='rules','牌型表已关闭，未点击')
            self.read_levels=False
            self.click(639,647,.32)
            return
        # Re-read the frontmost HUD after OCR. Never click into a changed hand.
        hero=self.current_level[0] if self.current_level else None
        order=informants(g)
        cap=informant_limit(self.v,img)
        if cap:order=order[:cap]
        elif hero==5:order=order[:4]  # fallback when the HUD count is unreadable
        # Slot-specific marks never carry over to a different deal.
        self.marks={k:v for k,v in self.marks.items() if isinstance(k,str) and cards.count(k)<2}
        self.marks.update(quill_marks(g,cards))
        owned_keys=[key for title,key in SHOP_EFFECTS.items() if title in self.owned]
        if owned_keys and len(owned_keys)>=len(order):
            # Current-version informants have icons we do not template yet.
            # Once bought this run, their names are the reliable source of truth.
            effects=owned_keys[:8]
        else:
            effects=list(order)
            for key in owned_keys:
                if key not in effects:
                    if 'unknown' in effects:effects[effects.index('unknown')]=key
                    elif len(effects)<8:effects.append(key)
        rules=Rules(self.levels,tuple(effects),discards,self.marks,
                    rhythm_runs=self.rhythm_runs,upgrades=self.upgrades,
                    last_play=plays==1,unscored=self.unscored)
        seals=stamps(g)
        available=seals.keys()-self.skipped_seals
        self.seen.update(cards)
        policy=role_policy(hero)
        # 劳伦 starts without face cards. Don't fabricate sightings or
        # exclude faces after the game has actually dealt one.
        unavailable=self.seen
        if hero==3 and self.seen.isdisjoint(FACE_CARDS):
            unavailable=self.seen | FACE_CARDS
        key,move=plan(cards,rules,target-ours,plays,discards,available,
                      strategy=self.opt.strategy,seen=unavailable,
                      save_clues=bool(policy and policy.save_clues))
        label={'rose':'生息转红','moon':'趋光转黄','quill':'赋权'}.get(key,move.name)
        self.report(f'回合 {current}/{total} · {ours}/{target} · {label} {move.text(cards)}'+
                    (f' · 预计 {move.score:,}' if move.score else '')+
                    (f' · {move.reason}' if move.reason else ''))
        if self.opt.advice:return
        if self.last_play==(nums,cards):
            def advanced(a,g):
                page=stage(g)
                if page and page!='table':return page
                hand=read_hand(a) if page=='table' else ()
                if hand and hand!=cards:return hand
            self.wait(advanced,'提交后未核实新手牌，不重复出牌',0)
            return
        def same(a,g):
            # New-version informant icons are unstable and are not used as
            # the source of truth once the run has recorded purchases by name.
            return read_hand(a)==cards and stamps(g)==seals
        self.wait(same,'手牌或知情者变化，已暂停',2)
        if key:
            self.report(f'印章复核 · 第 {current} 回合，准备使用{label}，目标 {move.text(cards)}')
            self.stamp(key,seals[key],move,cards)
            return
        chosen=self.set_selection(cards,(),move.picks)
        discard=move.name=='弃牌'
        action='discard' if discard else 'play'
        if discard:require(discards>0,'无弃牌次数')
        def ready_to_submit(a,g):
            return (stage(g)=='table' and lifted(g)==move.picks and match(g,action,.73)
                    and read_hand(a,allow_selected=True,known=cards)==cards)
        if not discard and preview(self.v,chosen)!=move.name:
            self.wait(lambda a,g:ready_to_submit(a,g) and preview(self.v,a)==move.name,
                      '游戏预览与计算牌型不一致，未出牌',0)
        self.wait(ready_to_submit,'手牌、选中状态或按钮已变化，未提交',2)
        self.last_play=nums,cards
        def still_ready():
            # A single transition/OCR frame must not abort an otherwise
            # verified play. Re-check briefly; only a page/selection that
            # stays wrong is refused (and still never pressed).
            deadline=time.monotonic()+.6
            while True:
                a=self.sample(); g=gray(a)
                page=stage(g)
                picked=lifted(g)
                hand=read_hand(a,allow_selected=True,known=cards)
                button=match(g,action,.73)
                shown=None if discard else preview(self.v,a)
                if (page=='table' and picked==move.picks and button
                        and hand==cards and (discard or shown==move.name)):
                    return True
                if time.monotonic()>=deadline:
                    core.log.warning('红藤提交前核对未通过 · 回合=%s 页面=%r 选中=%r 期望=%r 按钮=%s 手牌=%r 预览=%r 期望=%r',
                                     current,page,picked,move.picks,button,hand,shown,move.name)
                    return False
                self.pause(.08)
        if self.click(*SUBMIT_POINTS[action],delay=1.25 if discard else 1.0,entry_check=still_ready) is False:
            raise core.AbortRequested('未确认原手牌或出牌状态，已暂停，未重复提交')
        if 'orphan' in effects and move.name=='散证' and len(move.picks)==5:
            self.pending_growth=(current,plays)
        if not discard:self.played[move.name]+=1
        # Only a submitted run counts. The bonus persists across rounds of this game.
        if 'rhythm' in effects and move.name in ('连环','族中秘闻'):
            self.rhythm_runs+=1

    def after_result(self,again,*,settled=False):
        # Advancing requires a verified return to selection. Repeating can
        # use the result screen's retry button, which preserves the difficulty.
        advance=again and self.opt.advance
        if not self.opt.claim and not settled:
            def after_skip(a,g):
                s=stage(g)
                if s in ('start','hero','begin'):return s
                if s=='claim':return None
                if retry_page(g):return 'receipt'
                return skip_dialog(self.v.words(a,320,188,966,554,.81,2))
            state,_=self.wait(after_skip,'已点跳过，未确认跳过结果，未消耗体力',9)
            if isinstance(state,tuple):
                current=self.sample()
                require(after_skip(current,gray(current))==state,'跳过确认界面已变化，未继续')
                self.click(*state[1:],.4)
                state,_=self.wait(after_skip,'跳过后未找到重试入口，未自动继续',9)
            if state!='receipt':
                if advance:
                    require(state in ('start','hero'),'未返回关卡选择，不能逐关挑战')
                    return start_next(self,state,stage,selected_difficulty)
                if not again and state in ('start','hero'):return
                if again and state=='begin':return
                if again and state in ('start','hero'):
                    self.same_difficulty(state)
                    return
                raise core.BotError('当前难度的重新挑战按钮未出现，已停止')
        g=gray(self.sample())
        require(retry_page(g),'结算页已变化，未重试')
        if advance:
            self.click(467,659,.55)
            screen,_=self.wait(lambda a,g:stage(g) if stage(g) in ('hero','start') else None,
                               '未返回角色或关卡选择页',15)
            return start_next(self,screen,stage,selected_difficulty)
        if again:
            self.report('重新挑战 · 沿用本局难度')
            self.click(810,659,.5)
        else:self.click(467,659,.35)

    def defeat_options(self,state):
        if state=='loss':
            self.wait(lambda a,g:stage(g)=='loss','失败结算已改变，未点击')
            self.click(640,666,.45)
        self.wait(lambda a,g:stage(g)=='lost_options','未确认失败结算页，未继续',8)

    def retry_defeat(self,paid):
        g=gray(self.sample())
        if paid:
            require(loss_receipt(g),'失败领奖页已变化，未重试')
            # A post-payment page can use the two-button layout.
            if match(g,'retry') and match(g,'leave'):x=810
            elif match(g,'loss_again'):x=649
            else:raise core.BotError('已领取，未核实失败页的重新挑战按钮，停止重试')
        else:
            require(stage(g)=='lost_options','失败结算页已变化，未重试')
            x=649
        self.report('失败后重试原关卡 · '+('已领取奖励' if paid else '跳过体力奖励'))
        self.click(x,660,.65)

    def budget_stop(self,money):
        if not self.opt.until_empty and self.spent>=self.opt.budget:return '已用完体力预算'
        if money<5:return f'空闲行程剩余 {money} 点，不足 5 点，已停止'
        return ''

    def summary(self,reason):
        count=str(self.started) if self.opt.auto_shares else f'{self.started}/{self.opt.max_starts}'
        spend=f'{self.spent}/{self.opt.budget}' if self.opt.budget and not self.opt.until_empty else str(self.spent)
        return (f'{reason} · 已开局 {count} 次 · 通关 {self.done} 次'
                f' · 消耗 {spend} 点空闲行程')

    def pending_skip(self,a,g):
        # At startup a generic confirmation from a different activity must
        # never be accepted. Require the Red Vine result behind the dimmer.
        from vine_vision import BANK,corr
        for label in ('success','skip','claim'):
            t=BANK[label]
            x,y=BANK['xy_'+label]
            h,w=t.shape
            if corr(g[y-4:y+h+4,x-4:x+w+4],t)<.78:return False
        return bool(skip_dialog(self.v.words(a,320,188,966,554,.81,2)))

    def resume_result(self,state,img):
        if state=='loss_receipt' and not self.opt.retry_loss:
            return '上局失败，未开启重试'
        if self.opt.auto_shares:
            money=balance(self.v,img)
            require(money is not None,'未核实空闲行程余额，未开局')
            reason=self.budget_stop(money)
            if reason:return reason
        self.report('已识别上局结算 · 不重复领取，从下一局开始计数')
        if state=='loss_receipt':
            self.retry_defeat(True)
        elif self.after_result(True,settled=True) is False:
            return '没有后续已解锁角色'

    def run(self):
        limit=self.opt.max_starts
        ledger=getattr(self,'ledger',None)
        if ledger is not None:
            self.started=ledger.rounds
            self.spent=ledger.spent('leisure')
            if limit is not None and self.started>=limit:return self.summary('已达到开局次数')
            if self.opt.budget and self.spent>=self.opt.budget:return self.summary('已用完体力预算')
        # Balance mode renews the time and operation limits only on a new round.
        steps=(limit or 1)*230
        self.b.deadline=time.monotonic()+(limit or 1)*1200
        self.owned=set()
        self.unscored=0
        self.pending_growth=None
        self.levels={}
        self.marks={}
        self.read_levels=False
        self.round=0
        self.last_play=None
        last=''
        entry=True
        playing=False
        settling_final=False
        nav={'hero':(1107,632),'start':(1118,660)}
        dismissed=set()
        while steps>0:
            steps-=1
            def ready(a,g):
                s=stage(g,self.v) if entry and not last else stage(g)
                if s=='loading' and (last or not entry):return ''
                if entry and not last and not s:
                    s=entrance(g,self.v)
                    if not s and not self.opt.advice and self.pending_skip(a,g):s='skip_pending'
                if s=='table':
                    resume=entry or last=='rules' or last in OVERLAYS
                    if not read_hand(a,allow_selected=resume):
                        # One selected card may hide its own face; still enter
                        # the table so clear_selection can deselect by lift.
                        if not (resume and lifted(g) and unraised_cards(a)):return ''
                if settling_final and s not in ('victory','claim','start','hero'):return ''
                if last=='retry' and s in ('final_choice','victory','claim'):raise core.BotError('未进入新牌局，禁止重复结算')
                if last=='retry' and s in ('loss','lost_options','receipt','skipped','loss_receipt'):return ''
                if s==last and s!='table':return ''
                return s
            reason=('未识别红藤进度，请关闭其他弹窗，等待游戏画面稳定后重试' if entry and not last
                    else '等待画面超时，请确认八张手牌、当前难度或结算界面')
            if settling_final:reason='已点结算，未等到通关统计、奖励或选关页，不重复点击'
            elif last=='begin':reason='回合开始后未识别到下一画面，请检查空白处点击是否生效或发牌是否完成'
            timeout=45 if last in ('map','start','retry','loading') else 30 if settling_final or last=='table' else 15
            s,img=self.wait(ready,reason,timeout)
            try:
                if self.opt.advice and s!='table':return '请在牌桌发完 8 张牌后使用提示'
                if s=='loading':
                    self.report('正在加载红藤秘弈 · 等待牌局画面')
                    last=s
                    continue
                if s in SIDE_PAGES:
                    require(entry and s not in dismissed,'未能关闭红藤漫游页面，未重复点击')
                    label,x,y=SIDE_PAGES[s]
                    self.report(f'关闭{label} · 返回角色选择')
                    require(stage(gray(self.sample()))==s,'红藤漫游页面已变化，未点击')
                    self.click(x,y,.45)
                    dismissed.add(s)
                    last=s
                    continue
                if s in PATH or s=='venue':
                    require(entry and not last,'已离开本次牌局，不会重新进场')
                    if not self.opt.auto_enter:
                        return '自动进入牌桌已关闭，请从角色、关卡或牌桌开始'
                    reach_table(self,s)
                    last='venue'
                    continue
                returned=settling_final and s in ('start','hero')
                if returned:
                    self.done+=1
                    round_checkpoint(ledger,self.started)
                    self.report('结算已返回选关，未操作体力奖励')
                    if limit is not None and self.started>=limit:return self.summary('已达到开局次数')
                if self.opt.auto_shares and s in ('start','hero'):
                    money=balance(self.v,img,menu=True)
                    require(money is not None,'未核实空闲行程余额，未开局')
                    reason=self.budget_stop(money)
                    if reason:return self.summary(reason)
                if self.opt.advance and entry and s in ('start','hero'):
                    if not start_next(self,s,stage,selected_difficulty):
                        return self.summary('没有后续已解锁角色')
                    entry=False
                    last='start'
                    continue
                if s in ('receipt','skipped','loss_receipt'):
                    require(entry and last in ('','loading'),'结算状态与本局不符，未重试或领取')
                    reason=self.resume_result(s,img)
                    if reason:return self.summary(reason)
                    entry=False
                    last='retry'
                    continue
                if not playing and s in ROUND_STAGES:
                    if entry and not self.opt.advice:
                        self.report(f'中途接手 · {ROUND_STAGES[s]} · 当前局计入本次计划')
                        self.read_levels=s not in ('rules','final_choice','victory','claim','loss','lost_options','skip_pending')
                    entry=False
                    require(limit is None or self.started<limit,'开局次数已用完')
                    if getattr(self,'resume_keep',False):
                        # Mid-run takeover / retry: keep upgrades and played
                        # counts that were seeded from a hint or prior attempt.
                        self.resume_keep=False
                    else:
                        self.rhythm_runs=0
                        self.upgrades=0
                        self.seen.clear()
                        self.played.clear()
                    role=self.current_level[0] if self.current_level else None
                    policy=role_policy(role)
                    role_note=(f' · 角色 {role:02d}'+(f' {policy.name}' if policy else '')) if role else ''
                    self.report(f'红藤打法 · {STRATEGIES[self.opt.strategy]}'+role_note)
                    self.started+=1
                    playing=True
                    if self.opt.until_empty:
                        steps=230
                        self.b.deadline=time.monotonic()+1200
                        self.report(f'第 {self.started} 局 · 已消耗 {self.spent} 点 · 空闲行程不足 5 点时停止')
                    elif self.opt.budget:
                        self.report(f'第 {self.started} 局 · 剩余体力预算 {self.opt.budget-self.spent} 点')
                    else:self.report(f'开局 {self.started}/{limit} · 已通关 {self.done} 次')
                if last=='retry' and s in ('start','hero'):
                    self.same_difficulty(s)
                    last='start'
                    continue
                if returned:
                    if self.opt.advance:
                        if not start_next(self,s,stage,selected_difficulty):
                            return self.summary('没有后续已解锁角色')
                    else:self.same_difficulty(s)
                elif s in nav:
                    require(entry,'已离开当前挑战，不会切换难度')
                    self.report({'hero':'当前角色 · 打开关卡选择','start':'开始当前选中难度'}[s])
                    if s=='hero':
                        self.pause(.38)
                        require(character_page(gray(self.sample())),'角色页变化，未点击挑战')
                    if s=='start':
                        self.difficulty=selected_difficulty(gray(img))
                        who=actor(self.v,img,gray(img),False)
                        if who and self.difficulty is not None:self.current_level=(who,self.difficulty)
                    def same_menu():
                        current=gray(self.sample())
                        if s=='hero':return character_page(current)
                        return stage(current)=='start' and selected_difficulty(current)==self.difficulty
                    sent=self.click(*nav[s],.45,entry_check=same_menu)
                    if s=='hero' and sent is not False and self.opt.cursor_sync:
                        # Only the non-spending challenge screen may be tapped again.
                        if self.poll(lambda a,g:character_page(g),.4,2):
                            self.pause(.45)
                            if same_menu():
                                self.report('角色页仍在原位 · 复核后补点挑战')
                                self.click(*nav[s],.45,entry_check=same_menu)
                                if self.poll(lambda a,g:character_page(g),.5,2) and same_menu():
                                    raise core.AbortRequested('未打开关卡选择，已暂停，未开局')
                    if s=='start':entry=False
                elif s=='final_choice':
                    point,_=self.wait(lambda a,g:settlement_target(self.v,a,g),
                                      '未核实末回合、结算和红藤尽头按钮，未点击',8)
                    self.report('识别复核 · 末回合通过，选择左侧「结算」，等待奖励或选关')
                    self.click(*point,.45)
                    settling_final=True
                elif s in ('begin','interlude','win'):
                    if self.continue_round(s,img) is False:
                        last=''
                        continue
                elif s=='shop':
                    self.shop(img)
                elif s in OVERLAYS:
                    self.dismiss_overlay(s)
                elif s=='table':
                    if not self.opt.advice and lifted(gray(img)):
                        img=self.clear_selection(img)
                    try:
                        self.play(img)
                    except core.AbortRequested as exc:
                        # A submit or card-toggle click can end with a transient
                        # selection diff (mouse/refresh timing). Do not kill the
                        # whole run: wait for a readable table, clear any
                        # still-lifted cards and replan this turn.
                        if '选牌状态变化' not in str(exc):raise
                        self.report('选牌复核 · 选中状态变化，重新识别手牌后继续')
                        self.last_play=None
                        for _ in range(8):
                            self.pause(.35)
                            fresh=self.sample(); fg=gray(fresh)
                            if stage(fg)!='table' or not lifted(fg):break
                            if not read_hand(fresh,allow_selected=True):continue
                            try:
                                self.clear_selection(fresh)
                                break
                            except (core.AbortRequested,core.BotError) as again:
                                text=str(again)
                                if ('选牌状态变化' not in text and '未确认选牌' not in text
                                        and '未核对到' not in text):raise
                        last=''
                        continue
                    if self.opt.advice:return '仅提示 · 已在事务记录显示建议'
                elif s=='rules':
                    self.levels=levels(self.v,img)
                    self.read_levels=False
                    require(stage(gray(self.sample()))=='rules','牌型表已关闭，未点击')
                    self.click(639,647,.3)
                elif s=='victory':
                    self.wait(lambda a,g:stage(g)=='victory','通关统计已变化，未点击')
                    self.report('竞秘成功 · 查看奖励选项')
                    self.click(640,666,.45)
                elif s in ('loss','lost_options'):
                    import re
                    words=self.v.words(img,465,200,830,310,.76,3)
                    progress=next((m[0] for t,_,_ in words if (m:=re.search(r'[1-9][0-9]?/[1-9][0-9]?',t))),None)
                    where=f' · 回合 {progress}' if progress else ''
                    if self.opt.auto_shares:
                        require(not self.spent or self.round>0,'未确认新一局出牌，不重复领取')
                        self.report(f'竞秘失败{where} · 核对可领份数')
                        self.defeat_options(s)
                        reason=self.budget_stop(self.settlement(failed=True))
                        round_checkpoint(ledger,self.started)
                        if reason or not self.opt.retry_loss:
                            return self.summary(reason or '失败后已领取，未开启重试')
                    else:
                        self.report(f'竞秘失败{where} · 本局计入开局次数')
                        round_checkpoint(ledger,self.started)
                        if not self.opt.retry_loss or self.started>=limit:
                            return self.summary(f'竞秘失败{where}，保留结算页')
                        self.defeat_options(s)
                    self.retry_defeat(self.opt.auto_shares)
                elif s in ('claim','skip_pending'):
                    require(not (self.done or self.spent) or self.round>0,'未确认新一局出牌，已停止重复结算')
                    if s=='skip_pending':
                        require(not self.opt.claim,'正在确认跳过奖励，与领奖设置冲突，请手动处理')
                        money=None
                    else:money=self.settlement()
                    self.done+=1
                    round_checkpoint(ledger,self.started)
                    reason=self.budget_stop(money) if self.opt.auto_shares else ''
                    if reason and money<5:return self.summary(reason)
                    again=(limit is None or self.started<limit) and not reason
                    if self.after_result(again) is False:return self.summary('没有后续已解锁角色')
                    if not again:return self.summary(reason or '已达到开局次数')
                else:raise core.BotError('不在可开始的牌局中，已停止')
                if returned or s in ('claim','skip_pending','loss','lost_options'):
                    settling_final=False
                    playing=False
                    entry=False
                    self.owned.clear()
                    self.unscored=0
                    self.pending_growth=None
                    self.levels.clear()
                    self.marks={}
                    self.round=0
                    self.last_play=None
                    self.read_levels=False
                    s='start' if returned else 'retry'
                last=s
            except ResumablePageChange as exc:
                self.report(f'识别复核 · {exc} · 重新识别当前画面后继续')
                last=''
                continue
        raise core.BotError('超过本次牌局操作上限，已停止')
