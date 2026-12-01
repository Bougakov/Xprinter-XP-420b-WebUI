"""Blocks -> ops: the layout shared by every job type.

A renderer (markdown, todo, label...) produces Blocks. `layout()` turns them into ops, deciding
per block between native text (printer font, word-wrapped here by columns) and raster (Pillow).
Ops are consumed by two backends: emit.py (ESC/POS bytes) and preview.py (PNG), so the
preview shows exactly what prints.
"""
from dataclasses import dataclass, field

from ..printer import escpos, glyphs
from . import raster, text

CELL_A, CELL_B = 12, 9          # character cell widths, dots
LINE = 34                        # native line pitch, dots (printer default 1/6")
GAP = 14                         # space between blocks, dots
RASTER_PX = 30                   # raster text size matching Font A (SPEC §5.4)


# ------------------------------------------------------------------------------------- ops

@dataclass
class Span:
    text: str
    bold: bool = False
    underline: bool = False


@dataclass
class Line:
    """One printed line of native text, already wrapped."""
    spans: list
    size: tuple = (1, 1)
    font_b: bool = False
    align: str = "left"


@dataclass
class Raster:
    ink: object          # PIL mode-1 image, 1 = ink; blank rows above/below are kept as spacing
    x: int = 0


@dataclass
class Feed:
    dots: int


@dataclass
class Barcode:
    data: str
    height: int = 80
    module: int = 2
    hri: bool = True


@dataclass
class Cut:
    mode: str = "full"


# ------------------------------------------------------------------------------------- blocks

@dataclass
class Block:
    """kind: para | heading | item | code | rule | raster | qr | barcode | gap"""
    kind: str
    spans: list = field(default_factory=list)
    level: int = 0          # heading level
    marker: str = ""        # item marker: "• ", "1. ", "☐ ", "☑ "
    depth: int = 0          # list nesting / quote depth
    quote: int = 0
    text: str = ""          # code text, qr/barcode data
    image: object = None    # Raster block: mode-1 ink image
    align: str = "left"
    font_b: bool = False


def plain(spans):
    return "".join(s.text for s in spans)


# ------------------------------------------------------------------------------------- native wrap

def cells(ch, font_b=False):
    if ch in ("☐", "☑"):
        return 3 if font_b else 2   # Font B prints "[ ]" / "[x]"
    return 1


def width_cells(s, font_b=False):
    return sum(cells(ch, font_b) for ch in s)


def columns(size=(1, 1), font_b=False, width=escpos.WIDTH):
    return width // ((CELL_B if font_b else CELL_A) * size[0])


def _merge(chars):
    """[(ch, bold, underline)] -> [Span] merging equal styles."""
    out = []
    for ch, b, u in chars:
        if out and out[-1].bold == b and out[-1].underline == u:
            out[-1].text += ch
        else:
            out.append(Span(ch, b, u))
    return out


def wrap_spans(spans, cols, first="", rest="", font_b=False):
    """Greedy word wrap of styled spans into lines of at most `cols` cells.

    `first` prefixes the first line (a list marker), `rest` the continuation lines (hanging
    indent). "\\n" inside span text forces a break. Overlong words are split.
    """
    chars = [(ch, s.bold, s.underline) for s in spans for ch in s.text]
    paras, cur = [], []
    for c in chars:
        if c[0] == "\n":
            paras.append(cur)
            cur = []
        else:
            cur.append(c)
    paras.append(cur)

    lines, prefix = [], first
    for para in paras:
        words, w = [], []
        for c in para:
            if c[0] == " ":
                if w:
                    words.append(w)
                w = []
            else:
                w.append(c)
        if w:
            words.append(w)
        line, used = [], width_cells(prefix, font_b)
        for word in words:
            wl = sum(cells(c[0], font_b) for c in word)
            sep = 1 if line else 0
            if used + sep + wl <= cols:
                if sep:
                    line.append((" ", line[-1][1] and word[0][1], line[-1][2] and word[0][2]))
                line += word
                used += sep + wl
                continue
            if line:
                lines.append((prefix, line))
                prefix = rest
                line, used = [], width_cells(prefix, font_b)
            while used + wl > cols:  # overlong word: split by cells
                room = cols - used
                take, n = [], 0
                for c in word:
                    if n + cells(c[0], font_b) > room:
                        break
                    take.append(c)
                    n += cells(c[0], font_b)
                if not take:
                    break
                lines.append((prefix, take))
                prefix = rest
                word = word[len(take):]
                used = width_cells(prefix, font_b)
                wl = sum(cells(c[0], font_b) for c in word)
            line, used = word, used + wl
        lines.append((prefix, line))
        prefix = rest
    return [([Span(p)] if p else []) + _merge(l) for p, l in lines]


# ------------------------------------------------------------------------------------- layout

HEADING_SIZE = {1: (2, 2), 2: (1, 2)}


def layout(blocks, mode="auto", width=escpos.WIDTH):
    """Blocks -> ops. mode: auto (native unless unencodable) | native | raster."""
    ops, first = [], True
    for b in blocks:
        if b.kind == "gap":
            if not first:
                ops.append(Feed(GAP))
            continue
        first = False
        ops += _block(b, mode, width)
    return ops


def _needs_raster(s, mode):
    return mode == "raster" or (mode == "auto" and bool(escpos.unencodable(s)))


def _block(b, mode, width):
    quote = "│ " * b.quote
    indent = "  " * b.depth
    if b.kind in ("para", "heading", "item"):
        size = HEADING_SIZE.get(b.level, (1, 1)) if b.kind == "heading" else (1, 1)
        spans = [Span(s.text, s.bold or b.kind == "heading", s.underline) for s in b.spans]
        s = plain(spans)
        if _needs_raster(quote + b.marker + s, mode):
            return _raster_text(quote + indent + b.marker + s, size, b.kind == "heading", b.align, width)
        pre = quote + indent
        lines = wrap_spans(spans, columns(size, b.font_b, width), pre + b.marker,
                           pre + " " * width_cells(b.marker, b.font_b), b.font_b)
        return [Line(l, size, b.font_b, b.align) for l in lines]
    if b.kind == "code":
        cols = columns(font_b=True, width=width) - len(quote)
        out = []
        for raw in b.text.rstrip("\n").split("\n"):
            raw = raw.replace("\t", "    ")
            for i in range(0, max(len(raw), 1), cols):
                out.append(Line([Span(quote + raw[i:i + cols])], font_b=True))
        return out
    if b.kind == "rule":
        return [Line([Span("─" * columns(width=width))])]
    if b.kind == "raster":
        return [Raster(b.image, raster.place(b.image.width, width, b.align))]
    if b.kind == "qr":
        return [Raster(_qr_ink(b.text, width, b.level or 0), 0)]
    if b.kind == "barcode":
        return [Barcode(b.text, module=b.level or 2)]
    raise ValueError(b.kind)


def _raster_text(s, size, bold, align, width):
    st = text.Style(size=RASTER_PX * size[1], weight=700 if bold else 400,
                    align="auto" if align == "left" else align)
    return [Raster(raster.ink(text.paragraph(s, width, st)), 0)]


def _qr_ink(data, width, module=0):
    """QR as a width-wide ink image, centred; module 0 = auto (largest of 4..8 that fits ~45%)."""
    from PIL import Image
    m = escpos.qr_matrix(data)
    if not module:
        module = max(2, min(8, (width * 45 // 100) // len(m)))
    pad = 2 * module
    size = len(m) * module
    img = Image.new("1", (width, size + 2 * pad), 0)
    x0 = (width - size) // 2
    for r, row in enumerate(m):
        for c, dark in enumerate(row):
            if dark:
                img.paste(1, (x0 + c * module, pad + r * module, x0 + (c + 1) * module, pad + (r + 1) * module))
    return img


def glyph_bitmap(ch):
    """The printer's downloaded glyph as rows of bools (for the preview)."""
    hexrows = glyphs.GLYPHS[ch].split()
    w = len(hexrows[0]) * 4
    return [[bool(int(h, 16) >> (w - 1 - x) & 1) for x in range(w)] for h in hexrows]
