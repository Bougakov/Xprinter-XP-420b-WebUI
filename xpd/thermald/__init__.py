"""Vendored subset of a companion ESC/POS printer project's render engine.

Only the rasteriser (``render/``) and the ESC/POS glyph/QR helpers (``printer/``)
are used. The hardware transport is unused by xpd, which drives the XP-420B via
``xpd.transport``. See the project README ("Credits") for provenance.
"""
__all__ = ["render", "printer"]
