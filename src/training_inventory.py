"""Bounded, selection-only inventory scan on verified 1280×720 game pages."""
import re
import threading
from types import SimpleNamespace

import numpy as np

import daily_vision as dv
from daily_roam import marked
from silver_match import ITEMS, clean, read_inventory

MATERIALS='养成材料'


def tab(img,reader):
    if not dv.has(dv.gray(img),'home'):return
    words=reader.words(img,0,0,185,80,.80,2)
    if sum(t=='背包' and abs(x-86)<12 and abs(y-33)<6 for t,x,y in words)!=1:return
    labels=[t for t,x,y in words if 75<=x<=135 and abs(y-52)<6]
    if len(labels)==1 and labels[0] in ('动机',MATERIALS,'消耗品','贵重物'):return labels[0]


def slots(img,reader):
    """Anchor complete rows to stack digits, including after a partial scroll."""
    if tab(img,reader)!=MATERIALS:return
    rows=[]
    for text,u,v in reader.words(img,22,86,891,632,.77,1.2):
        if not re.fullmatch(r'[1-9][0-9]{0,4}',clean(text)) or not 173<=v<630:continue
        if min(abs(x-u) for x in range(76,890,96))>8:continue
        y=v-42
        nominal=135+110*round((y-135)/110)
        if abs(nominal-y)<=3:y=nominal
        if not any(abs(y-r)<6 for r in rows):rows.append(y)
    points=[]
    for y in sorted(rows):
        for x in range(76,890,96):
            strip=img[y+36:y+49,x-30:x+30].min(axis=2)
            if np.median(strip)<95 and (strip>145).sum()>=5:
                points.append((x,y))
    return tuple(points)


def selected(img,reader,point):
    if tab(img,reader)!=MATERIALS or not marked(img,*point):return
    value=read_inventory(reader,img)
    if not value:return ()
    x,y=point
    counts=[clean(t) for t,u,v in reader.words(img,x-39,y+34,x+39,y+53,.83,3)
            if abs(u-x)<10 and abs(v-y-42)<6]
    return value if counts==[str(value[1])] else ()


def scan_inventory(route,items):
    """Never use, sell or synthesize items. Unseen items stay unknown."""
    wanted=set(items)&ITEMS.keys()
    reader=route.reader
    found={}
    pages=set()
    for _ in range(8):
        points=route.stable(lambda a:slots(a,reader),'请打开背包的养成材料页',timeout=4)
        if not points:break
        # A repeated grid of quantities is a stop signal, not proof of empty
        # stock. Include the icons so equally sized pages remain distinguishable.
        img=route.frame()
        if tab(img,reader)!=MATERIALS:raise RuntimeError('背包页面已变化，停止扫描')
        key=tuple((x,round(y/6),(img[y-8:y+9:8,x-8:x+9:8]//32).tobytes()) for x,y in points)
        if key in pages:break
        pages.add(key)
        for x,y in points:
            if wanted<=found.keys():break
            if not marked(img,x,y):
                # Full-grid OCR can miss single digits when a neighbour lights up.
                icon=img[y-21:y+21,x-21:x+21].copy()
                def verify(a,point=(x,y),reference=icon):
                    u,v=point
                    if tab(a,reader)!=MATERIALS or marked(a,u,v):return
                    current=a[v-21:v+21,u-21:u+21]
                    if np.abs(current.astype(np.int16)-reference).mean()>8:return
                    counts=[clean(t) for t,cx,cy in reader.words(a,u-39,v+34,u+39,v+53,.77,3)
                            if abs(cx-u)<10 and abs(cy-v-42)<6]
                    if len(counts)==1 and re.fullmatch(r'[1-9][0-9]{0,4}',counts[0]):return point
                route.send('click',(x,y),delay=.32,hotel_button=verify)
            value=route.stable(lambda a:selected(a,reader,(x,y)),'未能核对选中的材料，停止扫描',timeout=3)
            if value and value[0] in wanted:
                item,count=value
                if item in found and found[item]!=count:raise RuntimeError('同一材料库存不一致，停止扫描')
                found[item]=count
                route.note(f'背包 · {ITEMS[item]} × {count}')
            img=route.frame()
            if tab(img,reader)!=MATERIALS:raise RuntimeError('背包页面已变化，停止扫描')
        if wanted<=found.keys() or max(y for x,y in points)<530:break
        route.send('scroll_down',(442,358),delay=.4)
    return found


def world_scan(route,items,uid):
    from account_switch import read_uid
    def check_world(img):
        if dv.navigation(img)=='world' and (not uid or read_uid(img,route.reader,digits=len(uid))==uid):return True
    route.stable(check_world,'未确认当前账号或大世界，未读取库存')
    route.menu('bag')
    current=route.stable(lambda a:tab(a,route.reader),'未确认背包，停止自动扫描')
    if current!=MATERIALS:
        route.send('click',(458,42),hotel_button=lambda a:(458,42) if tab(a,route.reader)==current else None)
    stock=scan_inventory(route,items)
    route.stable(lambda a:True if tab(a,route.reader)==MATERIALS else None,'未确认材料页返回按钮')
    route.send('click',(1182,41),hotel_button=lambda a:(1182,41) if tab(a,route.reader)==MATERIALS else None)
    route.stable(check_world,'扫描后未确认原账号和大世界',timeout=15)
    return stock


def probe(worker,h,items,version):
    from actions import BasicAttack
    from daily import Ledger, Route
    from screen import locate, read_only
    class Cancel(threading.Event):
        def is_set(self):
            return (super().is_set() or worker.exit.is_set() or worker.version!=version
                    or worker.live or worker.preparing or not worker.inventory_scanning)
        def wait(self,timeout=None):
            return self.is_set() or super().wait(timeout) or self.is_set()
    stop=Cancel()
    if stop.is_set() or not h or locate()!=h or read_only(h):return {}
    plan=dv.Plan(background=worker.cfg['background'],cursor_sync=worker.cfg['cursor_sync'],
                 mouse_guard=worker.cfg.get('mouse_guard',True),
                 rewards=False,coffee=False,consumable=False)
    job=SimpleNamespace(book=Ledger(plan),stop=stop,attack=BasicAttack(),progress=worker.event)
    route=Route(job,h)
    try:return scan_inventory(route,items)
    finally:route.cam.close()
