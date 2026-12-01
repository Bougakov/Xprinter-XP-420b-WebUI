"""Raster text: word-wrapped, BiDi-aware paragraphs and auto-fitted labels.

Lays out at the final pixel width (no scaling afterwards), wraps by measured width, draws
in mode L and leaves thresholding to raster.py. Output images are white with black ink.
"""
import unicodedata
from dataclasses import dataclass

from PIL import Image, ImageDraw

from . import fonts


@dataclass(frozen=True)
class Style:
    size: int = 30           # px; 30 px Rubik matches Font A's 21-dot capitals (SPEC §5.4)
    weight: int = 400        # 400 regular, 700 bold (variable fonts)
    align: str = "auto"      # auto (by direction), left, center, right
    leading: float = 1.25    # line height / size
    font: str = fonts.DEFAULT


def direction(text):
    """'rtl' if the first strong character is Hebrew/Arabic, else 'ltr'."""
    for ch in text:
        d = unicodedata.bidirectional(ch)
        if d in ("R", "AL"):
            return "rtl"
        if d == "L":
            return "ltr"
    return "ltr"


def measure(text, style):
    return sum(fonts.font(k, style.size, style.weight).getlength(s) for k, s in fonts.runs(text, style.font))


def wrap(text, width, style):
    """Greedy word wrap by measured width; a word wider than the line is split by characters."""
    lines = []
    for para in text.split("\n"):
        line = ""
        for word in para.split(" "):
            cand = f"{line} {word}" if line else word
            if measure(cand, style) <= width:
                line = cand
                continue
            if line:
                lines.append(line)
            line = ""
            while measure(word, style) > width:  # overlong word: hard break
                cut = len(word) - 1
                while cut > 1 and measure(word[:cut], style) > width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            line = word
        lines.append(line)
    return lines


def _draw_line(draw, line, y, width, style, base):
    rs = fonts.runs(line, style.font)
    if base == "rtl":
        rs = rs[::-1]  # runs in visual order; libraqm orders characters within each run
    widths = [fonts.font(k, style.size, style.weight).getlength(s) for k, s in rs]
    total = sum(widths)
    align = style.align if style.align != "auto" else ("right" if base == "rtl" else "left")
    x = {"left": 0, "center": (width - total) / 2, "right": width - total}[align]
    for (k, s), w in zip(rs, widths):
        draw.text((x, y), s, font=fonts.font(k, style.size, style.weight), fill=0, anchor="ls",
                  direction=base)
        x += w


def paragraph(text, width, style=Style()):
    """Render text into a width-wide L image, height = number of lines x line height."""
    base = direction(text)
    lines = wrap(text, width, style)
    asc, desc = fonts.font(style.font, style.size, style.weight).getmetrics()
    lh = max(round(style.size * style.leading), asc + desc)
    img = Image.new("L", (width, lh * len(lines)), 255)
    draw = ImageDraw.Draw(img)
    top = (lh - asc - desc) // 2 + asc
    for i, line in enumerate(lines):
        _draw_line(draw, line, i * lh + top, width, style, base)
    return img


def label(text, width, max_height, weight=700, font=fonts.DEFAULT, size=None, align="center",
          min_size=12, max_size=400, scale=100):
    """Lines as large as fit width x max_height (binary search on size), times scale %; or
    `size` px, never larger than what fits. Lines break only at newlines. Returns an L image
    cropped to the ink rows."""
    lines = text.split("\n")

    def fits(sz):
        st = Style(size=sz, weight=weight, font=font, leading=1.15)
        asc, desc = fonts.font(font, sz, weight).getmetrics()
        lh = max(round(sz * st.leading), asc + desc)
        return max(measure(l, st) for l in lines) <= width and lh * len(lines) <= max_height * 1.15

    lo, hi, best = min_size, max_size, min_size
    while lo <= hi:  # largest size that fits width x max_height
        mid = (lo + hi) // 2
        if fits(mid):
            best, lo = mid, mid + 1
        else:
            hi = mid - 1
    if size is None:
        size = max(min_size, round(best * scale / 100))
    size = min(size, best)  # never runs off the paper
    st = Style(size=size, weight=weight, font=font, align=align, leading=1.15)
    asc, desc = fonts.font(font, size, weight).getmetrics()
    lh = max(round(size * st.leading), asc + desc)
    img = Image.new("L", (width, lh * len(lines)), 255)
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        _draw_line(draw, line, i * lh + (lh - asc - desc) // 2 + asc, width, st, direction(line))
    box = img.point(lambda p: 255 - p).getbbox()
    return img.crop((0, box[1], width, box[3])) if box else img
