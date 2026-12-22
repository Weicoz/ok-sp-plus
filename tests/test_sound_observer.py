"""SoundObserver 的离线观察统计测试，使用合成信号与临时目录。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from sound_observer import SoundObserver

RATE = 48000


def silence(seconds):
    return np.zeros(int(RATE * seconds), dtype=np.float32)


def pulse(seconds=0.02, amplitude=0.9):
    t = np.arange(int(RATE * seconds), dtype=np.float32) / RATE
    return (amplitude * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)


class SoundObserverTests(unittest.TestCase):
    def test_unsupported_rate_and_pending_callback_after_clear(self):
        with TemporaryDirectory() as folder:
            observer=SoundObserver(folder=folder)
            observer.start(42)
            observer.mark('guard')
            observer.feed(pulse(),8000)
            self.assertIn('暂停频谱验证',observer.summary())
            observer.feed(silence(.1),RATE)
            self.assertNotIn('暂停频谱验证',observer.summary())
            observer.clear_samples()
            observer.mark('dodge')
            observer.feed(pulse(.2),RATE)
            observer.stop()
            self.assertFalse((Path(folder)/'combat_audio.json').exists())

    @staticmethod
    def tone(hz):
        return np.sin(2*np.pi*hz*np.arange(int(.08*RATE))/RATE).astype(np.float32)

    def test_disjoint_training_validation_and_false_alarms(self):
        with TemporaryDirectory() as folder:
            observer=SoundObserver(folder=folder)
            observer.start(123)
            for _ in range(20):
                for move,hz in [('guard',1000),('dodge',3000)]:
                    observer.mark(move)
                    observer.feed(self.tone(hz),RATE)
                    observer.feed(silence(.40),RATE)
            observer.stop()
            path=Path(folder)/'combat_audio.json'
            data=json.loads(path.read_text())
            self.assertEqual(set(data),{'version','train','counts'})
            self.assertEqual(np.shape(data['train']),(2,20,32))
            self.assertEqual(np.sum(data['counts']),0)
            observer=SoundObserver(folder=folder)
            observer.start(456)
            for _ in range(50):
                for move,hz in [('guard',1000),('dodge',3000)]:
                    observer.mark(move)
                    tone=self.tone(hz)
                    observer.feed(tone[:100],RATE)
                    observer.feed(tone[100:],RATE)
                    observer.feed(np.tile(self.tone(5000),26),RATE)
            self.assertIn('验证达标 · 仅观察，未启用发键',observer.summary())
            for _ in range(3):
                observer.mark('dodge')
                observer.feed(np.tile(self.tone(1000),26),RATE)
            self.assertIn('尚未达标',observer.summary())
            observer.stop()
            rows=json.loads(path.read_text())['counts']
            self.assertEqual(rows[0],[50,0,0])
            self.assertEqual(rows[1],[3,50,0])
            self.assertGreaterEqual(rows[2][2],300)
            self.assertGreater(rows[2][0],0)
            observer.clear_samples()
            self.assertFalse(path.exists())
            self.assertIn('训练 0/20',observer.summary())

    def test_damaged_samples_silence_ambiguous_labels_and_rebinding(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/'combat_audio.json'
            path.write_text('{"version":1,"train":[[],[]],"counts":[[500,0,0],[0,500,0],[0,0,500]]}')
            observer=SoundObserver(folder=folder)
            self.assertIn('无法读取',observer.summary())
            observer.clear_samples()
            observer.start(123)
            observer.mark('guard')
            observer.mark('dodge')
            observer.feed(self.tone(1000),RATE)
            observer.feed(silence(.48),RATE)
            observer.mark('guard')
            observer.feed(silence(.48),RATE)
            observer.mark('dodge')
            observer.start(456)
            observer.feed(self.tone(3000),RATE)
            observer.stop()
            self.assertFalse(path.exists())

    def test_no_audio_or_silence_and_new_pid(self):
        observer = SoundObserver()
        observer.start(42)
        self.assertIn("等待游戏音频数据", observer.summary())
        for _ in range(5):
            observer.mark("guard")
            observer.feed(silence(0.5), RATE)
        self.assertIn("静音", observer.summary())
        self.assertIn("样本不足", observer.summary())
        observer.feed(pulse(), RATE)
        self.assertNotIn("静音", observer.summary())
        observer.start(43)
        self.assertIn("等待游戏音频数据", observer.summary())
        self.assertIn("视觉提示：0 次", observer.summary())

    def test_device_gap_does_not_match_late_audio_or_count_as_samples(self):
        with patch("sound_observer.time.monotonic", return_value=1) as clock:
            observer = SoundObserver()
            observer.start(42)
            observer.feed(silence(0.1), RATE)
            observer.mark("guard")
            clock.return_value = 8
            observer.mark("guard")
            self.assertIn("等待游戏音频数据", observer.summary())
            observer.feed(pulse(), RATE)
            text = observer.summary()
            self.assertIn("跳过 1 次", text)
            self.assertIn("音频时长：0.12 秒", text)
            self.assertIn("命中 0 次", text)
            self.assertIn("误报候选 1 次", text)

    def test_quiet_process_loopback_is_distinct_from_silence(self):
        observer = SoundObserver()
        observer.start(42)
        observer.feed(pulse(2.1, .006), RATE)
        self.assertIn("最高电平 0.00600 低于峰值统计阈值 0.2", observer.summary())
        self.assertIn("峰值事件：0 次", observer.summary())
        self.assertIsNone(observer.hint(0))
        observer.start(43)
        observer.feed(silence(2.1), RATE)
        self.assertNotIn("最高电平", observer.summary())

    def test_hit_aligns_peak_with_visual_mark(self):
        observer = SoundObserver()
        observer.start(1234)
        observer.mark("guard")
        observer.feed(np.concatenate([silence(0.10), pulse()]), RATE)
        text = observer.summary()
        self.assertIn("命中 1 次", text)
        self.assertIn("漏报 0 次", text)
        self.assertIn("误报候选 0 次", text)
        self.assertIn("观察中（PID=1234）", text)
        self.assertIn("不发键", text)

    def test_peak_without_mark_is_false_positive_candidate(self):
        observer = SoundObserver()
        observer.start(1)
        observer.feed(pulse(), RATE)
        text = observer.summary()
        self.assertIn("峰值事件：1 次", text)
        self.assertIn("误报候选 1 次", text)
        self.assertIn("命中 0 次", text)

    def test_mark_without_peak_is_miss(self):
        observer = SoundObserver()
        observer.start(1)
        observer.mark("dodge")
        observer.feed(silence(0.50), RATE)
        text = observer.summary()
        self.assertIn("漏报 1 次", text)
        self.assertIn("闪避(dodge)：提示 1 次，命中 0 次，漏报 1 次", text)

    def test_peak_outside_window_is_miss_and_false_positive(self):
        observer = SoundObserver()
        observer.start(1)
        observer.mark("guard")
        observer.feed(silence(0.50), RATE)
        observer.feed(pulse(), RATE)
        text = observer.summary()
        self.assertIn("命中 0 次", text)
        self.assertIn("误报候选 1 次", text)
        self.assertIn("漏报 1 次", text)

    def test_sample_shortage_hint_clears_with_enough_marks_and_audio(self):
        observer = SoundObserver()
        self.assertIn("样本不足", observer.summary())
        observer.start(1)
        for _ in range(5):
            observer.mark("guard")
            # Peak near the start of each 0.52 s chunk; trailing silence re-arms.
            observer.feed(
                np.concatenate([silence(0.20), pulse(), silence(0.30)]), RATE
            )
        text = observer.summary()
        self.assertIn("命中 5 次", text)
        self.assertIn("漏报 0 次", text)
        self.assertNotIn("样本不足", text)

    def test_accepts_stereo_and_int16_pcm(self):
        mono = np.concatenate([silence(0.10), pulse()])
        stereo = np.column_stack([mono, mono])
        pcm16 = (mono * 32767).astype(np.int16)
        for pcm in (stereo, pcm16):
            with self.subTest(dtype=pcm.dtype, shape=pcm.shape):
                observer = SoundObserver()
                observer.start(1)
                observer.mark("guard")
                observer.feed(pcm, RATE)
                self.assertIn("命中 1 次", observer.summary())

    def test_stop_keeps_stats_and_ignores_later_feed_or_mark(self):
        observer = SoundObserver()
        observer.start(1)
        observer.mark("guard")
        observer.feed(silence(0.50), RATE)
        observer.stop()
        before = observer.summary()
        observer.feed(pulse(), RATE)
        observer.mark("guard")
        after = observer.summary()
        self.assertIn("已停止", after)
        self.assertIn("峰值事件：0 次", after)
        self.assertEqual(before.count("漏报 1 次"), after.count("漏报 1 次"))
        self.assertFalse(observer.running)
        observer.start(2)
        self.assertIn("视觉提示：0 次", observer.summary())
        self.assertEqual(observer.pid, 2)

    def test_invalid_inputs_are_rejected(self):
        observer = SoundObserver()
        for pid in (0, -1):
            with self.assertRaises(ValueError):
                observer.start(pid)
        for pid in (True, "123", 1.5):
            with self.assertRaises(TypeError):
                observer.start(pid)
        with self.assertRaises(ValueError):
            observer.mark("attack")
        with self.assertRaises(ValueError):
            observer.mark(None)
        for rate in (0, -48000, float("nan")):
            with self.assertRaises(ValueError):
                observer.feed(pulse(), rate)
        with self.assertRaises(TypeError):
            observer.feed(pulse(), "48000")
        with self.assertRaises(ValueError):
            observer.feed(None, RATE)
        with self.assertRaises(ValueError):
            SoundObserver(align_window=0)
        with self.assertRaises(ValueError):
            SoundObserver(threshold=1.5)


if __name__ == "__main__":
    unittest.main()
