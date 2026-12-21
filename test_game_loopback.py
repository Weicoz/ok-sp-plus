"""Loopback cancellation and device recovery with no system audio access."""
import threading
import unittest
from unittest.mock import Mock, patch

import game_loopback as audio


class LoopbackTests(unittest.TestCase):
    def test_activation_is_cancellable_and_bounded(self):
        kernel = Mock()
        stop = threading.Event()
        def wait(event, delay):
            self.assertEqual(delay, 50)
            stop.set()
            return audio._WAIT_TIMEOUT
        kernel.WaitForSingleObject.side_effect = wait
        self.assertFalse(audio._wait_activation(kernel, 5, stop))
        stop.clear()
        kernel.WaitForSingleObject.side_effect = None
        kernel.WaitForSingleObject.return_value = audio._WAIT_TIMEOUT
        with patch.object(audio.time, 'monotonic', side_effect=[0, 9]):
            with self.assertRaisesRegex(RuntimeError, '超时'):
                audio._wait_activation(kernel, 5, stop)

    def test_late_client_released_after_cancellation(self):
        api = Mock()
        api.kernel32.CreateEventW.return_value = 11
        handler = audio._ActivateHandler(api)
        handler._retain()
        handler.release()
        handler._client.value = 123
        with patch.object(audio, '_com_release') as release:
            handler.release()
            self.assertEqual(release.call_args.args[0].value, 123)
        api.kernel32.CloseHandle.assert_called_once_with(11)
        self.assertNotIn(handler.address, audio._HANDLERS)

    def test_device_retry_keeps_target_pid_and_stop_cancels_backoff(self):
        stop = threading.Event()
        feed = Mock()
        error = audio._audio_error('GetBuffer', 0x88890004)
        with patch.object(audio, '_capture_once', side_effect=[error, None]) as once, \
             patch.object(stop, 'wait', return_value=False):
            audio.capture(123, stop, feed)
            self.assertEqual(once.call_count, 2)
            for call in once.call_args_list:
                self.assertEqual(call.args, (123, stop, feed))
        with patch.object(audio, '_capture_once', side_effect=error) as once, \
             patch.object(stop, 'wait', return_value=True):
            audio.capture(123, stop, feed)
            once.assert_called_once()
        feed.assert_not_called()

    def test_no_retry_on_unrelated_error_and_no_pid_wraparound(self):
        with patch.object(audio, '_capture_once', side_effect=RuntimeError('format')) as once:
            with self.assertRaises(ValueError):
                audio.capture(0x100000001, threading.Event(), Mock())
            with self.assertRaisesRegex(RuntimeError, 'format'):
                audio.capture(1, threading.Event(), Mock())
            once.assert_called_once()

    def test_device_unavailable_does_not_retry_forever(self):
        stop = threading.Event()
        error = audio._audio_error('GetBuffer', 0x88890004)
        with patch.object(audio, '_capture_once', side_effect=error) as once, \
             patch.object(stop, 'wait', return_value=False):
            with self.assertRaisesRegex(RuntimeError, 'GetBuffer'):
                audio.capture(42, stop, Mock())
            self.assertEqual(once.call_count, 4)
