from screen import Capture, CaptureUnavailable, locate, w, is_game, cv2, read_only, StaleFrame, redact_preview_uid
from vision import Vision,Seen,story_cursor
from entry import STAGE_NAMES, recognize as recognize_entry
from viewport import Viewport, task_frame
from combat import Guard,SimpleModeWatch,active,combat_frame_limit,defense_strip
from daily_vision import navigation, weekly_complete
from hotel import Hotel, Checkout, room, MENU as HOTEL_MENU, ENTRY, PREFIX as HOTEL_PREFIX
from hotel_route import NAV_RECHECK_MAX,same_card_view,grapple_prompt
from hotel_resume import PAUSE_LABEL
from hotel_chest import Chest
from quest import Quest, LABELS, MOVES
from actions import down,Gate, InputAttempt, perform, background_input, DEFAULTS, BasicAttack, background_combat
from simple_combat import Setup, verified_this_run, remember_verified
from replay import Journal
import threading
import time
import logging
import detail_log
import resilience
import pythoncom
from PySide6.QtCore import QObject, Signal

CLOCK=time.monotonic

class FrameLog:
    """Limit each event type independently, even when labels change every frame."""
    def __init__(self):
        self.next_at={}

    def record(self,kind,mode,label,stamp,*fields):
        if not detail_log.enabled():return
        now=CLOCK()
        if now<self.next_at.get(kind,0):return
        self.next_at[kind]=now+.25
        detail_log.log(' · '.join((kind,mode,label,*map(str,fields),f'帧龄 {round((now-stamp)*1000)}ms')))


def story_pointer(h,bg,img):
    # WGC can omit a hardware cursor. Count it only over the actual foreground
    # game client. In background mode the desktop cursor belongs to another app.
    if not bg and w.GetForegroundWindow()==h:
        try:
            flags,handle,pos=w.GetCursorInfo()
            if flags==1 and handle and w.WindowFromPoint(pos)==h:
                x,y=w.ScreenToClient(h,pos)
                _,_,width,height=w.GetClientRect(h)
                if 0<=x<width and 0<=y<height:return True
        except (OSError,w.error):
            pass
    return story_cursor(img)


def story_recheck(cam,h,bg,layout,previous,seen):
    """OCR can take several frames. Recheck before any cursor motion or key."""
    try:
        raw=cam.grab(h)
        if Viewport.detect(raw)!=layout:return False
    except (StaleFrame,CaptureUnavailable,ValueError):
        return False
    if (w.GetForegroundWindow()!=h)!=bg:return False
    current=task_frame(layout.frame(raw))
    if not story_pointer(h,bg,current):return False
    if seen.point:
        x,y=(n//2 for n in seen.point)
        roi=(slice(max(0,y-9),y+10),slice(max(0,x-17),x+18))
        if not current[roi].size or max(cv2.mean(cv2.absdiff(current[roi],previous[roi])))>35:return False
    return True


HOTEL_ACTION_TTL=.4
SETUP_WAIT=35.
SETUP_WAIT_MESSAGE='未能识别简化模式设置页，已暂停 · 请停在大世界、菜单或战斗设置页后重试'


def same_grapple_view(current,target,point,reader):
    if reader is None or not target or not point:return False
    hook=grapple_prompt(current,cv2.cvtColor(current,cv2.COLOR_BGR2GRAY),target,reader)
    return bool(hook and all(abs(a*2-b)<=24 for a,b in zip(hook,point)))


def same_door_view(previous,current,reader=None):
    """Allow a slow door search only if the objective and scene stayed still."""
    if previous.shape!=current.shape:return False
    # Idle animations can cover the middle of the view. Check the objective
    # and floor, both sides of the room, then the overall camera movement.
    g=cv2.cvtColor(current,cv2.COLOR_BGR2GRAY)
    if room(g)!='doors':
        from hotel import door_objective,timed_battle
        if not reader or timed_battle(g) or not door_objective(reader,current,g):return False
    delta=cv2.absdiff(cv2.cvtColor(previous,cv2.COLOR_BGR2GRAY),g)
    return (delta[88:222,20:220].mean()<3 and delta[196:214,48:210].mean()<3
            and delta[40:465,825:1210].mean()<4 and delta[16:470,24:1256].mean()<5
            and delta[225:440,30:275].mean()<5)


class HotelNavigation:
    """Only a recent navigation observation may be revalidated, never a payment."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.skips=0
        self.reported=-100.

    @staticmethod
    def recheck(grab,verify,limit):
        img=grab()
        at=CLOCK()
        if img is None or not verify(img):return None,'target_changed'
        elapsed=CLOCK()-at
        if elapsed>=limit:return None,'stale_frame'
        if elapsed>=HOTEL_ACTION_TTL:
            # OCR itself can be slow. Require another visually unchanged
            # frame, including small local changes such as a replaced button.
            latest=grab()
            at=CLOCK()
            if latest is None or img.shape!=latest.shape:return None,'target_changed'
            delta=cv2.absdiff(img,latest)
            if cv2.resize(delta,(64,36),interpolation=cv2.INTER_AREA).max()>12:
                return None,'target_changed'
        return at,''

    def skipped(self,worker,seen,age,limit,bg,reason):
        door=seen.action in MOVES or seen.action=='F'
        self.skips+=1
        ms=round(age*1000)
        worker.journal.add('hotel_move_skipped' if door else 'hotel_entry_skipped',
                           label=seen.label,move=seen.action,reason=reason,age_ms=ms,
                           limit_ms=round(limit*1000),background=bool(bg),consecutive=self.skips)
        now=CLOCK()
        if self.skips not in (1,3) and now-self.reported<10:return
        self.reported=now
        action='未发送移动' if door else '未点击'
        target='选门' if door else seen.label.removeprefix(HOTEL_PREFIX)
        why='画面超时' if reason=='stale_frame' else '新画面未通过复核'
        count=f'连续 {self.skips} 次' if self.skips>1 else ''
        note=f'旅馆 · {target}识别耗时 {ms} 毫秒，{why}，{count}{action}，正在重试'
        worker.status.emit(note)
        worker.event.emit(note)


class Worker(QObject):
    status=Signal(str)
    mode_warning=Signal(str)
    event=Signal(str)
    preview=Signal(object)
    objective=Signal(str)
    ocr_text=Signal(str)
    halted=Signal(str)
    portrait=Signal(object)
    inventory=Signal(object)
    weekly_quota=Signal(object)
    template_frame=Signal(object)

    def __init__(self):
        super().__init__()
        self.cfg=self.edition_config(DEFAULTS)
        self.live=False
        self.preparing=False
        self.checked=None
        self.combat_paused=False
        self.attack=BasicAttack()
        self.journal=Journal()
        self.version=0
        self.exit=threading.Event()
        self.probe=False
        self.inventory_scanning=False
        self.inventory_items=()
        self.inventory_version=0
        self.ledger=None
        self.hotel_chest=Chest()
        self.hotel_checkout=Checkout()
        self.room_timer=None
        self.retry_budget=resilience.RetryBudget()
        self.thread=threading.Thread(target=self.run,name='SilverPalace',daemon=True)

    def edition_config(self,cfg):
        return dict(cfg)

    def halt_hotel_bill(self,error,version):
        if version!=self.version:return
        self.attack.end_battle()
        self.live=self.preparing=False
        self.halted.emit('希尔伯特旅馆 · 已暂停 · '+str(error))

    def configure(self,cfg,live,prepare=False):
        # Keep a verified window across F8 pauses inside a run. A fresh
        # game window, disabling combat or a new setup request invalidates it.
        paused_hotel=self.cfg.get('hotel')
        if cfg.get('hotel'):
            cfg=dict(cfg,assume_combat=False)
            cfg.pop('team_rotation',None)
        prepare=prepare and not cfg.get('assume_combat',False)
        if not cfg.get('auto_combat') or prepare or (self.live and not live and not paused_hotel):
            self.checked=None
        self.live=False
        self.preparing=False
        self.version+=1
        self.attack.release()
        # A capture retry during checkout must not treat the difficulty
        # screen as a fresh registration. Reset only for a new hotel task.
        if cfg.get('hotel') and not paused_hotel:
            self.hotel_checkout=Checkout()
        self.cfg=self.edition_config(cfg)
        self.live=live
        self.preparing=prepare and not live and cfg.get('auto_combat',False)
        self.journal.add('configure',live=bool(live),preparing=bool(self.preparing),
                         background=bool(cfg.get('background')),
                         auto_combat=bool(cfg.get('auto_combat')),assume_combat=bool(cfg.get('assume_combat')))
        if not (live or self.preparing) or not cfg.get('auto_combat'):
            self.combat_paused=False

    def combat_focus(self,bg):
        if bg:self.attack.release()
        if not self.cfg.get('auto_combat') or not (self.live or self.preparing):return
        if self.combat_paused==bg:return
        self.combat_paused=bg
        self.event.emit('游戏已切至后台 · 自动战斗已暂停' if bg else
                        '自动战斗恢复 · 重新确认战斗画面')

    def cancel_setup(self):
        self.preparing=False
        self.combat_paused=False
        self.version+=1
        self.journal.add('cancel_setup')

    def check_combat(self,setup,cam,h,bg,layout,small,version):
        def valid():
            return (version==self.version and (self.live or self.preparing) and
                    not self.exit.is_set() and (w.GetForegroundWindow()!=h)==bg and
                    (not bg or background_combat(self.cfg)) and not read_only(h))
        if not valid():
            setup.suspend()
            return True
        if not setup.verified:
            step=setup.propose(small)
            if step is None:
                # Story/dialogue/high-priority pages take over an unfinished
                # check. Do not let the old setup deadline interrupt them.
                setup.preempt()
                return False
            step=setup.observe(small,CLOCK(),step)
        else:
            step=setup.observe(small,CLOCK())
        if step is None:
            self.status.emit('核对简化模式 · 请停在大世界、菜单或战斗设置页')
            self.exit.wait(.10)
            # Tell the loop whether this is a setup page at all. Unknown pages
            # may be story/dialogue and must keep their controls working.
            return True if not setup.verified else setup.propose(small) is not None
        if not valid():return True
        if setup.ready:
            self.checked=h
            self.preparing=False
            remember_verified()
            message='已开启游戏辅助化解，简化进攻已开启 · '+('战斗时长按普攻' if self.live else '按 F8 启动助手')
            self.status.emit(message)
            self.event.emit(message)
            return True
        def refresh():
            if not valid():return False
            img=cam.grab(h)
            if Viewport.detect(img)!=layout:return False
            fresh=task_frame(layout.frame(img))
            return setup.propose(fresh)==step
        options=dict(self.cfg,prepare_combat=True,allow_covered_input=self.cfg.get('background',False))
        dispatch=background_input if bg else perform
        if refresh() and dispatch(h,step.action,step.seen(),options,valid,layout):
            self.event.emit('自动战斗 · '+step.label)
            setup.record(step,CLOCK())
        return True

    def run(self):
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
        try:
            while not self.exit.is_set():
                try:
                    self.loop()
                    break
                except Exception as e:
                    logging.exception("Capture thread failed; retrying in 5s")
                    if not self.retry_budget.fail(e):
                        self.live=False
                        self.preparing=False
                        msg=resilience.retry_exhausted_message('助手',self.retry_budget.max_attempts,e)
                        logging.error('%s；同一位置连续 %d 次',msg,self.retry_budget.same_site)
                        self.event.emit(msg)
                        self.status.emit(msg)
                        self.halted.emit(msg)
                        break
                    msg=resilience.retry_message(e,'助手')
                    self.event.emit(msg)
                    self.status.emit(msg)
                    if self.exit.wait(resilience.RETRY_DELAY):break
                    self.version+=1
                    self.event.emit('已等待 5 秒，自动继续任务')
        finally:
            pythoncom.CoUninitialize()

    def loop(self):
        cam=Capture()
        guard=Guard()
        attack=self.attack
        director=None
        setup=Setup()
        hotel=Hotel(self.hotel_chest,self.hotel_checkout)
        quest=Quest()
        prev_task=None
        h=0
        last=-1
        gate=Gate()
        vision=None
        update=0
        last_bg=None
        previous_layout=None
        setup_wait=None
        last_state=None
        frame_log=FrameLog()
        try:
            while not self.exit.wait(.025):
                if not self.live and not self.preparing and not self.probe :
                    if director:director.reset()
                    attack.release()
                    cam.close()
                    self.exit.wait(.09)
                    continue
                version=self.version
                cfg=self.cfg
                room_timer=self.room_timer
                probe=self.probe
                if probe=='inventory_scan':stock={}
                quota=None
                ledger=self.ledger if cfg.get('hotel') and self.live and not probe else None
                self.probe=False
                if version!=last:
                    if director:director.reset()
                    director=None
                    if (cfg.get('team_rotation') and cfg.get('auto_combat') and cfg.get('assume_combat')
                            and not cfg.get('hotel')
                            and not cfg.get('managed_task')):
                        from rotation_driver import Director
                        director=Director(cfg['team_rotation'],self.journal,self.event.emit)
                    guard.upper_ray=guard.repeat_prompts=bool(director)
                    hotel_takeover=False
                    simple_watch=SimpleModeWatch()
                    attack.release()
                    setup=Setup()
                    setup_wait=None
                    last_state=None
                    last_door_report=None
                    door_nav=HotelNavigation()
                    entry_nav=HotelNavigation()
                    last_hold_report=-100.
                    last_resume_report=-100.
                    resume_defense=None
                    last=version
                    gate=Gate()
                    guard.reset()
                    quest=Quest()
                    hotel=Hotel(self.hotel_chest,self.hotel_checkout)
                    prev_task=None
                try:
                    # A minimized game may stop rendering. Keep the verified window
                    # for restoration but release input and discard all pending cues.
                    if director and probe:director.interrupt(CLOCK())
                    if h and w.IsWindow(h) and w.IsIconic(h):
                        if director:director.reset()
                        self.combat_focus(True)
                        last_bg=True
                        guard.reset()
                        gate=Gate()
                        setup.suspend()
                        quest.interrupt()
                        hotel.interrupt()
                        cam.close()
                        setup_wait=None
                        self.status.emit('游戏已最小化 · 自动战斗已暂停')
                        self.exit.wait(.15)
                        continue
                    if not h or not is_game(h):
                        if director:director.reset()
                        attack.release()
                        setup=Setup()
                        self.checked=None
                        hotel_takeover=False
                        simple_watch=SimpleModeWatch()
                        setup_wait=None
                        h=locate()
                        quest=Quest()
                        hotel=Hotel(self.hotel_chest,self.hotel_checkout)
                        guard.reset()
                        gate=Gate()
                        if not h:
                            self.combat_focus(True)
                            cam.close()
                            self.status.emit('未找到游戏，请启动或还原白银之城，详情见「诊断」')
                            self.exit.wait(.45)
                            continue
                    observing=read_only(h)
                    bg=w.GetForegroundWindow()!=h
                    bg_allowed=cfg['background'] and not observing and not probe
                    bg_combat=bg_allowed and background_combat(cfg)
                    self.combat_focus(bg and not bg_combat)
                    if bg!=last_bg:
                        if director:director.interrupt(CLOCK())
                        resume_defense=None
                        if last_bg is not None and cfg.get('auto_combat') and not probe:
                            self.journal.add('combat_focus',background=bool(bg),enabled=bool(bg_combat),
                                             held=bool(attack.held or attack.posted),observing=bool(observing))
                        attack.release()
                        setup.suspend()
                        gate=Gate()
                        quest.interrupt()
                        hotel.interrupt()
                        guard.switch_focus()
                        last_bg=bg
                        setup_wait=None
                    if not probe and bg and not cfg["background"]:
                        self.status.emit("后台运行已关闭 · 切回游戏后继续")
                        gate=Gate()
                        cam.close()
                        setup_wait=None
                        self.exit.wait(.16)
                        continue
                    if probe=='inventory_scan':
                        from training_inventory import probe as scan_bag
                        cam.close()
                        try:stock=scan_bag(self,h,self.inventory_items,self.inventory_version)
                        except RuntimeError as exc:self.event.emit('背包扫描已停止 · '+str(exc))
                        continue
                    if vision is None:
                        self.status.emit("正在载入中文识别模型…")
                        vision=Vision()
                    capture_start=CLOCK()
                    try:
                        raw=cam.grab(h)
                    except StaleFrame:
                        if director:director.interrupt(CLOCK())
                        attack.release()
                        guard.reset()
                        quest.interrupt()
                        hotel.interrupt()
                        gate.hits=0
                        setup_wait=None
                        self.status.emit("画面暂停，等待新帧")
                        self.exit.wait(.35)
                        continue
                    except RuntimeError:
                        if director:director.interrupt(CLOCK())
                        attack.release()
                        guard.reset()
                        quest.interrupt()
                        hotel.interrupt()
                        cam.close()
                        gate=Gate()
                        setup_wait=None
                        self.status.emit("等待新画面 · 若游戏已最小化，请还原窗口")
                        self.exit.wait(.6)
                        continue
                    stamp=CLOCK()
                    layout=Viewport.detect(raw)
                    if previous_layout is not None and previous_layout!=layout:
                        if director:director.interrupt(CLOCK())
                        attack.release()
                        guard.reset()
                        gate=Gate()
                        setup.suspend()
                        quest.interrupt()
                        hotel.interrupt()
                        setup_wait=None
                    previous_layout=layout
                    strip=defense_strip(raw,layout)
                    raw=layout.frame(raw)
                    small=task_frame(raw)
                    if probe=='weekly_quota':
                        from daily_vision import weekly_snapshot
                        first=weekly_snapshot(vision,small)
                        if first and not self.exit.wait(.14) and is_game(h) and not w.IsIconic(h):
                            try:second=cam.grab(h)
                            except RuntimeError:continue
                            if (Viewport.detect(second)==layout and
                                    weekly_snapshot(vision,task_frame(layout.frame(second)))==first):
                                quota=first
                        continue
                    if probe=='inventory':
                        from silver_match import read_inventory
                        self.inventory.emit(read_inventory(vision,small))
                        continue
                    if probe=='portrait':
                        if navigation(small)=='world' or active(small):self.portrait.emit(small.copy())
                        else:self.event.emit('请在大世界或战斗中采集角色头像')
                        continue
                    stage=recognize_entry(raw,False,vision) if probe else None
                    if probe=='template':
                        self.template_frame.emit(None if stage.kind in ('auth','saved_login','review') else small.copy())
                        continue
                    if probe=='ocr' and stage.kind in ('auth','saved_login'):
                        self.ocr_text.emit(STAGE_NAMES[stage.kind])
                    elif probe=='ocr':
                        # Explicit, one-shot OCR. Exclude the UID strip, never log the text.
                        rows=vision.words(small,0,0,1280,673,.78,1.25)
                        self.ocr_text.emit('  ·  '.join(s for s,_,_ in rows) or '当前画面未识别出文字')
                    auto=cfg.get('auto_combat',False)
                    if director:
                        guard.audio_hint=director.audio(getattr(self,'assists',None),h,stamp)
                    battle=guard.observe(small,stamp,cfg['dodge_ms'] if cfg['dodge'] else 0,
                                         prompts_only=auto and not director,allow_hotel=auto and (not director or cfg.get('hotel',False)),strip_override=strip)
                    if guard.details and not probe and not observing:
                        guard.trace(self.journal,stamp,CLOCK(),bg,round((stamp-capture_start)*1000))
                    if battle and battle[2] in ('guard','dodge') and getattr(self,'assists',None) and not probe:
                        if not self.assists.allow(small,battle[2],cfg['guard'],cfg['dodge'],
                                                  strip_override=strip,repeat=guard.details.get('decision')=='repeat'):
                            battle=(battle[0],battle[1],'')
                    task_seen=None
                    story_visible=False
                    story_active=False
                    hotel_on=cfg.get('hotel',False)
                    if bg and auto and not probe and not observing and not bg_combat:
                        attack.release()
                        guard.reset()
                        hotel.interrupt()
                        self.status.emit('自动战斗已暂停 · 等待切回游戏')
                        self.exit.wait(.14)
                        continue
                    if (auto and h and not probe and not cfg.get('assume_combat',False)
                            and self.checked!=h and verified_this_run()):
                        # Check once whenever the assistant process starts.
                        # Re-enabling auto combat, stopping/starting a task or
                        # resuming later in this same run reuses the verified
                        # setting instead of walking the game menu again.
                        self.checked=h
                        self.preparing=False
                        self.journal.add('setup_cached')
                        message='本次运行已核对简化模式，跳过重复检测 · '+('战斗时长按普攻' if self.live else '按 F8 启动助手')
                        self.status.emit(message)
                        self.event.emit(message)
                    need_setup=(auto and not probe and not cfg.get('assume_combat',False)
                                and not hotel_takeover and (self.preparing or self.checked!=h))
                    setup_deferred=False
                    if not need_setup:setup_wait=None
                    if need_setup and hotel_on and small is not None:
                        # A desk or a room has no access to the world settings menu.
                        # Do not mark this takeover as a successful settings check.
                        from hotel_entry import at_desk
                        if (battle or room(cv2.cvtColor(small,cv2.COLOR_BGR2GRAY))
                                or (not setup.history and at_desk(small,vision))):
                            hotel_takeover=True
                            need_setup=False
                            setup_wait=None
                            setup.suspend()
                            self.event.emit('旅馆 · 中途接手，战斗中仅提醒简化模式状态')
                    if need_setup:
                        attack.release()
                        if observing:
                            raise RuntimeError('请用管理员版助手核对简化模式')
                        if battle:
                            self.status.emit('等待退出战斗后核对简化模式')
                            self.exit.wait(.18)
                            continue
                        if self.check_combat(setup,cam,h,bg,layout,small,version):
                            setup_wait=None
                            continue
                        # No setup page is visible. Story/dialogue controls must
                        # not be blocked while the settings check is waiting for
                        # the world menu to return.
                        if setup_wait is None:setup_wait=stamp
                        if not (cfg.get('talk') or cfg.get('skip')):
                            if CLOCK()-setup_wait>=SETUP_WAIT:
                                raise RuntimeError(SETUP_WAIT_MESSAGE)
                            continue
                        setup_deferred=True
                    allowed=lambda: (not observing and (self.live or setup_deferred) and version==self.version
                                     and (ledger is None or ledger is self.ledger) and not self.exit.is_set())
                    if director and not probe:
                        if not battle:director.interrupt(stamp,lost=True)
                        elif hasattr(director.rotation,'hud_returned'):director.rotation.hud_returned(stamp)
                    basic=bool(auto and (not bg or bg_combat) and battle)
                    room_stage=room(cv2.cvtColor(small,cv2.COLOR_BGR2GRAY)) if auto and not battle else ''
                    if not battle and attack.locked:
                        state=navigation(small)
                        if hotel_on and room_stage in ('lobby','doors') and hotel.battle_obscured(stamp):
                            attack.release()
                        elif state=='world' or (room_stage and room_stage!='lobby') or weekly_complete(small):
                            attack.end_battle()
                        elif (auto and not director and not state and not probe and not observing and CLOCK()-stamp<.16
                              and attack.sustain(h,bg,allowed,layout,cfg)):
                            continue
                    if not basic or observing or probe:attack.release()
                    quest_on=cfg.get('quest',False) and not hotel_on
                    controller=quest
                    if probe and stage.kind in STAGE_NAMES:
                        seen=Seen(STAGE_NAMES[stage.kind],point=tuple(2*n for n in stage.point))
                    elif hotel_on:
                        controller=hotel
                        hotel.route.background=bg
                        picture=small if raw.shape[1]>=1280 else None
                        options=hotel.budget_config(cfg,ledger) if ledger is not None else cfg
                        seen=task_seen=hotel.observe(picture,battle,vision,options,stamp)
                        if room_timer is not None and allowed():
                            try:room_timer.sample(hotel,picture,battle,vision,stamp)
                            except Exception:
                                logging.exception('旅馆房间计时暂停')
                                if self.room_timer is room_timer:self.room_timer=None
                        if ledger is not None and allowed():
                            try:hotel.sync_ledger(ledger,seen)
                            except RuntimeError as exc:
                                self.halt_hotel_bill(exc,version)
                                continue
                        stop_hotel=hotel.reward_page or hotel.entry.halted or hotel.checkout.halted or hotel.recovery.halted
                        if (hotel.manual_finish or stop_hotel) and self.live and version==self.version and not probe:
                            attack.end_battle()
                            self.live=False
                            self.halted.emit(seen.label if stop_hotel or hotel.stage=='finish' else '希尔伯特旅馆已到退房页，任务结束，请手动结算')
                            continue
                        # Guard already proves a live battle; the hotel count and
                        # boss-health OCR only enrich its label. Do not make the
                        # held attack depend on that OCR: when a later fight's count
                        # or HP was not recognised, seen.action stayed empty and
                        # only guard/dodge prompts were handled. Keep holding while
                        # the battle is live, and stop only when the count is
                        # confirmed complete or the room proof has been lost.
                        basic=basic and not (hotel.attack_blocked or '已完成' in seen.label
                                             or '请先显示旅馆房间进度' in seen.label)
                        if not basic:
                            if director:director.interrupt(stamp,lost=True)
                            attack.release()
                    elif auto and room_stage in ('cards','gift','shop','doors','result'):
                        # Standalone combat does not opt in to room choices.
                        quest.interrupt()
                        gate=Gate()
                        seen=Seen('旅馆 · '+HOTEL_MENU[room_stage]+' · 请手动操作或运行「希尔伯特旅馆」')
                    elif auto and battle:
                        title,point,react=battle
                        quest.interrupt()
                        normal=(('自动循环（测试） · '+director.name if director.verified is not None
                                 else '自动循环（测试） · 等待匹配队伍') if director else '简化模式 · 长按普攻')
                        seen=Seen(normal if title=='战斗中' else title,
                                  react if react and cfg.get(react) else '',point)
                    elif battle:
                        title,point,react=battle
                        seen=Seen(title,react if react and cfg[react] else '',point)
                        quest.last=None
                        quest.scene='战斗中 · 暂停寻路'
                        if quest_on and cfg['quest_fight'] and title=='战斗中':
                            task_seen=quest.combat(small,vision,stamp)
                            if task_seen:seen=task_seen
                    else:
                        quest.goal=''
                        quest.combat_hits=0
                        quest.last_combat=-10
                        pending=gate.pending>stamp
                        if quest_on and not pending:
                            task_seen=quest.scan(raw,vision,cfg,stamp,bg,probe=probe)
                        if task_seen:
                            seen=task_seen
                            gate=Gate()
                        else:
                            quest.last=None
                            seen=vision.scan(raw,cfg,pending)
                            story_active=bool(seen.action or pending)
                            if seen.action:
                                story_visible=story_pointer(h,bg,small)
                                if not story_visible:
                                    seen=Seen('剧情 · 等待游戏光标出现')
                    warning=''
                    if basic and not director and (hotel_on or not cfg.get('assume_combat')) and not probe and not observing:
                        notify=simple_watch.observe(small,stamp)
                        if simple_watch.warned:
                            warning=('旅馆' if hotel_on else '自动战斗')+' · 疑似未开启简化模式，请在游戏战斗设置中开启'
                            if notify:
                                self.event.emit(warning)
                                self.mode_warning.emit(warning)
                    if hotel_on or quest_on:
                        if hotel_on:
                            current=seen.label.split(' · 普攻')[0]
                        elif quest_on:
                            current=quest.scene or '等待任务追踪栏'
                        if prev_task!=current:
                            self.objective.emit(current)
                            prev_task=current
                    mode=("后台" if bg else "前台")+("仅识别" if observing or probe else "运行")
                    state_key=(seen.label,seen.action,tuple(seen.point))
                    if state_key!=last_state:
                        self.journal.add('state',label=seen.label,action=seen.action,
                                         point=list(seen.point),background=bool(bg),
                                         observing=bool(observing or probe))
                        frame_log.record('状态',mode,seen.label,stamp)
                        last_state=state_key
                    self.status.emit(f"{mode} · {cam.method} · {warning or seen.label} / {layout.label}")
                    if probe or stamp>=update:
                        pic=cv2.resize(raw,(640,360),interpolation=cv2.INTER_AREA)
                        redact_preview_uid(pic)
                        if seen.point and cfg.get('show_marks',True):
                            x,y=[i//4 for i in seen.point]
                            cv2.circle(pic,(x,y),12,(132,240,76),2)
                        self.preview.emit(pic)
                        update=stamp+.6
                    if probe:
                        guard.reset()
                        quest.interrupt()
                        hotel.interrupt()
                        self.event.emit("仅识别    "+seen.label)
                        continue
                    if observing:
                        guard.reset()
                        quest.interrupt()
                        hotel.interrupt()
                        if not battle:self.exit.wait(.19)
                        continue
                    # A slow first observation must survive until the second
                    # matching frame. No other click inherits this exception.
                    navigating=hotel_on and not battle and not hotel.recovery.phase
                    doors=navigating and hotel.stage in ('doors','shop_exit')
                    door_move=doors and seen.action in MOVES
                    grapple=doors and hotel.stage=='doors' and seen.action=='F' and hotel.route.pending=='grapple'
                    entry_target=hotel.entry.target if navigating and not hotel.stage else None
                    entry_click=bool(entry_target and seen.action=='click' and hotel.entry.word in ENTRY
                                     and entry_target[0]==hotel.entry.word and seen.label==HOTEL_PREFIX+hotel.entry.word)
                    nav=None
                    if doors and (door_move or grapple or not seen.action):nav=door_nav
                    elif entry_click or (entry_target and not seen.action and entry_target[0] in ENTRY):
                        nav=entry_nav
                    nav_stamp=stamp
                    rechecked=False
                    if nav:
                        age=CLOCK()-stamp
                        nav_limit=NAV_RECHECK_MAX
                        if age>=nav_limit:
                            if entry_target:hotel.entry.target=None
                            if seen.action or entry_target:
                                nav.skipped(self,seen,age,nav_limit,bg,'stale_frame')
                            continue
                        def grab_nav():
                            if not allowed() or (w.GetForegroundWindow()!=h)!=bg:return
                            fresh=cam.grab(h)
                            if Viewport.detect(fresh)==layout:return task_frame(layout.frame(fresh))
                        def verify_nav(current):
                            if grapple:return same_grapple_view(current,hotel.route.door_hint,seen.point,vision)
                            if door_move:return same_door_view(small,current,vision)
                            return hotel.entry.still_valid(current,vision,options)
                        if seen.action and (grapple or age>=HOTEL_ACTION_TTL):
                            nav_stamp,reason=nav.recheck(grab_nav,verify_nav,nav_limit)
                            if reason:
                                nav.skipped(self,seen,CLOCK()-stamp,nav_limit,bg,reason)
                                continue
                            rechecked=True
                    card_move=(hotel_on and not battle and hotel.stage in ('cards','gift')
                               and hotel.route.pending in ('card_pick','card_f') and bool(seen.action))
                    if card_move:
                        def refresh_card():
                            if not allowed() or (w.GetForegroundWindow()!=h)!=bg:return False
                            try:
                                fresh=cam.grab(h)
                                if Viewport.detect(fresh)!=layout:return False
                            except (StaleFrame,CaptureUnavailable,ValueError):
                                return False
                            return same_card_view(small,task_frame(layout.frame(fresh)),hotel.stage,
                                                  hotel.route.pending=='card_f')
                        if CLOCK()-stamp>=.85 or not refresh_card():
                            hotel.route.last=None
                            continue
                        if bg and seen.action=='click' and cfg.get('cursor_sync',True):
                            cfg=dict(cfg,refresh=refresh_card)
                    stable=allowed() and (w.GetForegroundWindow()!=h)==bg
                    if not stable or (not nav and CLOCK()-stamp>.85):
                        reason='窗口或前台状态变化' if not stable else '整帧门 0.85s'
                        frame_log.record('丢弃',mode,seen.label,stamp,reason)
                        if director:director.interrupt(CLOCK())
                        attack.release()
                        gate.hits=0
                        if battle:guard.unsent_prompt(seen.action)
                        guard.switch_focus()
                        quest.interrupt()
                        hotel.interrupt(slow_frame=stable and hotel_on and hotel.stage in ('doors','shop_exit'))
                        setup_wait=None
                        continue
                    battle_limit=combat_frame_limit(seen.action)
                    if basic:
                        gate=Gate()
                        if CLOCK()-stamp>=battle_limit:
                            if director:director.interrupt(CLOCK())
                            if seen.action in ('guard','dodge'):
                                self.journal.add('defense_skipped',move=seen.action,reason='stale_frame',
                                                 age_ms=round((CLOCK()-stamp)*1000),background=bool(bg))
                            guard.unsent_prompt(seen.action)
                            attack.release()
                            continue
                        was_posted=bool(attack.posted)
                        retry_attack=(bg and hotel_on and was_posted and seen.action not in ('guard','dodge')
                                      and hotel.retry_hold(stamp))
                        reacting=seen.action in ('guard','dodge')
                        if director and director.control(
                                small,stamp,vision,attack,background_input if bg else perform,h,cfg,
                                lambda allowed=allowed,h=h,bg=bg,version=version: (
                                    self.version==version and allowed() and (w.GetForegroundWindow()!=h)==bg),
                                layout,guard,seen.action):
                            continue
                        if reacting and (attack.held or was_posted) and not attack.defend_until:
                            resume_defense=(h,bg,seen.action,stamp)
                        holding=attack.update(h,bg,allowed,layout,cfg,retry=retry_attack,reaction=reacting)
                        if holding and not reacting and resume_defense:
                            target,background,defense,paused=resume_defense
                            resume_defense=None
                            if (h,bg)==(target,background) and 0<stamp-paused<=2:
                                elapsed=round((stamp-paused)*1000)
                                self.journal.add('attack_resumed',background=bool(bg),after=defense,elapsed_ms=elapsed)
                                if stamp-last_resume_report>=3:
                                    last_resume_report=stamp
                                    self.event.emit(('后台' if bg else '前台')+f' · 防御后已重新按下普攻 · {elapsed} ms')
                        if bg and holding and (retry_attack or not was_posted):
                            self.journal.add('background_attack',hotel=hotel_on,mode='PostMessage')
                            if hotel_on and (retry_attack or stamp-last_hold_report>=3):
                                last_hold_report=stamp
                                reason='进度未变化，已重新投递普攻' if retry_attack else '已投递后台普攻'
                                self.event.emit('希尔伯特旅馆 · '+reason+' · '+seen.label.split(' · ',1)[-1])
                        elif retry_attack and not holding:
                            self.event.emit('希尔伯特旅馆 · 普攻补按未发送，等待新战斗画面')
                        if not reacting:continue
                        cfg=dict(cfg,holding_attack=False)
                    if hotel_on:
                        recovering=hotel.recovery.phase or seen.label==PAUSE_LABEL
                        limit=battle_limit if battle else .8 if recovering else HOTEL_ACTION_TTL
                        fresh=bool(card_move) or CLOCK()-nav_stamp<limit
                        move=seen.action if fresh else None
                        if seen.action and not fresh:
                            frame_log.record('丢弃',mode,seen.label,nav_stamp,f'动作门 {limit:g}s',seen.action)
                    elif battle:
                        gate=Gate()
                        move=seen.action if CLOCK()-stamp<battle_limit else None
                    elif task_seen:
                        move=controller.choose(seen,CLOCK()) if CLOCK()-stamp<.50 else None
                    else:
                        move=gate.choose(seen,cfg,CLOCK(),cursor_visible=story_visible)
                        if move and (not story_recheck(cam,h,bg,layout,small,seen) or CLOCK()-stamp>.55):
                            gate.hits=0
                            continue
                        if move=='click':
                            cfg=dict(cfg,story_deadline=stamp+.55)
                    if battle and not move and seen.action in ('guard','dodge'):
                        guard.unsent_prompt(seen.action)
                    dispatch=background_input if bg else perform
                    if bg and move in ('attack','guard','dodge'):
                        if not (bg_allowed and battle):continue
                        cfg=dict(cfg,verified_battle=True)
                    attempt=InputAttempt()
                    covered=bool(cfg.get('background') and hotel_on and not cfg.get('hotel_claim'))
                    if door_move and hotel.route.pending=='search':
                        cfg=dict(cfg,hotel_search=True)
                    if bg and hotel_on and hotel.route.pending=='reframe':
                        cfg=dict(cfg,hotel_reframe=True)
                    if bg and hotel_on and move=='walk':
                        cfg=dict(cfg,hotel_diagonal=hotel.route.pending=='leaf_diagonal',
                                 hotel_cross=hotel.route.pending in ('leaf_walk','cross'))
                    stay=None
                    if hotel_on and move=='click' and hotel.recovery.phase:
                        if hotel.recovery.last and hotel.recovery.last[0]=='renew':
                            stay=hotel.recovery.retry
                        def refresh_recovery():
                            if not allowed() or CLOCK()>=hotel.recovery.deadline:return False
                            img=cam.grab(h)
                            return (Viewport.detect(img)==layout and
                                    hotel.recovery.still_valid(vision,task_frame(layout.frame(img))))
                        if bg and cfg.get('cursor_sync',True):
                            cfg=dict(cfg,refresh=refresh_recovery,card_retry=True)
                        elif not refresh_recovery():continue
                    elif hotel_on and move=='click' and hotel.stage=='phone':
                        def refresh_phone():
                            if not allowed():return False
                            img=cam.grab(h)
                            return (Viewport.detect(img)==layout and
                                    hotel.phone.still_valid(task_frame(layout.frame(img)),vision))
                        if bg and cfg.get('cursor_sync',True):
                            cfg=dict(cfg,refresh=refresh_phone,card_retry=True)
                        elif not refresh_phone():continue
                    elif (hotel_on and move=='click' and hotel.entry.target and
                          seen.label==HOTEL_PREFIX+hotel.entry.word and
                          (ledger is not None or hotel.entry.word in ENTRY or hotel.entry.selecting_tab)):
                        if hotel.entry.word in ENTRY:stay=hotel.entry.retry
                        elif hotel.entry.selecting_tab:stay=hotel.entry.tab_retry
                        def refresh_entry():
                            if not allowed() or (w.GetForegroundWindow()!=h)!=bg:return False
                            if entry_click:
                                _,reason=entry_nav.recheck(grab_nav,verify_nav,nav_limit)
                                if reason:
                                    entry_nav.skipped(self,seen,CLOCK()-stamp,nav_limit,bg,reason)
                                    return False
                                return allowed() and (w.GetForegroundWindow()!=h)==bg
                            img=cam.grab(h)
                            return (Viewport.detect(img)==layout and
                                    hotel.entry.still_valid(task_frame(layout.frame(img)),vision,options))
                        if bg and cfg.get('cursor_sync',True):
                            cfg=dict(cfg,refresh=refresh_entry)
                        elif not rechecked and not refresh_entry():continue
                    if stay is not None:
                        cfg=dict(cfg,stay_click=True)
                    if hotel_on and move=='F' and hotel.route.pending=='grapple':
                        # Never reuse a hook that has disappeared or changed to an NPC prompt.
                        if not (cfg.get('hotel_grapple') and cfg.get('hotel_start') and cfg.get('hotel_route')
                                and hotel.stage=='doors' and allowed()):continue
                        if (not grapple or not rechecked or CLOCK()-nav_stamp>=HOTEL_ACTION_TTL
                                or not allowed() or (w.GetForegroundWindow()!=h)!=bg
                                or any(down(k) for k in (1,2,4,5,6,ord('F')))):
                            self.event.emit('旅馆 · 钩索提示或输入状态变化，改为步行')
                            continue
                    debit=False
                    if ledger is not None and move=='click':
                        if not allowed():continue
                        try:
                            hotel.checkpoint_entry(ledger,seen)
                            debit=hotel.reserve_payment(ledger,seen)
                        except RuntimeError as exc:
                            self.halt_hotel_bill(exc,version)
                            continue
                        if debit and (not allowed() or CLOCK()-stamp>=HOTEL_ACTION_TTL):
                            self.halt_hotel_bill('账单已预留，画面已变化，请核对精力',version)
                            continue
                        if debit and bg and cfg.get('cursor_sync',True):
                            # Cursor alignment may wait for several seconds.
                            # Confirm the same cost and pending bill again.
                            def refresh_payment():
                                fee=hotel.bill[1]
                                if not allowed() or ledger.pending!=('energy',fee):return False
                                img=cam.grab(h)
                                return (Viewport.detect(img)==layout and
                                        hotel.chest.payment_visible(vision,task_frame(layout.frame(img)),fee))
                            cfg=dict(cfg,refresh=refresh_payment)
                    sent=bool(move and dispatch(h,move,seen,dict(cfg,attempt=attempt,allow_covered_input=covered),allowed,layout))
                    if nav and (sent or attempt.pressed):nav.reset()
                    if battle and move in ('guard','dodge') and not sent and not attempt.pressed:
                        # Only an input refused before the press may be retried,
                        # and only after recognizing the prompt on a fresh frame.
                        guard.unsent_prompt(move)
                    if debit and not sent and not attempt.pressed:
                        self.halt_hotel_bill('未确认领取操作，请核对精力账单',version)
                        continue
                    if move:
                        if 'story_deadline' in cfg and attempt.cursor_moved and not attempt.pressed:
                            # A user or the game took the pointer. Do not immediately pull it back.
                            gate.hits=0
                            gate.until=CLOCK()+.35
                        if stay is not None and not attempt.pressed and allowed() and (
                                attempt.cursor_busy or attempt.cursor_wait_timeout):
                            self.live=False
                            self.halted.emit(seen.label+' · '+(attempt.cursor_busy or '等待鼠标空闲超时')+'，已暂停，未按下')
                            continue
                        if hotel_on and (hotel.recovery.phase or stay is not None) and attempt.cursor_moved:
                            self.journal.add('hotel_cursor',restored=attempt.cursor_restored)
                        result='sent' if sent else ('unknown' if attempt.pressed else 'not_sent')
                        self.journal.add('input',move=move,label=seen.label,background=bool(bg),
                                         pressed=bool(attempt.pressed),result=result)
                        frame_log.record('输入',mode,seen.label,stamp,move,result)
                        if door_move and last_door_report!=(hotel.route.floor,result):
                            last_door_report=hotel.route.floor,result
                            message={'sent':'后台投递' if bg else '前台发送',
                                     'unknown':'移动中断','not_sent':'移动未发送'}[result]
                            self.event.emit(f'{message}    {seen.label}    →    {LABELS[move]}')
                    # Input helpers set attempt.pressed before sending the press.
                    # A focus/size change while holding may return False after
                    # that press was delivered; record the cooldown anyway so the
                    # same action is not sent again by the next loop.
                    if sent or (attempt.pressed and not basic):
                        if not basic:
                            if task_seen:controller.record(seen,CLOCK())
                            else:gate.record(seen,move,CLOCK())
                            if stay is not None and not sent:stay.cancel()
                    if sent:
                        # Prompt reactions are already debounced by Guard.
                        name={**LABELS,'menu':'Esc','hotel_card':'旅馆选卡键','hold':'长按左键','Space':'空格','guard':'右键化解','dodge':'Shift 闪避'}[move]
                        if move not in MOVES and move!='attack':
                            retry=f' · 补点 {stay.presses-1}/2' if stay is not None and stay.presses>1 else ''
                            self.event.emit(('后台投递    ' if bg else '前台    ')+seen.label+retry+'    →    '+name)
                    if setup_deferred:
                        if (move or seen.action or task_seen is not None
                                or any(word in seen.label for word in ('剧情','对话','跳过'))):
                            setup_wait=CLOCK()
                        elif setup_wait is not None and CLOCK()-setup_wait>=SETUP_WAIT:
                            raise RuntimeError(SETUP_WAIT_MESSAGE)
                    if not battle:
                        if hotel_on and (hotel.route.in_menu or hotel.route.searching):self.exit.wait(.015)
                        elif story_active:
                            if not story_visible:self.exit.wait(.025)
                        else:self.exit.wait(.055 if task_seen else (.13 if seen.label.startswith('探索') else .19))
                except Exception as e:
                    attack.release()
                    cam.close()
                    self.journal.add('error',message=str(e))
                    logging.exception("Probe or input error")
                    if ledger is not None and hotel.bill is not None:
                        self.halt_hotel_bill('领取中断，请核对精力账单',version)
                        continue
                    # Worker.run logs the 5-second retry notice and re-enters
                    # loop() with fresh controller state; live/preparing stay.
                    raise
                finally:
                    if probe=='inventory_scan':
                        self.inventory_scanning=False
                        self.inventory.emit(stock if version==self.version else {})
                    if probe=='weekly_quota':self.weekly_quota.emit(quota)
        finally:
            if director:director.reset()
            attack.release()
            cam.close()
