"""xpd: the Xprinter XP-420B print server.

  python3 -m xpd --config /etc/xpd/config.toml                       (the systemd service)
  python3 -m xpd --state /tmp/xpd --transport file:/tmp/out.tspl     (dry run anywhere)
"""
import argparse
import logging

from aiohttp import web

from . import config, history, jobs, server


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m xpd", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=None)
    ap.add_argument("--port", type=int)
    ap.add_argument("--host")
    ap.add_argument("--transport", help="auto | usb | net | file:PATH")
    ap.add_argument("--state", help="state directory (history)")
    a = ap.parse_args(argv)

    over = {}
    if a.port or a.host:
        over["server"] = {k: v for k, v in (("port", a.port), ("host", a.host)) if v}
    if a.transport:
        over["printer"] = {"transport": a.transport}
    if a.state:
        over["state"] = {"dir": a.state}
    cfg = config.load(a.config, **over)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    hist = history.History(cfg["state"]["dir"], cfg["state"]["history"])
    queue = jobs.Queue(cfg, hist)
    app = server.make_app(queue, cfg["server"]["max_upload_mb"], cfg["server"]["allow"])
    pc = cfg["printer"]
    logging.info("xpd on %s:%s, transport %s (usb %s, net %s:%s), state %s", cfg["server"]["host"],
                 cfg["server"]["port"], pc["transport"], pc["usb"], pc["host"], pc["port"], cfg["state"]["dir"])
    web.run_app(app, host=cfg["server"]["host"], port=cfg["server"]["port"], print=None,
                access_log_format='%a "%r" %s %b %Tfs')


if __name__ == "__main__":
    main()
