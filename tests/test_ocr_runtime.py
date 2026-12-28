"""Variable-size OCR should not allocate two independent model sets per task."""
import gc
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import weakref
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import ocr_runtime as runtime


def reader(name):
    return SimpleNamespace(model_dir=name, is_openvino=True, is_npu=False,
                           force_shape=None, session=object(), _async_queue=[object()],
                           _on_openvino_complete=object())


class TestOfflineImport(unittest.TestCase):
    def test_import_guard_is_limited_to_its_owner_and_exact_package(self):
        guard = runtime._LocalOcrImport()
        with self.assertRaises(ModuleNotFoundError) as failure:
            guard.find_spec('openvino_telemetry')
        self.assertEqual(failure.exception.name, 'openvino_telemetry')
        for name in ('openvino', 'openvino.tools.ovc', 'openvino_telemetry_extra'):
            self.assertIsNone(guard.find_spec(name))
        with ThreadPoolExecutor(max_workers=1) as pool:
            self.assertIsNone(pool.submit(guard.find_spec, 'openvino_telemetry').result(timeout=3))

    def test_failed_import_removes_the_guard_and_propagates_the_error(self):
        initial = list(sys.meta_path)
        def fail(name):
            self.assertEqual(name, 'openvino')
            self.assertIsInstance(runtime.sys.meta_path[0], runtime._LocalOcrImport)
            raise ImportError('DLL load failed')
        with patch.object(runtime, 'sys', SimpleNamespace(modules={}, meta_path=initial.copy())), \
                patch.object(runtime, 'import_module', fail):
            with self.assertRaisesRegex(ImportError, 'DLL load failed'):
                runtime._load_openvino()
            self.assertEqual(runtime.sys.meta_path, initial)

    def test_fresh_non_ci_process_loads_cpu_without_an_import_request(self):
        # No real request and no access to the user's telemetry preferences.
        script = """
import sys, urllib.request
sys.path.insert(0, sys.argv[1])
import ocr_runtime
calls = []
def offline(*args, **kwargs):
    calls.append('urlopen')
    raise OSError('offline')
urllib.request.urlopen = offline
def no_network(name, args):
    if name in ('socket.connect', 'socket.sendto', 'socket.getaddrinfo'):
        calls.append(name)
        raise OSError('offline')
sys.addaudithook(no_network)
before = list(sys.meta_path)
ov = ocr_runtime._load_openvino()
assert ov is ocr_runtime._load_openvino()
assert ov.Core().get_property('CPU', 'SUPPORTED_PROPERTIES')
assert before == sys.meta_path
assert 'openvino_telemetry' not in sys.modules
assert not calls
"""
        with tempfile.TemporaryDirectory() as root:
            env = dict(os.environ, HOME=root, USERPROFILE=root, LOCALAPPDATA=root, APPDATA=root)
            for key in ('CI', 'JENKINS_URL', 'TF_BUILD'):
                env.pop(key, None)
            src = str(Path(runtime.__file__).resolve().parent)
            proc = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', script, src], cwd=root,
                                  env=env, capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr[-800:])


class TestOcrRuntime(unittest.TestCase):
    def setUp(self):
        self.det, self.rec = reader('det'), reader('rec')
        self.engine = SimpleNamespace(text_detector=self.det, text_recognizer=self.rec)
        self.ov = Mock()
        self.core = self.ov.Core.return_value
        self.core.read_model.return_value.inputs = [SimpleNamespace(any_name='input')]

    def test_both_models_keep_dynamic_shapes_and_asynchronous_callbacks(self):
        sessions, queues = [object(), object()], [Mock(), Mock()]
        self.core.compile_model.side_effect = sessions
        self.ov.AsyncInferQueue.side_effect = queues
        self.assertTrue(runtime._limit_cpu_cache(self.engine, self.ov))
        self.assertEqual([self.det.session, self.rec.session], sessions)
        for i, model in enumerate((self.det, self.rec)):
            self.assertIs(model._async_queue, queues[i])
            queues[i].set_callback.assert_called_once_with(model._on_openvino_complete)
            options = self.core.compile_model.call_args_list[i].kwargs
            self.assertEqual(options['device_name'], 'CPU')
            self.assertEqual(options['config'], {'CPU_RUNTIME_CACHE_CAPACITY': 8})
        self.core.read_model.return_value.reshape.assert_called_with({'input': [-1, 3, -1, -1]})

    def test_second_compile_failure_leaves_both_sessions_usable(self):
        before = [(p.session, p._async_queue) for p in (self.det, self.rec)]
        self.core.compile_model.side_effect = [object(), RuntimeError('unsupported')]
        with self.assertRaises(RuntimeError):
            runtime._limit_cpu_cache(self.engine, self.ov)
        self.assertEqual(before, [(p.session, p._async_queue) for p in (self.det, self.rec)])

    def test_never_replace_npu_static_or_non_openvino_backends(self):
        for field, value in [('is_npu', True), ('is_openvino', False), ('force_shape', (1,3,48,320))]:
            with self.subTest(field=field), patch.object(self.rec, field, value):
                self.assertFalse(runtime._limit_cpu_cache(self.engine, self.ov))
        self.ov.Core.assert_not_called()

    def test_concurrent_acquire_shares_models_without_pinning_after_idle(self):
        class Engine:
            pass
        started = threading.Barrier(4)
        created = []
        def create():
            time.sleep(.01)
            engine = Engine()
            created.append(weakref.ref(engine))
            return engine
        def acquire(_):
            started.wait(timeout=5)
            return runtime.acquire()
        with patch.object(runtime, '_engine', None), patch.object(runtime, '_build', create):
            with ThreadPoolExecutor(max_workers=4) as pool:
                group = list(pool.map(acquire, range(4)))
            self.assertEqual(len(created), 1)
            self.assertTrue(all(e is group[0] for e in group))
            del group
            gc.collect()
            self.assertIsNone(created[0]())
            runtime.acquire()
            self.assertEqual(len(created), 2)


if __name__ == '__main__':
    unittest.main()
