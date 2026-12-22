"""SoundObserver.hint 的实时分类、校验门槛与清除条件测试。"""
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np

from sound_observer import SoundObserver

RATE = 48000


def tone(hz, seconds=0.08, amplitude=0.9):
    t = np.arange(int(RATE * seconds), dtype=np.float32) / RATE
    return (amplitude * np.sin(2 * np.pi * hz * t)).astype(np.float32)


def silence(seconds):
    return np.zeros(int(RATE * seconds), dtype=np.float32)


def train_only(observer):
    observer.start(10)
    for _ in range(20):
        for move, hz in (("guard", 1000), ("dodge", 3000)):
            observer.mark(move)
            observer.feed(tone(hz), RATE)
            observer.feed(silence(0.40), RATE)
    observer.stop()


def validate(observer):
    observer.start(20)
    noise = np.tile(tone(5000), 26)
    for _ in range(50):
        for move, hz in (("guard", 1000), ("dodge", 3000)):
            observer.mark(move)
            cue = tone(hz)
            observer.feed(cue[:100], RATE)
            observer.feed(cue[100:], RATE)
            observer.feed(noise, RATE)
    observer.stop()


class AudioHintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._root = TemporaryDirectory()
        folder = Path(cls._root.name)
        train_only(SoundObserver(folder=folder))
        validated = SoundObserver(folder=folder)
        validate(validated)
        assert "验证达标" in validated.summary()
        cls.model_file = folder / "combat_audio.json"

    @classmethod
    def tearDownClass(cls):
        cls._root.cleanup()

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        shutil.copy(self.model_file, self.folder / "combat_audio.json")

    def test_hint_requires_both_classes_and_negative_validation(self):
        base = json.loads(self.model_file.read_text(encoding="utf8"))
        path = self.folder / "combat_audio.json"
        invalid = (
            [[0, 0, 0], [0, 0, 0], [0, 0, 0]],
            [[49, 0, 0], [0, 50, 0], [0, 0, 300]],
            [[50, 0, 0], [0, 49, 0], [0, 0, 300]],
            [[50, 0, 0], [0, 50, 0], [0, 0, 299]],
            [[50, 0, 0], [0, 50, 0], [2, 2, 300]],
        )
        for index, counts in enumerate(invalid):
            with self.subTest(counts=counts):
                path.write_text(json.dumps(dict(base, counts=counts)), encoding="utf8")
                observer = SoundObserver(folder=self.folder)
                observer.start(100 + index)
                observer.feed(tone(1000), RATE)
                self.assertIsNone(observer.hint(time.monotonic()))
                observer.stop()

        path.write_text(
            json.dumps(dict(base, counts=[[50, 0, 0], [0, 50, 0], [0, 0, 300]])),
            encoding="utf8",
        )
        with patch("sound_observer.time.monotonic", return_value=10.0):
            observer = SoundObserver(folder=self.folder)
            observer.start(200)
            observer.feed(tone(1000), RATE)
            self.assertEqual(observer.hint(10.05), "guard")
            observer.feed(tone(3000), RATE)
            self.assertEqual(observer.hint(10.05), "dodge")
            self.assertIsNone(observer.hint(10.121))

    def test_hint_tracks_chunked_pcm_and_recent_audio_time(self):
        clock = [20.0]
        with patch("sound_observer.time.monotonic", side_effect=lambda: clock[0]):
            observer = SoundObserver(folder=self.folder)
            observer.start(1)
            cue = tone(1000)
            observer.feed(cue[:100], RATE)
            self.assertIsNone(observer.hint(20.0))
            observer.feed(cue[100:], RATE)
            self.assertEqual(observer.hint(20.05), "guard")
            self.assertIsNone(observer.hint(20.121))

            dodge = tone(3000)
            observer.feed(dodge[:1000], RATE)
            observer.feed(dodge[1000:], RATE)
            self.assertEqual(observer.hint(20.03), "dodge")

            observer.feed(np.concatenate((tone(1000), silence(0.25))), RATE)
            self.assertIsNone(observer.hint(20.03))
            observer.feed(np.concatenate((silence(0.10), tone(3000))), RATE)
            self.assertEqual(observer.hint(20.03), "dodge")

    def test_hint_clears_on_stop_restart_reset_empty_and_break(self):
        clock = [100.0]
        with patch("sound_observer.time.monotonic", side_effect=lambda: clock[0]):
            observer = SoundObserver(folder=self.folder)
            observer.start(1)
            observer.feed(tone(1000), RATE)
            self.assertEqual(observer.hint(100.0), "guard")
            observer.stop()
            self.assertIsNone(observer.hint(100.0))

            observer.start(2)
            self.assertIsNone(observer.hint(100.0))
            observer.feed(tone(3000), RATE)
            self.assertEqual(observer.hint(100.0), "dodge")
            observer.start(3)
            self.assertIsNone(observer.hint(100.0))

            observer.feed(tone(1000), RATE)
            self.assertEqual(observer.hint(100.0), "guard")
            observer.feed(np.zeros(0, np.float32), RATE)
            self.assertIsNone(observer.hint(100.0))

            observer.feed(tone(1000), RATE)
            self.assertEqual(observer.hint(100.0), "guard")
            clock[0] = 101.0
            observer.feed(silence(0.08), RATE)
            self.assertIsNone(observer.hint(100.05))

            observer.feed(tone(3000), RATE)
            self.assertEqual(observer.hint(101.0), "dodge")
            observer.clear_samples()
            self.assertIsNone(observer.hint(101.0))
            self.assertFalse((self.folder / "combat_audio.json").exists())

    def test_hint_is_thread_safe_and_read_only(self):
        observer = SoundObserver(folder=self.folder)
        observer.start(9)
        with patch("sound_observer.time.monotonic", return_value=50.0):
            observer.feed(tone(1000), RATE)
            seen = []
            errors = []

            def read():
                try:
                    for _ in range(200):
                        seen.append(observer.hint(50.05))
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=read) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertFalse(errors)
            self.assertEqual(set(seen), {"guard"})
            self.assertIn("峰值事件：1 次", observer.summary())


if __name__ == "__main__":
    unittest.main()
