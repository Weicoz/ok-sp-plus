"""Write-ahead resource accounting for one queue run, stored with its progress."""
import re
from threading import RLock

RESOURCES={'energy':'精力','leisure':'空闲行程','item':'绿色消耗品'}
ALLOWED={'daily':set(RESOURCES),'hotel':{'energy'},'coffee':{'leisure'},'vine':{'leisure'}}
STAGES={'training':'历练','estate':'派遣','gifts':'活跃奖励','pass':'侦探行令',
        'stages':'阶段计划','coffee':'峰值营业','item':'消耗品'}
ROUND=re.compile(r'完成第([1-9][0-9]{0,2})局')


def amounts(values,task):
    if not isinstance(values,dict) or not values.keys()<=ALLOWED[task]:raise ValueError
    if any(type(n)!=int or not 0<=n<=10000 for n in values.values()):raise ValueError
    return dict(values)


def options(values,task):
    if values=={}:return {}
    if task not in ('vine','coffee') or not isinstance(values,dict):raise ValueError
    rounds,mode=values['rounds'],values['mode']
    if mode not in (('peak','daily') if task=='coffee' else ('repeat','advance')):raise ValueError
    if task=='coffee' and rounds is None:
        reserve=values.get('reserve')
        if type(reserve)!=int or not 0<=reserve<=300:raise ValueError
        return dict(rounds=None,mode=mode,reserve=reserve)
    if type(rounds)!=int or not 1<=rounds<=(15 if task=='coffee' else 99):raise ValueError
    return dict(rounds=rounds,mode=mode)


def completed_rounds(row):
    return max((int(m[1]) for s in row['steps'] if (m:=ROUND.fullmatch(s))),default=0)


class Accounts:
    def __init__(self,journal):
        self.journal=journal
        self.lock=RLock()
        self.reset()

    def reset(self):
        self.rows={}
        self.pending=None
        self.current=None

    def load(self,data,active):
        if not isinstance(data,dict):raise ValueError
        if data and not {'rows','pending'}<=data.keys():raise ValueError
        rows=data.get('rows',{})
        if not isinstance(rows,dict) or not rows.keys()<=ALLOWED.keys():raise ValueError
        for key,row in rows.items():
            if not isinstance(row,dict):raise ValueError
            spent=amounts(row['spent'],key)
            caps=amounts(row['caps'],key)
            steps=row['steps']
            if any(n>caps.get(k,0) for k,n in spent.items()):raise ValueError
            if (not isinstance(steps,list) or len(steps)>300 or
                    any(not isinstance(s,str) or not 0<len(s)<=80 for s in steps)):raise ValueError
            self.rows[key]=dict(spent=spent,caps=caps,steps=steps,options=options(row.get('options',{}),key))
        entry=data.get('pending')
        if entry is not None:
            if not isinstance(entry,list) or len(entry)!=3 or entry[0]!=active or active not in rows:raise ValueError
            key,resource,n=entry
            self.check(key,resource,n)
            self.pending=tuple(entry)

    def check(self,key,resource,n):
        row=self.rows[key]
        limit=row.get('options',{}).get('rounds')
        if limit is not None and completed_rounds(row)>=limit:
            raise ValueError('已达到本项局数上限，未重复领取')
        if (resource not in ALLOWED[key] or type(n)!=int or n<=0 or
                row['spent'].get(resource,0)+n>row['caps'].get(resource,0)):
            raise ValueError('资源类型或金额超出本项上限')

    def snapshot(self):
        return dict(rows=self.rows,pending=self.pending)

    def open(self,key,caps,settings=None):
        with self.lock:
            if self.journal.active!=key or self.pending:raise ValueError('请先核对上次消费')
            # Only the first dispatch authorizes spending. Resuming an open
            # task keeps the historical caps for reporting, never for payment.
            resumed=key in self.rows
            row=self.rows.setdefault(key,dict(caps=amounts(caps,key),spent={},steps=[]))
            if not row.get('options'):row['options']=options(settings or {},key)
            self.current=TaskLedger(self,key,row,{} if resumed else caps)
            self.journal.save()
            return self.current

    def settle(self,charged):
        with self.lock:
            if not self.pending:raise ValueError('没有待核对的账单')
            key,resource,n=self.pending
            row=self.rows[key]
            old=row['spent'].copy()
            # One confirmed bill settles one game, regardless of the number of shares.
            count=len(row['steps'])
            if charged:
                if key in ('coffee','vine'):
                    number=completed_rounds(row)+1
                    if number>(150 if key=='coffee' else 99) or count>=300:raise ValueError('局数异常，请核对记录')
                    row['steps'].append(f'完成第{number}局')
                row['spent'][resource]=old.get(resource,0)+n
            entry,self.pending=self.pending,None
            try:self.journal.save()
            except (ValueError,OSError):
                row['spent']=old
                del row['steps'][count:]
                self.pending=entry
                self.journal.blocked=True
                raise

    def report(self,titles):
        with self.lock:
            totals={k:0 for k in RESOURCES}
            rows=[]
            for key,row in self.rows.items():
                costs=[]
                for resource,cap in row['caps'].items():
                    n=row['spent'].get(resource,0)
                    totals[resource]+=n
                    costs.append(f'{RESOURCES[resource]} {n}/{cap}')
                step=row['steps'][-1] if row['steps'] else ''
                rows.append(' · '.join(filter(None,[titles[key],*costs,STAGES.get(step,step)])))
            if not rows:return ''
            rows.insert(0,'本轮已核实   '+'   '.join(f'{RESOURCES[k]} {n}' for k,n in totals.items()))
            if self.pending:
                k,res,n=self.pending
                rows.append(f'待核对 · {titles[k]} · {RESOURCES[res]} {n}，未计入已核实消耗')
            return '\n'.join(rows)


class TaskLedger:
    def __init__(self,book,key,row,caps):
        self.book,self.key,self.row=book,key,row
        self.caps=amounts(caps,key)

    @property
    def rounds(self):
        with self.book.lock:
            return completed_rounds(self.row)

    @property
    def settings(self):
        with self.book.lock:return self.row['options'].copy()

    @property
    def stay_started(self):
        with self.book.lock:
            return any(s=='已发起旅馆入住' or s.startswith('已确认旅馆第 ') for s in self.row['steps'])

    def completed(self,step):
        with self.book.lock:return step in self.row['steps']

    @property
    def pending(self):
        with self.book.lock:
            p=self.book.pending
            return p[1:] if p else None

    def spent(self,resource):
        with self.book.lock:return self.row['spent'].get(resource,0)

    def _check(self):
        if self.book.current is not self or self.book.journal.blocked or self.book.journal.active!=self.key:
            raise RuntimeError('本次队列已停止或账本不可写')

    def _save(self):
        try:self.book.journal.save()
        except (ValueError,OSError) as exc:
            self.book.journal.blocked=True
            raise RuntimeError('无法保存任务进度，停止操作') from exc

    def checkpoint(self,step):
        with self.book.lock:
            self._check()
            if step in self.row['steps']:return
            if not isinstance(step,str) or not 0<len(step)<=80 or len(self.row['steps'])>=300:
                raise RuntimeError('无效的进度记录')
            self.row['steps'].append(step)
            self._save()

    def reserve(self,resource,amount):
        with self.book.lock:
            self._check()
            if self.book.pending:raise RuntimeError('已有待核对消费，不重复领取')
            try:self.book.check(self.key,resource,amount)
            except ValueError as exc:raise RuntimeError(str(exc)) from exc
            if self.spent(resource)+amount>self.caps.get(resource,0):
                raise RuntimeError('本轮不允许继续消费')
            self.book.pending=(self.key,resource,amount)
            self._save()

    def commit(self,resource,amount):
        with self.book.lock:
            self._check()
            if self.book.pending!=(self.key,resource,amount) or type(amount)!=int:
                raise RuntimeError('账单和预扣不一致，请核对')
            try:self.book.settle(True)
            except (ValueError,OSError) as exc:raise RuntimeError('确认结果未能保存，请核对账单') from exc
