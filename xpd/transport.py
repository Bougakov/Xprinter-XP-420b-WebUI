"""Byte transports to the XP-420B: network (raw :9100) with USB (usblp, /dev/usb/lp0) fallback.

Every job is two transmissions -- the SIZE/GAP *prime*, a settle pause, then the job -- because
this firmware latches the label length one job late (README "one-job-late SIZE quirk").

Status is thin: the printer ignores <ESC>!? on both links, but answers `~!T` (model name) on USB
and the network. So a probe tells us "reachable", never paper-out or head-open.
"""
import glob
import logging
import os
import select
import socket
import time

CHUNK = 4096
PROBE = b"~!T\r\n"
USB_ID = ("2d37", "83d7")           # Zhuhai Poskey Technology Co.,Ltd XP-420B (as lsusb shows it)
SYSFS_USB = "/sys/bus/usb/devices"
log = logging.getLogger("xpd.transport")


class TransportError(OSError):
    pass


# ---------------------------------------------------------------------------------- USB

def _usb_open(path, write_only=False):
    if not os.path.exists(path):
        raise TransportError(f"{path} missing: printer off or unplugged")
    flags = (os.O_WRONLY if write_only else os.O_RDWR) | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        return os.open(path, flags)
    except PermissionError as e:
        raise TransportError(f"{path}: permission denied (user not in group lp?)") from e


def _poll(fd, events, timeout):
    p = select.poll()
    p.register(fd, events)
    return bool(p.poll(max(0.0, timeout) * 1000))


def usb_write(fd, data, timeout):
    """Write everything; `timeout` is how long the printer may refuse data, not a total."""
    view = memoryview(data)
    deadline = time.monotonic() + timeout
    while view:
        try:
            n = os.write(fd, view[:CHUNK])
        except BlockingIOError:
            n = 0
        if n:
            view = view[n:]
            deadline = time.monotonic() + timeout
        elif not _poll(fd, select.POLLOUT, deadline - time.monotonic()):
            raise TransportError(f"printer accepted no data for {timeout:.0f} s ({len(view)} bytes left)")


def usb_flush(fd, timeout):
    """Wait until usblp has handed the last write to the printer. Essential before close():
    usblp_release() kills in-flight URBs, so closing early silently drops the tail of the job --
    which holds PRINT, so nothing prints. (Seen live: a job sent while the printer was still busy
    with the previous one vanished.) usblp reports POLLOUT only once its write URB has completed."""
    if not _poll(fd, select.POLLOUT, timeout):
        raise TransportError(f"printer did not take the end of the job within {timeout:.0f} s")


def usb_query(path, cmd=PROBE, timeout=1.5):
    fd = _usb_open(path)
    try:
        while True:  # drain any stale reply
            try:
                if not os.read(fd, 256):
                    break
            except BlockingIOError:
                break
        usb_write(fd, cmd, 3.0)
        out, deadline = b"", time.monotonic() + timeout
        while time.monotonic() < deadline:
            if _poll(fd, select.POLLIN, min(0.1, deadline - time.monotonic())):
                try:
                    out += os.read(fd, 256)
                except BlockingIOError:
                    pass
            elif out:
                break
        return out
    finally:
        os.close(fd)


# ---------------------------------------------------------------------------------- network

def net_send(data, host, port, timeout=10.0):
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.sendall(data)
    except OSError as e:
        raise TransportError(f"{host}:{port}: {e}") from e


def net_query(host, port, cmd=PROBE, timeout=2.0):
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.sendall(cmd)
            s.settimeout(timeout)
            out = s.recv(64)            # the reply trickles in a byte at a time: read until idle
            s.settimeout(0.3)
            while out and len(out) < 64:
                try:
                    more = s.recv(64)
                except OSError:
                    break
                if not more:
                    break
                out += more
            return out
    except OSError:
        return b""


def usb_present(root=None):
    """Is the XP-420B on the USB bus? Reads sysfs (what lsusb reads), so it works whether or not
    usblp has bound the device and created /dev/usb/lp0."""
    for d in glob.glob(os.path.join(root or SYSFS_USB, "*")):
        try:
            with open(os.path.join(d, "idVendor")) as v, open(os.path.join(d, "idProduct")) as p:
                if (v.read().strip().lower(), p.read().strip().lower()) == USB_ID:
                    return True
        except OSError:
            continue
    return False


# ---------------------------------------------------------------------------------- printer

class Undelivered(TransportError):
    """The link failed before any job byte reached the printer: safe to try the next link."""


class Printer:
    """Network first, USB as the fallback (auto), or one link pinned. Stateless between jobs: each
    job opens its own socket / USB node, so a printer that was off or replugged needs no recovery."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.mode = cfg["transport"]
        # Checked once, at service start: with no XP-420B on the USB bus, auto mode runs network
        # only (no USB attempts or probes). Plugging the printer in later needs a service restart.
        self.usb_enabled = False
        if self.mode in ("auto", "usb"):
            self.usb_enabled = usb_present()
            vidpid = ":".join(USB_ID)
            if self.usb_enabled:
                log.info("XP-420B (%s) found on USB: %s", vidpid,
                         "USB fallback enabled" if self.mode == "auto" else "USB transport")
            elif self.mode == "auto":
                log.info("XP-420B (%s) not on USB at start: USB fallback disabled, network only", vidpid)
            else:
                log.warning("transport = usb but no XP-420B (%s) on USB: jobs will fail until it is "
                            "plugged in", vidpid)

    @property
    def dry_run(self):
        return self.mode.startswith("file:")

    def _links(self):
        if self.mode in ("usb", "net"):
            return [self.mode]
        return ["net"] + (["usb"] if self.usb_enabled and os.path.exists(self.cfg["usb"]) else [])

    def probe(self):
        """-> (link | None, model): the first link that answers ~!T. For the status display only."""
        if self.dry_run:
            return "file", "dry run"
        for link in self._links():
            try:
                r = usb_query(self.cfg["usb"]) if link == "usb" else net_query(self.cfg["host"], self.cfg["port"])
            except TransportError:
                continue
            if r:
                return link, r.decode("ascii", "replace").strip()
        return None, ""

    def send(self, prime, job, timeout=30.0):
        """Prime, settle, job, on the first link that takes it. Returns the link used.
        Falls through to the next link only if the job had not started on the previous one --
        a job that failed part-way is reported, never re-sent (that could print it twice)."""
        if self.dry_run:
            with open(self.mode[5:], "ab") as f:
                f.write(prime + job)
            return "file"
        errors = []
        for link in self._links():
            try:
                (self._usb if link == "usb" else self._net)(prime, job, timeout)
                return link
            except Undelivered as e:
                errors.append(f"{link}: {e}")
        raise TransportError("printer not reachable (" + "; ".join(errors) + ")")

    def _usb(self, prime, job, timeout):
        try:
            fd = _usb_open(self.cfg["usb"], write_only=True)
        except TransportError as e:
            raise Undelivered(str(e)) from e
        try:
            try:
                usb_write(fd, prime, timeout)
                usb_flush(fd, timeout)             # settle counts from when the printer has the prime
            except TransportError as e:
                raise Undelivered(str(e)) from e   # the prime only sets SIZE/GAP: nothing printed
            time.sleep(self.cfg["settle"])
            usb_write(fd, job, timeout)
            usb_flush(fd, timeout)
        finally:
            os.close(fd)

    def _net(self, prime, job, timeout):
        host, port = self.cfg["host"], self.cfg["port"]
        try:
            net_send(prime, host, port, min(timeout, 5.0))
            time.sleep(self.cfg["settle"])
            s = socket.create_connection((host, port), timeout=min(timeout, 5.0))
        except OSError as e:
            raise Undelivered(f"{host}:{port}: {e}") from e
        try:
            s.settimeout(timeout)
            s.sendall(job)
        except OSError as e:
            raise TransportError(f"{host}:{port}: failed mid-job: {e}") from e
        finally:
            s.close()
