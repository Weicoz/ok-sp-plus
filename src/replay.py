"""Structured operation journal and offline replay helpers.

The worker records state changes and input results in a small in-memory ring.
The same records can be exported as JSONL in the diagnostic archive and read
back later to inspect or reproduce a transition sequence without screen frames.
"""
import json
import threading
import time
from collections import deque
from pathlib import Path


class Journal:
    def __init__(self,limit=300):
        self._lock=threading.Lock()
        self._items=deque(maxlen=limit)
        self._seq=0

    def clear(self):
        with self._lock:
            self._items.clear()
            self._seq=0

    def add(self,kind,**fields):
        with self._lock:
            self._seq+=1
            record={'seq':self._seq,'time':round(time.time(),3),'kind':str(kind)}
            record.update(fields)
            self._items.append(record)
            return dict(record)

    def snapshot(self):
        with self._lock:
            return [dict(item) for item in self._items]

    def summary(self):
        rows=self.snapshot()
        counts={}
        for row in rows:counts[row['kind']]=counts.get(row['kind'],0)+1
        return {'records':len(rows),'kinds':counts,
                'last_seq':rows[-1]['seq'] if rows else 0}


def to_jsonl(rows):
    return ''.join(json.dumps(redact_record(row),ensure_ascii=False,separators=(',',':'))+'\n'
                   for row in rows)


def redact_record(row):
    from diagnostics import redact
    return redact(row)


def load_jsonl(path_or_text,*,max_records=5000):
    path=Path(path_or_text) if isinstance(path_or_text,(str,Path)) else None
    if path is not None and '\n' not in str(path_or_text) and path.exists():
        text=path.read_text(encoding='utf8')
    else:
        text=str(path_or_text)
    rows=[]
    for n,line in enumerate(text.splitlines(),1):
        line=line.strip()
        if not line:continue
        try:row=json.loads(line)
        except json.JSONDecodeError as exc:raise ValueError(f'第 {n} 行不是合法 JSON: {exc}') from exc
        if not isinstance(row,dict) or 'seq' not in row or 'kind' not in row:
            raise ValueError(f'第 {n} 行缺少 seq/kind')
        rows.append(row)
        if len(rows)>max_records:raise ValueError('回放记录超过上限')
    previous=0
    for row in rows:
        if not isinstance(row['seq'],int) or row['seq']<=previous:
            raise ValueError('回放序号不是递增整数')
        previous=row['seq']
    return rows


def summarize(rows):
    states=[r for r in rows if r.get('kind')=='state']
    inputs=[r for r in rows if r.get('kind')=='input']
    errors=[r for r in rows if r.get('kind')=='error']
    return {'records':len(rows),'states':len(states),'inputs':len(inputs),
            'errors':len(errors),
            'unknown_inputs':sum(1 for r in inputs if r.get('result')=='unknown'),
            'last_state':states[-1] if states else None}


def summarize_ui(rows):
    """Counts by observed mode. Delivery and subsequent feedback are distinct."""
    groups={}
    for row in rows:
        mode={True:'background',False:'foreground',None:'unknown'}[row['background']]
        group=groups.setdefault(mode,{'decisions':0,'delivered':0,'feedback':{}})
        phase=row['phase']
        if phase=='decision':group['decisions']+=1
        elif phase=='dispatch' and row['reason']=='sent':group['delivered']+=1
        elif phase=='feedback':
            reason=row['reason']
            counts=group['feedback']
            counts[reason]=counts.get(reason,0)+1
    return groups
