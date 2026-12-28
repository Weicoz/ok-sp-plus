"""Zero-dependency runtime i18n with weak-referenced live widget bindings."""
from __future__ import annotations

import json
import logging
from pathlib import Path
import re
from typing import Any, Callable
import weakref

try:
    from shiboken6 import isValid as _qt_is_valid
except ImportError:  # pragma: no cover - optional when running without Qt
    _qt_is_valid = None

DEFAULT_LANGUAGE = 'zh_CN'
SUPPORTED_LANGUAGES = ('zh_CN', 'en_US')
_LOCALES_DIR = Path(__file__).resolve().parent / 'locales'

_language = DEFAULT_LANGUAGE
_catalog_loaded = False
_catalog_warned = False
_strings: dict[str, str] = {}
_patterns: list[tuple[re.Pattern[str], str]] = []

_bindings: weakref.WeakKeyDictionary[Any, dict[Any, tuple[str, str, dict[str, Any]]]] = weakref.WeakKeyDictionary()
_combo_bindings: weakref.WeakKeyDictionary[Any, tuple[tuple[str, Any], ...]] = weakref.WeakKeyDictionary()
_combo_map_bindings: weakref.WeakKeyDictionary[Any, dict[Any, str]] = weakref.WeakKeyDictionary()
_callbacks: list[weakref.ref[Any]] = []


def normalize_language(value: Any) -> str:
    """Return a supported locale code, falling back to DEFAULT_LANGUAGE."""
    if value in SUPPORTED_LANGUAGES:
        return value
    return DEFAULT_LANGUAGE


def get_language() -> str:
    return _language


def _is_valid(obj: Any) -> bool:
    if obj is None:
        return False
    if _qt_is_valid is None:
        return True
    try:
        return bool(_qt_is_valid(obj))
    except TypeError:
        return True


def _warn_once(message: str, *args: Any) -> None:
    global _catalog_warned
    if not _catalog_warned:
        _catalog_warned = True
        logging.warning(message, *args)


def _load_catalog() -> None:
    global _catalog_loaded, _strings, _patterns
    if _catalog_loaded:
        return
    _catalog_loaded = True
    path = _LOCALES_DIR / 'en_US.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        _warn_once('Failed to load locale catalog %s: %s; falling back to zh_CN', path, exc)
        _strings = {}
        _patterns = []
        return
    if not isinstance(data, dict):
        _warn_once('Invalid locale catalog %s: root must be a JSON object; falling back to zh_CN', path)
        _strings = {}
        _patterns = []
        return
    raw_strings = data.get('strings', {})
    if isinstance(raw_strings, dict):
        _strings = {k: v for k, v in raw_strings.items() if isinstance(k, str) and isinstance(v, str)}
    else:
        _strings = {}
    compiled: list[tuple[re.Pattern[str], str]] = []
    raw_patterns = data.get('patterns', [])
    if isinstance(raw_patterns, list):
        for entry in raw_patterns:
            if not (isinstance(entry, (list, tuple)) and len(entry) == 2):
                continue
            pat, repl = entry
            if not (isinstance(pat, str) and isinstance(repl, str)):
                continue
            try:
                compiled.append((re.compile(pat), repl))
            except re.error as exc:
                logging.warning('Skipping invalid i18n regex %r: %s', pat, exc)
    _patterns = compiled


def _format_safe(template: str, fallback: str, kwargs: dict[str, Any]) -> str:
    if not kwargs:
        return template
    try:
        return template.format(**kwargs)
    except (KeyError, ValueError, IndexError):
        try:
            return fallback.format(**kwargs)
        except (KeyError, ValueError, IndexError):
            return fallback


def t(text: str, **kwargs: Any) -> str:
    """Translate an exact source string key, optionally formatting kwargs."""
    if _language == DEFAULT_LANGUAGE:
        return _format_safe(text, text, kwargs)
    _load_catalog()
    translated = _strings.get(text, text)
    return _format_safe(translated, text, kwargs)


def _short_run_part(text: str) -> str:
    """Localize each status field without changing the runner's raw messages."""
    if text in _strings:
        return t(text)
    for prefix in ('等待核对', '核对'):
        if text.startswith(prefix) and text[len(prefix):] in _strings:
            return t(prefix+'{target}', target=t(text[len(prefix):]))
    timeout = re.fullmatch(r'等待(.+)超时，已停止操作', text)
    if timeout and timeout[1] in _strings:
        return t('等待{target}超时，已停止操作', target=t(timeout[1]))
    for pattern, template in _SHORT_RUN_FIELDS:
        match = pattern.fullmatch(text)
        if match:
            return t(template, **match.groupdict())
    return text


_SHORT_RUN_FIELDS = (
    (re.compile(r'(?P<count>\d+) 局'), '{count} 局'),
    (re.compile(r'周功绩 (?P<value>\d+)/(?P<cap>\d+)'), '周功绩 {value}/{cap}'),
    (re.compile(r'上局 \+(?P<gain>\d+)'), '上局 +{gain}'),
    (re.compile(r'(?P<seconds>\d+) 秒'), '{seconds} 秒'),
    (re.compile(r'精力 (?P<start>\d+) → (?P<end>\d+)，余额下降，未重开，请核对精力'),
     '精力 {start} → {end}，余额下降，未重开，请核对精力'),
    (re.compile(r'结算后周功绩未增长（(?P<value>\d+)/(?P<cap>\d+)），未重开'),
     '结算后周功绩未增长（{value}/{cap}），未重开'),
)


def translate_event(text: str) -> str:
    """Translate a worker status/event message via exact lookup then regex rules."""
    if not text or _language == DEFAULT_LANGUAGE:
        return text
    _load_catalog()
    exact = _strings.get(text)
    if exact is not None:
        return exact
    # Worker adds the capture method and viewport around an otherwise
    # translatable event. Keep the method, dimensions and OCR target intact.
    status = re.fullmatch(r'(后台|前台)(运行|仅识别) · ([^·\n]+) · (.+) / (\d+ × \d+)(?: · (已去黑边|上下适配|左右适配))?', text)
    if status:
        mode, state, method, event, size, fit = status.groups()
        suffix = ' · ' + t(fit) if fit else ''
        return f'{t(mode)} · {t(state)} · {method} · {translate_event(event)} / {size}{suffix}'
    hotel = '希尔伯特旅馆 · '
    if text.startswith(hotel):
        part = text[len(hotel):]
        if part in _strings or part.startswith('速刷 · '):
            return t(hotel) + translate_event(part)
    if text.startswith('速刷 · '):
        return ' · '.join(_short_run_part(part) for part in text.split(' · '))
    if text.startswith('历练导航未通过核对 · '):
        fields = text.split(' · ', 2)
        if len(fields) == 3:
            header, target, reason = fields
            title = re.fullmatch(r'地图未确认英文副本名「(.+)」', reason)
            message = t('地图未确认英文副本名「{name}」', name=t(title[1])) if title else t(reason)
            return ' · '.join((t(header), t(target), message))
    move = re.fullmatch(r'(.+) · (\d+) 米 · (前进|靠近|向左|向右|后退|左转|右转)', text)
    if move:
        return f'{move[1]} · {move[2]} m · {t(move[3])}'
    for pattern, replacement in _patterns:
        if pattern.search(text):
            try:
                return pattern.sub(replacement, text)
            except re.error:
                continue
    return text


def _apply_binding(obj: Any, key: Any, kind: str, text: str, kwargs: dict[str, Any]) -> None:
    value = t(text, **kwargs)
    if kind == 'setter':
        key(obj, value)
    else:
        getattr(obj, key)(value)


def bind(obj: Any, setter: Callable[[Any, str], Any], text: str, **kwargs: Any) -> Any:
    """Bind an unbound setter(obj, translated_text) to a weakly referenced object."""
    entries = _bindings.get(obj)
    if entries is None:
        entries = {}
        _bindings[obj] = entries
    entries[setter] = ('setter', text, kwargs)
    if _is_valid(obj):
        setter(obj, t(text, **kwargs))
    return obj


def bind_attr(obj: Any, method_name: str, text: str, **kwargs: Any) -> Any:
    """Bind a method name on obj to a source text key without capturing obj strongly."""
    entries = _bindings.get(obj)
    if entries is None:
        entries = {}
        _bindings[obj] = entries
    entries[method_name] = ('attr', text, kwargs)
    if _is_valid(obj):
        getattr(obj, method_name)(t(text, **kwargs))
    return obj


def _apply_combo(combo: Any, entries: tuple[tuple[str, Any], ...]) -> None:
    if combo.count() == 0 and entries:
        for label_key, user_data in entries:
            combo.addItem(t(label_key), userData=user_data)
        return
    for index, (label_key, user_data) in enumerate(entries):
        if index >= combo.count():
            break
        combo.setItemText(index, t(label_key))
        if combo.itemData(index) is None and user_data is not None:
            combo.setItemData(index, user_data)


def bind_combo(combo: Any, items: Any) -> Any:
    """Bind a static ComboBox's (label_key, user_data) entries for live retranslation."""
    entries = tuple(
        (item[0], item[1]) if isinstance(item, tuple) else (item, item)
        for item in items
    )
    _combo_map_bindings.pop(combo, None)
    _combo_bindings[combo] = entries
    if _is_valid(combo):
        _apply_combo(combo, entries)
    return combo


def _apply_combo_map(combo: Any, label_map: dict[Any, str]) -> None:
    for index in range(combo.count()):
        data = combo.itemData(index)
        if data in label_map:
            combo.setItemText(index, t(label_map[data]))


def bind_combo_map(combo: Any, label_map: dict[Any, str]) -> Any:
    """Bind a mutable ComboBox whose items are looked up via itemData(i) -> label_key."""
    _combo_bindings.pop(combo, None)
    _combo_map_bindings[combo] = label_map
    if _is_valid(combo):
        _apply_combo_map(combo, label_map)
    return combo


def _make_weak_callback(callback: Callable[[], Any]) -> weakref.ref[Any]:
    if hasattr(callback, '__self__') and callback.__self__ is not None:
        return weakref.WeakMethod(callback)
    return weakref.ref(callback)


def on_change(callback: Callable[[], Any]) -> Callable[[], Any]:
    """Register a weakly referenced locale-change callback (no bare lambdas)."""
    ref = _make_weak_callback(callback)
    alive: list[weakref.ref[Any]] = []
    found = False
    for existing in _callbacks:
        if existing() is None:
            continue
        alive.append(existing)
        if existing == ref:
            found = True
    _callbacks[:] = alive
    if not found:
        _callbacks.append(ref)
    return callback


def _notify_all() -> None:
    # Snapshot every registry before iterating so callbacks can safely call bind()/on_change().
    binding_snapshot = [(obj, list(entries.items())) for obj, entries in list(_bindings.items())]
    for obj, items in binding_snapshot:
        if not _is_valid(obj):
            _bindings.pop(obj, None)
            continue
        for key, (kind, text, kwargs) in items:
            if not _is_valid(obj):
                _bindings.pop(obj, None)
                break
            _apply_binding(obj, key, kind, text, kwargs)

    combo_snapshot = list(_combo_bindings.items())
    for combo, entries in combo_snapshot:
        if not _is_valid(combo):
            _combo_bindings.pop(combo, None)
            continue
        _apply_combo(combo, entries)

    combo_map_snapshot = list(_combo_map_bindings.items())
    for combo, label_map in combo_map_snapshot:
        if not _is_valid(combo):
            _combo_map_bindings.pop(combo, None)
            continue
        _apply_combo_map(combo, label_map)

    callback_snapshot = list(_callbacks)
    dead: list[weakref.ref[Any]] = []
    for ref in callback_snapshot:
        cb = ref()
        if cb is None:
            dead.append(ref)
            continue
        owner = getattr(cb, '__self__', None)
        if owner is not None and not _is_valid(owner):
            dead.append(ref)
            continue
        if owner is None and not _is_valid(cb):
            dead.append(ref)
            continue
        cb()
    if dead:
        dead_ids = {id(ref) for ref in dead}
        _callbacks[:] = [ref for ref in _callbacks if id(ref) not in dead_ids]


def set_language(lang: str) -> str:
    """Switch active locale, lazily load en_US catalog, and notify live bindings."""
    global _language
    normalized = normalize_language(lang)
    _language = normalized
    if normalized == 'en_US':
        _load_catalog()
    _notify_all()
    return _language
