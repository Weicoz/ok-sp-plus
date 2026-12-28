"""Verified weekly hotel results. Receipts are observations, never a spending budget."""
from dataclasses import asdict, dataclass
from datetime import datetime
import csv
import json
import re
import time
import unicodedata

from config_store import atomic_write_text
from hotel_setup import TIERS, ROMAN

MODES={'weekly':'首房周常','elite':'四层速刷'}
DISPLAY={'background':'后台','foreground':'前台','mixed':'中途切窗'}
SOURCES={'tier':'层级页','hall':'大厅','':'未核实'}


def energy_meter(reader,img):
    """Only use a complete energy fraction on the verified hotel page.

    Some versions show 规则说明 here. Membership, weekly points and the
    application's zero budget are never substitutes for a missing balance.
    """
    if reader is None or img is None:return
    try:
        words=reader.words(img,991,16,1256,65,.90,2.5)
    except (ValueError,RuntimeError):
        return
    amounts=[]
    for word,x,y in words:
        if not (1006<=x<=1240 and 28<=y<=54):continue
        text=unicodedata.normalize('NFKC',word).replace(' ','')
        m=re.fullmatch(r'(?:精力|体力)?(0|[1-9][0-9]{0,2})/240\+?',text)
        if m and int(m[1])<=240:amounts.append((int(m[1]),x,y))
    if len(amounts)==1:return amounts[0]


def _recovery_label(items):
    attempts=[r.unstuck_attempts for r in items if r.unstuck_attempts is not None]
    label=f'复位尝试 {sum(attempts)} 次' if attempts else '复位尝试未记录'
    if attempts and len(attempts)<len(items):
        label+=f'（已记录 {len(attempts)}/{len(items)} 局）'
    return f'{label} · 卡门恢复 {sum(r.recoveries for r in items)} 次（保留/续订）'


@dataclass(frozen=True)
class Receipt:
    at:int
    mode:str
    display:str
    tier:str
    rank:int
    number:int
    before:int
    after:int
    cap:int
    elapsed_ms:int
    stay_ms:int
    recoveries:int
    source:str=''
    start_energy:int|None=None
    end_energy:int|None=None
    unstuck_attempts:int|None=None  # Older receipts did not count in-room resets.

    def __post_init__(self):
        ints=(self.at,self.rank,self.number,self.before,self.after,self.cap,
              self.elapsed_ms,self.stay_ms,self.recoveries)
        if (not all(type(n) is int for n in ints) or self.mode not in MODES
                or self.display not in DISPLAY or self.tier not in TIERS
                or self.source not in SOURCES or not 0<=self.before<=self.after<=self.cap
                or not 100<=self.cap<1000000 or not 0<self.rank<len(ROMAN)
                or not 1<=self.number<=150 or not 0<=self.recoveries<=24
                or not 0<self.at<32503680000 or not 0<=self.stay_ms<=self.elapsed_ms<=10800000):
            raise ValueError('无效的速刷记录')
        if self.unstuck_attempts is not None and (
                type(self.unstuck_attempts) is not int or not 0<=self.unstuck_attempts<=12):
            raise ValueError('无效的复位尝试次数')
        for n in (self.start_energy,self.end_energy):
            valid=type(n) is int and 0<=n<=240 if self.source else n is None
            if not valid:
                raise ValueError('无效的精力记录')

    @property
    def gained(self):return self.after-self.before

    @property
    def decreased(self):return bool(self.source and self.end_energy<self.start_energy)

    @property
    def status(self):
        if self.decreased:return '精力下降'
        return '已到账' if self.gained else '未涨分'

    @property
    def balance_label(self):
        if not self.source:return '精力未核实'
        return f'精力 {self.start_energy} → {self.end_energy}'

    @property
    def recovery_label(self):return _recovery_label([self])


class StayMeter:
    """Two independent reads on the same type of screen on each side of a stay."""
    def __init__(self):
        self.start=None
        self.surfaces=set()
        self.recoveries=0
        self.unstuck_attempts=0
        self.initial={}
        self.current={}
        self.candidate=None
        self.receipt=None

    def observe(self,background,now):
        if self.start is None:self.start=now
        self.surfaces.add('background' if background else 'foreground')

    def sample(self,v,img,page,now):
        hit=energy_meter(v,img)
        last=self.candidate
        self.candidate=None
        if hit is None:
            self.current.pop(page,None)
            return
        amount,x,y=hit
        self.candidate=(page,amount,x,y,now)
        if (last and last[:2]==(page,amount) and 0<now-last[4]<=2.
                and abs(x-last[2])<=6 and abs(y-last[3])<=6):
            self.current[page]=amount,now
        else:self.current.pop(page,None)

    def registered(self,now):
        self.initial={page:n for page,(n,t) in self.current.items() if 0<=now-t<=100}
        self.current={}
        self.candidate=None
        self.recoveries=0
        self.unstuck_attempts=0

    def close(self,sprint,value,now):
        # Only compare measurements made in the same UI. A regeneration
        # between samples changes the net balance, not the confirmed spend.
        reading={}
        for page in ('tier','hall'):
            if page in self.initial and page in self.current:
                n,at=self.current[page]
                if 0<=now-at<=30:
                    reading=dict(source=page,start_energy=self.initial[page],end_energy=n)
                    break
        display=next(iter(self.surfaces)) if len(self.surfaces)==1 else 'mixed'
        tier,rank=sprint.context
        before,cap=sprint.before
        started=self.start if self.start is not None else sprint.registered_at
        self.receipt=Receipt(int(time.time()),sprint.mode,display,tier,rank,sprint.done+1,
                             before,value,cap,round((now-started)*1000),
                             round((now-sprint.registered_at)*1000),self.recoveries,
                             unstuck_attempts=self.unstuck_attempts,**reading)
        self.start=now
        self.surfaces.clear()
        self.initial={}
        self.candidate=None
        return self.receipt


class SprintHistory:
    """Bounded local file independent of queue and payment records."""
    limit=500

    def __init__(self,folder):
        self.path=folder/'hotel_sprints.json'
        self.warning=''
        self.rows=[]
        try:
            if not self.path.exists():return
            if self.path.stat().st_size>1024*1024:raise ValueError
            items=json.loads(self.path.read_text(encoding='utf8'))
            if not isinstance(items,list):raise ValueError
            self.rows=[Receipt(**item) for item in items[-self.limit:]]
        except (ValueError,TypeError,OSError,RecursionError):
            self.warning='速刷记录无法读取，本次仅在内存中显示。'

    def add(self,record):
        if not isinstance(record,Receipt):raise ValueError('速刷统计缺少结算记录')
        self.rows=(self.rows+[record])[-self.limit:]
        if self.warning:return
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            data=json.dumps([asdict(r) for r in self.rows],ensure_ascii=False)
            atomic_write_text(self.path,data)
        except OSError:
            self.warning='速刷记录保存失败，本次仅在内存中显示。'

    def summary(self):
        lines=[self.warning] if self.warning else []
        for key,name in MODES.items():
            for state,display in DISPLAY.items():
                items=[r for r in self.rows if r.mode==key and r.display==state]
                if not items:continue
                elapsed=sum(r.elapsed_ms for r in items)
                points=sum(r.gained for r in items)
                speed=f'{points*60000/elapsed:.1f} 功绩/分钟' if elapsed else '耗时未核实'
                checked=sum(bool(r.source) for r in items)
                drops=sum(r.decreased for r in items)
                lines.append(f'{name} · {display}　{len(items)} 局 · +{points} · {speed}'
                             f' · {_recovery_label(items)}'
                             f' · 精力已核实 {checked}/{len(items)} 局'
                             +(f' · 下降 {drops} 局' if drops else ''))
        return '\n'.join(lines)

    def export(self,path):
        with open(path,'w',encoding='utf-8-sig',newline='') as output:
            out=csv.writer(output)
            out.writerow(['结算时间','模式','运行窗口','层级','难度','本次序号','结算状态',
                          '入场功绩','结算功绩','周上限','增加功绩','整轮秒数','入住至到账秒数',
                          '每分钟功绩','卡门恢复次数','精力来源','入场精力','结算精力','精力净变化','复位尝试次数'])
            for r in self.rows:
                out.writerow([datetime.fromtimestamp(r.at).isoformat(),MODES[r.mode],DISPLAY[r.display],
                              r.tier,ROMAN[r.rank],r.number,r.status,r.before,r.after,r.cap,r.gained,
                              r.elapsed_ms/1000,r.stay_ms/1000,round(r.gained*60000/r.elapsed_ms,2)
                              if r.elapsed_ms else None,r.recoveries,SOURCES[r.source],r.start_energy,
                              r.end_energy,r.end_energy-r.start_energy if r.source else None,r.unstuck_attempts])
