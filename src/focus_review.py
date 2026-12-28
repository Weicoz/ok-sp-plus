"""战斗焦点复盘：纯函数，按前后台分段汇总可证实事件，不修改输入记录。"""
import math

SKILL_KEYS = frozenset(('E', 'Q', 'holdE'))
DEFENSE_KEYS = frozenset(('guard', 'dodge', 'pending'))
DEFENSE_REASONS = frozenset(('等待红光闪避', '防御优先', '防御闪避'))
SWITCH_REASON = '切人已确认'
DIM_REASON = '图标已连续两帧变暗'
DROP_REASON = '资源条连续下降'
FEEDBACK_LIMIT_MS = {'E': 1500.0, 'Q': 5000.0}


def _num(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _int(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _ts(value):
    return _num(value)


def _slot(record):
    slot = _int(record.get('slot'))
    return slot if slot is not None and 1 <= slot <= 4 else None


def _is_defense(record):
    key = str(record.get('key') or '')
    reason = str(record.get('reason') or '')
    return key in DEFENSE_KEYS or reason in DEFENSE_REASONS


def _confirmed(record):
    return record.get('sent') is True or record.get('pressed') is True


def _background(record):
    value = record.get('background')
    if isinstance(value, bool):
        return value
    if value in (0, 1) and not isinstance(value, str):
        return bool(value)
    return None


def _ordered(rows):
    records = [row for row in rows if isinstance(row, dict)]
    indexed = list(enumerate(records))
    if indexed and all(_int(row.get('seq')) is not None for _, row in indexed):
        by_seq = sorted(indexed, key=lambda pair: (_int(pair[1].get('seq')), pair[0]))
        times = [ts for _, row in by_seq if (ts := _ts(row.get('time'))) is not None]
        if times == sorted(times):
            return [row for _, row in by_seq]
    def key(pair):
        index, row = pair
        seq = _int(row.get('seq'))
        ts = _ts(row.get('time'))
        if ts is not None:
            return (0, ts, seq if seq is not None else 0, index)
        return (1, 0.0, seq if seq is not None else 0, index)
    return [row for _, row in sorted(indexed, key=key)]


def _delay(start, ts):
    if start is None or ts is None or ts < start:
        return None
    return round(ts - start, 3)


def _elapsed(record):
    raw = record.get('elapsed_ms')
    if raw is None:
        return None, True
    value = _num(raw)
    return value, value is not None


def _segments(rows):
    # The worker emits combat_focus on transitions only. An input can also
    # be the first surviving evidence of a route in the bounded journal.
    enriched = []
    route = None
    for row in rows:
        if row.get('kind') == 'combat_focus':
            route = _background(row)
        elif row.get('kind') == 'input' and _background(row) is not None:
            if _background(row) != route:
                route = _background(row)
                enriched.append(dict(kind='combat_focus', background=route, time=row.get('time')))
        enriched.append(row)
    rows = enriched
    marks = [index for index, row in enumerate(rows) if row.get('kind') == 'combat_focus']
    times = [ts for row in rows if (ts := _ts(row.get('time'))) is not None]
    entry = min(times) if times else None
    if not marks:
        if not times:
            return []
        end = max(times)
        known = end > entry
        return [{'background': None, 'start': entry, 'end': end if known else None,
                 'seconds': round(end - entry, 3) if known else None, 'rows': rows}]

    starts = [entry] + [_ts(rows[index].get('time')) for index in marks[1:]]
    endings = marks[1:] + [len(rows)]
    segments = []
    for position, mark in enumerate(marks):
        start = starts[position]
        chunk = rows[(0 if position == 0 else mark):endings[position]]
        segment = {'background': _background(rows[mark]), 'start': start, 'rows': chunk}
        if position + 1 < len(marks):
            end = starts[position + 1]
            segment['end'] = end
            segment['seconds'] = (round(end - start, 3)
                                  if start is not None and end is not None and end >= start
                                  else None)
        else:
            event_times = [ts for row in chunk if (ts := _ts(row.get('time'))) is not None]
            last = max(event_times) if event_times else None
            if start is not None and last is not None and last > start:
                segment['end'] = last
                segment['seconds'] = round(last - start, 3)
            else:
                segment['end'] = None
                segment['seconds'] = None
        segments.append(segment)
    return segments


def _summarize(segment):
    start = segment['start']
    first_skill = None
    has_skill = False
    switches = 0
    switch_delays = []
    feedback = {'total': 0, 'dim': 0, 'drops': 0, 'other': 0}
    # Older traces keep sent on defense; current traces separate detection
    # from dispatch. Do not count both formats for the same segment.
    inputs = [r for r in segment['rows'] if r.get('kind') == 'input'
              and r.get('move') in ('guard', 'dodge')]
    defense_sent = sum(r.get('result') == 'sent' for r in inputs)
    for record in segment['rows']:
        kind = record.get('kind')
        ts = _ts(record.get('time'))
        if kind == 'rotation':
            key = str(record.get('key') or '')
            reason = str(record.get('reason') or '')
            if reason == SWITCH_REASON and _slot(record) is not None:
                switches += 1
                switch_delays.append(_delay(start, ts))
            if (not has_skill and not _is_defense(record)
                    and reason != SWITCH_REASON and key in SKILL_KEYS
                    and _confirmed(record)):
                has_skill = True
                first_skill = _delay(start, ts)
        elif kind == 'skill_feedback':
            feedback['total'] += 1
            key = str(record.get('key') or '')
            reason = str(record.get('reason') or '')
            elapsed, elapsed_valid = _elapsed(record)
            if (reason == DIM_REASON and key in ('E', 'Q') and elapsed_valid
                    and (elapsed is None or 0 <= elapsed <= FEEDBACK_LIMIT_MS[key])):
                feedback['dim'] += 1
            elif (reason == DROP_REASON and key == 'E' and elapsed_valid
                  and elapsed is not None and 0 <= elapsed <= FEEDBACK_LIMIT_MS['E']):
                feedback['drops'] += 1
            else:
                feedback['other'] += 1
        elif not inputs and kind == 'defense' and record.get('sent') is True:
            defense_sent += 1
    return {'background': segment['background'], 'start': start, 'end': segment['end'],
            'seconds': segment['seconds'], 'first_skill_delay': first_skill,
            'confirmed_switches': switches, 'switch_delays': switch_delays,
            'skill_feedback': feedback, 'defense_sent': defense_sent}


def focus_summary(rows):
    """按 combat_focus 分段统计；首段从最早记录（进本）起，缺时间证据用 None。"""
    ordered = _ordered(rows or ())
    if not ordered:
        return []
    return [_summarize(segment) for segment in _segments(ordered)]
