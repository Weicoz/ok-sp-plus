"""Live F2 navigation regression. Visit each detail page without starting a fight."""
from pathlib import Path
from types import SimpleNamespace
import json
import sys
import threading
import time
import traceback

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT)]
import cv2
import pythoncom
from actions import BasicAttack, down
from daily import Route, Ledger, dv, stable_detail, F2
from entry import owner
from key_bindings import apply_bindings, read_bindings
from screen import locate, read_only, is_game, w

OUT=ROOT/'runtime'/'training-navigation'


def log(msg):
    print(time.strftime('%H:%M:%S'),msg,flush=True)


def plan(group,name):
    # Only used for the card affordability check. There is no settlement path.
    return dv.Plan(group=group,name=name,budget=dv.training_unit(group),launch=False,
                   auto_combat=False,rewards=False,coffee=False,consumable=False,monthly_prompt=False)


class Visit(Route):
    latest=None
    phase='start'

    def frame(self,*args,**kwargs):
        self.latest=super().frame(*args,**kwargs)
        return self.latest

    def snapshot(self,tag):
        if self.latest is None:return
        im=self.latest.copy()
        im[677:,:330]=0
        file=OUT/f'{self.index:02}-{tag}.png'
        file.write_bytes(cv2.imencode('.png',im)[1].tobytes())

    def send(self,move,point=(),delay=.56,**options):
        if self.stop.is_set() or not self.valid():raise RuntimeError('窗口变化或测试已停止')
        if move=='click':
            x,y=point
            if self.phase!='select':raise RuntimeError('禁止在详情或结算中点击')
            if point in ((1087,658),(994,659)):
                if not options.get('nav_check'):raise RuntimeError('缺少地图核对')
                self.snapshot('map')
                self.row['map']='快速移动' if x==1087 else '前往'
            elif point==(754,427):
                if dv.pin_dialog(self.reader,self.latest)!=point:raise RuntimeError('非图钉传送提示')
            elif not (y<600 and dv.navigation(self.latest) in F2):
                raise RuntimeError('不在历练导航范围内')
        elif move=='F':
            if self.phase!='gate' or dv.open_prompt(self.latest,self.reader)!='open':
                raise RuntimeError('交互提示不符')
            self.snapshot('gate')
        elif move in ('near','walk','right','turn_left','turn_right'):
            if self.phase!='gate':raise RuntimeError('非入口移动')
            self.row['moves']+=1
        elif move=='menu':
            if self.phase!='exit':raise RuntimeError('禁止未知返回')
        elif move not in ('scroll_down','scroll_up','todo') or self.phase!='select':
            raise RuntimeError('超出导航测试范围')
        if move.startswith('scroll_'):
            self.row['scrolls']=self.row.get('scrolls',0)+1
            self.snapshot(f'scroll-{self.row["scrolls"]}')
        return super().send(move,point,delay,**options)

    def denied(self,*a,**kw):
        raise RuntimeError('导航测试禁止开战和领奖')
    enter=battle=payout=run=denied

    def reset_page(self):
        self.phase='exit'
        for _ in range(5):
            state=self.page('world','menu','detail','map',*F2,timeout=12)
            if state=='world' or state in F2:return state
            self.send('menu',delay=.85)
        raise RuntimeError('未返回大世界或历练列表')

    def visit(self,index,group,name):
        self.index=index
        self.plan=plan(group,name)
        self.book=Ledger(self.plan)
        self.switching=True
        self.at_detail=self.follow_pin=False
        self.row=dict(index=index,group=group,name=name,moves=0,passed=False)
        start=time.monotonic()
        log(f'#{index} {group} / {name}')
        try:
            self.reset_page()
            self.phase='select'
            if not self.select():raise RuntimeError('未进入导航')
            if not self.at_detail:
                self.phase='gate'
                if self.follow_pin and name!='狼王的狩猎':
                    self.page('world',timeout=40)
                    self.snapshot('pin')
                    if not dv.open_prompt(self.frame(),self.reader):
                        raise RuntimeError('仅传送至附近图钉，尚未解锁直达')
                self.open_gate()
            self.phase='detail'
            info=stable_detail(self,'无法核对入口详情',quota=group=='重案回顾')
            self.snapshot('detail')
            self.row.update(detail=info,background=w.GetForegroundWindow()!=self.h)
            if info[0]!=name or info[2]!=self.plan.unit or info[3] is None:
                raise RuntimeError('副本、单价或余额未通过')
            self.row['passed']=True
            log(f'通过 #{index} {info}')
        except RuntimeError as exc:
            if self.stop.is_set():raise
            self.snapshot('miss')
            self.row.update(reason=str(exc),phase=self.phase)
            log(f'未通过 #{index} {exc}')
        finally:
            self.row['seconds']=round(time.monotonic()-start,2)
            with (OUT/'results.jsonl').open('a',encoding='utf8') as fp:
                print(json.dumps(self.row,ensure_ascii=False),file=fp)
        if not self.stop.is_set():self.reset_page()


def main(pid,indices):
    h=locate()
    if not h or owner(h)[1]!=pid or not is_game(h) or read_only(h) or down(0x77):
        raise RuntimeError('游戏身份、权限或停止键检查未通过')
    apply_bindings(read_bindings(ROOT/'key_bindings.json'))
    stop=threading.Event()
    def cancel():
        while not stop.wait(.04):
            if down(0x77) or (OUT/'stop').exists():
                stop.set()
                break
    threading.Thread(target=cancel,daemon=True).start()
    job=SimpleNamespace(book=Ledger(plan(dv.DEFAULT_GROUP,dv.DEFAULT_NAME)),stop=stop,
                        attack=BasicAttack(),progress=SimpleNamespace(emit=log),
                        warn_gate=lambda name,pin:log(f"未找到入口 {name} 图钉={pin}"))
    r=Visit(job,h)
    try:
        for i,(group,name) in enumerate(((g,n) for g,names in dv.GROUPS.items() for n in names),1):
            if indices and i not in indices:continue
            if stop.is_set():break
            r.visit(i,group,name)
    finally:
        stop.set()
        r.attack.release()
        r.cam.close()


if __name__=='__main__':
    OUT.mkdir(parents=True,exist_ok=True)
    sys.stdout=sys.stderr=(OUT/'trial.log').open('a',encoding='utf8',buffering=1)
    pythoncom.CoInitialize()
    try:
        cv2.setNumThreads(1)
        log('开始实机导航测试，禁止开战和领奖，F8 停止')
        main(int(sys.argv[1]),set(map(int,sys.argv[2:])))
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
    finally:
        log('导航测试已退出')
        pythoncom.CoUninitialize()
