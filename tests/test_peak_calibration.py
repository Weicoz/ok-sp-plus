"""peak_calibration 离线统计测试：仅用合成电平，不访问音频设备或文件。"""
import json
import unittest

from peak_calibration import ALIGN_WINDOW_S, MIN_GAP_S, analyze

STEP = 0.010


def make_levels(duration=2.0, baseline=0.0, pulses=()):
    """构造每 10ms 一条的电平；pulses 为 (相对秒, 峰值, 持续样本数)。"""
    rows = [[round(i * STEP, 6), baseline] for i in range(round(duration / STEP))]
    for when, level, width in pulses:
        start = round(when / STEP)
        for i in range(start, start + width):
            rows[i][1] = level
    return [tuple(row) for row in rows]


def noisy_levels(duration=2.0, pulses=()):
    jitter = (0.038, 0.039, 0.040, 0.041, 0.042)
    rows = [[round(i * STEP, 6), jitter[i % 5]] for i in range(round(duration / STEP))]
    for when, level, width in pulses:
        start = round(when / STEP)
        for i in range(start, start + width):
            rows[i][1] = level
    return [tuple(row) for row in rows]


def as_json(result):
    json.dumps(result, ensure_ascii=False, allow_nan=False)
    return result


class PeakCalibrationTests(unittest.TestCase):
    def test_low_volume_adapts_threshold_and_aligns(self):
        levels = make_levels(2.0, 0.0, [(0.42, 0.012, 2), (1.52, 0.012, 2)])
        cues = [(1.50, "dodge"), (0.40, "guard")]
        result = as_json(analyze(levels, cues))
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["sufficient"])
        self.assertFalse(result["silent"])
        self.assertEqual(result["samples"], 200)
        self.assertEqual(result["active_samples"], 4)
        self.assertLess(result["threshold"], 0.012)
        self.assertLess(result["threshold"], 0.2)
        self.assertAlmostEqual(result["threshold"], 0.0042, places=6)
        self.assertGreater(result["release_threshold"], 0.0)
        self.assertLess(result["release_threshold"], result["threshold"])
        self.assertEqual(result["peaks"], 2)
        self.assertEqual(result["peak_times"], [0.42, 1.52])
        self.assertEqual(result["matches"], 2)
        self.assertEqual(result["misses"], 0)
        self.assertEqual(result["false_positives"], 0)
        self.assertEqual(result["offsets"], [0.02, 0.02])
        self.assertEqual([pair["action"] for pair in result["pairs"]], ["guard", "dodge"])
        self.assertEqual(result["per_action"]["guard"], {"marks": 1, "matches": 1, "misses": 0})
        self.assertEqual(result["per_action"]["dodge"], {"marks": 1, "matches": 1, "misses": 0})

    def test_silence_and_insufficient_samples(self):
        result = as_json(analyze(make_levels(2.0), [(0.5, "guard"), (1.2, "dodge")]))
        self.assertEqual(result["status"], "silence")
        self.assertTrue(result["silent"])
        self.assertFalse(result["sufficient"])
        self.assertIsNone(result["threshold"])
        self.assertIsNone(result["release_threshold"])
        self.assertEqual(result["peaks"], 0)
        self.assertEqual(result["matches"], 0)
        self.assertEqual(result["misses"], 2)
        self.assertEqual(result["false_positives"], 0)
        self.assertEqual(result["offsets"], [])
        self.assertEqual(result["per_action"]["guard"], {"marks": 1, "matches": 0, "misses": 1})

        short = as_json(analyze([(0.0, 0.0), (0.01, 0.8), (0.02, 0.0)], [(0.0, "guard")]))
        self.assertEqual(short["status"], "insufficient")
        self.assertFalse(short["sufficient"])
        self.assertFalse(short["silent"])
        self.assertIsNone(short["threshold"])
        self.assertEqual(short["peaks"], 0)
        self.assertEqual(short["misses"], 1)

        empty = as_json(analyze([], []))
        self.assertEqual(empty["status"], "insufficient")
        self.assertTrue(empty["silent"])
        self.assertEqual(empty["samples"], 0)
        self.assertEqual(empty["peaks"], 0)
        self.assertIsNone(empty["threshold"])

    def test_noise_floor_is_suppressed_and_true_peak_found(self):
        noise_only = as_json(analyze(noisy_levels(2.0), [(1.0, "guard")]))
        self.assertEqual(noise_only["status"], "ok")
        self.assertAlmostEqual(noise_only["noise_floor"], 0.04, places=6)
        self.assertGreater(noise_only["threshold"], 0.042)
        self.assertEqual(noise_only["peaks"], 0)
        self.assertEqual(noise_only["matches"], 0)
        self.assertEqual(noise_only["misses"], 1)

        with_peak = as_json(analyze(noisy_levels(2.0, [(1.0, 0.30, 2)]), [(1.0, "guard")]))
        self.assertGreater(with_peak["threshold"], 0.042)
        self.assertLess(with_peak["threshold"], 0.30)
        self.assertEqual(with_peak["peaks"], 1)
        self.assertEqual(with_peak["peak_times"], [1.0])
        self.assertEqual(with_peak["matches"], 1)
        self.assertEqual(with_peak["false_positives"], 0)
        self.assertEqual(with_peak["offsets"], [0.0])

    def test_constant_signal_has_no_onset(self):
        result = analyze(make_levels(1., 0.002), [(0., "guard")])
        self.assertEqual(result["peaks"], 0)

    def test_hysteresis_and_minimum_gap(self):
        levels = make_levels(2.0, 0.0, [
            (0.50, 0.5, 3),  # 持续平台只应触发一次
            (0.54, 0.5, 1),  # 距上一峰 0.04s，被最小间隔抑制
            (0.80, 0.5, 1),  # 已超过最小间隔，允许
            (0.85, 0.5, 1),  # 距上一峰 0.05s，被抑制
        ])
        cues = [(0.50, "guard"), (0.54, "guard"), (0.80, "dodge")]
        result = as_json(analyze(levels, cues))
        self.assertEqual(result["peaks"], 2)
        self.assertEqual(result["peak_times"], [0.50, 0.80])
        self.assertGreater(result["release_threshold"], 0.0)
        self.assertLess(result["release_threshold"], result["threshold"])
        self.assertAlmostEqual(result["release_threshold"], result["threshold"] * 0.5, places=9)
        self.assertEqual(result["matches"], 2)
        self.assertEqual(result["misses"], 1)
        self.assertEqual(result["false_positives"], 0)
        self.assertEqual(result["per_action"]["guard"], {"marks": 2, "matches": 1, "misses": 1})
        self.assertEqual(result["per_action"]["dodge"], {"marks": 1, "matches": 1, "misses": 0})

    def test_one_to_one_matching_prefers_more_pairs_then_smaller_offset(self):
        levels = make_levels(2.0, 0.0, [(0.19, 0.5, 1), (0.40, 0.5, 1)])
        cues = [(0.00, "guard"), (0.20, "dodge")]
        result = as_json(analyze(levels, cues))
        self.assertEqual(result["matches"], 2)
        self.assertEqual(result["misses"], 0)
        self.assertEqual(result["false_positives"], 0)
        self.assertEqual(result["offsets"], [0.19, 0.20])
        self.assertEqual([pair["peak_time"] for pair in result["pairs"]], [0.19, 0.40])

        nearest = as_json(analyze(
            make_levels(2.0, 0.0, [(0.70, 0.5, 1), (1.10, 0.5, 1)]),
            [(1.00, "guard")],
        ))
        self.assertEqual(nearest["matches"], 1)
        self.assertEqual(nearest["false_positives"], 1)
        self.assertEqual(nearest["offsets"], [0.10])
        self.assertEqual(nearest["pairs"][0]["peak_time"], 1.10)

        before = as_json(analyze(make_levels(2.0, 0.0, [(0.70, 0.5, 1)]), [(1.00, "dodge")]))
        self.assertEqual(before["matches"], 1)
        self.assertEqual(before["offsets"], [-0.30])

    def test_alignment_window_boundary_and_one_peak_only_once(self):
        boundary = as_json(analyze(
            make_levels(2.0, 0.0, [(0.40, 0.5, 1)]), [(0.05, "guard")]
        ))
        self.assertEqual(boundary["align_window_s"], ALIGN_WINDOW_S)
        self.assertEqual(boundary["min_gap_s"], MIN_GAP_S)
        self.assertEqual(boundary["matches"], 1)
        self.assertEqual(boundary["offsets"], [0.35])

        outside = as_json(analyze(
            make_levels(2.0, 0.0, [(0.40, 0.5, 1)]), [(0.04, "guard")]
        ))
        self.assertEqual(outside["matches"], 0)
        self.assertEqual(outside["misses"], 1)
        self.assertEqual(outside["false_positives"], 1)
        self.assertEqual(outside["offsets"], [])

        shared = as_json(analyze(
            make_levels(2.0, 0.0, [(1.01, 0.5, 1)]),
            [(1.00, "guard"), (1.02, "dodge")],
        ))
        self.assertEqual(shared["peaks"], 1)
        self.assertEqual(shared["matches"], 1)
        self.assertEqual(shared["misses"], 1)
        self.assertEqual(shared["false_positives"], 0)
        self.assertEqual(shared["offsets"], [0.01])
        self.assertEqual(shared["per_action"]["guard"], {"marks": 1, "matches": 1, "misses": 0})
        self.assertEqual(shared["per_action"]["dodge"], {"marks": 1, "matches": 0, "misses": 1})

    def test_unsorted_and_unmodified_inputs_with_action_normalization(self):
        levels = list(reversed(make_levels(2.0, 0.0, [(0.50, 0.5, 1), (1.50, 0.5, 1)])))
        cues = [(1.60, " DODGE "), (0.45, "Guard")]
        levels_before, cues_before = list(levels), list(cues)
        result = as_json(analyze(levels, cues))
        self.assertEqual(levels, levels_before)
        self.assertEqual(cues, cues_before)
        self.assertEqual(result["peak_times"], [0.50, 1.50])
        self.assertEqual(result["matches"], 2)
        self.assertEqual(result["offsets"], [0.05, -0.10])
        self.assertEqual([pair["action"] for pair in result["pairs"]], ["guard", "dodge"])
        self.assertEqual(result["per_action"]["guard"], {"marks": 1, "matches": 1, "misses": 0})
        self.assertEqual(result["per_action"]["dodge"], {"marks": 1, "matches": 1, "misses": 0})

    def test_invalid_inputs_are_rejected(self):
        bad_levels = [
            [(0.0, 1.2)],
            [(0.0, -0.1)],
            [(0.0, float("nan"))],
            [(0.0,)],
            [(float("inf"), 0.5)],
            [(True, 0.5)],
            [("0.0", 0.5)],
        ]
        for levels in bad_levels:
            with self.subTest(levels=levels), self.assertRaises((TypeError, ValueError)):
                analyze(levels, [])
        bad_cues = [
            [(0.0, "attack")],
            [(0.0, None)],
            [(0.0,)],
            [(float("nan"), "guard")],
        ]
        for cues in bad_cues:
            with self.subTest(cues=cues), self.assertRaises((TypeError, ValueError)):
                analyze([], cues)


if __name__ == "__main__":
    unittest.main()
