"""Local task queue. Persist a dispatch before sending any game input."""
from datetime import datetime
import argparse
import json
import re

from config_store import atomic_write_text
from queue_ledger import Accounts
from queue_cycles import Cycles, settings

TASKS={'daily':'每日任务','coffee':'咖啡工坊','hotel':'希尔伯特旅馆','vine':'红藤秘弈'}
MODES=('不启用','每天','每周','仅一次')


def due(mode, anchor, now, last, weekdays=()):
    """Local wall clock. Never catch up a missed slot or repeat after clock rollback."""
    if mode not in MODES[1:] or now < anchor:return False
    if mode=='仅一次' and now.date()!=anchor.date():return False
    if mode=='每周' and now.weekday() not in (weekdays or (anchor.weekday(),)):return False
    minute=now.replace(second=0,microsecond=0)
    return minute.time()==anchor.time() and minute.isoformat()>last


def success(task,text):
    if task=='daily':return text.startswith(('日常结束 ·','已进入大世界 · 任务完成'))
    if task=='hotel':return '已退房并返回大世界' in text
    if task=='coffee':
        return text=='咖啡工坊 · 保留体力后不足预计消耗，未开局' or bool(re.match(r'已(?:完成|核对) [1-9]\d* 局',text))
    if task=='vine' and re.match(r'空闲行程剩余 [0-4] 点，不足 5 点，已停止 · 已开局 ',text):return True
    return task=='vine' and text.startswith(('已达到开局次数','没有后续已解锁角色','已用完体力预算')) and '失败' not in text


def validate_accounts(entries,*,frozen=False):
    if not isinstance(entries,list) or not 1<=len(entries)<=30:raise ValueError('请添加 1 至 30 个账号')
    phones,uids=set(),set()
    fields={'phone','uid','name'}|({'plan'} if frozen else set())
    for row in entries:
        if not isinstance(row,dict) or row.keys()!=fields:raise ValueError('账号设置不完整')
        phone,uid,name=row['phone'],row['uid'],row['name']
        if not isinstance(phone,str) or not re.fullmatch(r'1[0-9]{2}\*{4}[0-9]{4}',phone):
            raise ValueError('请填写登录页的脱敏手机号，例如 138****1234')
        if not isinstance(uid,str) or not re.fullmatch('[0-9]{10}',uid):raise ValueError('请填写游戏左下角的 10 位 UID')
        if not isinstance(name,str) or not name.strip() or len(name)>32:raise ValueError('请先在计划任务中保存并选择方案')
        if uid in uids or phone in phones:raise ValueError('UID 或脱敏手机号重复，无法区分账号')
        phones.add(phone)
        uids.add(uid)
        if frozen:
            plan=row['plan']
            if not isinstance(plan,dict):raise ValueError('账号方案无效')
            order=plan['order']
            if (not isinstance(order,list) or not order or any(k not in TASKS for k in order)
                    or len(set(order))!=len(order)):raise ValueError('账号任务顺序无效')
            settings(plan['cycles'])


class Arguments(argparse.ArgumentParser):
    def error(self,message):
        raise ValueError(message)


def task_key(value):
    from config import config
    for index,(module,cls) in enumerate(config['onetime_tasks'],1):
        short=module.rsplit('.',1)[-1]
        key='queue' if short=='automation_ui' else short
        if value in (str(index),key,cls,cls+'Task',TASKS.get(key,'已保存的任务队列')):
            return key
    raise argparse.ArgumentTypeError('未知任务，请核对 OK-SP 任务列表')


def command(args):
    if not any(s.split('=')[0] in ('--task','--budget','--daily','--coffee','-e','--exit','--headless','--check-config','--close-game','--dispatch')
               or s.startswith(('--coffee-','-t')) for s in args):
        return
    parser=Arguments(add_help=False,allow_abbrev=False)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('-t','--task',type=task_key)
    parser.add_argument('-e','--exit',action='store_true')
    parser.add_argument('--headless',action='store_true')
    parser.add_argument('--check-config',action='store_true')
    parser.add_argument('--close-game',action='store_true')
    parser.add_argument('--dispatch',action='store_true')
    parser.add_argument('--no-shop',action='store_true')
    parser.add_argument('-r','--resolution')
    for key in ('daily','coffee'):group.add_argument('--'+key,dest='task',action='store_const',const=key)
    parser.add_argument('--budget',type=int)
    parser.add_argument('--coffee-rounds',type=int)
    parser.add_argument('--coffee-mode',choices=('peak','daily'))
    parser.add_argument('--coffee-budget',type=int)
    parser.add_argument('--coffee-claim',action='store_true')
    a=parser.parse_args(args)
    if a.no_shop and a.task not in ('vine','queue'):
        raise ValueError('--no-shop 只适用于红藤或任务队列')
    if a.resolution and not re.fullmatch(r'[1-9]\d{2,4}x[1-9]\d{2,4}',a.resolution):
        raise ValueError('分辨率格式应为 1920x1080')
    if a.check_config:a.headless=True
    if a.headless:a.exit=True
    if (a.close_game or a.dispatch) and (a.task!='daily' or not a.exit):
        raise ValueError('--close-game 和 --dispatch 仅适用于单次每日任务，需指定 -e 或 --headless')
    if a.task!='coffee' and any(s.startswith('--coffee-') for s in args):raise ValueError('咖啡参数只适用于咖啡任务')
    # A later option must never override an explicit zero from a launcher.
    if sum(s.partition('=')[0] in ('--budget','--coffee-budget') for s in args)>1:
        raise ValueError('只能指定一个预算')
    a.budget_explicit=a.budget is not None or a.coffee_budget is not None
    a.budget=a.budget if a.budget is not None else (a.coffee_budget or 0)
    if a.coffee_rounds is not None and (a.coffee_rounds<1 or (not a.budget and a.coffee_rounds>15)):
        raise ValueError('咖啡局数必须为正整数，不领奖时最多 15 局')
    if a.budget<0 or (a.task=='queue' and a.budget) or (a.task=='vine' and a.budget%5) or (a.task=='coffee' and a.budget==1):
        raise ValueError('任务预算无效，队列不能指定共用预算')
    if a.coffee_claim and not a.budget:raise ValueError('领取须指定预算')
    if a.task=='hotel' and (a.budget>240 or a.budget%60):raise ValueError('旅馆预算需为 60 的倍数，最多 240')
    if a.task=='daily' and (a.budget>210 or a.budget%30):raise ValueError('历练预算需为 30 的倍数，最多 210 点')
    return a


class Journal:
    def __init__(self,folder):
        self.path=folder/'queue.json'
        self.order=['daily']
        self.mode=MODES[0]
        self.anchor=datetime.now().replace(second=0,microsecond=0)
        self.weekdays=()
        self.last=''
        self.pending=[]
        self.extra=[]
        self.active=''
        self.managed_free=''
        self.no_shop=False
        self.paid=False
        self.blocked=False
        self.rotation=None
        self.accounts=Accounts(self)
        self.cycles=Cycles()
        self.timed_options={}
        self.timed_rotation=None
        self.exit_from=''
        self.skip_coffee=False
        self.skip_vine_loss=False
        try:
            raw=json.loads(self.path.read_text(encoding='utf8'))
            order,pending,active=raw['order'],raw['pending'],raw['active']
            extra=raw.get('extra',[])
            if not order or type(order)!=list or type(pending)!=list or type(extra)!=list:raise ValueError
            for items in (order,pending,extra):
                if any(key not in TASKS for key in items) or len(set(items))!=len(items):raise ValueError
            if set(extra).intersection(order) or extra and not pending:raise ValueError
            if type(active)!=str:raise ValueError
            if active and (not pending or pending[0]!=active):raise ValueError
            if raw['mode'] not in MODES or type(raw['paid'])!=bool or type(raw['last'])!=str:raise ValueError
            anchor=datetime.fromisoformat(raw['anchor'])
            days=raw.get('weekdays',[])
            if (type(days)!=list or any(type(d)!=int or not 0<=d<=6 for d in days)
                    or len(set(days))!=len(days)):raise ValueError
            self.weekdays=tuple(sorted(days))
            if anchor.tzinfo or anchor.second or anchor.microsecond:raise ValueError
            if raw['last']:datetime.fromisoformat(raw['last'])
            self.order,self.pending,self.active=order,pending,active
            # Older journals have no proof that a manager owns the dispatch.
            self.managed_free=raw.get('managed_free','')
            if self.managed_free not in ('',*TASKS):raise ValueError
            # Older queues lost the original command line. While one is still
            # pending, don't assume its caller allowed spending secret clues.
            self.no_shop=raw.get('no_shop',bool(pending) and raw.get('rotation') is None)
            if type(self.no_shop)!=bool:raise ValueError
            # Managed dispatches have always included both snapshots, even
            # between begin() and dispatch(). Missing evidence isn't zero.
            if self.managed_free and (not raw.get('accounts') or 'cycles' not in raw):raise ValueError
            self.extra=extra
            self.exit_from=raw.get('exit_from','')
            self.skip_coffee=raw.get('skip_coffee',False)
            self.skip_vine_loss=raw.get('skip_vine_loss',False)
            if type(self.skip_vine_loss)!=bool:raise ValueError
            if type(self.skip_coffee)!=bool or self.exit_from not in ('','manual',*TASKS):raise ValueError
            if self.exit_from and (active or not pending):raise ValueError
            self.accounts.load(raw.get('accounts',{}),active)
            # Within one cycle only the currently dispatched task can have
            # both an open ledger and an entry left in the pending queue.
            if set(pending).intersection(self.accounts.rows)-{active}:raise ValueError
            if 'cycles' in raw:self.cycles.load(raw['cycles'])
            self.rotation=raw.get('rotation')
            if self.rotation is not None:
                r=self.rotation
                if not isinstance(r,dict) or not pending:raise ValueError
                validate_accounts(r['entries'],frozen=True)
                settings(r['options'])
                if type(r['first'])!=bool or type(r['total'])!=int or not len(r['entries'])<=r['total']<=30:raise ValueError
                if self.cycles.options!=r['entries'][0]['plan']['cycles']:raise ValueError
                if not set(pending)<=set(self.run_order)|set(extra):raise ValueError
            self.timed_options=raw.get('timed_options',{})
            self.timed_rotation=raw.get('timed_rotation')
            if self.timed_rotation is not None:
                if raw['mode']==MODES[0]:raise ValueError
                validate_accounts(self.timed_rotation,frozen=True)
            if not isinstance(self.timed_options,dict):raise ValueError
            self.mode,self.anchor,self.last,self.paid=raw['mode'],anchor,raw['last'],raw['paid']
        except FileNotFoundError:pass
        except (ValueError,TypeError,OSError,KeyError):
            self.blocked=True

    def save(self):
        with self.accounts.lock:self._save()

    def _save(self):
        if self.blocked:raise OSError('队列记录损坏或无法访问，请核对 queue.json')
        self.path.parent.mkdir(exist_ok=True,parents=True)
        data=dict(order=self.order,mode=self.mode,anchor=self.anchor.isoformat(),
                  last=self.last,paid=self.paid,pending=self.pending,active=self.active,extra=self.extra)
        data.update(accounts=self.accounts.snapshot(),cycles=self.cycles.snapshot(),exit_from=self.exit_from,skip_coffee=self.skip_coffee)
        data['skip_vine_loss']=self.skip_vine_loss
        data['timed_options']=self.timed_options
        if self.managed_free:data['managed_free']=self.managed_free
        if self.pending:data['no_shop']=self.no_shop
        if self.weekdays:data['weekdays']=self.weekdays
        if self.timed_rotation is not None:data['timed_rotation']=self.timed_rotation
        if self.rotation:data['rotation']=self.rotation
        atomic_write_text(self.path,json.dumps(data,ensure_ascii=False,indent=2))

    def scheduled(self,now):
        if self.blocked or not due(self.mode,self.anchor,now,self.last,self.weekdays):return False
        self.last=now.replace(second=0,microsecond=0).isoformat()
        self.save()
        return True

    @property
    def run_order(self):
        return self.rotation['entries'][0]['plan']['order'] if self.rotation else self.order

    def begin_rotation(self,entries):
        if self.active or self.pending or self.accounts.pending:raise ValueError('已有未完成的队列')
        validate_accounts(entries,frozen=True)
        self.managed_free=''
        self.no_shop=False
        self.rotation=dict(entries=list(entries),total=len(entries),options=self.cycles.options,first=True)
        self.exit_from=''
        self._begin_account()
        self.save()

    def _begin_account(self):
        self.rotation['first']=True
        self.cycles.options=self.rotation['entries'][0]['plan']['cycles']
        self.cycles.completed={}
        self.cycles.begin(False)
        self.accounts.reset()
        self.pending=self.run_order.copy()
        self.extra=[]

    def end_rotation(self):
        if self.rotation:
            self.cycles.options=self.rotation['options']
            self.cycles.completed={}
            self.rotation=None

    @property
    def has_spending(self):
        """Any authorization or charge in this run, including earlier cycles."""
        return (any(any(used.values()) for used in self.cycles.used.values())
                or any(any(row['spent'].values()) or any(row['caps'].values())
                       for row in self.accounts.rows.values()))

    @property
    def resumable_managed_task(self):
        """A stopped free dispatch whose journal proves its origin and limits."""
        key=self.managed_free
        if (key not in TASKS or self.blocked or self.accounts.pending or self.accounts.current
                or self.accounts.vine_loss_pending
                or self.pending!=[key] or self.active not in ('',key)
                or self.rotation or self.exit_from or self.extra or self.cycles.used or self.has_spending
                or self.cycles.index!=1 or self.cycles.count!=1):
            return ''
        # The process may have stopped between begin, dispatch and ledger open.
        rows=self.accounts.rows
        if rows and (not self.active or set(rows)!={key}):return ''
        return key

    def can_resume_managed(self,request):
        return bool(request and request.exit and request.budget==0 and request.task in TASKS
                    and request.task==self.resumable_managed_task)

    def begin(self,single=None,*,managed_free=False,no_shop=False):
        if self.active or self.pending or self.accounts.pending:raise ValueError('已有未完成的队列')
        self.accounts.reset()
        self.cycles.begin(bool(single))
        self.managed_free=single if single and managed_free else ''
        self.no_shop=no_shop
        self.exit_from=''
        self.extra=[]
        self.pending=[single] if single else self.order.copy()
        self.save()

    def insert_next(self,key):
        # Keep completed additions until the whole queue ends, including on restart.
        if self.rotation:raise ValueError('轮换期间不能插队')
        if (not self.pending or key not in TASKS or key in self.order or key in self.pending
                or key in self.extra or key in self.accounts.rows):
            raise ValueError('每项任务一轮只能执行一次')
        self.extra.append(key)
        self.managed_free=''
        self.pending.insert(int(bool(self.active)),key)
        self.save()

    def dispatch(self):
        if self.active or not self.pending:raise ValueError('需先核对未完成的任务')
        if self.accounts.pending:raise ValueError('请先核对账单')
        if self.pending[0] in self.accounts.rows:raise ValueError('本轮已有该项记录，未重复启动')
        self.exit_from=''
        if self.rotation:self.rotation['first']=False
        self.active=self.pending[0]
        self.save()
        return self.active

    def advance(self,*,skipped=False):
        if not self.active or self.active!=self.pending[0]:raise ValueError('队列顺序不一致')
        if self.accounts.pending:raise ValueError('请先核对账单')
        self.accounts.current=None
        self.pending.pop(0)
        self.managed_free=''
        if not self.pending:self.extra=[]
        self.cycles.advance(self,skipped)
        if self.rotation and not self.pending:
            self.rotation['entries'].pop(0)
            if self.rotation['entries'] and not skipped:self._begin_account()
            else:self.end_rotation()
        if not self.pending:self.no_shop=False
        # A manual skip says nothing about the visible game page. Require
        # the world HUD without discarding any outstanding reward.
        self.exit_from=('manual' if skipped else self.active) if self.pending else ''
        self.active=''
        self.save()
