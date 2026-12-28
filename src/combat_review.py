"""战斗复盘：只读 journal 快照的纯函数筛选与 PySide6 非模态时间线对话框。"""
import json
import math
from bisect import bisect_right
from collections import Counter
from datetime import datetime
from focus_review import focus_summary
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QAbstractItemView, QApplication, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QTableWidget, QTableWidgetItem, QVBoxLayout
from shiboken6 import isValid as _qt_is_valid
import i18n
KIND_LABELS = {'defense':'防御','trial_end':'挑战结束','trial_stats':'挑战统计','rotation': '打轴', 'input': '输入', 'state': '画面状态', 'error': '错误', 'skill_feedback': '技能复核', 'combat_focus': '焦点', 'configure': '配置', 'setup_cached': '设置缓存',
               'cancel_setup': '取消核对', 'hotel_move_skipped': '移动跳过', 'hotel_entry_skipped': '入住跳过', 'defense_skipped': '防御跳过', 'attack_resumed': '普攻恢复', 'background_attack': '后台普攻', 'hotel_cursor': '光标恢复'}
KIND_LABELS.update(defense_feedback='防御复核', attack_feedback='普攻复核')
FEEDBACK = dict(cleared='连续两帧未见提示', changed='提示切换', persistent='提示持续，效果未确认',
                uncertain='提示不稳定', rearmed='出现新提示', interrupted='复核中断',
                scene_still='画面变化不足，不补按', hold_uncertain='角色区域静止，未补按',
                retry_hold='角色区域静止，尝试恢复', reposted='已重新投递普攻', retry_refused='普攻补按未发送',
                capture_lost='画面中断，已停止复核')
COLS = ('时间', '类型', '回合', '队伍', '槽位', '步骤', '按键', '详情')
THEMES = {'dark': dict(bg='#17171e', panel='#1d1d26', alt='#20202a', head='#27272c', ink='#f3f4fa', dim='#a3a4b3', edge='#2a2a34', sel='#15283a'), 'light': dict(bg='#f8f9fc', panel='#ffffff', alt='#f3f5f9', head='#ebedf2', ink='#191c26', dim='#5f6574', edge='#dfe2ea', sel='#e2f1ff')}
STYLE = """QDialog{background:%(bg)s;color:%(ink)s} QLabel{color:%(ink)s;background:transparent}
QComboBox,QLineEdit,QTableWidget{background:%(panel)s;color:%(ink)s;border:1px solid %(edge)s;border-radius:6px;padding:4px 8px}
QTableWidget{alternate-background-color:%(alt)s;border-radius:8px} QHeaderView::section{background:%(head)s;color:%(dim)s;border:none;border-bottom:1px solid %(edge)s;padding:5px 8px}
QTableWidget::item:selected,QComboBox QAbstractItemView{background:%(sel)s;color:%(ink)s} QTableCornerButton::section{background:%(head)s;border:none}
QLabel#title{font-size:17px;font-weight:600} QLabel#dim,QLabel#diff{color:%(dim)s}"""
OPEN_DIALOGS = set()
SKILL_KEYS = ('E', 'Q', 'holdE')
DEFENSE_KEYS = {'guard', 'dodge', 'pending'}
STALE_GAP = 5.0
DIM_REASON = '图标已连续两帧变暗'
SWITCH_REASON = '切人已确认'
FEEDBACK_LIMIT_MS = {'E': 1500.0, 'Q': 5000.0}
EMPTY_DIFF_HINT = '暂无回合记录，完成一场战斗后再来对比吧。'
def _num(value, default=0.0):
    try: return float(value)
    except (TypeError, ValueError): return default
def format_time(value):
    """把 Unix 时间戳显示为本地 时:分:秒.毫秒。"""
    if value is None: return '—'
    try: ts = float(value)
    except (TypeError, ValueError): return '—'
    try: dt = datetime.fromtimestamp(ts)
    except (OverflowError, OSError, ValueError): return '—'
    return dt.strftime('%H:%M:%S.') + f'{dt.microsecond // 1000:03d}'
def _int(value):
    try: return int(value)
    except (TypeError, ValueError): return None
def _text(value):
    return json.dumps(value, ensure_ascii=False, default=str, separators=(',', ':')) if isinstance(value, (dict, list, tuple)) else str(value)
def _blank(value): return value is None or value in ('', 'all', '全部')
def sort_records(records):
    """按 time、seq 升序返回记录副本，不修改输入。"""
    return [dict(r) for r in sorted(records, key=lambda r: (_num(r.get('time')), _num(r.get('seq'))))]
def filter_records(records, kind='all', team='all', round_no='all', text='', *, round=None, keyword=None, query=None):
    """纯函数筛选：类型/队伍/轮次精确匹配，关键词空白分词且全部命中；结果按时间排序。"""
    round_no = round if round is not None else round_no
    text = text or keyword or query or ''
    kinds = None if _blank(kind) else ((kind,) if isinstance(kind, str) else tuple(kind))
    wanted = None if _blank(round_no) else _int(round_no)
    words = [w.casefold() for w in str(text).split() if w]
    result = []
    for r in sort_records(records):
        if kinds is not None and r.get('kind') not in kinds: continue
        if not _blank(team) and str(r.get('team', '')) != str(team): continue
        if not _blank(round_no) and (wanted is None or _int(r.get('round')) != wanted): continue
        hay = ' '.join([str(KIND_LABELS.get(r.get('kind'), r.get('kind', '')))] + [f'{k}:{_text(v)}' for k, v in r.items() if k not in ('time', 'seq', 'kind', 'point') and v is not None]).casefold()
        if words and any(w not in hay for w in words): continue
        result.append(r)
    return result
filter_events = filter_timeline = filter_records

def rounds(records):
    return sorted(n for n in {_int(r.get('round')) for r in records if r.get('kind') == 'rotation'} if n is not None)

def _is_defense(record):
    key = str(record.get('key') or '')
    reason = str(record.get('reason') or '')
    return key in DEFENSE_KEYS or reason in ('等待红光闪避','防御优先','防御闪避')
def _confirmed(record):
    return bool(record.get('sent')) or bool(record.get('pressed'))
def _rows(records):
    return sort_records([r for r in records if isinstance(r, dict)])
def _slot(record):
    slot = _int(record.get('slot'))
    return slot if slot is not None and 1 <= slot <= 4 else None
def _ts(value):
    if value is None or isinstance(value, bool): return None
    value = _num(value, None)
    return value if value is not None and math.isfinite(value) else None

def _push_segment(segments, slot, start, end):
    if end > start:
        segments.append({'slot': slot, 'start': start, 'end': end, 'seconds': round(end - start, 3)})

def field_segments(records, max_gap=STALE_GAP):
    """按 rotation 槽位变化估算站场区间；跳过缺失时间/槽位，间隔超过 max_gap 时按过期断开。"""
    segments = []
    current = None
    for r in _rows(records):
        if r.get('kind') != 'rotation': continue
        slot, ts = _slot(r), _ts(r.get('time'))
        if slot is None or ts is None: continue
        if current is None:
            current = [slot, ts, ts]
        elif slot == current[0]:
            if ts - current[2] > max_gap:
                _push_segment(segments, current[0], current[1], current[2])
                current = [slot, ts, ts]
            else:
                current[2] = ts
        else:
            end = ts if ts - current[2] <= max_gap else current[2]
            _push_segment(segments, current[0], current[1], end)
            current = [slot, ts, ts]
    if current is not None:
        _push_segment(segments, current[0], current[1], current[2])
    return segments

def _dim_review(record):
    if record.get('kind') != 'skill_feedback' or str(record.get('reason') or '') != DIM_REASON:
        return None
    key = str(record.get('key') or '')
    if key not in ('E', 'Q'): return None
    elapsed = record.get('elapsed_ms')
    if elapsed is not None:
        ms = _num(elapsed, None)
        if ms is None or not math.isfinite(ms) or ms < 0 or ms > FEEDBACK_LIMIT_MS[key]: return None
    slot = _slot(record)
    return (slot, key) if slot is not None else None

def character_summary(records, max_gap=STALE_GAP):
    """按槽位统计：站场估时、已确认 E/Q 输入、图标变暗复核、防御中断。"""
    rows = _rows(records)
    chars = {}
    def entry(slot):
        return chars.setdefault(slot, {'slot': slot, 'on_field_seconds': 0.0, 'on_field_segments': 0,
                                       'e_inputs': 0, 'q_inputs': 0, 'hold_e_inputs': 0, 'drops': 0,
                                       'dim_reviews': 0, 'dim_e': 0, 'dim_q': 0, 'defense_interrupts': 0})
    for seg in field_segments(rows, max_gap):
        c = entry(seg['slot'])
        c['on_field_seconds'] += seg['end'] - seg['start']
        c['on_field_segments'] += 1
    for r in rows:
        if r.get('kind') == 'rotation':
            slot = _slot(r)
            if slot is None: continue
            key = str(r.get('key') or '')
            if key in SKILL_KEYS and not _is_defense(r) and _confirmed(r):
                c = entry(slot)
                if key == 'Q':
                    c['q_inputs'] += 1
                else:
                    c['e_inputs'] += 1
                    if key == 'holdE': c['hold_e_inputs'] += 1
            if _is_defense(r) and key != "pending":
                entry(slot)['defense_interrupts'] += 1
        elif r.get('kind') == 'skill_feedback':
            if (r.get('reason') == '资源条连续下降' and _slot(r) and r.get('key') == 'E'
                    and 0 <= _num(r.get('elapsed_ms'),-1) <= FEEDBACK_LIMIT_MS['E']):
                entry(_slot(r))['drops'] += 1
            review = _dim_review(r)
            if review:
                slot, key = review
                c = entry(slot)
                c['dim_reviews'] += 1
                c['dim_' + key.lower()] += 1
    for c in chars.values():
        c['on_field_seconds'] = round(c['on_field_seconds'], 3)
    return [chars[slot] for slot in sorted(chars)]
character_stats = role_summary = character_summary

def confirmed_switches(records):
    result = []
    for r in _rows(records):
        if r.get('kind') == 'rotation' and str(r.get('reason') or '') == SWITCH_REASON:
            slot = _slot(r)
            if slot is not None:
                result.append({'time': _ts(r.get('time')), 'slot': slot, 'record': r})
    # A missing timestamp must break the interval at its journal position.
    if all(_int(e['record'].get('seq')) is not None for e in result):
        result.sort(key=lambda e:_int(e['record']['seq']))
    return result

def switch_summary(records, max_gap=STALE_GAP):
    """统计确认切人、同槽位重复切人，以及剔除缺失/过期间隔后的确认切人间隔。"""
    records = list(records)
    events = confirmed_switches(records)
    intervals, repeats, previous = [], 0, None
    # A long burst can span multiple seconds without a switch. Keep that
    # interval if other timestamped rotation events bridge the gap.
    activity = sorted(ts for r in records if isinstance(r,dict) and r.get('kind')=='rotation'
                      and (ts := _ts(r.get('time'))) is not None)
    for event in events:
        ts, slot = event['time'], event['slot']
        if previous is not None:
            prev_ts, prev_slot = previous
            if ts is not None and prev_ts is not None:
                gap = ts - prev_ts
                covered = True
                if gap > max_gap:
                    a = bisect_right(activity, prev_ts)
                    b = bisect_right(activity, ts)
                    covered = all(y-x <= max_gap for x,y in zip(activity[a-1:b],activity[a:b]))
                if gap > 0 and covered:
                    intervals.append(round(gap, 3))
                if slot == prev_slot and 0 <= gap <= max_gap:
                    repeats += 1
        previous = (ts, slot)
    return {'confirmed': len(events), 'repeats': repeats, 'intervals': intervals,
            'interval_count': len(intervals),
            'min_interval': min(intervals) if intervals else None,
            'max_interval': max(intervals) if intervals else None,
            'avg_interval': round(sum(intervals) / len(intervals), 3) if intervals else None}
switch_stats = switch_summary

def defense_summary(records):
    """统计防御中断次数、按键分布、槽位分布与待闪避等待事件。"""
    rows = [r for r in _rows(records) if r.get('kind') == 'rotation' and _is_defense(r)]
    keys = Counter(str(r.get('key') or '防御') for r in rows)
    slots = Counter()
    pending = 0
    for r in rows:
        slot = _slot(r)
        if str(r.get('key') or '') == 'pending' or '等待红光闪避' in str(r.get('reason') or ''):
            pending += 1
        elif slot is not None:
            slots[slot] += 1
    return {'total': len(rows)-pending, 'keys': dict(keys),
            'by_slot': {slot: slots[slot] for slot in sorted(slots)}, 'pending': pending}
defense_stats = defense_summary

def review_summary(records, max_gap=STALE_GAP):
    rows = _rows(records)
    return {'characters': character_summary(rows, max_gap),
            'switches': switch_summary(rows, max_gap),
            'defense': defense_summary(rows)}
combat_summary = review_summary

def describe_summary(summary):
    """把统计结果格式化为可读中文；仅描述输入与图标复核，不宣称命中。"""
    lines = []
    for c in summary.get('characters', []):
        line = (f"{c['slot']}号位：站场约 {c['on_field_seconds']:.2f}s · E 输入 {c['e_inputs']} · "
                f"Q 输入 {c['q_inputs']} · 图标变暗复核 {c['dim_reviews']}（E{c['dim_e']}/Q{c['dim_q']}） · "
                f"防御中断 {c['defense_interrupts']}")
        if c.get('drops'): line += f" · E 后资源下降 {c['drops']}"
        if c.get('hold_e_inputs'): line += f" · 含长按E {c['hold_e_inputs']}"
        lines.append(line)
    if not lines: lines.append('角色：暂无站场记录')
    sw = summary.get('switches', {})
    interval = (f"均 {sw['avg_interval']:.2f}s（{sw['min_interval']:.2f}–{sw['max_interval']:.2f}s，"
                f"{sw['interval_count']} 段）") if sw.get('interval_count') else '—'
    lines.append(f"切人：确认 {sw.get('confirmed', 0)} 次 · 重复 {sw.get('repeats', 0)} 次 · 确认切人间隔 {interval}")
    defense = summary.get('defense', {})
    labels = {'guard':'格挡','dodge':'闪避','pending':'预警'}
    keys = '、'.join(f'{labels.get(k,k)}×{v}' for k, v in defense.get('keys', {}).items()) or '—'
    lines.append(f"防御中断：{defense.get('total', 0)} 次（{keys}）")
    return '\n'.join(lines)

def _round_stats(records, round_no):
    wanted = _int(round_no)
    rows = [r for r in sort_records(records) if r.get('kind') == 'rotation' and _int(r.get('round')) == wanted]
    keys = Counter(str(r['key']) for r in rows if r.get('key') not in (None, ''))
    sends = Counter(str(r['key']) for r in rows if str(r.get('key') or '') in SKILL_KEYS and not _is_defense(r) and _confirmed(r))
    defense_rows = [r for r in rows if _is_defense(r)]
    defense_keys = Counter(str(r.get('key') or '防御') for r in defense_rows)
    slots = sorted({_int(r.get('slot')) for r in rows if _int(r.get('slot')) is not None})
    steps = sorted({_int(r.get('step')) for r in rows if _int(r.get('step')) is not None})
    cds = {f: sorted({_num(r.get(f), None) for r in rows if _num(r.get(f), None) is not None}) for f in ('cd_e', 'cd_q')}
    buffs = sorted({_text(r['buff']) for r in rows if r.get('buff') not in (None, '', [], {})})
    team = next((str(r['team']) for r in rows if r.get('team') not in (None, '')), '')
    return {'round': wanted, 'events': len(rows), 'team': team, 'slots': slots, 'steps': steps, 'keys': dict(keys), 'e': sum(bool(r.get('e')) for r in rows),
            'q': sum(bool(r.get('q')) for r in rows), 'sends': dict(sends), 'defense': len(defense_rows), 'defense_keys': dict(defense_keys),
            'cd_e': cds['cd_e'], 'cd_q': cds['cd_q'], 'buff': buffs, 'last_reason': str(rows[-1].get('reason', '')) if rows else ''}
def round_summary(records):
    return [_round_stats(records, n) for n in rounds(records)]
def compare_rounds(records, left, right):
    a, b = _round_stats(records, left), _round_stats(records, right)
    return {'left': a, 'right': b, 'delta': {k: b[k] - a[k] for k in ('events', 'e', 'q')}}
def describe_record(record):
    k, r = record.get('kind'), record
    if k == 'configure':
        return ' · '.join(title+('开' if r[key] else '关') for key,title in
                        (('live','助手'),('auto_combat','自动战斗'),('assume_combat','沿用游戏设置')) if key in r)
    if k == 'rotation':
        bits = [r.get('reason', ''), '' if r.get('key') in (None, '') else f"按键 {r['key']}", '' if r.get('slot') in (None, '') else f"槽位 {r['slot']}", '' if r.get('step') is None else f"步骤 {r['step']}"]
        for f, n in (('e', 'E'), ('q', 'Q')):
            if f in r: bits.append(f"{n} {'亮' if r[f] else '暗'}")
        bits += [f"{n} {_text(r[f])}" for f, n in (('cd_e', 'E冷却'), ('cd_q', 'Q冷却')) if r.get(f) is not None]
        if r.get('resource') is not None: bits.append(f"资源 {r['resource']}%")
        if r.get('sword'): bits.append('剑条中央亮起')
        buff = r.get('buff')
        if isinstance(buff, dict) and buff and all(str(i) in ('1','2','3','4') for i in buff):
            bits.append('增益预计剩余 ' + '、'.join(f'{i}号位 {sec} 秒' for i, sec in buff.items()))
        elif buff not in (None, '', [], {}):
            bits.append('增益 ' + _text(buff))
        return ' · '.join(str(x) for x in bits if x not in (None, '')) or '—'
    if k in ('defense_feedback','attack_feedback'):
        text = ('后台' if r.get('background') else '前台')+' · '+FEEDBACK.get(r.get('reason'), '未确认')
        if r.get('input_seq') is not None:
            text += f" · 首次输入 #{r['input_seq']} · {r.get('attempts',1)} 次 · {r.get('elapsed_ms',0)} ms"
        return text
    if k == 'input':
        result = {'sent': '已发送', 'unknown': '结果未知', 'not_sent': '未发送'}.get(r.get('result'), r.get('result', ''))
        bits = [r.get('move'), r.get('label'), result, None if r.get('pressed') is None else ('已按下' if r['pressed'] else '未按下')]
        return ' · '.join(str(x) for x in bits if x not in (None, '')) or '—'
    if k == 'state': return ' · '.join(str(r[x]) for x in ('label', 'action') if r.get(x) not in (None, '')) or '—'
    if k == 'error': return str(r.get('message', '')) or '—'
    if k == 'skill_feedback':
        text = f"{r.get('slot', '')}号位 {r.get('key', '')} {r.get('reason', '')}".strip()
        if r.get('before') is not None and r.get('after') is not None:
            text += f" · 资源 {r['before']}% → {r['after']}%"
        return text + (f" · {r['elapsed_ms']} ms" if r.get('elapsed_ms') is not None else '')
    if k == 'defense':
        label = str(r.get('reason') or r.get('decision') or r.get('key') or '—')
        if r.get('persistent_retry'):
            label = f"提示持续 · 后台补按第 {r['persistent_retry']} 次"
        if 'sent' in r:
            label += ' · ' + ('已发送' if r['sent'] else '发送未确认')
        if r.get('age_ms') is not None:
            label += f" · 取帧后 {r['age_ms']} ms"
        return label
    if k == 'trial_end':
        return '历练完成' if r.get('completed') else '已到奖励点，停止测试'
    if k == 'trial_stats':
        mode = '动态轴' if r.get('adaptive') else '固定轴'
        return f"{mode} · 战斗 {r.get('seconds', '—')} 秒 · {r.get('frames', '—')} 帧 · 超时 {r.get('stale', '—')} 帧"
    if k == 'combat_focus' and 'enabled' not in r: return '后台' if r.get('background') else '前台'
    if k == 'combat_focus': return ('后台' if r.get('background') else '前台') + ' · 自动战斗' + ('可用' if r.get('enabled') else '暂停')
    skip = {'seq', 'time', 'kind', 'team', 'round', 'slot', 'step', 'key', 'reason', 'e', 'q', 'cd_e', 'cd_q', 'buff', 'pressed', 'sent', 'message', 'label', 'move', 'action', 'result', 'point', 'background', 'observing', 'enabled'}
    return ' · '.join(f'{x}={_text(v)}' for x, v in r.items() if x not in skip and v not in (None, '')) or '—'

class CombatReviewDialog(QDialog):
    def __init__(self, records, parent=None):
        super().__init__(parent)
        i18n.bind_attr(self, 'setWindowTitle', '战斗复盘 · 时间线'); self.setModal(False); self.setWindowModality(Qt.NonModal); self.resize(1040, 660)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.rows = sort_records([r for r in records if isinstance(r, dict)])
        self.origin = _num(self.rows[0].get('time')) if self.rows else 0.0
        palette = self.parentWidget().palette() if self.parentWidget() is not None else QApplication.palette()
        self.setStyleSheet(STYLE % THEMES['dark' if palette.color(QPalette.Window).lightness() < 128 else 'light'])
        root = QVBoxLayout(self); root.setContentsMargins(14, 12, 14, 12); root.setSpacing(8)
        head = QHBoxLayout(); title = QLabel(); i18n.bind_attr(title, 'setText', '战斗时间线'); title.setObjectName('title'); self.count = QLabel(); self.count.setObjectName('dim')
        head.addWidget(title); head.addStretch(1); head.addWidget(self.count); root.addLayout(head)
        kind_entries = [('全部类型', 'all')] + [(KIND_LABELS.get(k, k), k) for k in sorted({str(r.get('kind')) for r in self.rows if r.get('kind')})]
        team_entries = [('全部队伍', 'all')] + [(t, t) for t in sorted({str(r['team']) for r in self.rows if r.get('team') not in (None, '')})]
        self.kind = self._combo(kind_entries)
        i18n.bind_combo(self.kind, kind_entries)
        self.team = self._combo(team_entries)
        i18n.bind_combo(self.team, team_entries)
        self.round_box = self._combo([('全部回合', 'all')] + [(f'回合 {n}', n) for n in rounds(self.rows)])
        self.search = QLineEdit(); i18n.bind_attr(self.search, 'setPlaceholderText', '筛选原因 / 按键 / 标签…'); self.search.setClearButtonEnabled(True)
        bar = QHBoxLayout()
        for w in (self.kind, self.team, self.round_box): bar.addWidget(w)
        bar.addWidget(self.search, 1); root.addLayout(bar)
        rs = rounds(self.rows)
        self.left = self._combo([(f'回合 {n}', n) for n in rs] or [('无轮次数据', None)])
        self.right = self._combo([(f'回合 {n}', n) for n in rs] or [('无轮次数据', None)], 1 if len(rs) > 1 else 0)
        cmp_left_lbl = QLabel(); i18n.bind_attr(cmp_left_lbl, 'setText', '分轮对比')
        cmp_mid_lbl = QLabel(); i18n.bind_attr(cmp_mid_lbl, 'setText', '对比')
        cmp = QHBoxLayout()
        for w in (cmp_left_lbl, self.left, cmp_mid_lbl, self.right): cmp.addWidget(w)
        cmp.addStretch(1); root.addLayout(cmp)
        self.diff = QLabel(); self.diff.setObjectName('diff'); self.diff.setWordWrap(True); root.addWidget(self.diff)
        self.stats = QLabel(); self.stats.setTextFormat(Qt.PlainText); self.stats.setObjectName('diff'); self.stats.setWordWrap(True); root.addWidget(self.stats)
        self.table = QTableWidget(0, len(COLS)); self.table.setHorizontalHeaderLabels([i18n.t(c) for c in COLS])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers); self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False); self.table.setShowGrid(False); self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader(); header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(len(COLS) - 1, QHeaderView.Stretch); root.addWidget(self.table, 1)
        for combo in (self.kind, self.team, self.round_box): combo.currentIndexChanged.connect(self.refresh)
        self.search.textChanged.connect(self.refresh)
        self.left.currentIndexChanged.connect(self._update_diff); self.right.currentIndexChanged.connect(self._update_diff)
        self.left.setEnabled(bool(rs)); self.right.setEnabled(bool(rs))
        self._i18n_cb = self._retranslate
        i18n.on_change(self._i18n_cb)
        self._retranslate()
    @staticmethod
    def _combo(items, current=0):
        box = QComboBox()
        for text, data in items: box.addItem(i18n.t(text), data)
        if current: box.setCurrentIndex(current)
        return box
    def _retranslate(self):
        if not _qt_is_valid(self): return
        self.table.setHorizontalHeaderLabels([i18n.t(c) for c in COLS])
        for box in (self.round_box, self.left, self.right):
            for idx in range(box.count()):
                data = box.itemData(idx)
                if data == 'all':
                    box.setItemText(idx, i18n.t('全部回合'))
                elif data is None:
                    box.setItemText(idx, i18n.t('无轮次数据'))
                else:
                    box.setItemText(idx, i18n.t('回合 {n}', n=data))
        self._update_diff()
        self.refresh()
    def refresh(self, *_):
        rows = filter_records(self.rows, kind=self.kind.currentData(), team=self.team.currentData(), round_no=self.round_box.currentData(), text=self.search.text())
        # Filtering by keyword removes intermediate events and distorts durations.
        scope = filter_records(self.rows,team=self.team.currentData(),round_no=self.round_box.currentData())
        show_stats = any(r.get('kind') == 'rotation' for r in scope)
        counts = Counter()
        for segment in focus_summary(scope):
            counts[segment['background']] += segment['defense_sent']
        messages = [i18n.translate_event(describe_summary(review_summary(scope)))] if show_stats else []
        if sum(counts.values()):
            extra = i18n.t(' · 未知 {n}',n=counts[None]) if counts[None] else ''
            messages.append(i18n.t('防御投递（含补按）  前台 {fg} · 后台 {bg}{extra}  ·  仅统计发送次数',fg=counts[False],bg=counts[True],extra=extra))
        self.stats.setVisible(bool(messages))
        self.stats.setText('\n'.join(messages))
        self.stats.setToolTip(i18n.t('按队伍与回合统计，站场时间仅按连续日志估算。'))
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            t, rnd = r.get('time'), r.get('round')
            kind_key = r.get('kind')
            kind_text = i18n.t(KIND_LABELS[kind_key]) if kind_key in KIND_LABELS else str(kind_key or '')
            cells = (format_time(t), kind_text, '' if rnd is None else str(rnd),
                     str(r.get('team') or ''), '' if r.get('slot') is None else str(r.get('slot')), '' if r.get('step') is None else str(r.get('step')),
                     str(r.get('key') if r.get('key') not in (None, '') else r.get('move') or ''), i18n.translate_event(describe_record(r)))
            for j, value in enumerate(cells):
                item = QTableWidgetItem(value)
                if j < len(cells) - 1: item.setTextAlignment(Qt.AlignCenter)
                else: item.setToolTip(value)
                if j == 0 and t is not None: item.setToolTip(str(t))
                self.table.setItem(i, j, item)
        if not self.rows: self.count.setText(i18n.t('暂无记录，完成一场战斗后再来看看吧'))
        elif not rows: self.count.setText(i18n.t('没有符合筛选条件的记录，请调整筛选条件'))
        else: self.count.setText(i18n.t('显示 {shown} / {total} 条记录', shown=len(rows), total=len(self.rows)))
    def _update_diff(self, *_):
        left, right = self.left.currentData(), self.right.currentData()
        if left is None or right is None: self.diff.setText(i18n.t(EMPTY_DIFF_HINT)); return
        data = compare_rounds(self.rows, left, right)
        def line(info):
            sends = info['sends']
            blocks = info['defense_keys']
            return (i18n.t('回合 {n}', n=info['round']) + f"　E × {sends.get('E',0)}　" + i18n.t('长 E') + f" × {sends.get('holdE',0)}　"
                    f"Q × {sends.get('Q',0)}　" + i18n.t('格挡') + f" × {blocks.get('guard',0)}　"
                    + i18n.t('闪避') + f" × {blocks.get('dodge',0)}")
        self.diff.setText(line(data['left']) + '     /     ' + line(data['right']))
        d = data['delta']
        self.diff.setToolTip(i18n.t('右侧比左侧多出的记录数　事件 {events:+d} · E 亮 {e:+d} · Q 亮 {q:+d}',
                                    events=d['events'], e=d['e'], q=d['q']))


def show_review(parent, journal):
    """从 journal.snapshot() 创建并显示非模态复盘对话框，返回该对话框。"""
    dialog = CombatReviewDialog(journal.snapshot(), parent)
    OPEN_DIALOGS.add(dialog)
    dialog.finished.connect(lambda *_: OPEN_DIALOGS.discard(dialog))
    dialog.destroyed.connect(lambda *_: OPEN_DIALOGS.discard(dialog))
    dialog.show(); return dialog
