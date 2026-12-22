"""Read character-specific gauges only from a verified 1280x720 battle HUD."""
import numpy as np


def gauge(img, rid):
    """Percent fill and a lit centre sword. Missing evidence is not zero."""
    if img is None or img.shape != (720, 1280, 3):
        return None
    sword = False
    if rid == '1501':
        # The gold bar sits above HP. The central sword lights on the last stack.
        b, g, r = img[650:654, 566:747].mean(axis=0).T
        if (img[648:650, 567:740, 2].max(axis=0) > 140).mean() < .65:
            return None
        lit = (g > 145) & (r > 190) & (r - b > 50)
        blade = img[619:637, 644:649]
        sword = bool(((blade[:, :, 1] > 170) & (blade[:, :, 2] > 210)
                      & (blade[:, :, 0] < 160)).mean() > .60)
    elif rid == '1502':
        # Blue shield resource has a silver rim. Area effects may wash it out.
        b, g, r = img[654:658, 554:738].mean(axis=0).T
        if (img[659, 559:736].max(axis=1) > 100).mean() < .70:
            return None
        lit = (b > 137) & (g > 113) & (b - r > 13)
    else:
        return None
    fill = int(lit.sum())
    if (~lit[:fill]).sum() > 7 or ((b > 245) & (r > 245)).mean() > .95:
        return None
    return round(100 * fill / len(lit)), sword
