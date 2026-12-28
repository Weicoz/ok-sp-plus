"""Bounded queue cycles, in the same atomic file as reservations and checkpoints."""
from datetime import datetime
import math
import time
from queue_ledger import RESOURCES, ALLOWED, amounts, BY_BALANCE

FIELDS={'repeat':(1,99),'interval':(0,86400),'cooldown':(0,86400)}


def settings(data):
    if not isinstance(data,dict) or set(data)!=set(FIELDS):raise ValueError('循环设置不完整')
    for key,(low,high) in FIELDS.items():
        if type(data[key]) is not int or not low<=data[key]<=high:raise ValueError('循环设置超出范围')
    return dict(data)


def stamp(n):
    if type(n) is not int or not 0<=n<=32503680000:raise ValueError('计划时间无效')
    return n


class Cycles:
    def __init__(self):
        self.options=dict(repeat=1,interval=0,cooldown=0)
        self.completed={}
        self.history=[]
        self.begin(False)

    def begin(self,single):
        self.index=1
        self.count=1 if single else self.options['repeat']
        self.until=0
        self.used={}

    def load(self,data):
        if not isinstance(data,dict):raise ValueError
        self.options=settings(data['options'])
        self.index,self.count=data['index'],data['count']
        if type(self.index)!=int or type(self.count)!=int or not 1<=self.index<=self.count<=99:raise ValueError
        self.until=stamp(data['until'])
        for name in ('used','completed'):
            values=data[name]
            if not isinstance(values,dict) or not values.keys()<=ALLOWED.keys():raise ValueError
            setattr(self,name,{k:amounts(v,k) if name=='used' else stamp(v) for k,v in values.items()})
        hist=data['history']
        if not isinstance(hist,list) or len(hist)>500:raise ValueError
        for row in hist:
            if not isinstance(row,list) or len(row)!=6:raise ValueError
            at,key,index,seconds,status,costs=row
            stamp(at)
            stamp(seconds)
            if (type(index)!=int or not 1<=index<=99 or key not in ALLOWED
                    or status not in ('完成','暂停','跳过')):raise ValueError
            amounts(costs,key)
        self.history=hist

    def snapshot(self):
        return {k:getattr(self,k) for k in ('options','index','count','until','used','completed','history')}

    def wait(self,key,now=None):
        cooldown=self.options['cooldown']
        deadline=max(self.until,self.completed.get(key,0)+cooldown if cooldown else 0)
        return max(0,math.ceil(deadline-(time.time() if now is None else now)))

    def record(self,key,status,seconds,costs):
        self.history.append([int(time.time()),key,self.index,max(0,int(seconds)),status,dict(costs)])
        self.history=self.history[-500:]

    def advance(self,j,skipped):
        now=math.ceil(time.time())
        if not skipped:self.completed[j.active]=now
        if j.pending or self.index==self.count:return
        if skipped:
            # Skipping the last task must not silently re-arm another cycle.
            self.count=self.index
            return
        for k,row in j.accounts.rows.items():
            previous=self.used.setdefault(k,{})
            for res,n in row['spent'].items():previous[res]=previous.get(res,0)+n
        self.index+=1
        self.until=now+self.options['interval'] if self.options['interval'] else 0
        j.accounts.reset()
        j.pending=j.run_order.copy()

    def remaining(self,key,caps):
        used=self.used.get(key,{})
        return {r:BY_BALANCE if n==BY_BALANCE else max(0,n-used.get(r,0)) for r,n in caps.items()}

    def summary(self,tasks):
        if not self.history:return '暂无任务记录'
        totals={r:sum(row[-1].get(r,0) for row in self.history) for r in RESOURCES}
        done=sum(row[4]=='完成' for row in self.history)
        paused=sum(row[4]=='暂停' for row in self.history)
        lines=[f'最近 {len(self.history)} 项 · 完成 {done} · 暂停 {paused} · 跳过 {len(self.history)-done-paused}'
               +f' · 执行 {sum(row[3] for row in self.history)} 秒',
               '已确认消耗   '+'   '.join(f'{RESOURCES[r]} {n}' for r,n in totals.items())]
        for at,key,index,seconds,status,costs in reversed(self.history[-8:]):
            when=datetime.fromtimestamp(at).strftime('%m-%d %H:%M')
            cost='  '.join(f'{RESOURCES[r]} {n}' for r,n in costs.items() if n)
            lines.append(f'{when}   第 {index} 轮   {tasks[key]}   {status}   {seconds} 秒   {cost}'.rstrip())
        return '\n'.join(lines)
