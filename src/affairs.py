"""Window-only navigation for 城中动向 / 万能事务. All coordinates below are 720p."""
from project_paths import ASSETS
from contextlib import contextmanager
import difflib
import time
import re
from dataclasses import dataclass,replace
import cv2
import numpy as np

from spcoffee import coffee_bot as core
from order_lookup import LookupObservation,OrderLookup
from vision import ANCHORS,locate,named_target,interaction_badge,interaction_label
from combat import active
from viewport import task_frame
from queue_ledger import BY_BALANCE
from resilience import PauseBackoff
from ui_guard import UiOperation

with np.load(ASSETS / 'affairs_hud.npz') as archive:
    T = {k:archive[k] for k in archive}


def color720(frame):
    return task_frame(frame)


def gray720(frame):
    if frame.shape[:2] != (720,1280):
        frame = task_frame(frame)
    return cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY) if frame.ndim==3 else frame


def visible(g,key,threshold=.80,region=None,bank=T,*,dimmed=False):
    return visible_point(g,key,threshold,region,bank,dimmed=dimmed) is not None


def visible_point(g,key,threshold=.80,region=None,bank=T,*,dimmed=False):
    '''Return the center of the same patch that passed the visibility checks.'''
    t = bank[key]
    h,w = t.shape
    if region is None:
        x,y = bank['xy_'+key]
        region = (max(0,x-5),max(0,y-5),x+w+5,y+h+5)
    x,y,r,b = region
    roi = g[y:b,x:r]
    if roi.shape[0]<h or roi.shape[1]<w:return None
    _,value,_,(u,v) = cv2.minMaxLoc(cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED))
    # Correlation alone also matches a disabled or dimmed control behind a modal.
    if value < threshold:
        return None
    patch = roi[v:v+h,u:u+w]
    if dimmed:
        # Only for identifying the page underneath a confirmation dialog.
        if not .18*t.std() < patch.std() < .72*t.std():return None
    elif patch.std() <= t.std()*.72 or patch.max() < t.max()*.74:
        return None
    return int(x+u+w//2),int(y+v+h//2)


def selection_page(g):
    if visible(g,'beans') and visible(g,'cups'):return 'step1'
    if visible(g,'base') and visible(g,'syrup'):return 'step2'


def cafe_entry(g,reader=None):
    if visible(g,'heading'):
        point=named_target(g,reader,'咖啡工坊',T['card'],(38,441,188,599),.80)
        if point:return 'affairs',point
    if visible(g,'map'):
        point=named_target(g,reader,'快速移动',T['travel'],(950,580,1216,703),.80)
        if point:return 'map',point
    return '',None


def screen_name(g):
    return cafe_entry(g)[0] or service_screen(g)


# In the same HUD row the F keycap can be smaller than its usual 37 px
# while the adjacent icon and title stay the same size.
_F_KEYS = tuple(cv2.resize(ANCHORS['f'],(size,size),interpolation=cv2.INTER_AREA)
                for size in (37,33,35,31,39,41,43,45,46,47,49,51,53,55,
                             57,59,61,63,65,67,69,71,73,75,25,27,29,
                             77,79,81,83,85))


def interaction_key(g,reader=None):
    if interaction_label()!='F':return interaction_badge(g,reader)
    row=cv2.resize(g[353:400,600:661],(122,94))
    for t in _F_KEYS:
        _,score,_,(x,y)=cv2.minMaxLoc(cv2.matchTemplate(row,t,cv2.TM_CCOEFF_NORMED))
        if score<=.68:continue
        patch=row[y:y+t.shape[0],x:x+t.shape[1]]
        if patch.max()>=.62*t.max() and patch.std()>.30*t.std():
            return True
    return False


def service_screen(g,reader=None):
    if visible(g,'cafe'):
        if visible(g,'start') and (visible(g,'daily') or visible(g,'last_row')):
            return 'daily'
        if visible(g,'peak') and visible(g,'peak_start'):
            return 'peak'
    # A failed run shares the exit, retry and obtained labels with a receipt.
    if (visible(g,'failed',.88) and not visible(g,'claim') and not visible(g,'exit')
            and all(visible(g,k,.82) for k in ('score_label','score_orders','score_continue'))):
        return 'failed_score'
    # Require both failure texts before allowing the left button to be used.
    if visible(g,'failed',.88) and visible(g,'failure_note',.85):
        if visible(g,'exit') and visible(g,'retry') and visible(g,'obtained') and not visible(g,'claim'):
            return 'failed'
        return 'settling'
    if visible(g,'complete'):
        if visible(g,'exit') and visible(g,'retry') and visible(g,'obtained'):
            return 'receipt'
        claim=visible(g,'claim')
        if claim and visible(g,'chest'):
            return 'claim'
        if (not claim and not visible(g,'obtained')
                and all(visible(g,key,.82) for key in ('score_label','score_orders','score_continue'))):
            return 'score'
        return 'settling'
    if visible(g,'complete',dimmed=True) and visible(g,'claim',dimmed=True):
        return 'settling'
    if visible(g,'counter',.78) and interaction_key(g,reader) and not active(g):
        return 'counter'
    return ''


def coffee_result_frame(layout,native,hud,g=None):
    """Read the same centred result card in the task and during queue handoff."""
    if not layout.tall_hud:return hud
    if g is None:g=gray720(hud)
    if visible(g,'complete') and visible(g,'claim'):
        # Only the chest, shares and silver form a centred card. The fee,
        # action row and any dimmed confirmation dialog stay in HUD space.
        candidate=layout.centered_regions(native,hud,((522,284,758,518),))
        fixed=gray720(candidate)
        if service_screen(fixed)=='claim' and visible(fixed,'fee',.76,(803,607,885,640)):
            return candidate
    elif visible(g,'score_continue',.82) and (visible(g,'complete') or visible(g,'failed',.88)):
        candidate=layout.centered_regions(native,hud,((594,306,686,349),(420,414,546,456)))
        if service_screen(gray720(candidate)) in ('score','failed_score'):
            return candidate
    return hud


def can_skip_exit(g):
    return (service_screen(g)=='claim' and visible(g,'skip_exit',.86)
            and visible(g,'retry',.82,(548,630,742,693)))


def coffee_skip_prompt(frame,g,reader):
    # A generic "放弃奖励" dialog elsewhere in the game must never authorize a click.
    if reader is None or not all(visible(g,k,.80,dimmed=True) for k in ('complete','skip_exit','claim')):
        return None
    from vine import skip_dialog
    words=reader.words(color720(frame),320,188,966,554,.81,2)
    prompt=skip_dialog(words)
    return prompt[1:] if prompt else None


def counter_position(g):
    """Track the sign across camera heights, including a clipped overhead cup."""
    from vine_entry import movement_hud
    if interaction_key(g) or visible(g,'counter',.78) or not movement_hud(g):
        return None
    for scale in (1.,1.05,1.1,1.15,1.2,1.25,1.3,1.35,1.4,1.45,1.5,1.55,1.6,.95):
        label = cv2.resize(T['sign'],None,fx=scale,fy=scale)
        point = locate(g,label,(427,0,855,345),.64)
        if not point:
            continue
        x,y = point
        if y<60 and scale>=1.35 and locate(g,label,(427,0,855,80),.80)==point:
            return point
        cup = cv2.resize(T['cup_sign'],None,fx=scale,fy=scale)
        if locate(g,cup,(x-36,max(0,y-96),x+36,y-12),.70):
            return point
    # Close to the machine a hat may cover 咖啡. Require both 工坊 and a
    # strong cup at the same scale and spacing. This only permits walking.
    for scale in (1.45,1.4,1.5,1.35,1.3,1.25,1.55,1.6):
        label=cv2.resize(T['sign'],None,fx=scale,fy=scale)
        half=label.shape[1]//2
        tail=locate(g,label[:,half:],(427+half,0,855,345),.81)
        if not tail:continue
        x,y=tail[0]-half//2,tail[1]
        cy=y-round(38*scale)
        if cy<22:continue
        cup=cv2.resize(T['cup_sign'],None,fx=scale,fy=scale)
        if locate(g,cup,(x-34,max(0,cy-34),x+34,cy+34),.84):
            return x,y


def counter_ahead(g):
    return counter_position(g) is not None


class CoffeeInputBusy(core.AbortRequested):
    """A verified press could not begin while the user was active."""
    def __init__(self,message):
        super().__init__(message,final=False)


class _SelectionInterrupted(core.BotError):
    def __init__(self,order,message):
        super().__init__(message)
        self.order=order


class _SettlementVisible(Exception):
    """The order timer expired during an ingredient check."""


class CafeAnalyzer(core.Analyzer):
    """Secondary two-label check for scaled or compressed order panels."""
    FIRE_TRIM=.12          # ignore the bright cap below the real fire bar
    # The 1571px capture was calibrated at 12/3. Wider windows give SIFT more
    # detail, so tighten the fallback there instead of using one fixed gate.
    CUP_MIN_LOW,CUP_MIN_HIGH=12,17
    CUP_MARGIN_LOW,CUP_MARGIN_HIGH=3,5
    source_width_reader=None
    order_observer=None
    SYRUP_SIM=.85
    SYRUP_MARGIN=.25

    def __init__(self,config):
        super().__init__(config)
        self.lookup=OrderLookup(config)
        self.frame=None

    def _get_candidate_descriptors(self,gray,step):
        return (None,)*len(step.candidates)

    def _match_targets(self,gray,step,candidate_descriptors):
        return self.lookup.match(gray,self.frame,step)

    def _match_recorded_targets(self,step,candidate_descriptors):
        return ()

    def record_order_row(self,frame,source_step,target_slots):
        # The lookup keeps its own record of the row; only the engine's log needs a count.
        items=(self.lookup.order or {}).get('items',{})
        return sum(1 for item in items.values() if item)

    def match_next_row_targets(self,frame,step):
        # A row still sliding into place is not named early; it is scanned once it settles.
        return ()

    def _cup_thresholds(self):
        reader=getattr(self,'source_width_reader',None)
        try:
            width=reader() if callable(reader) else reader
            width=float(width) if width else None
        except Exception:
            width=None
        if not width:return self.CUP_MIN_LOW,self.CUP_MARGIN_LOW
        scale=width/self.config.baseline[0]
        t=max(0.,min(1.,(scale-.58)/.37))
        return (round(self.CUP_MIN_LOW+(self.CUP_MIN_HIGH-self.CUP_MIN_LOW)*t),
                round(self.CUP_MARGIN_LOW+(self.CUP_MARGIN_HIGH-self.CUP_MARGIN_LOW)*t))

    def analyze(self,frame,*,skip_actions_for_step=None):
        # The lookup needs colour, which the grayscale matcher never sees.
        self.frame=frame
        try:
            obs=super().analyze(frame,skip_actions_for_step=skip_actions_for_step)
        finally:
            self.frame=None
        step=obs.step
        if self.order_observer and step and not obs.is_end:
            self.order_observer(step.name,frame)
        if not step or step.action!='match_and_advance':
            self.lookup.idle()
            return obs
        matches=self.lookup.match(cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY),self.frame,step)
        # The shipped fallbacks still run on whatever the lookup left unnamed, so a
        # page whose artwork drifted is not lost outright.
        if step.name=='step1':
            gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
            cand=self._get_candidate_descriptors(gray,step)
            matches=self._relaxed_cups(gray,step,cand,matches)
        elif step.name=='step2':
            matches=self._color_syrups(frame,step,matches)
        return LookupObservation(step=obs.step,step_scores=obs.step_scores,end_score=obs.end_score,
                                 is_end=obs.is_end,target_matches=matches,
                                 marker_states=obs.marker_states,pending=self.lookup.pending)

    def _relaxed_cups(self,gray,step,candidate_descriptors,matches):
        cup_min,cup_margin=self._cup_thresholds()
        slots=step.target_slots if step.target_slots is not None else self.config.target_slots
        used_slots={m.slot_index for m in matches}
        used_cups={m.candidate_index for m in matches if m.candidate.category=='cup'}
        strict_cup=bool(used_cups)
        cup_indices=[i for i,c in enumerate(step.candidates) if c.category=='cup' and i not in used_cups]
        if len(cup_indices)<2:return matches
        additions=[]
        for slot_index,slot in enumerate(slots):
            if slot_index in used_slots:continue
            td=self.matcher.descriptors(slot.crop(gray),upscale=self.config.target_upscale)
            if td is None:continue
            scored=sorted(((self.matcher.good_matches(td,candidate_descriptors[i]),i)
                           for i in cup_indices),reverse=True)[:2]
            if len(scored)<2:continue
            (score,index),(runner,_)=scored
            if score>=cup_min and score-runner>=cup_margin:
                additions.append(core.TargetMatch(slot_index,index,step.candidates[index],score,runner))
                used_slots.add(slot_index); used_cups.add(index)
                cup_indices=[i for i,c in enumerate(step.candidates)
                             if c.category=='cup' and i not in used_cups]
                # A relaxed cup can be noisy. Allow a second cup only when the
                # first was a strict match (the two-cup order P1 case).
                if not strict_cup:break
                if len(cup_indices)<2:break
        if not additions:return matches
        return tuple(sorted((*matches,*additions),key=lambda m:(m.slot_index,m.candidate_index)))

    def _color_syrups(self,frame,step,matches):
        # Syrups are radio buttons. The second page also shows the cup
        # in the order row, but its matches only contain this page's items.
        if any(m.candidate.category=='syrup' for m in matches):return matches
        order=getattr(self,'lookup',None)
        if order and order.order and order.order.get('confirmed'):return matches
        def color(img):
            hsv=cv2.cvtColor(img,cv2.COLOR_BGR2HSV); h,s,v=cv2.split(hsv)
            mask=(s>70)&(v>50)
            hist=np.histogram(h[mask],bins=[0,10,20,35,60,100,140,180])[0].astype(float)
            total=hist.sum()
            return hist/total if total else hist
        slots=step.target_slots if step.target_slots is not None else self.config.target_slots
        matched_slots={m.slot_index for m in matches}
        used={m.candidate_index for m in matches}
        syrup={}
        for index,candidate in enumerate(step.candidates):
            if candidate.category!='syrup' or index in used:continue
            rect=candidate.rect
            crop=frame[rect.y:rect.y+int(rect.h*.72),rect.x:rect.x+rect.w]
            syrup[index]=color(crop)
        if not syrup:return matches
        added=[]
        for slot_index,slot in enumerate(slots):
            if slot_index in matched_slots:continue
            target=color(slot.crop(frame))
            if not target.sum():continue
            scored=sorted(((float(np.minimum(target,h).sum()),i) for i,h in syrup.items()),reverse=True)
            if len(scored)<2:continue
            (score,index),(runner,_)=scored[:2]
            if score>=self.SYRUP_SIM and score-runner>=self.SYRUP_MARGIN and index not in used:
                added.append(core.TargetMatch(slot_index,index,step.candidates[index],
                                              int(round(score*100)),int(round(runner*100))))
                if len(added)>1:return matches
        if not added:return matches
        return tuple(sorted((*matches,*added),key=lambda m:(m.slot_index,m.candidate_index)))

    def _fire_inner(self,control):
        bar=control.bar; trim=round(bar.h*self.FIRE_TRIM)
        return bar.x,bar.y+trim,bar.w,max(1,bar.h-2*trim)

    def detect_fire_target_y(self,frame,control):
        """Find the stationary target line; a thin top-of-bar line is valid too."""
        bar=control.bar; x=bar.x
        gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
        rows=gray[bar.y:bar.y+bar.h,x:x+bar.w].mean(axis=1)
        above=rows>=control.target_line_threshold
        bottom_cut=round(bar.h*self.FIRE_TRIM)
        best_peak=-1.;best_y=None;index=0
        while index<len(above):
            if not above[index]:
                index+=1;continue
            end=index
            while end<len(above) and above[end]:end+=1
            peak_index=index+int(np.argmax(rows[index:end]));peak=float(rows[peak_index])
            # The top scene is a wide bright band and the bottom cap sits in
            # the trimmed last 12%. A real target line is thin (about 4 px).
            if end-index<=12 and index<len(rows)-bottom_cut and peak>best_peak:
                best_peak=peak;best_y=bar.y+peak_index
            index=end
        if best_y is not None:return best_y
        # Filled bars merge the target into a wide bright run; use the trimmed
        # interior peak so the hold loop can still tell whether to continue.
        x0,y0,w0,h0=self._fire_inner(control)
        inner=gray[y0:y0+h0,x0:x0+w0].mean(axis=1)
        mask=inner>=control.target_line_threshold
        best_peak=-1.;best_y=None;index=0
        while index<len(mask):
            if not mask[index]:
                index+=1;continue
            end=index
            while end<len(mask) and mask[end]:end+=1
            pi=index+int(np.argmax(inner[index:end]));peak=float(inner[pi])
            if peak>best_peak:best_peak=peak;best_y=y0+pi
            index=end
        return best_y

    def detect_fire_fill_top(self,bar_frame,control):
        """Contiguous fill from the interior bottom; the cap line is excluded."""
        trim=round(control.bar.h*self.FIRE_TRIM)
        rows=cv2.cvtColor(bar_frame,cv2.COLOR_BGR2GRAY).mean(axis=1)
        rows=rows[trim:len(rows)-trim]
        if rows.size==0 or rows[-1]<control.fill_threshold:return None
        index=rows.size-1
        while index>=0 and rows[index]>=control.fill_threshold:index-=1
        return control.bar.y+trim+index+1

    def _detect_step(self,gray):
        page=selection_page(gray720(gray))
        if page:
            return self.config.steps[0 if page=='step1' else 1],{page:100}
        return super()._detect_step(gray)

    def pending_selection(self,frame,order):
        """Read the live order, even when Step2 normally uses a saved Step1 row."""
        gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
        step,_=self._detect_step(gray)
        if step is None and service_screen(gray720(gray)) in ('score','failed_score','settling','failed','receipt','claim'):
            raise _SettlementVisible
        if step is None or step.name!=order.step.name:
            return None
        # During a row transition the cached order is invalidated. A grey-only
        # lookup cannot rebuild it, so compare with a fresh colour observation.
        current=self.analyze(frame)
        if current.step!=step or current.missing_required_categories():return None
        live=current.target_matches
        def targets(matches):
            return [(m.slot_index,m.candidate_index) for m in matches]
        if not live or targets(live)!=targets(order.target_matches):
            return None
        wanted={m.candidate_index for m in live}
        pending=set()
        for index,candidate in enumerate(step.candidates):
            marker=self.marker_rect(candidate).crop(gray)
            if self.marker_lit(marker):
                if index not in wanted:return None
            elif index in wanted:
                # A fading or partly rendered check must not be toggled off.
                if np.percentile(marker,90)>.8*self.config.marker_settings.min_p90:
                    return None
                pending.add(index)
        return pending


class CafeBot(core.CoffeeBot):
    def __init__(self,config,*,retry_cursor=None):
        self.config = config
        self.analyzer = CafeAnalyzer(config)
        self.analyzer.source_width_reader=self._source_width
        self.screen = self.input = None
        self.retry_cursor=retry_cursor

    def _source_width(self):
        screen=getattr(self,'screen',None)
        dims=getattr(screen,'dims',None)
        width=getattr(dims,'width',None)
        if width:return width
        width=getattr(screen,'actual_width',None)
        if width:return width
        frame=getattr(screen,'last_frame',None)
        try:return frame.shape[1] if frame is not None else None
        except Exception:return None

    def _run_hold_step(self,step,frame):
        if step.fire_control:
            control=step.fire_control
            fill=self.analyzer.detect_fire_fill_top(control.bar.crop(frame),control)
            target=self.analyzer.detect_fire_target_y(frame,control)
            if fill is not None and target is not None and fill<=target+control.release_lead_pixels:
                # Only skip the hold when the bar is already at the target;
                # a partially filled resume still needs the normal hold loop.
                core.log.info('制作复核 · 火候条已达到精确火候线，等待本次火候判定结束')
                return True
        return super()._run_hold_step(step,frame)

    def _card_click(self,candidate):
        # 16:10 windows compress the right-hand card column; the configured
        # centre (fine on 16:9) can fall into the gap below a lower card, e.g.
        # 雪顶. The upper third stays inside the artwork on both layouts.
        rect=candidate.rect
        return (candidate.click[0],round(rect.y+rect.h*.30))

    def _click_targets(self,matches,order=None):
        assert self.input is not None
        core.log.info('目标匹配：%s','，'.join(
            f'槽位{m.slot_index+1}→{m.candidate.name}({m.candidate.category}, {m.good_matches}分)'
            for m in matches))
        for match in matches:
            point=self._card_click(match.candidate)
            core.log.info('点击未选中的 %s（%s）：%s',match.candidate.name,match.candidate.category,point)
            if order is not None and self.retry_cursor and getattr(self.input,'background',False):
                def missing(index=match.candidate_index):
                    pending=self.analyzer.pending_selection(self.screen.grab(),order)
                    return pending is not None and index in pending
                try:
                    self.input.click(point,entry_check=missing)
                except CoffeeInputBusy as exc:
                    raise _SelectionInterrupted(order,'选料时输入忙，重新核对订单') from exc
            else:
                self.input.click(point)
        core.log.info('已发送点击，等待选中标记点亮。')

    def _confirm_selection(self,order,clicked):
        from screen import CaptureUnavailable,StaleFrame
        # Legacy callers can opt out of selection recovery.
        if self.retry_cursor is None:
            return super()._confirm_selection(order,clicked)
        # A missed click still needs two full live readings before any retry.
        timeout=min(.35,self.config.marker_settings.click_confirm_timeout_seconds)
        def confirmed(matches):
            return self._wait_for_target_markers(matches,timeout,
                poll_interval_seconds=min(.05,self.config.poll_interval_seconds))

        try:
            if confirmed(order.target_matches):
                return True
        except (StaleFrame,CaptureUnavailable):
            pass

        def read():
            try:
                return self.analyzer.pending_selection(self.screen.grab(),order)
            except (StaleFrame,CaptureUnavailable):
                return None

        def stable():
            last=None
            for _ in range(8):
                current=read()
                if current is not None and current==last:
                    return current
                last=current
                if self.screen.stop.wait(.065):
                    raise core.AbortRequested('已停止咖啡工坊')
            raise _SelectionInterrupted(order,'未能确认同一订单和材料选中状态')

        names='、'.join(m.candidate.name for m in clicked)
        core.log.info('制作复核 · 等待选中标记超时，核对%s',names)
        pending=stable()
        eligible={m.candidate_index for m in clicked} & pending
        for attempt in (1,2):
            if not eligible:break
            if attempt==2:
                # Give a delayed release time to land, then require two new frames.
                if self.screen.stop.wait(.18):
                    raise core.AbortRequested('已停止咖啡工坊')
                pending=stable()
                eligible.intersection_update(pending)
            for match in clicked:
                index=match.candidate_index
                if index not in eligible:continue
                def still_missing(index=index,before=pending):
                    current=read()
                    return current is not None and index in current and current<=before
                core.log.info('制作复核 · %s 仍未选中，第 %d/2 次补点',match.candidate.name,attempt)
                try:
                    sent=self.input.click(self._card_click(match.candidate),entry_check=still_missing,
                                          retry_check=still_missing if self.retry_cursor else None)
                except CoffeeInputBusy as exc:
                    core.log.info('点击复核 · %s',exc)
                    raise _SelectionInterrupted(order,f'{match.candidate.name} 补点未按下，输入忙或目标被遮挡') from exc
                if sent is False:
                    # Ambiguous press or a changed screen. Only observe this item now.
                    eligible.discard(index)
                else:
                    try:
                        if confirmed((match,)):
                            eligible.discard(index)
                    except (StaleFrame,CaptureUnavailable):
                        pass
                # Never make an already selected item eligible again, even if it fades.
                pending=stable()
                eligible.intersection_update(pending)
        if pending:
            missing='、'.join(m.candidate.name for m in order.target_matches if m.candidate_index in pending)
            raise _SelectionInterrupted(order,f'仍未选中{missing}')
        core.log.info('制作复核 · 已确认%s，进入下一步',names)
        return True


def click720(bridge,x,y,**options):
    w,h = bridge.config.baseline
    return bridge.click((round(x*w/1280),round(y*h/720)),**options)



class CafePageTimeout(core.BotError):
    """No verified destination by the end of the page wait."""


class CafeHubBlocked(core.BotError):
    """The optional daily cafe detour stayed on its free navigation page."""


class CafePeakUnavailable(core.BotError):
    """A verified menu persisted before any order or payment."""
    final=True


class CafeDailyBlocked(core.BotError):
    """A daily cafe result that this live run cannot safely continue."""
    final=True


def peak_blocked_menu(g):
    # An undimmed workshop header distinguishes a disabled button from a modal.
    return service_screen(g)=='daily' or disabled_peak(g)


def disabled_peak(g):
    return visible(g,'cafe') and visible(g,'peak') and visible(g,'peak_start',dimmed=True)


class LeisureLedgerError(RuntimeError):
    """Never retry a debit or resume on a failed journal write."""
    final=True


@contextmanager
def leisure_charge(ledger,amount,*,protect_receipt=False):
    """The body must return normally only after verifying the actual receipt."""
    if ledger is None and not protect_receipt:
        yield
        return
    if ledger is not None:
        try:
            ledger.reserve('leisure',amount)
        except Exception as exc:
            raise LeisureLedgerError(f'空闲行程预扣失败，队列已停止 · {exc}') from exc
    try:
        yield
        if ledger is not None:ledger.commit('leisure',amount)
    except Exception as exc:
        raise LeisureLedgerError(f'空闲行程账单待核对，禁止重复领取 · {exc}') from exc


def round_checkpoint(ledger,number,*,vine_loss=False):
    if ledger is None:return
    try:
        step=f'完成第{number}局'
        if vine_loss:ledger.checkpoint(step,vine_loss=True)
        else:ledger.checkpoint(step)
    except Exception as exc:
        raise LeisureLedgerError(f'队列局数记录失败，已停止 · {exc}') from exc


COFFEE_ESTIMATE=20
ACTIVITY_CAP=30


@dataclass(frozen=True)
class Plan:
    mode: str
    rounds: int | None  # None for balance-driven runs. Keep explicit CLI limits.
    budget: int | str  # BY_BALANCE for manual/queue claims, 0 disables claims.
    daily_activity: bool=False
    retry_cursor: bool=False
    reserve: int=0
    quick_finish: bool=False

    def __post_init__(self):
        if type(self.reserve)!=int or self.reserve<0:
            raise ValueError('保留体力超出范围')
        if self.daily_activity and ((self.mode,self.rounds,self.reserve)!=('peak',1,0)
                or self.budget not in (10,ACTIVITY_CAP)):
            raise ValueError(f'城中漫游只允许一局峰值营业，最多 {ACTIVITY_CAP} 点')
        valid_budget=(type(self.budget)==int and self.budget>=0) or (self.budget==BY_BALANCE and self.rounds is None)
        if (self.mode not in ('daily','peak') or not valid_budget
                or self.rounds is not None and (type(self.rounds)!=int or self.rounds<1 or self.budget==1)):
            raise ValueError('营业设置超出范围')


@dataclass(frozen=True)
class Bill:
    balance: int
    count: int
    maximum: int
    cost: int
    coins: int
    adjustable: bool


def digits(v,img,rect):
    tokens = v.words(img,*rect,.85,4)
    return tokens[0][0] if len(tokens)==1 else ''


def fraction(text):
    m = re.fullmatch(r'(\d{1,3})/(\d{1,3})',text)
    if not m:
        return None
    a,b = map(int,m.groups())
    if b==0 or a>b:
        return None
    return a,b


def _leisure_marker(g,key,region):
    x,y,r,b=region
    patch=T[key]
    h,w=patch.shape
    roi=g[y:b,x:r]
    if roi.shape[0]<h or roi.shape[1]<w:return None
    scores=cv2.matchTemplate(roi,patch,cv2.TM_CCOEFF_NORMED)
    _,peak,_,(i,j)=cv2.minMaxLoc(scores)
    if peak<.85 or roi[j:j+h,i:i+w].std()<max(4,.43*patch.std()):return None
    # Multiple separate matches mean the selected number could belong to another counter.
    scores[max(0,j-h//2):j+h//2+1,max(0,i-w//2):i+w//2+1]=0
    if scores.max()>=.85:return False
    return x+i,y+j


def _leisure_counter(text):
    # The denominator is the regeneration limit, not an upper bound on
    # inventory. Reject clipped or padded readings before converting to int.
    if not isinstance(text,str):return None
    m=re.fullmatch(r'(0|[1-9][0-9]*)\s*[/／]\s*([1-9][0-9]*)',text.strip())
    if m:return int(m[1]),int(m[2])


def _leisure_anchored(v,img,menu=False):
    # Menu and reward screens place the same counter at different offsets.
    # Never include the left ticket in OCR: its edge can add a leading "1"
    # to BOTH readings of an above-cap value.
    g=gray720(img)
    icon=_leisure_marker(g,'leisure',(1020,12,1195,66))
    plus=_leisure_marker(g,'plus',(1100,15,1270,65))
    if icon is False or plus is False:return True,None
    if icon is None or plus is None:return False,None
    info=_leisure_marker(g,'info',(975,12,1100,64))
    if info is False or (info and (not 28<=icon[0]-info[0]<=50 or abs(info[1]-icon[1])>9)):
        return True,None
    if not 65<=plus[0]-icon[0]<=135 or abs(plus[1]-icon[1])>12:return True,None
    h,w=T['leisure'].shape
    left,top,right=icon[0]+w-1,icon[1],plus[0]
    # Keep the first digit intact. On the 720p HUD it touches the last
    # column of the ticket's template, especially in a two-digit balance.
    crops=((2,4.),(0,3.5),(-2,4.))
    expected=None
    if right+T['plus'].shape[1]>1208:
        if menu:return True,None
        # A separate glyph beside the amount must be the add button. With
        # a mistaken X, keep the stronger three-crop settlement check.
        rows=v.words(img,1128,26,1247,54,.85,4)
        if len(rows)>1:
            if len(rows)!=2 or rows[1][0] not in ('X','+','＋'):return True,None
            ph,pw=T['plus'].shape
            if abs(rows[1][1]-right-pw/2)>4 or abs(rows[1][2]-plus[1]-ph/2)>4:return True,None
            if abs(rows[0][1]-(left+right)/2)>10 or abs(rows[0][2]-top-h/2)>8:return True,None
            if rows[1][0]=='X':
                expected=_leisure_counter(rows[0][0])
                if expected is None:return True,None
    pair=None
    for inset,scale in crops:
        rows=v.words(img,left,top+inset,right,top+h-inset,.85,scale)
        if len(rows)>1:return True,None
        reading=_leisure_counter(rows[0][0]) if rows else None
        if expected and reading!=expected:return True,None
        if reading is None:continue
        if pair and reading!=pair:return True,None
        if pair and not expected:return True,pair[0]
        pair=reading
    return True,expected[0] if expected else None


def balance(v,img,menu=False):
    if isinstance(img,np.ndarray) and img.shape[:2]==(720,1280):
        anchored,amount=_leisure_anchored(v,img,menu)
        if anchored:return amount
    # Only this field is variable-width. Do not relax share/round fractions.
    rect=(1080,23,1150,56) if menu else (1150,26,1225,54)
    # Try the wide crop first. A clipped 1050/1250 can still look like 050/125.
    x,y,r,b=rect
    counter=_leisure_counter
    tokens=v.words(img,x-22,y,r+22,b,.85,4)
    if not tokens:
        pair=counter(digits(v,img,rect))
        if pair and pair[0]>pair[1]:
            fresh=v.words(img,x-22,y,r+22,b,.85,3)
            if len(fresh)!=1 or counter(fresh[0][0])!=pair:return None
    else:
        # On the hero and reward screens OCR can merge the add button into
        # the wide crop ("59/300+"). Never strip arbitrary surrounding text.
        text=tokens[0][0]
        if not isinstance(text,str):return None
        separate=len(tokens)==2 and tokens[1][0] in ('+','＋')
        if len(tokens)>1 and not separate:return None
        if separate or text.rstrip().endswith(('+','＋')):
            pair=counter(text if separate else text.rstrip()[:-1])
            if not pair or pair!=counter(digits(v,img,rect)):return None
        else:
            pair=counter(text)
            # As with the anchored path, require two matching reads before
            # accepting overflow. A clipped leading digit must not pass.
            if pair and pair[0]>pair[1] and counter(digits(v,img,rect))!=pair:return None
    return pair[0] if pair else None


def ticket_cost(v,img,g,start,end):
    """Locate the ticket before reading digits on either reward layout."""
    _,q,_,(x,_) = cv2.minMaxLoc(cv2.matchTemplate(g[610:640,start:end],T['ticket'],cv2.TM_CCOEFF_NORMED))
    if q<.81:return None
    left = start+x+16
    cost = digits(v,img,(left,610,left+39,639))
    if not cost and hasattr(v,'read_digits'):
        # The ticket anchors the full cost field. Still require both independent
        # checks below, against the share count and the displayed silver.
        cost=v.read_digits(img[617:633,left+2:left+37])
    return cost if isinstance(cost,str) else ''


def bill(v,img,mode):
    g = gray720(img)
    if screen_name(g)!='claim' or not visible(g,'fee',.76,(803,607,885,640)):
        return None
    cost=ticket_cost(v,img,g,847,920)
    if not cost:return None
    money = balance(v,img)
    parts = fraction(digits(v,img,(585,388,692,415)))
    coins = digits(v,img,(590,481,689,505))
    if (money is None or not parts or not re.fullmatch(r'[1-9]\d{0,2}',cost)
            or not re.fullmatch(r'[1-9]\d{2,6}',coins)):
        return None
    n,limit = parts
    cost,coins = int(cost),int(coins)
    if not n or coins!=cost*1000:
        return None
    if mode=='daily':
        if (n,limit,cost)!=(1,1,20):
            return None
    elif cost!=n*2:
        return None
    return Bill(money,n,limit,cost,coins,visible(g,'minus',.78))


# Source screen, label and button center in the 720p view.
_MENU_ACTIONS={
    'exit_failure':('failed','营业失败 · 退出',(470,659)),
    'exit_receipt':('receipt','上局已领奖 · 退出',(470,659)),
    'to_daily':('peak','日常营业',(118,82)),
    'to_peak':('daily','峰值营业',(278,82)),
    'last_lesson':('daily','理论与实践',(131,592)),
}


def order_progressed(previous,current):
    """Allow a verified completion, a new step or a different order, never a retry loop."""
    if current.step.name!=previous.step.name:return True
    if not current.target_matches:return False
    old={m.slot_index:m.candidate_index for m in previous.target_matches}
    new={m.slot_index:m.candidate_index for m in current.target_matches}
    if new==old:
        return all(current.marker_states[i] for i in new.values())
    # On a row change the same bean can survive for a few frames before the
    # new cup appears. wait() requires two identical readings to accept it.
    if current.step.name=='step1' and old and old.items()<new.items():
        return all(i in new.values() for i,on in enumerate(current.marker_states) if on)
    # A single missing icon during a transition does not identify a new order.
    return not any(current.marker_states) and any(new[i]!=old[i] for i in new.keys() & old.keys())


class _QuickFinishReady(Exception):
    """Interrupt brewing before clicking any ingredients of the next order."""


def coffee_revenue(reader,frame):
    # The banknote icon left of the number can itself be read as a zero.
    words=reader.words(color720(frame),1184,22,1253,59,.85,2)
    scores=[int(t) for t,x,y in words if x>1202 and re.fullmatch(r'[1-9][0-9]{1,3}',t)]
    return scores[0] if len(scores)==1 else None


PAUSE_SCALES=(1.0,1.5,2.5,3.0)
# Shape-confusable reads such as 继 -> 维 must not fail an otherwise proven page.
OCR_FUZZY=.75


def fuzzy_word(text,target,ratio=OCR_FUZZY):
    return len(text)==len(target) and difflib.SequenceMatcher(None,text,target).ratio()>=ratio


def coffee_pause_exit(reader,frame):
    img=color720(frame)
    # A single fixed upscale can read 继 as 维 and would reject a valid page.
    if not any(len(title)==1 and fuzzy_word(title[0][0],'暂停中',.6)
               for title in (reader.words(img,24,20,211,110,.83,s) for s in PAUSE_SCALES)):
        return None
    # 继续制作 still separates this page from other 暂停中 pages that also offer
    # 退出经营. Match it fuzzily, or the 继 -> 维 misread rejects a real pause.
    for scale in PAUSE_SCALES:
        buttons=reader.words(img,79,566,226,681,.83,scale)
        if not any(fuzzy_word(t,'继续制作') and 580<=y<=611 for t,x,y in buttons):continue
        hit=next(((x,y) for t,x,y in buttons
                  if fuzzy_word(t,'退出经营') and 103<=x<=150 and 642<=y<=670),None)
        if hit:return hit
    return None


def coffee_end_confirm(reader,frame):
    words=reader.words(color720(frame),385,244,889,461,.83,2)
    if len(words)!=4:return None
    if not any(t=='结束经营' and 262<=y<=291 for t,x,y in words):return None
    if not any(t.rstrip('?？')=='是否结束当前的日常营业关卡' and 335<=y<=369 for t,x,y in words):return None
    if not any(t=='取消' and 493<=x<=556 and 411<=y<=441 for t,x,y in words):return None
    return next(((x,y) for t,x,y in words
                 if t=='确认' and 725<=x<=783 and 411<=y<=441),None)


class CoffeeOrders:
    """Count a delivery once on return from brewing, never on a click or an attempted round."""
    def __init__(self,task):
        self.task=task
        self.pending=False
        self.revenue=self.delivered=0

    def observe(self,step,frame):
        from screen import CaptureUnavailable,StaleFrame
        if step in ('step2','step3','step4'):
            self.pending=True
            return
        if step!='step1' or not self.pending:return
        self.pending=False
        task=self.task
        try:
            score=coffee_revenue(task.v,frame)
            task.pause(.07)
            fresh=task.bridge.grab()
            if selection_page(gray720(fresh))!='step1':return
            current=coffee_revenue(task.v,fresh)
            # Step1 can fade in a frame ahead of the new total.
            if (score is None or score<=self.revenue) and current and current>self.revenue:
                score=current
                task.pause(.07)
                fresh=task.bridge.grab()
                if selection_page(gray720(fresh))!='step1':return
                current=coffee_revenue(task.v,fresh)
            if score is None or score<=self.revenue or current!=score:
                task.report('快速结算 · 未核实本单营收增长，未计入交付数')
                return
        except (CaptureUnavailable,StaleFrame):
            return
        self.revenue=score
        self.delivered+=1
        task.report(f'快速结算 · 已交付 {self.delivered}/5 单，营业额 {score} PT')
        if self.delivered>=5:
            raise _QuickFinishReady(score)


class Affairs:
    """Advance only after verifying the destination of each input."""
    def __init__(self,bridge,bot,report,plan,reader,*,capture_hud=None):
        self.plan = plan
        self.quick_verified=False
        self.v = reader
        self.spent = self.done = self.coins = self.failures = 0
        self.consecutive_failures=0
        self.bridge = bridge
        self._window=(getattr(bridge,'h',None),getattr(bridge,'owner',None))
        self._uid=''
        self.bot = bot
        self.report = report
        self.last_frame=None
        self._capture_hud=capture_hud

    def hud_frame(self):
        # The recipe matcher needs 2730x1536. Enlarging a bill to that size
        # before returning to 720p can erase the "1" in a balance like 81/300.
        # A legacy screen provider has only grab(), already at recipe scale.
        return self._capture_hud() if self._capture_hud is not None else self.bridge.grab()

    def order_frame(self,frame):
        if self._capture_hud is None:return frame
        cfg=self.bridge.config
        return core.normalize_frame(frame,cfg.baseline,cfg.aspect_tolerance)

    @property
    def manual(self):
        return self.plan is not None and not self.plan.daily_activity

    def wait(self,allowed,timeout,reason,allow_session=False,*,starting=False,stalled=None):
        from screen import CaptureUnavailable,StaleFrame
        start = time.monotonic()
        deadline = start+timeout
        last = None
        while time.monotonic()<deadline:
            try:
                frame = self.hud_frame()
            except (StaleFrame,CaptureUnavailable):
                last = None
                self.pause(.15)
                continue
            self.last_frame = color720(frame)
            g = gray720(self.last_frame)
            name,point = cafe_entry(g,self.v)
            if not name:name = service_screen(g,self.v)
            if (not name and self.plan and self.plan.mode=='peak'
                    and ('peak' in allowed or starting) and disabled_peak(g)):
                if last==('disabled_peak',None) and time.monotonic()-start>=1.:
                    raise CafePeakUnavailable('峰值营业的开始按钮不可用')
                last=('disabled_peak',None)
                self.pause(.15)
                continue
            if name=='settling' and 'skip_pending' in allowed:
                point=coffee_skip_prompt(frame,g,self.v)
                if point:name='skip_pending'
            if not name and 'approach' in allowed:
                point = counter_position(g)
                if point:name = 'approach'
            if not name and allowed.intersection(('world','game_menu','city')):
                from vine_entry import menu_target,affairs_target,world
                if 'game_menu' in allowed:
                    point = menu_target(g,self.v)
                    if point:name = 'game_menu'
                if not name and 'city' in allowed:
                    point = affairs_target(g,self.v)
                    if point:name = 'city'
                if not name and 'world' in allowed and not visible(g,'counter',.78):
                    # After leaving the hotel the shortcut bar can be folded.
                    from daily_vision import world_key
                    if world(g) or (not active(g) and all(world_key(g,k) for k in ('mini_alt','mini_tab','mini_h'))):
                        name = 'world'
            if not name and allow_session:
                order_frame=self.order_frame(frame)
                obs = self.bot.analyzer.analyze(order_frame)
                if obs.step:
                    name = 'playing'
                    # Two different steps across a transition do not confirm an order.
                    point=getattr(obs.step,'name',obs.step)
                    if isinstance(obs,core.Observation) and obs.step.action=='match_and_advance':
                        if obs.missing_required_categories() or (stalled is not None and not order_progressed(stalled,obs)):
                            last=None
                            self.pause(.08)
                            continue
                        point=(point,obs.clicks,obs.marker_states)
                elif self.plan is None and self.bot.analyzer.detect_entry(order_frame).is_menu:
                    name = 'menu'
            if not name and 'return_ui' in allowed:
                from return_navigation import available
                if available(frame,reader=self.v):name='return_ui'
            # A floating sign moves as the camera settles. The menu buttons must stay put.
            observed = (name,None if name=='approach' else point)
            # Keep the full loading timeout, but fail early on a persistent source menu.
            if starting and name in ('daily','peak') and observed==last and time.monotonic()-start>=4:
                if self.plan and self.plan.daily_activity and name=='peak':
                    raise CafePeakUnavailable('峰值营业未能开始')
                raise core.BotError('仍停在营业菜单，请检查「开始制作」是否可用，未计入局数')
            stable=observed==last
            if name=='skip_pending' and last and last[0]==name:
                from vine_entry import same_entry
                stable=same_entry(last[1],point)
            if name in allowed and stable:
                if name=='playing' and self.manual:
                    if isinstance(obs,core.Observation) and obs.step.action=='match_and_advance':
                        targets={m.candidate_index for m in obs.target_matches}
                        lit={i for i,on in enumerate(obs.marker_states) if on}
                        if lit-targets:
                            def names(indices):
                                return '、'.join(obs.step.candidates[i].name for i in sorted(indices)) or '无'
                            core.log.warning('制作复核 · %s · 订单需要 %s · 面板已选 %s',
                                             obs.step.title,names(targets),names(lit))
                            raise core.BotError('已选材料与当前订单不符，请取消多选的材料后再接手')
                    title=obs.step if isinstance(obs.step,str) else obs.step.title
                    self.report(f'制作复核 · 已确认{title}')
                self.entry_point = point
                return name,frame
            last = observed
            self.pause(.15 if name in ('world','approach','counter') else .065)
        raise CafePageTimeout(reason)

    def pause(self,delay):
        if self.bridge.stop.wait(delay):
            raise core.AbortRequested('已停止咖啡工坊')

    def check_window(self):
        bridge=self.bridge
        if (getattr(bridge,'h',None),getattr(bridge,'owner',None))!=self._window:
            raise core.AbortRequested('咖啡工坊窗口发生变化，未继续操作')
        # Bridge.check also checks the live HWND/PID, F8 and the original deadline.
        bridge.check()

    def check_account(self,img):
        from account_vision import read_uid
        uid=read_uid(img,self.v)
        if uid:
            if self._uid and self._uid!=uid:
                raise core.AbortRequested('咖啡工坊账号发生变化，未继续操作')
            self._uid=uid

    def require_daily_ready(self):
        """Keep the original window, permission and pending-ledger guards."""
        ledger=getattr(self,'ledger',None)
        if ledger is not None and getattr(ledger,'pending',None) is not None:
            raise CafeDailyBlocked('日常账单待核对，未领取或跳过咖啡奖励')
        self.check_window()
        h=(self._window or (None,None))[0]
        if isinstance(h,int) and h:
            from screen import read_only
            if read_only(h):
                raise core.AbortRequested('游戏权限发生变化，未继续操作')

    def rescan_after_pause(self,backoff,reason):
        from screen import read_only
        self.check_window()
        delay=backoff.next(reason,task='coffee')
        self.report(backoff.describe('咖啡工坊',delay,reason))
        with backoff.waiting():
            self.pause(delay)
            self.check_window()
            if isinstance(self._window[0],int) and read_only(self._window[0]):
                raise core.AbortRequested('游戏权限发生变化，未继续操作')

    def wait_progress(self,allowed,timeout,reason,*args,**kwargs):
        """Keep the original phase, order and input limits while waiting for new evidence."""
        backoff=PauseBackoff()
        while True:
            try:
                result=self.wait(allowed,timeout,reason,*args,**kwargs)
            except CafePageTimeout:
                if ('return_ui' in allowed and self.last_frame is not None
                        and service_screen(gray720(self.last_frame))=='settling'):
                    raise core.AbortRequested('咖啡入口已有未核对的结算弹窗，请手动确认')
                if self.last_frame is not None and self.v is not None:
                    self.check_account(color720(self.last_frame))
                self.rescan_after_pause(backoff,reason)
                timeout=min(timeout,2.5)
                continue
            if self._uid and result[1] is not None:self.check_account(color720(result[1]))
            return result

    def entry_target(self,source):
        from vine_entry import menu_target,affairs_target
        frame=self.hud_frame()
        g=gray720(frame)
        if source in _MENU_ACTIONS:
            page,_,point=_MENU_ACTIONS[source]
            if service_screen(g)!=page:return None
            if source=='last_lesson' and (not visible(g,'last_row') or visible(g,'lesson')):
                return None
            return point
        if source in ('daily','peak'):
            if service_screen(g)!=source or (source=='daily' and not visible(g,'lesson')):
                return False
            if not self.bot.analyzer.detect_entry(self.order_frame(frame)).is_menu:
                return False
            if self.plan.budget:
                available=balance(self.v,color720(frame),menu=True)
                if available is None or available-self.plan.reserve<self.start_cost:return False
            return True
        if source=='game_menu':return menu_target(g,self.v)
        if source=='city':return affairs_target(g,self.v)
        if source=='counter':return service_screen(g,self.v)=='counter'
        name,point=cafe_entry(g,self.v)
        if name==source:return point

    def click_entry(self,source,label,point,retry=False):
        from vine_entry import same_entry
        options={}
        if self.plan:
            def still_here():
                return same_entry(self.entry_target(source),point)
            announced=False
            def recheck():
                nonlocal announced
                if not announced:
                    self.report(f'入口复核 · 「{label}」等待输入空闲，同时复核当前画面')
                    announced=True
                return still_here()
            options['entry_check']=recheck
            if retry and self.plan.retry_cursor:
                options['retry_check']=still_here
        action='补点' if retry else '首次点击'
        if source in ('daily','peak'):
            # The engine's start button uses its own baseline, not 720p.
            self.report(f'入口复核 · {label} · {action}，等待制作画面')
            sent=self.bridge.click(self.bridge.config.entry.click,**options)
        else:
            x,y=point
            if retry and source=='game_menu':
                # Aim at the middle of the verified 城中动向 tile on retry.
                x,y=x-38,y-17
            self.report(f'入口复核 · {label} · {action} ({x}, {y}) · 720p')
            sent=click720(self.bridge,x,y,**options)
        if sent is False:
            self.report(f'入口复核 · 「{label}」仅检查下一页，不再点击')
            return False

    def menu_action(self,source):
        from vine_entry import activate_entry
        _,label,point=_MENU_ACTIONS[source]
        activate_entry(label,point,lambda:self.entry_target(source),
                       lambda p:self.click_entry(source,label,p),self.pause,self.report,
                       retry=lambda p:self.click_entry(source,label,p,retry=True))

    def enter(self):
        from vine_entry import Approach,activate_entry
        allowed={'world','game_menu','city','affairs','map','approach','counter',
                 'daily','peak','menu','playing','claim','receipt','failed'}
        if self.manual or (self.plan is not None and self.plan.daily_activity):
            allowed.update(('score','failed_score','skip_pending'))
        stage,frame=self.wait_progress(allowed | {'return_ui'},30 if self.manual else 8,
                              '未确认咖啡工坊进度，请检查游戏画面或弹窗',True)
        if stage=='return_ui':
            from return_navigation import recover
            def click(point,check):
                return click720(self.bridge,*point,entry_check=check)
            recover(self.hud_frame,click,lambda:self.bridge.interact('menu'),self.pause,self.report,reader=self.v)
            stage,frame=self.wait({'world','game_menu'},8,'返回后未确认咖啡工坊起点')
        if self.manual:
            # A settlement already present on entry may predate this queue or a crash.
            # Only the handoff that just completed a game may abandon its last reward.
            if getattr(self,'ledger',None) is not None and stage in ('score','claim','skip_pending'):
                raise LeisureLedgerError('咖啡入口已有未核对的结算，请处理后继续队列，未领取或跳过')
            self.report('中途接手 · '+{
                'world':'大世界','game_menu':'游戏菜单','city':'城中动向','affairs':'万能事务',
                'map':'工坊地图','approach':'前往柜台','counter':'柜台','daily':'日常营业',
                'peak':'峰值营业','menu':'营业菜单','playing':'继续当前订单，本局计入计划','claim':'待领奖结算',
                'receipt':'已领奖结算','failed':'营业失败','failed_score':'营业失败评分',
                'skip_pending':'跳过奖励确认','score':'营业评分',
            }[stage])
        if stage=='world':
            self.report('大世界 · 打开游戏菜单')
            self.bridge.interact('menu')
            self.pause(.4)
            stage,frame = self.wait({'game_menu'},8,'未找到游戏菜单中的城中动向')
        arrival = {'approach','counter','daily','peak'}
        for source,label,destination in (
                ('game_menu','城中动向',{'city'}),
                ('city','万能事务',{'affairs'}),
                ('affairs','咖啡工坊',{'map','counter','daily','peak'}),
                ('map','快速移动到柜台',arrival)):
            if stage!=source:
                continue
            if not self.entry_point:
                raise core.BotError(f'未确认「{label}」入口')
            self.report(f'咖啡工坊 · {label}')
            activate_entry(label,self.entry_point,lambda:self.entry_target(source),
                           lambda p:self.click_entry(source,label,p),self.pause,self.report,
                           retry=lambda p:self.click_entry(source,label,p,retry=True))
            if source=='map':
                stage,frame = self.wait(arrival,40,'请面向咖啡工坊柜台，等待 F 提示')
            else:
                try:
                    stage,frame = self.wait(destination,12,f'未确认「{label}」已打开，请检查游戏是否响应')
                except CafePageTimeout as exc:
                    if source=='city' and self.plan and self.plan.daily_activity:
                        from vine_entry import same_entry
                        first=self.entry_target(source)
                        self.pause(.2)
                        if first and same_entry(first,self.entry_point) and same_entry(first,self.entry_target(source)):
                            raise CafeHubBlocked('万能事务入口无响应') from exc
                    raise
            self.report(f'入口复核 · 已通过「{label}」')
        walk=Approach(stall_limit=4)
        while stage=='approach':
            if not walk.advance(self.entry_point):
                raise core.BotError('未出现 F 咖啡工坊提示，已停止前进')
            self.report(f'入口复核 · 走近柜台，第 {walk.steps} 步 · 标记 {self.entry_point}')
            self.bridge.interact('near')
            self.pause(.35)
            stage,frame = self.wait(arrival,4,'未找到柜台标记，已停止前进')
        return self.open_service(stage,frame)

    def result_click(self,action,point):
        """Only these navigation targets can be retried. Never retry a debit."""
        from screen import CaptureUnavailable,StaleFrame
        from vine_entry import same_entry
        label={'score':'评分页空白处','replay':'重新挑战','skip_exit':'跳过并退出','skip_pending':'跳过奖励确认'}[action]
        if action!='score' and (not self.manual or self.plan.budget):
            raise core.BotError('跳过奖励与当前设置冲突，未操作')

        def target():
            frame=self.hud_frame()
            g=gray720(frame)
            if action=='score':
                # Blank space above the button row, away from replay and claim.
                if service_screen(g) in ('score','failed_score'):return (640,554)
            elif action=='replay':
                if service_screen(g)=='claim' and visible(g,'retry',.82,(548,630,742,693)):
                    return (640,659)
            elif action=='skip_exit':
                if can_skip_exit(g):return (414,659)
            else:
                return coffee_skip_prompt(frame,g,self.v)

        def unchanged():
            return same_entry(target(),point)

        # The caller already saw the source on two frames. Check again just
        # before input, including OCR of the confirmation and its button.
        for _ in range(3):
            try:
                current=target()
                break
            except (StaleFrame,CaptureUnavailable):
                self.pause(.10)
        else:
            raise core.BotError(f'「{label}」画面未刷新，未操作')
        if not same_entry(current,point):
            if action=='score':return  # Some score screens close automatically.
            raise core.BotError(f'「{label}」已变化，未操作')
        self.report(f'制作复核 · {label} · 首次点击')
        with UiOperation('coffee',action,'prompt_verified',getattr(self.bridge,'last_background',None)) as op:
            with op.gesture():
                sent=click720(self.bridge,*current,entry_check=unchanged,settlement=True)
            if not op.dispatched:op.dispatch('not_sent' if sent is False else 'unknown')
            # Daily activity can lose the same score dismissal in either input
            # mode. Only the verified blank space may be retried for this job.
            if sent is False or not (self.manual or action=='score' and self.plan is not None
                                     and self.plan.daily_activity):return
            # Recheck within the capture backend's 1.6 s still-frame limit.
            for _ in range(3):
                self.pause(.30)
                try:
                    if not unchanged():
                        op.finish('page_changed')
                        return
                except (StaleFrame,CaptureUnavailable):
                    op.finish('unavailable')
                    return
            op.finish('no_response')
        self.report(f'制作复核 · {label}仍在原位，补点一次')
        with UiOperation('coffee',action,'button_retry',getattr(self.bridge,'last_background',None),
                         retry_of=op.op_id) as retry, retry.gesture():
            sent=click720(self.bridge,*current,entry_check=unchanged,settlement=True,
                          retry_check=unchanged if self.plan.retry_cursor else None)
            if not retry.dispatched:retry.dispatch('not_sent' if sent is False else 'unknown')

    def continue_score(self):
        self.result_click('score',(640,554))
        return self.wait_progress({'claim','receipt','failed'},15,'已确认营业评分，未进入奖励页，未操作奖励')

    def skip_and_exit(self,stage):
        """Leave an unclaimed result. Never use the reward or replay buttons."""
        if not self.manual or self.plan.budget:
            raise core.BotError('跳过奖励与当前设置冲突，请手动确认')
        destinations={'daily','peak','counter'}
        if stage=='claim':
            self.report('入口复核 · 不领奖，跳过并退出')
            self.result_click('skip_exit',(414,659))
            stage,frame=self.wait(destinations|{'skip_pending'},15,'未确认跳过并退出，已停止操作')
            if stage!='skip_pending':return stage,frame
        self.result_click('skip_pending',self.entry_point)
        return self.wait(destinations|{'playing'},30,'未确认跳过奖励后的页面，已停止操作',True)

    def open_service(self,stage,frame):
        from vine_entry import activate_entry
        if (self.plan is not None and self.plan.daily_activity
                and stage in ('score','failed_score','claim','receipt','failed','skip_pending')):
            # Daily activity never advances or discards an unverified result here.
            # run() decides whether this live run owns the peak attempt.
            return stage
        if stage in ('score','failed_score'):
            stage,frame=self.continue_score()
        if stage=='failed' and not self.manual:
            raise core.BotError('咖啡营业失败，已保留结算页，未领取奖励')
        if self.manual and stage in ('failed','receipt'):
            self.menu_action('exit_failure' if stage=='failed' else 'exit_receipt')
            self.bot.analyzer.clear_recorded_order_row()
            stage,frame=self.wait({'daily','peak','counter'},15,'未确认退出结算后返回营业菜单')
            self.report('入口复核 · 已退出上局结算')
        elif self.manual and (stage=='skip_pending' or (stage=='claim' and not self.plan.budget)):
            if stage=='claim' and not can_skip_exit(gray720(frame)):
                return stage
            self.bot.analyzer.clear_recorded_order_row()
            stage,frame=self.skip_and_exit(stage)
        if stage=='counter':
            self.report('入口复核 · 已确认 F 咖啡工坊，按 F 进入')
            activate_entry(f'{interaction_label()} 咖啡工坊',True,lambda:self.entry_target('counter'),
                           lambda _:self.bridge.interact(),self.pause,self.report)
            stage,frame = self.wait({'daily','peak'},12,'未打开咖啡工坊菜单')
            self.report('入口复核 · 已打开咖啡工坊营业菜单')
        if self.plan is None:
            if stage in ('daily','peak','menu'):
                self.report('只制作 · 沿用当前营业模式')
                self.bot._enter_from_menu()
            return stage
        return self.start_menu(stage,frame)

    def start_menu(self,stage,frame):
        self.quick_verified=False
        if stage not in ('daily','peak'):
            return stage
        if stage!=self.plan.mode:
            self.menu_action('to_'+self.plan.mode)
            try:
                stage,frame = self.wait({self.plan.mode},6,'未能切换营业模式')
            except CafePageTimeout as exc:
                if self.plan.mode=='peak' and peak_blocked_menu(gray720(self.hud_frame())):
                    self.pause(.2)
                    if peak_blocked_menu(gray720(self.hud_frame())):
                        raise CafePeakUnavailable('峰值营业未解锁或入口无响应') from exc
                raise
        if stage=='daily' and not visible(gray720(frame),'lesson'):
            if not visible(gray720(frame),'last_row'):
                raise core.BotError('没有找到末关「理论与实践」')
            self.menu_action('last_lesson')
            self.pause(.55)
            stage,frame = self.wait({'daily'},5,'未能切换日常关卡')
        if stage=='daily' and not visible(gray720(frame),'lesson'):
            raise core.BotError('未确认选中「理论与实践」')
        if self.plan.budget:
            available = balance(self.v,color720(frame),menu=True)
            if self.plan.daily_activity and (available is None or available<10):
                self.report('空闲行程不足 10 点或余额不清楚，跳过咖啡')
                return 'insufficient'
            if available is not None and self.plan.rounds is None and available-self.plan.reserve<self.start_cost:
                self.report(f'剩余 {available} 点，保留 {self.plan.reserve} 点后不足预计消耗 {self.start_cost} 点，停止制作')
                return 'insufficient'
            if available is None or available-self.plan.reserve < self.minimum:
                raise core.BotError('空闲行程不足或余额无法识别，未开局')
        if not self.bot.analyzer.detect_entry(self.order_frame(frame)).is_menu:
            if self.plan.daily_activity and stage=='peak':
                self.pause(.25)
                fresh=self.hud_frame()
                if screen_name(gray720(fresh))=='peak' and not self.bot.analyzer.detect_entry(self.order_frame(fresh)).is_menu:
                    raise CafePeakUnavailable('峰值营业的开始按钮不可用')
            raise core.BotError('开始制作按钮未通过复核')
        self.report(('理论与实践' if stage=='daily' else '峰值营业')+' · 开始制作')
        from vine_entry import activate_entry
        label='开始制作'
        activate_entry(label,True,lambda:self.entry_target(stage),
                       lambda p:self.click_entry(stage,label,p),self.pause,self.report,
                       retry=lambda p:self.click_entry(stage,label,p,retry=True))
        self.wait({'playing'},self.bridge.config.wait_for_first_step_seconds,
                  '未确认进入咖啡制作，未计入局数',allow_session=True,starting=True)
        self.quick_verified=(stage=='daily' and self.manual and self.plan.quick_finish is True)
        self.report('入口复核 · 已进入咖啡制作')
        return stage

    @property
    def minimum(self):
        if self.plan.daily_activity:return 10
        return 20 if self.plan.mode=='daily' else 2

    @property
    def start_cost(self):
        # Two points is the price per share, not the cost of a peak run.
        return COFFEE_ESTIMATE if self.plan.rounds is None else self.minimum

    def read_bill(self,previous=None):
        from screen import CaptureUnavailable,StaleFrame
        backoff=PauseBackoff()
        last = None
        original=None
        deadline = time.monotonic()+5
        while True:
            if time.monotonic()>=deadline:
                self.rescan_after_pause(backoff,'未确认份数、银币与空闲行程消耗，仅核对原结算')
                deadline=time.monotonic()+2.5
                last=None
            try:
                frame = color720(self.hud_frame())
                current = bill(self.v,frame,self.plan.mode)
                if not current and screen_name(gray720(frame)) not in ('','claim','settling'):
                    raise LeisureLedgerError('咖啡结算页已变化，未继续操作')
            except (CaptureUnavailable,StaleFrame):
                current=None
            if current and previous is None:
                if original is None:
                    original=current
                    self.check_account(frame)
                elif current!=original:
                    raise LeisureLedgerError('咖啡结算账单已变化，未领取奖励')
            if current and current==last:
                self.check_account(frame)
                if previous is None or (current.maximum==previous.maximum
                        and current.count==previous.count-1 and current.balance==previous.balance):
                    return current
                if current!=previous:
                    raise LeisureLedgerError('份数调整后账单与预期不符，未领取奖励')
            last = current
            self.pause(.085)

    def collect(self):
        if not self.plan or not self.plan.budget:
            raise core.BotError('领取奖励已关闭')
        if self.plan.daily_activity:
            self.require_daily_ready()
        with UiOperation('coffee','bill','balance_check',getattr(self.bridge,'last_background',None)) as op:
            op.dispatch('read_only')
            charge=self.read_bill()
            op.finish('verified')
        if self.plan.daily_activity and (self.done or self.spent or charge.balance<10 or charge.cost<10):
            raise core.BotError('本轮已领取或峰值营业不足 10 点，未确认领取')
        allowed = charge.balance-self.plan.reserve
        if self.plan.budget!=BY_BALANCE:
            allowed=min(allowed,self.plan.budget-self.spent)
        while charge.cost>allowed:
            if (self.plan.mode!='peak' or not charge.adjustable or charge.count<2
                    or allowed<2 or charge.maximum>100):
                raise LeisureLedgerError('扣除保留体力后余额或剩余预算不足，已保留结算页')
            with UiOperation('coffee','multiplier','payment_verified',getattr(self.bridge,'last_background',None)) as op:
                with op.gesture():
                    sent=click720(self.bridge,530,350,entry_check=lambda: self.same_bill(charge))
                if not op.dispatched:op.dispatch('not_sent' if sent is False else 'unknown')
                self.pause(.22)
                charge=self.read_bill(charge)
                op.finish('verified')
        if self.plan.daily_activity and not (10<=charge.cost<=allowed and
                charge.cost==charge.count*2 and charge.coins==charge.cost*1000):
            raise core.BotError('补活跃份数、消耗与银币不符，未确认领取')
        self.report(f'领取 {charge.count} 份 · 消耗 {charge.cost} 空闲行程')
        ledger=getattr(self,'ledger',None)
        with leisure_charge(ledger,charge.cost,protect_receipt=True), \
                UiOperation('coffee','claim','payment_verified',getattr(self.bridge,'last_background',None)) as op:
            with op.gesture():
                after=self.pay_and_verify(charge)
            if not op.dispatched:op.dispatch('unknown')
            op.finish('receipt_confirmed')
        self.done += 1
        self.spent += charge.cost
        self.coins += charge.coins
        if self.manual:round_checkpoint(ledger,self.done)
        self.report(f'已核对 {charge.coins} 银币 · 空闲行程剩余 {after}')
        click720(self.bridge,469,660,entry_check=lambda: screen_name(gray720(self.hud_frame()))=='receipt')
        return after

    def same_bill(self,charge):
        return self.matches_bill(color720(self.hud_frame()),charge)

    def matches_bill(self,img,charge):
        self.check_account(img)
        if screen_name(gray720(img))!='claim':return False
        current=bill(self.v,img,self.plan.mode)
        if current and current!=charge:
            raise LeisureLedgerError('咖啡结算账单已变化，未继续操作')
        return current==charge

    def pay_and_verify(self,charge):
        from screen import CaptureUnavailable,StaleFrame
        self.check_window()
        prior=getattr(self.bridge,'payment_check',None)
        self.bridge.payment_check=lambda img:self.matches_bill(img,charge)
        try:
            click720(self.bridge,864,660,entry_check=lambda: self.same_bill(charge))
        finally:
            self.bridge.payment_check=prior
        # Never retry a debit. Require the receipt, actual reward and new balance.
        backoff=PauseBackoff()
        expires = time.monotonic()+9
        while True:
            if time.monotonic()>=expires:
                self.rescan_after_pause(backoff,'领取已请求，仅等候原账单回执，不重复付款')
                expires=time.monotonic()+2.5
            self.check_window()
            try:
                img = color720(self.hud_frame())
            except (CaptureUnavailable,StaleFrame):
                self.pause(.16)
                continue
            if self._uid:self.check_account(img)
            page=screen_name(gray720(img))
            if page=='receipt':
                coins = digits(self.v,img,(592,384,685,421))
                after = balance(self.v,img)
                if coins==str(charge.coins) and after==charge.balance-charge.cost:
                    return after
                if ((coins and coins!=str(charge.coins))
                        or after not in (None,charge.balance,charge.balance-charge.cost)):
                    raise LeisureLedgerError('回执金额与原账单不符，未重复领取')
            elif page=='claim':
                current=bill(self.v,img,self.plan.mode)
                if current and current!=charge:
                    raise LeisureLedgerError('领取账单已变化，未重复领取')
            elif page not in ('','settling') or selection_page(gray720(img)):
                raise LeisureLedgerError('咖啡结算页已离开，未重复领取')
            self.pause(.16)

    def replay(self,frame):
        """Continue only an unpaid plan with another round remaining."""
        g=gray720(frame)
        if (not self.manual or self.plan.budget or self.done>=self.plan.rounds
                or service_screen(g)!='claim' or not visible(g,'retry',.82,(548,630,742,693))):
            raise core.BotError('未确认中间的重新挑战按钮或剩余局数，已保留结算页')
        self.result_click('replay',(640,659))
        self.bot.analyzer.clear_recorded_order_row()
        destinations={'daily','peak','playing'}
        reason='未确认下一局开始，未领取奖励'
        stage,frame=self.wait(destinations|{'skip_pending'},35,reason,True)
        if stage=='skip_pending':
            self.result_click('skip_pending',self.entry_point)
            stage,frame=self.wait(destinations,35,reason,True)
        if stage!='playing':
            self.start_menu(stage,frame)

    def end_service(self,score):
        from screen import CaptureUnavailable,StaleFrame
        backoff=PauseBackoff()
        while True:
            try:
                frame=self.bridge.grab()
                break
            except (CaptureUnavailable,StaleFrame):
                self.rescan_after_pause(backoff,'快速结算 · 等待制作画面刷新')
        if selection_page(gray720(frame))!='step1' or coffee_revenue(self.v,frame)!=score:
            raise core.AbortRequested('快速结算 · 制作画面已变化，未退出经营')
        self.report('快速结算 · 已核实 5 单，打开营业暂停菜单')
        self.bridge.interact('menu')
        self.quick_click(coffee_pause_exit,'退出经营')
        self.quick_click(coffee_end_confirm,'结束经营 · 日常营业确认')

    def quick_click(self,detector,label):
        from screen import CaptureUnavailable,StaleFrame
        from vine_entry import same_entry
        backoff=PauseBackoff()
        def target():
            frame=self.bridge.grab()
            if backoff.count:self.check_account(color720(frame))
            point=detector(self.v,frame)
            if point is None:
                g=gray720(frame)
                page=service_screen(g)
                if page in ('score','failed_score','failed','receipt','claim'):
                    raise _SettlementVisible
                if page in ('daily','peak','counter') or (backoff.count and (
                        selection_page(g) or detector is coffee_end_confirm and coffee_pause_exit(self.v,frame))):
                    raise core.AbortRequested('快速结算 · 已取消或离开原页面，未继续操作')
            return point
        deadline=time.monotonic()+5
        last=None
        while True:
            if time.monotonic()>=deadline:
                self.rescan_after_pause(backoff,f'快速结算 · 等待「{label}」，不重发上一步')
                deadline=time.monotonic()+2.5
                last=None
            self.pause(.12)
            try:point=target()
            except (CaptureUnavailable,StaleFrame):point=None
            if point and same_entry(point,last):
                self.report(f'快速结算 · 已复核「{label}」')
                click720(self.bridge,*point,entry_check=lambda:same_entry(target(),point))
                return
            last=point

    def brew(self,orders):
        if orders is None:return self.bot._run_session()
        self.bot.analyzer.order_observer=orders.observe
        try:
            return self.bot._run_session()
        finally:
            self.bot.analyzer.order_observer=None

    def recapture_settlement(self):
        """Read the already visible result once more; never click or pay here."""
        self.require_daily_ready()
        try:
            state,frame=self.wait({'score','failed_score','claim','receipt','failed'},4,
                                  '制作中断后未确认营业评分或待领取页，未领取')
        except CafePageTimeout as timeout:
            raise CafeDailyBlocked('制作中断后未确认营业评分或待领取页，未领取或跳过') from timeout
        self.require_daily_ready()
        if self.v is not None:
            self.check_account(color720(frame))
        return state,frame

    def finish_session(self):
        orders=CoffeeOrders(self) if self.quick_verified else None
        results={'score','failed_score','claim','receipt','failed'}
        while True:
            try:
                self.brew(orders)
            except _QuickFinishReady as ready:
                try:self.end_service(ready.args[0])
                except _SettlementVisible:
                    self.report('快速结算 · 已进入结算页，停止点击并核对结果')
            except _SelectionInterrupted as exc:
                if self.plan is None:raise
                self.report(f'制作复核 · {exc}，暂停点击，等待选中、换单或结算')
                self.bot.analyzer.clear_recorded_order_row()
                state,frame=self.wait_progress(results|{'playing'},4,f'{exc}，未确认进展，等候选中、换单或结算',
                                      True,stalled=exc.order)
                if state!='playing':break
                self.report('制作复核 · 已确认订单进度，继续当前局')
                continue
            except _SettlementVisible:
                self.report('制作复核 · 选材料时已到结算，停止补点并核对结果')
            except core.StepTimeout as exc:
                if self.plan is None or not self.plan.daily_activity:raise
                self.report(f'制作复核 · {exc}，停止点击，短时复核已出现的结算页')
                self.bot.analyzer.clear_recorded_order_row()
                state,frame=self.recapture_settlement()
                break
            try:
                state,frame=self.wait_progress(results,12,'未能确认营业结算，仅核对当前局')
            except core.BotError:
                self.settlement_diagnostics()
                raise
            break
        if state in ('score','failed_score'):
            state,frame=self.continue_score()
        if state=='failed':
            self.done+=1
            self.failures+=1
            if self.manual:round_checkpoint(getattr(self,'ledger',None),self.done)
            self.report(f'制作复核 · 第 {self.done} 局营业失败，未领取奖励')
            if self.plan.daily_activity:
                raise CafeDailyBlocked('峰值营业失败，已保留结算页，未领取奖励')
        return state,frame

    def settlement_diagnostics(self):
        """Leave enough evidence to identify an unrecognised results layout."""
        try:
            try:
                frame=self.hud_frame()
            except Exception as exc:
                # Stopping the task can make the next capture fail immediately.
                # Keep the last frame that wait() actually saw for diagnosis.
                frame=getattr(self,'last_frame',None)
                if frame is None:raise
                core.log.error('结算复核 · 当前画面不可取（%r），改用最后一张已读画面',exc)
            g=gray720(frame)
            flags={key:bool(visible(g,key)) for key in (
                'complete','claim','chest','exit','retry','obtained',
                'failed','failure_note','score_label','score_orders','score_continue')}
            words=self.v.words(color720(frame),0,0,1280,720,.70,1.5)
            text=' | '.join(token[0] for token in words)[:700]
            core.log.error('结算复核 · 画面分类=%r；特征=%s；OCR=%s',
                           service_screen(g),flags,text)
        except Exception as exc:
            core.log.error('结算复核 · 画面诊断失败：%r',exc)

    def run_unpaid(self):
        self.bridge.deadline = time.monotonic()+720
        entry=self.enter()
        if entry in ('claim','receipt'):
            return '未确认「跳过并退出」，保留当前奖励，未开局'
        first=self.done+1
        state=None
        for number in range(first,self.plan.rounds+1):
            self.bridge.deadline = time.monotonic()+720
            self.report(f'第 {number}/{self.plan.rounds} 局 · 不领取奖励')
            state,frame=self.finish_session()
            if state=='receipt':
                return '已在领取后的页面，未重复操作'
            if state=='claim':
                self.done+=1
                round_checkpoint(getattr(self,'ledger',None),self.done)
                if number<self.plan.rounds:
                    # A session taken over mid-order may not be the configured mode.
                    if number==first and entry=='playing':
                        if not can_skip_exit(gray720(frame)):
                            raise core.BotError('未找到「跳过并退出」，已保留结算页')
                        self.open_service(state,frame)
                    else:
                        self.replay(frame)
            elif number<self.plan.rounds:
                self.open_service(state,frame)
        result=f'已结束 {self.done} 局，其中营业失败 {self.failures} 局' if self.failures else f'已完成 {self.done} 局'
        if self.spent:return result+f' · 续跑未领取奖励，累计消耗 {self.spent} 点空闲行程'
        message=result+' · 未领取奖励，消耗 0 点空闲行程'
        ledger=getattr(self,'ledger',None)
        if ledger is not None and state=='claim' and not self.failures:
            # The pending exit belongs to this completed session, not a saved
            # round count or an unpaid screen encountered on restart.
            ledger.unpaid_coffee=(self.done,message)
        return message

    def run(self):
        if self.plan is None:
            self.bridge.deadline = time.monotonic()+720
            if self.enter() not in ('claim','receipt'):
                self.bot._run_session()
            return '已到结算页 · 未领取奖励'
        ledger=getattr(self,'ledger',None)
        if self.manual and ledger is not None:
            self.done=ledger.rounds
            self.spent=ledger.spent('leisure')
        if self.manual and self.plan.rounds is not None and self.done>=self.plan.rounds:
            source='队列已记录' if ledger is not None else '本次已记录'
            return f'已完成 {self.done} 局 · {source}，未重复开局'
        def within_budget():
            return self.plan.budget==BY_BALANCE or self.plan.budget-self.spent>=self.start_cost
        if self.plan.rounds is None and not within_budget():
            return '咖啡工坊 · 保留体力后不足预计消耗，未开局'
        if self.plan.budget==0:
            return self.run_unpaid()
        daily=bool(self.plan.daily_activity)
        if daily:
            self.require_daily_ready()
        while ((self.plan.rounds is None or self.done<self.plan.rounds)
               and within_budget()):
            self.bridge.deadline = time.monotonic()+720
            stage = self.enter()
            if stage=='insufficient' and self.plan.rounds is None:
                if not self.done:return '咖啡工坊 · 保留体力后不足预计消耗，未开局'
                break
            if daily:
                if stage=='insufficient':return '未消耗空闲行程'
                if stage=='failed':raise CafeDailyBlocked('峰值营业失败，已保留结算页，未领取奖励')
                if stage=='playing':raise CafeDailyBlocked('未确认本次峰值营业开局，未接手已有订单')
                if stage!='peak':raise CafeDailyBlocked('未确认本次峰值营业开局，未领取或跳过已有结算')
            if stage=='receipt':
                return '已在领取后的页面，未重复操作'
            if stage!='claim':
                info=(f'预计消耗 {self.start_cost} 点 · 保留 {self.plan.reserve} 点'
                      if self.plan.rounds is None else f'剩余预算 {self.plan.budget-self.spent}')
                self.report(f'第 {self.done+1} 局 · {info}')
                state,_=self.finish_session()
                if state=='failed':
                    if self.plan.rounds is None:
                        self.consecutive_failures+=1
                        if self.consecutive_failures>=2:
                            self.report('连续两局营业失败，保留结算页，未消耗空闲行程')
                            break
                        self.report('本局未扣费，重新核对菜单余额后再试一次')
                        self.bot.analyzer.clear_recorded_order_row()
                    continue
                if state!='claim':return '已在领取后的页面，未重复操作'
            after = self.collect()
            self.consecutive_failures=0
            if (self.done==self.plan.rounds or after-self.plan.reserve<self.start_cost
                    or not within_budget()):
                break
            self.wait_progress({'daily','peak'},10,'已领取，未能返回营业菜单')
            self.bot.analyzer.clear_recorded_order_row()
        result=f'已核对 {self.done-self.failures} 局'
        if self.failures:result+=f' · 营业失败 {self.failures} 局'
        return result+f' · 消耗 {self.spent} · 共 {self.coins:,} 银币'
