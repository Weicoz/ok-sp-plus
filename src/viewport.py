"""Map Silver Palace client pixels and the 2560 x 1440 task canvas together."""
from dataclasses import dataclass
from math import floor
import cv2
import numpy as np


def _bars(image, pad):
    """Require two dark strips and visible content immediately inside both."""
    if pad < 3:
        return False
    step = max(1, image.shape[1] // 160)
    sample = image[:, ::step]
    stride = max(1, pad // 16)
    for edge in (sample, sample[::-1]):
        if np.max(edge[:pad-1:stride]) > 12:
            return False
        if np.mean(edge[pad+1:pad+12] > 20) < .08:
            return False
    return True


@dataclass(frozen=True)
class Viewport:
    height: int
    width: int
    # Intervals on the long/extended axis, first logical, then physical.
    vertical: bool = True
    logical: tuple = ()
    physical: tuple = ()

    @classmethod
    def detect(cls, image):
        h, w = image.shape[:2]
        if w < 1280 or h < 720 or not 1.32 <= w/h <= 2.5:
            raise ValueError('请使用至少 1280 × 720 的横向游戏窗口，比例在 4∶3 至 2.5∶1 之间')
        if abs(w/h - 16/9) < .004:
            return cls(h, w)
        vertical = w*9 < h*16
        length, base = (h, round(w*9/16)) if vertical else (w, round(h*16/9))
        extra = length - base
        offset = extra // 2
        axis = image if vertical else image.swapaxes(0, 1)
        if _bars(axis, offset):
            return cls(h, w, vertical, (0, base), (offset, offset+base))

        # At 1280x800 H/Alt stay fixed, the interaction is centred, and Tab
        # moves down 80 px. Preserve these regions at native pixel density.
        # Only resample the two intervening bands. Mirror that rule for wide HUDs.
        units, marks = ((720, (282, 330, 410, 504)) if vertical
                        else (1280, (288, 464, 816, 992)))
        a, b, c, d = (round(p*base/units) for p in marks)
        return cls(h, w, vertical, (0, a, b, c, d, base),
                   (0, a, b+offset, c+offset, d+extra, length))

    @property
    def tall_hud(self):
        """Only a vertically extended HUD needs its centred bands restored."""
        return self.vertical and len(self.logical)==6

    def centered_regions(self,native,hud,regions):
        """Restore centre-anchored 720p read regions without moving HUD controls."""
        if not self.tall_hud:return hud
        h,w=hud.shape[:2]
        if native.shape[:2]!=(self.height,self.width) or (h,w)!=(self.logical[-1],self.width):
            raise ValueError('采集尺寸已变化，请重新识别')
        offset=(self.height-h)//2
        result=hud.copy()
        for x,y,r,b in regions:
            x,r=round(x*w/1280),round(r*w/1280)
            y,b=round(y*h/720),round(b*h/720)
            result[y:b,x:r]=native[y+offset:b+offset,x:r]
        return result

    def centered_y(self,y):
        """Map a centred 720p anchor to the sampled HUD, inverse to point()."""
        if not self.tall_hud:return y
        base=self.logical[-1]
        native=y*base/720+(self.height-base)//2
        return round(np.interp(native,self.physical,self.logical)*720/base)

    @property
    def label(self):
        mode = {0: '', 2: ' · 已去黑边', 6: ' · 上下适配' if self.vertical else ' · 左右适配'}
        return f'{self.width} × {self.height}' + mode[len(self.logical)]

    def frame(self, image):
        if image.shape[:2] != (self.height, self.width):
            raise ValueError('采集尺寸已变化，请重新识别')
        if not self.logical:
            return image
        if len(self.logical) == 2:
            a, b = self.physical
            return image[a:b] if self.vertical else image[:, a:b]
        parts = []
        for i, start in enumerate(self.physical[:-1]):
            end = self.physical[i+1]
            size = self.logical[i+1] - self.logical[i]
            piece = image[start:end] if self.vertical else image[:, start:end]
            if end - start != size:
                dims = (self.width, size) if self.vertical else (size, self.height)
                piece = cv2.resize(piece, dims, interpolation=cv2.INTER_AREA)
            parts.append(piece)
        return np.concatenate(parts, axis=0 if self.vertical else 1)

    def point(self, x, y):
        px, py = x*self.width/2560, y*self.height/1440
        if self.logical:
            if self.vertical:
                py = np.interp(y*self.logical[-1]/1440, self.logical, self.physical)
            else:
                px = np.interp(x*self.logical[-1]/2560, self.logical, self.physical)
        # Half a spare pixel goes to the trailing edge, matching offset // 2.
        # Use half-up at fractional centres instead of round-to-even.
        return floor(px + .5), floor(py + .5)


def physical_shape(shape):
    if isinstance(shape, Viewport):
        return shape.height, shape.width
    return shape[:2]


def client_point(shape, point):
    # Raw tuples are used for the official launcher and its small dialogs.
    view = shape if isinstance(shape, Viewport) else Viewport(*shape[:2])
    return view.point(*point)


def task_frame(image):
    """Reduce an aligned frame to 720p without blurring small shortcut labels."""
    if image.shape[:2] == (720, 1280):
        return image
    method = cv2.INTER_CUBIC if image.shape[1] < 1920 else cv2.INTER_AREA
    return cv2.resize(image, (1280, 720), interpolation=method)


def game_frame(image):
    return Viewport.detect(image).frame(image)
