#!/usr/bin/env python3
"""Tests for the rescue. Run: python3 tests/test_rescue.py

tests/cards holds four tiny card images that real file system drivers wrote and deleted files
on. Everything else is built here: clips from ffmpeg, laid out on made-up cards the way
cameras and phones do it, and then damaged on purpose.
"""
import array
import errno
import hashlib
import json
import lzma
import os
import random
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "app"))
import card
import clips
import core
import rescue
import sample
import volumes
from core import Problem, Stop
from rescue import Rescue

TMP = tempfile.TemporaryDirectory(prefix="h265rescue-")
D = Path(TMP.name)
CL = 1 << 17                     # cluster size of the made-up cards
PCM, AAC = ("-c:a", "pcm_s16le"), ("-c:a", "aac")
CODECS = {
    "h264": ["libx264", "-preset", "ultrafast", "-g", "12", "-bf", "0"],
    "h264b": ["libx264", "-preset", "veryfast", "-g", "25", "-bf", "3"],
    "hevc": ["libx265", "-preset", "ultrafast", "-x265-params", "log-level=none:keyint=25", "-tag:v", "hvc1"],
    "mjpeg": ["mjpeg", "-q:v", "6"], "mpeg4": ["mpeg4", "-g", "12"],
    "prores": ["prores_ks", "-profile:v", "0"],
    "av1": ["libsvtav1", "-preset", "12", "-g", "25"],
    "vp9": ["libvpx-vp9", "-cpu-used", "8", "-deadline", "realtime", "-g", "25"]}
PIXELS = {"mjpeg": "yuvj420p", "prores": "yuv422p10le"}
HAVE = subprocess.run(["ffmpeg", "-v", "error", "-encoders"], capture_output=True, text=True).stdout


def ff(*a):
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *map(str, a)], capture_output=True)
    if r.returncode:
        raise AssertionError(r.stderr.decode()[-400:])
    return r.stdout


def make(codec, secs=6, seed=1, ext="mov", audio=PCM, extra=(), size="640x360", rate="4M"):
    """The bytes of one clip, its index last, as most cameras write it."""
    p = D / f"src_{abs(hash((codec, secs, seed, ext, audio, extra, size)))}.{ext}"
    if not p.exists():
        sound = ["-f", "lavfi", "-i", f"sine=f={200 + seed * 90}:d={secs}"] if audio else []
        ff("-f", "lavfi", "-i", f"testsrc2=s={size}:r=25:d={secs},noise=alls=25:allf=t:all_seed={seed},hue=h={seed * 50}",
           *sound, "-c:v", *CODECS[codec], "-pix_fmt", PIXELS.get(codec, "yuv420p"), "-b:v", rate, *audio, *extra, p)
    return p.read_bytes()


def atoms(b):
    at = 0
    while at + 8 <= len(b):
        n, k = struct.unpack(">I4s", b[at:at + 8])
        yield k, at, n
        at += n


def moved(moov, d):
    b, i = bytearray(moov), 0
    while (i := b.find(b"stco", i)) >= 0:
        for q in range(i + 12, i + 12 + 4 * struct.unpack(">I", b[i + 8:i + 12])[0], 4):
            struct.pack_into(">I", b, q, struct.unpack(">I", b[q:q + 4])[0] + d)
        i += 4
    return bytes(b)


def last(b):
    p = {k: (a, n) for k, a, n in atoms(b)}
    (a, n), (m, size) = p[b"moov"], p[b"mdat"]
    return b if a > m else b[:a] + b[a + n:m + size] + moved(b[a:a + n], -n)


def first(b):
    p = {k: (a, n) for k, a, n in atoms(b)}
    (a, n), (m, _) = p[b"moov"], p[b"mdat"]
    return b if a < m else b[:m] + moved(b[a:a + n], n) + b[m:a]


def canon(b):
    """Two areas, as a Canon 600D leaves them: index padded to a cluster, and the media."""
    b = first(b)
    m = next(a for k, a, _ in atoms(b) if k == b"mdat")
    room = -(-(m + 8) // CL) * CL
    head = moved(b[:m], room - m)
    return head + struct.pack(">I4s", room - m, b"free") + bytes(room - m - 8), b[m:]


def headless(b):
    """Everything but the index."""
    return b[:next(a for k, a, _ in atoms(b) if k == b"moov")]


class Card:
    def __init__(self, cluster=CL, seed=1):
        self.cl, self.r = cluster, random.Random(seed)
        self.b = bytearray(self.r.randbytes(3 * cluster))

    def add(self, x):
        at = len(self.b)
        self.b += x
        self.b += self.r.randbytes(-len(self.b) % self.cl)
        return at

    def junk(self, n=2):
        self.b += self.r.randbytes(n * self.cl)

    def wreck(self, at, n):
        self.b[at:at + n] = self.r.randbytes(n)

    def pieces(self, x, cuts):
        edges = [0, *(c * self.cl for c in cuts), len(x)]
        for a, b in zip(edges, edges[1:]):
            self.add(x[a:b])
            self.junk()


COUNT = iter(range(10_000))


def bring(b, **how):
    """Rescue from these bytes. Returns the rescue; r.rows are its results."""
    n = next(COUNT)
    img = D / f"card{n}.img"
    img.write_bytes(b.b if isinstance(b, Card) else b)
    before = hashlib.sha256(img.read_bytes()).digest()
    r = Rescue.start(D / f"r{n}", {"kind": "image", "path": img})
    r.run(**how)
    assert hashlib.sha256(img.read_bytes()).digest() == before, "the source was changed"
    r.rows = r.state["results"]
    img.unlink()
    return r


def data(r, row):
    return (r.folder / row["file"]).read_bytes()


def frames(p, *before):
    out = ff("-ignore_editlist", "1", *before, "-i", p, "-map", "0:v:0", "-fps_mode", "passthrough", "-f", "framemd5", "-")
    return [l.split(b",")[-1].strip() for l in out.splitlines() if not l.startswith(b"#")]


def sound(p):
    a = array.array("h")
    a.frombytes(ff("-i", p, "-map", "0:a:0", "-f", "s16le", "-"))
    return a


class Base(unittest.TestCase):
    def assertParts(self, r, row, original):
        """Every saved part has to be a stretch of the original, frame for frame."""
        o = D / f"original{Path(row['name']).suffix}"
        o.write_bytes(original)
        want, total = frames(o), 0
        self.assertTrue(row["parts"], row)
        for p in row["parts"]:
            got = frames(r.folder / p)
            total += len(got)
            self.assertTrue(any(want[i:i + len(got)] == got for i in range(len(want))), f"{p} has other frames")
        return total / len(want)


class Lists(Base):
    """Real file systems."""

    def test_deleted_files_come_back_identical_with_their_names(self):
        facts = json.loads((HERE / "cards/facts.json").read_text("utf-8"))
        gone = {n for n in facts if n != "KEEP.MOV"}
        for kind in ("exfat", "ntfs", "fat16", "fat32"):
            with self.subTest(kind):
                b = lzma.decompress((HERE / f"cards/{kind}.img.xz").read_bytes())
                r = bring(b)
                self.assertEqual({x["name"] for x in r.rows}, gone)
                for x in r.rows:
                    self.assertEqual(x["status"], "good", x)
                    self.assertEqual(hashlib.sha256(data(r, x)).hexdigest(), facts[x["name"]][1])
                if kind == "ntfs":
                    self.assertGreater(len(next(x for x in r.rows if x["name"] == "MVI_0003.MOV")["spans"]), 1)
                r = bring(b, expected=[{"name": n, "size": s, "sha256": h} for n, (s, h) in facts.items()],
                          everything=True)
                self.assertEqual({(x["name"], x["status"]) for x in r.rows}, {(n, "same") for n in facts})

    def test_damaged_lists_never_crash(self):
        rnd = random.Random(4)
        for kind in ("exfat", "ntfs", "fat16", "fat32"):
            clean = lzma.decompress((HERE / f"cards/{kind}.img.xz").read_bytes())
            used = [i for i in range(0, len(clean), 512) if clean[i:i + 512].count(0) < 512][:400]
            for _ in range(60):
                b = bytearray(clean)
                for _ in range(rnd.choice((1, 5, 40))):
                    at = rnd.choice(used) + rnd.randrange(512)
                    n = rnd.choice((1, 4, 64))
                    b[at:at + n] = rnd.choice((rnd.randbytes(n), b"\xff" * n, bytes(n)))
                p = D / "fuzz.img"
                p.write_bytes(b[:rnd.choice((len(b), len(b) // 2, 5000))])
                img = volumes.Image(p)
                try:
                    for v in volumes.volumes(img):
                        for e in v.files():
                            self.assertLessEqual(len(rescue.safe_name(e.path).encode()), 255)
                            self.assertNotIn("/", rescue.safe_name(e.path))
                finally:
                    img.close()


class Layouts(Base):
    """No file list at all, as after a quick format of a card that is full of leftovers."""

    def test_every_codec_and_layout(self):
        for codec in CODECS:
            enc = CODECS[codec][0]
            if enc not in HAVE:
                continue
            ext, audio = ("mp4", AAC) if codec in ("vp9", "av1", "mpeg4") else ("mov", PCM)
            b = make(codec, 4, 3, ext, audio)
            two = canon(b)
            for layout, areas in (("last", [last(b)]), ("first", [first(b)]), ("canon", two)):
                with self.subTest(codec=codec, layout=layout):
                    k = Card()
                    for x in areas:
                        k.add(x)
                        k.junk()
                    r = bring(k)
                    self.assertEqual([x["status"] for x in r.rows], ["good"], r.rows)
                    self.assertEqual(data(r, r.rows[0]), b"".join(areas))

    def test_streamed_mp4(self):
        b = make("h264", 4, 3, "mp4", AAC, ("-movflags", "frag_keyframe+empty_moov"))
        k = Card()
        k.add(b)
        k.junk()
        r = bring(k)
        self.assertEqual([x["status"] for x in r.rows], ["good"])
        self.assertTrue(data(r, r.rows[0]).startswith(b))

    def test_streamed_mp4_that_breaks_off(self):
        """What's left of it is a flawless shorter file. It must not pass for the whole one."""
        b = make("h264", 6, 3, "mp4", AAC, ("-movflags", "frag_keyframe+empty_moov"))
        ends = [a + n for k, a, n in atoms(b) if k == b"mdat"]
        for cut in (ends[0], ends[len(ends) // 2], ends[-1]):
            k = Card()
            k.add(b[:cut])
            k.junk()
            r = bring(k)
            self.assertEqual([x["status"] for x in r.rows], ["unchecked"], cut)
            self.assertIn("end may be missing", r.rows[0]["detail"])

    def test_clips_in_pieces(self):
        for codec in ("h264", "hevc", "mjpeg"):
            b = last(make(codec, 8, 4))
            n = len(b) // CL
            for cuts in ((n // 3,), (n // 4, n // 2, n - 2)):
                with self.subTest(codec=codec, cuts=cuts):
                    k = Card()
                    k.pieces(b, cuts)
                    r = bring(k)
                    self.assertEqual([x["status"] for x in r.rows], ["good"], r.rows)
                    self.assertEqual(frames(r.folder / r.rows[0]["file"]), frames(self._file(b)))

    @staticmethod
    def _file(b):
        p = D / "whole.mov"
        p.write_bytes(b)
        return p

    def test_same_number_twice(self):
        """A camera that counts from 1 again: both come back, neither overwrites the other."""
        k, a, b = Card(), last(make("h264", 3, 5)), last(make("h264", 4, 6))
        k.add(a), k.add(b)
        r = bring(k, expected=[{"name": "MVI_0001.MOV", "size": len(x), "sha256": None} for x in (a, b)])
        self.assertEqual({x["name"] for x in r.rows}, {"MVI_0001.MOV", "MVI_0001 (2).MOV"})
        self.assertEqual({data(r, x) for x in r.rows}, {a, b})

    def test_card_cut_short(self):
        k, a, b = Card(), last(make("h264", 3, 5)), last(make("h264", 6, 6))
        k.add(a)
        at = k.add(b)
        r = bring(k.b[:at + len(b) // 2])
        self.assertEqual(data(r, r.rows[0]), a)
        self.assertNotIn("good", [x["status"] for x in r.rows[1:]])
        self.assertTrue(r.rows[1:], "the second clip has to be mentioned")

    def test_blank_card(self):
        for fill in (b"\0", b"\xff"):
            with self.assertRaisesRegex(Problem, "blank"):
                bring(fill * (8 << 20))

    def test_nothing_on_it(self):
        self.assertEqual(bring(random.Random(1).randbytes(8 << 20)).rows, [])


class Damage(Base):
    def wrecked(self, codec, ext="mov", audio=PCM, spots=((0, .15), (.45, .06), (.88, .05)), cluster=CL, secs=20):
        b = last(make(codec, secs, 3, ext, audio))
        k = Card(cluster)
        a = k.add(b)
        for at, n in spots:
            k.wreck(a + int(len(b) * at) // cluster * cluster, max(cluster, int(len(b) * n) // cluster * cluster))
        return b, k

    def test_good_stretches_are_saved_and_nothing_broken(self):
        for codec, ext, audio in (("h264", "mov", PCM), ("h264b", "mp4", AAC), ("hevc", "mov", PCM), ("mjpeg", "mov", PCM)):
            with self.subTest(codec):
                b, k = self.wrecked(codec, ext, audio)
                r = bring(k)
                x = r.rows[0]
                self.assertEqual(x["status"], "partial", x)
                self.assertIn("20.0 s", x["detail"])
                self.assertGreater(self.assertParts(r, x, b), .5)
                self.assertIn("Damaged", x["file"])
                for p in x["parts"]:
                    self.assertRegex(p, r"_part\d+_\d+s-\d+s\.")
                if x["sound"] and ext == "mov":
                    o = D / "o.mov"
                    o.write_bytes(b)
                    was, now = sound(o), sound(r.folder / x["sound"]["file"])
                    self.assertFalse(any(now[i] and now[i] != was[i] for i in range(0, min(len(was), len(now)), 5)))

    def test_only_the_end_is_left(self):
        b, k = self.wrecked("h264", spots=((0, .6),))
        x = bring(k).rows[0]
        self.assertRegex(x["detail"], r"^Last \d+\.\d s of 20\.0 s")
        self.assertEqual(len(x["parts"]), 1)

    def test_a_single_wrong_cluster_is_never_called_good(self):
        rnd = random.Random(2)
        for codec in ("h264", "h264b", "hevc"):
            b = last(make(codec, 10, 8))
            for t in range(4):
                with self.subTest(codec=codec, t=t):
                    k = Card(16384)
                    a = k.add(b)
                    k.wreck(a + 16384 * rnd.randrange(1, len(b) // 16384 - 2), 16384)
                    x = bring(k).rows[0]
                    self.assertTrue(x["status"] != "good" or x["detail"], x)

    def test_index_without_video(self):
        b, k = self.wrecked("h264", spots=((0, .995),), secs=6)
        k = Card()
        a = k.add(b)
        k.wreck(a, next(at for n, at, _ in atoms(b) if n == b"moov"))
        x = bring(k).rows[0]
        self.assertEqual((x["status"], x["file"]), ("lost", ""))

    def test_unread_spots_are_reported(self):
        b = last(make("h264", 10, 8))
        k = Card()
        a = k.add(b)
        k.b[a + CL * 5:a + CL * 6] = bytes(CL)
        img = D / "holes.img"
        img.write_bytes(k.b)
        (D / "holes.map").write_text("# Mapfile. Created by GNU ddrescue version 1.27\n0x0 + 1\n"
                                     f"0x0 0x{a + CL * 5:x} +\n0x{a + CL * 5:x} 0x{CL:x} -\n"
                                     f"0x{a + CL * 6:x} 0x{len(k.b) - a - CL * 6:x} +\n")
        r = Rescue.start(D / "holes", {"kind": "image", "path": img})
        r.run()
        x = r.state["results"][0]
        self.assertEqual(x["status"], "partial")
        self.assertIn("couldn't be read from the card", x["detail"])
        self.assertParts(r, x, b)


class Sound(Base):
    def setUp(self):
        self.b = last(make("h264", 12, 5, extra=("-metadata", "creation_time=2026-12-05T10:11:12Z")))
        self.original = D / "MVI_0739.MOV"
        self.original.write_bytes(self.b)
        self.folder = Path(tempfile.mkdtemp(dir=D))
        self.card = Card()
        a = self.card.add(self.b)
        self.card.wreck(a, len(self.b) * 6 // 10 // CL * CL)
        self.known = [{"name": "MVI_0739.MOV", "size": len(self.b), "sha256": None}]

    def convert(self, name="MVI_0739.mp4", *extra):
        ff("-y", "-i", self.original, *extra, "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
           "-map_metadata", "0", self.folder / name)
        return self.folder / name

    def go(self):
        r = bring(self.card, expected=self.known, converted=[self.folder])
        return r, r.rows[0]

    def test_full_sound_from_a_scrambled_copy(self):
        p = self.convert()
        want, b, rnd = sound(p), bytearray(p.read_bytes()), random.Random(1)
        rows = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                                          "packet=pos,size", "-of", "json", p], capture_output=True).stdout)["packets"]
        for q in rows:
            at, n = int(q["pos"]), int(q["size"])
            b[at + 6:at + n] = rnd.randbytes(max(0, n - 6))
        p.write_bytes(b)
        r, x = self.go()
        self.assertEqual(x["status"], "partial")
        self.assertIn("full sound", x["detail"])
        self.assertEqual(x["sound"]["file"], "Videos/MVI_0739_audio.m4a")
        self.assertEqual(sound(r.folder / x["sound"]["file"]), want)
        self.assertEqual(p.read_bytes(), bytes(b), "the converted copy was changed")
        # Nothing may be cleared away before someone listened to it.
        with self.assertRaisesRegex(Problem, "Listen"):
            r.tidy()
        r.heard(x["sound"]["file"])
        self.assertEqual(r.unheard(), [])

    def test_found_by_its_date_when_renamed(self):
        self.convert("holiday.mp4")
        self.assertEqual(self.go()[1]["sound"]["origin"], "from holiday.mp4")

    def test_another_video_with_the_same_name_is_not_used(self):
        ff("-f", "lavfi", "-i", "testsrc=d=30:s=64x64", "-f", "lavfi", "-i", "sine=d=30", self.folder / "MVI_0739.mp4")
        self.assertEqual(self.go()[1]["sound"]["origin"], "from the damaged video")

    def test_short_or_silent_copy_loses_to_better_sound(self):
        for extra in (("-t", "3"), ("-af", "volume=0")):
            p = self.convert("MVI_0739.mp4", *extra)
            _, x = self.go()
            self.assertEqual(x["sound"]["origin"], "from the damaged video", extra)
            p.unlink()

    def test_lost_clip_still_gets_its_sound(self):
        self.convert()
        self.card = Card()
        self.card.add(last(make("h264", 3, 9)))
        self.known[0].update(gone=True, seconds=12)
        r, _ = self.go()
        x = next(x for x in r.rows if x["name"] == "MVI_0739.MOV")
        self.assertEqual(x["status"], "lost")
        self.assertIn("ull sound saved", x["detail"])


class Samples(Base):
    @classmethod
    def setUpClass(cls):
        cls.a = [last(make("h264", 6, s)) for s in (2, 3)]
        cls.b = [last(make("hevc", 6, s, "mp4", AAC, size="848x480")) for s in (5, 6, 7)]
        cls.files = {}
        for name, x in (("MVI_0001.MOV", make("h264", 4, 30)), ("GX010001.MP4", make("hevc", 4, 31, "mp4", AAC, size="848x480")),
                        ("VID-20261201-WA0003.mp4", make("h264", 4, 32, "mp4", AAC, size="426x240"))):
            cls.files[name] = D / name
            cls.files[name].write_bytes(last(x))

    def card(self):
        """Two formats on one card, and one clip of each lost its index."""
        k = Card()
        k.add(self.a[0]), k.add(self.b[0])
        k.add(headless(self.a[1])), k.junk()
        k.add(headless(self.b[2])), k.junk()
        k.add(self.b[1])
        return k

    def learn(self, *names):
        return sample.learn([self.files[n] for n in names])

    def test_no_sample_makes_it_worse(self):
        base = bring(self.card())
        want = {data(base, x) for x in base.rows if x["status"] == "good"}
        self.assertEqual(want, {self.a[0], *self.b[:2]})
        saved = sum(x["status"] in rescue.SAVED for x in base.rows)
        for names in (["MVI_0001.MOV"], ["GX010001.MP4"], ["VID-20261201-WA0003.mp4"], ["MVI_0001.MOV", "GX010001.MP4"]):
            with self.subTest(names):
                r = bring(self.card(), camera=self.learn(*names))
                self.assertLessEqual(want, {data(r, x) for x in r.rows if x["file"]})
                self.assertGreaterEqual(sum(x["status"] in rescue.SAVED for x in r.rows), saved)

    def test_the_likely_ones_come_first_and_the_others_still_come(self):
        r = bring(self.card(), camera=self.learn("GX010001.MP4"))
        likes = [x["like"] for x in r.rows if x["status"] == "good"]
        self.assertEqual(likes, [True, True, False])

    def test_lost_index_is_rebuilt_from_the_sample(self):
        k = Card()
        k.add(headless(self.a[1])), k.junk()
        k.add(headless(self.b[2])), k.junk()
        r = bring(k)
        self.assertEqual([x["status"] for x in r.rows], ["lost", "lost"])
        self.assertIn("sample clip", r.rows[0]["detail"])
        r = bring(k, camera=self.learn("MVI_0001.MOV"))
        self.assertEqual(sorted(x["status"] for x in r.rows), ["lost", "rebuilt"])
        x = next(x for x in r.rows if x["file"])
        o = D / "o.mov"
        o.write_bytes(self.a[1])
        self.assertEqual(frames(r.folder / x["file"]), frames(o))
        self.assertEqual(sound(r.folder / x["file"]), sound(o))
        r = bring(k, camera=self.learn("GX010001.MP4"))
        x = next(x for x in r.rows if x["file"])
        o.write_bytes(self.b[2])
        self.assertEqual(frames(r.folder / x["file"]), frames(o))
        self.assertIn("sound couldn't be rebuilt", x["detail"])

    def test_rebuilt_order_of_reordered_pictures(self):
        k, b = Card(), last(make("h264b", 6, 4))
        k.add(headless(b)), k.junk()
        p = D / "b.mov"
        p.write_bytes(last(make("h264b", 4, 9)))
        x = (r := bring(k, camera=sample.learn([p]))).rows[0]
        self.assertEqual(x["status"], "rebuilt", x)
        p.write_bytes(b)
        times = lambda f: subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                                          "packet=pts_time", "-of", "csv=p=0", f], capture_output=True, text=True).stdout.split()
        self.assertEqual([round(float(t.strip(",")), 2) for t in times(r.folder / x["file"])],
                         [round(float(t.strip(",")), 2) for t in times(p)])

    def test_a_sample_with_another_speed(self):
        """Same picture size, twice the speed. A clip on the card itself knows better."""
        def silent(secs, seed, fps):
            p = D / f"speed{fps}.mp4"
            ff("-y", "-f", "lavfi", "-i", f"testsrc2=s=640x360:r={fps}:d={secs},noise=alls=25:allf=t:all_seed={seed}",
               "-c:v", *CODECS["h264"], "-pix_fmt", "yuv420p", "-b:v", "4M", p)
            return last(p.read_bytes())
        p = D / "MVI_0009.MP4"
        p.write_bytes(silent(3, 3, 50))
        k = Card()
        k.add(headless(silent(6, 2, 25))), k.junk()
        x = bring(k, camera=sample.learn([p])).rows[0]
        self.assertIn("50 fps, is only taken over from the pattern", x["detail"])
        k.add(silent(4, 1, 25))
        for camera in (None, sample.learn([p])):
            r = bring(k, camera=camera)
            x = next(x for x in r.rows if x["status"] == "rebuilt")
            self.assertAlmostEqual(float(core.probe(r.folder / x["file"])["format"]["duration"]), 6, 1)

    def test_a_new_sample_gives_lost_clips_another_chance(self):
        k = Card()
        k.add(headless(self.a[1])), k.junk()
        img = D / "again.img"
        img.write_bytes(k.b)
        r = Rescue.start(D / "again", {"kind": "image", "path": img})
        r.run()
        self.assertEqual(r.state["results"][0]["status"], "lost")
        r = Rescue(D / "again")
        r.run(camera=self.learn("MVI_0001.MOV"))
        self.assertEqual([x["status"] for x in r.state["results"]], ["rebuilt"])

    def test_what_a_sample_tells(self):
        p = self.learn("MVI_0001.MOV")
        self.assertEqual((p["pattern"], p["ext"]), ("MVI_####", ".MOV"))
        self.assertIn("640×360, 25 fps, H.264", sample.words(p["kinds"][0]))
        self.assertIn("chat app", self.learn("VID-20261201-WA0003.mp4")["warnings"][0])
        self.assertEqual(sample.pattern(["GX010001"]), "GX01####")
        for private in ("CLIENTNAME0001", "Riya 0001", "wedding_0001"):
            self.assertEqual(sample.pattern([private]), "")
        both = self.learn("MVI_0001.MOV", "GX010001.MP4")
        self.assertEqual(len(both["kinds"]), 2)

    def test_sample_is_only_read(self):
        p = self.files["MVI_0001.MOV"]
        os.chmod(p, 0o444)
        before = (p.read_bytes(), p.stat().st_mtime_ns)
        self.learn("MVI_0001.MOV")
        self.assertEqual((p.read_bytes(), p.stat().st_mtime_ns), before)

    def test_unusable_samples_are_refused(self):
        broken = D / "broken.MOV"
        b = bytearray(self.files["MVI_0001.MOV"].read_bytes())
        b[200_000:400_000] = random.Random(1).randbytes(200_000)
        for x in (b, b"", b"hello", b[:300_000], random.Random(2).randbytes(100_000)):
            broken.write_bytes(x)
            with self.assertRaises(Problem):
                sample.learn([broken])

    def test_saved_cameras(self):
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(D / "config")):
            self.assertEqual(sample.saved(), [])
            p = sample.keep(self.learn("MVI_0001.MOV"), "Canon 600D/../x")
            self.assertEqual(p.parent, sample.home())
            self.assertEqual([c["name"] for c in sample.saved()], ["Canon 600D/../x"])
            text = p.read_text()
            for word in ("MVI_0001", str(D)):
                self.assertNotIn(word, text)
            (sample.home() / "bad.json").write_text('{"name": 3}')
            (sample.home() / "worse.json").write_text("{")
            self.assertEqual(len(sample.saved()), 1)


class Reader(Base):
    """Copying a card. The card is a file here, and its faults are made up."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=D))
        self.clips = [last(make("h264", 6, s)) for s in (2, 3)]
        k = Card()
        for x in self.clips:
            k.add(x)
        k.b += bytes(6 << 20) + k.r.randbytes(1 << 20)          # an empty stretch, then more
        self.dev = self.dir / "card"
        self.dev.write_bytes(k.b)
        self.size, self.bad, self.gone, self.flaky, self.reads = len(k.b), set(), False, False, 0
        self.drive = {"path": str(self.dev), "size": self.size, "name": "Card", "parts": []}
        self.fd = None
        self.when = None
        real, here = os.pread, self

        def pread(fd, n, at):
            if here.fd is None or fd != here.fd or not os.path.samestat(os.fstat(fd), os.stat(here.dev)):
                return real(fd, n, at)
            here.reads += 1
            if here.when:
                here.when()
            if here.gone:
                raise OSError(errno.ENODEV, "gone")
            if any(at <= x < at + n for x in here.bad):
                raise OSError(errno.EIO, "bad")
            out = real(fd, n, at)
            return bytes([out[0] ^ 1]) + out[1:] if here.flaky and here.reads % 3 == 0 and out else out

        def open_card(path, size):
            here.fd = os.open(path, os.O_RDONLY)
            return here.fd
        for p in (mock.patch.object(os, "pread", pread), mock.patch.object(card, "open_card", open_card),
                  mock.patch.object(card, "disks_under", lambda p: {"/dev/other"}),
                  mock.patch.object(rescue, "BLOCK", 1 << 20)):
            p.start()
            self.addCleanup(p.stop)

    def start(self):
        return Rescue.start(self.dir / "r", {"kind": "card", "path": str(self.dev), "size": self.size, "name": "Card"})

    def again(self):
        return Rescue(self.dir / "r")

    def assertDone(self, r):
        self.assertEqual((r.folder / rescue.IMAGE).read_bytes(), self.dev.read_bytes())
        self.assertEqual({data(r, x) for x in r.state["results"]}, set(self.clips))

    def test_plain_copy(self):
        r = self.start()
        r.run(self.drive)
        self.assertDone(r)

    def test_pulled_out_and_carried_on(self):
        r = self.start()

        def pull():
            self.gone = self.reads > 5
        self.when = pull
        with self.assertRaisesRegex(Problem, "disconnected"):
            r.run(self.drive)
        self.when, self.gone = None, False
        r = self.again()
        self.assertGreater(r.state["copy"]["done"], 0)
        with self.assertRaisesRegex(Problem, "Plug the card in"):
            r.run(None)
        r.run(self.drive)
        self.assertDone(r)

    def test_stopped_and_carried_on(self):
        r = self.start()
        self.when = lambda: r.stop() if self.reads == 6 else None
        with self.assertRaises(Stop):
            r.run(self.drive)
        self.when = None
        r = self.again()
        r.run(self.drive)
        self.assertDone(r)

    def test_another_card_is_refused(self):
        r = self.start()
        self.when = lambda: r.stop() if self.reads == 6 else None
        with self.assertRaises(Stop):
            r.run(self.drive)
        self.when = None
        copied = (r.folder / rescue.IMAGE).read_bytes()
        other = bytearray(self.dev.read_bytes())
        self.dev.write_bytes(bytes(b ^ 255 for b in other[:4 << 20]) + other[4 << 20:])
        with self.assertRaisesRegex(Problem, "isn't the same card"):
            self.again().run(self.drive)
        with self.assertRaisesRegex(Problem, "different size"):
            self.again().run({**self.drive, "size": self.size + 512})
        self.assertEqual((r.folder / rescue.IMAGE).read_bytes(), copied)

    def test_bad_spot(self):
        at = 3 * CL + 9 * CL + 5000
        self.bad = {at}
        r = self.start()
        r.run(self.drive)
        self.assertEqual(r.state["copy"]["bad"], [[at // 4096 * 4096, 4096]])
        rows = r.state["results"]
        self.assertEqual(sorted(x["status"] for x in rows), ["good", "partial"])
        self.assertIn("couldn't be read", next(x for x in rows if x["status"] == "partial")["detail"])

    def test_failing_card_stops_early(self):
        self.bad = set(range(5 << 20, self.size, 1 << 16))
        with mock.patch.object(rescue, "MANY_ERRORS", 4), self.assertRaisesRegex(Problem, "failing"):
            self.start().run(self.drive)

    def test_reader_that_makes_things_up(self):
        r = self.start()
        self.flaky = True
        with self.assertRaisesRegex(Problem, "different data"):
            r.run(self.drive)
        self.flaky = False
        r = self.again()
        r.run(self.drive)
        self.assertDone(r)

    def test_full_drive(self):
        r = self.start()
        with mock.patch.object(rescue, "_pwrite", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaisesRegex(Problem, "full"):
                r.run(self.drive)
        r = self.again()
        r.run(self.drive)
        self.assertDone(r)

    def test_places_that_would_destroy_something(self):
        src = {"kind": "card", "path": "/dev/other", "size": 1000, "name": "x"}
        with self.assertRaisesRegex(Problem, "on the drive you want to rescue"):
            Rescue.start(self.dir / "r2", src)
        self.assertFalse((self.dir / "r2").exists())
        with mock.patch.object(card, "disks_under", lambda p: set()), self.assertRaisesRegex(Problem, "can't tell"):
            Rescue.start(self.dir / "r2", {**src, "path": "/dev/x"})
        with self.assertRaisesRegex(Problem, "free there"):
            Rescue.start(self.dir / "r2", {**src, "path": "/dev/x", "size": 1 << 60})

    def test_two_at_once(self):
        a, b = self.start(), self.again()
        a.lock()
        with self.assertRaisesRegex(Problem, "already working"):
            b.run(self.drive)
        a.unlock()

    def test_pause(self):
        r = self.start()
        r.pause("user")
        t = threading.Thread(target=r.run, args=(self.drive,))
        t.start()
        t.join(.5)
        self.assertTrue(t.is_alive())
        r.resume("user")
        t.join(120)
        self.assertDone(r)


class Prepared(Base):
    """A rescue folder that someone else prepared."""

    def setUp(self):
        k = Card()
        k.add(last(make("h264", 3, 5)))
        self.r = bring(k)
        self.dir = Path(tempfile.mkdtemp(dir=D))
        self.victim = self.dir / "victim"
        self.victim.write_text("mine")

    def test_links_are_never_written_through(self):
        r, w = self.r, self.r.folder / "Work"
        for p in (r.folder / "rescue.json.new", r.folder / "Report.txt.new", r.folder / "rescue.log", r.folder / ".lock",
                  w / "card.img", w / "piece.mov", w / "glance.raw", w / "trial.mov"):
            with self.subTest(p.name):
                p.unlink(missing_ok=True)
                p.symlink_to(self.victim)
                with self.assertRaises(Problem):
                    r.lock()
                    r.unlock()
                    r.say("x")
                    r.save()
                    r.report()
                r.unlock()
                self.assertEqual(self.victim.read_text(), "mine")
                p.unlink()
        for name in ("Work", "Videos"):
            old = r.folder / name
            old.rename(r.folder / "aside")
            old.symlink_to(self.dir)
            with self.assertRaisesRegex(Problem, "link"):
                r.lock()
            old.unlink()
            (r.folder / "aside").rename(old)

    def test_paths_in_its_notes_stay_inside(self):
        path = self.r.folder / "rescue.json"
        good = json.loads(path.read_text())
        for bad in ("Videos/../../victim.mov", str(self.dir / "x.mov"), "Work/card.img", "Videos/run.desktop", "Videos/x.sh"):
            for field in ("file", "parts", "sound", "second"):
                s = json.loads(json.dumps(good))
                if field == "second":
                    s["second"][bad] = {"copy": "x", "sha256": "0"}
                else:
                    s["results"][0][field] = {"file": bad, "parts": [bad], "sound": {"file": bad, "heard": True}}[field]
                path.write_text(json.dumps(s))
                with self.assertRaisesRegex(Problem, "Can't read", msg=(field, bad)):
                    Rescue(self.r.folder)
        path.write_text(json.dumps(good))
        self.assertTrue(Rescue(self.r.folder).media(good["results"][0]["file"]))
        (self.r.folder / "Videos/away.mov").symlink_to(self.victim)
        self.assertIsNone(self.r.media("Videos/away.mov"))

    def test_odd_camera_in_its_notes(self):
        p = self.dir / "MVI_0001.MOV"
        p.write_bytes(last(make("h264", 4, 30)))
        path = self.r.folder / "rescue.json"
        for key in ("scale", "fps", "width"):
            s = json.loads(path.read_text())
            s["camera"] = sample.learn([p])
            s["camera"]["kinds"][0][key] = 0
            (self.dir / "f").mkdir(exist_ok=True)
            (self.dir / "f/rescue.json").write_text(json.dumps(s))
            with self.assertRaises(Problem):
                Rescue(self.dir / "f")


class SecondCopy(Base):
    def setUp(self):
        self.there = Path(tempfile.mkdtemp(dir=D))
        k = Card()
        k.add(last(make("h264", 3, 5)))
        self.r = bring(k)
        self.disks = lambda p: {"/dev/b"} if str(p).startswith(str(self.there)) else {"/dev/a"}
        p = mock.patch.object(card, "disks_under", lambda p: self.disks(p))
        p.start()
        self.addCleanup(p.stop)
        self.work = self.r.folder / "Work"
        self.left = self.work / "card.img"
        self.left.write_bytes(b"x" * 1000)
        self.r.note(self.left)

    def test_copy_then_tidy(self):
        r = self.r
        with self.assertRaisesRegex(Problem, "second copy"):
            r.tidy()
        got = r.second_copy(self.there)
        self.assertEqual(got["files"], 1)
        r.tidy()
        self.assertFalse(self.left.exists())
        self.assertTrue(all(p.is_file() for p in r.files()))
        self.assertTrue(any(self.there.rglob("*.mov")))

    def test_same_drive_is_no_second_copy(self):
        for disks in ({"/dev/a"}, set()):
            self.disks = lambda p: disks
            with self.assertRaises(Problem):
                self.r.second_copy(self.there)

    def test_anything_odd_stops_the_tidying(self):
        self.r.second_copy(self.there)
        copy = next(self.there.rglob("*.mov"))
        good, one = copy.read_bytes(), self.r.files()[0]

        def refused(why):
            with self.assertRaisesRegex(Problem, "Nothing was removed", msg=why):
                self.r.tidy()
            self.assertTrue(self.left.exists(), why)
        copy.write_bytes(good[:-1] + b"?")
        refused("the second copy changed")
        copy.unlink()
        refused("the second copy is gone")
        copy.symlink_to(one)
        refused("the second copy is a link")
        copy.unlink()
        copy.write_bytes(good)
        self.left.write_bytes(b"y" * 1000)
        refused("a file in Work changed")
        self.r.note(self.left)
        self.r.state["made"]["Videos/" + one.name] = [one.stat().st_size, one.stat().st_mtime_ns]
        refused("the notes list a video")
        self.r.state["made"].pop("Videos/" + one.name)
        self.disks = lambda p: {"/dev/a"}
        refused("both on one drive")
        self.disks = lambda p: set()
        refused("can't tell the drives")

    def test_links_on_the_second_drive(self):
        target, video = self.there / self.r.folder.name, self.r.files()[0]
        target.mkdir()
        victim = Path(tempfile.mkdtemp(dir=D)) / "victim"
        victim.write_text("mine")
        (target / f"{video.name}.copying").symlink_to(victim)
        with self.assertRaisesRegex(Problem, "isn't a normal file"):
            self.r.second_copy(self.there)
        self.assertEqual(victim.read_text(), "mine")

    def test_work_folder_swapped_while_clearing(self):
        self.r.second_copy(self.there)
        away = Path(tempfile.mkdtemp(dir=D))
        (away / "card.img").write_bytes(b"x" * 1000)
        real = os.unlink

        def swap(p, **k):
            if not (self.r.folder / "aside").exists():
                self.work.rename(self.r.folder / "aside")
                self.work.symlink_to(away)
            real(p, **k)
        with mock.patch.object(os, "unlink", swap):
            self.r.tidy()
        self.assertTrue((away / "card.img").exists(), "a file outside was deleted")

    def test_files_of_others_stay(self):
        (self.work / "mine.txt").write_text("x")
        self.r.second_copy(self.there)
        self.r.tidy()
        self.assertTrue((self.work / "mine.txt").exists())


class Small(unittest.TestCase):
    def test_names_from_a_damaged_card(self):
        for bad in ("../../etc/passwd", "a/b\x00c.MOV", "..", ".hidden.mov", "x" * 400 + ".mov", "\ud800.mov", "", "C:\\x.mov", "clip." + "é" * 200, "a\x9b\u202eb.mov"):
            n = rescue.safe_name(bad)
            self.assertTrue(n and "/" not in n and "\0" not in n and not n.startswith(".") and len(n.encode()) < 250, (bad, n))

    def test_words(self):
        self.assertEqual(rescue._which([("p", 210, 293)], 293), "last 1:23 of 4:53")
        self.assertEqual(rescue._which([("p", 0, 60)], 293), "first 1:00 of 4:53")
        self.assertEqual(f"{rescue._mark(210)}-{rescue._mark(293)}", "3m30s-4m53s")

    def test_old_log(self):
        p = D / "old.log"
        p.write_text("[2026-12-30 10:00:00] OK: MVI_0739.MOV → MVI_0739.mp4 | 650 MB → 200 MB (30%)\nnoise\n")
        self.assertEqual([(x["name"], x["size"]) for x in rescue.read_old_log(p)], [("MVI_0739.MOV", 650 << 20)])

    def test_which_drive(self):
        def answer(fs, disks=None):
            def run(cmd, **k):
                out = json.dumps({"filesystems": [fs]}) if cmd[0] == "findmnt" else (disks or {}).get(cmd[-1], "")
                return subprocess.CompletedProcess(cmd, 0, out, "")
            with mock.patch.object(card.subprocess, "run", run):
                return card.disks_under("/x")
        plain = {"/dev/sda1": "/dev/sda1 part\n/dev/sda disk\n", "/dev/dm-0": "/dev/dm-0 crypt\n/dev/sda1 part\n/dev/sda disk\n"}
        self.assertEqual(answer({"source": "/dev/sda1", "fstype": "ext4", "uuid": "u"}, plain), {"/dev/sda"})
        self.assertEqual(answer({"source": "/dev/dm-0", "fstype": "xfs", "uuid": "u"}, plain), {"/dev/sda"})
        self.assertEqual(answer({"source": "/dev/sda1", "fstype": "btrfs", "uuid": "not there"}, plain), set())
        for source, kind in (("overlay", "overlay"), ("mergerfs", "fuse.mergerfs"), ("tmpfs", "tmpfs"), (None, "x")):
            self.assertEqual(answer({"source": source, "fstype": kind}), set())
        shares = {str(answer({"source": s, "fstype": k})) for s, k in (
            ("nas:/a", "nfs4"), ("NAS:/b", "nfs"), ("//nas/c", "cifs"), ("me@nas:/d", "fuse.sshfs"))}
        self.assertEqual(shares, {"{'network:nas'}"})

    def test_hub(self):
        with mock.patch.object(os.path, "realpath", lambda p: "/sys/devices/pci/usb1/1-3/1-3.3/1-3.3:1.0/host/block/sdb"):
            self.assertTrue(card.behind_hub("sdb"))
        with mock.patch.object(os.path, "realpath", lambda p: "/sys/devices/pci/usb1/1-3/1-3:1.0/host/block/sdb"):
            self.assertFalse(card.behind_hub("sdb"))

    def test_big_positions(self):
        """Clips behind the 4 GB mark, with a 64-bit table."""
        b = last(make("h264", 3, 5))
        p = D / "far.img"
        with open(p, "wb") as f:
            f.write(b"\1" * 512)
            f.seek(5 << 30)
            f.write(b)
            f.write(random.Random(1).randbytes(1 << 20))
        r = Rescue.start(D / "far", {"kind": "image", "path": p})
        with mock.patch.object(Rescue, "_look_blank"):
            r.run()
        self.assertEqual(data(r, r.state["results"][0]), b)
        p.unlink()

    def test_damaged_indexes_never_crash(self):
        rnd = random.Random(5)
        b = last(make("h264", 3, 5))
        at = next(a for k, a, _ in atoms(b) if k == b"moov")
        moov = b[at + 8:]
        for _ in range(3000):
            m = bytearray(moov)
            for _ in range(rnd.choice((1, 3, 20))):
                q = rnd.randrange(len(m) - 4)
                m[q:q + 4] = rnd.choice((rnd.randbytes(4), b"\xff\xff\xff\xff", bytes(4), b"\x7f\xff\xff\xff"))
            clips.read_index(bytes(m))
        for n in range(0, len(moov), 97):
            clips.read_index(moov[:n])


def tearDownModule():
    TMP.cleanup()


if __name__ == "__main__":
    unittest.main(verbosity=2)
