"""Bounded navigation back to a known HUD. Never used during normal task waits."""
import time

import cv2

import daily_vision as dv
import simple_combat
from affairs import gray720, selection_page, service_screen, visible_point
from combat import active
from screen import CaptureUnavailable, StaleFrame
from vine_vision import match


class ReturnBlocked(RuntimeError):
    final = True  # A task-level restart must not repeat the same exit sequence.


def _near(g, bank, key, center=None, threshold=.82):
    h, w = bank[key].shape
    if center is None:
        x, y = bank['xy_' + key]
    else:
        x, y = center[0] - w // 2, center[1] - h // 2
    pad = min(w, h) // 3
    return visible_point(g, key, threshold, (x-pad, y-pad, x+w+pad, y+h+pad), bank)


def controls(g):
    # Top right Esc also occurs on the world HUD. Never treat it as an
    # exit if the HUD is partially folded or the other shortcuts are visible.
    home = _near(g, dv.T, 'home', threshold=.77) or _near(g, dv.T, 'estate_bright_home')
    close = _near(g, simple_combat.T, 'close', (1230, 42))
    esc = _near(g, dv.T, 'weekly_esc') or _near(g, simple_combat.T, 'esc', (1225, 69))
    return [('home', home), ('close', close), ('esc', esc)]


def _character_exit(g, reader):
    """Character sheets can hide the Esc legend. Only match UI labels, not prose."""
    rows = reader.words(g, 0, 0, 1280, 720, .84)
    labels = {text for text,x,y in rows if x < 365 or x > 915 or y < 110}
    # A character title on a dimmed sheet must not dismiss a foreground choice.
    if any(350 <= x <= 930 and 170 <= y <= 555 and
           (text in ('确认','确定','取消','领取奖励','放弃奖励') or '是否' in text)
           for text,x,y in rows):
        return 'blocked'
    sections = labels & {'身份','潜质','潜质突破','手法','行装','角色','角色信息','属性详情'}
    if '角色身份' in labels or (len(sections) >= 2 and sections & {'身份','潜质突破','角色信息'}):
        return 'character'


def observe(frame, state=None, used=(), *, reader=None):
    """Return an endpoint or the next visible control, independent of page names."""
    if frame is None:return None
    g = gray720(frame)
    if state is None:
        img = frame if frame.shape == (720, 1280, 3) else cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
        state = dv.navigation(img)
        if not state:
            # Keep the pass-page title OCR fallback used by daily routes when
            # tab templates fade during page transitions.
            state = dv.pass_state(img, reader, '') or ''
    if state in ('world', 'menu'):return state, ()
    if state in ('claim', 'result', 'got', 'pass_up', 'estate_team', 'estate_report', 'detail'):
        return None
    targets = [(key, point) for key, point in controls(g) if point and key not in used]
    check_character = not state and reader is not None
    if not targets and not check_character:return None
    from hotel import room
    if (active(g) or room(g) or service_screen(g) or selection_page(g)
            or dv.has(g, 'weekly_done') or dv.has(g, 'weekly_done_alt')
            or any(match(g, k) for k in ('success', 'loss', 'chest'))):
        return None
    # Alt and Esc share the same keycap frame. The relaxed world threshold
    # accepts both, so use the full Alt glyph when disambiguating a single key.
    if (dv.has(g, 'mini_alt', .82) or dv.world_key(g, 'mini_tab')
            or simple_combat.find(g, 'f1', 889, 69, threshold=.67)):
        return None
    if check_character:
        sheet = _character_exit(g, reader)
        if sheet == 'blocked':return None
        if sheet == 'character' and 'esc' not in used:return 'esc', ()
    return targets[0] if targets else None


def available(frame, state=None, *, reader=None):
    target = observe(frame, state, reader=reader)
    return bool(target and target[0] not in ('world', 'menu'))


def _same_view(a, b):
    # Compare the body, not just the fixed corner buttons. A nested page may
    # have exactly the same close icon. Ignore small animations and highlights.
    return (cv2.absdiff(a,b) > 32).mean() < .20


def recover(grab, click, escape, pause, report, *, reader=None, timeout=14):
    """Confirm each action twice. A click callback rechecks after any cursor wait."""
    history = []
    last = None
    end = time.monotonic() + (timeout or 14)

    def read(attempts, img=None):
        try:
            if img is None:img = grab()
        except (CaptureUnavailable, StaleFrame):
            return None, None
        view = cv2.resize(gray720(img)[90:630,80:1200], (40,20), interpolation=cv2.INTER_AREA)
        used = {kind for kind, prior in attempts if _same_view(prior,view)}
        return observe(img, used=used, reader=reader), view

    while time.monotonic() < end:
        target, view = read(history)
        if not target or not last or last[0] != target or (
                target[0] not in ('world','menu') and not _same_view(last[1],view)):
            last = (target,view)
            pause(.13)
            continue
        kind, point = target
        if kind in ('world', 'menu'):return kind
        if len(history) >= 3:break
        label = {'home':'主页', 'close':'关闭', 'esc':'Esc'}[kind]
        if kind == 'esc' and not point:label = '角色界面，按 Esc 返回'
        report('返回大世界 · 已核对' + label)
        if kind == 'esc':
            escape()
        else:
            def recheck(img=None, *, expected=target, source=view, attempts=tuple(history)):
                current, fresh = read(attempts, img)
                return current == expected and _same_view(source,fresh)
            click(point, recheck)
        history.append((kind,view))
        last = None
        pause(.85)
    raise ReturnBlocked('未确认返回大世界或游戏菜单，已停止回退，请检查当前页面')
