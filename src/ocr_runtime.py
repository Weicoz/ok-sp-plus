"""Lifetime and CPU shape-cache limits for OK-SP's OCR models."""
import logging
import sys
import threading
import weakref
from importlib import import_module


_lock = threading.Lock()
_engine = None
_CPU_SHAPES = 8


class _LocalOcrImport:
    """Use OpenVINO's optional no-telemetry fallback for this import only."""

    def __init__(self):
        self.owner = threading.get_ident()

    def find_spec(self, fullname, path=None, target=None):
        if fullname == "openvino_telemetry" and threading.get_ident() == self.owner:
            raise ModuleNotFoundError(fullname, name=fullname)
        return None


def _load_openvino():
    # Importing OVC alone can start an unbounded analytics request on Windows.
    # Python waits for its executor at exit, so a completed manager task hangs.
    # Leave user consent files, CI variables and other threads untouched.
    if "openvino" in sys.modules:
        return import_module("openvino")
    local = _LocalOcrImport()
    sys.meta_path.insert(0, local)
    try:
        return import_module("openvino")
    finally:
        sys.meta_path.remove(local)


def _limit_cpu_cache(engine, ov):
    # onnxocr 0.0.22 does not pass per-model properties to compile_model.
    # Rebuild only its two dynamic CPU queues before publishing this engine.
    # Never change Core, the environment, or other plugins process-wide.
    readers = (engine.text_detector, engine.text_recognizer)
    if any(not r.is_openvino or r.is_npu or r.force_shape for r in readers):
        return False
    core = ov.Core()
    replacements = []
    for reader in readers:
        model = core.read_model(model=reader.model_dir)
        model.reshape({model.inputs[0].any_name: [-1, 3, -1, -1]})
        session = core.compile_model(model=model, device_name="CPU",
                                     config={"CPU_RUNTIME_CACHE_CAPACITY": _CPU_SHAPES})
        queue = ov.AsyncInferQueue(session, jobs=len(reader._async_queue))
        queue.set_callback(reader._on_openvino_complete)
        replacements.append((reader, session, queue))
    # Leave both originals intact if either compile or callback setup fails.
    for reader, session, queue in replacements:
        reader.session, reader._async_queue = session, queue
    return True


def _build():
    ov = _load_openvino()
    from onnxocr.onnx_paddleocr import ONNXPaddleOcr
    engine = ONNXPaddleOcr(use_openvino=True, use_angle_cls=False, det_limit_side_len=960)
    try:
        _limit_cpu_cache(engine, ov)
    except Exception as exc:
        # The runtime property is optional on other OpenVINO builds.
        logging.getLogger(__name__).warning("OCR cache limit unavailable (%s)", type(exc).__name__)
    return engine


def acquire():
    """Share concurrent readers, releasing models when the last task lets go."""
    global _engine
    with _lock:
        engine = _engine() if _engine is not None else None
        if engine is None:
            engine = _build()
            _engine = weakref.ref(engine)
        return engine
