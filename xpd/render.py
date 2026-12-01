"""Job -> one 1-bit image at the media's width (preview == print), and image -> TSPL.

Text jobs go through xprender (Markdown, Handjet). Label, image and QR reuse the bundled raster
helpers (they already produce plain bitmaps); barcodes are local (code128.py), because an ESC/POS printer
would use its native barcode command instead.

xprender's layout state (PAPER/LEFT/WIDTH) is module-global, so every render holds one lock.
"""
import io
import threading

from PIL import Image, ImageOps

from . import code128, tspl, xprender
from .thermald.render import blocks, fonts
from .thermald.render import image as imagemod
from .thermald.render import label as labelmod
from .thermald.render import todo as todomod

LABEL_FONTS = ["rubik", "handjet", "oswald", "caveat", "jetbrains-mono", "yanone-kaffeesatz"]
MAX_IMAGE_DOTS = 6000          # 75 cm: cap for images on continuous paper
_lock = threading.Lock()


def label_fonts():
    return [k for k in LABEL_FONTS if k in fonts.FONTS and fonts.exists(k)]


def usable_dots(media, cfg):
    """Content height that fits on one label (mirrors tspl.image_to_tspl's pagination)."""
    return round(media["label_mm"] * tspl.DPMM) - round(cfg["label_inset_mm"] * tspl.DPMM) - round(2 * tspl.DPMM)


def todo_markdown(text, title="", hide_done=False, skip_empty=True, date=True):
    md = todomod.normalize(text, hide_done, skip_empty)
    head = []
    if title:
        head.append(f"# {title}")
    if date:
        head.append(f"**{todomod.date_line(text + title)}**")
    return "\n\n".join(head + [md]) if head else md


# ---------------------------------------------------------------------------------- composing

def _strip(img, x=None):
    """Paste an L image into a full paper-width white strip (centred unless x is given)."""
    s = Image.new("L", (xprender.PAPER, img.height), 255)
    s.paste(img, ((xprender.PAPER - img.width) // 2 if x is None else x, 0))
    return s


def _caption(text):
    return _strip(xprender._rich_para([xprender.RSpan(text)], xprender.Style.body_px, xprender.Style.body_wght,
                                      xprender.WIDTH, "center"), xprender.LEFT)


def _stack(parts, gap=10):
    parts = [p for p in parts if p is not None]
    h = sum(p.height for p in parts) + gap * (len(parts) - 1)
    out = Image.new("L", (xprender.PAPER, max(h, 1)), 255)
    y = 0
    for p in parts:
        out.paste(p, (0, y))
        y += p.height + gap
    return out.convert("1", dither=Image.Dither.NONE)


def _ink_to_l(ink):
    """Bundled-engine 'ink' images are mode 1 with 1 = black; ours are black-on-white L."""
    return ImageOps.invert(ink.convert("L"))


# ---------------------------------------------------------------------------------- job types

def _label(p, source, media, cfg):
    if p["height"]:
        max_h = p["height"] * tspl.DPMM
    elif media["type"] != "continuous":
        max_h = usable_dots(media, cfg)                   # fill one label
    else:
        max_h = 50 * tspl.DPMM
    img = labelmod.image(source, font=p["font"], size=p["size"], align=p["align"], invert=p["invert"],
                         frame=p["frame"], max_height=max_h, width=xprender.WIDTH, scale=p["scale"])
    strip = _strip(img, xprender.LEFT)
    if media["type"] != "continuous" and not p["height"] and strip.height < max_h:
        # On label stock, centre the text on the label rather than leaving it at the top edge.
        full = Image.new("L", (strip.width, max_h), 255)
        full.paste(strip, (0, (max_h - strip.height) // 2))
        strip = full
    return _stack([strip])


def _image(p, blob, media, cfg):
    if blob is None:
        raise ValueError("no image file")
    max_h = usable_dots(media, cfg) if media["type"] != "continuous" and p["fit"] else MAX_IMAGE_DOTS
    fs = p["dither"] == "fs"
    try:
        if not fs and int(p["rotate"]) == 0:
            # The web UI uploads a black-and-white PNG already dithered at print size: resampling
            # it again would turn the dither pattern into moiré, so take it 1:1 when it fits.
            im = Image.open(io.BytesIO(blob))
            if im.width <= xprender.WIDTH and im.height <= max_h:
                im = ImageOps.exif_transpose(im)
                if im.mode in ("RGBA", "LA", "P"):
                    im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im.convert("RGBA"))
                bw = im.convert("L").point(lambda v: 0 if v < 128 else 255)
                return _stack([_strip(bw)])
        ink = imagemod.load(io.BytesIO(blob), width=xprender.WIDTH, gamma=p["gamma"] if fs else 1.0, dither=fs,
                            max_height=max_h, rotate=int(p["rotate"]))
    except (OSError, Image.DecompressionBombError, SyntaxError) as e:
        raise ValueError(f"can't read that image: {e}") from None
    return _stack([_strip(_ink_to_l(ink))])


def _qr(p, source):
    data = source.strip()
    try:
        ink = blocks._qr_ink(data, xprender.WIDTH, p["size"])
    except ValueError as e:
        raise ValueError(f"QR: {e}") from None
    if ink.height > xprender.WIDTH + 64:
        raise ValueError("too much data for a QR code at this size; try a smaller module size (Auto)")
    return _stack([_strip(_ink_to_l(ink)), _caption(p["caption"]) if p["caption"] else None])


def _barcode(p, source):
    data = source.strip()
    bars = code128.image(data, xprender.WIDTH, p["height"] * tspl.DPMM)
    return _stack([_strip(bars), _caption(p["caption"] or data) if p["text"] else None], gap=6)


def render_image(type_, p, source, blob, media, cfg):
    """Job -> 1-bit image PAPER wide (runs on the render thread)."""
    if type_ != "image" and not (source or "").strip():
        raise ValueError("text is empty")
    with _lock:
        xprender.configure_width(media["width_mm"])
        if type_ == "todo":
            img = xprender.render(todo_markdown(source, p["title"], p["hide_done"], p["skip_empty"], p["date"]))
        elif type_ == "markdown":
            img = xprender.render(source, links=p["links"], breaks=p["breaks"])
        elif type_ == "label":
            img = _label(p, source, media, cfg)
        elif type_ == "image":
            img = _image(p, blob, media, cfg)
        elif type_ == "qr":
            img = _qr(p, source)
        elif type_ == "barcode":
            img = _barcode(p, source)
        else:
            raise KeyError(type_)
    if img.height <= 1:
        raise ValueError("nothing to print")
    return img


# ---------------------------------------------------------------------------------- output

def to_tspl(img, media, cfg, copies=1, density=None):
    pc = cfg["printer"]
    cont = media["type"] == "continuous"
    return tspl.image_to_tspl(
        img, media=media["type"], gap_mm=(media.get("gap_mm", 0), 0), width_mm=media["width_mm"],
        density=pc["density"] if density is None else density, direction=pc["direction"], copies=copies,
        lead_mm=cfg["lead_mm"] if cont else cfg["label_inset_mm"], tail_mm=cfg["tail_mm"] if cont else 0,
        label_len_mm=media.get("label_mm"))


def preview_image(img, media, cfg):
    """-> (L image, pages, paper mm). Continuous: the content itself. Labels: each page on its
    own label-sized card, grey bands for the gaps -- so pagination is visible before printing."""
    if media["type"] == "continuous":
        mm = img.height / tspl.DPMM + cfg["lead_mm"] + cfg["tail_mm"]
        return img.convert("L"), 1, mm
    pages = tspl._paginate(img, usable_dots(media, cfg))
    lab = round(media["label_mm"] * tspl.DPMM)
    gap = max(round(media.get("gap_mm", 3) * tspl.DPMM), 8)
    inset = round(cfg["label_inset_mm"] * tspl.DPMM)
    out = Image.new("L", (img.width, len(pages) * lab + (len(pages) - 1) * gap), 200)
    for i, pg in enumerate(pages):
        card = Image.new("L", (img.width, lab), 255)
        card.paste(pg.convert("L"), (0, inset))
        out.paste(card, (0, i * (lab + gap)))
    return out, len(pages), len(pages) * (media["label_mm"] + media.get("gap_mm", 0))
