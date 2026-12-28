"""Read-only countdown evidence for briefly obscured hotel fights.

The caller must already have independently verified a hotel battle and handled
any combat cue. This helper can only extend a no-input wait. It cannot grant
battle, attack, skill, navigation or reward permissions.
"""
import math
import re
import cv2


SAMPLE_INTERVAL = .65
PROTECTION = 1.6


def _anchor(g, templates, key):
    x, y = map(int, templates['xy_'+key])
    target = templates[key]
    h, w = target.shape
    roi = g[y-4:y+h+4, x-4:x+w+4]
    _, q, _, (i, j) = cv2.minMaxLoc(cv2.matchTemplate(roi, target, cv2.TM_CCOEFF_NORMED))
    if q >= .72 and roi[j:j+h, i:i+w].std() >= .55*target.std():
        return x+i-4, y+j-4


def _seconds(text):
    match = re.fullmatch(r'([0-9]{1,2})[:：]([0-5][0-9])', text.strip())
    if match:
        return int(match[1])*60+int(match[2])


def read_timer(g, v, templates):
    """One already-localised line only. No full OCR detection or second pass."""
    if g is None or g.shape != (720, 1280) or v is None:
        return None
    clock = _anchor(g, templates, 'clock')
    if not clock or not _anchor(g, templates, 'exit'):
        return None
    x, y = clock
    left = x+templates['clock'].shape[1]
    roi = g[y-5:y+25, left:left+78]
    recognise = getattr(getattr(v, 'ocr', None), 'ocr', None)
    if not callable(recognise) or roi.std() < 8:
        return None
    try:
        result = recognise(cv2.cvtColor(roi, cv2.COLOR_GRAY2BGR), det=False, cls=False)
        if not result or not result[0] or len(result[0]) != 1:
            return None
        text, confidence = result[0][0]
        if isinstance(text, str) and .94 <= confidence <= 1:
            return _seconds(text)
    except (ValueError, TypeError, IndexError, RuntimeError, cv2.error):
        # A secondary signal is never a reason to abort the combat worker.
        return None


class HotelTimer:
    def __init__(self, templates=None):
        if templates is None:
            from hotel import T
            templates = T
        self._templates = templates
        self.reset()

    def reset(self):
        self._kind = ''
        self._sample = self._confirmed = self._checked = None

    def observe(self, g, now, v, *, kind):
        """Sample after warning handling only, on a verified combat frame."""
        if kind not in ('normal', 'boss') or not math.isfinite(now):
            self.reset()
            return
        if kind != self._kind or (self._checked is not None and now < self._checked):
            self.reset()
            self._kind = kind
        if self._checked is not None and now-self._checked < SAMPLE_INTERVAL:
            return
        self._checked = now
        value = read_timer(g, v, self._templates)
        if value is None:
            return
        previous = self._sample
        if value == 0:
            self._sample = self._confirmed = None
            return
        self._sample = now, value
        if previous is None:
            return
        elapsed, drop = now-previous[0], previous[1]-value
        if drop == 0:
            return  # repeated capture or integer second held; never renew
        if SAMPLE_INTERVAL <= elapsed <= 2.4 and 1 <= drop <= math.ceil(elapsed):
            self._confirmed = now
        else:
            self._confirmed = None

    def protects(self, now, *, kind):
        """Only recent observations count. Polling does not renew the hold."""
        return bool(kind == self._kind and self._confirmed is not None
                    and 0 <= now-self._confirmed < PROTECTION)
