"""Opt-in guard for the existing story and tracked-objective controllers.

No route coordinates or input generation. The live HUD must supply each target.
"""
import re
import unicodedata

import cv2

import game_text
from game_text import opening_enabled as enabled
from quest import MOVES, RISK, TALK, Quest, complete, interaction, score
from resilience import PauseBackoff
from vision import STORY_RISK, StoryConfirmation

ACCOUNT=re.compile(r'账号|帐号|账户|登录|登入|注销|注册|验证码|实名|切换角色|选择角色|绑定|'
                   r'用户协议|隐私政策|选择服务器|创建角色|输入名字|输入姓名|命名|进入游戏|'
                   r'帳號|密[码碼]|[验驗][证證]|[协協][议議]|伺服器|[选選][择擇]角色|'
                   r'account|login|signin|signup|reroll|register|password|verification|privacy|'
                   r'username|creat(?:e|ing)(?:a|your)?character|charactername|enter(?:your)?name|'
                   r'choose(?:your)?character|guestmode|switchuser|clicktostart',re.I)
DRAW=re.compile(r'抽卡|抽取|单抽|十连|招募|寻访|祈愿|招集|保底|概率公示|破幕|'
                r'(?:首演|固定|限时|限時)(?:剧目|劇目|独白|獨白)|(?:演绎|演繹|审视|審視|解谜|解謎)[弹彈]|'
                r'拾星入夜|启幕自荐|反应釜晶体|卡池|抽奖|[0-9一十]抽|revelations?|repertoire|'
                r'抽獎|抽選|[单單]次[抽招]|十連|summon|recruit|gacha|draw|pull|wishx?\d|'
                r'guaranteed[45]star|drop(?:rate|probability)|probabilitydetails',re.I)
PAY=re.compile(r'消费|支付|付款|商店|商城|购买|礼包|充值|兑换|使用道具|领取|抽奖|删除|重置|'
               r'确认创建|付费|扣除|消耗|購買|領取|兌換|刪除|訂閱|付費|扣費|消費|訂購|簽到|'
               r'订阅|订购|续费|签到|收取|领奖|[奖獎][励勵]|'
               r'purchase|pay|checkout|billing|confirmorder|buy|cost|price|spend|consume|deduct|charge|topup|'
               r'claim|collect|reward|redeem|exchange|subscribe|subscription|unlock|refill|'
               r'premium|shop|use(?:item|stamina|energy|\d)|reset|delete|submit|deliver|'
               r'hand(?:in|over)|discard|[¥￥$€£]',re.I)
BRANCH=re.compile(r'请选择|选择一个|选择对话|选择回答|选择.{0,5}选项|对话选项|选项会|分支|不可撤销|'
                  r'确认提交|确认选择|是否接受|選擇|不可更改|无法撤销|不可逆|'
                  r'select|choose|choice|option|reply|irreversible|cannotbe(?:undone|changed)|'
                  r"can[’']tbe(?:undone|changed)|permanent|accept|decline|agree",re.I)
GUIDE=re.compile(r'前往|追上|寻找|找到|走到|靠近|前去|赶往|调查|查看|检查|跟随|追踪|接近|'
                 r'探查|赶到|抵达|会合|汇合|前进|探索|到达|去往|追赶|追逐|赶去')
MANUAL=re.compile(r'选项|单句对话|手动|任务列表|宝箱|拾取|传送|交付|支线|每日|周常|委托|挑战|副本|活动任务|'
                  r'sidequest|dailyquest|weekly|commission|challenge|dungeon|chest|teleport|fasttravel',re.I)
LABELS={'account':'检测到登录、账号或角色界面，已停止，请手动处理后重新启动引导',
        'draw':'可能进入抽取或招募界面，已停止，请手动处理后重新启动引导',
        'payment':'检测到消费、领取或敏感操作，已停止，请手动处理后重新启动引导',
        'choice':'请手动处理对话选项或弹窗',
        'task':'请手动处理当前任务或选择追踪目标',
        'lost':'未核实剧情控件或唯一任务标记，请手动推进或追踪主线'}
PREFIX='开局引导 · '


def risk(text):
    text=re.sub(r'[\s\-‐‑–—_·:：]+','',unicodedata.normalize('NFKC',text))
    if ACCOUNT.search(text):return 'account'
    if DRAW.search(text):return 'draw'
    if PAY.search(text) or STORY_RISK.search(text):return 'payment'
    if BRANCH.search(text):return 'choice'
    return ''


def screen_check(reader,img):
    # Do not retain OCR text or copy the UID strip into a diagnostic record.
    rows=reader.words(img,0,0,1280,680,.60,.82)
    text=game_text.warning_text(rows)
    reason='account' if game_text.identity_prompt(rows) else risk(text)
    controls=bool(re.search(r'取消|确定|确认|確認|確定|cancel|confirm',text)
                  or any(game_text.token(t) in ('ok','yes','no') for t,_,_ in rows))
    if (not reason and controls and not re.search(r'是否跳过.{0,8}(?:剧情|对话|动画)',text)
            and not any(game_text.skip_question(t) for t,_,_ in rows)):
        reason='choice'
    side=controls or any(777<=x<1215 and 260<=y<546 and len(t)>=2 for t,x,y in rows)
    return reason,side


def multiple_choices(img):
    """Independent veto when dialogue arrows and a choice list coexist."""
    gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    return (score(gray,'more',(785,485,875,632))>.72 and
            (score(gray,'speech',(790,278,865,608))>.72 or score(gray,'storykey',(730,280,810,590))>.78))


def safe_story(seen,pending,side):
    if seen.action=='confirm':
        return pending and isinstance(seen,StoryConfirmation) and bool(seen.rows)
    if seen.action=='skip' and seen.label=='剧情梗概 · 跳过剧情':
        return len(seen.point)==2 and 1380<=seen.point[0]<=1950 and 1020<=seen.point[1]<=1215
    if side:return False
    if seen.action=='skip':
        return len(seen.point)==2 and 0<seen.point[1]<235 and (seen.point[0]<860 or seen.point[0]>1630)
    if seen.action=='next':return bool(seen.point and seen.point[1]>1020)
    return seen.action=='space' and seen.label=='对话字幕'


def safe_quest(seen,quest,reader,img,stamp):
    """Restrict follow mode to the current marker, never a menu or an inferred F."""
    if seen.action not in MOVES|{'F'} or not quest.pos or len(seen.point)!=2:return False
    if not quest.scene or MANUAL.search(quest.scene+seen.label) or risk(quest.scene+seen.label):return False
    if seen.action=='F':
        if not quest.guide_prompt:return False
        when,obj,point,prompt,keycap=quest.guide_prompt
        if (stamp!=when or quest.pos!=point or seen.point!=keycap
                or seen.label!='任务交互 · '+prompt):return False
    else:
        obj=quest.objective
        if not quest.measurement or quest.measurement[:2]!=(stamp,'marker'):return False
        if tuple(n*2 for n in quest.pos)!=seen.point:return False
    if (not obj or obj.name!=quest.scene or obj.distance is None or complete(obj.text)
            or RISK.search(obj.text)):return False
    goal=game_text.opening_goal(obj.title,obj.text)
    if not (goal or GUIDE.search(obj.text) or TALK.search(obj.text)):return False
    if seen.action!='F':return obj.distance>0
    if abs(quest.pos[0]-640)>160 or not 0<=obj.distance<=4:return False
    if goal:return game_text.opening_prompt(goal,prompt)
    if prompt not in ('调查','检查','查看','探查','交谈','对话','询问','谈话','搭话'):return False
    return bool(interaction(obj,prompt,quest.pos,require_name=True))


def recheck_quest(raw,img,reader,cfg,seen,scene,stamp,bg):
    if not enabled(cfg) or screen_check(reader,img)[0] or multiple_choices(img):return False
    fresh=Quest()
    proposed=fresh.scan(raw,reader,cfg,stamp,bg)
    return bool(proposed and fresh.scene==scene and proposed.action==seen.action
                and proposed.label==seen.label and safe_quest(proposed,fresh,reader,img,stamp)
                and max(abs(a-b) for a,b in zip(proposed.point,seen.point))<=32)


class OpeningGuide:
    """An unrecognized screen can only delay a new observation, never replay input."""
    def __init__(self):
        self.pauses=PauseBackoff()
        self.scope=None
        self.clear()

    def clear(self):
        self.pauses.reset()
        self.unknown=None
        self.until=0.
        self.message=''
        self.halted=False
        self.side=False

    def bind(self,scope):
        if self.scope==scope:return False
        self.clear()
        self.scope=scope
        return True

    def wait(self,reason,now):
        self.halted=reason in ('account','payment','draw')
        self.message=PREFIX+LABELS[reason]
        if not self.halted:
            delay=self.pauses.next(reason,now,task='quest')
            self.until=now+delay
            self.message+=f' · {delay:g} 秒后重新识别'
        return self.message

    def before(self,reader,img,now):
        if self.halted or now<self.until:return self.message
        self.pauses.recheck()
        reason,self.side=screen_check(reader,img)
        if reason:return self.wait(reason,now)
        if multiple_choices(img):return self.wait('choice',now)
        return ''

    def review(self,reader,img,seen,quest,now,*,pending=False):
        if self.halted or now<self.until:return self.message
        if seen.action:
            if quest is not None:
                if not safe_quest(seen,quest,reader,img,now):return self.wait('task',now)
            elif not safe_story(seen,pending,self.side):return self.wait('choice',now)
            self.clear()
            return ''
        if MANUAL.search(seen.label):return self.wait('choice' if quest is None else 'task',now)
        if pending:return ''
        if self.unknown is None:self.unknown=now
        if now-self.unknown<1.3:return ''
        return self.wait('lost',now)
