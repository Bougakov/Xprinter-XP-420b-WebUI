"""Labels: auto-fitted raster text in a chosen font."""
from PIL import Image, ImageDraw, ImageOps

from ..printer import escpos
from . import blocks, fonts, raster, text

MAX_HEIGHT = 400   # dots (50 mm): auto-fit cap on the continuous roll


def image(txt, font=fonts.DEFAULT, size=None, align="center", invert=False, frame=False,
          max_height=MAX_HEIGHT, weight=700, width=escpos.WIDTH, scale=100):
    """Label as an L image `width` wide. scale = % of the largest size that fits (100 = fill the
    width); invert = white on black; frame = border around it."""
    if not fonts.exists(font):
        raise ValueError(f"unknown font {font!r}; available: {', '.join(k for k in fonts.LABEL_FONTS if fonts.exists(k))}")
    pad = 16 if (invert or frame) else 0
    img = text.label(txt.strip("\n"), width - 2 * pad, max_height - 2 * pad, weight=weight, font=font,
                     size=size, align=align, scale=scale)
    if pad:
        framed = Image.new("L", (width, img.height + 2 * pad), 255)
        framed.paste(img, (pad, pad))
        img = framed
        if invert:
            img = ImageOps.invert(img)
        if frame:
            ImageDraw.Draw(img).rectangle((0, 0, img.width - 1, img.height - 1), outline=0, width=4)
    return img


def render(txt, **kw):
    return [blocks.Raster(raster.ink(image(txt, **kw)), 0)]
