"""Read-only access to a card image, and the list of files on it, deleted ones included.

Understands exFAT, FAT12/16/32 and NTFS, on cards with an MBR or GPT partition table or
with none. Nothing here can write: there is no function that does.

What survives a delete, and so what can be trusted:
  exFAT  name, size, position. A one-run flag, or a cluster chain that Linux leaves alone.
  FAT    name (its first letter is lost), size, first cluster. The chain is wiped, so a file
         in pieces has to be put together by its content (see clips.py).
  NTFS   name, size and the full list of pieces, until the record is reused.
"""
from __future__ import annotations

import bisect
import os
import struct
from dataclasses import dataclass, field

MAX_FOLDER = 64 << 20        # no real folder is larger; a damaged one can claim to be
MAX_DEPTH = 40


class Image:
    """The copy of a card. holes: ranges that could not be read from the card."""

    def __init__(self, path, holes=()):
        self.fd = os.open(path, os.O_RDONLY)
        self.size = os.lseek(self.fd, 0, os.SEEK_END)
        self.holes = sorted((int(a), int(n)) for a, n in holes)

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def read(self, at: int, n: int) -> bytes:
        if n <= 0 or at < 0 or at >= self.size:
            return b""
        out = os.pread(self.fd, n, at)
        while len(out) < min(n, self.size - at):          # one call returns 2 GB at most
            more = os.pread(self.fd, n - len(out), at + len(out))
            if not more:
                break
            out += more
        return out

    def unread(self, at: int, n: int) -> int:
        """How many of these bytes could not be read from the card."""
        return sum(max(0, min(at + n, a + k) - max(at, a)) for a, k in self.holes)


class View:
    """Several pieces of an image, read as one file. pieces: [(position, length)]"""

    def __init__(self, img, pieces):
        self.img, self.pieces = img, [(a, n) for a, n in pieces if n > 0]
        self.starts, at = [], 0
        for _, n in self.pieces:
            self.starts.append(at)
            at += n
        self.size = at

    def read(self, at: int, n: int) -> bytes:
        if n <= 0 or at < 0 or at >= self.size:
            return b""
        out, i = [], bisect.bisect_right(self.starts, at) - 1
        while n > 0 and i < len(self.pieces):
            pos, length = self.pieces[i]
            skip = at - self.starts[i]
            part = self.img.read(pos + skip, min(n, length - skip))
            if not part:
                break
            out.append(part)
            at += len(part)
            n -= len(part)
            if skip + len(part) >= length:
                i += 1
        return b"".join(out)


@dataclass
class Entry:
    path: str
    size: int
    deleted: bool
    modified: str                            # as written by the camera, local time
    pieces: list = field(default_factory=list)   # [(position, length)]
    sure: bool = False                       # False: the pieces are a guess
    small: bytes | None = None               # NTFS keeps tiny files inside the record


def partitions(img) -> list[int]:
    """Where each volume starts. 0 is always tried: many cards have no partition table."""
    out = [0]
    b = img.read(0, 512)
    if len(b) == 512 and b[510:512] == b"\x55\xaa":
        for i in range(446, 510, 16):
            kind, first = b[i + 4], struct.unpack("<I", b[i + 8:i + 12])[0]
            if kind == 0xEE:
                out += _gpt(img)
            elif kind in (0x05, 0x0F, 0x85):
                out += _logical(img, first)
            elif first:
                out.append(first * 512)
    return [p for p in dict.fromkeys(out) if p < img.size]


def _gpt(img) -> list[int]:
    for sector in (512, 4096):
        h = img.read(sector, 92)
        if h[:8] == b"EFI PART":
            table, count, width = struct.unpack("<QII", h[72:88])
            if not 128 <= width <= 4096 or count > 1024:
                return []
            t = img.read(table * sector, count * width)
            return [struct.unpack("<Q", t[i + 32:i + 40])[0] * sector
                    for i in range(0, len(t) - 40, width) if any(t[i:i + 16])]
    return []


def _logical(img, base) -> list[int]:
    out, at = [], base
    for _ in range(64):
        b = img.read(at * 512, 512)
        if b[510:512] != b"\x55\xaa":
            break
        first, nxt = struct.unpack("<I", b[454:458])[0], struct.unpack("<I", b[470:474])[0]
        if first:
            out.append((at + first) * 512)
        if not nxt:
            break
        at = base + nxt
    return out


def volumes(img) -> list:
    out = []
    for start in partitions(img):
        for kind in (ExFat, Fat, Ntfs):
            try:
                out.append(kind(img, start))
                break
            except (ValueError, struct.error, IndexError, ZeroDivisionError):
                continue
    return out


def join(pieces) -> list:
    out = []
    for at, n in pieces:
        if out and out[-1][0] + out[-1][1] == at:
            out[-1] = (out[-1][0], out[-1][1] + n)
        else:
            out.append((at, n))
    return out


def stamp(date: int, time: int) -> str:
    return (f"{(date >> 9) + 1980}-{date >> 5 & 15:02}-{date & 31:02} "
            f"{time >> 11:02}:{time >> 5 & 63:02}:{(time & 31) * 2:02}")


class Clustered:
    """What exFAT and FAT share. Clusters are numbered from 2."""
    heap = cluster = count = 0

    def offset(self, c):
        return self.heap + (c - 2) * self.cluster

    def ok(self, c):
        return 2 <= c < self.count + 2

    def busy_at(self, at):
        return self.busy((at - self.heap) // self.cluster + 2)

    def next(self, c):
        raise NotImplementedError

    def busy(self, c) -> bool:
        """Does an existing file own this cluster now?"""
        raise NotImplementedError

    def chain(self, c, limit):
        """The cluster chain, or None if it is broken (usual once a file is deleted)."""
        out, seen = [], set()
        while self.ok(c) and c not in seen and len(out) < limit:
            out.append(c)
            seen.add(c)
            c = self.next(c)
        return out if out and (c >= self.end or len(out) == limit) else None

    def cut(self, clusters, size):
        out, left = [], size
        for c in clusters:
            out.append((self.offset(c), min(left, self.cluster)))
            left -= self.cluster
            if left <= 0:
                break
        return join(out)


class ExFat(Clustered):
    end = 0xFFFFFFF8

    def __init__(self, img, start):
        b = img.read(start, 512)
        if b[3:11] != b"EXFAT   ":
            raise ValueError
        self.img, self.start = img, start
        fat, _, heap, self.count, self.root = struct.unpack("<5I", b[80:100])
        if not 9 <= b[108] <= 12 or b[108] + b[109] > 25:
            raise ValueError
        sector = 1 << b[108]
        self.cluster = sector << b[109]
        self.fat, self.heap = start + fat * sector, start + heap * sector
        self.bitmap = b""

    def next(self, c):
        b = self.img.read(self.fat + 4 * c, 4)
        return struct.unpack("<I", b)[0] if len(b) == 4 else 0

    def busy(self, c):
        c -= 2
        return c // 8 < len(self.bitmap) and bool(self.bitmap[c // 8] >> (c % 8) & 1)

    def files(self):
        root = self.chain(self.root, MAX_FOLDER // self.cluster + 1) or [self.root]
        data = b"".join(self.img.read(self.offset(c), self.cluster) for c in root)
        for i in range(0, len(data) - 31, 32):
            if data[i] == 0x81:
                first, size = struct.unpack("<IQ", data[i + 20:i + 32])
                if self.ok(first):
                    self.bitmap = self.img.read(self.offset(first), min(size, self.count // 8 + 1))
                break
        yield from self._folder(data, "", False, {self.root}, 0)

    def _pieces(self, first, size, one_run):
        n = -(-size // self.cluster)
        if not n or not self.ok(first) or n > self.count:
            return [], False
        run = None if one_run else self.chain(first, n)
        sure = one_run or (run is not None and len(run) == n)
        if not sure or one_run:
            run = range(first, min(first + n, self.count + 2))
        return self.cut(run, size), sure

    def _folder(self, data, parent, gone, seen, depth):
        i, past_end = 0, False
        while i + 32 <= len(data):
            if data[i] & 0x7F != 0x05:
                past_end |= not data[i]      # the list ends here, but old entries can follow
                i += 32
                continue
            n = data[i + 1] + 1
            e = data[i:i + 32 * n]
            if not 3 <= n <= 19 or len(e) < 32 * n or e[32] & 0x7F != 0x40 \
                    or any(e[32 * k] & 0x7F != 0x41 for k in range(2, n)):
                i += 32
                continue
            intact = self._checksum(e) == struct.unpack("<H", e[2:4])[0]
            if past_end and not intact:
                i += 32
                continue
            i += 32 * n
            deleted = gone or not e[0] & 0x80
            time, date = struct.unpack("<HH", e[12:16])
            name = b"".join(e[32 * k + 2:32 * k + 32] for k in range(2, n)) \
                .decode("utf-16-le", "replace")[:e[35]]
            valid, first, size = struct.unpack("<Q", e[40:48])[0], *struct.unpack("<IQ", e[52:64])
            path = f"{parent}/{name}"
            if struct.unpack("<H", e[4:6])[0] & 0x10:
                if first in seen or not self.ok(first) or not 0 < size <= MAX_FOLDER or depth > MAX_DEPTH:
                    continue
                pieces, _ = self._pieces(first, size, bool(e[33] & 2))
                sub = b"".join(self.img.read(a, k) for a, k in pieces)
                yield from self._folder(sub, path, deleted, seen | {first}, depth + 1)
            elif name and size:
                pieces, sure = self._pieces(first, size, bool(e[33] & 2))
                yield Entry(path, size, deleted, stamp(date, time), pieces,
                            sure and intact and valid == size)

    @staticmethod
    def _checksum(e):
        total = 0
        for i, x in enumerate(e):
            if i % 32 == 0:
                x |= 0x80                    # it was made before the delete
            if i not in (2, 3):
                total = (total << 15 & 0xFFFF | total >> 1) + x & 0xFFFF
        return total


# The first letter of a deleted FAT name is gone. Cameras use few names, so it can be told
# from the rest. Anything else gets an underscore.
FIRST_LETTER = {"VI_": "M", "MG_": "I", "SC": "D", "SCF": "D", "OPR": "G", "X01": "G", "H01": "G",
                "L01": "G", "ID_": "V", "XL_": "P", "JI_": "D", "000": "0", "IMG": "D", "CIM": "D"}


class Fat(Clustered):
    def __init__(self, img, start):
        b = img.read(start, 512)
        if len(b) < 512 or b[510:512] != b"\x55\xaa" or b[3:11] in (b"EXFAT   ", b"NTFS    "):
            raise ValueError
        sector, per, reserved, fats, roots, small = struct.unpack("<HBHBHH", b[11:21])
        length16, = struct.unpack("<H", b[22:24])
        total, length32 = struct.unpack("<II", b[32:40])
        if sector not in (512, 1024, 2048, 4096) or not per or per & (per - 1) \
                or not reserved or fats not in (1, 2):
            raise ValueError
        total, length = small or total, length16 or length32
        self.img, self.start = img, start
        self.cluster = sector * per
        self.fat = start + reserved * sector
        self.root_at = self.fat + fats * length * sector
        self.root_len = roots * 32
        self.heap = self.root_at + -(-self.root_len // sector) * sector
        self.count = (total * sector - (self.heap - start)) // self.cluster
        if self.count <= 0 or not length:
            raise ValueError
        self.bits = 12 if self.count < 4085 else 16 if self.count < 65525 else 32
        self.end = {12: 0xFF8, 16: 0xFFF8, 32: 0x0FFFFFF8}[self.bits]
        self.root = struct.unpack("<I", b[44:48])[0] if self.bits == 32 else 0
        self.table = img.read(self.fat, min(length * sector, 256 << 20))

    def next(self, c):
        t = self.table
        if self.bits == 32:
            return struct.unpack("<I", t[4 * c:4 * c + 4])[0] & 0x0FFFFFFF if 4 * c + 4 <= len(t) else 0
        if self.bits == 16:
            return struct.unpack("<H", t[2 * c:2 * c + 2])[0] if 2 * c + 2 <= len(t) else 0
        at = c + c // 2
        if at + 2 > len(t):
            return 0
        v = struct.unpack("<H", t[at:at + 2])[0]
        return v >> 4 if c & 1 else v & 0xFFF

    def busy(self, c):
        return self.next(c) != 0

    def _guess(self, first, size):
        """The chain is wiped, so assume the file simply went on, around what others own."""
        out, c, n = [], first, -(-size // self.cluster)
        while len(out) < n and self.ok(c):
            if not self.busy(c):
                out.append(c)
            c += 1
        return self.cut(out, size)

    def files(self):
        if self.bits == 32:
            run = self.chain(self.root, MAX_FOLDER // self.cluster + 1) or [self.root]
            data = b"".join(self.img.read(self.offset(c), self.cluster) for c in run)
        else:
            data = self.img.read(self.root_at, self.root_len)
        yield from self._folder(data, "", False, {self.root, 0}, 0)

    def _lost_folder(self, first):
        """A deleted folder has no chain left. Read on while it still looks like a folder."""
        out, c = b"", first
        while self.ok(c) and len(out) < MAX_FOLDER:
            b = self.img.read(self.offset(c), self.cluster)
            if len(b) < 32 or (out and (b[0] == 0 or b[11] & 0xC0 or b[1] < 0x20)):
                break
            out += b
            if b[-32] == 0:
                break
            c += 1
        return out

    def _folder(self, data, parent, gone, seen, depth):
        long = []
        for i in range(0, len(data) - 31, 32):
            e = data[i:i + 32]
            if e[0] == 0:
                break
            if e[11] & 0x3F == 0x0F:
                long.insert(0, e)
                continue
            parts, long = long, []
            if e[11] & 0x08 or e[11] & 0xC0 or e[0] == 0x2E:
                continue                                       # label, junk, "." and ".."
            deleted = gone or e[0] == 0xE5
            name = self._name(e, parts)
            hi, time, date, lo, size = struct.unpack("<HHHHI", e[20:32])
            first = lo | (hi << 16 if self.bits == 32 else 0)
            path = f"{parent}/{name}"
            if e[11] & 0x10:
                if first in seen or not self.ok(first) or depth > MAX_DEPTH:
                    continue
                run = None if deleted else self.chain(first, MAX_FOLDER // self.cluster + 1)
                sub = b"".join(self.img.read(self.offset(c), self.cluster) for c in run) if run \
                    else self._lost_folder(first)
                yield from self._folder(sub, path, deleted, seen | {first}, depth + 1)
            elif size:
                n = -(-size // self.cluster)
                run = None if deleted or not self.ok(first) else self.chain(first, n)
                sure = run is not None and len(run) == n
                pieces = self.cut(run, size) if sure else self._guess(first, size)
                yield Entry(path, size, deleted, stamp(date, time), pieces, sure)

    def _name(self, e, parts):
        raw = bytearray(e[:11])
        if raw[0] == 0x05:
            raw[0] = 0xE5
        if e[0] == 0xE5:
            # A long name stores a checksum of the short one, which gives the letter back.
            want = parts[0][13] if parts else None
            rest = raw[1:8].decode("cp437").strip()
            guess = next((v for k, v in FIRST_LETTER.items() if rest.startswith(k)), "_")
            raw[0] = ord(guess)
            if want is not None:
                raw[0] = next((c for c in range(0x21, 0x100) if self._sum(c, raw) == want), raw[0])
        if parts and all(p[13] == self._sum(raw[0], raw) for p in parts):
            text = b"".join(p[1:11] + p[14:26] + p[28:32] for p in parts).decode("utf-16-le", "replace")
            text = text.split("\0")[0].rstrip("\uffff")
            if text:
                return text
        base, ext = (raw[a:b].decode("cp437").rstrip() for a, b in ((0, 8), (8, 11)))
        return f"{base}.{ext}" if ext else base

    @staticmethod
    def _sum(first, raw):
        total = 0
        for c in (first, *raw[1:]):
            total = ((total & 1) << 7) + (total >> 1) + c & 0xFF
        return total


class Ntfs:
    def __init__(self, img, start):
        b = img.read(start, 512)
        if b[3:11] != b"NTFS    ":
            raise ValueError
        self.img, self.start, self.heap = img, start, start
        sector, per = struct.unpack("<HB", b[11:14])
        if sector not in (512, 1024, 2048, 4096):
            raise ValueError
        self.cluster = sector * (per if per <= 128 else 1 << (256 - per))
        total, mft = struct.unpack("<QQ", b[40:56])
        self.count = total * sector // self.cluster
        size = struct.unpack("<b", b[64:65])[0]
        self.record = size * self.cluster if size > 0 else 1 << -size
        if not 512 <= self.record <= 65536:
            raise ValueError
        head = self._fix(img.read(start + mft * self.cluster, self.record))
        runs = self._attributes(head)[1] if head else None
        if not runs or not runs[0]:
            raise ValueError
        self.mft = View(img, runs[0])
        self.used = b""
        note = self._fix(self.mft.read(6 * self.record, self.record))      # $Bitmap
        if note and (d := self._attributes(note)[1]):
            self.used = View(img, d[0]).read(0, min(d[1], 512 << 20)) if d[0] else b""

    def busy_at(self, at):
        c = (at - self.start) // self.cluster
        return c // 8 < len(self.used) and bool(self.used[c // 8] >> (c % 8) & 1)

    def _fix(self, r):
        """Undo the marks NTFS leaves at the end of every sector, or None if they don't match."""
        if len(r) < 48 or r[:4] != b"FILE":
            return None
        at, n = struct.unpack("<HH", r[4:8])
        r = bytearray(r)
        if at + 2 * n > len(r) or n < 2:
            return None
        for k in range(1, n):
            end = k * 512
            if end > len(r) or r[end - 2:end] != r[at:at + 2]:
                return None
            r[end - 2:end] = r[at + 2 * k:at + 2 * k + 2]
        return bytes(r)

    def _attributes(self, r):
        """((parent, name, time), (pieces, size, complete, small)) of one record."""
        at, name, data, split = struct.unpack("<H", r[20:22])[0], None, None, False
        while at + 16 <= len(r):
            kind, size = struct.unpack("<II", r[at:at + 8])
            if kind == 0xFFFFFFFF or size < 16 or at + size > len(r):
                break
            a = r[at:at + size]
            if kind == 0x20:
                split = True                                   # more pieces in other records
            elif kind == 0x30 and not a[8]:
                v = a[struct.unpack("<H", a[20:22])[0]:]
                if len(v) >= 66 and (name is None or v[65] != 2):         # 2: the old 8.3 name
                    name = (struct.unpack("<Q", v[:8])[0] & 0xFFFFFFFFFFFF,
                            v[66:66 + 2 * v[64]].decode("utf-16-le", "replace"),
                            struct.unpack("<Q", v[16:24])[0])
            elif kind == 0x80 and not a[9]:                    # the unnamed stream
                if not a[8]:
                    n, off = struct.unpack("<IH", a[16:22])
                    data = ([], n, True, a[off:off + n])
                elif struct.unpack("<Q", a[16:24])[0] == 0:
                    flags = struct.unpack("<H", a[12:14])[0]
                    real = struct.unpack("<Q", a[48:56])[0]
                    pieces, whole = self._runs(a[struct.unpack("<H", a[32:34])[0]:], real)
                    data = (pieces, real, whole and not flags & 0xC0FF, None)
            at += size
        if data and split:
            data = (data[0], data[1], data[2] and sum(n for _, n in data[0]) >= data[1], data[3])
        return name, data

    def _runs(self, b, size):
        out, at, lcn, left, whole = [], 0, 0, size, True
        while at < len(b) and b[at] and left > 0:
            n, o = b[at] & 15, b[at] >> 4
            count = int.from_bytes(b[at + 1:at + 1 + n], "little")
            step = int.from_bytes(b[at + 1 + n:at + 1 + n + o], "little", signed=True)
            at += 1 + n + o
            if not count:
                break
            lcn += step
            if not o or not 0 <= lcn < self.count:
                whole = False                                  # sparse, or not to be trusted
                break
            out.append((self.start + lcn * self.cluster, min(left, count * self.cluster)))
            left -= count * self.cluster
        return join(out), whole and left <= 0

    def files(self):
        folders, found = {}, []
        for n in range(self.mft.size // self.record):
            raw = self.mft.read(n * self.record, self.record)
            r = self._fix(raw)
            if not r:
                continue
            flags = struct.unpack("<H", r[22:24])[0]
            if struct.unpack("<Q", r[32:40])[0]:
                continue                                       # continues another record
            name, data = self._attributes(r)
            if not name:
                continue
            if flags & 2:
                folders[n] = name
            elif data and data[1] and n >= 24:
                found.append((name, data, not flags & 1))
        for (parent, name, when), (pieces, size, sure, small), deleted in found:
            path, seen = name, set()
            while parent in folders and parent != 5 and parent not in seen and len(seen) < MAX_DEPTH:
                seen.add(parent)
                path = f"{folders[parent][1]}/{path}"
                parent = folders[parent][0]
            yield Entry("/" + path, size, deleted, _filetime(when), pieces, sure, small)


def _filetime(t):
    import datetime
    try:
        return str(datetime.datetime(1601, 1, 1) + datetime.timedelta(microseconds=t // 10))[:19]
    except OverflowError:
        return ""
