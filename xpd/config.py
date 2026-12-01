"""Configuration: a TOML file over built-in defaults.

Media presets are the three calibrated on hardware (README "Media calibration"). The server keeps
one of them as the *loaded* media (GET/PUT /api/media); a job may override it with `media=`.
"""
import copy
import tomllib

DEFAULTS = {
    "server": {
        "host": "0.0.0.0", "port": 9999, "max_upload_mb": 25,
        # No auth: only clients from these networks are served (LAN, loopback, Tailscale). Defence in
        # depth for a box that is also reachable from the internet; the firewall is the first line.
        "allow": ["127.0.0.0/8", "::1/128", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                  "100.64.0.0/10", "fe80::/10", "fd00::/8"],
    },
    "printer": {
        # auto = network, else USB if the device node is there. Or: net | usb | file:PATH (dry run)
        "transport": "auto",
        "usb": "/dev/usb/lp0",          # the udev rule adds /dev/xprinter; either works
        "host": "10.0.0.104",
        "port": 9100,
        "density": 10,                  # 0..15
        "direction": 1,
        "settle": 0.3,                  # s between the SIZE prime and the job (one-job-late SIZE quirk)
        "status_interval": 10.0,        # s between idle liveness probes
    },
    "state": {"dir": "/var/lib/xpd", "history": 50},
    "media": {
        "roll80": {"name": "80 mm roll", "type": "continuous", "width_mm": 80},
        "roll110": {"name": "110 mm roll", "type": "continuous", "width_mm": 110},
        "label75x120": {"name": "75×120 mm labels", "type": "gap", "width_mm": 75, "gap_mm": 3,
                        "label_mm": 120},
    },
    "default_media": "roll80",
    "lead_mm": 15.0,                    # tear margin above continuous prints
    "tail_mm": 3.0,                     # feed after continuous prints
    "label_inset_mm": 2.0,              # top inset on labels (the gap gives the peel edge)
}


def merge(base, over):
    out = copy.deepcopy(base)
    for k, v in over.items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load(path=None, **overrides):
    cfg = DEFAULTS
    if path:
        try:
            with open(path, "rb") as f:
                cfg = merge(cfg, tomllib.load(f))
        except FileNotFoundError:
            pass  # defaults are complete; the file only overrides
    return merge(cfg, overrides)
