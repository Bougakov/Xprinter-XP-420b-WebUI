"""Renderers: job -> ops -> ESC/POS bytes or PNG preview.

Each job type returns ops (blocks.py); `finish()` adds copies and cuts; emit.to_bytes() and
preview.png() turn ops into printer bytes and the matching preview.
"""
from . import blocks


def finish(ops, copies=1, cut="full", between=None):
    """Repeat ops for each copy with a cut after each: `between` copies (default: partial when
    cutting, else none), `cut` after the last."""
    between = between or ("partial" if cut != "none" and copies > 1 else cut)
    out = []
    for i in range(copies):
        out += ops
        out.append(blocks.Cut(cut if i == copies - 1 else between))
    return out
