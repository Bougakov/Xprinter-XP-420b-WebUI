"""Full-page raster -> TSPL, for the Xprinter XP-420B (and TSPL-compatible label printers).

Unlike an ESC/POS receipt printer (native text streamed line by line), this printer speaks label
languages (TSPL/EPL/ZPL). TSPL is a *page* description language: you define one label, draw into
an image buffer, then PRINT. There is no "just print this text" mode. So instead of fighting it,
we render the *whole receipt to one bitmap* (reusing the bundled render pipeline, whose preview
is already the exact dot image) and send that bitmap as a single TSPL BITMAP command.

Two things this buys us:
  - Hebrew, emoji, any font, mixed RTL/LTR: already solved by the raster pipeline.
  - No wasted paper. On continuous roll (GAP 0,0) the label *length* is whatever we set it to,
    so we set it to the content height exactly -- a 3-line note feeds ~3 lines, not a whole page.

BITMAP polarity (from the TSPL/TSPL2 manual, BITMAP command): bit 0 = black dot, bit 1 = white.
PIL mode "1" tobytes() packs MSB-first with bit 1 = white (value 255), so a normal black-on-white
image converts straight to TSPL bytes -- no inversion (the opposite of ESC/POS GS v 0).
"""
import math
import socket

from PIL import Image

DPMM = 8                 # 203 dpi = 8 dots/mm
MAX_WIDTH_MM = 108       # 864-dot print head; declaring SIZE wider makes the firmware mis-centre
DEFAULT_PORT = 9100      # raw socket (JetDirect); the XP-420B listens here with a static IP


def to_1bit(img):
    """L/RGB image -> mode "1" by threshold, no dithering. This is exactly what prints, so the
    preview saves the same thing: crisp edges, no grey scatter (the vendor driver error-dithers
    anti-aliased glyphs, which is the blur to avoid)."""
    return img.convert("1", dither=Image.Dither.NONE)


def image_to_tspl(
    img,
    *,
    media="continuous",   # "continuous" (receipt roll) | "gap" | "bline"
    gap_mm=(0.0, 0.0),    # (gap/mark thickness, offset) for media="gap"/"bline"
    width_mm=None,        # label/paper width; default = image width
    density=10,           # 0..15, darkness
    speed=None,           # inch/sec, printer default if None
    direction=1,          # 0/1 feed+print orientation (1 = top of image out first, usually)
    mirror=0,
    ref_x=0,              # horizontal origin shift in dots (to counter the printer centering wide media)
    copies=1,
    lead_mm=0.0,          # blank margin above the content (for tearing off by hand), mm
    tail_mm=0.0,          # extra blank feed after content (continuous only), mm
    label_len_mm=None,    # gap/bline: the physical label length (fixed); overrides content height
):
    """A full-width L/1 image -> (prime, job): two TSPL byte streams. Send `prime` first, then
    `job` (see send_job) -- this firmware needs the SIZE set a transmission early.

    The image is treated as 1 px = 1 dot. Width is padded to a byte boundary with white so the
    padding bits (which TSPL reads as black) never print a stripe.
    """
    img = to_1bit(img)
    lead_dots = round(lead_mm * DPMM)
    wbytes = (img.width + 7) // 8

    # Declare the label no wider than the print head: SIZE > 108 mm makes this firmware place the
    # origin at the paper centre and clip the right side (seen on 110 mm media).
    label_w_mm = min(width_mm if width_mm is not None else img.width / DPMM, MAX_WIDTH_MM)

    if media == "continuous":
        gap = "GAP 0,0"
        pages = [img]                          # one long strip
        label_h_mm = (img.height + lead_dots) / DPMM + tail_mm
    else:
        gap = (f"GAP {gap_mm[0]:.2f} mm,{gap_mm[1]:.2f} mm" if media == "gap"
               else f"BLINE {gap_mm[0]:.2f} mm,{gap_mm[1]:.2f} mm" if media == "bline"
               else None)
        if gap is None:
            raise ValueError(f"media={media!r}")
        if label_len_mm is None:
            raise ValueError("gap/bline media needs label_len_mm (the physical label length)")
        label_h_mm = label_len_mm
        usable = round(label_len_mm * DPMM) - lead_dots - round(2 * DPMM)   # keep a 2 mm bottom gap
        pages = _paginate(img, usable)         # split tall content across labels at blank rows

    siz = f"SIZE {label_w_mm:.2f} mm,{label_h_mm:.2f} mm"

    # The prime: just the media geometry, sent on its own before the real job (see send_job).
    # This firmware latches the label length one job late -- CLS allocates the image buffer at
    # the *previous* SIZE -- so a job that changes SIZE in the same stream gets clipped. Setting
    # SIZE+GAP first (no CLS/PRINT: no paper moves) means the job's CLS allocates at the right
    # size. Re-sending GAP/BLINE here also clears the "last job used different media" error.
    prime = (siz + "\r\n" + gap + "\r\n").encode("ascii")

    out = bytearray()

    def cmd(s):
        out.extend(s.encode("ascii"))
        out.extend(b"\r\n")

    cmd(siz)
    cmd(gap)
    cmd(f"DENSITY {density}")
    if speed is not None:
        cmd(f"SPEED {speed}")
    cmd(f"DIRECTION {direction},{mirror}")
    cmd(f"REFERENCE {ref_x},0")

    for page in pages:                         # one CLS/BITMAP/PRINT per label (or the single strip)
        # White canvas (bit 1), content pasted lead_dots down; keeps BITMAP at 0,0.
        canvas = Image.new("1", (wbytes * 8, page.height + lead_dots), 1)
        canvas.paste(page, (0, lead_dots))
        data = canvas.tobytes()                # MSB-first rows, bit 1 = white: exactly TSPL's format
        cmd("CLS")
        out.extend(f"BITMAP 0,0,{wbytes},{canvas.height},0,".encode("ascii"))
        out.extend(data)
        out.extend(b"\r\n")
        cmd(f"PRINT 1,{copies}")
    return prime, bytes(out)


def _paginate(img, usable):
    """Split a 1-bit image into pages at most `usable` dots tall, cutting at a blank row near the
    boundary (not through text) when possible."""
    if usable <= 0 or img.height <= usable:
        return [img]
    w = img.width
    wb = (w + 7) // 8
    rows = img.tobytes()
    white = b"\xff" * wb                        # all bits 1 = all white (ignoring pad bits)
    def blank(y):
        return rows[y * wb:(y + 1) * wb] == white
    pages, y = [], 0
    while img.height - y > usable:
        cut = y + usable
        for yy in range(y + usable, y + int(usable * 0.6), -1):   # prefer a blank row to split on
            if blank(yy):
                cut = yy
                break
        pages.append(img.crop((0, y, w, cut)))
        y = cut
    pages.append(img.crop((0, y, w, img.height)))
    return pages


def send(data, host, port=DEFAULT_PORT, timeout=10.0):
    """Raw-socket one byte stream to the printer (JetDirect/port 9100)."""
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.sendall(data)


def send_job(prime, job, host, port=DEFAULT_PORT, timeout=10.0, settle=0.3):
    """Send the media prime, let the printer latch it, then send the real job -- each on its own
    connection. Works around this firmware's one-job-late SIZE latching."""
    import time
    send(prime, host, port, timeout)
    time.sleep(settle)
    send(job, host, port, timeout)


def status(host, port=DEFAULT_PORT, timeout=3.0):
    """Ask the printer for a 1-byte status with <ESC>!? (TSPL real-time status).

    Returns the raw byte or None. 0x00 = ready/normal on most TSPL firmware; bits flag
    head-open, paper-out, pause, etc. Best-effort: not all clones answer.
    """
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.sendall(b"\x1b!?")
            s.settimeout(timeout)
            r = s.recv(8)
            return r[0] if r else None
    except OSError:
        return None
