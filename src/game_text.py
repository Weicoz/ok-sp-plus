"""Exact OCR phrases for already identified controls, independent of assistant UI locale.

No universal translation of Confirm, Start, prices, accounts or dungeon names.
The caller still owns the page anchors, position checks and spending policy.
"""
import re
import unicodedata


def token(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text)).casefold()


_MENU = {'agenda':'待办事项', 'to-dolist':'待办事项', 'todolist':'待办事项',
         'detectivepass':'侦探行令', "truthfinder'swarrant":'侦探行令',
         'stageplan':'阶段计划', 'phaseplan':'阶段计划', 'cityevents':'城中大事',
         'cityestate':'地产', 'cityestates':'地产', 'estate':'地产', 'property':'地产', 'inventory':'背包'}
_TRAINING = {'training':'历练', "detective'sgauntlets":'历练',
             'dailyprep':'日常筹备', 'dailyroutine':'日常筹备', 'potentialexploration':'潜质探索',
             'gearupkeep':'行装整顿', 'implementoverhaul':'行装整顿', 'methodmastery':'手法积累',
             'techniquemastery':'手法积累', 'majorcasereview':'重案回顾', 'casereview':'重案回顾',
             'goto':'前往', 'go':'前往'}
_ESTATE = {'assist':'协助', 'assistagain':'再次协助', 'dispatchagain':'再次派遣',
           'claim':'领取', 'collect':'收取', 'claimall':'一键领取', 'collectall':'一键收取',
           'claimrewards':'领取奖励', 'recall':'召回'}
_LABELS = {'menu':_MENU, 'training':_TRAINING, 'estate':_ESTATE}
# Shared negative OCR evidence for charges, spending and irreversible actions.
# Keep bare reward names (Energy, 体力) and positive quantities out of this list.
_SPEND = (
    r'[购購][买買]|支付|付款|[付花支扣耗收][费費]|扣[除款减減]|消耗|消[费費]|[续續][费費]|[订訂][阅閱购購]|'
    r'解[锁鎖]|充值|[兑兌][换換]|[订訂][单單]|'
    r'交易(?:中(?!心)|[确確][认認]|完成|失[败敗])|(?:[确確][认認]|完成|提交|[进進]行)交易|'
    r'金[额額]|[售总總单單][价價]|'
    r'使用(?:道具|[门門]票|代[币幣]|金[币幣]|[钻鑽]石|[体體]力|精力|[0-9])|'
    r'purchase|buy|price|pay|cost|spend|consume|consumption|deduct|charge|recharge|topup|refill|'
    r'subscribe|subscription|confirmorder|checkout|billing|redeem|renew|exchange|premium|unlock|'
    r'placeorder|delete|resetaccount|'
    r'use(?:an?|the|your)?(?:item|stamina|energy|ticket|currency|crystal|coin|gem|[体體]力|精力|[0-9])|'
    r'(?:usd|eur|gbp|cny|rmb|jpy|hkd|twd)\d|\d(?:usd|eur|gbp|cny|rmb|jpy|hkd|twd|元|円)|'
    r'[¥￥$€£]|(?<!\d)[-−–—]\d'
)
_RISK = re.compile(_SPEND + r'|select|choose|cancel|refresh|speedup|privacy|agreement|consent|termsof|'
                          r'password|verification|login|signin|account|exitgame|irreversible|cannotbeundone')


def label(scope, text):
    return _LABELS[scope].get(token(text).replace('’',"'"), text)


def lines(rows):
    """Join fragments by physical row for negative checks only."""
    groups = []
    for text, x, y in sorted(rows, key=lambda r:r[2]):
        if not groups or y - groups[-1][0] > 8:
            groups.append((y, []))
        groups[-1][1].append((x, token(text)))
    return '\n'.join(''.join(text for _, text in sorted(group)) for _, group in groups)


def warning_text(rows):
    """Negative evidence only. Keep both OCR order and the physical reading order."""
    raw = ''.join(token(text) for text, _, _ in rows)
    ordered = lines(rows) if len(rows) > 1 else ''
    # OCR often splits Log-in, Top-up or a Chinese warning into multiple boxes.
    # Never use this punctuation-stripped text to authorize a control.
    return re.sub(r'[\-‐‑–—_·:：]', '', raw + '\n' + ordered)


_REVIEW = re.compile(r'privacypolicy|termsof(?:service|use)|useragreement|acceptterms|consentrequired|'
                     r'ageverification|dateofbirth|parentalconsent|隱私政策|使用者協議|年齡確認')
_REGION = r'(?:服[务務]器|伺服器|[区區]服|[大地][区區])'
_CHANGE = r'(?:[选選][择擇]|[切更][换換]|[变變]更|更改)'
_SERVER = re.compile(r'(?:select|change|switch|choose)(?:a|the|your)?(?:server|region)|'
                     r'(?:server|region)(?:selection|list)|'
                     rf'{_CHANGE}(?:游[戏戲])?{_REGION}|{_REGION}列表')
_AUTH = re.compile(r'account|login|signin|signup|register|password|passcode|passkey|username|email|'
                   r'verification|verify(?:your|email|identity|phone|now|code)|security(?:code|check)|'
                   r'onetimecode|smscode|authcode|authentication|authenticator|captcha|qrcode|'
                   r'enter(?:a|the)?code|sendcode|resendcode|continuewith|'
                   r'(?:choose|select|switch|change|create)(?:a|your|the)?character|'
                   r'enter(?:a|your|the)?name|charactername|nameyourcharacter|'
                   rf'登入|驗證碼|註冊|創建角色|{_CHANGE}(?:角色|[账帐帳][号號])')


def identity_prompt(rows):
    """Identify manual handoff pages even if OCR split the English labels."""
    text = warning_text(rows)
    if _REVIEW.search(text):
        return 'review'
    if _SERVER.search(text):
        return 'server'
    if _AUTH.search(text) or any(token(s) in ('otp', '2fa', 'email', 'phone', 'guest', 'verify') for s, _, _ in rows):
        return 'auth'
    return ''


def opening_enabled(cfg):
    """Only the opt-in live quest controller may use the opening OCR vocabulary."""
    return (cfg.get('onboarding') is True and cfg.get('quest') is True
            and not cfg.get('hotel') and not cfg.get('managed_task'))


_MAIN_QUEST = re.compile(r"(?:main(?:story|quest|mission)|storyquest|prologue)(?::[a-z][a-z0-9’'.-]{1,48})?")
_GOAL = re.compile(
    r'(?:(?P<talk>talkto|speakto|speakwith|ask)|(?P<inspect>investigate|examine|inspect|check)|'
    r'(?P<walk>goto|headto|travelto|reach|follow|approach|find|lookfor|meet|catchupwith))'
    r"(?P<target>[a-z][a-z0-9’'.-]{2,64})(?:\((?P<done>\d{1,3})/(?P<total>\d{1,3})\))?")
_MANUAL_GOAL = re.compile(
    r'sidequest|daily|weekly|commission|challenge|dungeon|teleport|fasttravel|chest|collect|'
    r'claim|pickup|deliver|submit|handin|handover|turnin|accept|reward|shop|store|unlock|'
    r'choice|option|select|choose|defeat|attack|battle|fight|summon|recruit|gacha|draw|pull|'
    r'purchase|exchange|spend|consume|deduct|useitem|activate|openthe|leave|enterbattle')
_PROMPTS = {'talk': {'talk','talkto','speak','speakto','speakwith','ask'},
            'inspect': {'investigate','inspect','examine','check'}}


def opening_goal(title, text):
    """Recognize only a tracked English main quest with a named, unfinished target."""
    title, text = token(title), token(text)
    if not _MAIN_QUEST.fullmatch(title) or _MANUAL_GOAL.search(title + text) or _RISK.search(title + text):
        return ''
    match = _GOAL.fullmatch(text)
    if not match or match['target'] in ('the', 'this', 'that'):
        return ''
    if match['done'] and int(match['done']) >= int(match['total']):
        return ''
    return next(key for key in ('talk', 'inspect', 'walk') if match[key])


def opening_prompt(goal, text):
    """A route instruction alone never authorizes pressing an interaction key."""
    return token(text) in _PROMPTS.get(goal, ())


def skip_question(text):
    return bool(re.fullmatch(
        r'(?:(?:areyousureyouwant|doyouwant|wouldyoulike)to)?skip'
        r'(?:(?:the)?current|the|this)?(?:story|dialogue|cutscene|animation)[?.]?', token(text)))


def risk(rows):
    """A negative check may reject fragments. Positive controls require exact text."""
    text=warning_text(rows)
    raw=''.join(token(s) for s, _, _ in rows)
    ordered=lines(rows) if len(rows)>1 else ''
    return bool(_RISK.search(text) or SPENDING.search(text)
                or re.search(r'(?<!\d)[-−–—]\d',raw+'\n'+ordered))


class MenuReader:
    """Adapt only the verified menu label crop used by vision.named_target."""
    def __init__(self, reader):
        self.reader = reader
        self.blocked = False

    def words(self, *args):
        rows = self.reader.words(*args)
        self.blocked = risk(rows)
        # English wraps this one label inside a single tile. Never join
        # unrelated rows, such as a Warrant title and a nearby Store action.
        if len(rows)==2 and not self.blocked:
            (a,x,y),(b,u,v)=sorted(rows,key=lambda row:row[2])
            if (token(a).replace('’',"'")=="truthfinder's" and token(b)=='warrant'
                    and abs(x-977)<=16 and abs(x-u)<=19 and abs(y-315)<=6 and 7<=v-y<=16):
                return [('侦探行令',x,(y+v)//2)]
        return [(label('menu', s), x, y) for s, x, y in rows]


# Negative evidence shared by launch, receipts and story dialogs. A reward
# name such as 体力 or Energy alone says nothing about spending it.
SPENDING = re.compile(_SPEND, re.I)

# These signals apply inside dialogs, not to unrelated launcher headlines.
# A resource name or positive quantity alone is never a debit.
DIALOG_SPENDING = re.compile(
    r'交易(?:中(?!心)|[确確][认認]|完成|失[败敗])|(?:[确確][认認]|完成|提交|[进進]行)交易|'
    r'金[额額]|[售总總单單][价價]|收[费費]|扣[减減]|使用(?:[门門]票|代[币幣]|金[币幣]|[钻鑽]石)|'
    r'placeorder|consumption|use(?:an?|the|your)?(?:item|stamina|energy|ticket|currency|crystal|coin|gem|[体體]力|精力)|'
    r'(?:usd|eur|gbp|cny|rmb|jpy|hkd|twd)\d|\d(?:usd|eur|gbp|cny|rmb|jpy|hkd|twd|元|円)',re.I)
_OTHER_PROMPT = re.compile(
    r'[账帐帳][号號]|登[录錄入]|[验驗][证證]|[协協][议議]|密[码碼]|[实實]名|[扫掃][码碼]|'
    r'[删刪]除角色|重新挑[战戰]|退出游[戏戲]|不可撤[销銷]|无法撤销|不可逆|'
    r'deletecharacter|exitgame|irreversible|cannotbeundone')
_DIALOG_MARKERS = {
    'update': re.compile(r'更新已完成|重新[启啟][动動][游遊][戏戲]|updatecompleted?|theupdateiscomplete|restartthegame'),
    'receipt': re.compile(r'[获獲]得道具|itemsobtained'),
    'story': re.compile(r'跳过.{0,8}(?:剧情|对话|动画)|剧情梗概|继续观看|'
                        r'skip(?:(?:the)?current|the|this)?(?:story|dialogue|cutscene|animation)|'
                        r'storysummary|storysynopsis|storyrecap|plotsummary')
}


def dialog_conflict(rows,expected):
    """Reject mixed dialogs. Only the caller's own title may be present."""
    text=warning_text(rows)
    # warning_text drops punctuation, including the minus sign. Check the
    # original physical rows separately, keeping date separators out.
    return bool(SPENDING.search(text) or DIALOG_SPENDING.search(text)
                or re.search(r'(?<!\d)[-−–—]\d',lines(rows))
                or _OTHER_PROMPT.search(text) or identity_prompt(rows)
                or any(marker.search(text) for kind,marker in _DIALOG_MARKERS.items() if kind!=expected))


_UPDATE_CONFLICT = re.compile(
    r'取消|[选選][择擇]|是否|同意|[账帐帳][号號]|[协協][议議]|'
    r'[验驗][证證]|[认認][证證]|[领領]取|[签簽]到|確定|确定|確認|'
    r'[奖獎][励勵]|[获獲]得道具|[抽招][取募]|破幕|[删刪]除|重置|'
    r'登[录錄入]|[创創]建角色|claim|collect|reward|order|agree|accept|summon|recruit|'
    r'draw|gacha|resetaccount|delete')


def control_conflict(rows,expected):
    """Restart and story controls both exclude reward, choice and consent prompts."""
    text = warning_text(rows)
    if _UPDATE_CONFLICT.search(text) or _RISK.search(text) or dialog_conflict(rows,expected):
        return True
    if expected!='update':return bool(re.search(r'确认|confirm',text))
    # Exclude only the intact expected button. Another confirmation may be
    # split into boxes which arrived in reverse order outside the panel.
    extra = [(s, x, y) for s, x, y in rows if not
             (token(s) in ('confirm', '确认') and 583 <= x <= 705 and 448 <= y <= 498)]
    return bool(re.search(r'确认|confirm', warning_text(extra)))


def update_conflict(rows):
    # Match the English restart rule for the three-anchor CN prompt. If a
    # second message overlaps the restart line, its fragments may not form
    # a readable warning even in physical order.
    notices=sum(bool(_DIALOG_MARKERS['update'].search(token(s))) for s,_,_ in rows)
    if notices>1:return True
    if notices and sum(350<=x<=930 and 200<=y<=513 for _,x,y in rows)>3:return True
    return control_conflict(rows,'update')


def update_button(rows):
    """Never accept a generic English dialog or join an incomplete sentence."""
    panel = [(token(s), x, y) for s, x, y in rows if 350 <= x <= 930 and 200 <= y <= 513]
    if (len(panel) != 3 or risk(rows) or update_conflict(rows)
            or sum(token(s) == 'confirm' for s, _, _ in rows) != 1):
        return
    (title, x, y), (message, u, v), (button, i, j) = sorted(panel, key=lambda r:r[2])
    if title not in ('notice', 'update') or not (565 <= x <= 717 and 224 <= y <= 297):
        return
    if not (433 <= u <= 849 and 325 <= v <= 390):
        return
    if not re.fullmatch(r'(?:updatecompleted?|theupdateiscomplete)[.,]pleaserestartthegame\.?', message):
        return
    if button == 'confirm' and 583 <= i <= 705 and 448 <= j <= 498:
        return i, j
