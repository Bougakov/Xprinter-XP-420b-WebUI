"""ESC/POS encoder, limited to what the bundled render engine needs.

`Doc` builds one job's byte stream and tracks the printer state that the text encoder depends
on (code page, font, user-defined set). The free functions return single commands.
"""
from . import glyphs

ESC, GS, DLE = b"\x1b", b"\x1d", b"\x10"

PAGE_CP866 = 17    # PC866 Cyrillic (alias 7)
PAGE_WPC1252 = 16  # Windows Latin-1 (alias 9)
PAGES = {PAGE_CP866: "cp866", PAGE_WPC1252: "cp1252"}

DOTS_PER_MM = 8
HEAD_DOTS = 640       # SW8 = 640: print area starts at the paper's left edge
MAX_FEED = 255        # ESC J limit, in motion units (= dots after motion_units())

# Content area for full-width jobs: dots 16-623, 2 mm each side. The roll needs ~±1 mm of play
# to unwind, so the paper drifts sideways between jobs (calibrate runs 2026-10-13 saw its right
# edge anywhere from dot ~630 to 640); a 1 mm margin clipped edge content.
LEFT, WIDTH = 16, 608


def u16(n):
    return bytes([n & 0xFF, (n >> 8) & 0xFF])


# ------------------------------------------------------------------------------------- commands

def init():
    return ESC + b"@"


def codepage(n):
    return ESC + b"t" + bytes([n])


def bold(on=True):
    return ESC + b"E" + bytes([1 if on else 0])


def underline(dots=1):
    """0 = off, 1 or 2 dots thick."""
    return ESC + b"-" + bytes([dots])


def size(width=1, height=1):
    """Character magnification, 1-8 each (GS !)."""
    assert 1 <= width <= 8 and 1 <= height <= 8
    return GS + b"!" + bytes([(width - 1) << 4 | (height - 1)])


def font(b=False):
    """Font A (12x24) or Font B (9x17)."""
    return ESC + b"M" + bytes([1 if b else 0])


def align(how="left"):
    return ESC + b"a" + bytes([{"left": 0, "center": 1, "right": 2}[how]])


def line_spacing(dots=None):
    """None = printer default (1/6 inch)."""
    return ESC + b"2" if dots is None else ESC + b"3" + bytes([dots])


def motion_units(dots=True):
    """GS P 203 203: ESC J / ESC 3 count in dots. The printer's default vertical unit is 1/360"."""
    return GS + b"P" + (b"\xcb\xcb" if dots else b"\x00\x00")


def print_area(left, width):
    """Content from dot `left`, `width` dots wide (GS L, GS W). Effective at the start of a line."""
    assert 0 <= left and 0 < width and left + width <= HEAD_DOTS
    return GS + b"L" + u16(left) + GS + b"W" + u16(width)


def feed_dots(n):
    """Feed n dots (n/8 mm) without printing; splits into ESC J steps of at most 255."""
    out = b""
    while n > 0:
        step = min(n, MAX_FEED)
        out += ESC + b"J" + bytes([step])
        n -= step
    return out


def feed_lines(n):
    return ESC + b"d" + bytes([n])


def cut(mode="full"):
    """GS V 0 (full) / 1 (partial). The cutter sits ~3 lines after the head: feed first."""
    return GS + b"V" + {"full": b"\x00", "partial": b"\x01"}[mode]


def raster(data, width_bytes):
    """GS v 0: packed rows (MSB = leftmost dot, 1 = black), len(data) = width_bytes * height."""
    height, rest = divmod(len(data), width_bytes)
    assert rest == 0 and 0 < width_bytes <= HEAD_DOTS // 8 and 0 < height <= 0xFFFF
    return GS + b"v0\x00" + u16(width_bytes) + u16(height) + bytes(data)


def qr_native(payload, module=6, ecc="M"):
    """Native QR code, model 2 (GS ( k). module = dot size 1-16.

    Not used for jobs: this firmware prints it at a fixed spot near the left edge, ignoring
    GS L, and splits it in two when centred (calibrate D, 2026-10-13). Doc.qr() rasters instead.
    """
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    if not 0 < len(payload) <= 7089:
        raise ValueError("QR payload must be 1-7089 bytes")
    n = len(payload) + 3
    return (GS + b"(k\x04\x001A2\x00"
            + GS + b"(k\x03\x001C" + bytes([module])
            + GS + b"(k\x03\x001E" + {"L": b"0", "M": b"1", "Q": b"2", "H": b"3"}[ecc]
            + GS + b"(k" + u16(n) + b"1P0" + payload
            + GS + b"(k\x03\x001Q0")


def code128(data, height=80, module=2, hri=True):
    """Native Code128 (GS k 73), code set B. height in dots, module = bar width 2-6."""
    if isinstance(data, str):
        data = data.encode("ascii")
    body = b"{B" + data.replace(b"{", b"{{")
    if len(body) > 255:
        raise ValueError("Code128 data too long")
    return (GS + b"h" + bytes([height]) + GS + b"w" + bytes([module]) + GS + b"H" + (b"\x02" if hri else b"\x00")
            + GS + b"k\x49" + bytes([len(body)]) + body)


# Real-time and query commands (answered on the IN endpoint)
def dle_eot(n):
    return DLE + b"\x04" + bytes([n])


def sync():
    """GS r 1: the printer answers one byte once everything before it has been processed."""
    return GS + b"r\x01"


def printer_info(n):
    """GS I: 0x41 firmware, 0x42 maker, 0x43 model, 0x44 serial ('_' + text + NUL)."""
    return GS + b"I" + bytes([n])


# ------------------------------------------------------------------------------------- text

def _clean(s):
    """Drop control characters the printer would execute; keep newlines; tabs become a space."""
    return "".join(" " if ch == "\t" else ch for ch in s.replace("\r\n", "\n")
                   if ch == "\n" or ch == "\t" or ord(ch) >= 0x20 and ord(ch) != 0x7F)


def _in_page(ch, page):
    try:
        ch.encode(PAGES[page])
        return True
    except UnicodeEncodeError:
        return False


def qr_matrix(payload, ecc="M"):
    """QR modules as rows of bools (True = dark), no quiet zone. Needs python3-qrcode."""
    import qrcode
    levels = {"L": qrcode.constants.ERROR_CORRECT_L, "M": qrcode.constants.ERROR_CORRECT_M,
              "Q": qrcode.constants.ERROR_CORRECT_Q, "H": qrcode.constants.ERROR_CORRECT_H}
    q = qrcode.QRCode(border=0, error_correction=levels[ecc])
    q.add_data(payload)
    q.make(fit=True)
    return q.get_matrix()


def pack(matrix, module, x=0):
    """Rows of bools -> GS v 0 data scaled by `module`, shifted right by x dots. Returns (data, width_bytes)."""
    wb = (x + len(matrix[0]) * module + 7) // 8
    out = bytearray()
    for mrow in matrix:
        row = bytearray(wb)
        for i, dark in enumerate(mrow):
            if dark:
                for px in range(x + i * module, x + (i + 1) * module):
                    row[px >> 3] |= 0x80 >> (px & 7)
        out += bytes(row) * module
    return bytes(out), wb


def native(ch):
    """Can the printer print this character with its own fonts (code pages or glyphs)?"""
    return ch == "\n" or ch in glyphs.SLOTS or any(_in_page(ch, p) for p in PAGES)


def unencodable(s):
    """Characters that need raster (Hebrew, emoji, CJK...)."""
    return {ch for ch in _clean(s) if not native(ch)}


class Doc:
    """One job's byte stream. Starts with ESC @, the glyph download and PC866."""

    def __init__(self, left=LEFT, width=WIDTH):
        self.buf = bytearray()
        self.page = None
        self.user = False      # ESC % 1 active
        self.font_b = False
        self.left, self.width, self.alignment = left, width, "left"
        self.init().area(left, width)

    def raw(self, b):
        self.buf += b
        return self

    def init(self):
        self.buf += init() + motion_units() + glyphs.DEFINE + codepage(PAGE_CP866)
        self.page, self.user, self.font_b, self.alignment = PAGE_CP866, False, False, "left"
        return self

    def area(self, left, width):
        self.left, self.width = left, width
        return self.raw(print_area(left, width))

    def align(self, how="left"):
        self.alignment = how
        return self.raw(align(how))

    def qr(self, payload, module=6, ecc="M", align="center"):
        """Raster QR, placed within the print area; a 2-module white band above and below."""
        m = qr_matrix(payload, ecc)
        size = len(m) * module
        if size > self.width:
            raise ValueError(f"QR is {size} dots wide; the print area is {self.width}")
        x = {"left": 0, "center": (self.width - size) // 2, "right": self.width - size}[align]
        data, wb = pack(m, module, x)
        keep = self.alignment
        self.align("left")  # x already places it; printer alignment would shift it again
        self.buf += feed_dots(2 * module) + raster(data, wb) + feed_dots(2 * module)
        return self.align(keep) if keep != "left" else self

    def font(self, b=False):
        self.font_b = b
        return self.raw(font(b))

    def _user(self, on):
        if on != self.user:
            self.buf += ESC + b"%" + (b"\x01" if on else b"\x00")
            self.user = on

    def _page(self, p):
        if p != self.page:
            self.buf += codepage(p)
            self.page = p

    def text(self, s, missing="?"):
        """Unicode text: PC866 first, WPC1252 for Western accents, glyphs for typography.

        Characters with no native form become `missing`; the renderer decides on raster
        beforehand with `unencodable()`.
        """
        for ch in _clean(s):
            if ch in glyphs.SLOTS:
                if self.font_b:
                    self._user(False)
                    if ch in glyphs.FONT_B_FALLBACK:
                        self.buf += glyphs.FONT_B_FALLBACK[ch].encode("ascii")
                        continue
                    self._page(PAGE_WPC1252)
                    self.buf += ch.encode("cp1252")
                else:
                    self._user(True)
                    self.buf += glyphs.SLOTS[ch]
                continue
            self._user(False)
            if ch < "\x80" or _in_page(ch, self.page):
                self.buf += ch.encode(PAGES[self.page])
                continue
            page = next((p for p in PAGES if _in_page(ch, p)), None)
            if page is None:
                self.buf += missing.encode("ascii")
            else:
                self._page(page)
                self.buf += ch.encode(PAGES[page])
        self._user(False)
        return self

    def line(self, s=""):
        return self.text(s + "\n")

    def __getattr__(self, name):
        """Stateless commands chain too: doc.bold().text("x").bold(False)."""
        fn = _CHAINABLE.get(name)
        if fn is None:
            raise AttributeError(name)

        def call(*a, **kw):
            self.buf += fn(*a, **kw)
            return self
        return call

    def end(self, cut_mode="full", feed=4):
        """Feed the last line past the cutter, then cut ("none" = feed only)."""
        self.buf += feed_lines(feed)
        if cut_mode != "none":
            self.buf += cut(cut_mode)
        return self

    def bytes(self):
        return bytes(self.buf)


_CHAINABLE = {f.__name__: f for f in (bold, underline, size, line_spacing, feed_dots, feed_lines,
                                      raster, code128)}
