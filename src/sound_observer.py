"""仅观察游戏进程音频的统计组件。

采集由 ``game_loopback.capture`` 负责，使用
Windows WASAPI Process Loopback 只采集指定游戏 PID，并将单声道 PCM 交给
``feed()``。本模块不打开音频设备、不读写音频文件、不发送按键。
"""

from __future__ import annotations

import math
import json
from pathlib import Path
import threading
import time
from bisect import bisect_left

import numpy as np
from config_store import atomic_write_text

__all__ = ["SoundObserver"]


class _CueSamples:
    """Fixed training set followed by prospective validation, never game input."""
    TRAIN = 20
    VERIFY = 50
    NEGATIVES = 300
    BANDS = 32
    WINDOW = .08
    EXCLUDE = .35

    def __init__(self, folder):
        self.path = Path(folder) / 'combat_audio.json' if folder else None
        self.reset()
        if not self.path or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding='utf8'))
            if not isinstance(data, dict) or data['version'] != 1:
                raise ValueError
            train, counts = data['train'], data['counts']
            if not isinstance(train, list) or len(train) != 2:
                raise ValueError
            for samples in train:
                if not isinstance(samples, list) or len(samples) > self.TRAIN:
                    raise ValueError
                if any(not isinstance(row, list) or len(row) != self.BANDS or
                       any(type(v) is not int or not 0 <= v <= 255 for v in row)
                       or not any(row) for row in samples):
                    raise ValueError
            matrix = np.asarray(counts)
            if matrix.shape != (3, 3) or matrix.dtype.kind != 'i' or np.any((matrix < 0) | (matrix > 10**9)):
                raise ValueError
            if matrix.any() and min(map(len, train)) < self.TRAIN:
                raise ValueError
            self.train, self.counts = train, matrix.astype(np.int64)
        except (ValueError, KeyError, TypeError, OSError, OverflowError):
            self.error = '本机声音样本无法读取，请清空后重新观察'
            self.blocked = True

    def reset(self):
        self.train = [[], []]
        self.model = None
        self.counts = np.zeros((3, 3), dtype=np.int64)
        self.dirty = self.blocked = False
        self.error = ''
        self.saved_at = 0.
        self.interrupt()

    def interrupt(self):
        self.rate = None
        self.unsupported = False
        self.tail = np.empty(0, np.float32)
        self.pending = self.control = None
        self.last_mark = -math.inf

    def _ensure_model(self):
        if self.model is None and min(map(len, self.train)) >= self.TRAIN:
            means = np.mean(self.train, axis=1)
            self.model = means / np.linalg.norm(means, axis=1, keepdims=True)
        return self.model

    def _predict(self, sample):
        if sample is None:
            return 2
        model = self._ensure_model()
        if model is None:
            return 2
        scores = model @ sample / np.linalg.norm(sample)
        if max(scores) >= .90 and abs(scores[0] - scores[1]) >= .12:
            return int(np.argmax(scores))
        return 2

    def validated(self):
        if self.blocked or self.error or self.unsupported:
            return False
        if min(map(len, self.train)) < self.TRAIN:
            return False
        actual = self.counts.sum(axis=1)
        predicted = self.counts.sum(axis=0)
        if actual[2] < self.NEGATIVES or self.counts[2, :2].sum() / max(1, actual[2]) > .01:
            return False
        for i in (0, 1):
            if actual[i] < self.VERIFY:
                return False
            if self.counts[i, i] / max(1, predicted[i]) < .98:
                return False
            if self.counts[i, i] / max(1, actual[i]) < .95:
                return False
        return True

    def save(self, force=False):
        if not self.path or not self.dirty or self.blocked:
            return
        now = time.monotonic()
        if not force and now - self.saved_at < 10:
            return
        self.saved_at = now
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # No PCM, device IDs, process IDs, window handles or timestamps.
            data = dict(version=1, train=self.train, counts=self.counts.tolist())
            atomic_write_text(self.path, json.dumps(data, separators=(',', ':')))
            self.dirty = False
            self.error = ''
        except OSError:
            self.error = '本机声音样本保存失败，当前统计仅在内存中'

    def mark(self, when, label):
        self.control = None  # discard a control just before a real cue
        if when - self.last_mark >= self.EXCLUDE:
            self.pending = label
        elif self.pending is not None and self.pending != label:
            self.pending = None  # two different labels in one window
        self.last_mark = when

    def features(self, segment):
        # 80 ms at any supported sample rate gives 20 FFT bins per 250 Hz band.
        if float(np.max(np.abs(segment))) < .002:
            return None
        power = np.abs(np.fft.rfft(segment * np.hanning(len(segment)))) ** 2
        bands = power[:self.BANDS*20].reshape(self.BANDS, 20).sum(axis=1)
        if bands.sum() < 1e-9:
            return None
        return np.rint(np.sqrt(bands / bands.sum()) * 255).astype(np.uint8).tolist()

    def feed(self, mono, rate, start):
        if self.blocked or rate < 16000:
            self.interrupt()
            self.unsupported = rate < 16000
            return
        if self.rate is not None and self.rate != rate:
            self.interrupt()
        self.rate = rate
        self.unsupported = False
        size = round(rate * self.WINDOW)
        start -= self.tail.size / rate
        audio = np.concatenate((self.tail, mono))
        end = (len(audio) // size) * size
        for i in range(0, end, size):
            when = start + (i + size) / rate
            if self.pending is not None:
                self.add(self.pending, self.features(audio[i:i+size]))
                self.pending = None
            elif self.control is not None:
                if when - self.control[0] >= self.EXCLUDE:
                    self.add(2, self.control[1])
                    self.control = None
            elif self.EXCLUDE + self.WINDOW <= when - self.last_mark <= 8:
                # Sample only near combat prompts, never count menus or long
                # stretches of digital silence as correct rejections.
                sample = self.features(audio[i:i+size])
                if sample is not None:
                    self.control = when, sample
        self.tail = audio[end:].copy()

    def add(self, label, sample):
        if min(map(len, self.train)) < self.TRAIN:
            if label != 2 and sample is not None and len(self.train[label]) < self.TRAIN:
                self.train[label].append(sample)
                self.dirty = True
            return
        prediction = self._predict(sample)
        self.counts[label, prediction] += 1
        self.dirty = True

    def report(self):
        actual = self.counts.sum(axis=1)
        predicted = self.counts.sum(axis=0)
        fp = self.counts[2, :2].sum() / max(1, actual[2])
        passed = actual[2] >= self.NEGATIVES and fp <= .01 and not self.error and not self.unsupported
        lines = []
        for i, name in enumerate(('化解', '闪避')):
            precision = self.counts[i, i] / max(1, predicted[i])
            recall = self.counts[i, i] / max(1, actual[i])
            passed = passed and actual[i] >= self.VERIFY and precision >= .98 and recall >= .95
            rates = f'精确率 {precision:.1%}，召回率 {recall:.1%}' if actual[i] else '等待验证'
            lines.append(f'{name} · 训练 {len(self.train[i])}/{self.TRAIN}，独立验证 {actual[i]} 次，{rates}')
        controls = f'误报率 {fp:.1%}' if actual[2] else '等待验证'
        lines.append(f'未检测到画面提示的对照 {actual[2]} 次，{controls}')
        lines.append(f'每类验证至少 {self.VERIFY} 次，精确率 ≥98%，召回率 ≥95%，'
                     f'对照至少 {self.NEGATIVES} 次且误报率 ≤1%')
        lines.append('验证达标 · 仅观察，未启用发键' if passed else '尚未达标 · 仅观察，不发键')
        if self.error:
            lines.append(self.error)
        if self.unsupported:
            lines.append('当前采样率低于 16 kHz，仅显示峰值统计，暂停频谱验证')
        return lines


class SoundObserver:
    """把音频峰值事件与画面提示时间对齐，只做观察统计。"""

    ACTIONS = ("guard", "dodge")
    ALIGN_WINDOW_S = 0.35
    PEAK_THRESHOLD = 0.20
    RELEASE_RATIO = 0.55
    FRAME_S = 0.010
    HOP_S = 0.005
    MIN_PEAK_GAP_S = 0.08
    MIN_MARKS = 5
    MIN_AUDIO_S = 2.0
    HINT_WINDOW_S = 0.120
    LIVE_HOP_S = 0.010
    MUTE_TIMEOUT_S = 2.0

    def __init__(self, *, align_window=ALIGN_WINDOW_S, threshold=PEAK_THRESHOLD, folder=None, track_levels=False):
        self._align_window = float(align_window)
        self._threshold = float(threshold)
        if not (math.isfinite(self._align_window) and self._align_window > 0):
            raise ValueError("align_window 必须是正数")
        if not (math.isfinite(self._threshold) and 0 < self._threshold <= 1):
            raise ValueError("threshold 必须在 (0, 1] 内")
        self._lock = threading.RLock()
        self._pid = None
        self._running = False
        self._stopped = False
        self._samples = _CueSamples(folder)
        self._track_levels = track_levels
        self._reset_locked()

    @property
    def pid(self):
        with self._lock:
            return self._pid

    @property
    def running(self):
        with self._lock:
            return self._running

    def _clear_live_locked(self):
        self._hint_action = None
        self._hint_at = -math.inf
        self._hint_sample_at = -math.inf
        self._live_tail = np.empty(0, np.float32)
        self._live_rate = None

    def _reset_locked(self):
        self._clear_live_locked()
        self._samples.interrupt()
        self._marks = []
        self._levels = []
        self._level_end = None
        self._peaks = []
        self._audio_seconds = 0.0
        self._max_level = 0.0
        self._gap_seconds = 0.0
        self._last_feed = time.monotonic()
        self._last_signal = None
        self._skipped = 0
        self._armed = True
        self._last_peak = -math.inf

    def start(self, pid: int):
        """开始一次观察；采集线程随后把目标 PID 的 PCM 喂给 feed()。"""
        if isinstance(pid, bool) or not isinstance(pid, (int, np.integer)):
            raise TypeError("pid 必须是正整数")
        pid = int(pid)
        if not 0 < pid <= 0xFFFFFFFF:
            raise ValueError("pid 必须是正整数")
        with self._lock:
            self._reset_locked()
            self._pid = pid
            self._running = True
            self._stopped = False

    def stop(self):
        """停止观察；保留已有统计供 summary() 查看。"""
        with self._lock:
            self._running = False
            self._stopped = True
            self._clear_live_locked()
            self._samples.interrupt()
            self._samples.save(force=True)

    def clear_samples(self):
        with self._lock:
            # A capture callback can still arrive before the next UI tick.
            self._running = False
            self._stopped = True
            self._samples.reset()
            self._reset_locked()
            if self._samples.path:
                try:
                    self._samples.path.unlink(missing_ok=True)
                except OSError:
                    self._samples.error = '声音样本文件清理失败'

    def mark(self, action: str):
        """记录 guard/dodge 画面提示出现的时刻（当前音频流时间）。"""
        if not isinstance(action, str):
            raise ValueError("action 仅支持 guard 或 dodge")
        move = action.strip().lower()
        if move not in self.ACTIONS:
            raise ValueError("action 仅支持 guard 或 dodge")
        with self._lock:
            if not self._running:
                return
            if time.monotonic() - self._last_feed > self._align_window:
                self._skipped += 1
                return
            self._marks.append((self._audio_seconds + self._gap_seconds, move))
            self._samples.mark(self._audio_seconds + self._gap_seconds, self.ACTIONS.index(move))

    @staticmethod
    def _sample_rate(value):
        if isinstance(value, bool) or not isinstance(
            value, (int, float, np.integer, np.floating)
        ):
            raise TypeError("sample_rate 必须是正数")
        rate = float(value)
        if not (math.isfinite(rate) and rate > 0):
            raise ValueError("sample_rate 必须是正数")
        return rate

    @staticmethod
    def _mono(pcm):
        if pcm is None:
            raise ValueError("pcm 不能为空")
        if isinstance(pcm, (bytes, bytearray, memoryview)):
            raw = bytes(pcm)
            arr = np.frombuffer(
                raw,
                dtype=np.float32 if len(raw) % 4 == 0 else np.int16,
            )
        else:
            arr = np.asarray(pcm)
        if arr.size == 0:
            return np.zeros(0, dtype=np.float32)
        if arr.dtype.kind in "iu":
            info = np.iinfo(arr.dtype)
            scale = float(max(abs(info.min), info.max))
            arr = arr.astype(np.float32) / scale
        elif arr.dtype.kind == "b":
            arr = arr.astype(np.float32)
        elif arr.dtype.kind == "f":
            arr = arr.astype(np.float32, copy=False)
        else:
            raise TypeError("pcm 必须是数值数组")
        if arr.ndim > 1:
            if arr.shape[0] <= 8 and arr.shape[1] > arr.shape[0]:
                arr = arr.mean(axis=0)
            else:
                arr = arr.mean(axis=1)
        arr = np.nan_to_num(arr.reshape(-1), nan=0.0, posinf=1.0, neginf=-1.0)
        return arr

    def feed(self, pcm, sample_rate):
        """喂入外部采集的单声道/立体声 PCM；不保存原始音频。"""
        rate = self._sample_rate(sample_rate)
        mono = self._mono(pcm)
        with self._lock:
            if not self._running:
                return
            if mono.size == 0:
                self._clear_live_locked()
                return
            now = time.monotonic()
            duration = mono.size / rate
            gap = now - self._last_feed - duration
            if gap > self._align_window:
                # Never pair an old visual cue with the first sound after
                # a device change. Gaps are not counted as captured samples.
                self._gap_seconds += gap
                self._armed = True
                self._samples.interrupt()
                self._clear_live_locked()
            self._last_feed = now
            level = float(np.max(np.abs(mono)))
            self._max_level = max(self._max_level, level)
            if level > 1e-5:
                self._last_signal = now
            started = self._audio_seconds + self._gap_seconds
            self._samples.feed(mono, rate, started)
            self._classify_live_locked(mono, rate, now, started + duration)
            frame = max(1, int(round(rate * self.FRAME_S)))
            hop = max(1, int(round(rate * self.HOP_S)))
            release = self._threshold * self.RELEASE_RATIO
            if self._track_levels:
                # Aggregate on the same monotonic clock as captured combat frames.
                # No waveform is retained. Coalesce callbacks into 10 ms bins.
                base = now - duration
                if self._level_end is not None and abs(base - self._level_end) <= .018:
                    base = self._level_end
                self._level_end = base + duration
                for offset in range(0, mono.size, frame):
                    stamp = base + offset / rate
                    value = float(np.max(np.abs(mono[offset:offset+frame])))
                    if self._levels and stamp < self._levels[-1][0] + self.FRAME_S - 1e-6:
                        self._levels[-1] = (self._levels[-1][0], max(self._levels[-1][1], value))
                    else:
                        self._levels.append((stamp, value))
            for offset in range(0, mono.size, hop):
                segment = mono[offset : offset + frame]
                peak_at = int(np.argmax(np.abs(segment)))
                level = float(abs(segment[peak_at]))
                when = started + (offset + peak_at) / rate
                if level >= self._threshold:
                    if self._armed:
                        self._armed = False
                        if when - self._last_peak >= self.MIN_PEAK_GAP_S:
                            self._peaks.append(when)
                            self._last_peak = when
                elif level < release:
                    self._armed = True
            self._audio_seconds += duration

    def _classify_live_locked(self, mono, rate, now, end_sample):
        if self._live_rate != rate:
            self._clear_live_locked()
            self._live_rate = rate
        if not self._samples.validated():
            self._live_tail = np.empty(0, np.float32)
            return
        size = round(rate * _CueSamples.WINDOW)
        hop = max(1, round(rate * self.LIVE_HOP_S))
        audio = np.concatenate((self._live_tail, mono))
        start = 0
        while start + size <= audio.size:
            sample = self._samples.features(audio[start:start + size])
            prediction = self._samples._predict(sample)
            if prediction != 2:
                distance = (audio.size - start - size) / rate
                when = now - distance
                sample_at = end_sample - distance
                if sample_at >= self._hint_sample_at:
                    self._hint_at = when
                    self._hint_sample_at = sample_at
                    self._hint_action = self.ACTIONS[prediction]
            start += hop
        self._live_tail = audio[start:].copy()

    def hint(self, now):
        """返回最近 120ms 内已验证模型识别的声音提示，只读且线程安全。"""
        try:
            now = float(now)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(now):
            return None
        with self._lock:
            if not self._running or self._hint_action is None:
                return None
            if not self._samples.validated():
                return None
            if self._last_signal is None or now - self._last_signal > self.MUTE_TIMEOUT_S:
                return None
            age = now - self._hint_at
            sample_age = (
                self._audio_seconds + self._gap_seconds - self._hint_sample_at
            )
            limit = self.HINT_WINDOW_S + 1e-9
            if age < 0 or age > limit:
                return None
            if sample_age < -1e-9 or sample_age > limit:
                return None
            return self._hint_action

    def _stats(self):
        pairs = []
        for mark_index, (mark_at, _action) in enumerate(self._marks):
            first = bisect_left(self._peaks, mark_at - self._align_window - 1e-9)
            for peak_index in range(first, len(self._peaks)):
                peak_at = self._peaks[peak_index]
                if peak_at > mark_at + self._align_window + 1e-9:
                    break
                delta = abs(peak_at - mark_at)
                if delta <= self._align_window + 1e-9:
                    pairs.append((delta, mark_index, peak_index))
        pairs.sort()
        mark_hit = [False] * len(self._marks)
        peak_used = [False] * len(self._peaks)
        for _delta, mark_index, peak_index in pairs:
            if not mark_hit[mark_index] and not peak_used[peak_index]:
                mark_hit[mark_index] = True
                peak_used[peak_index] = True
        per_action = {action: [0, 0] for action in self.ACTIONS}
        for (mark_at, action), hit in zip(self._marks, mark_hit):
            per_action[action][0] += 1
            if hit:
                per_action[action][1] += 1
        hits = sum(mark_hit)
        return {
            "peaks": len(self._peaks),
            "marks": len(self._marks),
            "hits": hits,
            "misses": len(self._marks) - hits,
            "false_positives": len(self._peaks) - sum(peak_used),
            "per_action": per_action,
            "audio_seconds": self._audio_seconds,
        }

    def calibration_data(self):
        with self._lock:
            return list(self._levels), dict(self._stats(), skipped=self._skipped,
                                            max_level=self._max_level)

    def summary(self) -> str:
        """返回中文统计；样本不足时明确提示。"""
        with self._lock:
            stats = self._stats()
            self._samples.save()
            validation = self._samples.report()
            pid = self._pid
            if self._running:
                state = f"观察中（PID={pid}）"
                now = time.monotonic()
                if not self._audio_seconds or now - self._last_feed > 2:
                    state += " · 等待游戏音频数据"
                elif self._last_signal is None or now - self._last_signal > 2:
                    state += " · 当前音频静音，请检查游戏音量"
            elif self._stopped:
                state = "已停止"
            else:
                state = "未启动"
            skipped = self._skipped
            max_level = self._max_level
            enough = (
                stats["marks"] >= self.MIN_MARKS
                and stats["audio_seconds"] >= self.MIN_AUDIO_S
                and self._last_signal is not None
            )
        lines = [
            "音频观察（仅记录，不发键）",
            f"状态：{state}",
            (
                f"音频时长：{stats['audio_seconds']:.2f} 秒；"
                f"峰值事件：{stats['peaks']} 次；视觉提示：{stats['marks']} 次"
            ),
            (
                f"统计：命中 {stats['hits']} 次，"
                f"误报候选 {stats['false_positives']} 次，"
                f"漏报 {stats['misses']} 次"
            ),
        ]
        for action, label in (("guard", "化解"), ("dodge", "闪避")):
            total, hit = stats["per_action"][action]
            lines.append(
                f"{label}({action})：提示 {total} 次，命中 {hit} 次，漏报 {total - hit} 次"
            )
        lines.append(f"对齐窗口：±{self._align_window * 1000:.0f} 毫秒")
        if stats["audio_seconds"] >= self.MIN_AUDIO_S and 1e-5 < max_level < self._threshold:
            lines.append(f"已收到声音，最高电平 {max_level:.5f} 低于峰值统计阈值 {self._threshold:g}，"
                         "无法用峰值判断防御时机")
        if skipped:
            lines.append(f"音频中断期间跳过 {skipped} 次画面提示")
        if not enough:
            lines.append(
                f"样本不足：至少需要 {self.MIN_MARKS} 次提示和 "
                f"{self.MIN_AUDIO_S:.0f} 秒音频，当前结论仅供参考"
            )
        return "\n".join(lines + validation)
