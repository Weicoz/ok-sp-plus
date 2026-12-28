"""Navigate to the hotel by default. --glory runs a single trial without checkout."""
import os
from project_paths import ROOT

if __name__ == '__main__':
    # Direct execution starts in src/, while spcoffee lives next to app.py.
    import sys
    sys.path.insert(1, str(ROOT))

from daily import Daily, F2, PASS, Route, Ledger, wait_observation
import daily_vision as dv
from screen import locate, read_only
from affairs import interaction_key
from vision import interaction_badge,interaction_label
from ui_guard import UiOperation


def hotel_tab(img, reader):
    if dv.navigation(img) not in F2:
        return None
    hits = [(x, y) for text, x, y in reader.words(img, 565, 135, 740, 185, .80, 2)
            if text == '希尔伯特旅馆' and 605 <= x <= 704 and abs(y-160) <= 9]
    if len(hits) == 1:
        return hits[0]


def hotel_tile(img, reader):
    if dv.navigation(img) not in F2:
        return None
    title = reader.words(img, 50, 34, 184, 70, .80, 2)
    if not any(t == '希尔伯特旅馆' for t, _, _ in title):
        return None
    # The points exchange is just below the card. Require its own title.
    hits = [(x, y) for t, x, y in reader.words(img, 207, 419, 536, 497, .80, 2)
            if t == '希尔伯特旅馆' and 320 < x < 450 and 435 < y < 480]
    if len(hits) == 1:
        return hits[0]


def interaction(img, reader):
    if dv.navigation(img) != 'world':
        return None
    words = reader.words(img, 603, 356, 820, 398, .80, 2)
    key = interaction_badge(img,None if interaction_label()=='F' else reader,words)
    name = any(t == '希尔伯特旅馆' and 690 < x < 788 and abs(y-375) < 9 for t, x, y in words)
    if not key and (interaction_label()!='F' or not interaction_key(dv.gray(img))):
        return None
    if not name:
        name=any(t=='希尔伯特旅馆' and abs(x-748)<16 and abs(y-375)<9
                 for t,x,y in reader.words(img,681,351,825,404,.80,2.5))
    if name:return True


def at_desk(img, reader):
    if dv.navigation(img) in ('world', *F2):
        return None
    if any(t == '希尔伯特旅馆' for t, _, _ in reader.words(img, 25, 18, 245, 75, .80, 1.5)):
        return True


class _Travel:
    """Associate only the existing stable observations with the preceding send."""
    def __init__(self,route):
        self.route=route
        self.op=None

    def __enter__(self):
        return self

    def __exit__(self,typ,exc,tb):
        self.finish('interrupted' if typ else 'unconfirmed')

    def finish(self,result):
        if self.op:
            self.op.finish(result)
            self.op=None

    def send(self,step,reason,method,*args,**kwargs):
        retry=self.op.op_id if self.op and self.op.step==step else None
        self.finish('same_page' if retry else 'page_changed')
        self.op=UiOperation('hotel',step,'button_retry' if retry else reason,
                            getattr(self.route,'last_background',None),retry_of=retry)
        with self.op.gesture():
            method(*args,**kwargs)
        # A legacy route without a dispatch hook cannot prove delivery.
        if not self.op.dispatched:self.op.dispatch('unknown')

    def wait(self,*args,**kwargs):
        if not self.op:return wait_observation(self.route,*args,**kwargs)
        with self.op.gesture():
            return wait_observation(self.route,*args,**kwargs)


def travel(route):
    state = route.page('world', 'menu', *PASS, *F2)
    if state in PASS:
        route.note('关闭行令，返回大世界')
        route.home()
        state = 'world'
    with _Travel(route) as trace:
        if state != 'world' or not interaction(route.frame(), route.reader):
            _open_tile(route,state,trace)
        trace.wait(lambda a: interaction(a, route.reader),
                   f'请靠近显示 {interaction_label()} 希尔伯特旅馆的入口',30,key='hotel_door')
        trace.finish('prompt_verified')
        route.note(f'已核对 {interaction_label()} 希尔伯特旅馆，进入大厅')
        trace.send('enter_desk','prompt_verified',route.send,'F',delay=1.4)
        trace.wait(lambda a: at_desk(a, route.reader),
                   '未确认旅馆大厅，未重复交互',12,key='hotel_desk')
        trace.finish('desk_verified')
    route.note('已进入希尔伯特旅馆大厅')


def open_tile(route, state):
    with _Travel(route) as trace:
        _open_tile(route,state,trace)


def _open_tile(route,state,trace):
    if state == 'menu':
        point = wait_observation(route,lambda a: dv.menu_point(a, 'f2', route.reader), '未确认待办事项入口',7)
        trace.send('todo','menu_verified',route.click,*point)
    elif state == 'world':
        route.note('打开待办事项')
        trace.send('todo','world_confirmed',route.send,'todo')
    def check(a):
        if hotel_tile(a, route.reader):
            return ()
        return hotel_tab(a, route.reader)
    point = trace.wait(check,'未确认顶部希尔伯特旅馆标签',7)
    trace.finish('tab_visible' if point else 'tile_visible')
    for attempt in range(3):
        if not point:break
        route.note('已核对旅馆标签，切换到旅馆' if not attempt else '仍在原标签，重新核对后补点旅馆')
        trace.send('hotel_tab','tab_visible',route.send,'click',point,1.2,hotel_button=check)
        if attempt==2:break
        fresh=trace.wait(check,'未确认旅馆标签或入口卡片',7)
        if fresh!=point:break
    tile = trace.wait(lambda a: hotel_tile(a, route.reader), '未确认旅馆入口卡片',7)
    trace.finish('tile_visible')
    route.note('打开旅馆入口卡片')
    for attempt in range(3):
        trace.send('hotel_tile','tile_visible',route.send,'click',tile,1.4,hotel_button=lambda a:hotel_tile(a,route.reader))
        if dv.navigation(route.frame()) not in F2:break
        if attempt==2:break
        fresh=trace.wait(lambda a:hotel_tile(a,route.reader),'旅馆卡片已变化，停止补点',7)
        if fresh!=tile:break
        route.note('旅馆入口卡片仍在，复核后补点')
    if dv.navigation(route.frame()) in F2:
        # Never tap the travel card again after its bounded retries. A slow
        # transfer can still finish while the same route is waiting.
        trace.wait(lambda a: True if dv.navigation(a)=='world' else None,
                   '待办事项仍在，已停止点击入口，仅等候传送',7,key='hotel_transfer')
        trace.finish('world_confirmed')
    route.note('已离开待办事项，等待传送到旅馆入口')


def open_hotel(note):
    h = locate()
    if not h or read_only(h):
        raise RuntimeError('请以管理员身份运行助手并保持游戏窗口可见')
    job = Daily()
    job.plan = dv.Plan(background=True, rewards=False, coffee=False, consumable=False)
    job.book=Ledger(job.plan)
    job.progress.connect(note)
    route = Route(job, h)
    try:
        travel(route)
    finally:
        route.cam.close()


def inspect_drops(note):
    h=locate()
    if not h or read_only(h):raise RuntimeError('请确认游戏和权限')
    job=Daily()
    job.plan=dv.Plan(background=True,rewards=False,coffee=False,consumable=False)
    job.book=Ledger(job.plan)
    r=Route(job,h)
    try:
        r.wait(.6)
        for i in range(2):
            a=r.frame()
            if not (at_desk(a,r.reader) and
                any(t=='住宿激励' for t,_,_ in r.reader.words(a,943,265,1093,304,.8,2)) and
                any(t=='登记入住' for t,_,_ in r.reader.words(a,974,629,1210,697,.8,2))):
                note('未核对层级页，未操作');return
            if i==0:r.wait(.2)
        r.send('click',(1182,333))
        note('只打开住宿激励列表，未登记入住')
    finally:r.cam.close()


def inspect_chest(note):
    """Read the last-room chest menu once. Never click, check out or buy."""
    import cv2
    from hotel import finish_objective,room
    from hotel_chest import marker,chest_prompt,optional_reward
    h=locate()
    if not h or read_only(h):raise RuntimeError('请确认游戏和权限')
    job=Daily()
    job.plan=dv.Plan(background=True,rewards=False,coffee=False,consumable=False)
    job.book=Ledger(job.plan)
    route=Route(job,h)
    try:
        route.wait(.65)
        walks=hits=0
        last=None
        for i in range(85):
            if not route.valid():break
            img=route.frame()
            if room(cv2.cvtColor(img,cv2.COLOR_BGR2GRAY))!='lobby' or not finish_objective(route.reader,img) or not optional_reward(route.reader,img):
                note('未确认通关后住宿激励任务，停止');return
            prompt=chest_prompt(route.reader,img)
            hits=hits+1 if prompt else 0
            if hits>=2 and walks:
                note('两次确认住宿激励，仅按一次交互键查看')
                route.send('F')
                return
            if prompt:route.wait(.25);continue
            words=route.reader.words(img,594,344,873,408,.72,2)
            if any('结算' in t or '退房' in t or t==interaction_label() for t,x,y in words):
                note('出现交互提示，停止 '+str(words));return
            p=marker(route.reader,img)
            note('定位住宿激励 '+str(p))
            if not p:
                if walks:break
                last=None
                route.send('turn_right',(1020,190),.28)
                continue
            if not last or abs(last[0]-p[0])>80:
                last=p;route.wait(.15);continue
            last=p
            x,y=p
            if abs(x-585)>56:
                route.send('turn_left' if x<585 else 'turn_right',(640+x-585,y),.28)
            elif walks<35:
                walks+=1
                route.send('near',delay=.27)
            else:break
        note('停止寻找，未领取')
    finally:
        route.cam.close()


def play_glory(note, *, preview_enabled=False):
    """Run one session with background input enabled in the current game mode. No checkout inputs."""
    import time
    from PySide6.QtCore import QCoreApplication
    from actions import DEFAULTS, down
    from worker import Worker
    from screen import w
    app = QCoreApplication.instance() or QCoreApplication([])
    h = locate()
    if not h or w.IsIconic(h):
        raise RuntimeError('请先还原游戏窗口')
    if read_only(h):
        from entry import PERMISSION
        raise RuntimeError(PERMISSION)
    worker = Worker()
    activity = time.monotonic()
    def update(message):
        nonlocal activity
        activity = time.monotonic()
        note(message)
    worker.event.connect(update)
    worker.halted.connect(note)
    worker.objective.connect(update)
    # Keep a short rolling set of the worker's UID-redacted previews for local replay.
    import cv2
    previews = ROOT / 'runtime' / 'hotel-preview'
    previews.mkdir(parents=True,exist_ok=True)
    index = 0
    def preview(frame):
        nonlocal index
        cv2.imwrite(str(previews / f'{index%32:02}.jpg'),frame)
        index += 1
    if preview_enabled or os.environ.get('OK_SP_HOTEL_PREVIEWS')=='1':
        worker.preview.connect(preview)
    stop = ROOT / 'runtime' / f'stop-hotel-{os.getpid()}'
    note(f'单局测试 PID {os.getpid()}，F8 停止')
    cfg = dict(DEFAULTS, mouse_guard=True, hotel=True, hotel_start=True, hotel_route=True, hotel_level='辉煌岁月层级',
               hotel_claim=False, hotel_budget=0, hotel_double=False, hotel_drops='', hotel_team=4,
               talk=False, skip=False, background=True, auto_combat=True, assume_combat=True)
    note('单局验证 · 沿用已有阵容，住宿激励关闭，体力预算 0')
    worker.configure(cfg, True)
    # A twelve-room IV trial can legitimately take longer than 20 minutes.
    # Keep the independent no-progress watchdog and F8 stop active.
    deadline = time.monotonic() + 45*60
    worker.thread.start()
    try:
        while worker.live and worker.thread.is_alive() and time.monotonic() < deadline:
            app.processEvents()
            worker.attack.watch()
            if stop.exists() or down(0x77) or not w.IsWindow(h) or locate() != h:
                break
            if time.monotonic()-activity>65:
                note('页面长时间未变化，保留房间进度')
                break
            time.sleep(.045)
    finally:
        worker.live=False
        worker.exit.set()
        worker.attack.end_battle()
        worker.thread.join(5)
        app.processEvents()
        note('旅馆已停止，未自动结算')


if __name__ == '__main__':
    import time
    folder = ROOT / 'runtime'
    folder.mkdir(exist_ok=True)
    with (folder / 'hotel-entry.log').open('a', encoding='utf8', buffering=1) as log:
        def report(message):
            print(time.strftime('%H:%M:%S'), message, file=log)
        report('开始旅馆导航，F8 取消')
        try:
            if sys.argv[1:] in (['--glory'], ['--glory','--preview']):
                play_glory(report,preview_enabled='--preview' in sys.argv)
            elif sys.argv[1:] == ['--inspect-chest']:
                inspect_chest(report)
            elif sys.argv[1:] == ['--inspect-drops']:
                inspect_drops(report)
            elif not sys.argv[1:]:
                open_hotel(report)
            else:
                raise ValueError('仅支持无参数导航或 --glory 单局挑战')
        except Exception as exc:
            report(str(exc))
            raise SystemExit(1)
