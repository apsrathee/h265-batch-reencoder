"""Find MP4, MOV and M4V clips in a card image by their content.

A clip has an INDEX ("moov": where every frame is) and MEDIA ("mdat": the frames). Cameras
arrange them in different ways, and cards store files in pieces:

    ftyp mdat moov        phones, GoPro, Sony, Canon mirrorless: one run, index last
    ftyp moov mdat        edited or downloaded files: one run, index first
    mdat ... ftyp moov    Canon 600D: two separate runs, index after its media
    any of these in pieces

So nothing is assumed. Every index is tried against every place its media could be, and the
bytes decide: frames have a structure that lands exactly where the index says, or it doesn't.
That proves the position, not that every byte is intact. rescue.py plays each clip to check.
"""
from __future__ import annotations

import bisect
import re
import struct
from array import array
from dataclasses import dataclass, field

import volumes

SECTOR = 512
CHUNK = 8 << 20
MAX_INDEX = 512 << 20
MAX_FRAMES = 20_000_000
ATOMS = {b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide", b"uuid", b"udta", b"meta", b"pnot",
         b"PICT", b"moof", b"mfra", b"sidx", b"styp", b"emsg", b"prft", b"thum", b"frea", b"sefd",
         b"mpvd", b"PANA", b"beam"}
LENGTHS = {b"avc1", b"avc3", b"dva1", b"dvav"}
LENGTHS_HEVC = {b"hvc1", b"hev1", b"dvh1", b"dvhe", b"vvc1", b"vvi1"}
JPEG = {b"jpeg", b"mjpa", b"mjpb", b"MJPG", b"AVDJ", b"dmb1"}
PRORES = {b"apcn", b"apch", b"apcs", b"apco", b"ap4h", b"ap4x"}
MPEG4 = {b"mp4v", b"XVID", b"DIVX", b"FMP4", b"DX50", b"m2v1", b"mpg2", b"xdvb", b"xdvc", b"hdv2",
         b"hdv3", b"mx5p", b"xd5b", b"xd59", b"xd55"}


@dataclass
class Track:
    kind: str                                   # "video", "audio" or something else
    codec: bytes = b""
    prefix: int = 4                             # bytes in each length prefix (H.264, HEVC)
    seconds: float = 0.0
    at: array = field(default_factory=lambda: array("Q"))       # per frame, video only
    size: array = field(default_factory=lambda: array("I"))
    time: array = field(default_factory=lambda: array("d"))
    key: array | None = None                    # numbers of the frames that stand alone
    chunks: list = field(default_factory=list)  # sound only: (position, bytes, start, length in s)
    entry: bytes = b""                          # the codec's own description, as the camera wrote it
    scale: int = 0
    step: int = 0                               # ticks per frame, when it is constant
    shuffled: bool = False                      # frames are shown in another order (B-frames)
    show: array = field(default_factory=lambda: array("d"))     # when each frame is shown


@dataclass
class Index:
    tracks: list
    created: int                                # seconds since 1904, 0 if not set
    seconds: float
    low: int                                    # first and last byte of media in the file
    high: int
    parts: bool                                 # a "fragmented" MP4: more indexes follow

    @property
    def video(self):
        return next((t for t in self.tracks if t.kind == "video" and len(t.at)), None)


# ---------------------------------------------------------------- reading the index

def atom(src, at):
    """(name, header length, total length) of the part at this position, or None."""
    h = src.read(at, 16)
    if len(h) < 8 or h[4:8] not in ATOMS:
        return None
    size, head = struct.unpack(">I", h[:4])[0], 8
    if size == 1 and len(h) == 16:
        size, head = struct.unpack(">Q", h[8:16])[0], 16
    elif size == 0:
        size = src.size - at                    # "until the end of the file"
    return (h[4:8], head, size) if size >= head else None


def walk(src, at, limit=100_000):
    """The parts of a file one after another, for as long as they make sense."""
    while limit and at < src.size and (a := atom(src, at)):
        yield a[0], at, a[1], a[2]
        at += a[2]
        limit -= 1


def boxes(b, start, end):
    while start + 8 <= end:
        size, kind = struct.unpack(">I4s", b[start:start + 8])
        head = 8
        if size == 1 and start + 16 <= end:
            size, head = struct.unpack(">Q", b[start + 8:start + 16])[0], 16
        if size < head or start + size > end:
            return
        yield kind, start + head, start + size
        start += size


def find(b, path, start, end):
    for kind, s, e in boxes(b, start, end):
        if kind == path[0]:
            return (s, e) if len(path) == 1 else find(b, path[1:], s, e)
    return None


def table(b, box, fmt):
    """Rows of a table, never more than the box really holds."""
    if not box:
        return []
    s, e = box
    n, w = struct.unpack(">I", b[s + 4:s + 8])[0], struct.calcsize(fmt)
    n = max(0, min(n, (e - s - 8) // w))
    return list(struct.iter_unpack(fmt, b[s + 8:s + 8 + n * w]))


def read_index(moov: bytes) -> Index | None:
    """moov: the contents of the index, without its 8-byte header. None if unusable."""
    try:
        head = find(moov, [b"mvhd"], 0, len(moov))
        if not head:
            return None
        long = moov[head[0]] == 1
        created = struct.unpack(">Q" if long else ">I", moov[head[0] + 4:head[0] + (12 if long else 8)])[0]
        at = head[0] + (20 if long else 12)
        scale = struct.unpack(">I", moov[at:at + 4])[0]
        length = struct.unpack(">Q" if long else ">I", moov[at + 4:at + (12 if long else 8)])[0]
        tracks, low, high = [], None, 0
        for kind, s, e in boxes(moov, 0, len(moov)):
            if kind == b"trak" and (t := _track(moov, s, e)):
                track, a, z = t
                tracks.append(track)
                if z:
                    low, high = a if low is None else min(low, a), max(high, z)
        parts = find(moov, [b"mvex"], 0, len(moov)) is not None
        if not tracks or (low is None and not parts):
            return None
        seconds = max([t.seconds for t in tracks] + [length / scale if scale and length < 1 << 40 else 0])
        return Index(tracks, created, seconds, low or 0, high, parts)
    except (struct.error, IndexError, ValueError, OverflowError, MemoryError):
        return None


def _track(b, s, e):
    mdia = find(b, [b"mdia"], s, e)
    stbl = mdia and find(b, [b"minf", b"stbl"], *mdia)
    kind = mdia and find(b, [b"hdlr"], *mdia)
    clock = mdia and find(b, [b"mdhd"], *mdia)
    if not (stbl and kind and clock):
        return None
    name = b[kind[0] + 8:kind[0] + 12]
    t = Track({b"vide": "video", b"soun": "audio"}.get(name, "other"))
    box = lambda k: find(b, [k], *stbl)
    if (d := box(b"stsd")) and d[1] - d[0] >= 16:
        t.codec = b[d[0] + 12:d[0] + 16]
        t.entry = b[d[0] + 8:d[0] + 8 + min(65536, struct.unpack(">I", b[d[0] + 8:d[0] + 12])[0])]
        if t.codec in LENGTHS | LENGTHS_HEVC:
            hevc = t.codec in LENGTHS_HEVC
            i = b.find(b"hvcC" if hevc else b"avcC", d[0], d[1])
            if i >= 0:
                t.prefix = (b[i + (25 if hevc else 8)] & 3) + 1
    long = b[clock[0]] == 1
    at = clock[0] + (20 if long else 12)
    scale = t.scale = struct.unpack(">I", b[at:at + 4])[0]
    t.shuffled = box(b"ctts") is not None
    chunks = [c for c, in (table(b, box(b"stco"), ">I") or table(b, box(b"co64"), ">Q"))]
    z = box(b"stsz")
    if not z or not chunks:
        ticks = struct.unpack(">Q" if long else ">I", b[at + 4:at + (12 if long else 8)])[0]
        t.seconds = ticks / scale if scale and ticks < 1 << 40 else 0
        return t, 0, 0
    fixed, count = struct.unpack(">II", b[z[0] + 4:z[0] + 12])
    each = None
    if not fixed:
        count = min(count, (z[1] - z[0] - 12) // 4, MAX_FRAMES)
        each = array("I", b[z[0] + 12:z[0] + 12 + 4 * count])
        each.byteswap()
    runs = [r for r in table(b, box(b"stsc"), ">III") if r[1]]
    low, high, i, r = None, 0, 0, 0
    keep, sound = t.kind == "video", t.kind == "audio"
    deltas = table(b, box(b"stts"), ">II")
    t.step = max(deltas, default=(0, 0))[1]
    per = deltas[0][1] if deltas else 0         # sound: every sample or packet lasts as long
    for c, pos in enumerate(chunks, 1):
        while r + 1 < len(runs) and runs[r + 1][0] <= c:
            r += 1
        n = min(runs[r][1] if runs else 1, count - i)
        if n <= 0:
            break
        end = pos
        if keep:
            if len(t.at) + n > MAX_FRAMES:
                return None
            for k in range(i, i + n):
                size = fixed or each[k]
                t.at.append(end)
                t.size.append(size)
                end += size
        else:
            end += n * fixed if fixed else sum(each[i:i + n])
            if sound and scale and len(t.chunks) < 2_000_000:
                t.chunks.append((pos, end - pos, i * per / scale, n * per / scale))
        i += n
        if end > pos:
            low, high = pos if low is None else min(low, pos), max(high, end)
    ticks = 0
    for n, d in deltas:
        if keep:
            for _ in range(min(n, len(t.at) - len(t.time))):
                t.time.append(ticks / scale if scale else 0.0)
                ticks += d
        else:
            ticks += n * d
    while keep and len(t.time) < len(t.at):
        t.time.append(t.time[-1] if t.time else 0.0)
    t.seconds = ticks / scale if scale else 0.0
    if keep:
        t.show = array("d", t.time)
        i = 0
        for n, d in table(b, box(b"ctts"), ">Ii"):
            for i in range(i, min(i + n, len(t.show))):
                t.show[i] += d / scale if scale else 0
            i += 1
        first = min(t.show, default=0)
        for i in range(len(t.show)):
            t.show[i] -= first
    if keep and (k := box(b"stss")):
        t.key = array("I", (n - 1 for n, in table(b, k, ">I") if 0 < n <= len(t.at)))
    return t, low or 0, high


# ---------------------------------------------------------------- does a frame fit here?

def frame_fits(src, at, size, track) -> bool:
    """Does a frame of exactly this size start at this position? One rule per codec."""
    if not size:
        return True
    c = track.codec
    if c in LENGTHS or c in LENGTHS_HEVC:
        return _lengths(src, at, size, track.prefix, c in LENGTHS_HEVC)
    if c in PRORES:
        h = src.read(at, 8)
        return h[4:8] == b"icpf" and 8 < struct.unpack(">I", h[:4])[0] <= size
    if c in JPEG:
        return src.read(at, 3) == b"\xff\xd8\xff" and b"\xff\xd9" in src.read(at + max(0, size - 4096), 4096)
    if c == b"av01":
        return _av1(src, at, size)
    if c in MPEG4:
        h = src.read(at, 4)
        return h[:3] == b"\0\0\1" and (h[3] >= 0xB0 or h[3] < 0x30)
    if c in (b"vp09", b"vp08"):
        h = src.read(at, 4)
        return len(h) == 4 and (h[0] >> 6 == 2 if c == b"vp09" else any(h))
    # Not a codec with a rule here. Weak, so such clips lean on being played afterwards.
    return any(src.read(at, 64)) and any(src.read(at + size - min(size, 64), 64))


def _lengths(src, at, size, prefix, hevc):
    end, first = at + size, True
    while at < end:
        h = src.read(at, prefix + 2)
        if len(h) < prefix + 2:
            return False
        n = int.from_bytes(h[:prefix], "big")
        if n < 2 or h[prefix] & 0x80:
            return False
        if hevc:
            if not h[prefix + 1] & 7:           # the layer number is never 0
                return False
        elif not h[prefix] & 31:
            return False
        at += prefix + n
        first = False
    return at == end and not first


PLAIN_SOUND = {b"sowt", b"twos", b"lpcm", b"in24", b"in32", b"raw ", b"fl32", b"fl64", b"ipcm"}


def slices(src, at, size, prefix, hevc):
    """[(position, type, length without prefix)] of the units a frame is made of."""
    end = at + size
    while at + prefix < end:
        h = src.read(at, prefix + 1)
        n = int.from_bytes(h[:prefix], "big")
        if len(h) < prefix + 1 or n < 2 or at + prefix + n > end:
            return
        yield at, h[prefix] >> 1 & 63 if hevc else h[prefix] & 31, n
        at += prefix + n


BROKEN = re.compile(rb"\0\0[\0-\2]")


def unbroken(src, at, size, prefix, hevc) -> bool:
    end = at + size
    while at + prefix < end:
        h = src.read(at, prefix + 1)
        n = int.from_bytes(h[:prefix], "big")
        if len(h) < prefix + 1 or n < 1 or at + prefix + n > end:
            return True                         # not this function's business
        if (h[prefix] >> 1 & 63) < 32 if hevc else h[prefix] & 31 in (1, 5):
            body = src.read(at + prefix, n).rstrip(b"\0")
            if BROKEN.search(body):
                return False
        at += prefix + n
    return True


def _av1(src, at, size):
    end = at + size
    while at < end:
        h = src.read(at, 10)
        if len(h) < 2 or h[0] & 0x80 or not h[0] >> 3 & 15:
            return False
        i = 2 if h[0] & 4 else 1
        if not h[0] & 2:
            return True                         # the last one may leave its length out
        n = shift = 0
        while True:
            if i >= len(h) or shift > 28:
                return False
            n |= (h[i] & 0x7F) << shift
            shift += 7
            i += 1
            if not h[i - 1] & 0x80:
                break
        at += i + n
    return at == end


# ---------------------------------------------------------------- where is everything?

@dataclass
class Marks:
    heads: list = field(default_factory=list)       # "ftyp": a file starts here
    media: list = field(default_factory=list)       # "mdat"
    indexes: dict = field(default_factory=dict)     # position of "moov": its length


def scan(img, tick=lambda done, total: None) -> Marks:
    """One pass over the whole image. Fast: it reads in big blocks and searches those."""
    m, at, keep = Marks(), 0, 32
    while at < img.size:
        b = img.read(at, CHUNK + keep)
        if not b:
            break
        for word, use in ((b"ftyp", _head), (b"mdat", _media), (b"moov", _index)):
            i = b.find(word)
            while i >= 0:
                if (i >= 4 or not at) and i < CHUNK + 4:
                    use(img, at + i - 4, b[max(0, i - 4):i + 28], m)
                i = b.find(word, i + 1)
        tick(min(at + CHUNK, img.size), img.size)
        at += CHUNK
    m.heads, m.media = sorted(set(m.heads)), sorted(set(m.media))
    return m


def _head(img, at, h, m):
    if at >= 0 and at % SECTOR == 0 and 16 <= int.from_bytes(h[:4], "big") <= 1024 \
            and all(32 <= c < 127 for c in h[8:12]):
        m.heads.append(at)
        for kind, pos, _, _ in walk(img, at, 8):    # its media need not start at a sector
            if kind == b"mdat":
                m.media.append(pos)
                break


def _media(img, at, h, m):
    if at >= 0 and at % SECTOR == 0:
        size = int.from_bytes(h[:4], "big")
        if size <= 1 or size >= 16:
            m.media.append(at)


def _index(img, at, h, m):
    size = int.from_bytes(h[:4], "big")
    if at >= 0 and h[12:16] == b"mvhd" and 100 < size <= min(MAX_INDEX, img.size - at):
        m.indexes[at] = size


# ---------------------------------------------------------------- putting clips together

@dataclass(eq=False)
class Clip:
    index_at: int                               # where "moov" is in the image, -1 for listed files
    index: Index
    moov: bytes                                 # with its header
    pieces: list = field(default_factory=list)  # [(position in the file, in the image, length)]
    front: bytes = b""                          # new header, when the old one is gone
    back: bytes = b""                           # index written behind the media
    size: int = 0
    score: float = 0.0                          # share of all video frames that fit
    good: list = field(default_factory=list)    # [(first frame, last frame + 1)]
    joins: list = field(default_factory=list)   # [(earliest, latest, chosen, old, new base)]
    start: int = -1                             # image position of the first byte, for names
    media_start: int = -1
    frames_listed: int = 0                      # streamed files: video frames in all pieces
    whole: bool = False                         # streamed files: proven to be complete

    def view(self, img):
        return Mapped(img, self.pieces)

    def where(self, at):
        """Position in the image of this byte of the file."""
        for f, pos, n in self.pieces:
            if f <= at < f + n:
                return pos + at - f
        return at

    def frames(self):
        return len(self.index.video.at) if self.index.video else 0

    def spans(self):
        """[(start, length)] of the image this clip claims."""
        return volumes.join(sorted((at, n) for _, at, n in self.pieces))


class Mapped:
    """A file whose parts are known by their position in the file. Gaps read as nothing."""

    def __init__(self, img, pieces):
        self.img, self.pieces = img, sorted(pieces)
        self.size = max((f + n for f, _, n in self.pieces), default=0)

    def read(self, at, n):
        for f, pos, length in self.pieces:
            if f <= at < f + length:
                part = self.img.read(pos + at - f, min(n, length - (at - f)))
                if len(part) == n or not part:
                    return part
                return part + self.read(at + len(part), n - len(part))
        return b""


class Shifted:
    """The image seen from one guess of where the file starts."""

    def __init__(self, img, base):
        self.img, self.base, self.size = img, base, img.size - base

    def read(self, at, n):
        return self.img.read(self.base + at, n)


def spread(n, k):
    return range(n) if n <= k else [i * (n - 1) // (k - 1) for i in range(k)]


def quick(src, video, probes=40) -> float:
    picks = list(spread(len(video.at), probes))
    return sum(frame_fits(src, video.at[i], video.size[i], video) for i in picks) / len(picks)


def measure(src, clip, tick=lambda: None, grid=(0, 1)) -> None:
    """Test every video frame and note the stretches that fit.

    A card is overwritten in whole clusters. So when a frame doesn't fit, its neighbours in the
    same clusters are suspects as well, even if their own structure looks fine.
    """
    v, bad, hits = clip.index.video, [], 0
    for i in range(len(v.at)):
        if i % 4096 == 0:
            tick()
        if frame_fits(src, v.at[i], v.size[i], v):
            hits += 1
        else:
            bad.append((v.at[i], v.at[i] + v.size[i]))
    # Inside a slice, two zero bytes are never followed by 0, 1 or 2. Foreign data doesn't know
    # that. If a camera itself breaks this rule, it breaks it everywhere, so then it says nothing.
    if v.codec in LENGTHS or v.codec in LENGTHS_HEVC:
        odd = []
        for i in range(len(v.at)):
            tick()
            if not unbroken(src, v.at[i], v.size[i], v.prefix, v.codec in LENGTHS_HEVC):
                odd.append((v.at[i], v.at[i] + v.size[i]))
        known = set(bad)
        inner = [x for x in odd if x not in known]
        if len(inner) * 2 < len(v.at):
            bad = sorted(bad + inner)
            hits -= len(inner)
    clip.good, clip.score = [(0, len(v.at))], hits / len(v.at) if len(v.at) else 0.0
    heap, size = grid
    wide = []
    for a, b in bad:
        a -= (clip.where(a) - heap) % size
        b += (heap - clip.where(b - 1) - 1) % size
        if wide and a <= wide[-1][1]:
            wide[-1][1] = max(b, wide[-1][1])
        else:
            wide.append([a, b])
    exclude(clip, wide)


def exclude(clip, ranges) -> None:
    """Take every frame that touches one of these ranges of the file out of the good ones."""
    v, bad = clip.index.video, bytearray(len(clip.index.video.at))
    ranges = sorted(ranges)
    starts = [a for a, _ in ranges]
    for i in range(len(v.at)):
        k = bisect.bisect_left(starts, v.at[i] + v.size[i])
        if k and max(b for _, b in ranges[max(0, k - 4):k]) > v.at[i]:
            bad[i] = 1
    out = []
    for a, b in clip.good:
        start = None
        for i in range(a, b):
            if bad[i] and start is not None:
                out.append((start, i))
                start = None
            elif not bad[i] and start is None:
                start = i
        if start is not None:
            out.append((start, b))
    clip.good = out


class Finder:
    """Matches every index to its media."""

    def __init__(self, img, grid=(), tick=lambda done, total: None):
        """grid: [(first cluster position, cluster size, busy_at(position) or None)]"""
        self.img, self.tick = img, tick
        self.grid = list(grid) or [(0, 4096, None)]
        self.taken: dict[int, Clip] = {}         # image position of the media: its owner

    def cluster_of(self, at):
        best = None
        for heap, size, busy in self.grid:
            if heap <= at and (best is None or heap > best[0]):
                best = (heap, size, busy)
        return best or self.grid[0]

    def run(self, marks: Marks) -> list[Clip]:
        self.marks = marks
        clips, seen = [], {}
        order = sorted(marks.indexes)
        for n, at in enumerate(order):
            self.tick(n, len(order))
            moov = self.img.read(at, marks.indexes[at])
            index = read_index(moov[8:])
            if index and (index.video or index.parts or index.high):
                clips.append(Clip(at, index, moov))
        found = []
        todo = clips[::-1]
        while todo:
            self.tick(len(found), len(clips))
            c = todo.pop()
            if not self.place(c):
                if c.moov not in seen:           # the same index twice is one clip, not two
                    found.append(c)
                continue
            rival = self.taken.get(c.media_start)
            if rival is not None:
                if rival.moov == c.moov:
                    continue                     # a second copy of the index
                if rival.score >= c.score:
                    self.reset(c)
                    found.append(c)
                    continue
                self.reset(rival)
                found = [x for x in found if x is not rival]
                todo.append(rival)               # it lost its media, so it looks again
            self.taken[c.media_start] = c
            seen[c.moov] = True
            found.append(c)
        return [c for c in found if c.score or c.moov not in seen]

    @staticmethod
    def reset(c):
        c.pieces, c.score, c.good, c.joins, c.front, c.back = [], 0.0, [], [], b"", b""
        c.start = c.media_start = -1

    # --- one index

    def place(self, c: Clip) -> bool:
        img, ix = self.img, c.index
        head = self.head_of(c)
        if ix.parts:
            return self._fragmented_file(c, head)
        v = ix.video
        if not v:
            return self._no_video(c, head)
        best, best_score, begins, known = None, 0.0, None, []
        for base, media in self.candidates(c, head):
            if media in self.taken and self.taken[media].score >= 1:
                continue
            src = Shifted(img, base)
            score = quick(src, v)
            if score:
                known.append(base)
                if begins is None and all(frame_fits(src, v.at[i], v.size[i], v)
                                          for i in range(min(3, len(v.at)))):
                    begins = (base, media)
            if score > best_score:
                best, best_score = (base, media), score
                if score == 1:
                    break
        if best is None:
            return False
        if best_score < 1 and begins:
            best = begins                        # in pieces: start with the one that has the start
        base, media = best
        lo = self._media_label(c, head, base)
        c.media_start = media
        runs = [(lo, base + lo, max(0, ix.high - lo))]
        if best_score < 1:
            runs = self._stitch(c, runs, known)
        self._assemble(c, head, base, lo, runs)
        heap, size, busy = self.cluster_of(c.media_start)
        if not busy:                             # no file system left: assume the largest usual one
            heap, size = c.start if c.start >= 0 else media, 1 << 17
        measure(c.view(img), c, lambda: self.tick(0, 1), (heap, size))
        return c.score > 0

    def head_of(self, c):
        """The start of the file this index belongs to, if the two are still connected."""
        i = bisect.bisect_right(self.marks.heads, c.index_at)
        for h in reversed(self.marks.heads[max(0, i - 64):i]):
            for kind, at, _, size in walk(self.img, h, 64):
                if at == c.index_at:
                    return h
                if at > c.index_at:
                    break
        return None

    def candidates(self, c, head):
        """Guesses of where the file would start in the image, best first. With each, the
        position of its first media byte."""
        ix, seen = c.index, set()

        def guess(base):
            if base not in seen and base + ix.high > 0:
                seen.add(base)
                return [(base, base + ix.low)]
            return []
        front = None                             # media directly behind the index
        if head is not None:
            yield from guess(head)
            after = c.index_at + len(c.moov)
            for kind, at, h, size in walk(self.img, after, 16):
                if kind == b"mdat":
                    break
                if kind == b"ftyp":
                    break
                after = at + size
            if after - head <= ix.low:
                front = after - head
        if front is None or front > ix.low:
            # Index last: the media ends where the index begins.
            yield from guess(c.index_at - ix.high)
        near = lambda m: abs(m - c.index_at)
        for m in sorted(self.marks.media, key=near):
            label = 16 if self.img.read(m, 4) == b"\0\0\0\1" else 8
            for at in ([front] if front is not None else []) + [ix.low - label, ix.low - 8, ix.low - 16]:
                if at is not None and at >= 0:
                    yield from guess(m - at)
        for h in sorted(self.marks.heads, key=near):
            yield from guess(h)
        if front is not None:
            # The media's label was overwritten, but it still ends just before the index.
            heap, size, _ = self.cluster_of(head)
            n = -(-(ix.high - front) // size)
            for k in range(n, n + 36):
                yield from guess(head - k * size - front)

    def _media_label(self, c, head, base):
        """Position in the file where the media's label should be."""
        ix = c.index
        for back in (8, 16):
            at = ix.low - back
            if at >= 0 and self.img.read(base + at + 4, 4) == b"mdat":
                return at
        # Some cameras leave room between the label and the first frame.
        for m in self.marks.media:
            if base <= m < base + ix.low and ix.low - (m - base) <= 1 << 20:
                return m - base
        return max(0, ix.low - 8)

    def _assemble(self, c, head, base, lo, runs):
        """Turn the pieces of media into a whole file, byte for byte the original if possible."""
        img, ix = self.img, c.index
        whole = len(runs) == 1 and head == base
        if whole:                                # everything still in one run
            end = head
            for kind, at, _, size in walk(img, head, 64):
                if kind == b"ftyp" and at != head:
                    break
                if at + size > img.size:
                    break
                end = at + size
            if end >= base + ix.high:
                c.pieces, c.size, c.start = [(0, head, end - head)], end - head, head
                return
        if head is not None and c.index_at - head < lo:
            # Index first, media somewhere else: header and index from one, media from the other.
            c.start = head
            last = runs[-1]
            label = atom(img, base + lo) if len(runs) == 1 else None
            if label and label[0] == b"mdat" and lo + label[2] >= ix.high and base + lo + label[2] <= img.size:
                end = lo + label[2]
                for kind, at, _, size in walk(img, base + end, 16):
                    if kind in (b"ftyp", b"mdat", b"moov") or at + size > img.size:
                        break
                    end = at + size - base
                runs[-1] = (last[0], last[1], end - last[0])
            c.pieces = [(0, head, lo)] + runs
            c.size = runs[-1][0] + runs[-1][2]
            if img.read(runs[0][1] + 4, 4) != b"mdat":
                c.front = _label(lo, ix.low, c.size - lo)
            return
        # Index last, but the file is in pieces or its start is gone.
        c.start = base if base in self.marks.heads else -1
        c.pieces, c.size = runs, ix.high + len(c.moov)
        c.back = c.moov
        if c.start >= 0:
            c.pieces = join_file([(0, base, lo)] + runs)
            if img.read(base + lo + 4, 4) != b"mdat":
                c.front = _label(lo, ix.low, ix.high - lo)
        else:
            c.front = _front(lo, ix.low, ix.high)

    def _fragmented_file(self, c, head):
        """Phones and dashcams can write many small indexes in one run. Only an unbroken file
        can be put back; it is judged by playing it."""
        if head is None:
            return False
        end, media = head, 0
        for kind, at, _, size in walk(self.img, head):
            if (kind == b"ftyp" and at != head) or at + size > self.img.size:
                break
            end = at + size
            media += kind == b"mdat"
        if not media:
            return False
        c.pieces, c.size, c.start, c.media_start = [(0, head, end - head)], end - head, head, head
        c.score = 1.0
        c.frames_listed, c.whole, _ = streamed(self.img, head, end, c.moov[8:])
        return True

    def _no_video(self, c, head):
        if head is None or not c.index.high:
            return False
        if not any(self.img.read(head + c.index.low, 64)):
            return False
        c.media_start = head + c.index.low
        self._assemble(c, head, head, self._media_label(c, head, head),
                       [(c.index.low, head + c.index.low, c.index.high - c.index.low)])
        c.score = 1.0
        return True

    # --- clips stored in pieces

    def _stitch(self, c, runs, known, limit=400):
        """Where frames stop fitting for good, look for the cluster where they go on.

        Damage and a break look different: after damage, later frames fit again in the old
        place. After a break, they never do.
        """
        img, v = self.img, c.index.video
        lo, first, total = runs[0]
        end = lo + total
        out, base, i, n = [], first - lo, 0, len(v.at)
        begin = lo                               # where the current piece starts in the file
        heap, size, _ = self.cluster_of(first)
        while i < n and len(out) < limit:
            self.tick(0, 1)
            here = Shifted(img, base)
            while i < n and frame_fits(here, v.at[i], v.size[i], v):
                i += 1
            if i >= n:
                break
            later = [k for k in spread(n - i - 1, 24)]
            again = next((i + 1 + k for k in later
                          if frame_fits(here, v.at[i + 1 + k], v.size[i + 1 + k], v)
                          and (i + 2 + k >= n or frame_fits(here, v.at[i + 2 + k], v.size[i + 2 + k], v))), None)
            if again is not None:
                i = again                        # a damaged spot, not the end of the piece
                continue
            new = self._next_piece(v, i, base, heap, size, known)
            if new is None:
                # This piece is gone. Is a later one known, such as the one before the index?
                later = self._later_piece(v, i, base, known)
                if later is None:
                    break
                new, k = later
                e = self._edge(max(begin + 1, v.at[k] - size + 1), new, heap, size)
                if e > v.at[k]:
                    break
                out.append((begin, base + begin, e - begin))
                begin, base, i = e, new, k
                continue
            # The break is at a cluster edge between the last frame that fits and the first
            # that fits in the new place. Which edge exactly: rescue.py plays them to find out.
            first_edge = self._edge(v.at[i - 1] + 1 if i else lo + 1, base, heap, size)
            last_edge = v.at[new[1]]
            edges = []
            e = first_edge
            while e <= last_edge and len(edges) < 4096:
                edges.append(e)
                e += size
            chosen = self._best_edge(v, i, new[1], edges, base, new[0])
            if chosen is None:
                break
            out.append((begin, base + begin, chosen[0] - begin))
            c.joins.append((chosen, base, new[0]))
            begin, base, i = chosen[0], new[0], new[1]
        out.append((begin, base + begin, end - begin))
        return out

    @staticmethod
    def _edge(at, base, heap, size):
        """First position in the file, from "at" on, that is a cluster edge in the image."""
        return at + (heap - (base + at)) % size

    def _later_piece(self, v, i, base, known):
        best = None
        for new in known:
            src = Shifted(self.img, new)
            fits = lambda j: frame_fits(src, v.at[j], v.size[j], v)
            for j in range(i + 1, len(v.at)):
                if new != base and fits(j) and all(fits(m) for m in range(j + 1, min(j + 3, len(v.at)))):
                    if best is None or j < best[1]:
                        best = (new, j)
                    break
        return best

    def _next_piece(self, v, i, base, heap, size, known, most=4_000_000):
        """(new base, first frame there). Searches onwards first, then from the start."""
        n = len(v.at)
        picks = [k for k in range(i + 1, min(i + 4, n))] or [i]
        for new in known:
            src = Shifted(self.img, new)
            for k in picks:
                if new != base and all(frame_fits(src, v.at[j], v.size[j], v) for j in range(k, min(k + 4, n))):
                    return new, k
        clusters = (self.img.size - heap) // size
        now = (base + v.at[i] - heap) // size
        for k in picks[:2]:
            at, length = v.at[k], v.size[k]
            inside = (base + at - heap) % size
            order = (*range(now - 1, clusters), *range(0, max(0, now - 1))) if clusters <= most else \
                range(max(0, now - 1), min(clusters, now + most))
            for m, x in enumerate(order):
                if m % 65536 == 0:
                    self.tick(0, 1)
                new = heap + x * size + inside - at
                if new == base:
                    continue
                src = Shifted(self.img, new)
                if frame_fits(src, at, length, v) and all(
                        frame_fits(src, v.at[j], v.size[j], v) for j in range(k + 1, min(k + 4, n))):
                    return new, k
        return None

    def _best_edge(self, v, i, k, edges, old, new):
        """Edges at which every frame from i to k fits. Usually one, sometimes several."""
        def join(e):
            first = (0, old, e) if old >= 0 else (-old, 0, e + old)
            return Mapped(self.img, [first, (e, new + e, max(1, self.img.size - new - e))])
        good = []
        for e in edges:
            src = join(e)
            if all(frame_fits(src, v.at[j], v.size[j], v) for j in range(max(0, i - 1), k + 1)):
                good.append(e)
        if v.codec in LENGTHS or v.codec in LENGTHS_HEVC:
            strict = [e for e in good if all(unbroken(join(e), v.at[j], v.size[j], v.prefix, v.codec in LENGTHS_HEVC)
                                             for j in range(max(0, i - 1), k + 1))]
            good = strict or good
        return good or None


def join_file(pieces):
    out = []
    for f, at, n in pieces:
        if n <= 0:
            continue
        if out and out[-1][0] + out[-1][2] == f and out[-1][1] + out[-1][2] == at:
            out[-1] = (out[-1][0], out[-1][1], out[-1][2] + n)
        else:
            out.append((f, at, n))
    return out


def covered(pieces, at, size) -> bool:
    """Is this range of the file backed by the card without a gap?"""
    for f, _, n in sorted(pieces):
        if f <= at < f + n:
            take = min(size, f + n - at)
            at, size = at + take, size - take
            if not size:
                return True
    return False


def _label(at, first_frame, length):
    """A new "mdat" label for media whose own was overwritten."""
    room = first_frame - at
    if length < 1 << 32:
        return b"" if room < 8 else ("patch", at, struct.pack(">I4s", length, b"mdat"))
    if room >= 16:
        return ("patch", at, struct.pack(">I4sQ", 1, b"mdat", length))
    return ("patch", at, struct.pack(">I4s", 0, b"mdat"))        # 0: until the end


def _front(lo, low, high):
    """A new start for a file whose first bytes are gone, exactly as long as the old one."""
    need16 = high - low + 16 >= 1 << 32
    head = 16 if need16 else 8
    if low < head:
        return b""
    label = struct.pack(">I4sQ", 1, b"mdat", high - low + 16) if need16 else \
        struct.pack(">I4s", high - low + 8, b"mdat")
    room = low - head
    if room >= 24:
        start = struct.pack(">I4s4sI", 16, b"ftyp", b"qt  ", 512)
        start += struct.pack(">I4s", room - 16, b"free") + bytes(room - 24)
    elif room >= 8:
        start = struct.pack(">I4s", room, b"free") + bytes(room - 8)
    elif room == 0:
        start = b""
    else:
        return b""
    return ("patch", 0, start + label)


def streamed(src, start, end, moov) -> tuple[int, bool, int]:
    """For an MP4 written as a stream: (video frames it lists, is it known to be complete?, where
    its last piece ends).

    Such a file never says up front how long it will be. If it breaks off between two of its
    pieces, what's left is a flawless shorter file. Only a table at the very end, or pieces
    that are numbered with none missing up to that table, prove that all of it is there.
    """
    ids, frames, numbers, table_at_end, last = set(), 0, [], False, start
    for kind, s, e in boxes(moov, 0, len(moov)):
        if kind == b"trak" and (h := find(moov, [b"mdia", b"hdlr"], s, e)) and (k := find(moov, [b"tkhd"], s, e)) \
                and moov[h[0] + 8:h[0] + 12] == b"vide":
            ids.add(int.from_bytes(moov[k[0] + (20 if moov[k[0]] == 1 else 12):][:4], "big"))
    for kind, at, head, size in walk(src, start):
        if at >= end:
            break
        table_at_end, last = kind == b"mfra", at + size
        if kind != b"moof" or size > MAX_INDEX:
            continue
        b = src.read(at + head, size - head)
        if n := find(b, [b"mfhd"], 0, len(b)):
            numbers.append(int.from_bytes(b[n[0] + 4:n[0] + 8], "big"))
        for name, s, e in boxes(b, 0, len(b)):
            if name == b"traf" and (h := find(b, [b"tfhd"], s, e)) and int.from_bytes(b[h[0] + 4:h[0] + 8], "big") in ids:
                frames += sum(int.from_bytes(b[x + 4:x + 8], "big") for k, x, _ in boxes(b, s, e) if k == b"trun")
    in_order = all(y == x + 1 for x, y in zip(numbers, numbers[1:]))
    return min(frames, MAX_FRAMES), table_at_end and in_order, last


def from_list(img, entry, grid=(0, 1)) -> Clip | None:
    """A clip read through the card's own list of files."""
    src = volumes.View(img, entry.pieces)
    index, moov, at_moov, fragments = None, b"", 0, 0
    for kind, at, head, size in walk(src, 0, 4096):
        fragments += kind == b"moof"
        if kind == b"moov" and at + size <= src.size and size <= MAX_INDEX and index is None:
            moov, at_moov = src.read(at, size), at
            index = read_index(moov[head:])
    if not index:
        return None
    pieces, at = [], 0
    for pos, n in entry.pieces:
        pieces.append((at, pos, n))
        at += n
    c = Clip(-1, index, moov, pieces, size=min(entry.size, at), start=entry.pieces[0][0])
    # Where the index really is in the image, so the same clip isn't reported twice.
    c.index_at = next(pos + at_moov - f for f, pos, n in pieces if f <= at_moov < f + n)
    if index.parts:
        c.score = 1.0 if fragments else 0.0
        c.frames_listed, c.whole, last = streamed(src, 0, src.size, moov[8:])
        # The card's own list knows how long the file was.
        c.whole |= entry.sure and last == entry.size
        c.media_start = c.start
        return c
    v = Mapped(img, pieces)
    c.media_start = next((pos + index.low - f for f, pos, n in pieces if f <= index.low < f + n), -1)
    if index.video:
        measure(v, c, grid=grid)
    else:
        c.score = 1.0 if index.high <= src.size and any(src.read(index.low, 64)) else 0.0
    return c
