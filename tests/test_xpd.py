"""xpd end to end over HTTP, with a fake printer (no hardware)."""
import asyncio
import io

import shutil
import subprocess

import pytest
from PIL import Image

from xpd import config, history, jobs, server
from xpd.transport import TransportError


class FakePrinter:
    def __init__(self):
        self.online, self.fail, self.sent = True, False, []
        self.dry_run = False

    def probe(self):
        return ("usb", "XP-420B") if self.online else (None, "")

    def send(self, prime, job, timeout=30.0):
        if self.fail or not self.online:
            raise TransportError("boom" if self.fail else "printer not reachable")
        self.sent.append((prime, job, "net"))
        return "net"


@pytest.fixture
def printer():
    return FakePrinter()


@pytest.fixture
async def client(aiohttp_client, tmp_path, printer):
    cfg = config.load(None, state={"dir": str(tmp_path)}, printer={"status_interval": 0.05})
    q = jobs.Queue(cfg, history.History(str(tmp_path)), printer=printer)
    c = await aiohttp_client(server.make_app(q))
    c.queue = q
    return c


async def test_print_note_prime_then_job(client, printer):
    r = await client.post("/api/print?wait=5", json={"text": "# Hi\n\nПривет **мир**"})
    assert r.status == 200, await r.text()
    j = await r.json()
    assert j["state"] == "done" and j["type"] == "markdown" and j["media"] == "roll80"
    prime, job, link = printer.sent[0]
    assert link == "net"
    assert prime.startswith(b"SIZE 80.00 mm,") and b"GAP 0,0" in prime and b"CLS" not in prime
    assert b"BITMAP 0,0,80," in job and job.rstrip().endswith(b"PRINT 1,1")


async def test_todo_autodetect_and_text_plain(client, printer):
    r = await client.post("/api/print?wait=5", data="- [ ] milk\n- [x] eggs", headers={"Content-Type": "text/plain"})
    j = await r.json()
    assert j["type"] == "todo" and j["state"] == "done"


async def test_preview_png_widths_and_labels(client):
    r = await client.post("/api/print/markdown/preview", json={"text": "x", "media": "roll110"})
    im = Image.open(io.BytesIO(await r.read()))
    assert im.width == 864 and r.headers["X-Pages"] == "1"
    long = "\n\n".join(f"line {i}" for i in range(80))
    r = await client.post("/api/print/markdown/preview", json={"text": long, "media": "label75x120"})
    im = Image.open(io.BytesIO(await r.read()))
    pages = int(r.headers["X-Pages"])
    assert im.width == 600 and pages >= 2
    assert im.height == pages * 960 + (pages - 1) * 24   # 120 mm labels, 3 mm grey gaps


async def test_label_job_paginates(client, printer):
    long = "\n\n".join(f"line {i}" for i in range(80))
    r = await client.post("/api/print/markdown?wait=5", json={"text": long, "media": "label75x120", "copies": 2})
    assert (await r.json())["state"] == "done"
    prime, job, _ = printer.sent[0]
    assert prime == b"SIZE 75.00 mm,120.00 mm\r\nGAP 3.00 mm,0.00 mm\r\n"
    assert job.count(b"PRINT 1,2") >= 2


async def test_loaded_media_is_the_default(client, printer):
    r = await client.put("/api/media", json={"media": "roll110"})
    assert (await r.json())["media"] == "roll110"
    await client.post("/api/print?wait=5", json={"text": "x"})
    assert printer.sent[-1][0].startswith(b"SIZE 108.00 mm,")   # capped at the head width
    r = await client.put("/api/media", json={"media": "a4"})
    assert r.status == 400


async def test_bad_input(client):
    assert (await client.post("/api/print", json={"text": "  "})).status == 400
    assert (await client.post("/api/print", json={"text": "x", "copies": 99})).status == 400
    assert (await client.post("/api/print", json={"text": "x", "media": "nope"})).status == 400
    assert (await client.post("/api/print/url", json={"text": "x"})).status == 404
    assert (await client.post("/api/print/image", json={"text": "x"})).status == 400    # no file
    assert (await client.post("/api/print/label", json={"text": "x", "font": "comic"})).status == 400
    assert (await client.post("/api/print/barcode", json={"text": "Привет"})).status == 400


async def test_offline_fails_fast_then_reprints(client, printer):
    printer.online = False
    j = await (await client.post("/api/print?wait=5", json={"text": "later"})).json()
    assert j["state"] == "failed" and "not reachable" in j["error"] and not printer.sent
    printer.online = True
    assert (await client.post(f"/api/jobs/{j['id']}/reprint")).status == 202
    for _ in range(50):
        if printer.sent:
            break
        await asyncio.sleep(0.05)
    assert len(printer.sent) == 1


async def test_send_failure_marks_failed_no_retry(client, printer):
    printer.fail = True
    j = await (await client.post("/api/print?wait=5", json={"text": "x"})).json()
    assert j["state"] == "failed" and "boom" in j["error"]


async def test_history_reprint_on_other_media(client, printer):
    j = await (await client.post("/api/print?wait=5", json={"text": "again"})).json()
    r = await client.post(f"/api/jobs/{j['id']}/reprint?media=label75x120")
    assert r.status == 202
    for _ in range(50):
        if len(printer.sent) == 2:
            break
        await asyncio.sleep(0.05)
    assert printer.sent[1][0].startswith(b"SIZE 75.00 mm,120.00 mm")
    lst = await (await client.get("/api/jobs")).json()
    assert [x["media"] for x in lst[:2]] == ["label75x120", "roll80"]
    r = await client.get(f"/api/jobs/{j['id']}/preview")
    assert r.status == 200 and r.content_type == "image/png"
    assert (await client.delete("/api/jobs")).status == 200


async def test_static_and_status(client):
    r = await client.get("/")
    assert r.status == 200 and "Xprinter" in await r.text()
    assert (await client.get("/../xpd/config.py")).status == 404
    s = await (await client.get("/api/status")).json()
    assert s["media"] == "roll80" and "online" in s


async def test_lan_only(aiohttp_client, tmp_path, printer):
    cfg = config.load(None, state={"dir": str(tmp_path)})
    q = jobs.Queue(cfg, history.History(str(tmp_path)), printer=printer)
    c = await aiohttp_client(server.make_app(q, allow=["127.0.0.0/8"]))
    assert (await c.get("/api/status")).status == 200
    c2 = await aiohttp_client(server.make_app(jobs.Queue(cfg, history.History(str(tmp_path / "b")), printer=printer),
                                              allow=["10.0.0.0/8"]))
    assert (await c2.get("/api/status")).status == 403


def _png(r_bytes):
    return Image.open(io.BytesIO(r_bytes))


def _decode(img, tmp_path):
    if not shutil.which("zbarimg"):
        pytest.skip("zbarimg not installed")
    path = tmp_path / "code.png"
    img.convert("L").save(path)
    return subprocess.run(["zbarimg", "-q", "--raw", str(path)], capture_output=True, text=True).stdout.strip()


@pytest.mark.parametrize("media,width", [("roll80", 640), ("roll110", 864), ("label75x120", 600)])
async def test_qr_and_barcode_decode(client, tmp_path, media, width):
    r = await client.post("/api/print/qr/preview", json={"text": "https://example.com/xp?a=1", "caption": "Scan me",
                                                         "media": media})
    im = _png(await r.read())
    assert r.status == 200 and im.width == width
    assert _decode(im, tmp_path) == "https://example.com/xp?a=1"
    r = await client.post("/api/print/barcode/preview", json={"text": "XP-420B 2026", "media": media})
    assert _decode(_png(await r.read()), tmp_path) == "XP-420B 2026"


async def test_label_fills_label_stock(client):
    r = await client.post("/api/print/label/preview", json={"text": "FRAGILE", "media": "label75x120", "frame": True})
    im = _png(await r.read())
    assert r.headers["X-Pages"] == "1"
    bbox = Image.eval(im, lambda v: 255 - v).getbbox()   # ink extent
    assert bbox[2] - bbox[0] > 500                        # fills the 75 mm width
    r = await client.post("/api/print/label/preview", json={"text": "Box 3", "font": "handjet", "invert": True})
    assert r.status == 200
    assert "handjet" in await (await client.get("/api/fonts")).json()


async def test_image_upload_print_reprint_preview(client, printer):
    photo = Image.linear_gradient("L").resize((400, 300))
    buf = io.BytesIO()
    photo.save(buf, "JPEG")
    r = await client.post("/api/print/image/preview?media=roll110", data=buf.getvalue(),
                          headers={"Content-Type": "image/jpeg"})
    assert r.status == 200 and _png(await r.read()).width == 864
    j = await (await client.post("/api/print?wait=5", data=buf.getvalue(),
                                 headers={"Content-Type": "image/jpeg"})).json()   # auto-detected
    assert j["type"] == "image" and j["state"] == "done"
    assert (await client.get(f"/api/jobs/{j['id']}/preview")).status == 200
    assert (await client.post(f"/api/jobs/{j['id']}/reprint")).status == 202


async def test_tall_image_fits_one_label(client):
    tall = Image.new("L", (300, 3000), 0)
    buf = io.BytesIO()
    tall.save(buf, "PNG")
    r = await client.post("/api/print/image/preview?media=label75x120&dither=threshold", data=buf.getvalue(),
                          headers={"Content-Type": "image/png"})
    assert r.headers["X-Pages"] == "1"
    r = await client.post("/api/print/image/preview?media=label75x120&fit=0", data=buf.getvalue(),
                          headers={"Content-Type": "image/png"})
    assert int(r.headers["X-Pages"]) > 1


def _fake_bus(root, devices):
    for i, (vid, pid) in enumerate(devices):
        d = root / f"1-{i}"
        d.mkdir(parents=True)
        (d / "idVendor").write_text(vid + "\n")
        (d / "idProduct").write_text(pid + "\n")
    (root / "usb1").mkdir(parents=True, exist_ok=True)   # a hub entry without the files is skipped


@pytest.mark.parametrize("devices,mode,enabled", [
    ([("2d37", "83d7"), ("1d6b", "0002")], "auto", True),
    ([("1d6b", "0002"), ("2d37", "0001")], "auto", False),     # same vendor, other product
    ([], "auto", False),
    ([("2d37", "83d7")], "net", False),                         # pinned to network: never USB
])
def test_usb_fallback_follows_usb_bus(tmp_path, monkeypatch, devices, mode, enabled):
    from xpd import transport
    _fake_bus(tmp_path / "bus", devices)
    monkeypatch.setattr(transport, "SYSFS_USB", str(tmp_path / "bus"))
    node = tmp_path / "lp0"
    node.write_bytes(b"")                                       # the device node exists either way
    pc = dict(config.DEFAULTS["printer"], transport=mode, usb=str(node))
    p = transport.Printer(pc)
    assert p.usb_enabled is enabled
    assert ("usb" in p._links()) is enabled
