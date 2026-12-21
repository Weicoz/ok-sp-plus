"""One daily run. The worker only sees a frozen snapshot of the user's targets."""
from dataclasses import dataclass, field

WEEKLY='重案回顾'


@dataclass(frozen=True)
class Need:
    index:int
    group:str
    name:str
    unit:int
    item:str
    gap:int
    drop:int
    remaining:int
    actual:int=0

    def runs(self,gain=0,used=0):
        # Actual drops can shorten a stop, never extend its original allowance.
        planned=min(self.remaining,(self.gap+self.drop-1)//self.drop)
        return max(0,min(planned-used,(self.gap-gain+self.drop-1)//self.drop))


@dataclass(frozen=True)
class TrainingBatch:
    needs:tuple[Need,...]
    limit:int
    auto_scan:bool=False
    account_uid:str=field(default='',repr=False)
    refresh_weekly:bool=False
    fallback:tuple[str,str,int]|None=None
    weekly_first:str=''

    @property
    def names(self):
        return tuple(dict.fromkeys(n.name for n in self.needs))

    def targets(self,name):
        return tuple(n for n in self.needs if n.name==name)

    @property
    def weekly(self):
        return min((n.remaining for n in self.needs if n.group==WEEKLY),default=0)

    @classmethod
    def build(cls,rows,budget,weekly_first=''):
        needs=tuple(Need(i,g.group,g.name,g.unit,g.item,g.gap,g.drop,
                         g.remaining if g.group==WEEKLY else g.runs_needed,g.actual)
                    for i,g in rows if (g.gap or g.name==weekly_first) and
                    (g.group!=WEEKLY or g.remaining) and g.unit<=budget)
        if weekly_first and any(n.name==weekly_first for n in needs):
            return cls(needs,budget,weekly_first=weekly_first)
        draft=cls(needs,budget)
        # A receipt for a dungeon covers every material tier on its card.
        # Both weekly bosses draw from the same pool.
        weekly=draft.weekly
        total=0
        for name in draft.names:
            targets=draft.targets(name)
            runs=max(n.runs() for n in targets)
            if targets[0].group==WEEKLY:
                runs=min(runs,weekly)
                weekly-=runs
            total+=runs*targets[0].unit
        return cls(needs,min(total,budget))


class TrainingProgress:
    """Only confirmed receipts contribute. Never write estimates to actual inventory."""
    def __init__(self,batch):
        self.batch=batch
        self.claims={}
        self.gains={}
        self.weekly=batch.weekly
        self.exhausted=False
        self.unknown=0
        self.unknown_weekly=0
        self.quota_checked=False
        self.before=None
        self.after={}
        self.drops={}
        self.estimated=set()
        self.on_fixed=False
        self.fixed_spent=0

    @property
    def items(self):
        return {n.item for n in self.batch.needs if n.item}

    def runs(self,n,used):
        gain=self.gains.get(n.index,0)
        if self.before is not None and n.item:
            # Missing materials may be off-screen. Never assume zero.
            if n.item not in self.before:return 0
            gain+=max(0,self.before[n.item]-n.actual)
        return n.runs(gain,used)

    def allowance(self,name,available):
        if self.on_fixed:
            group,fixed,unit=self.batch.fallback
            if name!=fixed:return 0
            if group==WEEKLY:available=min(available,self.weekly*unit)
            return available//unit*unit
        targets=self.batch.targets(name)
        first=targets[0]
        used=self.claims.get(name,0)
        runs=max(self.runs(n,used) for n in targets)
        if first.group==WEEKLY:
            if name==self.batch.weekly_first and not any(
                    self.runs(n,self.claims.get(n.name,0)) for n in self.batch.needs
                    if n.group==WEEKLY and n.name!=name):
                runs=self.weekly
            runs=min(runs,self.weekly)
        return min(runs,available//first.unit)*first.unit

    def record(self,name,runs,amounts,verified):
        if self.on_fixed:
            group,fixed,unit=self.batch.fallback
            if fixed!=name:raise RuntimeError('固定副本与结算不符')
            if group==WEEKLY:self.weekly-=runs
            if verified:self.fixed_spent+=runs*unit
            else:self.unknown+=runs*unit
            if not self.batch.targets(name):return
            # Same dungeon can be both a material target and the fixed task.
            # Include its drops in the inventory check, never double bill it.
            for item in {n.item for n in self.batch.targets(name) if n.item}:
                if item in amounts:self.drops[item]=self.drops.get(item,0)+amounts[item]
                else:self.estimated.add(item)
            return
        targets=self.batch.targets(name)
        first=targets[0]
        if first.group==WEEKLY:
            self.weekly-=runs
            if not verified:self.unknown_weekly+=runs
        if not verified:
            self.unknown+=runs*first.unit
            return
        self.claims[name]=self.claims.get(name,0)+runs
        for item in {n.item for n in targets if n.item}:
            if item in amounts:self.drops[item]=self.drops.get(item,0)+amounts[item]
            else:self.estimated.add(item)
        for n in targets:
            gain=amounts.get(n.item,runs*n.drop) if n.item else runs*n.drop
            self.gains[n.index]=self.gains.get(n.index,0)+gain

    def reconcile(self):
        """Return the confirmed stock and whether manual review is still needed."""
        stock=dict(self.before or {})
        review=bool(self.unknown)
        parts=[]
        from silver_match import ITEMS
        checked=set()
        for n in self.batch.needs:
            if n.name not in self.claims:continue
            item=n.item
            if not item:
                review=True
                continue
            if item in checked:continue
            checked.add(item)
            count=self.drops.get(item,0)
            exact=item not in self.estimated
            text=ITEMS[item]
            if item in stock and item in self.after:
                delta=self.after[item]-stock[item]
                stock[item]=self.after[item]
                text+=f' 库存变化 {delta:+d}'
                if delta<=0 or (exact and delta!=count) or delta<count:
                    review=True
                    text+=' · 不一致'
            else:review=True
            if count:text+=f' · 结算识别 {count}'
            if not exact:text+=' · 部分结算未识别'
            parts.append(text)
        return stock,review,'、'.join(parts)

    def next_target(self,current,available):
        if self.on_fixed:return None
        names=self.batch.names
        later=list(names[names.index(current)+1:])
        first=self.batch.weekly_first
        if first and current!=first and first not in later and self.batch.targets(current)[0].group==WEEKLY:
            later.insert(0,first)
        for name in later:
            amount=self.allowance(name,available)
            if amount:return self.batch.targets(name)[0],amount
        if self.batch.fallback and not self.unknown:
            if self.before is not None and self.items-self.before.keys():return None
            group,name,unit=self.batch.fallback
            if group==WEEKLY and not any(n.group==WEEKLY for n in self.batch.needs):
                self.weekly=3  # capped again by the live difficulty page
            if available>=unit and (group!=WEEKLY or self.weekly):
                self.on_fixed=True
                amount=self.allowance(name,available)
                return Need(-1,group,name,unit,'',amount//unit,1,amount//unit),amount
        return None

    def summary(self):
        parts=[f'{name} {runs} 份' for name,runs in self.claims.items()]
        if self.fixed_spent:parts.append(f'固定副本 {self.batch.fallback[1]} {self.fixed_spent} 点')
        if self.unknown:parts.append(f'接手未核实副本 {self.unknown} 点')
        return '、'.join(parts)
