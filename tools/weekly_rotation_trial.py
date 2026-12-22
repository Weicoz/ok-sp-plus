"""Manual diagnostic for one 永恒与瞬息 fight. No reward or repeat actions."""
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'src'))
import cv2
import pythoncom
from actions import BasicAttack, InputAttempt, background_input, down, perform
from combat import Guard, combat_frame_limit, hud_scores
from daily import Ledger, Route, dv
from entry import owner
from key_bindings import apply_bindings, read_bindings
from rotation_driver import Charge, Director
from replay import Journal
from team_workshop import preset
from rotation_trial import (Rotation, TeamRotation, DetectiveRotation, CinderellaRotation, CINDERELLA,
                            TEAM, DETECTIVE, LONGWIND,
                            active_slot, detective_resources, exhausted_slot, lit_skill, read_team)
from screen import is_game,locate,read_only,w
from vision import Seen

OUT=ROOT/'runtime'/'axis'
BOSS='永恒与瞬息'


def note(message):
    print(time.strftime('%H:%M:%S'),message,flush=True)


def enter(r,*,verify_team=False):
    """Start only from a confirmed world/list or this boss's own detail page."""
    def detail(img):
        data=dv.detail(r.reader,img)
        if data and data[0]==BOSS and data[2]==60:return data
    state=r.page('world','todo','roam','training','detail',timeout=8)
    if state!='detail':
        r.todo('training')
        def target(img):
            return dv.destination(r.reader,img,BOSS)
        def category(img):
            return dv.category(r.reader,img,'重案回顾')
        if not target(r.frame()):
            r.click(*r.stable(category,'周本分类未确认'),nav_check=category)
        r.click(*r.stable(target,'未确认永恒与瞬息'),nav_check=target)
    info=r.stable(detail,'未确认永恒与瞬息详情，未进本',15)
    note(f'核对详情 {info}，仅挑战一次，领奖预算 0')
    r.click(1110,660,nav_check=lambda a:(1110,660) if detail(a)==info else None)
    def party(img):
        point=(cinderella_party(r.reader,img) if verify_team else dv.weekly_start(r.reader,img))
        point=point or dv.weekly_no_reward(r.reader,img)
        if point:return point
        rows=r.reader.words(img,382,244,897,480,.8,2)
        if (tuple(t for t,x,y in rows)==('提示','当前精力不足，结束后无法获得奖励，是否开启历练','取消','确认')
                and abs(rows[-1][1]-754)<9 and abs(rows[-1][2]-427)<8):
            return (754,427)
    for _ in range(3):
        point=r.stable(party,'未确认编队或无奖励提示',12)
        r.click(*point,nav_check=party)
        if point==(1143,659):
            note('沿用当前搭档，开始战斗')
            return
    raise RuntimeError('未进入编队')


def resume_pause(r):
    def resume_point(img):
        title=r.reader.words(img,16,20,237,110,.7,2.5)
        menu=r.reader.words(img,18,488,236,687,.7,2.5)
        if ([s for s,x,y in title]==['暂停中'] and
                [s for s,x,y in menu]==['继续','教程百科','退出战斗'] and
                abs(menu[0][1]-111)<10 and abs(menu[0][2]-538)<9):
            return (111,538)
    r.click(*r.stable(resume_point,'当前未暂停，取消接手',4),nav_check=resume_point)
    note('继续当前战斗，仅接手生与死')


def boss_visible(reader,img):
    return any(s=='生与死' and abs(x-640)<20 and abs(y-29)<6
               for s,x,y in reader.words(img,503,8,780,53,.65,3))


def cinderella_party(reader,img):
    point=dv.weekly_start(reader,img)
    if point:
        names=reader.words(img,260,405,1090,520,.55,2)
        if all(any(name==s and abs(x-cx)<18 for s,x,y in names)
               for name,cx in zip(('厄什栗','考狄莱','馨西亚二世','库拉蒂'),(366,657,805,992))):
            return point


def fight(r,team=False):
    charge=Charge()
    try:_fight(r,team,charge)
    finally:charge.release()
    finish_trial(r)


def _fight(r,team,charge):
    cinderella=team=='cinderella'
    rotation=TeamRotation() if team else Rotation()
    guard=Guard()
    guard.upper_ray=guard.repeat_prompts=bool(team)
    start=time.monotonic()
    last=None
    last_capture=0
    previous=None
    focus=None
    boss=False
    check_at=0
    team_checked=not team
    roster_at=0
    confirmed=0
    expected=None
    prefix=time.strftime('%H%M%S')
    cfg=dict(auto_combat=True,weekly_trial=True,verified_battle=True,background=True,combat_background=True,guard=True,dodge=True,
             mouse_guard=getattr(r.plan,'mouse_guard',True))
    if cinderella:note('灰姑娘单局记录 '+prefix)
    while time.monotonic()-start<360:
        img=r.frame()
        now=time.monotonic()
        bg=w.GetForegroundWindow()!=r.h
        if dv.weekly_complete(img) or dv.prompt(img,'take',r.reader):
            r.attack.release()
            cv2.imwrite(str(OUT/f'end-{prefix}.jpg'),img)
            note(f'已到结算或奖励点，结束战斗输入。已确认切人 {rotation.switches} 次，未领奖')
            return
        if focus!=(r.epoch,bg):
            charge.release()
            r.attack.release()
            guard.switch_focus()
            rotation.interrupt(now)
            boss=False
            check_at=0
            focus=(r.epoch,bg)
        cue=guard.observe(img,now,prompts_only=False,strip_override=r.defense_band)
        if cue is None or now>=check_at:
            boss=cue is not None and boss_visible(r.reader,img)
            check_at=now+(.55 if boss else .18)
        if cue is None or not boss:
            if isinstance(rotation,CinderellaRotation):rotation.hud_lost(now)
            charge.release()
            r.attack.release()
            rotation.interrupt(now)
            if (last and now-last>20) or (not last and now-start>65):
                raise RuntimeError('未持续识别到战斗，停止输入')
            r.wait(.08)
            continue
        last=now
        status,point,move=cue
        if time.monotonic()-r.stamp>=combat_frame_limit(move):
            r.attack.release()
            continue
        def valid(bg=bg):
            return r.valid() and (w.GetForegroundWindow()!=r.h)==bg
        dispatch=background_input if bg else perform
        if isinstance(rotation,CinderellaRotation):rotation.hud_returned(now)
        if move in ('guard','dodge'):
            charge.release()
            rotation.defend(now)
            r.attack.update(r.h,bg,valid,r.shape,cfg,reaction=True)
            if dispatch(r.h,move,Seen(status,move,point),cfg,valid,r.shape):
                note('防御优先 '+status+' '+move)
                if cinderella:cv2.imwrite(str(OUT/f'defense-{prefix}-{now-start:06.1f}.jpg'),img)
            else:guard.unsent_prompt(move)
            continue
        if guard.pending:
            charge.release()
            r.attack.release()
            rotation.defend(now)
            r.wait(.01)
            continue
        if not team_checked and now>=roster_at:
            roster_at=now+.35
            roster=read_team(img)
            if cinderella and roster and sorted(roster)!=sorted(CINDERELLA):
                raise RuntimeError(f'周本队伍不符 {roster}，停止试轴')
            if not cinderella and roster and roster not in (TEAM,DETECTIVE,LONGWIND):
                note(f'战斗队伍不符 {roster}，仅普攻和防御')
                rotation.fallback=True
                team_checked=True
            elif roster:
                if roster!=expected:
                    expected=roster
                    confirmed=0
                confirmed+=1
                if confirmed>=2:
                    team_checked=True
                    if cinderella:
                        rotation=CinderellaRotation(expected)
                        note(f'已复核灰姑娘队 {expected}，首轮扫射，后续馨西亚接回')
                    elif expected in (DETECTIVE,LONGWIND):
                        rotation=DetectiveRotation(expected)
                        note(f'已复核侦探队伍 {expected}，按子弹和势能推进')
                    else:note('已复核战斗队伍，库拉蒂 → 馨西亚 → 汀思黎 → 厄什栗')
            else:confirmed=0
        if not team_checked:
            if cinderella:
                r.wait(.04)
                continue
            r.attack.update(r.h,bg,valid,r.shape,cfg)
            r.wait(.04)
            continue
        slot=active_slot(img)
        if (cinderella and rotation.target and slot and slot!=rotation.target
                and exhausted_slot(r.reader,img,rotation.target)):
            note(f'{rotation.target} 号位已力竭，本局跳过，不使用复活道具')
            r.attack.release()
            rotation.skip_exhausted(now)
            continue
        if charge.worker:
            if slot==1 and charge.worker.is_alive():
                r.wait(.015)
                continue
            charge.release()
            note(f'长 E 发送完毕={charge.sent}，复核势能消耗')
        if team:
            e,q=(bool(expected and slot and lit_skill(img,expected[slot-1],k)) for k in 'EQ')
            if isinstance(rotation,DetectiveRotation):
                rotation.resources=detective_resources(img) if slot==1 else None
                before=rotation.discharges
            key=rotation.observe(now,slot,e,q)
            skills=f'图标亮起 E={int(e)} Q={int(q)}'
            if isinstance(rotation,DetectiveRotation):
                if rotation.discharges>before:note('已观察到长 E 后势能清空')
                if rotation.resources:skills+=f' 子弹/势能/蓄力提示={rotation.resources}'
        else:
            e,q=hud_scores(img)[2:4]
            key=rotation.observe(now,slot,rotation.switches>0 and e>.64,rotation.switches>0 and q>.64)
            skills=f'E/Q标签={e:.2f}/{q:.2f}'
        state=(rotation.slot,rotation.switches,rotation.fallback)
        if cinderella and rotation.fallback:
            raise RuntimeError('切人多次未确认，停止试轴')
        if key=='idle':
            r.attack.release()
            r.wait(.02)
            continue
        if key:
            r.attack.release()
            action='trial_'+key
            allowed=time.monotonic()-r.stamp<.16 and valid() and not down(1 if key=="tap" else ord(key[-1]))
            if key=='holdE':
                if allowed:
                    charge.begin(dispatch,r.h,cfg,valid,r.shape)
                    rotation.sent(time.monotonic(),key)
                    note('侦探势能已满，开始长 E')
                continue
            if key=='tap':
                action='attack'
                opts=dict(cfg,verified_battle=True,quest=True,quest_fight=True)
            else:opts=cfg
            sent=allowed and dispatch(r.h,action,Seen('周本试轴',action),opts,valid,r.shape)
            if sent and team:rotation.sent(time.monotonic(),key)
            note(f'{slot}号位 试按 {key} 已发送={sent} 后台={bg} {rotation.reason}')
        else:
            r.attack.update(r.h,bg,valid,r.shape,cfg)
        if cinderella:
            skills+=f' 阶段={rotation.step} 循环={rotation.rounds} 计时={now-start:.2f}s'
        if state!=previous or now-last_capture>(1.25 if cinderella else 4) or key:
            note(f'主控={state[0]} 切换={state[1]} 回退={state[2]} {skills}')
            cv2.imwrite(str(OUT/f'fight-{prefix}-{now-start:06.1f}.jpg'),img)
            previous=state
            last_capture=now
        r.wait(.035)
    raise RuntimeError('单局测试超时')


class TrialAudio:
    """Record explicit prompts for training, and weaker flashes for timing only."""
    def __init__(self):
        from combat_probe import CombatProbe
        self.probe = CombatProbe(OUT/'calibration', note, track_levels=True)
        self.cues = []
        self.focus = []

    def observe(self, r, img, guard, move, pending, journal):
        if guard.details.get('decision') == 'first' and move in ('guard','dodge'):
            self.probe.allow(img,move,True,True,strip_override=r.defense_band)
            source = 'prompt'
        elif guard.pending and not pending:
            source, move = 'flash', 'dodge'
        elif move and not pending and guard.details.get('decision') != 'repeat':
            source = 'flash'
        else:
            return
        self.cues.append((r.stamp, move, source))
        journal.add('visual_cue', key=move, source=source)

    def finish(self, prefix, first, last):
        import json
        levels, stats = self.probe.observer.calibration_data()
        data = dict(stream=stats, error=self.probe.error)
        if first is not None:
            values = [(t-first, value) for t,value in levels if first <= t <= last]
            cues = [(t-first, key, source) for t,key,source in self.cues if first <= t <= last]
            data['visual'] = cues
            # Only a scalar level per 10 ms, never PCM. Run analysis offline.
            data['levels'] = [(round(t,4),round(value,7)) for t,value in values]
            data['levels_by_focus'] = []
            for i,(when,bg) in enumerate(self.focus):
                end = self.focus[i+1][0] if i+1<len(self.focus) else last
                window = [v for t,v in values if when <= t+first < end]
                data['levels_by_focus'].append(dict(background=bg, bins=len(window),
                    max_level=max(window, default=None), signal_bins=sum(v>1e-5 for v in window)))
        (OUT/f'calibration-{prefix}.json').write_text(
            json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')


def live_plan(r,adaptive=False,*,calibrate=False):
    plan=preset('cinderella')
    plan['adaptive']=adaptive
    journal=Journal(2500)
    d=Director(plan,journal,note)
    guard=Guard()
    guard.upper_ray=guard.repeat_prompts=True
    cfg=dict(team_rotation=plan,verified_battle=True,assume_combat=True,auto_combat=True,
             background=True,combat_background=True,guard=True,dodge=True,mouse_guard=True)
    start=time.monotonic()
    prefix=time.strftime('%H%M%S')
    check=last=sample=0
    frames=stale=0
    first_frame=None
    note(f'{prefix} '+('动态轴' if adaptive else '固定轴')+'，周本不领奖')
    focus=None
    audio=TrialAudio() if calibrate else None
    try:
        if audio:audio.probe.start(r.identity[1])
        while time.monotonic()-start<360:
            img=r.frame()
            now=time.monotonic()
            if dv.weekly_complete(img) or dv.prompt(img,'take',r.reader):
                journal.add('trial_end',completed=bool(dv.weekly_complete(img)))
                note('已到结算或奖励点，停止战斗输入，准备放弃奖励')
                return
            bg=w.GetForegroundWindow()!=r.h
            if focus!=(r.epoch,bg):
                d.interrupt(now)
                guard.switch_focus()
                r.attack.release()
                focus=(r.epoch,bg)
                check=0
                journal.add('combat_focus',background=bg,epoch=r.epoch)
                if audio:audio.focus.append((now,bg))
                note('切到后台' if bg else '切到前台')
            pending=guard.pending
            cue=guard.observe(img,now,strip_override=r.defense_band)
            if not cue or (now>=check and not boss_visible(r.reader,img)):
                check=0
                d.interrupt(now,lost=True)
                r.attack.release()
                if (last and now-last>15) or (not last and now-start>65):
                    raise RuntimeError('未确认生与死战斗，停止')
                r.wait(.06)
                continue
            last=now
            if now>=check:check=now+.55
            if hasattr(d.rotation,'hud_returned'):d.rotation.hud_returned(now)
            status,point,move=cue
            frames+=1
            if first_frame is None:first_frame=r.stamp
            if time.monotonic()-r.stamp>=combat_frame_limit(move):
                stale+=1
                d.interrupt(now)
                r.attack.release()
                guard.unsent_prompt(move)
                continue
            if audio:
                audio.observe(r,img,guard,move,pending,journal)
            def valid(bg=bg):
                return r.valid() and (w.GetForegroundWindow()!=r.h)==bg
            dispatch=background_input if bg else perform
            if not d.control(img,r.stamp,r.reader,r.attack,dispatch,r.h,cfg,valid,r.shape,guard,move):
                if d.roster or move:
                    r.attack.update(r.h,bg,valid,r.shape,cfg,reaction=bool(move))
                else:r.attack.release()
                if move:
                    attempt=InputAttempt()
                    age=round((time.monotonic()-r.stamp)*1000)
                    sent=(age<1000*combat_frame_limit(move) and
                          dispatch(r.h,move,Seen(status,move,point),dict(cfg,attempt=attempt),valid,r.shape))
                    journal.add('defense',key=move,reason=status,sent=bool(sent),
                                pressed=attempt.pressed,age_ms=age,background=bg)
                    note(f'{status} {move} 取帧后 {age}ms 发送={sent}')
                    if not sent and not attempt.pressed:guard.unsent_prompt(move)
            if guard.pending and guard.pending[0]-now>.18:
                cv2.imwrite(str(OUT/f'cue-{prefix}-{now-start:07.2f}.jpg'),img)
            if now-sample>=1 or move:
                sample=now
                cv2.imwrite(str(OUT/f'fight-{prefix}-{now-start:06.1f}.jpg'),img)
            r.wait(.03)
        raise RuntimeError('单局超时')
    finally:
        d.reset()
        r.attack.release()
        import json
        if audio:audio.probe.close()
        note(f'战斗画面 {frames} 帧，其中超时 {stale} 帧')
        journal.add('trial_stats',adaptive=adaptive,frames=frames,stale=stale,
                    seconds=round(last-first_frame,2) if first_frame is not None else 0)
        rows=journal.snapshot()
        (OUT/f'review-{prefix}.jsonl').write_text(
            ''.join(json.dumps(v,ensure_ascii=False)+'\n' for v in rows),encoding='utf8')
        note(f"结束，确认切人 {sum(v.get('reason')=='切人已确认' for v in rows)} 次，未领奖")
        if audio:audio.finish(prefix,first_frame,last)


def finish_trial(r):
    # Combat releases all held input before normal return. Never run on abort.
    r.book.weekly_trial=True
    return r.decline_weekly_reward()


def compare_completed(r, modes=(False,True), *, calibrate=False):
    """Run the selected trials, starting only at the previous cleared weekly arena."""
    r.book.weekly_trial=True
    for adaptive in modes:
        r.stable(lambda img:dv.weekly_complete(img) or None,'未确认周本完成，未退出',35)
        if finish_trial(r)!='world':r.leave_detail()
        r.page('world',timeout=35)
        roster=r.stable(read_team,'大世界未确认四人头像，未进本',10)
        if sorted(roster)!=sorted(CINDERELLA):raise RuntimeError('编队已变化，未进本')
        enter(r,verify_team=True)
        live_plan(r,adaptive,calibrate=calibrate)
        r.wait(3)
    finish_trial(r)


def main(pid,mode):
    h=locate()
    if not h or owner(h)[1]!=pid or not is_game(h) or read_only(h) or down(0x77):
        raise RuntimeError('游戏进程、权限或停止键检查未通过')
    OUT.mkdir(exist_ok=True,parents=True)
    apply_bindings(read_bindings(ROOT/'key_bindings.json'))
    # Plan requires one enabled item. We only attach to the verified PID
    # above and never call the daily launcher or reward workflow.
    plan=dv.Plan(group='重案回顾',name=BOSS,launch=True,rewards=False,budget=0,
                 coffee=False,consumable=False,monthly_prompt=False)
    stop=threading.Event()
    job=SimpleNamespace(book=Ledger(plan),stop=stop,attack=BasicAttack(),progress=SimpleNamespace(emit=note))
    def cancel():
        while not stop.wait(.04):
            if down(0x77) or (OUT/'stop').exists():
                stop.set()
                return
    threading.Thread(target=cancel,daemon=True).start()
    r=Route(job,h)
    try:
        if mode=='--decline-only':
            finish_trial(r)
            return
        if mode=='--calibrate-detail':
            note('等待游戏进入前台，核对永恒与瞬息详情和四人编队')
            r.wait_focus(False)
            def ready(img):
                if not r.valid(False):return None
                page=dv.navigation(img)
                if page in ('detail','world','todo','training','roam'):return page
            r.stable(ready,'前台未确认大世界或历练页面，未开始',30)
            enter(r,verify_team=True)
            live_plan(r,True,calibrate=True)
            finish_trial(r)
            return
        if mode=='--calibrate-completed':
            # A previous zero-reward run may have stopped at its pause menu.
            # Escape only closes that exact menu. Completion is checked again.
            def entry_state(img):
                if dv.weekly_complete(img):return 'cleared'
                if dv.weekly_exit(r.reader,img)==(127,657):return 'paused'
            if r.stable(entry_state,'未确认已完成的周本或暂停菜单',8)=='paused':
                note('核实周本暂停菜单，返回原画面后复核历练完成')
                r.send('menu',delay=1.)
            compare_completed(r,(True,),calibrate=True)
            return
        if mode in ('--compare-completed','--adaptive-completed'):
            compare_completed(r, (True,) if mode=='--adaptive-completed' else (False,True))
            return
        if mode in ('--plan-fixed','--plan-adaptive','--plan-current'):
            if mode=='--plan-current':
                r.stable(lambda img:boss_visible(r.reader,img) or None,'不在战斗中',5)
            else:
                roster=r.stable(read_team,'大世界未确认四人头像，未进本',10)
                if sorted(roster)!=sorted(CINDERELLA):raise RuntimeError('灰姑娘队不符，未进本')
                enter(r,verify_team=True)
            live_plan(r,mode=='--plan-adaptive')
            finish_trial(r)
            return
        team=mode in ('--team-no-reward','--team-current')
        if mode in ('--cinderella-party','--cinderella-current'):
            if mode=='--cinderella-party':
                def start_point(img):return cinderella_party(r.reader,img)
                point=r.stable(start_point,'灰姑娘四人编队未确认，未开战',8)
                note('周本出战编队已核实，仅一局，领奖预算 0')
                r.click(*point,nav_check=start_point)
            else:
                r.stable(lambda img:boss_visible(r.reader,img) or None,'未在生与死战斗中',5)
            fight(r,'cinderella')
            return
        if mode=='--team-no-reward':
            roster=r.stable(read_team,'未认齐四个角色，取消测试',6)
            if roster not in (TEAM,DETECTIVE,LONGWIND):raise RuntimeError(f'编队已变化 {roster}，取消测试')
            note(f'确认测试编队 {roster}')
        if mode=='--resume-paused':resume_pause(r)
        elif mode in ('--current-boss','--team-current'):
            r.stable(lambda a:boss_visible(r.reader,a) or None,'未确认当前战斗',7)
            note('接手当前生与死，开启红黄光和按键提示')
        else:enter(r)
        fight(r,team)
    except Exception:
        r.attack.release()
        if r.valid():cv2.imwrite(str(OUT/'halt.jpg'),r.frame())
        raise
    finally:
        stop.set()
        r.attack.release()
        r.cam.close()


def launch_trial(launcher):
    from daily import Daily
    from entry import LOGIN_HINTS, CARDS, READY
    class LaunchOnly(Daily):
        def detect(self,img,launcher,reader):
            cue=super().detect(img,launcher,reader)
            if cue.kind in (*CARDS,'manual_reward','reward'):
                note('遇到登录奖励页，按零领奖要求停止，请手动处理后从大世界接手')
                raise SystemExit(1)
            if cue.kind in (*LOGIN_HINTS,'confirm'):
                raise RuntimeError('需手动处理的登录或更新界面，未点击')
            return cue
    start=LaunchOnly()
    start.plan=dv.Plan(launch=True,rewards=False,budget=0,coffee=False,consumable=False,
                       monthly_prompt=False,background=False,assume_combat=True)
    start.progress.connect(note)
    result=start.loop(launcher,None)
    if result!=READY:raise RuntimeError(result)
    return owner(locate())[1]


if __name__=='__main__':
    if len(sys.argv)!=3 or sys.argv[1] not in ('--calibrate-detail','--decline-only','--calibrate-completed','--compare-completed','--adaptive-completed','--plan-fixed','--plan-adaptive','--plan-current','--cinderella-party','--cinderella-current','--once-no-reward','--resume-paused','--current-boss','--team-no-reward','--team-current'):raise SystemExit(2)
    OUT.mkdir(exist_ok=True,parents=True)
    sys.stdout=sys.stderr=(OUT/'trial.log').open('a',encoding='utf-8',buffering=1)
    note('周本零领奖测试 '+sys.argv[1])
    pythoncom.CoInitialize()
    try:
        if (OUT/'stop').exists():raise RuntimeError('检测到停止标志')
        pid=(launch_trial(sys.argv[2]) if sys.argv[1]=='--plan-fixed' and not sys.argv[2].isdigit()
             else int(sys.argv[2]))
        main(pid,sys.argv[1])
    except Exception:
        import traceback
        traceback.print_exc()
        raise SystemExit(1)
    finally:pythoncom.CoUninitialize()
