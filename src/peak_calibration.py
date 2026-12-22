"""离线自适应音频峰值诊断：纯只读统计，不保存音频，不参与控制。
levels=[(相对秒, 归一化绝对峰值)]，cues=[(相对秒, "guard"|"dodge")]。
阈值 = 本局中位数基线 + max(4*MAD, 0.35 * (非静音最大电平 - 基线))；
达到阈值触发、回落到释放阈值或以下重武装，并受最小峰间隔限制。
提示与峰值在 ±0.35 秒内一对一匹配：先最大化匹配数，再最小化总绝对偏移。
offset = peak_time - cue_time；静音或样本不足时阈值为 None 且不产生峰值。
"""
from __future__ import annotations
import math
from numbers import Real
ACTIONS = ("guard", "dodge")
ALIGN_WINDOW_S, MIN_GAP_S, SAMPLE_S = 0.35, 0.08, 0.010
SILENCE_LEVEL, MIN_SAMPLES = 1e-5, 20
PEAK_RATIO, NOISE_MAD_FACTOR, RELEASE_RATIO = 0.35, 4.0, 0.5

__all__ = ["analyze"]


def _num(value, name):
    if isinstance(value, bool) or not isinstance(value, Real): raise TypeError(f"{name} 必须是数字")
    value = float(value)
    if not math.isfinite(value): raise ValueError(f"{name} 必须是有限数")
    return value


def _q(ordered, q):
    return ordered[min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))]


def _r(value, digits=6):
    return None if value is None else round(value, digits)


def analyze(levels, cues) -> dict:
    """返回仅含 JSON 基础类型的诊断字典；不修改入参。"""
    rows, cue_rows = [], []
    for row in levels:
        try: when, level = row
        except (TypeError, ValueError): raise ValueError("levels 每项必须是 (秒, 电平)") from None
        when, level = _num(when, "时间"), _num(level, "电平")
        if not 0.0 <= level <= 1.0:
            raise ValueError("归一化电平必须在 [0, 1] 内")
        rows.append((when, level))
    rows.sort(key=lambda item: item[0])
    for row in cues:
        try: when, action = row
        except (TypeError, ValueError): raise ValueError("cues 每项必须是 (秒, 动作)") from None
        when = _num(when, "时间")
        if not isinstance(action, str) or action.strip().lower() not in ACTIONS:
            raise ValueError("动作必须是 guard 或 dodge")
        cue_rows.append((when, action.strip().lower()))
    cue_rows.sort(key=lambda item: item[0])
    values = sorted(level for _, level in rows)
    active = [v for v in values if v > SILENCE_LEVEL]
    silent = not active
    status = "insufficient" if len(rows) < MIN_SAMPLES else ("silence" if silent else "ok")
    sufficient = status == "ok"
    floor = threshold = release = None
    peaks = []
    if sufficient:
        floor = _q(values, 0.5)
        mad = _q(sorted(abs(v - floor) for v in values), 0.5)
        peak_ref = max(active)
        threshold = min(1.0, floor + max(NOISE_MAD_FACTOR * mad, PEAK_RATIO * (peak_ref - floor)))
        release = min(threshold - 1e-12, floor + RELEASE_RATIO * (threshold - floor))
        armed, last = True, -math.inf
        for when, level in rows:
            if armed and level > floor and level >= threshold:
                armed = False
                if when - last >= MIN_GAP_S - 1e-9:
                    peaks.append(when)
                    last = when
            elif not armed and level <= release:
                armed = True
    nc, npk = len(cue_rows), len(peaks)
    best = [[(0, 0.0)] * (npk + 1) for _ in range(nc + 1)]
    move = [[0] * (npk + 1) for _ in range(nc + 1)]
    for i, (c, _) in enumerate(cue_rows, 1):
        for j in range(1, npk + 1):
            p = peaks[j - 1]
            value, how = best[i - 1][j], 1
            if best[i][j - 1] > value:
                value, how = best[i][j - 1], 2
            if abs(p - c) <= ALIGN_WINDOW_S + 1e-9:
                prev = best[i - 1][j - 1]
                match = (prev[0] + 1, prev[1] - abs(p - c))
                if match > value:
                    value, how = match, 3
            best[i][j], move[i][j] = value, how
    pairs, i, j = [], nc, npk
    while i > 0 and j > 0:
        if move[i][j] == 3:
            c, action = cue_rows[i - 1]
            p = peaks[j - 1]
            pairs.append((i - 1, j - 1, action, c, p, p - c))
            i, j = i - 1, j - 1
        elif move[i][j] == 1:
            i -= 1
        else:
            j -= 1
    pairs.reverse()
    matched = {p[0] for p in pairs}
    per_action = {a: {"marks": 0, "matches": 0, "misses": 0} for a in ACTIONS}
    for idx, (_, action) in enumerate(cue_rows):
        per_action[action]["marks"] += 1
        per_action[action]["matches" if idx in matched else "misses"] += 1
    offsets = [round(p[5], 6) for p in pairs]
    detail = [{"cue_index": p[0], "peak_index": p[1], "action": p[2], "cue_time": round(p[3], 6),
               "peak_time": round(p[4], 6), "offset": round(p[5], 6)} for p in pairs]
    return {
        "status": status, "sufficient": sufficient, "silent": silent,
        "samples": len(rows), "active_samples": len(active), "audio_seconds": round(len(rows) * SAMPLE_S, 6),
        "noise_floor": _r(floor, 9), "threshold": _r(threshold, 9), "release_threshold": _r(release, 9),
        "align_window_s": ALIGN_WINDOW_S, "min_gap_s": MIN_GAP_S,
        "peaks": npk, "peak_times": [round(p, 6) for p in peaks],
        "marks": nc, "matches": len(pairs), "misses": nc - len(pairs), "false_positives": npk - len(pairs),
        "offsets": offsets, "mean_abs_offset": round(sum(map(abs, offsets)) / len(offsets), 6) if offsets else None,
        "pairs": detail, "per_action": per_action,
    }
