"""Windows WASAPI 进程 Loopback 音频采集。

仅采集指定 PID 的进程树音频，输出单声道 float32 给 ``feed(mono, sample_rate)``。
不降级到系统回环或麦克风，不写文件、不发送按键，也不依赖 comtypes。
"""

from __future__ import annotations

import ctypes
import threading
import time

import numpy as np

__all__ = ["capture"]


_WINFUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
_HRESULT = ctypes.c_long
_S_OK = 0
_E_POINTER = 0x80004003
_E_FAIL = 0x80004005
_E_NOINTERFACE = 0x80004002

_COINIT_MULTITHREADED = 0x0
_VT_BLOB = 65
_AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 1
_PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE = 0
_AUDCLNT_SHAREMODE_SHARED = 0
_AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
_AUDCLNT_STREAMFLAGS_EVENTCALLBACK = 0x00040000
_AUDCLNT_BUFFERFLAGS_SILENT = 0x2
_AUDCLNT_S_BUFFER_EMPTY = 0x08890001
_BUFFER_DURATION = 200000
_VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK = "VAD\\Process_Loopback"
_WAIT_TIMEOUT = 258
_WAIT_OBJECT_0 = 0


class _DeviceUnavailable(RuntimeError):
    """Endpoint invalidation and transient audio service errors."""


def _audio_error(where, hr):
    code = hr & 0xFFFFFFFF
    kind = _DeviceUnavailable if code in (0x88890004, 0x88890010, 0x88890026, 0x80070490) else RuntimeError
    return kind(f"{where} 失败: 0x{code:08X}")


def _wait_activation(kernel, event, stop):
    deadline = time.monotonic() + 8
    while not stop.is_set():
        result = kernel.WaitForSingleObject(event, 50)
        if result == _WAIT_OBJECT_0:
            return True
        if result != _WAIT_TIMEOUT:
            raise RuntimeError("等待进程音频激活失败")
        if time.monotonic() >= deadline:
            raise RuntimeError("等待游戏音频激活超时，请检查输出设备")
    return False


class _GUID(ctypes.Structure):
    _fields_ = (
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    )


def _guid(text):
    a, b, c, d, e = text.split("-")
    return _GUID(int(a, 16), int(b, 16), int(c, 16), (ctypes.c_ubyte * 8)(*bytes.fromhex(d + e)))


def _same_guid(left, right):
    return (
        left.Data1 == right.Data1
        and left.Data2 == right.Data2
        and left.Data3 == right.Data3
        and tuple(left.Data4) == tuple(right.Data4)
    )


_IID_IUNKNOWN = _guid("00000000-0000-0000-C000-000000000046")
_IID_IAGILE_OBJECT = _guid("94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90")
_IID_ACTIVATE_HANDLER = _guid("41D949AB-9862-444A-80F6-C261334DA5EB")
_IID_IAUDIO_CLIENT = _guid("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2")
_IID_IAUDIO_CAPTURE_CLIENT = _guid("C8ADBD64-E71E-48A0-A4DE-185C395CD317")
_HANDLER_IIDS = (_IID_IUNKNOWN, _IID_IAGILE_OBJECT, _IID_ACTIVATE_HANDLER)

_GUID_FLOAT = _guid("00000003-0000-0010-8000-00AA00389B71")
_GUID_PCM = _guid("00000001-0000-0010-8000-00AA00389B71")


class _BLOB(ctypes.Structure):
    _fields_ = (("cbSize", ctypes.c_uint32), ("pBlobData", ctypes.POINTER(ctypes.c_ubyte)))


class _PROPVARIANT(ctypes.Structure):
    _fields_ = (
        ("vt", ctypes.c_uint16),
        ("wReserved1", ctypes.c_uint16),
        ("wReserved2", ctypes.c_uint16),
        ("wReserved3", ctypes.c_uint16),
        ("blob", _BLOB),
    )


class _ProcessLoopbackParams(ctypes.Structure):
    _fields_ = (
        ("TargetProcessId", ctypes.c_uint32),
        ("ProcessLoopbackMode", ctypes.c_int),
    )


class _ActivationParams(ctypes.Structure):
    _fields_ = (
        ("ActivationType", ctypes.c_int),
        ("ProcessLoopbackParams", _ProcessLoopbackParams),
    )


class _WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = (
        ("wFormatTag", ctypes.c_uint16),
        ("nChannels", ctypes.c_uint16),
        ("nSamplesPerSec", ctypes.c_uint32),
        ("nAvgBytesPerSec", ctypes.c_uint32),
        ("nBlockAlign", ctypes.c_uint16),
        ("wBitsPerSample", ctypes.c_uint16),
        ("cbSize", ctypes.c_uint16),
    )


class _WAVEFORMATEXTENSIBLE(ctypes.Structure):
    _fields_ = (
        ("Format", _WAVEFORMATEX),
        ("wValidBitsPerSample", ctypes.c_uint16),
        ("dwChannelMask", ctypes.c_uint32),
        ("SubFormat", _GUID),
    )


_QUERY_INTERFACE = _WINFUNCTYPE(_HRESULT, ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))
_ADD_REF = _WINFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)
_RELEASE = _WINFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)
_ACTIVATE_COMPLETED = _WINFUNCTYPE(_HRESULT, ctypes.c_void_p, ctypes.c_void_p)
_GET_ACTIVATE_RESULT = _WINFUNCTYPE(
    _HRESULT, ctypes.c_void_p, ctypes.POINTER(_HRESULT), ctypes.POINTER(ctypes.c_void_p)
)
_INITIALIZE = _WINFUNCTYPE(
    _HRESULT,
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_uint32,
    ctypes.c_longlong,
    ctypes.c_longlong,
    ctypes.POINTER(_WAVEFORMATEX),
    ctypes.c_void_p,
)
_GET_MIX_FORMAT = _WINFUNCTYPE(_HRESULT, ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(_WAVEFORMATEX)))
_START = _WINFUNCTYPE(_HRESULT, ctypes.c_void_p)
_STOP = _WINFUNCTYPE(_HRESULT, ctypes.c_void_p)
_SET_EVENT_HANDLE = _WINFUNCTYPE(_HRESULT, ctypes.c_void_p, ctypes.c_void_p)
_GET_SERVICE = _WINFUNCTYPE(_HRESULT, ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))
_GET_BUFFER = _WINFUNCTYPE(
    _HRESULT,
    ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_uint32),
    ctypes.POINTER(ctypes.c_uint32),
    ctypes.POINTER(ctypes.c_uint64),
    ctypes.POINTER(ctypes.c_uint64),
)
_RELEASE_BUFFER = _WINFUNCTYPE(_HRESULT, ctypes.c_void_p, ctypes.c_uint32)


class _IUnknownVtbl(ctypes.Structure):
    _fields_ = (("QueryInterface", _QUERY_INTERFACE), ("AddRef", _ADD_REF), ("Release", _RELEASE))


class _IUnknown(ctypes.Structure):
    _fields_ = (("vtbl", ctypes.POINTER(_IUnknownVtbl)),)


class _AsyncOperationVtbl(ctypes.Structure):
    _fields_ = (
        ("QueryInterface", ctypes.c_void_p),
        ("AddRef", ctypes.c_void_p),
        ("Release", ctypes.c_void_p),
        ("GetActivateResult", _GET_ACTIVATE_RESULT),
    )


class _AsyncOperation(ctypes.Structure):
    _fields_ = (("vtbl", ctypes.POINTER(_AsyncOperationVtbl)),)


class _IAudioClientVtbl(ctypes.Structure):
    _fields_ = (
        ("QueryInterface", ctypes.c_void_p),
        ("AddRef", ctypes.c_void_p),
        ("Release", ctypes.c_void_p),
        ("Initialize", _INITIALIZE),
        ("GetBufferSize", ctypes.c_void_p),
        ("GetStreamLatency", ctypes.c_void_p),
        ("GetCurrentPadding", ctypes.c_void_p),
        ("IsFormatSupported", ctypes.c_void_p),
        ("GetMixFormat", _GET_MIX_FORMAT),
        ("GetDevicePeriod", ctypes.c_void_p),
        ("Start", _START),
        ("Stop", _STOP),
        ("Reset", ctypes.c_void_p),
        ("SetEventHandle", _SET_EVENT_HANDLE),
        ("GetService", _GET_SERVICE),
    )


class _IAudioClient(ctypes.Structure):
    _fields_ = (("vtbl", ctypes.POINTER(_IAudioClientVtbl)),)


class _IAudioCaptureClientVtbl(ctypes.Structure):
    _fields_ = (
        ("QueryInterface", ctypes.c_void_p),
        ("AddRef", ctypes.c_void_p),
        ("Release", ctypes.c_void_p),
        ("GetBuffer", _GET_BUFFER),
        ("ReleaseBuffer", _RELEASE_BUFFER),
        ("GetNextPacketSize", ctypes.c_void_p),
    )


class _IAudioCaptureClient(ctypes.Structure):
    _fields_ = (("vtbl", ctypes.POINTER(_IAudioCaptureClientVtbl)),)


class _HandlerVtbl(ctypes.Structure):
    _fields_ = (
        ("QueryInterface", _QUERY_INTERFACE),
        ("AddRef", _ADD_REF),
        ("Release", _RELEASE),
        ("ActivateCompleted", _ACTIVATE_COMPLETED),
    )


class _HandlerObject(ctypes.Structure):
    _fields_ = (("vtbl", ctypes.POINTER(_HandlerVtbl)),)


_HANDLERS = {}


def _address(ptr):
    return ptr.value if isinstance(ptr, ctypes.c_void_p) else int(ptr)


def _vtbl(ptr, cls):
    return ctypes.cast(_address(ptr), ctypes.POINTER(cls)).contents.vtbl.contents


def _com_release(ptr):
    addr = _address(ptr) if ptr is not None else 0
    if not addr:
        return
    try:
        _vtbl(addr, _IUnknown).Release(addr)
    except Exception:
        pass


def _stop_audio_client(ptr):
    addr = _address(ptr) if ptr is not None else 0
    if not addr:
        return
    try:
        _vtbl(addr, _IAudioClient).Stop(addr)
    except Exception:
        pass


class _Api:
    __slots__ = ("ole32", "mmdevapi", "kernel32")

    def __init__(self, ole32, mmdevapi, kernel32):
        self.ole32 = ole32
        self.mmdevapi = mmdevapi
        self.kernel32 = kernel32


_API = None
_API_LOCK = threading.Lock()


def _load_api():
    global _API
    with _API_LOCK:
        if _API is not None:
            return _API
        if not hasattr(ctypes, "WinDLL"):
            raise RuntimeError("Process Loopback 仅支持 Windows")
        try:
            ole32 = ctypes.WinDLL("ole32")
            mmdevapi = ctypes.WinDLL("mmdevapi")
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        except OSError as exc:
            raise RuntimeError(f"加载 WASAPI 失败: {exc}") from exc

        ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        ole32.CoInitializeEx.restype = _HRESULT
        ole32.CoUninitialize.argtypes = ()
        ole32.CoUninitialize.restype = None
        ole32.CoTaskMemFree.argtypes = (ctypes.c_void_p,)
        ole32.CoTaskMemFree.restype = None

        mmdevapi.ActivateAudioInterfaceAsync.argtypes = (
            ctypes.c_wchar_p,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(_PROPVARIANT),
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )
        mmdevapi.ActivateAudioInterfaceAsync.restype = _HRESULT

        kernel32.CreateEventW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p)
        kernel32.CreateEventW.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        kernel32.SetEvent.argtypes = (ctypes.c_void_p,)
        kernel32.SetEvent.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        kernel32.CloseHandle.restype = ctypes.c_int

        _API = _Api(ole32, mmdevapi, kernel32)
        return _API


class _ActivateHandler:
    def __init__(self, api):
        self._api = api
        self._lock = threading.Lock()
        event = api.kernel32.CreateEventW(None, 0, 0, None)
        if not event:
            raise RuntimeError("创建激活事件失败")
        self._event = event
        self._refs = 1
        self._completed = False
        self._error = None
        self._client = ctypes.c_void_p()
        self._vtbl = _HandlerVtbl()
        self._callbacks = (
            _QUERY_INTERFACE(self._query_interface),
            _ADD_REF(self._add_ref),
            _RELEASE(self._release),
            _ACTIVATE_COMPLETED(self._activate_completed),
        )
        self._vtbl.QueryInterface = self._callbacks[0]
        self._vtbl.AddRef = self._callbacks[1]
        self._vtbl.Release = self._callbacks[2]
        self._vtbl.ActivateCompleted = self._callbacks[3]
        self._vtbl_ptr = ctypes.pointer(self._vtbl)
        self._obj = _HandlerObject()
        self._obj.vtbl = self._vtbl_ptr
        self._address = ctypes.addressof(self._obj)
        _HANDLERS[self._address] = self

    @property
    def address(self):
        return self._address

    @property
    def event(self):
        return self._event

    def _retain(self):
        with self._lock:
            self._refs += 1

    def _drop_ref(self):
        event = None
        with self._lock:
            if self._refs <= 0:
                return 0
            self._refs -= 1
            if self._refs:
                return self._refs
            event = self._event
            self._event = None
            # Activation may complete after the caller stopped waiting.
            client, self._client = self._client, ctypes.c_void_p()
            _HANDLERS.pop(self._address, None)
        _com_release(client)
        if event:
            self._api.kernel32.CloseHandle(event)
        return 0

    def release(self):
        self._drop_ref()

    def _query_interface(self, this, riid, ppv):
        if not riid or not ppv:
            return _E_POINTER
        addr = _address(this)
        handler = _HANDLERS.get(addr)
        if handler is None:
            return _E_NOINTERFACE
        if not any(_same_guid(riid.contents, iid) for iid in _HANDLER_IIDS):
            ppv[0] = None
            return _E_NOINTERFACE
        with handler._lock:
            handler._refs += 1
        ppv[0] = ctypes.c_void_p(addr)
        return _S_OK

    def _add_ref(self, this):
        handler = _HANDLERS.get(_address(this))
        if handler is None:
            return 0
        with handler._lock:
            handler._refs += 1
            return handler._refs

    def _release(self, this):
        handler = _HANDLERS.get(_address(this))
        if handler is None:
            return 0
        return handler._drop_ref()

    def take_result(self):
        with self._lock:
            if not self._completed:
                raise RuntimeError("音频激活尚未完成")
            error = self._error
            client = self._client
            self._client = ctypes.c_void_p()
            return error, client

    def _activate_completed(self, this, operation):
        handler = _HANDLERS.get(_address(this))
        if handler is None:
            return _E_FAIL
        handler._retain()
        try:
            error = None
            client = ctypes.c_void_p()
            unknown = ctypes.c_void_p()
            try:
                activate_hr = _HRESULT(0)
                operation_addr = _address(operation)
                hr = _vtbl(operation_addr, _AsyncOperation).GetActivateResult(
                    operation_addr,
                    ctypes.byref(activate_hr),
                    ctypes.byref(unknown),
                )
                if hr < 0:
                    error = _audio_error("GetActivateResult", hr)
                elif activate_hr.value < 0:
                    error = _audio_error("音频激活", activate_hr.value)
                elif not unknown.value:
                    error = RuntimeError("音频激活未返回接口")
                else:
                    hr = _vtbl(unknown.value, _IUnknown).QueryInterface(
                        unknown.value,
                        ctypes.byref(_IID_IAUDIO_CLIENT),
                        ctypes.byref(client),
                    )
                    if hr < 0 or not client.value:
                        error = _audio_error("获取 IAudioClient", hr)
            except Exception as exc:
                error = RuntimeError(f"音频激活异常: {exc}")
            finally:
                _com_release(unknown)
            if error:
                _com_release(client)
                client = ctypes.c_void_p()
            with handler._lock:
                handler._error = error
                handler._client = client
                handler._completed = True
                event = handler._event
                if event:
                    handler._api.kernel32.SetEvent(event)
            return _S_OK
        finally:
            handler._drop_ref()


def _parse_format(ptr):
    fmt = ptr.contents
    tag = int(fmt.wFormatTag)
    channels = int(fmt.nChannels)
    rate = int(fmt.nSamplesPerSec)
    bits = int(fmt.wBitsPerSample)
    block = int(fmt.nBlockAlign)
    if tag == 0xFFFE:
        if int(fmt.cbSize) < 22:
            raise RuntimeError("不支持的音频格式：WAVEFORMATEXTENSIBLE 长度无效")
        ext = ctypes.cast(ptr, ctypes.POINTER(_WAVEFORMATEXTENSIBLE)).contents
        if _same_guid(ext.SubFormat, _GUID_FLOAT):
            tag = 3
        elif _same_guid(ext.SubFormat, _GUID_PCM):
            tag = 1
        else:
            raise RuntimeError("不支持的音频格式：非 PCM/float 子格式")
    if channels < 1 or rate <= 0 or bits <= 0 or bits % 8:
        raise RuntimeError("不支持的音频格式：声道、采样率或位深无效")
    width = bits // 8
    if width not in (1, 2, 3, 4) or block != channels * width:
        raise RuntimeError("不支持的音频格式：块对齐无效")
    if tag == 3:
        if width != 4:
            raise RuntimeError("不支持的音频格式：仅支持 32 位 float")
        kind = "f32"
    elif tag == 1:
        kind = {1: "u8", 2: "i16", 3: "i24", 4: "i32"}[width]
    else:
        raise RuntimeError(f"不支持的音频格式：tag=0x{tag:04X}")
    return kind, channels, rate


def _to_mono(data, frames, flags, kind, channels):
    if not frames:
        return np.zeros(0, dtype=np.float32)
    if flags & _AUDCLNT_BUFFERFLAGS_SILENT or not data:
        return np.zeros(frames, dtype=np.float32)
    count = frames * channels
    if kind == "f32":
        raw = (ctypes.c_float * count).from_address(data)
        arr = np.frombuffer(raw, dtype=np.float32)
    elif kind == "u8":
        raw = (ctypes.c_uint8 * count).from_address(data)
        arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif kind == "i16":
        raw = (ctypes.c_int16 * count).from_address(data)
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif kind == "i24":
        raw = ctypes.string_at(data, count * 3)
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        value = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        value = np.where(value & 0x800000, value - 0x1000000, value)
        arr = value.astype(np.float32) / 8388608.0
    elif kind == "i32":
        raw = (ctypes.c_int32 * count).from_address(data)
        arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise RuntimeError(f"未知音频格式: {kind}")
    arr = arr.reshape(frames, channels)
    if channels == 1:
        return arr[:, 0].astype(np.float32, copy=True)
    return arr.mean(axis=1, dtype=np.float32).astype(np.float32, copy=True)


def capture(pid: int, stop: threading.Event, feed):
    """阻塞采集指定游戏进程的音频，直到 stop 被设置或采集失败。"""
    if isinstance(pid, bool) or not isinstance(pid, (int, np.integer)):
        raise TypeError("pid 必须是正整数")
    pid = int(pid)
    if not 0 < pid <= 0xFFFFFFFF:
        raise ValueError("pid 必须是正整数")
    if not isinstance(stop, threading.Event):
        raise TypeError("stop 必须是 threading.Event")
    if not callable(feed):
        raise TypeError("feed 必须可调用")
    if stop.is_set():
        return

    for delay in (0.5, 1, 2, None):
        try:
            return _capture_once(pid, stop, feed)
        except _DeviceUnavailable:
            if stop.is_set():
                return
            if delay is None:
                raise
            if stop.wait(delay):
                return


def _capture_once(pid, stop, feed):
    api = _load_api()
    hr = api.ole32.CoInitializeEx(None, _COINIT_MULTITHREADED)
    if hr < 0:
        raise RuntimeError(f"COM 初始化失败: 0x{hr & 0xFFFFFFFF:08X}")

    handler = None
    operation = ctypes.c_void_p()
    audio_client = ctypes.c_void_p()
    capture_client = ctypes.c_void_p()
    audio_event = None
    mix_ptr = ctypes.POINTER(_WAVEFORMATEX)()
    started = False
    try:
        params = _ActivationParams()
        params.ActivationType = _AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK
        params.ProcessLoopbackParams.TargetProcessId = pid
        params.ProcessLoopbackParams.ProcessLoopbackMode = (
            _PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE
        )
        prop = _PROPVARIANT()
        prop.vt = _VT_BLOB
        prop.blob.cbSize = ctypes.sizeof(params)
        prop.blob.pBlobData = ctypes.cast(ctypes.pointer(params), ctypes.POINTER(ctypes.c_ubyte))

        handler = _ActivateHandler(api)
        hr = api.mmdevapi.ActivateAudioInterfaceAsync(
            _VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,
            ctypes.byref(_IID_IAUDIO_CLIENT),
            ctypes.byref(prop),
            handler.address,
            ctypes.byref(operation),
        )
        if hr < 0 or not operation.value:
            raise _audio_error("ActivateAudioInterfaceAsync", hr)
        if not _wait_activation(api.kernel32, handler.event, stop):
            return
        error, audio_client = handler.take_result()
        if error:
            raise error
        if stop.is_set():
            return

        client = _vtbl(audio_client, _IAudioClient)
        hr = client.GetMixFormat(audio_client, ctypes.byref(mix_ptr))
        # Process loopback is a virtual device. It can return E_NOTIMPL
        # for the endpoint mix format. Keep our own PCM buffer off CoTaskMem.
        if (hr & 0xFFFFFFFF) == 0x80004001:
            pcm = _WAVEFORMATEX(1, 2, 48000, 192000, 4, 16, 0)
            fmt = ctypes.pointer(pcm)
        elif hr < 0 or not mix_ptr:
            raise _audio_error("GetMixFormat", hr)
        else:
            fmt = mix_ptr
        kind, channels, rate = _parse_format(fmt)
        hr = client.Initialize(
            audio_client,
            _AUDCLNT_SHAREMODE_SHARED,
            _AUDCLNT_STREAMFLAGS_LOOPBACK | _AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
            _BUFFER_DURATION,
            0,
            fmt,
            None,
        )
        if hr < 0:
            raise _audio_error("IAudioClient.Initialize", hr)
        api.ole32.CoTaskMemFree(ctypes.cast(mix_ptr, ctypes.c_void_p))
        mix_ptr = ctypes.POINTER(_WAVEFORMATEX)()

        audio_event = api.kernel32.CreateEventW(None, 0, 0, None)
        if not audio_event:
            raise RuntimeError("创建音频事件失败")
        hr = client.SetEventHandle(audio_client, audio_event)
        if hr < 0:
            raise _audio_error("SetEventHandle", hr)
        hr = client.GetService(
            audio_client,
            ctypes.byref(_IID_IAUDIO_CAPTURE_CLIENT),
            ctypes.byref(capture_client),
        )
        if hr < 0 or not capture_client.value:
            raise _audio_error("GetService(IAudioCaptureClient)", hr)
        hr = client.Start(audio_client)
        if hr < 0:
            raise _audio_error("IAudioClient.Start", hr)
        started = True

        cap = _vtbl(capture_client, _IAudioCaptureClient)
        data = ctypes.c_void_p()
        frames = ctypes.c_uint32()
        flags = ctypes.c_uint32()
        device_pos = ctypes.c_uint64()
        qpc_pos = ctypes.c_uint64()
        while not stop.is_set():
            if api.kernel32.WaitForSingleObject(audio_event, 20) not in (_WAIT_OBJECT_0, _WAIT_TIMEOUT):
                raise RuntimeError("等待游戏音频数据失败")
            while not stop.is_set():
                hr = cap.GetBuffer(
                    capture_client,
                    ctypes.byref(data),
                    ctypes.byref(frames),
                    ctypes.byref(flags),
                    ctypes.byref(device_pos),
                    ctypes.byref(qpc_pos),
                )
                if hr == _AUDCLNT_S_BUFFER_EMPTY:
                    break
                if hr < 0:
                    raise _audio_error("IAudioCaptureClient.GetBuffer", hr)
                try:
                    mono = _to_mono(data.value, int(frames.value), int(flags.value), kind, channels)
                finally:
                    rel = cap.ReleaseBuffer(capture_client, frames.value)
                if rel < 0:
                    raise _audio_error("IAudioCaptureClient.ReleaseBuffer", rel)
                if not frames.value:
                    break
                if not stop.is_set():
                    feed(mono, rate)
    finally:
        if started and audio_client.value:
            _stop_audio_client(audio_client)
        _com_release(capture_client)
        _com_release(audio_client)
        _com_release(operation)
        if handler is not None:
            handler.release()
        if mix_ptr:
            api.ole32.CoTaskMemFree(ctypes.cast(mix_ptr, ctypes.c_void_p))
        if audio_event:
            api.kernel32.CloseHandle(audio_event)
        api.ole32.CoUninitialize()
