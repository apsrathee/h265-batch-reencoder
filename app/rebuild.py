"""Experimental: write a new index for media whose own index is gone.

A clip without its index is a long run of frames and sound with nothing to tell them apart.
A healthy clip from the same camera supplies what is missing: how the codec is set up, the
frame rate, and how big the pieces of sound between the frames are. Works for H.264 and
H.265, where every unit begins with its own length. The sound comes along if it is
uncompressed; compressed sound carries no sizes, so then only the picture is rebuilt.

Nothing here is trusted: the result is played to the end like every other clip, and it is
never called more than "Rebuilt".
"""
from __future__ import annotations

import base64
import re
import struct
from array import array

import clips

FAR = 4 << 20                    # how far to look for the next frame after a break
SCRAP = 1 << 16                  # compressed sound between two frames is smaller than this
RATES = (23.976, 24, 25, 29.97, 30, 47.952, 48, 50, 59.94, 60, 100, 119.88, 120, 200, 239.76, 240)


def can(kind: dict) -> bool:
    return kind["codec"].encode("latin-1") in clips.LENGTHS | clips.LENGTHS_HEVC \
        and not kind["codec"].startswith("vv") and bool(kind["types"]) and kind["prefix"] == 4


class Bits:
    """Reads the bit-packed headers of H.264 and H.265."""

    def __init__(self, raw: bytes):
        raw = raw.replace(b"\0\0\3", b"\0\0")
        self.n, self.left = int.from_bytes(raw, "big"), len(raw) * 8

    def u(self, k):
        self.left -= k
        if self.left < 0:
            raise ValueError("too short")
        return self.n >> self.left & (1 << k) - 1

    def ue(self):
        z = 0
        while not self.u(1):
            z += 1
            if z > 32:
                raise ValueError("not a number")
        return (1 << z) - 1 + self.u(z)

    def se(self):
        v = self.ue()
        return (v + 1) // 2 if v & 1 else -(v // 2)


def _sets(entry: bytes, hevc: bool) -> dict:
    """{unit type: first parameter set of that type}"""
    out = {}
    at = entry.find(b"hvcC" if hevc else b"avcC")
    if at < 0:
        return out
    b = entry[at + 4:]
    if hevc:
        p = 23
        for _ in range(b[22]):
            for k in range(int.from_bytes(b[p + 1:p + 3], "big")):
                n = int.from_bytes(b[p + 3:p + 5], "big")
                if not k:
                    out[b[p] & 63] = b[p + 5:p + 5 + n]
                p += 2 + n
            p += 3
    else:
        p, t = 5, 7
        for mask in (31, 255):
            count, p = b[p] & mask, p + 1
            for k in range(count):
                n = int.from_bytes(b[p:p + 2], "big")
                if not k:
                    out[t] = b[p + 2:p + 2 + n]
                p += 2 + n
            t += 1
    return out


def _skip_lists(r, chroma):
    for i in range(8 if chroma != 3 else 12):
        if r.u(1):
            last = nxt = 8
            for _ in range(16 if i < 6 else 64):
                if nxt:
                    nxt = (last + r.se()) % 256
                last = nxt or last


class Avc:
    """Order of pictures in H.264."""

    def __init__(self, entry):
        r = Bits(_sets(entry, False)[7][1:])
        profile = r.u(8)
        r.u(16)
        r.ue()
        chroma, self.planes = 1, 0
        if profile in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
            chroma = r.ue()
            if chroma == 3:
                self.planes = r.u(1)
            r.ue(), r.ue(), r.u(1)
            if r.u(1):
                _skip_lists(r, chroma)
        self.frame_bits = r.ue() + 4
        self.kind = r.ue()
        self.order_bits = 0
        if self.kind == 0:
            self.order_bits = r.ue() + 4
        elif self.kind == 1:
            r.u(1), r.se(), r.se()
            for _ in range(r.ue()):
                r.se()
        r.ue(), r.u(1), r.ue(), r.ue()
        self.whole = r.u(1)                      # only whole frames, no half pictures

    def look(self, unit, head):
        """(stands alone, starts a new count, order or None, half: 0 no, 1 top, 2 bottom, number)"""
        r = Bits(head[1:])
        r.ue()
        intra = r.ue() % 5 in (2, 4)
        r.ue()
        if self.planes:
            r.u(2)
        number, half = r.u(self.frame_bits), 0
        if not self.whole and r.u(1):
            half = 1 + r.u(1)
        if unit == 5:
            r.ue()
        return intra, unit == 5, r.u(self.order_bits) if self.order_bits else None, half, number


class Hevc:
    """Order of pictures in H.265."""

    def __init__(self, entry):
        sets = _sets(entry, True)
        r = Bits(sets[33][2:])
        r.u(4)
        layers = r.u(3)
        r.u(1)
        r.u(96)                                  # profile and level
        flags = [(r.u(1), r.u(1)) for _ in range(layers)]
        if layers:
            r.u(2 * (8 - layers))
        for profile, level in flags:
            r.u(88 * profile + 8 * level)
        r.ue()
        if r.ue() == 3:
            r.u(1)
        r.ue(), r.ue()
        if r.u(1):
            r.ue(), r.ue(), r.ue(), r.ue()
        r.ue(), r.ue()
        self.order_bits = r.ue() + 4
        r = Bits(sets[34][2:])
        r.ue(), r.ue(), r.u(1)
        self.output = r.u(1)
        self.extra = r.u(3)

    def look(self, unit, head):
        r = Bits(head[2:])
        r.u(1)
        alone = 16 <= unit <= 23
        if alone:
            r.u(1)
        r.ue()
        r.u(self.extra)
        r.ue()
        if self.output:
            r.u(1)
        fresh = unit in (19, 20)
        return alone, fresh or 16 <= unit <= 18, 0 if fresh else r.u(self.order_bits), 0, 0


class Reader:
    """Tells frames and sound apart, one step at a time."""

    def __init__(self, src, end, kind):
        self.src, self.end, self.kind = src, end, kind
        self.hevc = kind["codec"].encode("latin-1") in clips.LENGTHS_HEVC
        self.types = set(kind["types"])
        self.most = max(1 << 20, 4 * kind["biggest"])
        sound = kind["sound"]
        self.plain = bool(sound and sound["plain"] and sound["bytes"])
        self.step = sound["bytes"] if self.plain else 1
        self.sizes = sorted((s for s in sound["chunks"] if s >= 64), reverse=True) if self.plain else []
        first = [(t << 1 | x) for t in self.types for x in (0, 1)] if self.hevc else \
            [t | ref << 5 for t in self.types for ref in range(4)]
        # length below 16 MB, then a first byte this camera uses
        self.sign = re.compile(b"(?=\0[\0-\xff]{3}[" + b"".join(b"\\x%02x" % c for c in sorted(set(first))) + b"])",
                               re.DOTALL)

    def unit(self, at):
        """(type, whole length) of the unit here, or None."""
        h = self.src.read(at, 7)
        if len(h) < 7 or h[4] & 0x80:
            return None
        n = int.from_bytes(h[:4], "big")
        t = h[4] >> 1 & 63 if self.hevc else h[4] & 31
        if not 2 <= n <= self.most or t not in self.types or at + 4 + n > self.end:
            return None
        if self.hevc and (h[4] & 1 or h[5] & 0xF8 or not h[5] & 7):
            return None
        return t, 4 + n

    def chain(self, at, k, sound=True) -> int:
        """How many steps from here make sense, k at most."""
        if at >= self.end - 8:
            return k
        if not k:
            return 0
        if sound and self.sizes and self.end - at <= 2 * self.sizes[0] and not (self.end - at) % self.step \
                and not self.unit(at):
            return k                             # nothing but the last piece of sound
        if u := self.unit(at):
            return 1 + self.chain(at + u[1], k - 1)
        if sound:
            for s in self.sizes:
                if self.unit(at + s):
                    return 1 + self.chain(at + s, k - 1, False)
        return 0

    def sound_here(self, at) -> int:
        """Length of the piece of sound at this position, 0 if there is none known."""
        best, most = 0, 0
        for s in self.sizes:
            if at + s <= self.end and (n := self.chain(at + s, 4, False)) > most:
                best, most = s, n
        return best if most >= 3 else 0

    def begins(self, at) -> int:
        """Whole length of a unit here that carries, by its own first bits, the start of a
        picture. 0 if there is none."""
        u = self.unit(at)
        if not u:
            return 0
        t, n = u
        if not _picture(t, self.hevc):           # settings and the like come right before one
            return n + self.begins(at + n) if _opens(t, self.hevc) and self.begins(at + n) else 0
        head = self.src.read(at + 4, 24)
        try:
            b = Bits(head[2 if self.hevc else 1:])
            if self.hevc:
                ok = b.u(1) and (not 16 <= t <= 23 or b.u(1) + 1) and b.ue() == 0
            else:
                ok = b.ue() == 0 and b.ue() <= 9 and b.ue() == 0
        except ValueError:
            return 0
        return n if ok and clips.unbroken(self.src, at, n, 4, self.hevc) else 0

    def next_frame(self, at, near=FAR, sure=True) -> int | None:
        """The next place where a frame starts and leads on to more."""
        far = min(self.end, at + near)
        while at < far:
            b = self.src.read(at, 1 << 16)
            for m in self.sign.finditer(b[:-8]):
                p = at + m.start()
                if p >= far:
                    return None
                if self.chain(p, 4) >= 4:
                    return p
                # With compressed sound there may be a single frame between two pieces of it.
                if not self.plain and (n := self.begins(p)):
                    if not sure or p + n >= self.end - SCRAP \
                            or self.next_frame(p + n, SCRAP, False) is not None:
                        return p
            if len(b) < 1 << 16:
                return None
            at += len(b) - 16
        return None


def frames(src, at, end, kind, tick=lambda at: None, limit=0):
    """([(position, length, [(type, position)])], [(position, length)] of sound, bytes skipped)"""
    r = Reader(src, end, kind)
    video, sound, skipped, now = [], [], 0, None
    many = 1 if r.hevc else 0

    def close():
        nonlocal now
        if now and any(_picture(t, r.hevc) for t, _ in now[2]):
            video.append(now)
        now = None

    while at < end - 8 and not (limit and len(video) >= limit):
        tick(at)
        u = r.unit(at)
        if u and r.chain(at + u[1], 2) < 1 and at + u[1] < end - 8:
            # It leads nowhere. Fine if sound of an unknown length follows, else it was no unit.
            rest = end - at - u[1]
            if r.next_frame(at + u[1]) is None and rest > (2 * max(r.sizes, default=0) if r.plain else SCRAP):
                u = None
        if u:
            t, n = u
            picture = _picture(t, r.hevc)
            begins = picture and bool(src.read(at + 5 + many, 1)[0] & 0x80)
            had = now and any(_picture(x, r.hevc) for x, _ in now[2])
            if had and (begins or not picture and _opens(t, r.hevc)):
                close()
            if now is None:
                now = [at, 0, []]
            now[1] += n
            now[2].append((t, at))
            at += n
            continue
        close()
        n = r.sound_here(at)
        if not n:
            to = r.next_frame(at + 1)          # the one here was just turned down
            left = end - at
            step = kind["sound"]["bytes"] if r.plain else 0
            most = 2 * max(r.sizes, default=0)
            if to is None:
                if r.plain and left <= most and video:
                    n = left - left % step       # the last bit of sound
                    sound.append((at, n))
                    left -= n
                skipped += left
                break
            n = to - at
            if not (r.plain and n <= most and n % step == 0):
                skipped += n
                at = to
                continue
        sound.append((at, n))
        at += n
    close()
    return video, sound, skipped


def _picture(t, hevc) -> bool:
    return t < 32 if hevc else t in (1, 2, 5)


def _opens(t, hevc) -> bool:
    """Units that can only come before the first slice of a picture."""
    return t in (32, 33, 34, 35, 39) if hevc else t in (6, 7, 8, 9)


def _order(src, video, kind, entry):
    """(frames with half pictures joined, order they are shown in, which stand alone)"""
    hevc = kind["codec"].encode("latin-1") in clips.LENGTHS_HEVC
    try:
        codec = Hevc(entry) if hevc else Avc(entry)
    except (ValueError, KeyError, IndexError):
        return video, None, None
    out, alone, orders, turn, high, before = [], [], [], 0, 0, 0
    last = (0, -1)
    for f in video:
        t, pos = next((t, p) for t, p in f[2] if _picture(t, hevc))
        try:
            key, fresh, low, half, number = codec.look(t, src.read(pos + 4, 48))
        except ValueError:
            return video, None, None
        if half and last == (3 - half, number) and f[0] == out[-1][0] + out[-1][1]:
            out[-1][1] += f[1]                   # the second half of the same picture
            last = (0, -1)
            continue
        last = (half, number)
        out.append(list(f))
        alone.append(key)
        if low is None:
            orders.append((len(out), 0))
            continue
        size = 1 << codec.order_bits
        if fresh:
            turn, high, before = turn + 1, 0, 0
        turned = high
        if low < before and before - low >= size // 2:
            turned += size
        elif low > before and low - before > size // 2:
            turned -= size
        orders.append((turn, turned + low))
        # Pictures others don't refer to must not move the count.
        refers = not (hevc and t < 16 and t % 2 == 0) and (hevc or src.read(pos + 4, 1)[0] & 0x60)
        if refers:
            high, before = turned, low
    rank = [0] * len(out)
    for n, i in enumerate(sorted(range(len(out)), key=lambda i: orders[i])):
        rank[i] = n
    return out, rank, alone


def index(src, at, end, kind, shift, tick=lambda at: None, limit=0):
    """A new index for the media between at and end. shift: how much later it all sits in the
    finished file. Returns (index with its header, facts) or None."""
    if not can(kind):
        return None
    entry = base64.b64decode(kind["entry"])
    video, sound, skipped = frames(src, at, end, kind, tick, limit)
    video, rank, alone = _order(src, video, kind, entry)
    if len(video) < 5:
        return None
    scale, step = kind["scale"], kind["step"] or 1
    s = kind["sound"] if sound else None
    fixed = False
    if s and not limit:
        # Uncompressed sound is a clock: it tells if this clip was filmed at another speed.
        real = len(video) / (sum(n for _, n in sound) / s["bytes"] / s["scale"])
        if abs(real / (scale / step) - 1) > .02:
            near = min(RATES, key=lambda x: abs(x - real))
            if abs(real / near - 1) < .02 and skipped < (end - at) / 50:
                scale, step, fixed = round(near * 1000), 1000, True
    length = len(video) * step / scale
    moov = [_box("mvhd", struct.pack(">IIIII", 0, 0, 0, 1000, round(length * 1000)), struct.pack(">IH", 0x10000, 0x100),
                 bytes(10), _MATRIX, bytes(24), struct.pack(">I", 3))]
    w, h = kind["width"], kind["height"]
    later = [r - i for i, r in enumerate(rank)] if rank else []
    first = -min(later, default=0)
    tables = [_table("stsd", [entry]), _table("stts", [struct.pack(">II", len(video), step)])]
    if any(later):
        tables.append(_table("ctts", [struct.pack(">Ii", 1, (x + first) * step) for x in later]))
    if alone and any(alone):
        alone[0] = True
        tables.append(_table("stss", [struct.pack(">I", i) for i, k in enumerate(alone, 1) if k]))
    elif not alone:
        tables.append(_table("stss", [struct.pack(">I", 1)]))
    tables.append(_box("stsz", struct.pack(">III", 0, 0, len(video)), _words("I", [f[1] for f in video])))
    tables += _places([(f[0] + shift, 1) for f in video])
    moov.append(_track(1, length, scale, len(video) * step, "vide", _box("vmhd", struct.pack(">IQ", 1, 0)), tables, w, h, first * step))
    if s:
        rows = [(p + shift, n // s["bytes"]) for p, n in sound]
        count = sum(n for _, n in rows)
        tables = [_table("stsd", [base64.b64decode(s["entry"])]), _table("stts", [struct.pack(">II", count, 1)]),
                  _box("stsz", struct.pack(">III", 0, s["bytes"], count))] + _places(rows)
        moov.append(_track(2, count / s["scale"], s["scale"], count, "soun", _box("smhd", bytes(8)), tables, 0, 0))
    return _box("moov", *moov), {"frames": len(video), "sound": bool(s), "had_sound": bool(kind["sound"]),
                                 "skipped": skipped, "speed": round(scale / step, 3) if fixed else 0}


_MATRIX = struct.pack(">9I", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)


def _box(name, *parts):
    body = b"".join(parts)
    return struct.pack(">I4s", 8 + len(body), name.encode()) + body


def _table(name, rows):
    return _box(name, struct.pack(">II", 0, len(rows)), *rows)


def _words(code, values):
    a = array(code, values)
    a.byteswap()
    return a.tobytes()


def _places(rows):
    """Where each chunk is and how much is in it."""
    runs = []
    for i, (_, n) in enumerate(rows, 1):
        if not runs or runs[-1][1] != n:
            runs.append((i, n))
    big = rows[-1][0] >= 1 << 32
    return [_table("stsc", [struct.pack(">III", i, n, 1) for i, n in runs]),
            _box("co64" if big else "stco", struct.pack(">II", 0, len(rows)), _words("Q" if big else "I", [p for p, _ in rows]))]


def _track(number, seconds, scale, ticks, kind, media, tables, w, h, wait=0):
    return _box("trak",
                _box("tkhd", struct.pack(">IIIIII", 7, 0, 0, number, 0, round(seconds * 1000)), bytes(8),
                     struct.pack(">HHHH", 0, 0, 0 if w else 0x100, 0), _MATRIX, struct.pack(">II", w << 16, h << 16)),
                # Reordered pictures are shown a little late. This lines them up with the sound.
                _box("edts", _table("elst", [struct.pack(">IiI", round(seconds * 1000), wait, 0x10000)])) if wait else b"",
                _box("mdia", _box("mdhd", struct.pack(">IIIIIHH", 0, 0, 0, scale, ticks, 0x55C4, 0)),
                     _box("hdlr", struct.pack(">II4s", 0, 0, kind.encode()), bytes(12), b"\0"),
                     _box("minf", media, _box("dinf", _table("dref", [_box("url ", struct.pack(">I", 1))])),
                          _box("stbl", *tables))))
