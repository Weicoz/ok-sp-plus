"""Local observations only. These records never authorize payments or recovery."""
from collections import defaultdict
from datetime import datetime
import csv
import json
import logging
from threading import Lock
import time

from config_store import atomic_write_text
from hotel_stats import SprintHistory


class RoomTimes(dict):
    """Keep the floor -> whole seconds API and carry visit counts to reports."""
    def __init__(self,elapsed,visits):
        super().__init__((n,round(seconds)) for n,seconds in elapsed.items())
        self.visits=dict(visits)


class RoomTimer:
    """Confirm floor changes twice. Saving and renewing a room is one visit."""
    def __init__(self):
        self.lock=Lock()
        self.current=0
        self.start=self.first=self.change=None
        self.candidate=0
        self.departing=False
        self.closed=False
        self.seconds={}
        self.last_read=-100.
        self.sprint_run=None
        self.active=self.previous=self.battle_at=None
        self.elapsed=defaultdict(float)
        self.visits=defaultdict(int)
        self.visited=set()

    def observe(self,floor,now,*,door=False,entered=False):
        with self.lock:
            if self.closed:return
            if entered and self.first is None:self.first=now
            if self.departing and entered and self.change is None:self.change=now
            if type(floor)!=int or not 1<=floor<=12 or floor<self.current:return
            if floor==self.current:
                self.change=None
                self.candidate=0
                self.departing=door
                return
            if self.candidate!=floor:
                self.candidate=floor
                self.since=now
                return
            if self.current:
                boundary=self.change if self.change is not None else self.since
                self.seconds[self.current]=max(0,round(boundary-self.start))
            else:boundary=self.first if self.first is not None else self.since
            self.current,self.start=floor,boundary
            self.departing=door
            self.change=None
            self.candidate=0

    def sample(self,hotel,img,battle,vision,stamp):
        sprint=getattr(hotel,'sprint',None)
        phase=getattr(sprint,'phase',None)
        if isinstance(phase,str) and phase and phase!='idle':
            with self.lock:
                if not self.closed:self._sprint(hotel,sprint,img,battle,stamp)
            return
        if img is None or hotel.recovery.phase or hotel.checkout.phase:return
        stage=hotel.stage
        door=stage in ('doors','shop_exit')
        floor=None
        if not battle:
            if door:floor=getattr(hotel.route,'observed_floor',None)
            elif stage=='phone':floor=hotel.phone.floor
            elif stage=='chest' and hotel.chest.floor:floor=int(hotel.chest.floor.split('/')[0])
            elif vision is not None and stage in ('start','approach','event','finish') and (
                    stage=='finish' or stamp-self.last_read>=.45):
                # Do not add OCR work on the combat path or when steering toward a door.
                self.last_read=stamp
                text=''.join(t for t,_,_ in vision.words(img,19,95,106,128,.75,2.5)).replace(' ','')
                number,_,total=text.partition('/')
                if total in ('8','12') and number.isdecimal() and int(number)<=int(total):
                    floor=int(number)
        self.observe(floor,stamp,door=door,entered=battle or stage in ('approach','start','event','phone','buy'))

    def _sprint(self,hotel,sprint,img,battle,stamp):
        # Count only intervals observed inside one stay. The receipt may arrive
        # long after the last battle. Closing the report must not add that gap.
        run=sprint.done
        if run!=self.sprint_run:
            self.sprint_run=run
            self.active=self.previous=self.battle_at=None
            self.visited.clear()
        stage=hotel.stage
        if (sprint.phase!='room' or getattr(sprint,'halted',False) is True
                or getattr(sprint,'owned',True) is False or img is None
                or hotel.recovery.phase or hotel.checkout.phase
                or stage in ('lobby','result','finish')):
            self.previous=self.battle_at=None
            return
        # Sprint already verifies the assignment before starting a fight.
        # A fight can also start immediately after passing the elite door.
        assigned=getattr(sprint,'assigned',None)
        fought=getattr(sprint,'fought',False) is True
        if battle and self.battle_at is None:self.battle_at=stamp
        floor=None
        if fought and isinstance(assigned,tuple) and len(assigned)==2:
            floor=assigned[0]
        if stage in ('doors','shop_exit') and not battle:
            route=getattr(hotel,'route',None)
            confirmed=getattr(route,'confirmed_room',None)
            if (isinstance(confirmed,tuple) and len(confirmed)==2
                    and confirmed[0]==getattr(route,'observed_floor',None)):
                floor=confirmed[0]
        elif stage=='phone' and not battle:floor=hotel.phone.floor
        elif stage in ('approach','start') and not battle and not fought:
            self.previous=self.battle_at=None
            return
        if type(floor)==int and 1<=floor<=12 and (not self.active or floor>=self.active):
            if self.active!=floor:
                self.active=floor
                self.previous=self.battle_at if fought else None
            if floor not in self.visited:
                self.visited.add(floor)
                self.visits[floor]+=1
            self.battle_at=None
        elif battle or self.battle_at is not None:
            # No provisional number is charged to the previous room.
            self.previous=None
            return
        if self.active:
            start=self.previous if self.previous is not None else stamp
            self.elapsed[self.active]+=max(0,stamp-start)
            self.previous=stamp

    def finish(self,now=None):
        with self.lock:
            if self.closed:return {}
            self.closed=True
            if self.visits:return RoomTimes(self.elapsed,self.visits)
            if self.current:
                end=now if now is not None else time.monotonic()
                self.seconds[self.current]=max(0,round(end-self.start))
            return dict(self.seconds)


UNITS={'历练':'份','材料':'个','旅馆':'次','未归属精力':'点'}


class RunDetails:
    limit=500

    def __init__(self,folder):
        self.sprints=SprintHistory(folder)
        self.path=folder/'run_details.json'
        self.rows=[]
        self.warning=''
        try:
            if not self.path.exists():return
            data=json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(data,list):raise ValueError
            for row in data[-self.limit:]:
                at,kind,name,count,seconds=row
                if (kind not in UNITS or not isinstance(name,str) or not name or len(name)>100
                        or type(at)!=int or not 0<at<32503680000
                        or type(count)!=int or count<0
                        or (seconds is not None and (type(seconds)!=int or seconds<0))):
                    raise ValueError
                self.rows.append(row)
        except (OSError,ValueError,TypeError,RecursionError):
            self.rows=[]
            self.warning='旧统计文件无法读取，本次明细仅在内存显示。'

    def add(self,book=None,rooms=None,sprint=None):
        if sprint is not None:self.sprints.add(sprint)
        now=int(time.time())
        rows=[]
        if book is not None:
            stats=book.statistics()
            paid,elapsed=stats['dungeons'],stats['seconds']
            for name in sorted(paid.keys() | elapsed.keys()):
                rows.append([now,'历练',name,paid.get(name,0),elapsed.get(name)])
            for name,amount in stats['materials'].items():
                if amount>0:rows.append([now,'材料',name,amount,None])
            if stats['unknown_energy']:
                rows.append([now,'未归属精力','未确认副本',stats['unknown_energy'],None])
        visits=getattr(rooms,'visits',{})
        for floor,seconds in (rooms or {}).items():
            rows.append([now,'旅馆',f'第 {floor} 间',visits.get(floor,1),seconds])
        if not rows:return
        self.rows=(self.rows+rows)[-self.limit:]
        if self.warning:return
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            atomic_write_text(self.path,json.dumps(self.rows,ensure_ascii=False))
        except OSError:
            logging.exception('运行明细保存失败')
            self.warning='明细保存失败，本次仅在内存显示。'

    def summary(self):
        totals=defaultdict(lambda:[0,None])
        for _,kind,name,n,t in self.rows:
            item=totals[kind,name]
            item[0]+=n
            if t is not None:item[1]=(item[1] or 0)+t
        lines=[self.warning] if self.warning else []
        for kind,unit in UNITS.items():
            values=[]
            for (k,name),(n,t) in totals.items():
                if k!=kind:continue
                suffix=f' · {t//60}分{t%60:02d}秒' if t is not None else ''
                values.append(f'{name} {n} {unit}{suffix}')
            if values:lines.append(kind+'　'+'　 /　'.join(values))
        weekly=self.sprints.summary()
        if weekly:lines.append(weekly)
        return '\n'.join(lines) or '暂无已核实的副本、房间或材料记录'

    def export(self,path):
        with open(path,'w',encoding='utf-8-sig',newline='') as f:
            out=csv.writer(f)
            out.writerow(['记录时间','类型','名称','数量','单位','耗时（秒）'])
            for at,kind,name,n,t in self.rows:
                if name.lstrip().startswith(('=','+','-','@')):name="'"+name
                out.writerow([datetime.fromtimestamp(at).isoformat(),kind,name,n,UNITS[kind],t])
