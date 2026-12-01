"""Code 128 as a bitmap (an ESC/POS printer would use its native barcode command; here everything is
one raster, so the preview is the print). Code set C for even-length all-digit data (twice as
dense), code set B for any other printable ASCII. Verified by decoding with zbarimg in the tests.
"""
from PIL import Image

# Bar/space widths (modules) for symbol values 0..106; 106 = stop (13 modules, the rest 11).
PATTERNS = (
    "212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 221312 231212 112232 "
    "122132 122231 113222 123122 123221 223211 221132 221231 213212 223112 312131 311222 321122 "
    "321221 312212 322112 322211 212123 212321 232121 111323 131123 131321 112313 132113 132311 "
    "211313 231113 231311 112133 112331 132131 113123 113321 133121 313121 211331 231131 213113 "
    "213311 213131 311123 311321 331121 312113 312311 332111 314111 221411 431111 111224 111422 "
    "121124 121421 141122 141221 112214 112412 122114 122411 142112 142211 241211 221114 413111 "
    "241112 134111 111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 214121 "
    "412121 111143 111341 131141 114113 114311 411113 411311 113141 114131 311141 411131 211412 "
    "211214 211232 2331112"
).split()
START_B, START_C, STOP = 104, 105, 106
QUIET = 10  # modules of white each side

assert len(PATTERNS) == 107 and len(set(PATTERNS)) == 107
assert all(sum(map(int, p)) == 11 for p in PATTERNS[:106]) and sum(map(int, PATTERNS[STOP])) == 13


def encode(data):
    """-> list of symbol values including start, checksum and stop."""
    if not data:
        raise ValueError("data is empty")
    if data.isdigit() and len(data) % 2 == 0 and data.isascii():
        vals = [START_C] + [int(data[i:i + 2]) for i in range(0, len(data), 2)]
    else:
        bad = sorted({c for c in data if not 32 <= ord(c) <= 126})
        if bad:
            raise ValueError(f"barcodes take printable ASCII only (not {''.join(bad)!r})")
        vals = [START_B] + [ord(c) - 32 for c in data]
    check = (vals[0] + sum(i * v for i, v in enumerate(vals[1:], 1))) % 103
    return vals + [check, STOP]


def modules(data):
    """-> string of '1' (bar) / '0' (space), quiet zones included."""
    out = ["0" * QUIET]
    for v in encode(data):
        for i, w in enumerate(PATTERNS[v]):
            out.append(("1" if i % 2 == 0 else "0") * int(w))
    out.append("0" * QUIET)
    return "".join(out)


def image(data, max_width, height, module=0):
    """-> L image (black bars on white), centred in max_width. module 0 = widest that fits (<= 4)."""
    bits = modules(data)
    if not module:
        module = min(4, max_width // len(bits))
    if module < 1 or len(bits) * module > max_width:
        raise ValueError(f"too long for a barcode on this paper ({len(data)} characters)")
    img = Image.new("L", (max_width, height), 255)
    x0 = (max_width - len(bits) * module) // 2
    run = None
    for i, b in enumerate(bits + "0"):
        if b == "1" and run is None:
            run = i
        elif b == "0" and run is not None:
            img.paste(0, (x0 + run * module, 0, x0 + i * module, height))
            run = None
    return img
