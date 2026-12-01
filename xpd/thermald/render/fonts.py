"""Font fallback chain for raster text.

Each character goes to the first font in the chain that has it; runs of characters with the
same font are shaped together by libraqm (BiDi, Hebrew niqqud, ligatures). Coverage comes
from each font's cmap, read once with fontTools and cached.
"""
import functools
import os
import unicodedata
from pathlib import Path

from PIL import ImageFont

FONT_DIR = Path(os.environ.get("THERMALD_FONTS", Path(__file__).resolve().parents[2] / "fonts"))

SYSTEM_DIRS = [os.environ.get("THERMALD_SYSFONTS", ""), "/usr/share/fonts/truetype/dejavu"]

# key -> file in FONT_DIR (or a system font dir). All OFL / free.
FONTS = {
    "rubik": "Rubik[wght].ttf",                      # default: Latin, Cyrillic, Hebrew
    "noto-hebrew": "NotoSansHebrew[wdth,wght].ttf",  # Hebrew niqqud and cantillation
    "noto": "NotoSans[wdth,wght].ttf",               # Greek, Vietnamese, more Latin/Cyrillic
    "emoji": "NotoEmoji[wght].ttf",                  # monochrome emoji (before DejaVu, which has a few)
    "dejavu": "DejaVuSans.ttf",                      # symbols, arrows, box drawing (fonts-dejavu-core)
    "dejavu-mono": "DejaVuSansMono.ttf",             # preview stand-in for the printer's Font A
    # label fonts from v1 (Latin + Cyrillic; Hebrew falls back to the chain)
    "oswald": "Oswald[wght].ttf",
    "caveat": "Caveat[wght].ttf",
    "jetbrains-mono": "JetBrainsMono[wght].ttf",
    "yanone-kaffeesatz": "YanoneKaffeesatz[wght].ttf",
}
CHAIN = ["rubik", "noto-hebrew", "noto", "emoji", "dejavu"]  # fallback order
DEFAULT = "rubik"
LABEL_FONTS = ["rubik", "oswald", "caveat", "jetbrains-mono", "yanone-kaffeesatz"]


def path(key):
    for d in [FONT_DIR] + [Path(p) for p in SYSTEM_DIRS if p]:
        if (d / FONTS[key]).exists():
            return d / FONTS[key]
    return FONT_DIR / FONTS[key]


@functools.cache
def available():
    return [k for k in CHAIN if path(k).exists()]


def exists(key):
    return key in FONTS and path(key).exists()


@functools.cache
def coverage(key):
    from fontTools.ttLib import TTFont
    with TTFont(path(key), lazy=True) as t:
        return frozenset(t.getBestCmap())


@functools.lru_cache(maxsize=64)
def font(key=DEFAULT, size=28, weight=400):
    f = ImageFont.truetype(str(path(key)), size, layout_engine=ImageFont.Layout.RAQM)
    try:
        axes = f.get_variation_axes()
    except (OSError, AttributeError):
        return f  # static font
    values = []
    for ax in axes:
        name = ax.get("name", b"")
        name = name.decode() if isinstance(name, bytes) else name
        if name.lower() == "weight":
            values.append(max(ax["minimum"], min(ax["maximum"], weight)))
        else:
            values.append(ax["default"])
    f.set_variation_by_axes(values)
    return f


def _sticky(ch):
    """Marks, joiners and variation selectors stay with the preceding character's font."""
    return unicodedata.category(ch) in ("Mn", "Me", "Cf") or ch in "︎️"


def pick(ch, current=None, primary=DEFAULT):
    """The primary font if it has ch, else the current run's font, else the first in the chain."""
    cp = ord(ch)
    for k in (primary, current):
        if k and exists(k) and cp in coverage(k):
            return k
    return next((k for k in available() if cp in coverage(k)), None)


def runs(text, primary=DEFAULT):
    """Split text into [(font key, substring)]. Marks join the current run; spaces take the
    primary font (emoji fonts have very wide spaces); characters no font has are dropped."""
    out = []
    key = None
    for ch in text:
        if key is not None and _sticky(ch):
            out[-1][1].append(ch)
            continue
        k = pick(ch, key, primary)
        if k is None:
            continue
        if k != key:
            out.append((k, [ch]))
            key = k
        else:
            out[-1][1].append(ch)
    return [(k, "".join(cs)) for k, cs in out]


def missing(text):
    """Characters no font in the chain can draw."""
    return {ch for ch in text if not ch.isspace() and not _sticky(ch) and pick(ch) is None}
