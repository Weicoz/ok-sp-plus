"""Per-task safeguards and bounded operation evidence. No input or capture here."""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from itertools import count
import math
import re
from threading import Lock
from time import perf_counter_ns

import cv2
import numpy as np

from replay import Journal


class ClickHistory:
    """Only count dispatched actions. The caller resets on verified progress."""
    def __init__(self):
        self.recent=deque(maxlen=6)

    def blocked(self,action):
        last=tuple(self.recent)
        if last[-3:]==(action,)*3:
            return '同一按钮已操作三次，未确认进度，已停止重复点击'
        if len(last)==6 and last[0]!=last[1] and last[:2]*3==last and action==last[0]:
            return '两个界面已反复切换三次，未确认进度，已暂停'
        return ''

    def record(self,action):
        self.recent.append(action)

    def reset(self):
        self.recent.clear()


class StableRegion:
    """Compare against the *first* frame so slow drift resets the dwell time.

    Only pass fresh captures. This never authorizes input or replaces OCR,
    account checks, receipts, or the caller's overall timeout.
    """
    def __init__(self,seconds=.20):
        self.seconds=seconds
        self.reset()

    def reset(self):
        self.anchor=None
        self.since=self.last=None
        self.key=None

    def ready(self,region,now,key=None):
        if region is None or not region.size:
            self.reset()
            return False
        if (self.anchor is not None and self.key==key and now>=self.last
                and self.anchor.shape==region.shape and self.anchor.dtype==region.dtype):
            if now==self.last:return False
            self.last=now
            delta=cv2.absdiff(region,self.anchor)
            if delta.mean()<5 and np.mean(delta>25)<.025:
                return now-self.since>=self.seconds
        self.anchor=region.copy()
        self.key=key
        self.since=self.last=now
        return False


# Keep menu diagnostics out of the combat ring. Only fixed code names and
# bounded metrics are accepted, never raw OCR, account IDs or screen images.
UI_TRACE=Journal(limit=100)
_CODE=re.compile(r'[a-z][a-z_]{0,39}')


def trace_ui(task,step,result,*,elapsed_ms=None,score=None):
    if not all(isinstance(v,str) and _CODE.fullmatch(v) for v in (task,step,result)):
        return
    metrics={}
    if isinstance(elapsed_ms,(float,int)) and math.isfinite(elapsed_ms):
        metrics['elapsed_ms']=max(0,min(round(elapsed_ms),3600000))
    if isinstance(score,(float,int)) and math.isfinite(score) and -1<=score<=1:
        metrics['score']=round(float(score),4)
    row=UI_TRACE.add('ui',task=task,step=step,result=result,**metrics)
    if task=='hotel':
        observation=_OBSERVATION.get()
        if observation is None:return
        if result=='spatial_path' and step in ('door_detour_left','door_detour_right'):
            observation['detour']=step
            observation['detour_seq']=row['seq']
            observation['score']=score
        if (step,result)==('door_camera','no_response'):
            observation['camera_seq']=row['seq']
        if (step,result) in (('settlement','increased'),('gift','confirmed')):
            observation['receipt']=result


class OperationLog:
    """Reserve menu history even during long fights, routes and follow tasks."""
    def __init__(self):
        self.lock=Lock()
        self.seq=count(1)
        self.menus=Journal(300)
        self.streams={task:Journal(size) for task,size in
                      (('combat',150),('patrol',90),('story',60),('quest',90),('doors',300))}

    def add(self,kind,**row):
        with self.lock:
            stream='doors' if row['task']=='hotel' and row['step'].startswith('door_') else row['task']
            self.streams.get(stream,self.menus).add(kind,seq=next(self.seq),**row)

    def snapshot(self):
        with self.lock:
            rows=self.menus.snapshot()
            for stream in self.streams.values():rows.extend(stream.snapshot())
        return sorted(rows,key=lambda r:r['seq'])

    def clear(self):
        with self.lock:
            self.menus.clear()
            for stream in self.streams.values():stream.clear()


_OPERATIONS=OperationLog()
_IDS=count(1)
_OBSERVATION=ContextVar('hotel_observation',default=None)
_GESTURE=ContextVar('verified_gesture',default=None)
_STEPS={
    'hotel':set('door_turn_left door_turn_right door_walk door_left door_right door_back '
                'door_bypass_left door_bypass_right door_side_left door_side_right '
                'pause quit confirm exit back open gift dismiss close world settlement '
                'card_pick card_confirm recast battle_start grapple select_tier stay '
                'recover_pause recover_unstuck recover_save recover_renew recover_tier recover_weekly '
                'chest phone exit_room menu_click interact todo hotel_tab hotel_tile enter_desk '
                'glass_turn_left glass_turn_right glass_left glass_right glass_walk glass_near'.split()),
    'entry':{'monthly','monthly_close'},
    'story':{'skip','confirm','next','space'},
    'quest':set('turn_left turn_right left right near walk interact track attack'.split()),
    'patrol':set('start section timed correct sidestep bypass yaw'.split()),
    'combat':set('guard dodge hold skill_e skill_q charge switch tap left right setup_menu setup_click '
                 'setup_scroll_up setup_scroll_down setup_settings_next setup_settings_prev'.split()),
    'daily':{'bill','multiplier','claim'},
    'coffee':{'bill','multiplier','claim','score','replay','skip_exit','skip_pending'},
    'vine':set('select unselect play discard open_rules close_rules menu world game_menu '
                'city affairs map near enter_table hero start round_prompt shop_refresh shop_purchase '
                'shop_next result retry skip claim multiplier'.split()),
}
_REASONS=set('door_aligned marker_alignment search threshold retreat table obstacle spatial_path '
             'reframe reframe_back uncover uncover_edge pillar_clear realign back_from_table '
             'grapple_shift grapple_turn reset_button_verified reset_wait reset_interrupted '
             'door_leaf room_verified menu_verified settlement_verified summary_verified '
             'score_verified reward_verified payment_verified consecutive_frames '
             'hand_verified selection_verified hand_retry card_retry prompt_verified '
             'balance_check cancelled blocked timeout unavailable '
             'sent unknown not_sent read_only stale_frame changed focus_changed '
             'interrupted stopped no_response unconfirmed no_measurement confirmed '
             'scene_changed calibrated approaching still page_changed same_page '
             'world_confirmed verified increased receipt_confirmed selection_changed '
             'hand_changed account_changed cursor_busy error budget_guard '
             'score_full no_increase balance_drop button_retry marker_visible marker_changed '
             'door_timeout tier_verified stay_verified card_verified battle_confirmed '
             'visual_change visual_still action_visible shop_verified purchase_verified offer_changed '
             'round_changed skip_verified retry '
             'marker_verified quest_verified objective_changed distance_increased marker_centered '
             'counter_increased counter_unchanged dialog_verified dialog_visible '
             'prompt_retry prompt_cleared prompt_persistent prompt_changed prompt_rearmed '
             'hold_retry hold_resume scene_still hold_uncertain player_change '
             'skill_ready target_selected icon_dim resource_drop character_changed slot_verified '
             'rotation_ready setup_verified landmark_verified landmark_mismatch route_selected '
             'offset_measured camera_offset camera_aligned camera_improving camera_mismatch '
             'position_changed no_progress tab_visible tile_visible desk_verified'.split())


class UiOperation:
    """One decision and its outcome. Code values are allowlisted at the sink."""
    def __init__(self,task,step,reason,background,*,score=None,observed_ms=None,retry_of=None,repeat_of=None,
                 evidence_seq=None,trace_seq=None):
        self.task=task
        self.step=step
        self.background=background if type(background) is bool else None
        self.op_id=next(_IDS)
        self.retry_of=retry_of
        self.repeat_of=repeat_of
        self.evidence_seq=evidence_seq
        self.gap=None
        self.frame_delta=None
        self.reposts=0
        self.rechecks=0
        self.started=perf_counter_ns()
        self.dispatched=False
        self.refused_before_press=False
        self.possible_press=False
        self.closed=not (all(type(v) is str for v in (task,step,reason))
                         and step in _STEPS.get(task,()) and reason in _REASONS)
        self._emit('decision',reason,score,observed_ms,trace_seq)

    def _emit(self,phase,reason,score=None,observed_ms=None,trace_seq=None):
        if self.closed:return
        metrics={}
        if phase=='decision' and type(self.evidence_seq) is int and 0<self.evidence_seq<2**31:
            metrics['evidence_seq']=self.evidence_seq
        if self.task=='hotel' and type(trace_seq) is int and 0<trace_seq<2**31:
            if phase=='feedback' and reason=='no_response' and self.step.startswith('door_turn_'):
                metrics.update(trace_seq=trace_seq,trace_step='door_camera')
            if phase=='decision' and reason=='spatial_path' and self.step.endswith(('_left','_right')):
                metrics.update(trace_seq=trace_seq,trace_step='door_detour_'+self.step.rsplit('_',1)[1])
        if type(self.retry_of) is int and 0<self.retry_of<self.op_id:
            metrics['retry_of']=self.retry_of
        if type(self.repeat_of) is int and 0<self.repeat_of<self.op_id:
            metrics['repeat_of']=self.repeat_of
        if phase=='feedback':
            if self.gap in ('stale_frame','unavailable'):metrics['capture_gap']=self.gap
            if isinstance(self.frame_delta,(float,int)) and 0<=self.frame_delta<=1:
                metrics['frame_delta']=round(self.frame_delta,4)
            if type(self.reposts) is int and self.reposts>0:metrics['reposts']=min(self.reposts,999)
            if type(self.rechecks) is int and self.rechecks>0:metrics['rechecks']=min(self.rechecks,999)
        if isinstance(score,(int,float)) and 0<=score<=1:metrics['score']=round(float(score),4)
        if isinstance(observed_ms,(int,float)) and math.isfinite(observed_ms):
            metrics['observed_ms']=min(3600000,max(0,round(observed_ms)))
        _OPERATIONS.add('ui_operation',op_id=self.op_id,task=self.task,step=self.step,
                        phase=phase,reason=reason if type(reason) is str and reason in _REASONS else 'unconfirmed',
                        background=self.background if type(self.background) is bool else None,
                        elapsed_ms=min(3600000,(perf_counter_ns()-self.started)//1000000),**metrics)

    def dispatch(self,reason,*,observed_ms=None):
        if self.closed or self.dispatched:return
        self.dispatched=True
        self.possible_press=reason in ('sent','unknown')
        self._emit('dispatch',reason,observed_ms=observed_ms)

    def link(self):
        return {'op_id':self.op_id}

    def delivered(self,sent,attempt):
        """Keep a pending feedback slot only after an unambiguous delivery."""
        if self.closed:return False
        partial=bool(getattr(attempt,'pressed',False))
        self.dispatch('sent' if sent else 'unknown' if partial else 'not_sent')
        if sent:return True
        if partial:self.finish('unconfirmed')
        elif getattr(attempt,'cursor_wait_timeout',False):self.finish('timeout')
        elif getattr(attempt,'switched',False):self.finish('focus_changed')
        elif getattr(attempt,'cursor_busy',False):self.finish('cursor_busy')
        else:self.finish('cancelled')
        return False

    def finish(self,reason,*,score=None,observed_ms=None,trace_seq=None):
        if self.closed:return
        if not self.dispatched:self.dispatch('cancelled')
        self._emit('feedback',reason,score,observed_ms,trace_seq)
        self.closed=True

    def __enter__(self):
        return self

    def __exit__(self,exc_type,exc,traceback):
        if not self.closed:self.finish('interrupted' if exc_type else 'unconfirmed')

    @contextmanager
    def gesture(self):
        token=_GESTURE.set(self)
        try:yield
        except Exception:
            self.finish('interrupted' if self.dispatched else 'cancelled')
            raise
        finally:_GESTURE.reset(token)


def note_gesture(background,sent,attempt=None,*,stale=False):
    """Use actual input mode after a possible focus change in the bridge."""
    op=_GESTURE.get()
    if op is not None and not op.dispatched:
        op.background=bool(background)
        # False without an explicit InputAttempt is ambiguous. Only the
        # bridge can prove the press did not start for this exact gesture.
        op.refused_before_press=(sent is False and not stale and attempt is not None
                                 and getattr(attempt,'pressed',None) is False)
        if stale:op.finish('stale_frame')
        elif sent:op.dispatch('sent')
        elif attempt is None:op.dispatch('unknown')
        elif attempt and attempt.pressed:op.dispatch('unknown')


def hotel_handoff():
    """Active only inside a travel action or its existing read-only check."""
    op=_GESTURE.get()
    if op and op.task=='hotel' and not op.closed:return op


def ui_operations():
    """Snapshot suitable for diagnostics. Omit orphan phases at ring rollover."""
    rows=_OPERATIONS.snapshot()
    retained={r['op_id'] for r in rows if r['phase']=='decision'}
    return [r for r in rows if r['op_id'] in retained]


@contextmanager
def hotel_observation():
    """Collect measurements only during this worker's current recognition."""
    evidence={}
    start=perf_counter_ns()
    token=_OBSERVATION.set(evidence)
    try:yield evidence
    finally:
        _OBSERVATION.reset(token)
        evidence['observed_ms']=(perf_counter_ns()-start)/1000000


def emit_motion(step,result,score,elapsed_ms):
    observation=_OBSERVATION.get()
    if observation is not None:
        observation['motion']=step,result,score,elapsed_ms


_SPRINT_REASONS={'pause':'room_verified','quit':'menu_verified','confirm':'settlement_verified',
                 'exit':'summary_verified','back':'menu_verified','world':'score_verified',
                 'open':'score_verified','close':'reward_verified','gift':'reward_verified',
                 'dismiss':'reward_verified'}
_DOOR_REASONS={'cross':'threshold','threshold':'threshold','leaf_walk':'threshold',
               'leaf_diagonal':'threshold','leaf_clear':'door_leaf','bypass':'door_leaf',
               **{code:code for code in ('retreat','search','reframe','reframe_back','uncover',
                                         'uncover_edge','pillar_clear','realign','back_from_table',
                                         'grapple_shift','grapple_turn')}}
_OTHER_REASONS={'recover_pause':'door_timeout','recover_tier':'tier_verified',
                'recover_unstuck':'reset_button_verified',
                'recover_renew':'stay_verified','select_tier':'tier_verified','stay':'stay_verified',
                'card_pick':'card_verified','card_confirm':'card_verified','recast':'card_verified',
                'battle_start':'prompt_verified','grapple':'prompt_verified'}


def _hotel_button(hotel,seen):
    """Only use fixed codes, never a title, OCR token, card name or point."""
    if not seen.action:return None
    stage=getattr(hotel,'stage','')
    recovery=getattr(hotel,'recovery',None)
    last=getattr(recovery,'last',None)
    if last and (seen.action=='menu' or getattr(recovery,'phase','')):
        if last[0] in ('pause','unstuck','save','renew','tier','weekly'):return 'recover_'+last[0]
    route=getattr(hotel,'route',None)
    pending=getattr(route,'pending',None)
    if stage in ('cards','recast','gift','souvenir'):
        if pending=='recast':return 'recast'
        return 'card_confirm' if pending=='card_f' or seen.action=='F' else 'card_pick'
    if stage=='start' and seen.action=='F':return 'battle_start'
    if stage=='approach' and seen.action in ('walk','near','turn_left','turn_right','left','right'):
        return 'glass_'+seen.action
    if pending=='grapple' and seen.action=='F':return 'grapple'
    if stage in ('chest','phone'):return stage
    if seen.action=='click':
        entry=getattr(hotel,'entry',None)
        if getattr(entry,'word','')=='登记入住' and '登记入住' in seen.label:return 'stay'
        if getattr(entry,'target',None):return 'select_tier'
        return 'menu_click'
    if seen.action in ('F','menu'):return 'interact'


def _sample(frame):
    """Temporary, sparse side samples exclude the HUD, player and bottom UID."""
    if not isinstance(frame,np.ndarray) or frame.ndim!=3 or frame.shape[2]!=3 or not frame.size:
        return
    small=cv2.resize(frame,(32,18),interpolation=cv2.INTER_NEAREST)
    return cv2.cvtColor(small[4:14,2:30],cv2.COLOR_BGR2GRAY)[:,(0,1,2,3,4,5,6,7,8,19,20,21,22,23,24,25,26,27)]


class VisualTrace:
    """One burst of taps or a charge, with sparse post-delivery evidence."""
    def __init__(self):
        self.op=self.sample=None

    def begin(self,step,bg,img,stamp,reason='rotation_ready'):
        if self.op:self.finish('no_measurement')
        self.op=UiOperation('combat',step,reason,bg)
        self.start=stamp
        self.sample=_sample(img)
        return self.op

    def observe(self,img,stamp):
        if not self.op or not self.op.dispatched or stamp-self.start<.5:return
        sample=_sample(img)
        if self.sample is None or sample is None or stamp-self.start>2:
            return self.finish('no_measurement')
        self.op.frame_delta=delta=float(cv2.absdiff(sample,self.sample).mean())/255
        self.finish('visual_change' if delta>=.035 else 'visual_still' if delta<=.008 else 'no_measurement')

    def finish(self,reason):
        if self.op:self.op.finish(reason)
        self.op=self.sample=None


class TaskTrace:
    """One active worker decision. Never store quest text, labels or coordinates.

    Only chosen actions create operations. A repeated recognition while the
    gate is cooling down can supply evidence, but cannot create a new click.
    Basic combat has a separate feedback owner (CombatHealth).
    """
    def __init__(self):
        self.current=self.pending=None
        self.previous=self.measurement=self.baseline=None
        self.clear=0
        self.prompt=True

    def interrupt(self,reason='interrupted'):
        if self.pending:self.pending.finish(reason)
        if self.current:self.current.finish(reason)
        self.__init__()

    def link(self):
        return self.current.link() if self.current else {}

    def end_frame(self):
        if self.current and self.current is not self.pending and not self.current.dispatched:
            self.current.finish('cancelled')
        self.current=None

    def finish(self,result,stamp):
        op=self.pending
        self.pending=None
        self.previous=None
        if result in ('same_page','dialog_visible','no_progress','counter_unchanged','prompt_persistent'):
            self.previous=(op.task,op.step,stamp,op.op_id)
        op.finish(result)

    @staticmethod
    def progress(before,after):
        if before[1:3]!=after[1:3]:return 'objective_changed'
        prev,offset=before[3:]
        now,current=after[3:]
        if now is None or prev is None:return 'no_measurement'
        if after[1]=='counter':
            if now>after[2] or now<prev:return 'unconfirmed'
            return 'counter_increased' if now>prev else 'counter_unchanged'
        if now<prev:return 'approaching'
        if now>prev:return 'distance_increased'
        if offset is None or current is None:return 'no_measurement'
        if current+30<offset:return 'marker_centered'
        return 'no_progress'

    def observe(self,seen,bg,stamp,*,battle=False,quest=None,cue='',decision=None):
        self.measurement=getattr(quest,'measurement',None)
        op=self.pending
        if not op:return
        dt=stamp-self.start
        if op.background!=bg:return self.interrupt('focus_changed')
        if dt<=0:return
        if dt>2.:return self.finish('timeout',stamp)
        if op.task=='combat' and op.step in ('guard','dodge'):
            if not self.prompt:return self.finish('no_measurement',stamp)
            if dt>.45:return self.finish('timeout',stamp)
            if not battle:return self.finish('scene_changed',stamp)
            if cue and cue!=op.step:return self.finish('prompt_changed',stamp)
            if cue and decision=='first':return self.finish('prompt_rearmed',stamp)
            self.clear=0 if cue else self.clear+1
            if self.clear>=2:return self.finish('prompt_cleared',stamp)
            if cue and (decision=='repeat' or dt>=.9):self.finish('prompt_persistent',stamp)
            return
        if op.task=='quest' and self.baseline and self.measurement and self.measurement[0]==stamp:
            return self.finish(self.progress(self.baseline,self.measurement),stamp)
        if battle:
            if op.step!='attack':self.finish('battle_confirmed',stamp)
            return
        if seen.label=='探索中':return self.finish('world_confirmed',stamp)
        if seen.action in _STEPS['story']:
            if op.task!='story' or seen.action!=op.step:self.finish('page_changed',stamp)
            elif dt>=.25:self.finish('dialog_visible' if op.step=='confirm' else 'same_page',stamp)
        elif quest and seen.action:
            if op.task!='quest':self.finish('page_changed',stamp)
            elif op.step in ('interact','track') and dt>=.25:
                self.finish('same_page' if seen.action in ('click','F') else 'marker_visible',stamp)

    def begin(self,task,step,reason,bg,stamp,retry_of=None,score=None,evidence=None):
        if self.pending:self.finish('unconfirmed',stamp)
        if self.previous and self.previous[:2]==(task,step) and 0<=stamp-self.previous[2]<=10:
            retry_of=self.previous[3]
        self.previous=None
        record=evidence if isinstance(evidence,dict) and evidence.get('kind')=='defense' else {}
        self.current=UiOperation(task,step,reason,bg,retry_of=retry_of,score=score,
                                 evidence_seq=record.get('seq'),observed_ms=record.get('processing_ms'))
        self.start=stamp
        self.clear=0
        self.baseline=None
        if task=='quest' and self.measurement:
            age=stamp-self.measurement[0]
            if (step=='attack' and self.measurement[1]=='counter' and 0<=age<=.65
                    or step not in ('attack','track','interact') and age==0):
                self.baseline=self.measurement
        return self.current

    def choose(self,action,bg,stamp,*,quest=False,repeat=False,retry_of=None,score=None,prompt=True,evidence=None):
        if action in ('guard','dodge'):
            self.prompt=prompt
            reason='prompt_retry' if repeat else 'prompt_verified' if prompt else 'action_visible'
            return self.begin('combat',action,reason,bg,stamp,retry_of,score,evidence)
        if quest:
            step={'click':'track','F':'interact'}.get(action,action)
            reason='quest_verified' if step in ('track','interact','attack') else 'marker_verified'
            return self.begin('quest',step,reason,bg,stamp)
        if action in _STEPS['story']:
            return self.begin('story',action,'dialog_verified' if action=='confirm' else 'consecutive_frames',bg,stamp)

    def delivered(self,sent,attempt,*,external=False):
        if self.current and self.current.delivered(sent,attempt) and not external:
            self.pending=self.current

    def setup(self,action,bg,ready=False,same=False):
        step='setup_'+action
        if self.pending:
            outcome='setup_verified' if ready else 'same_page' if same else 'page_changed'
            self.finish(outcome,0.)
        if not ready and step in _STEPS['combat']:return self.begin('combat',step,'consecutive_frames',bg,0.)


class HotelTrace:
    """Correlate a worker decision with at most one final feedback.

    Sprint.record advances its phase immediately on delivery. Only fresh
    recognition (not that phase change) can confirm the next menu.
    """
    def __init__(self):
        self.current=self.pending=None
        self.sample=self.last_static=None
        self.reset_state=None

    def interrupt(self,reason='interrupted'):
        if self.current:self.current.finish(reason)
        if self.pending:self.pending.finish(reason)
        self.current=self.pending=None
        self.sample=self.last_static=None

    def capture_gap(self,reason):
        if self.pending and not self.pending.step.startswith('door_'):
            # A loading screen can briefly freeze between exit and the hall.
            # Only a later verified action can establish the destination.
            self.pending.gap=reason
            self.sample=None
        else:self.interrupt(reason)

    def observe_sprint(self,sprint,seen,bg,now,*,frame=None,receipt=None):
        """Standalone Sprint.poll users can share Worker correlation."""
        from types import SimpleNamespace
        return self.observe(SimpleNamespace(sprint=sprint),seen or SimpleNamespace(action='',label=''),
                            bg,now,{},frame=frame,receipt=receipt)

    def _observe_reset(self,op,recovery,seen,now,elapsed):
        # The door HUD is visible throughout the countdown. Neither that HUD
        # nor a phase change on dispatch proves that the game moved the player.
        phase=getattr(recovery,'phase',None)
        if getattr(recovery,'halted',False):
            op.finish('timeout' if now>=getattr(recovery,'deadline',math.inf) else 'stopped')
        elif phase=='pause':
            op.finish('same_page',observed_ms=elapsed)
        elif phase=='' and seen.label.endswith('已核对原房间，重新找门'):
            op.finish('room_verified',observed_ms=elapsed)
        elif phase!='unstuck' or seen.action:
            op.finish('unconfirmed')
        elif now-self.delivered>35:
            op.finish('timeout')
        else:
            state=('reset_interrupted' if getattr(recovery,'reset_interrupted',False) else
                   'reset_wait' if seen.label.endswith('倒计时期间保持静止') else None)
            if state and self.reset_state!=state:
                op._emit('observation',state,observed_ms=elapsed)
                self.reset_state=state

    def observe(self,hotel,seen,bg,now,evidence,*,doors=False,battle=False,receipt=None,frame=None):
        sprint=hotel.sprint
        item=sprint.pending
        key=item[0] if isinstance(item,tuple) and len(item)==4 and item[3]==seen else None
        if not key and not battle:key=_hotel_button(hotel,seen)
        if not doors or battle:self.last_static=None
        retry_of=None
        receipt_id=None
        elapsed=evidence.get('observed_ms')
        outcome=evidence.get('receipt')
        if receipt is not None:
            outcome='balance_drop' if receipt.decreased else 'increased' if receipt.gained else 'no_increase'
        elif sprint.halted and '功绩已满' in seen.label:outcome='score_full'
        op=self.pending
        if op:
            motion=evidence.get('motion')
            if self.sample is not None and bg==op.background:
                after=_sample(frame)
                if after is not None:
                    op.frame_delta=float(cv2.absdiff(after,self.sample).mean())/255
                    self.sample=None
            if bg!=op.background:op.finish('focus_changed')
            elif op.step=='recover_unstuck':
                self._observe_reset(op,getattr(hotel,'recovery',None),seen,now,elapsed)
            elif op.step.startswith('door_'):
                if motion and motion[0]==op.step:
                    _,result,score,measured=motion
                    if result=='still' and doors and not battle:self.last_static=(op.step,op.op_id,now)
                    op.finish('no_response' if result=='still' else result,
                              score=score,observed_ms=measured,trace_seq=evidence.get('camera_seq'))
                elif now-self.delivered>2:op.finish('timeout')
                elif not doors or battle:op.finish('scene_changed')
            elif outcome:
                receipt_id=op.op_id
                op.finish(outcome,observed_ms=elapsed)
            elif sprint.halted:
                if '超时' in seen.label:op.finish('timeout')
                elif op.step=='world' and '已退房并返回大世界' in seen.label:op.finish('world_confirmed')
                else:op.finish('stopped')
            elif key:
                if key==op.step and key not in ('menu_click','gift','interact','select_tier'):
                    retry_of=op.op_id
                if op.step.startswith('glass_') and key.startswith('glass_'):
                    # Approach.observe emits the next action only on a fresh
                    # pair of marker readings, after updating its stall count.
                    stalled=getattr(getattr(hotel,'path',None),'stalled',None)
                    op.finish('no_progress' if stalled else 'marker_visible')
                else:op.finish('same_page' if key==op.step else 'page_changed')
            elif battle:op.finish('battle_confirmed')
            elif op.step=='recover_renew' and '已返回原房间' in seen.label:
                op.finish('room_verified')
            elif op.step not in _SPRINT_REASONS:
                if doors and op.step not in ('recover_pause','recover_save','recover_tier','recover_weekly'):
                    op.finish('page_changed')
                elif now-self.delivered>35:op.finish('timeout')
            elif sprint.phase in ('entry','room'):op.finish('page_changed')
            if op.closed:self.pending=None
        if outcome and receipt_id is None:
            # A takeover can start on the score page with no preceding input.
            step='gift' if outcome=='confirmed' else 'settlement'
            check=UiOperation('hotel',step,'reward_verified' if step=='gift' else 'score_verified',
                              bg,observed_ms=elapsed)
            check.dispatch('read_only')
            check.finish(outcome)
            receipt_id=check.op_id
        if not seen.action or battle:return receipt_id
        if key:
            reason=_SPRINT_REASONS.get(key,_OTHER_REASONS.get(key,'action_visible'))
            if key.startswith('glass_'):reason='marker_verified'
            self.current=UiOperation('hotel',key,reason,bg,observed_ms=elapsed,retry_of=retry_of)
        elif doors and seen.action in ('walk','back','turn_left','turn_right','left','right'):
            name=hotel.route.pending or ''
            reason=_DOOR_REASONS.get(name,'door_aligned' if seen.action=='walk' else 'marker_alignment')
            step='door_'+seen.action
            if seen.action in ('left','right'):
                bypass=name=='bypass' or name.startswith('sidestep_')
                step=('door_bypass_' if bypass else 'door_side_')+seen.action
                if name.startswith('sidestep_'):reason='table' if name.startswith('sidestep_table_') else 'obstacle'
                if evidence.get('detour')=='door_detour_'+seen.action:reason='spatial_path'
            repeat=None
            if self.last_static and self.last_static[0]==step and 0<=now-self.last_static[2]<=2.:
                repeat=self.last_static[1]
            self.current=UiOperation('hotel',step,reason,bg,score=evidence.get('score'),
                                     observed_ms=elapsed,repeat_of=repeat,trace_seq=evidence.get('detour_seq'))
        if self.current and self.pending:
            # A visible change alone is never evidence of forward progress.
            delta=self.pending.frame_delta
            result=('no_measurement' if delta is None else
                    'visual_change' if delta>=.035 else 'visual_still' if delta<=.008 else 'no_measurement')
            self.pending.finish(result)
            self.pending=None
        if self.current:
            self.last_static=None
            self.sample=_sample(frame)
        return receipt_id

    def link(self):
        return {'op_id':self.current.op_id} if self.current else {}

    def cancel(self,reason):
        if self.current:self.current.finish(reason)

    def dispatch(self,sent,attempt,stamp):
        op=self.current
        if not op:return
        op.dispatch('sent' if sent else 'unknown' if attempt.pressed else 'not_sent')
        if sent:
            self.pending=op
            self.delivered=stamp
            if op.step=='recover_unstuck':self.reset_state=None
        elif attempt.pressed:op.finish('unconfirmed')
        elif attempt.cursor_wait_timeout:op.finish('timeout')
        elif attempt.switched:op.finish('focus_changed')
        elif attempt.cursor_busy:op.finish('cursor_busy')
        else:op.finish('cancelled')

    def end_frame(self):
        if self.current is not self.pending:
            self.cancel('cancelled')
            if not self.pending:self.sample=None
        self.current=None
