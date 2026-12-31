"""Finding drives, and reading one without any way of writing to it.

The card is opened once, read-only and exclusively. Read-only is enforced by the kernel for
that handle. Exclusive means nothing can mount the card meanwhile, and mounting is what
usually changes a card by accident. No part of h265er runs as root: if the user may not open
the card, the desktop's own drive service (UDisks) asks for the password and hands over a
handle that can only read.
"""
from __future__ import annotations

import errno
import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

from core import Problem

SYSTEM = {"/", "/boot", "/boot/efi", "/home", "/usr", "/var", "/efi", "[SWAP]"}


def lsblk(*args) -> list[dict]:
    try:
        r = subprocess.run(["lsblk", "-J", "-b", "-o", "NAME,PATH,TYPE,SIZE,MODEL,VENDOR,TRAN,HOTPLUG,"
                            "RM,ROTA,FSTYPE,LABEL,UUID,MOUNTPOINTS,DISC-MAX", *args],
                           capture_output=True, text=True, timeout=20)
        return json.loads(r.stdout).get("blockdevices", [])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []


def family(d):
    yield d
    for c in d.get("children") or []:
        yield from family(c)


def drives(kinds=("disk",)) -> list[dict]:
    """Every drive, removable ones first. 'why' says why a drive can't be used."""
    out = []
    for d in lsblk():
        if d["type"] not in kinds or not d["size"] or d["name"].startswith(("zram", "ram")):
            continue
        parts = list(family(d))
        mounts = [m for p in parts for m in (p.get("mountpoints") or []) if m]
        labels = [p["label"] for p in parts if p.get("label")]
        name = " ".join(filter(None, ((d.get("vendor") or "").strip(), (d.get("model") or "").strip())))
        out.append({
            "path": d["path"], "size": int(d["size"]), "name": name or "Unnamed drive",
            "labels": labels, "mounts": mounts, "removable": bool(d.get("hotplug") or d.get("rm")),
            "parts": [p["path"] for p in parts if p.get("mountpoints") and any(p["mountpoints"])],
            "solid": not d.get("rota") and not (d.get("hotplug") or d.get("rm")),
            "hub": behind_hub(d["name"]),
            "why": "This computer runs from it" if SYSTEM & set(mounts) else ""})
    return sorted(out, key=lambda d: (bool(d["why"]), not d["removable"], d["path"]))


def behind_hub(name: str) -> bool:
    """USB paths look like 1-3 (a port on the computer) or 1-3.3 (a port on a hub)."""
    try:
        ports = re.findall(r"/(\d+-[\d.]+)(?=/)", os.path.realpath(f"/sys/block/{name}"))
    except OSError:
        return False
    return bool(ports) and "." in ports[-1]


def disks_under(path) -> set[str]:
    """The physical drives that hold a folder. Empty if that can't be told, and then nothing
    that needs two different drives may go ahead."""
    try:
        r = subprocess.run(["findmnt", "-J", "-v", "-o", "SOURCE,FSTYPE,UUID", "--target", str(path)],
                           capture_output=True, text=True)
        at = json.loads(r.stdout)["filesystems"][0]
        src, kind, uuid = at["source"] or "", at["fstype"] or "", at.get("uuid") or ""
        if kind in ("nfs", "nfs4", "cifs", "smb3", "fuse.sshfs"):
            # Two shares of one server may well be one disk, so the server is what counts.
            host = src.strip("/").split("/")[0] if kind in ("cifs", "smb3") else src.rpartition(":")[0].rpartition("@")[2]
            return {"network:" + host.strip("[]").lower()} if host else set()
        if not src.startswith("/dev/"):
            return set()
        parts = [src]
        if kind == "btrfs":                      # it can span several drives; findmnt names one
            parts = [f"/dev/{p.name}" for p in Path(f"/sys/fs/btrfs/{uuid}/devices").iterdir()]
        out = set()
        for part in parts:
            r = subprocess.run(["lsblk", "-nrso", "PATH,TYPE", part], capture_output=True, text=True)
            disks = {row.split()[0] for row in r.stdout.splitlines() if row.split()[1:] == ["disk"]}
            if not disks:
                return set()
            out |= disks
        return out
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return set()


def unmount(drive: dict) -> None:
    for part in drive["parts"]:
        if shutil.which("udisksctl"):
            cmd = ["udisksctl", "unmount", "-b", part]
        else:
            cmd = ["umount", part]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode and "not mounted" not in r.stderr.lower():
            if "busy" in r.stderr.lower():
                raise Problem("Something is still using the card. Close the file manager and any "
                              "video from it, then try again.")
            raise Problem(f"The card can't be unmounted: {r.stderr.strip() or 'unknown error'}")


def open_card(path: str, size: int) -> int:
    """A handle that can read this drive and nothing else."""
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_EXCL | os.O_CLOEXEC)
    except PermissionError:
        fd = _ask_udisks(path)
    except OSError as e:
        raise Problem(_why_not(e))
    st = os.fstat(fd)
    wrong = not stat.S_ISBLK(st.st_mode) or st.st_rdev != os.stat(path).st_rdev \
        or fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY
    if wrong or os.lseek(fd, 0, os.SEEK_END) != size:
        os.close(fd)
        raise Problem("The drive changed while it was being opened. Choose it again.")
    return fd


def _why_not(e: OSError) -> str:
    if e.errno == errno.EBUSY:
        return "Something is still using the card. Close the file manager, then try again."
    if e.errno in (errno.ENOENT, errno.ENXIO, errno.ENODEV, errno.ENOMEDIUM):
        return "The card isn't there any more. Plug it in again and choose it."
    return f"The card can't be opened ({e.strerror})."


def _ask_udisks(path: str) -> int:
    name = "".join(c if c.isascii() and c.isalnum() else f"_{ord(c):02x}" for c in Path(path).name)
    where = f"/org/freedesktop/UDisks2/block_devices/{name}"
    flags = os.O_EXCL | os.O_CLOEXEC
    try:
        from gi.repository import Gio, GLib
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
            got, fds = bus.call_with_unix_fd_list_sync(
                "org.freedesktop.UDisks2", where, "org.freedesktop.UDisks2.Block", "OpenDevice",
                GLib.Variant("(sa{sv})", ("r", {"flags": GLib.Variant("i", flags)})),
                GLib.VariantType("(h)"), Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
                300_000, None, None)
            return fds.get(got.unpack()[0])
        except GLib.Error as e:
            raise Problem(_said(e.message))
    except ImportError:
        pass
    try:
        import dbus
        try:
            o = dbus.SystemBus().get_object("org.freedesktop.UDisks2", where)
            return o.OpenDevice("r", dbus.Dictionary({"flags": dbus.Int32(flags)}, signature="sv"),
                                dbus_interface="org.freedesktop.UDisks2.Block", timeout=300).take()
        except dbus.DBusException as e:
            raise Problem(_said(str(e)))
    except ImportError:
        raise Problem("h265er needs python3-gobject to open the card: sudo dnf install "
                      "python3-gobject. Or copy the card yourself with ddrescue and choose "
                      "Card image instead.")


def _said(text: str) -> str:
    low = text.lower()
    if "notauthorized" in low or "not authorized" in low or "dismissed" in low:
        return "The password wasn't given, so the card wasn't opened. Nothing was changed."
    if "busy" in low:
        return "Something is still using the card. Close the file manager, then try again."
    return f"The card can't be opened: {text}"


def ddrescue_holes(path) -> list | None:
    """Unread areas from a ddrescue map file, or None if this isn't one."""
    try:
        lines = Path(path).read_text("ascii").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    rows = [l.split() for l in lines if l and not l.startswith("#")]
    if not lines or "ddrescue" not in lines[0].lower() or not rows:
        return None
    try:                                     # the first row is the current position
        return [(int(a, 0), int(n, 0)) for a, n, s, *_ in rows[1:] if s != "+"]
    except ValueError:
        return None
