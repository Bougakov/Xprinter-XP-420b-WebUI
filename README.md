# Xprinter XP-420B Web UI

Print notes, to-do lists, labels, images, QR codes and barcodes on an **Xprinter XP-420B** from any
phone or browser on your local network. A small [aiohttp](https://docs.aiohttp.org/) server with an
installable PWA front-end, packaged for NixOS.

- **Self-contained.** The render engine and every font are bundled; the app runs entirely from one
  Nix store path and reads nothing from outside the package at runtime.
- **Any text, any script.** Each job is rendered to a 1-bit bitmap on the server — Markdown,
  Latin / Cyrillic / Hebrew, QR, Code 128 — so the on-screen preview is exactly what prints.
- **Network or USB.** Talks raw TCP `:9100`, with a `usblp` (`/dev/usb/lp*`) fallback.
- **LAN-only by design.** No login: a firewall rule plus a private-network client check.

> Built and tested on the XP-420B (USB `2d37:83d7`, 203 dpi). It speaks **TSPL**, so other 203-dpi
> TSPL label printers are likely to work too — but they are untested, so treat that as a starting
> point, not a promise.

## Web UI

Open `http://<host>:9999/` from the LAN. Tabs:

- **Note** — Markdown.
- **To-do** — task lists with an optional date header.
- **Label** — large auto-fitted text.
- **Image** — crop / rotate / dither in the browser.
- **QR / Barcode** — QR codes and Code 128 barcodes.
- **History** — reprint, edit, preview, delete.

The preview is the exact bitmap that prints, drawn at the paper's true width; on label stock each
label is shown as a card so pagination is visible. The **Paper** selector in the bottom bar records
the loaded media, is shared by all clients (stored on the server), and is the default for every job
unless the job overrides it.

### Media

| Paper | Behaviour |
|---|---|
| 80 mm roll (standard receipt paper) | prints content height + a 15 mm tear margin on top, 3 mm feed after |
| 110 mm roll (typically sold as “EKG paper” for medical devices) | as above; the print head is 108 mm, which is the printable maximum |
| 75 × 120 mm labels | 2 mm inset; content taller than one label continues on the next |

Presets live in `xpd/config.py` (`DEFAULTS["media"]`); add your own there or in `config.toml`.

**Images that print 1:1** (8 px per mm — the file's embedded DPI is ignored):

| Paper | Width | Height |
|---|---|---|
| 75 × 120 mm label | 568 px | 928 px (one label) |
| 80 mm roll | 608 px | any |
| 110 mm roll | 832 px | any |

Pure black-and-white art prints unchanged with the *Threshold* dither (`dither=threshold`); photos
are error-dithered (Floyd–Steinberg / Atkinson) in the browser. Margins are 2 mm each side, plus
2 mm top and bottom on labels.

## HTTP API

Every print endpoint accepts JSON, form data, `text/plain` (the body is the text) or an image body,
plus query parameters — so it is easy to drive from scripts or phone shortcuts.

| Endpoint | |
|---|---|
| `POST /api/print[/{type}]` | print. `type`: `markdown`, `todo`, `label`, `image`, `qr`, `barcode`; omitted → auto-detect (a file → image, a task list → todo, else markdown) |
| `POST /api/print/{type}/preview` | the PNG that would print; headers `X-Pages`, `X-Paper-Mm` |
| `?wait=1` / `?wait=25` | hold the response until the job prints (or N seconds) |
| `GET /api/status` | reachability, link (`net` / `usb`), `usb_fallback`, loaded paper, queue |
| `GET` / `PUT /api/media` | the loaded paper (`roll80`, `roll110`, `label75x120`) |
| `GET /api/jobs`, `/api/jobs/{id}`, `/api/jobs/{id}/preview` | history |
| `POST /api/jobs/{id}/reprint[?media=]`, `.../cancel`; `DELETE /api/jobs[/{id}]` | |
| `GET /api/fonts` | available label fonts |

Common parameters: `copies` (1–20), `media`, `density` (0–15). Per type: markdown `links`,
`breaks`; todo `title`, `date`, `hide_done`, `skip_empty`; label `font`, `scale`, `align`,
`invert`, `frame`, `height`; image `dither` (`fs` / `threshold`), `rotate`, `gamma`, `fit`; qr
`size`, `caption`; barcode `height`, `caption`, `text`.

```bash
curl -X POST http://<host>:9999/api/print \
  -H 'Content-Type: text/plain' --data-binary $'- [ ] milk\n- [ ] eggs'
curl -X POST 'http://<host>:9999/api/print/label?media=label75x120' -d text=FRAGILE
curl -X POST 'http://<host>:9999/api/print/image?dither=threshold' \
  -H 'Content-Type: image/png' --data-binary @art.png
```

## Install (NixOS)

The app is a Nix package run by a NixOS module (`services.xpd`). The code runs from the store — no
`/opt`, no rsync — so deploying or upgrading is just `nixos-rebuild switch`, atomic and with
rollback.

### With flakes (recommended)

```nix
# flake.nix
{
  inputs.xpd.url = "github:bougakov/Xprinter-XP-420b-WebUI";

  outputs = { self, nixpkgs, xpd, ... }: {
    nixosConfigurations.myhost = nixpkgs.lib.nixosSystem {
      modules = [
        xpd.nixosModules.default      # registers the overlay (pkgs.xpd) and the service
        ./configuration.nix
      ];
    };
  };
}
```

```nix
# configuration.nix
services.xpd = {
  enable = true;
  lanInterface = "eth0";             # interface whose firewall gets the port — never the WAN one
  # printerHost = "192.168.1.50";    # the printer's IP, if it is networked
  # transport = "usb";               # if the printer is USB-only
  # port = 9999;
};
```

Then `sudo nixos-rebuild switch`.

### Without flakes (channels)

Copy this repository to the host (e.g. `/etc/nixos/xpd`), add an overlay so `pkgs.xpd` resolves,
and import the module:

```nix
nixpkgs.overlays = [ (final: prev: {
  xpd = final.python3.pkgs.callPackage /etc/nixos/xpd/package.nix { };
}) ];
imports = [ /etc/nixos/xpd/install/xpd.nix ];

services.xpd = { enable = true; lanInterface = "eth0"; };
```

Either way the module creates: the `xpd` system user (group `lp`), a udev rule that gives the
printer a stable `/dev/xprinter` symlink, the firewall rule on `lanInterface`, `/etc/xpd/config.toml`,
the `/var/lib/xpd` state directory, and a hardened systemd unit.

### Options

| `services.xpd.` | Default | Meaning |
|---|---|---|
| `enable` | `false` | turn the service on |
| `lanInterface` | *(required)* | interface whose firewall opens the port — the LAN one, never the WAN one |
| `port` | `9999` | HTTP port |
| `printerHost` | `10.0.0.104` | the printer's IP, for network printing |
| `transport` | `"auto"` | `auto` (network, then USB fallback) / `net` / `usb` |
| `package` | `pkgs.xpd` | the package to run |

Density, margins, extra media presets and the client allow-list go in the
`environment.etc."xpd/config.toml"` block of `install/xpd.nix`; the keys match `xpd/config.py`
(`DEFAULTS`).

### Connecting the printer

| Situation | Setting |
|---|---|
| Networked, with a static IP | `printerHost = "<ip>";` (keep `transport = "auto"`) |
| USB only | `transport = "usb";` — otherwise each job first tries the network (~5 s timeout) |
| Both available | `printerHost` + `transport = "auto"` (network first, USB fallback) |

Set the printer's IP with Xprinter's network tool or its built-in web page, or pin it with a DHCP
reservation on your router.

**USB already plugged in at install time?** udev rules fire on plug, so create the node once:

```bash
sudo udevadm trigger --action=add --subsystem-match=usbmisc && ls -l /dev/xprinter
sudo systemctl restart xpd
```

USB fallback is decided at service start: if `2d37:83d7` isn't on the bus then, xpd stays
network-only until the next restart.

### Verify

```bash
systemctl status xpd
curl -s localhost:9999/api/status      # "online": true, "link": "net" or "usb"
```

Then open `http://<host>:9999/` from the LAN and print a short note. It must **not** open from
outside the LAN.

## Security model

There is no authentication — this is a local-network appliance. Two layers keep it local: the
firewall opens the port only on `lanInterface`, and the server itself answers only loopback, private
(RFC 1918) and CGNAT / Tailscale client addresses (`server.allow` in config), returning `403` to
anything else. **Do not** put it behind a public reverse proxy or tunnel. For remote access, use a
VPN (WireGuard, Tailscale, …) that gives the client a private address.

## How it works

```mermaid
flowchart TD
    UI["web/ — PWA"] -->|HTTP| SV["server.py<br/>HTTP API, LAN-only"]
    SV --> JQ["jobs.py<br/>queue + single worker"]
    JQ --> RN["render.py<br/>job → one 1-bit image"]

    RN -.->|Markdown / to-do| XR["xprender.py"]
    RN -.->|label / image / QR| EN["bundled render engine"]
    RN -.->|barcode| CB["code128.py"]

    RN --> TS["tspl.py<br/>image → (prime, job) TSPL bytes"]
    TS --> TR["transport.py<br/>network :9100 first,<br/>USB /dev/xprinter fallback"]
    TR --> PR(["Xprinter XP-420B"])
```

TSPL has no "just print this text" mode: you define a label, draw into a buffer, then `PRINT`. So
every job is rendered to **one 1-bit bitmap** and sent as a single TSPL `BITMAP`. That makes the
preview exact, handles any font or script, and gives two wins over the vendor driver: continuous
prints are exactly content-height (no wasted paper), and glyphs are thresholded rather than
error-dithered (no grey blur around text).

**Queue behaviour (deliberately thin).** A job is rendered when submitted (bad input → HTTP 400),
then sent — network first, USB only if nothing of the job reached the printer over the network, so
nothing prints twice. If the printer is unreachable the job **fails with the reason**; reprint it
from History. There is no wait-and-resume: this printer can't report paper-out or an open head, so
that logic would be guesswork. An idle probe (every 10 s) only drives the status indicator.

## Development

```bash
nix develop                 # dev shell (or: nix-shell)
nix flake check             # build the package and run the test suite
nix build                   # build alone  →  ./result/bin/xpd
```

```bash
nix-shell --run 'python3 -m pytest -q'                                                       # tests (no printer)
nix-shell --run 'python3 -m xpd --port 8421 --state /tmp/xpd --transport file:/tmp/out.tspl' # dry run → TSPL to a file
nix-shell --run 'python3 -m xpd.xprender samples/note.md --png out/note.png'                 # renderer alone
```

`xprender` CLI media flags: `--width-mm 110`; labels `--width-mm 75 --media gap --gap-mm 3
--label-mm 120`; tuning `--body <px> --wght <100..900> --leading <ratio> --density 0..15`.

## Project layout

| Path | |
|---|---|
| `xpd/server.py` | HTTP API, LAN-only check, static files |
| `xpd/jobs.py` | job types + parameters, queue + worker, history wiring |
| `xpd/render.py` | every job type → one 1-bit image; label previews; image → TSPL |
| `xpd/xprender.py` | Markdown → 1-bit image (Handjet body); also a CLI (`python3 -m xpd.xprender`) |
| `xpd/tspl.py` | image → `(prime, job)` TSPL bytes; pagination; 108 mm cap |
| `xpd/code128.py` | Code 128 barcodes as bitmaps |
| `xpd/transport.py` | network then USB; USB presence check; prime/settle; usblp flush |
| `xpd/config.py`, `xpd/history.py` | defaults (incl. media presets); SQLite history |
| `xpd/thermald/` | the bundled text/raster render engine (see *Credits*) |
| `xpd/web/` | the PWA: `index.html`, `app.js`, `dither.js`, `style.css` |
| `xpd/fonts/` | all bundled fonts + their license texts |
| `pyproject.toml`, `package.nix`, `flake.nix`, `default.nix` | Python & Nix packaging |
| `install/xpd.nix` | the NixOS module (`services.xpd`) |
| `tests/` | end-to-end over HTTP with a fake printer; QR/barcodes decoded with zbar |

## TSPL / printer notes

Verified on the XP-420B; useful for anyone working with TSPL printers.

- `SIZE w mm,h mm` (8 dots/mm); `GAP 0,0` continuous, `GAP m mm,n mm` gap labels, `BLINE` black
  mark; `BITMAP x,y,widthBytes,height,0,<data>` with **bit 0 = black** (PIL mode-1 bytes map
  straight through); `DENSITY 0..15`, `DIRECTION 0|1`, `CLS`, `PRINT sets,copies`.
- **One-job-late `SIZE`.** `CLS` allocates the buffer at the *previous* `SIZE`, so a job that
  changes size prints clipped. Fix: send `SIZE`+`GAP` alone first (moves no paper), wait ~0.3 s,
  then the job. Works on network and USB.
- **Max width 108 mm.** Declaring `SIZE 110 mm` moves the origin to the paper centre and clips the
  right half; `tspl.py` caps at 108 mm. Negative `REFERENCE` is ignored.
- **Media switch.** Every job re-sends `SIZE` + `GAP`/`BLINE`, re-selecting the sensor. After
  physically swapping roll types, one feed-button calibration may still be needed.
- **Tear margin.** Pad the image with white rows; a `BITMAP` Y offset instead makes the firmware
  error and feed ~5 mm.
- **Status is minimal.** `<ESC>!?` is unanswered on USB and network. `~!T` → `XP-420B` (used as the
  liveness probe), `~!I` → firmware, `~!@` → mileage. Over the network, replies arrive a byte at a
  time.
- **usblp truncation.** Closing `/dev/usb/lp0` immediately after `write()` lets usblp cancel the
  transfer still in flight, dropping the job's tail (which holds `PRINT`) so nothing prints — seen
  when a job is sent while the printer is still busy with the previous one.
  `transport.usb_flush()` waits for `POLLOUT` (usblp's "write complete") before closing.

## Fonts

- **Body: Handjet** — a dot-matrix face covering Latin, Cyrillic and Hebrew, at 29 px / weight 500 /
  element grid 2 (static instance `xpd/fonts/Handjet-grid2[wght].ttf`). Lighter weights break up
  under thresholding.
- Styling is done with weights (no true italic): body 500, **bold** 900 with a 1 px double strike
  (survives ink spread), *italic* / quotes 400; underline and strike are drawn as lines; code in
  JetBrains Mono; ☐ ☑ • drawn as shapes. Hebrew paragraphs use a bidi engine at a single weight.
- Label fonts: Rubik (default), Handjet, Oswald, Caveat, JetBrains Mono, Yanone Kaffeesatz.

## Credits & license

The code is **MIT** licensed — see [`LICENSE`](LICENSE). The text/raster render engine in
`xpd/thermald/` is adapted from the author's companion ESC/POS thermal-printer project and vendored
here so the package is self-contained.

Bundled fonts keep their own licenses: Handjet, Rubik, Oswald, Caveat, JetBrains Mono, Yanone
Kaffeesatz and the Noto faces are under the **SIL Open Font License 1.1**; DejaVu is under the
permissive **DejaVu Fonts License**. Full texts are in `xpd/fonts/` and `LICENSE`.
