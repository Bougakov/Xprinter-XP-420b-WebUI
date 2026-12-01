#!/usr/bin/env python3
"""The Xprinter renderer: Markdown -> one 1-bit image (preview == print).

Body text is Handjet (a dot-matrix font that covers Latin + Cyrillic + Hebrew in one face), laid
out by the bundled, tested bidi/word-wrap engine (thermald/render/text.py). Code blocks stay
monospace. Everything is rendered natively at 640 dots and thresholded (no dither) -> crisp.

Handjet is used via a static grid-2 instance (xpd/fonts/Handjet-grid2[wght].ttf); weight is set
through its one remaining axis. List markers (• ☐ ☑) and symbols Handjet lacks come from the
DejaVu fallback in the font chain.

    nix-shell --run 'python3 xprender.py samples/note.md --png out/note.png'
    nix-shell --run 'python3 xprender.py samples/note.md --send 10.0.0.104'
"""
import os
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageOps

from .thermald.render import blocks, fonts, markdown
from .thermald.render import text as textmod

HERE = os.path.dirname(os.path.abspath(__file__))

# Register the Handjet body font (grid-2 static instance; abs path overrides the FONT_DIR lookup).
fonts.FONTS["handjet"] = os.path.join(HERE, "fonts", "Handjet-grid2[wght].ttf")


# ---- richer inline styling than the bundled engine's (which folds italic/link/strike all into underline).
# We keep italic, underline and strikethrough separate so the renderer can map italic to a lighter
# Handjet weight. Reuse the bundled block walker by swapping in this inline pass (markdown._inline).

@dataclass
class RSpan:
    text: str
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    code: bool = False


def _inline(nodes, ctx, bold=False, ul=False, italic=False, strike=False):
    spans, imgs = [], []
    def rec(n2, **kw):
        s, i = _inline(n2, ctx, **kw); spans.extend(s); imgs.extend(i)
    for n in nodes:
        t = n["type"]
        if t == "text":
            spans.append(RSpan(n["raw"], bold, italic, ul, strike))
        elif t == "codespan":
            spans.append(RSpan(n["raw"], bold, italic, ul, strike, code=True))
        elif t == "softbreak":
            spans.append(RSpan("\n" if ctx.get("breaks") else " ", bold, italic, ul, strike))
        elif t == "linebreak":
            spans.append(RSpan("\n", bold, italic, ul, strike))
        elif t == "strong":
            rec(n["children"], bold=True, ul=ul, italic=italic, strike=strike)
        elif t == "emphasis":
            rec(n["children"], bold=bold, ul=ul, italic=True, strike=strike)
        elif t == "strikethrough":
            rec(n["children"], bold=bold, ul=ul, italic=italic, strike=True)
        elif t == "link":
            rec(n["children"], bold=bold, ul=True, italic=italic, strike=strike)
            url = n["attrs"]["url"]
            if ctx.get("links") == "url" and "".join(s.text for s in spans[-1:]) != url:
                spans.append(RSpan(f" ({url})", bold, italic, False, strike))
        elif t == "image":
            imgs.append((n["attrs"]["url"], "".join(s.text for s in _inline(n.get("children", []), ctx)[0])))
        elif t == "inline_html":
            continue
        else:
            spans.append(RSpan(n.get("raw", ""), bold, italic, ul, strike))
    return spans, imgs


markdown._inline = _inline            # the block walker now produces RSpans


def _weight(span, base):
    return Style.bold_wght if span.bold else (Style.italic_wght if span.italic else base)

PAPER = 640            # 80 mm @ 203 dpi
LEFT, WIDTH = 16, 608  # 2 mm side margins
INDENT = 26            # per nesting level, dots
QBAR = 16             # quote bar column, dots


class Style:
    body_font = "handjet"
    body_px = 29
    body_wght = 500       # regular
    bold_wght = 900       # **bold** (big jump from 500 so it clearly reads as bold)
    italic_wght = 400     # _italic_ and block-quotes (Handjet has no true italic -> lighter weight)
    heading_px = {1: 44, 2: 37, 3: 31, 4: 29, 5: 29, 6: 29}
    heading_wght = 900
    code_font = "jetbrains-mono" if fonts.exists("jetbrains-mono") else "dejavu-mono"
    code_px = 20
    leading = 1.0         # text.paragraph line-height ratio (tight; raise for airier)
    block_gap = 10        # dots between blocks


def configure_width(mm):
    """Set the render width for the loaded media (80 mm roll, 110 mm roll, 75 mm labels, ...).
    Printable head is 108 mm / 864 dots; we clamp to that."""
    global PAPER, WIDTH
    PAPER = min(round(mm * 8), 864)
    WIDTH = PAPER - 2 * LEFT


def _group(schars):
    """[(ch, weight, ul, strike)] -> [[fontkey, weight, ul, strike, text]] runs (same style+font)."""
    runs = []
    for ch, w, u, st in schars:
        if ch.isspace():
            k = runs[-1][0] if runs else Style.body_font
        else:
            k = fonts.pick(ch, runs[-1][0] if runs else None, Style.body_font)
            if k is None:
                continue
        if runs and runs[-1][0] == k and runs[-1][1:4] == [w, u, st]:
            runs[-1][4] += ch
        else:
            runs.append([k, w, u, st, ch])
    return runs


def _measure(schars, px):
    return sum(fonts.font(k, px, w).getlength(t) for k, w, u, st, t in _group(schars))


def _schars(spans, base):
    out = []
    for s in spans:
        w = _weight(s, base)
        for ch in s.text:
            out.append((ch, w, s.underline, s.strike))
    return out


def _wrap(schars, px, avail):
    """Greedy word wrap of styled chars to `avail` dots; '\\n' forces a break."""
    words, cur = [], []
    for c in schars:
        if c[0] == "\n":
            words.append(cur); words.append("\n"); cur = []
        elif c[0] == " ":
            if cur:
                words.append(cur); cur = []
        else:
            cur.append(c)
    if cur:
        words.append(cur)
    spacew = fonts.font(Style.body_font, px, 500).getlength(" ")
    lines, line, x = [], [], 0.0
    for w in words:
        if w == "\n":
            lines.append(line); line, x = [], 0.0; continue
        ww = _measure(w, px)
        if line and x + spacew + ww > avail:
            lines.append(line); line, x = [], 0.0
        if line:
            line.append((" ", 500, False, False)); x += spacew
        line += w; x += ww
    lines.append(line)
    return lines or [[]]


def _draw(d, line, baseline, px, avail, align):
    runs = _group(line)
    widths = [fonts.font(k, px, w).getlength(t) for k, w, u, st, t in runs]
    total = sum(widths)
    al = align if align in ("left", "center", "right") else "left"
    x = {"left": 0.0, "center": (avail - total) / 2, "right": avail - total}[al]
    for (k, w, u, st, t), wd in zip(runs, widths):
        f = fonts.font(k, px, w)
        # Thermal ink spread flattens the weight difference, so bold also gets a double-strike
        # (+1 px) -- a whole extra dot of stroke that survives the bleed.
        for dx in ((0, 1) if w >= 700 else (0,)):
            d.text((round(x) + dx, baseline), t, font=f, fill=0, anchor="ls")
        if u:
            d.line((round(x), baseline + 2, round(x + wd), baseline + 2), fill=0)
        if st:
            d.line((round(x), round(baseline - px * 0.28), round(x + wd), round(baseline - px * 0.28)), fill=0)
        x += wd


def _rich_para(spans, px, base, avail, align):
    """Styled spans -> L image. Span-aware (per-run Handjet weight, underline, strike) for LTR;
    RTL (Hebrew) falls back to the bidi engine at the base weight (inline style flattened there)."""
    plain = "".join(s.text for s in spans)
    if not plain.strip():
        return Image.new("L", (max(avail, 1), 1), 255)
    if textmod.direction(plain) == "rtl":
        st = textmod.Style(size=px, weight=base, align=align, font=Style.body_font, leading=Style.leading)
        return textmod.paragraph(plain, avail, st)
    bf = fonts.font(Style.body_font, px, base)
    asc, desc = bf.getmetrics()
    lh = max(round(px * Style.leading), asc + desc)
    lines = _wrap(_schars(spans, base), px, avail)
    img = Image.new("L", (max(avail, 1), lh * len(lines)), 255)
    d = ImageDraw.Draw(img)
    top = (lh - asc - desc) // 2 + asc
    for i, line in enumerate(lines):
        _draw(d, line, i * lh + top, px, avail, align)
    return img


def _code_image(btext, quote):
    font = fonts.font(Style.code_font, Style.code_px, 400)
    cw = round(font.getlength("M"))
    asc, desc = font.getmetrics()
    chh = asc + desc
    x0 = LEFT + QBAR * quote
    cols = max(1, (WIDTH - QBAR * quote) // cw)
    rows = []
    for raw in btext.rstrip("\n").split("\n"):
        raw = raw.replace("\t", "    ")
        for i in range(0, max(len(raw), 1), cols):
            rows.append(raw[i:i + cols])
    strip = Image.new("L", (PAPER, chh * len(rows)), 255)
    d = ImageDraw.Draw(strip)
    for i, row in enumerate(rows):
        for col, ch in enumerate(row):
            d.text((x0 + col * cw, i * chh + asc), ch, font=font, fill=0, anchor="ls")
    return strip


def _item_image(spans, marker, base, avail, x, align):
    """A list item. Task/bullet markers are drawn as primitives (reliable, and consistent with
    the dot aesthetic) aligned to the first line's caps; numbers are prefixed as text."""
    font = fonts.font(Style.body_font, Style.body_px, base)
    asc, desc = font.getmetrics()
    lh = max(round(Style.body_px * Style.leading), asc + desc)
    caph = font.getbbox("0")[3] - font.getbbox("0")[1]
    baseline = (lh - asc - desc) // 2 + asc
    captop = baseline - caph

    if marker not in ("☐ ", "☑ ", "• "):          # numbered etc: plain text prefix
        return _place(_rich_para([RSpan(marker)] + list(spans), Style.body_px, base, avail, align), x)

    mw = caph + 8
    body = _rich_para(spans, Style.body_px, base, avail - mw, align)
    strip = Image.new("L", (PAPER, max(body.height, lh)), 255)
    strip.paste(body, (x + mw, 0))
    d = ImageDraw.Draw(strip)
    if marker == "• ":                                       # bullet: filled dot
        r = max(2, caph // 6)
        cy = baseline - caph // 2
        d.ellipse((x + caph // 2 - r, cy - r, x + caph // 2 + r, cy + r), fill=0)
    else:                                                         # checkbox
        s = caph
        d.rectangle((x, captop, x + s - 1, captop + s - 1), outline=0, width=max(1, s // 10))
        if marker == "☑ ":
            d.line((x + s * 0.22, captop + s * 0.52, x + s * 0.42, captop + s * 0.78), fill=0, width=max(2, s // 8))
            d.line((x + s * 0.42, captop + s * 0.78, x + s * 0.80, captop + s * 0.20), fill=0, width=max(2, s // 8))
    return strip


def _place(body, x):
    """Paste a left-rendered paragraph image into a full-width strip at x."""
    strip = Image.new("L", (PAPER, body.height), 255)
    strip.paste(body, (x, 0))
    return strip


def _quotebar(strip, quote):
    if quote:
        d = ImageDraw.Draw(strip)
        for q in range(quote):
            x = LEFT + QBAR * q + 4
            d.rectangle((x, 0, x + 2, strip.height - 1), fill=0)
    return strip


def _block_image(b):
    quote = getattr(b, "quote", 0)
    depth = getattr(b, "depth", 0)
    x = LEFT + QBAR * quote + INDENT * depth
    avail = WIDTH - QBAR * quote - INDENT * depth
    base = Style.italic_wght if quote else Style.body_wght   # quotes render lighter, per request
    if b.kind == "heading":
        px = Style.heading_px.get(b.level, Style.body_px)
        return _quotebar(_place(_rich_para(b.spans, px, Style.heading_wght, WIDTH - QBAR * quote, b.align),
                                LEFT + QBAR * quote), quote)
    if b.kind == "para":
        return _quotebar(_place(_rich_para(b.spans, Style.body_px, base, avail, b.align), x), quote)
    if b.kind == "item":
        return _quotebar(_item_image(b.spans, b.marker, base, avail, x, b.align), quote)
    if b.kind == "code":
        return _quotebar(_code_image(b.text, quote), quote)
    if b.kind == "rule":
        s = Image.new("L", (PAPER, Style.body_px // 2 + 2), 255)
        ImageDraw.Draw(s).line((LEFT, s.height // 2, LEFT + WIDTH - 1, s.height // 2), fill=0, width=2)
        return s
    if b.kind == "qr":
        ink = blocks._qr_ink(b.text, WIDTH, b.level or 0)
        return _place(ImageOps.invert(ink.convert("L")), LEFT)
    if b.kind == "barcode":
        return _place(_rich_para([RSpan(b.text)], Style.body_px, base, avail, b.align), x)  # TODO: Code128
    if b.kind == "raster":
        return _place(ImageOps.invert(b.image.convert("L")), LEFT + blocks.raster.place(b.image.width, WIDTH, b.align))
    return None


def render(text, links="text", breaks=False):
    """Markdown -> 1-bit image (PAPER wide, preview == print). `breaks`: a single newline is a
    line break (phone typing) rather than CommonMark's soft wrap."""
    strips, first = [], True
    for b in markdown.parse(text, links=links, images=False, breaks=breaks):
        if b.kind == "gap":
            if not first:
                strips.append(Image.new("L", (PAPER, Style.block_gap), 255))
            continue
        im = _block_image(b)
        if im is not None:
            strips.append(im)
            first = False
    h = sum(s.height for s in strips) or 1
    out = Image.new("L", (PAPER, h), 255)
    y = 0
    for s in strips:
        out.paste(s, (0, y))
        y += s.height
    return out.convert("1", dither=Image.Dither.NONE)


if __name__ == "__main__":
    import argparse

    from . import tspl
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("file", nargs="?")
    ap.add_argument("--body", type=int, default=Style.body_px)
    ap.add_argument("--wght", type=int, default=Style.body_wght)
    ap.add_argument("--leading", type=float, default=Style.leading)
    ap.add_argument("--width-mm", type=float, default=80, help="media width (80, 110, 75, ...)")
    ap.add_argument("--media", choices=["continuous", "gap", "bline"], default="continuous")
    ap.add_argument("--gap-mm", type=float, default=3.0, help="gap/mark size for gap|bline media")
    ap.add_argument("--label-mm", type=float, default=None, help="physical label length (gap|bline)")
    ap.add_argument("--lead-mm", type=float, default=15.0)
    ap.add_argument("--tail-mm", type=float, default=3.0)
    ap.add_argument("--density", type=int, default=10)
    ap.add_argument("--png")
    ap.add_argument("--send", metavar="HOST[:PORT]")
    a = ap.parse_args()
    Style.body_px, Style.body_wght, Style.leading = a.body, a.wght, a.leading
    configure_width(a.width_mm)
    sample = """\
# Shopping & MINI

Обычный абзац с **полужирным**, _курсивом_ и ~~зачёркнутым~~. A [link](https://x) is underlined.

## To-do
- [x] Калибровка **датчика**
- [ ] Печать на 80 мм ленте
- [ ] Hebrew: שלום עולם

> Цитата в одну строку, _с акцентом_

```
def dpi(mm): return mm * 8
```

---
"""
    txt = open(a.file).read() if a.file else sample
    img = render(txt)
    print(f"-> {img.size[0]}x{img.size[1]} dots (~{img.size[1]/8:.0f} mm)")
    if a.png:
        os.makedirs(os.path.dirname(a.png) or ".", exist_ok=True)
        img.save(a.png); print("wrote", a.png)
    if a.send:
        host, _, port = a.send.partition(":")
        # Continuous wants the tear margin; labels don't -- the inter-label gap gives the peel edge,
        # so just a 2 mm safety inset. Content taller than one label is paginated in tspl.
        lead = a.lead_mm if a.media == "continuous" else 2
        prime, job = tspl.image_to_tspl(
            img, media=a.media, gap_mm=(a.gap_mm, 0), width_mm=a.width_mm, density=a.density,
            lead_mm=lead, tail_mm=a.tail_mm, label_len_mm=a.label_mm)
        tspl.send_job(prime, job, host, int(port) if port else tspl.DEFAULT_PORT)
        print(f"sent to {a.send} ({a.media}, {a.width_mm:.0f} mm wide)")
