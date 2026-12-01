"""Markdown -> blocks.

Headings (# = double size, ## = tall, ### and below = bold), paragraphs, bullet / numbered /
task lists (nested), quotes, code (Font B), rules, links, images, and fenced ```qr / ```barcode
blocks. Bold maps to bold, italic and links to underline (the printer has no italic).
"""
import mistune

from . import blocks, image
from .blocks import Block, Span

_md = mistune.create_markdown(renderer=None, plugins=["strikethrough", "task_lists", "url"])


def parse(text, links="text", images=True, fetch=None, breaks=False):
    """Markdown text -> list[Block]. links: text | url (append the URL). fetch(url) -> bytes.
    breaks: a single newline inside a paragraph is a line break (notes), not a space (wrapped source)."""
    out = []
    _blocks(_md(text), out, ctx={"links": links, "images": images, "fetch": fetch, "quote": 0, "breaks": breaks})
    while out and out[-1].kind == "gap":
        out.pop()
    return out


def _inline(nodes, ctx, bold=False, ul=False):
    spans, imgs = [], []
    for n in nodes:
        t = n["type"]
        if t in ("text", "codespan"):
            spans.append(Span(n["raw"], bold, ul))
        elif t == "softbreak":
            spans.append(Span("\n" if ctx["breaks"] else " ", bold, ul))
        elif t == "linebreak":
            spans.append(Span("\n", bold, ul))
        elif t == "strong":
            s, i = _inline(n["children"], ctx, True, ul)
            spans += s
            imgs += i
        elif t in ("emphasis", "strikethrough"):
            s, i = _inline(n["children"], ctx, bold, True)
            spans += s
            imgs += i
        elif t == "link":
            s, i = _inline(n["children"], ctx, bold, True)
            spans += s
            imgs += i
            url = n["attrs"]["url"]
            if ctx["links"] == "url" and blocks.plain(s) != url:
                spans.append(Span(f" ({url})", bold, False))
        elif t == "image":
            imgs.append((n["attrs"]["url"], blocks.plain(_inline(n.get("children", []), ctx)[0])))
        elif t == "inline_html":
            continue
        else:
            spans.append(Span(n.get("raw", ""), bold, ul))
    return spans, imgs


def _image_blocks(imgs, ctx, depth=0):
    out = []
    for url, alt in imgs:
        ink = None
        if ctx["images"] and ctx["fetch"]:
            try:
                import io
                ink = image.load(io.BytesIO(ctx["fetch"](url)), max_height=1200)
            except Exception:  # unreachable or not an image: print the alt text instead
                ink = None
        if ink is not None:
            out += [Block("raster", image=ink, align="center"), Block("gap")]
        elif alt or url:
            out.append(Block("para", spans=[Span(f"[{alt or 'image'}]", underline=True)], depth=depth))
    return out


def _text_block(kind, children, ctx, **kw):
    spans, imgs = _inline(children, ctx)
    out = []
    if blocks.plain(spans).strip():
        out.append(Block(kind, spans=spans, quote=ctx["quote"], **kw))
    return out + _image_blocks(imgs, ctx, kw.get("depth", 0))


def _blocks(nodes, out, ctx, depth=0):
    for n in nodes:
        t = n["type"]
        if t == "heading":
            out += _text_block("heading", n["children"], ctx, level=n["attrs"]["level"])
            out.append(Block("gap"))
        elif t in ("paragraph", "block_text"):
            out += _text_block("para", n["children"], ctx, depth=depth)
            if t == "paragraph":
                out.append(Block("gap"))
        elif t == "list":
            _list(n, out, ctx, depth)
            if depth == 0:
                out.append(Block("gap"))
        elif t == "block_quote":
            ctx["quote"] += 1
            _blocks(n["children"], out, ctx, depth)
            ctx["quote"] -= 1
        elif t == "block_code":
            info = (n.get("attrs", {}).get("info") or "").strip().lower()
            body = n["raw"].strip("\n")
            if info == "qr":
                out += [Block("qr", text=body), Block("gap")]
            elif info in ("barcode", "code128"):
                out += [Block("barcode", text=body.splitlines()[0] if body else ""), Block("gap")]
            else:
                out += [Block("code", text=body, quote=ctx["quote"]), Block("gap")]
        elif t == "thematic_break":
            out += [Block("rule"), Block("gap")]
        elif t == "blank_line":
            continue
        elif t == "block_html":
            continue
        else:  # tables and anything else: print the source text
            raw = n.get("raw") or ""
            if raw.strip():
                out += [Block("para", spans=[Span(raw.strip())]), Block("gap")]


def _list(n, out, ctx, depth):
    ordered = n["attrs"].get("ordered", False)
    num = n["attrs"].get("start", 1) or 1
    for item in n["children"]:
        if item["type"] == "task_list_item":
            marker = "☑ " if item["attrs"].get("checked") else "☐ "
        elif ordered:
            marker = f"{num}. "
            num += 1
        else:
            marker = "• "
        first = True
        for child in item["children"]:
            if first and child["type"] in ("block_text", "paragraph"):
                out += _text_block("item", child["children"], ctx, marker=marker, depth=depth)
                first = False
            elif child["type"] == "list":
                _list(child, out, ctx, depth + 1)
            else:
                sub = []
                _blocks([child], sub, ctx, depth + 1)
                out += [b for b in sub if b.kind != "gap"]
        if first:  # empty item
            out.append(Block("item", spans=[Span("")], marker=marker, depth=depth, quote=ctx["quote"]))


def render(text, mode="auto", links="text", images=True, fetch=None, breaks=False):
    return blocks.layout(parse(text, links, images, fetch, breaks), mode)
