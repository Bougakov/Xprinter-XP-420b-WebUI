"""HTTP API. LAN-only, no auth. Same shape as the companion ESC/POS project's API, so its Shortcuts carry over.

Every print endpoint accepts JSON, multipart/form-data, url-encoded forms or text/plain (the
text), plus query parameters. `?wait=1` holds the response until the job has printed; `?wait=25`
waits at most 25 s, then answers 202 with the job's state.

  POST /api/print[/{type}]            print (type: markdown | todo | label | image | qr | barcode;
                                      omitted = auto-detect: a file -> image, task list -> todo)
  POST /api/print[/{type}]/preview    the exact PNG that prints (headers X-Pages, X-Paper-Mm)
  GET  /api/status                    printer + queue
  GET  /api/jobs, /api/jobs/{id}, /api/jobs/{id}/preview
  POST /api/jobs/{id}/reprint[?media=], /api/jobs/{id}/cancel;  DELETE /api/jobs[/{id}]
  GET/PUT /api/media                  the loaded media (default for jobs without media=)
  GET  /api/fonts                     label fonts
"""
import asyncio
import functools
import ipaddress
import json
import logging
import mimetypes
from pathlib import Path

from aiohttp import web

from . import __version__, jobs

log = logging.getLogger("xpd")

WEB_DIR = Path(__file__).resolve().parent / "web"
TEXT_KEYS = ("text", "markdown", "data", "content", "body")
IMAGE_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp", "image/bmp": "bmp",
             "image/heic": "heic"}
_dumps = functools.partial(json.dumps, ensure_ascii=False)


def json_response(data, status=200):
    return web.json_response(data, status=status, dumps=_dumps)


def error(status, msg):
    return json_response({"error": msg}, status=status)


async def read_input(request):
    """-> (params, text, (bytes, ext) | None)."""
    params = dict(request.query)
    text, file = None, None
    ctype = request.content_type
    if request.method in ("POST", "PUT") and request.can_read_body:
        if ctype == "application/json":
            try:
                body = await request.json()
            except json.JSONDecodeError:
                raise ValueError("invalid JSON") from None
            if isinstance(body, str):
                text = body
            elif isinstance(body, dict):
                params.update({k: v for k, v in body.items() if k not in TEXT_KEYS})
                text = next((body[k] for k in TEXT_KEYS if isinstance(body.get(k), str)), None)
        elif ctype.startswith("multipart/"):
            reader = await request.multipart()
            async for part in reader:
                if part.filename or part.headers.get("Content-Type", "").startswith("image/"):
                    data = await part.read(decode=False)
                    ext = IMAGE_EXT.get(part.headers.get("Content-Type", "")) \
                        or (Path(part.filename or "").suffix.lstrip(".").lower() or "bin")
                    file = (bytes(data), ext)
                else:
                    value = await part.text()
                    if part.name in TEXT_KEYS and text is None:
                        text = value
                    else:
                        params[part.name] = value
        elif ctype == "application/x-www-form-urlencoded":
            for k, v in (await request.post()).items():
                if k in TEXT_KEYS and text is None:
                    text = v
                else:
                    params[k] = v
        elif ctype.startswith("image/"):
            file = (await request.read(), IMAGE_EXT.get(ctype, "bin"))
        elif request.match_info.get("type") == "image" and ctype not in ("text/plain", "text/markdown"):
            file = (await request.read(), "bin")  # Shortcuts' "File" body may carry any content type
        else:  # text/plain and anything else: the body is the text
            raw = await request.read()
            text = raw.decode(request.charset or "utf-8", errors="replace") if raw else None
    if text is None:
        text = next((params.pop(k) for k in TEXT_KEYS if k in params), None)
    return params, text, file


def wait_seconds(v):
    """?wait=1 / true -> 180 s; ?wait=N (N > 1) -> N s, at most 600; otherwise 0."""
    v = str(v).strip().lower()
    if v.isdigit() and int(v) > 1:
        return min(int(v), 600)
    return 180 if jobs._bool(v) else 0


class Api:
    def __init__(self, queue):
        self.queue = queue

    async def _job_input(self, request):
        params, text, file = await read_input(request)
        type_ = request.match_info.get("type") or jobs.detect(params, text, file is not None)
        if type_ not in jobs.TYPES:
            raise KeyError(type_)
        blob, ext = file if file else (None, "bin")
        return type_, params, text, blob, ext

    async def print(self, request):
        try:
            type_, params, text, blob, ext = await self._job_input(request)
            job = await self.queue.submit(type_, params, text, blob, ext)
        except KeyError as e:
            return error(404, f"unknown job type {e}")
        except ValueError as e:
            return error(400, str(e))
        wait = wait_seconds(request.query.get("wait", "0"))
        if wait:
            try:
                await asyncio.wait_for(job.done.wait(), wait)
            except asyncio.TimeoutError:
                pass
            return json_response(job.public(), status=200 if job.state == "done" else 202)
        return json_response({**job.public(), "position": self.queue.position(job)}, status=202)

    def _png(self, png, pages, mm, cache="no-store"):
        return web.Response(body=png, content_type="image/png",
                            headers={"Cache-Control": cache, "X-Pages": str(pages), "X-Paper-Mm": f"{mm:.0f}",
                                     "Access-Control-Expose-Headers": "X-Pages, X-Paper-Mm"})

    async def preview(self, request):
        try:
            type_, params, text, blob, _ = await self._job_input(request)
            png, pages, mm = await self.queue.preview_png(type_, self.queue.clean(type_, params), text, blob)
        except KeyError as e:
            return error(404, f"unknown job type {e}")
        except ValueError as e:
            return error(400, str(e))
        return self._png(png, pages, mm)

    async def status(self, request):
        q = self.queue
        name, media = q.media_spec()
        return json_response({**q.status, "version": __version__, "media": name, "media_name": media["name"],
                              "transport": getattr(q.printer, "mode", ""), "usb_fallback": getattr(q.printer, "usb_enabled", False),
                              "queue": len([j for j in q.jobs.values() if j.state == "queued"]),
                              "printing": q.current.public() if q.current else None})

    async def jobs_list(self, request):
        active = {j["id"]: j for j in self.queue.active()}
        out = []
        for h in self.queue.history.list(int(request.query.get("limit", 50))):
            h.pop("source", None)
            h.pop("blob", None)
            h["media"] = h["params"].get("media", "")
            if h["id"] in active:
                h.update(active[h["id"]])
            out.append(h)
        return json_response(out)

    async def job_get(self, request):
        jid = int(request.match_info["id"])
        h = self.queue.history.get(jid)
        if h is None:
            return error(404, "no such job")
        h.pop("blob", None)
        if jid in self.queue.jobs:
            h.update(self.queue.jobs[jid].public())
        return json_response(h)

    async def job_preview(self, request):
        h = self.queue.history.get(int(request.match_info["id"]))
        if h is None:
            return error(404, "no such job")
        try:
            blob, _ = self.queue.read_blob(h)
            png, pages, mm = await self.queue.preview_png(h["type"], h["params"], h["source"], blob)
        except (ValueError, KeyError) as e:
            return error(400, str(e))
        return self._png(png, pages, mm, cache="max-age=3600")

    async def reprint(self, request):
        media = request.query.get("media") or None
        try:
            job = await self.queue.reprint(int(request.match_info["id"]), media)
        except KeyError:
            return error(404, "no such job")
        except ValueError as e:
            return error(400, str(e))
        return json_response({**job.public(), "position": self.queue.position(job)}, status=202)

    async def cancel(self, request):
        if not self.queue.cancel(int(request.match_info["id"])):
            return error(404, "no active job with that id")
        return json_response({"cancelled": True})

    async def delete(self, request):
        if not self.queue.delete(int(request.match_info["id"])):
            return error(404, "no such job")
        return json_response({"deleted": True})

    async def clear(self, request):
        return json_response({"deleted": self.queue.clear()})

    async def media_get(self, request):
        q = self.queue
        return json_response({"media": q.media, "available": q.cfg["media"]})

    async def media_put(self, request):
        params, text, _ = await read_input(request)
        try:
            self.queue.set_media(params.get("media") or (text or "").strip())
        except ValueError as e:
            return error(400, str(e))
        return await self.media_get(request)

    async def fonts_list(self, request):
        from .render import label_fonts
        return json_response(label_fonts())

    async def static(self, request):
        name = request.match_info.get("name") or "index.html"
        path = (WEB_DIR / name).resolve()
        if WEB_DIR.resolve() not in path.parents or not path.is_file():
            return error(404, "not found")
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix == ".webmanifest":
            ctype = "application/manifest+json"
        return web.FileResponse(path, headers={"Content-Type": ctype, "Cache-Control": "no-cache"})


@web.middleware
async def errors(request, handler):
    """Any unexpected exception becomes a JSON 500 with the reason, and is logged."""
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        log.exception("%s %s failed", request.method, request.path)
        return error(500, f"internal error: {type(e).__name__}: {e}")


def lan_only(allow):
    nets = [ipaddress.ip_network(n) for n in allow]

    @web.middleware
    async def check(request, handler):
        try:
            ip = ipaddress.ip_address((request.remote or "").split("%")[0])
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
                ip = ip.ipv4_mapped
            ok = any(ip in n for n in nets)
        except ValueError:
            ok = False
        if not ok:
            log.warning("refused %s %s from %s", request.method, request.path, request.remote)
            return error(403, "this print server only answers on the local network")
        return await handler(request)
    return check


def make_app(queue, max_upload_mb=25, allow=None):
    api = Api(queue)
    mw = [errors] + ([lan_only(allow)] if allow else [])
    app = web.Application(client_max_size=max_upload_mb * 1024 * 1024, middlewares=mw)
    r = app.router
    r.add_post("/api/print", api.print)
    r.add_post("/api/preview", api.preview)
    r.add_post("/api/print/{type}", api.print)
    r.add_post("/api/print/{type}/preview", api.preview)
    r.add_get("/api/status", api.status)
    r.add_get("/api/jobs", api.jobs_list)
    r.add_get("/api/jobs/{id:\\d+}", api.job_get)
    r.add_get("/api/jobs/{id:\\d+}/preview", api.job_preview)
    r.add_post("/api/jobs/{id:\\d+}/reprint", api.reprint)
    r.add_post("/api/jobs/{id:\\d+}/cancel", api.cancel)
    r.add_delete("/api/jobs/{id:\\d+}", api.delete)
    r.add_delete("/api/jobs", api.clear)
    r.add_get("/api/media", api.media_get)
    r.add_put("/api/media", api.media_put)
    r.add_get("/api/fonts", api.fonts_list)
    r.add_get("/", api.static)
    r.add_get("/{name:[A-Za-z0-9_.-]+}", api.static)

    async def on_startup(app):
        queue.start()

    async def on_cleanup(app):
        await queue.stop()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app
