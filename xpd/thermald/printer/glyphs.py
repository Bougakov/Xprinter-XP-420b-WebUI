"""User-defined glyphs (ESC &) for an ESC/POS printer's Font A.

Drawn to the measured Font A metrics: capitals span rows 1-21 of the 24-dot cell, strokes are
at least 3 dots thick. Each glyph is 24 rows top to bottom, each row as hex (12 or 24 bits,
MSB = leftmost dot). 24-dot-wide glyphs (the square boxes) occupy two adjacent slots.
Verified on paper 2026-10-13 (tools/photos4). Glyphs are lost on ESC @, so every job re-sends
them (~560 bytes).
"""

GLYPHS = {
    "☐": "000000 000000 3ffffc 3ffffc 30000c 30000c 30000c 30000c 30000c 30000c 30000c 30000c 30000c 30000c 30000c 30000c 30000c 30000c 30000c 30000c 3ffffc 3ffffc 000000 000000",
    "☑": "000000 000000 3ffffc 3ffffc 30000c 30000c 3000ec 3001cc 3001cc 30038c 30038c 33870c 31ce0c 30ee0c 30fc0c 307c0c 30380c 30000c 30000c 30000c 3ffffc 3ffffc 000000 000000",
    "•": "000 000 000 000 000 000 000 000 000 000 000 060 0f0 1f8 1f8 0f0 060 000 000 000 000 000 000 000",
    "—": "000 000 000 000 000 000 000 000 000 000 000 000 000 fff fff fff 000 000 000 000 000 000 000 000",
    "–": "000 000 000 000 000 000 000 000 000 000 000 000 000 3fc 3fc 3fc 000 000 000 000 000 000 000 000",
    "«": "000 000 000 000 000 000 000 000 000 000 063 0c6 18c 318 630 318 18c 0c6 063 000 000 000 000 000",
    "»": "000 000 000 000 000 000 000 000 000 000 630 318 18c 0c6 063 0c6 18c 318 630 000 000 000 000 000",
    "“": "000 084 108 39c 39c 39c 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000",
    "”": "000 39c 39c 39c 108 210 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000",
    "„": "000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 39c 39c 39c 108 210 000",
    "‘": "000 010 020 070 070 070 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000",
    "’": "000 070 070 070 020 040 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000",
    "…": "000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 000 666 666 666 000 000",
}

# Font B has no user-defined set: the boxes become ASCII; the punctuation exists in WPC1252.
FONT_B_FALLBACK = {"☐": "[ ]", "☑": "[x]"}

SLOT0 = 0x21  # glyphs occupy '!' onwards in the user-defined set


def _cells(hexrows):
    """24 rows of 12*k bits -> k ESC & cells of 12 columns x 3 bytes, MSB = top dot."""
    width = len(hexrows.split()[0]) * 4
    rows = [int(h, 16) for h in hexrows.split()]
    assert len(rows) == 24 and width % 12 == 0
    cells = []
    for cell in range(width // 12):
        data = bytearray()
        for c in range(12):
            bit = 1 << (width - 1 - (cell * 12 + c))
            for b in range(3):
                byte = 0
                for i in range(8):
                    if rows[b * 8 + i] & bit:
                        byte |= 0x80 >> i
                data.append(byte)
        cells.append(bytes(data))
    return cells


def _build():
    slots, cells, code = {}, [], SLOT0
    for ch, hexrows in GLYPHS.items():
        cs = _cells(hexrows)
        slots[ch] = bytes(range(code, code + len(cs)))
        cells += cs
        code += len(cs)
    define = b"\x1b&\x03" + bytes([SLOT0, SLOT0 + len(cells) - 1]) + b"".join(b"\x0c" + c for c in cells)
    return slots, define


SLOTS, DEFINE = _build()  # char -> slot bytes; the complete ESC & download command
