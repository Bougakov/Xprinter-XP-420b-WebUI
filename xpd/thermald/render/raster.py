"""Pillow image -> GS v 0 bands with as few bytes as possible.

Fewer bytes reach the paper sooner (and from a Mac over pyusb the printer took only ~65 KB/s):
  - runs of blank rows become ESC J feeds instead of zero bytes;
  - each band is cropped to its ink columns (byte-aligned) and placed with GS L;
  - mode "1" tobytes() is already MSB-first packed rows, so no per-pixel Python.
"""
from PIL import Image, ImageOps

from ..printer import escpos

BAND = 256          # rows per GS v 0 command
MIN_GAP = 2         # blank rows that make a band split worth it


def ink(img, dither=False):
    """Any image -> mode 1 where 1 = ink (black on paper)."""
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        img = Image.alpha_composite(bg, img)
    if img.mode != "L":
        img = img.convert("L")
    return ImageOps.invert(img).convert("1", dither=Image.Dither.FLOYDSTEINBERG if dither else Image.Dither.NONE)


def encode(inked, left=escpos.LEFT, width=escpos.WIDTH, x=0):
    """Mode-1 ink image placed x dots into the print area -> list of byte chunks (one per band).

    Leading and trailing blank rows are dropped (callers add their own spacing). The print area
    is restored to (left, width) at the end.
    """
    w, h = inked.size
    if x + w > width:
        raise ValueError(f"image is {w} dots wide at x={x}; the print area is {width}")
    bbox = inked.getbbox()
    if bbox is None:
        return []
    top, bottom = bbox[1], bbox[3]
    data = inked.tobytes()
    wb = (w + 7) // 8
    zero = bytes(wb)
    blank = [data[y * wb:(y + 1) * wb] == zero for y in range(top, bottom)]

    chunks, y = [], top
    while y < bottom:
        if blank[y - top]:  # skip a run of blank rows with ESC J
            y1 = y
            while y1 < bottom and blank[y1 - top]:
                y1 += 1
            chunks.append(escpos.feed_dots(y1 - y))
            y = y1
            continue
        y1, gap = y, 0  # extend the band until a long enough blank run or BAND rows
        while y1 < bottom and y1 - y < BAND:
            gap = gap + 1 if blank[y1 - top] else 0
            if gap >= MIN_GAP:
                y1 -= gap - 1
                break
            y1 += 1
        x0, _, x1, _ = inked.crop((0, y, w, y1)).getbbox()
        b0, b1 = x0 // 8, (x1 + 7) // 8
        rows = b"".join(data[r * wb + b0:r * wb + b1] for r in range(y, y1))
        pos = left + x + b0 * 8
        chunks.append(escpos.print_area(pos, left + width - pos) + escpos.raster(rows, b1 - b0))
        y = y1
    chunks.append(escpos.print_area(left, width))
    return chunks


def place(w, width=escpos.WIDTH, align="center"):
    """x offset for an image w dots wide."""
    return {"left": 0, "center": (width - w) // 2, "right": width - w}[align]
