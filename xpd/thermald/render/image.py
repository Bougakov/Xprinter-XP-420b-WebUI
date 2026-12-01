"""Photos and pictures -> dithered ink image at print width.

Speed on the H3 comes from decoding JPEGs at reduced size: draft() lets libjpeg's DCT
scaling decode a 4000x3000 photo directly at 1/4 size, so the full image never exists.
"""
from PIL import Image, ImageOps

from ..printer import escpos
from . import raster

Image.MAX_IMAGE_PIXELS = None  # bomb check is done in load(): only JPEG can be decoded at reduced size
FULL_DECODE_LIMIT = 60_000_000  # px; PNG & co. decode in full (~1 byte/px as L) on a 1 GB board


def load(src, width=escpos.WIDTH, gamma=1.4, dither=True, max_height=None, rotate=0):
    """Path or file object -> mode-1 ink image `width` dots wide (smaller images are not upscaled
    past 2x). gamma > 1 lightens midtones to offset thermal dot gain. rotate: 0/90/180/270
    clockwise, after EXIF orientation."""
    im = Image.open(src)
    if im.format != "JPEG" and im.width * im.height > FULL_DECODE_LIMIT:
        raise ValueError(f"image is too large ({im.width}x{im.height}); resize it to ~1216 px wide first")
    if im.format == "JPEG":
        im.draft("L", (width, width))  # smallest DCT scale whose both sides are >= width
    im = ImageOps.exif_transpose(im)
    if rotate % 360:
        im = im.rotate(-rotate, expand=True)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        im = Image.alpha_composite(bg, im)
    im = im.convert("L")
    w = min(width, im.width * 2)
    h = round(im.height * w / im.width)
    if max_height and h > max_height:
        w, h = round(w * max_height / h), max_height
    im = im.resize((w, h), Image.Resampling.LANCZOS, reducing_gap=2.0)
    im = ImageOps.autocontrast(im, cutoff=1)
    if gamma != 1:
        lut = [round(255 * (i / 255) ** (1 / gamma)) for i in range(256)]
        im = im.point(lut)
    return raster.ink(im, dither=dither)


def render(src, dither="fs", rotate=0, gamma=1.4, align="center"):
    """Image job -> ops. dither: fs (Floyd-Steinberg, photos) | threshold (line art, screenshots)."""
    from . import blocks
    ink = load(src, gamma=gamma if dither == "fs" else 1.0, dither=dither == "fs", rotate=rotate)
    return [blocks.Raster(ink, raster.place(ink.width, align=align))]
