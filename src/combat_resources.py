"""Read character-specific gauges only from a verified 1280x720 battle HUD."""
import cv2
import numpy as np

# The reactor meter is the disc between the four portraits. Its centre is the
# centroid of the portrait slots, so it stays put whatever the party order is.
PORTRAIT_CENTRES=((130,534),(78,606),(149,659),(196,589))
REACTOR_CENTRE=(round(sum(x for x,_ in PORTRAIT_CENTRES)/4),
                round(sum(y for _,y in PORTRAIT_CENTRES)/4))
# Measured inside the gold rim so the rim and its glow cannot count as fill.
REACTOR_RADIUS=.039      # 28 px at 720p
# Calibrated on empty / half / full captures: the gold share reads 0, 56, 99.
REACTOR_SAT=40
REACTOR_EMPTY=18         # below this the disc is empty
REACTOR_FULL=92          # above this the disc is full, with its extra glow


# All callers normalize to the 720p HUD. Sample only the 2,477 pixels in
# the disc, never allocate or convert a whole extra frame in a combat tick.
_R=REACTOR_RADIUS*720
_DISTANCE=np.arange(-int(_R),int(_R)+1)
_RY,_RX=np.nonzero(np.hypot(_DISTANCE[:,None],_DISTANCE)<=_R)
_RY+=REACTOR_CENTRE[1]-int(_R)
_RX+=REACTOR_CENTRE[0]-int(_R)


def reactor(img):
    """Approximate percent fill and a full flag for the reactor meter.

    Each character keeps its own charge and the HUD shows only the one on
    field, so this reads whoever is active. The value is deliberately rough:
    the charge surface is uneven and the full glow clips it. A frame that
    cannot be measured returns None rather than a guess.
    """
    if not isinstance(img,np.ndarray) or img.shape!=(720,1280,3):
        return None
    hsv=cv2.cvtColor(img[_RY,_RX].reshape(1,-1,3),cv2.COLOR_BGR2HSV)
    # A covered or solid frame cannot establish either empty or full.
    if np.ptp(hsv[0,:,2])<8:return None
    sat=hsv[0,:,1]
    gold=float((sat>=REACTOR_SAT).mean())
    if gold<=REACTOR_EMPTY/100:
        return 0,False
    percent=min(100,round(100*gold))
    return percent,percent>=REACTOR_FULL


def reactor_level(img):
    """'full', 'empty' or 'partial', or None when the meter cannot be read.

    ``reactor`` returns a full flag, but half and empty both read as not full.
    A script that branches on ``empty`` needs the three states kept apart.
    """
    return reactor_state(reactor(img))


def reactor_state(reading):
    if reading is None:
        return None
    percent,full=reading
    if full:
        return 'full'
    return 'empty' if percent<=REACTOR_EMPTY else 'partial'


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


def bullets(img, rid):
    """Round-mark resource such as ammo pips, as a percentage of capacity."""
    if img is None or img.shape != (720, 1280, 3):
        return None
    if rid == '1001' or rid == '1509':
        # Six bright marks left of the gravity bar. Same window as the trial.
        pips = img[639:650, 533:605].min(axis=2) > 185
        marks = pips.reshape(11, 6, 12).sum(axis=(0, 2)) > 13
        if np.any(marks[1:] & ~marks[:-1]) or pips.mean() > .61:
            return None
        count = int(marks.sum())
        # All six dark is the same picture as no HUD at all. Only report a
        # reading when the track itself is present, which shows as at least
        # one lit mark; otherwise "not full" would be true on any frame.
        if count == 0:
            return None
        return round(100 * count / 6)
    return None


# Some characters carry two bars stacked: 雾宁 has the ammo marks above and a
# charge bar below. The two are read separately so a script can branch on
# either; the slot table maps each role to the one it is configured for.
CHARGE_TRACK=(495,720)      # 720p x span of the charge track
CHARGE_ROW=655              # 720p y of the fill, one row through its middle
CHARGE_PALE=165             # the fill is brighter than the empty track
CHARGE_SAT=95               # and much less saturated


def charge(img, rid):
    """Percent fill of the charge bar under the ammo marks, or None.

    雾宁's second bar. It fills continuously rather than in pips, so the fill
    is read as the fraction of the track that is pale. A frame where the track
    cannot be located returns None rather than a guess.
    """
    if img is None or img.shape != (720, 1280, 3):
        return None
    if rid != '1001':
        return None
    row = img[CHARGE_ROW:CHARGE_ROW + 2, CHARGE_TRACK[0]:CHARGE_TRACK[1]]
    if row.size == 0:
        return None
    hsv = cv2.cvtColor(row, cv2.COLOR_BGR2HSV)
    # A single column counts as filled when either of its two rows is pale,
    # because the bar is a few pixels tall and the fill is uneven.
    pale = (hsv[..., 2] > CHARGE_PALE) & (hsv[..., 1] < CHARGE_SAT)
    filled = pale.any(axis=0)
    total = int(filled.size)
    if total < 20:
        return None
    # The track has a frame at both ends; require it so a missing bar is not
    # read as a full one.
    ends = int(pale[:, :3].any()) + int(pale[:, -3:].any())
    if ends == 0:
        return None
    return round(100 * int(filled.sum()) / total)


# 汀思黎 carries three cartridges along a lance under the HP bar. A charged
# cartridge has a pale cyan core; an empty one is just dark blue. Percent is
# the number of charged cartridges out of three.
LANCE_CARTRIDGES=((520,572),(574,616),(618,662))
LANCE_ROW=(639,654)
LANCE_CORE_V=215
LANCE_CORE_S=150
LANCE_CORE_SHARE=.30


def lance(img, rid):
    """Percent of 汀思黎's three charged cartridges, or None without a HUD."""
    if rid != '1509' or img is None or img.shape != (720, 1280, 3):
        return None
    band = img[LANCE_ROW[0]:LANCE_ROW[1], 520:662]
    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
    if (hsv[..., 2] < 130).mean() > .8:
        return None
    filled = 0
    for x0, x1 in LANCE_CARTRIDGES:
        patch = hsv[:, x0 - 520:x1 - 520]
        core = (patch[..., 2] > LANCE_CORE_V) & (patch[..., 1] < LANCE_CORE_S)
        filled += int(core.mean() >= LANCE_CORE_SHARE)
    return round(100 * filled / len(LANCE_CARTRIDGES))


# Each character carries its own resource bars under the portraits, drawn in its
# own colour at its own place. A role may have more than one: 雾宁 has ammo marks
# and a charge bar stacked. These are the readers calibrated so far; the rest are
# added one character at a time, each needing its own window measured against
# real captures. Adding a row is all a new character needs.
SLOT_READERS={
    '1501':(gauge,),
    '1502':(gauge,),
    '1001':(bullets,charge),   # ammo marks above, charge below
    '1509':(lance,),
}
# Names a script may use to pick a slot explicitly, for roles with several.
SLOT_NAMES={'ammo':bullets,'charge':charge,'gauge':gauge,'lance':lance}


def slot_meter(img,rid=None,name=None):
    """Percent of the on-field character's resource bar, or None.

    ``name`` picks one bar when the role has several, as 雾宁 does: ``ammo``
    is the marks above, ``charge`` the fill below. Without a name the role's
    first bar is read, which is the one a single-bar role has.

    ``None`` means the bar cannot be read: an uncalibrated character, a frame
    that is not a battle HUD, or a bar hidden behind an effect. A script that
    branches on this must treat None as "condition not met", never as zero.
    """
    if rid is None:
        return None
    readers=SLOT_READERS.get(rid)
    if not readers:
        return None
    if name is None:
        reader=readers[0]
    else:
        reader=SLOT_NAMES.get(name)
        if reader is None or reader not in readers:
            return None
    reading=reader(img,rid)
    if reading is None:
        return None
    return reading[0] if isinstance(reading,tuple) else reading


def slot_names(rid=None):
    """The bars this role has, in the order a script may name them."""
    readers=SLOT_READERS.get(rid) or ()
    out=[]
    for reader in readers:
        for name,fn in SLOT_NAMES.items():
            if fn is reader and name not in out:
                out.append(name)
    return tuple(out)


def slot_ready(rid=None):
    """Whether this character has a calibrated resource bar."""
    return rid in SLOT_READERS


def reactor_full(img):
    """The full flag alone, or None when the meter cannot be read."""
    reading=reactor(img)
    return None if reading is None else reading[1]
