"""Job types, the print queue and its single worker.

A job is rendered once when submitted (bad input fails the request with a 400; the worker only
sends bytes), then queued. Deliberately thin: TSPL status says nothing about
paper or head, so there is no waiting/resume logic. The worker sends (network, else USB); if the
printer can't be reached the job fails with the reason and you reprint from History. The idle
poller only feeds the status indicator.

Rendering lives in render.py and runs on one thread (xprender's layout state is global).
"""
import asyncio
import logging
import io
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .render import preview_image, render_image, to_tspl, todomod
from .transport import Printer, TransportError

log = logging.getLogger("xpd.jobs")

# --------------------------------------------------------------------------------- parameters

def _bool(v):
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _choice(*opts):
    def conv(v):
        v = str(v).strip().lower()
        if v not in opts:
            raise ValueError(f"must be one of {', '.join(opts)}")
        return v
    return conv


def _int(lo, hi):
    def conv(v):
        n = int(v)
        if not lo <= n <= hi:
            raise ValueError(f"must be {lo}-{hi}")
        return n
    return conv


COMMON = {"copies": (_int(1, 20), 1), "media": (str, ""), "density": (_int(0, 15), None)}
PARAMS = {
    "markdown": {"links": (_choice("text", "url"), "text"), "breaks": (_bool, True)},
    "todo": {"title": (str, ""), "hide_done": (_bool, False), "skip_empty": (_bool, True), "date": (_bool, True)},
    # height: max label height in mm; 0 = 50 mm on rolls, the whole label on label stock
    "label": {"font": (str, "rubik"), "scale": (_int(10, 100), 100), "height": (_int(0, 120), 0),
              "size": (_int(8, 800), None), "align": (_choice("left", "center", "right"), "center"),
              "invert": (_bool, False), "frame": (_bool, False)},
    # fit: on label stock, shrink to one label (else paginate). The web UI pre-dithers -> threshold.
    "image": {"dither": (_choice("fs", "threshold"), "fs"), "rotate": (_choice("0", "90", "180", "270"), "0"),
              "gamma": (float, 1.4), "fit": (_bool, True)},
    "qr": {"size": (_int(0, 16), 0), "caption": (str, "")},
    "barcode": {"caption": (str, ""), "height": (_int(5, 60), 15), "text": (_bool, True)},
}
TYPES = list(PARAMS)
MAX_TEXT = 200_000
URL_ONLY = re.compile(r"^\s*https?://\S+\s*$")


def clean_params(type_, raw, media_names):
    """Known parameters, converted; defaults for the rest. Raises ValueError naming the field."""
    if type_ not in PARAMS:
        raise KeyError(type_)
    out = {}
    for name, (conv, default) in {**COMMON, **PARAMS[type_]}.items():
        v = raw.get(name)
        if v is None or v == "":
            out[name] = default
            continue
        try:
            out[name] = conv(v)
        except (TypeError, ValueError) as e:
            raise ValueError(f"{name}: {e}") from None
    if type_ == "label":
        from .render import label_fonts
        if out["font"] not in label_fonts():
            raise ValueError(f"font: must be one of {', '.join(label_fonts())}")
    if out["media"] and out["media"] not in media_names:
        raise ValueError(f"media: must be one of {', '.join(media_names)}")
    return out


def detect(params, text, has_file):
    """The universal /api/print entry: image, to-do or Markdown."""
    if params.get("type"):
        return params["type"]
    if has_file:
        return "image"
    if text and looks_like_todo(text):
        return "todo"
    return "markdown"


def looks_like_todo(text):
    """At least half of the content lines are task items (headings don't count)."""
    lines = [l for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#")]
    tasks = [l for l in lines if todomod.ITEM.match(l)]
    return bool(tasks) and len(tasks) * 2 >= len(lines)


def title_for(type_, params, source):
    if type_ == "todo" and params.get("title"):
        return params["title"]
    if type_ == "image":
        return "image"
    if type_ in ("qr", "barcode"):
        data = (source or "").strip()
        return f"{'QR' if type_ == 'qr' else 'Barcode'}: {data[:50]}{'…' if len(data) > 50 else ''}"
    first = next((re.sub(r"^\s*(#+|[-*+]\s+(\[[ xX]\]\s*)?|>\s*)", "", l) for l in (source or "").splitlines()
                  if l.strip()), "")
    first = re.sub(r"[*_~`]+", "", first).strip()
    return (first[:60] + "…") if len(first) > 60 else first or type_


# --------------------------------------------------------------------------------- queue

@dataclass
class Job:
    id: int
    type: str
    title: str
    params: dict
    media: str
    prime: bytes
    data: bytes
    state: str = "queued"          # queued | printing | done | failed | cancelled
    error: str = ""
    created: float = field(default_factory=time.time)
    bytes: int = 0
    seconds: float = 0.0
    link: str = ""
    cancel: bool = False
    delete: bool = False           # remove from history once it has stopped
    done: asyncio.Event = field(default_factory=asyncio.Event)

    def public(self):
        return {"id": self.id, "type": self.type, "title": self.title, "state": self.state, "error": self.error,
                "media": self.media, "bytes": self.bytes, "seconds": round(self.seconds, 2), "link": self.link,
                "created": self.created}


class Queue:
    def __init__(self, cfg, history, printer=None):
        self.cfg, self.history = cfg, history
        self.printer = printer or Printer(cfg["printer"])
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="render")
        self.io = ThreadPoolExecutor(max_workers=1, thread_name_prefix="printer")  # all printer I/O, serialised
        self.q = asyncio.Queue()
        self.jobs = {}                 # active jobs by id
        self.current = None
        self.media = cfg["default_media"]
        self.status = {"online": False, "summary": "starting", "link": None, "model": "", "checked": 0}
        self.tasks = []

    # ---- lifecycle
    def start(self):
        self.tasks = [asyncio.create_task(self._worker()), asyncio.create_task(self._poll())]

    async def stop(self):
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.pool.shutdown(wait=False)
        self.io.shutdown(wait=False)

    async def _run(self, pool, fn, *a):
        return await asyncio.get_running_loop().run_in_executor(pool, fn, *a)

    # ---- media
    def media_spec(self, name=None):
        name = name or self.media
        return name, self.cfg["media"][name]

    def set_media(self, name):
        if name not in self.cfg["media"]:
            raise ValueError(f"unknown media; available: {', '.join(self.cfg['media'])}")
        self.media = name

    # ---- submitting
    def clean(self, type_, raw):
        return clean_params(type_, raw, list(self.cfg["media"]))

    async def render(self, type_, params, source, blob=None):
        name, media = self.media_spec(params.get("media"))
        img = await self._run(self.pool, render_image, type_, params, source, blob, media, self.cfg)
        return name, media, img

    async def preview_png(self, type_, params, source, blob=None):
        """-> (png bytes, pages, paper mm)."""
        _, media, img = await self.render(type_, params, source, blob)
        im, pages, mm = preview_image(img, media, self.cfg)
        buf = io.BytesIO()
        im.save(buf, "PNG", optimize=False)
        return buf.getvalue(), pages, mm

    async def submit(self, type_, raw_params, source=None, blob=None, blob_ext="bin"):
        if source and len(source) > MAX_TEXT:
            raise ValueError(f"text longer than {MAX_TEXT // 1000} KB")
        params = self.clean(type_, raw_params)
        if type_ != "image":
            blob = None
        name, media, img = await self.render(type_, params, source, blob)
        params["media"] = name         # pin the media actually used, so a reprint matches
        prime, data = to_tspl(img, media, self.cfg, params["copies"], params["density"])
        title = title_for(type_, params, source)
        jid = self.history.add(type_, title, params, source, blob, blob_ext)
        job = Job(jid, type_, title, params, name, prime, data)
        self.jobs[jid] = job
        await self.q.put(job)
        return job

    async def reprint(self, jid, media=None):
        old = self.history.get(jid)
        if old is None:
            raise KeyError(jid)
        params = dict(old["params"])
        if media:
            params["media"] = media
        blob, ext = self.read_blob(old)
        return await self.submit(old["type"], params, old["source"], blob, ext)

    @staticmethod
    def read_blob(h):
        """History row -> (bytes | None, extension)."""
        if not h.get("blob"):
            return None, "bin"
        try:
            with open(h["blob"], "rb") as f:
                return f.read(), h["blob"].rsplit(".", 1)[-1]
        except OSError:
            raise ValueError("the image of this job is no longer stored") from None

    def cancel(self, jid, delete=False):
        job = self.jobs.get(jid)
        if job is None:
            return False
        job.cancel, job.delete = True, delete
        if job.state == "queued":
            self._finish(job, "cancelled")
        return True

    def delete(self, jid):
        if jid in self.jobs:
            return self.cancel(jid, delete=True)
        return self.history.delete(jid)

    def clear(self):
        return self.history.clear(keep=set(self.jobs))

    def position(self, job):
        waiting = sorted(j.id for j in self.jobs.values() if j.state in ("queued", "printing"))
        return waiting.index(job.id) if job.id in waiting else -1

    def active(self):
        return [j.public() for j in sorted(self.jobs.values(), key=lambda j: j.id)]

    # ---- worker
    def _finish(self, job, state, error=""):
        job.state, job.error = state, error or job.error
        self.history.update(job.id, state=state, error=job.error, bytes=job.bytes, seconds=job.seconds,
                            finished=time.time())
        self.jobs.pop(job.id, None)
        if job.delete:
            self.history.delete(job.id)
        job.done.set()

    async def check(self):
        """Probe once; returns the link that answered, or None."""
        link, model = await self._run(self.io, self.printer.probe)
        if link:
            self.status = {"online": True, "summary": f"ready ({'USB' if link == 'usb' else 'network' if link == 'net' else link})",
                           "link": link, "model": model, "checked": time.time()}
        else:
            self.status = {"online": False, "summary": "printer not reachable", "link": None, "model": "",
                           "checked": time.time()}
        return link

    async def _poll(self):
        while True:
            if self.current is None:
                try:
                    await self.check()
                except Exception:  # noqa: BLE001 -- never let the poller die
                    log.exception("status probe failed")
            await asyncio.sleep(self.cfg["printer"]["status_interval"])

    async def _worker(self):
        while True:
            job = await self.q.get()
            if job.state == "cancelled":
                continue
            self.current = job
            try:
                await self._print(job)
            except Exception as e:  # noqa: BLE001 -- never let one job kill the worker
                log.exception("job %s failed", job.id)
                self._finish(job, "failed", f"{type(e).__name__}: {e}")
            finally:
                self.current = None

    async def _print(self, job):
        if job.cancel:
            return self._finish(job, "cancelled")
        job.state = "printing"
        self.history.update(job.id, state="printing", error="")
        self.status = {**self.status, "summary": "printing"}
        start = time.monotonic()
        try:
            job.link = await self._run(self.io, self.printer.send, job.prime, job.data)
        except (TransportError, OSError) as e:
            job.seconds = time.monotonic() - start
            self.status = {**self.status, "online": False, "summary": "printer not reachable", "link": None}
            return self._finish(job, "failed", str(e))
        job.bytes = len(job.prime) + len(job.data)
        job.seconds = time.monotonic() - start
        self._finish(job, "done")
