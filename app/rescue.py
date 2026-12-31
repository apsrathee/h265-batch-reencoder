"""Rescue deleted videos from a card, USB drive or disk.

    copy the card  ->  search the copy  ->  put clips together  ->  play every one  ->  second copy

Rules it keeps:
  * The card is only ever read (see card.py). Everything after the copy works on the copy.
  * Nothing is overwritten.
  * A clip is only called good after every frame was played, and only called identical if its
    checksum was known from before.
  * What is damaged, partial or lost is said as plainly as what was saved.
"""
from __future__ import annotations

import datetime
import errno
import fcntl
import hashlib
import json
import os
import random
import re
import shutil
import struct
import time
from bisect import bisect_left, bisect_right
from pathlib import Path

import card
import clips
import rebuild
import sample
import tidy
import volumes
from core import (Job, Problem, Project, clean, drop_cache, fsync_path, human, is_error,
                  keep_awake, open_own, printable, probe, rename_new, video_stream)

STATE = "rescue.json"
VIDEOS, DAMAGED, WORK = "Videos", "Damaged", tidy.WORK
IMAGE = f"{WORK}/card.img"
BLOCK = 4 << 20
SMALL = 4096
MANY_ERRORS = 200                # blocks of the card that may fail before giving up
MP4_LIKE = {".mp4", ".mov", ".m4v", ".3gp", ".3g2", ".qt", ".lrv", ".insv", ".dat", ".360"}
OTHER_VIDEO = {".avi", ".mkv", ".mts", ".m2ts", ".mpg", ".mpeg", ".mod", ".tod", ".wmv", ".mxf",
               ".ts", ".vob", ".webm", ".dv", ".ogv", ".flv"}
PHOTOS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".tif", ".tiff", ".cr2", ".cr3", ".crw", ".nef",
          ".arw", ".dng", ".raf", ".rw2", ".orf", ".pef", ".srw", ".gpr", ".webp"}
JUMP = 14                        # brightness or colour steps (0-255) in one area
GLANCE = (16, 9)                  # every picture is also looked at this small, for glitches
FRONT = 36                       # bytes before the media in a rebuilt file
SHORTEST = 1.0                   # seconds. Shorter scraps of video are not worth a file
CAN_PLAY = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}
SOUND = {".wav", ".mp3", ".m4a", ".flac", ".aac"}
MEDIA = MP4_LIKE | OTHER_VIDEO | PHOTOS | SOUND | {".mka", ".opus"}
WORDS = {"same": "Identical", "good": "Good", "rebuilt": "Rebuilt", "partial": "Partial", "damaged": "Damaged",
         "unchecked": "Unchecked", "lost": "Lost"}
SAVED = ("same", "good", "rebuilt", "partial", "damaged", "unchecked")


def is_rescue(folder) -> bool:
    return (Path(folder) / STATE).is_file()


def new_folder(parent) -> Path:
    """A fresh folder for one rescue."""
    base = Path(parent) / time.strftime("Rescue %Y-%m-%d %H.%M")
    path, n = base, 2
    while os.path.lexists(path):
        path = base.with_name(f"{base.name} ({n})")
        n += 1
    return path


def safe_name(name: str) -> str:
    """A name from a damaged card can hold anything. Keep it a plain file name."""
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = printable(name.encode("utf-8", "replace").decode().replace("/", "_")).replace("?", "_").strip()
    stem, dot, ext = name.rpartition(".")
    if not dot or len(ext.encode()) > 16:        # that isn't an ending any more
        stem, ext = name, ""
    stem = (stem.encode()[:220]).decode("utf-8", "ignore")
    stem = stem.lstrip(".") or "clip"
    return f"{stem}.{ext}" if ext else stem


class Rescue(Job):
    """One rescue, in one folder. Can be stopped, closed and carried on at any point."""

    def __init__(self, folder, emit=None):
        super().__init__(emit)
        self.folder = Path(folder).expanduser().resolve()
        self.lock_file = None
        self.copies = None
        self.jumps: list = []
        self.look: list = []
        self.patterns: list = []
        self.pattern_id = ""
        path = self.folder / STATE
        if path.exists():
            try:
                self.state = json.loads(path.read_text("utf-8"))
                self.state["source"]["size"] + self.state["copy"]["done"]
                self.state["results"][:], self.state["made"].items(), self.state["second"].items()
                self._check_state(self.state)
            except (ValueError, KeyError, TypeError, AttributeError, OSError) as e:
                raise Problem(f"Can't read '{path}' ({type(e).__name__}). Nothing was changed.")
        else:
            self.state = None

    # ------------------------------------------------------------ starting

    @classmethod
    def start(cls, folder, source: dict, emit=None) -> "Rescue":
        """source: {"kind": "card", "path", "size", "name"} or {"kind": "image", "path"}."""
        r = cls(folder, emit)
        if r.state is not None:
            raise Problem("There is already a rescue in this folder.")
        source = dict(source)
        if source["kind"] == "image":
            p = Path(source["path"]).resolve()
            if not p.is_file() or not p.stat().st_size:
                raise Problem("That isn't a card image.")
            holes = next((h for m in (p.with_suffix(".map"), p.with_suffix(".mapfile"),
                                      p.with_suffix(".log"), Path(f"{p}.map"))
                          if (h := card.ddrescue_holes(m)) is not None), [])
            size = p.stat().st_size
            source = {"kind": "image", "path": str(p), "size": size, "name": p.name}
            copy = {"done": size, "bad": [[a, n] for a, n in holes], "complete": True}
        else:
            r.check_place(source, Path(folder).parent)
            copy = {"done": 0, "bad": [], "complete": False}
        r.folder.mkdir()
        (r.folder / WORK).mkdir()
        r.state = {"version": 1, "source": source, "copy": copy, "marks": None, "results": [],
                   "made": {}, "second": {}, "finished": False, "photos": False, "all": False}
        r.save()
        return r

    @staticmethod
    def check_place(source, place) -> None:
        """Would the rescue fit here, and is it safe here?"""
        disks = card.disks_under(place)
        if not disks:
            raise Problem("h265er can't tell which drive that folder is on, so it might be the one "
                          "you want to rescue. Choose a folder on an ordinary drive.")
        if source["path"] in disks:
            raise Problem("That folder is on the drive you want to rescue. Writing there could "
                          "destroy what's left. Choose a folder on another drive.")
        kind = _fstype(place)
        if kind in ("vfat", "msdos") and source["size"] >= 4 << 30:
            raise Problem("That drive is FAT32, which can't hold files over 4 GB. Choose another.")
        free = shutil.disk_usage(place).free
        if source["size"] and free < source["size"] + (2 << 30):
            raise Problem(f"There's {human(free)} free there. The copy of the card alone needs "
                          f"{human(source['size'] + (2 << 30))}, and the videos come on top.")

    def _check_state(self, s) -> None:
        """rescue.json is only a file, and it may come with a folder from someone else. No path
        in it may lead out of Videos, and nothing in it may be opened that isn't media."""
        def fine(f):
            p = Path(f)
            if p.is_absolute() or ".." in p.parts or p.parts[:1] != (VIDEOS,) or p.suffix.lower() not in MEDIA:
                raise ValueError("it names a file outside the Videos folder")
        for r in s["results"]:
            if r["status"] not in WORDS or not all(isinstance(r[k], str) for k in ("key", "name", "detail")):
                raise ValueError("an odd result")
            for f in [x for x in (r["file"], *r["parts"], (r.get("sound") or {}).get("file")) if x]:
                fine(f)
        for f, x in s["second"].items():
            fine(f)
            x["copy"] + x["sha256"]
        if s.get("camera"):
            sample.check(s["camera"])

    def media(self, file: str) -> Path | None:
        """The path of a saved file, if it really lies in this rescue."""
        p = self.folder / file
        real = p.resolve()
        return p if self.folder / VIDEOS in real.parents and real.is_file() and real.suffix.lower() in MEDIA else None

    def save(self) -> None:
        tmp = self.folder / (STATE + ".new")
        with open_own(tmp, "w") as f:
            json.dump(self.state, f, indent=1, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.folder / STATE)
        fsync_path(self.folder)

    def say(self, text: str) -> None:
        text = printable(text)
        with open_own(self.folder / "rescue.log", "a") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")
        self.emit("log", text=text)

    def lock(self) -> None:
        if not self.folder.is_dir():
            raise Problem("The rescue folder is gone. Was the drive unplugged?")
        # A rescue folder never holds links. One that does was tampered with, and writing through
        # a link would destroy whatever it points to.
        work = self.folder / WORK
        for p in [work, self.folder / VIDEOS, self.folder / VIDEOS / DAMAGED,
                  *(work.iterdir() if work.is_dir() and not work.is_symlink() else ())]:
            if p.is_symlink():
                raise Problem(f"'{p}' is a link to another place. A rescue never makes those, so "
                              f"nothing was changed. Remove it first.")
        self.lock_file = open_own(self.folder / ".lock", "w")
        try:
            fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.unlock()
            raise Problem("h265er is already working on this rescue.")

    def unlock(self) -> None:
        if self.lock_file:
            self.lock_file.close()
            self.lock_file = None

    # ------------------------------------------------------------ copying the card

    def image_path(self) -> Path:
        s = self.state["source"]
        return Path(s["path"]) if s["kind"] == "image" else self.folder / IMAGE

    def copy_card(self, drive: dict | None) -> None:
        """Copy the card block by block. Carries on where it stopped, if it's the same card."""
        c, src = self.state["copy"], self.state["source"]
        if c["complete"]:
            return
        if drive is None:
            raise Problem("Plug the card in again and choose it, to carry on with the copy.")
        if drive["size"] != src["size"]:
            raise Problem("This isn't the card the rescue was started with. It has a different size.")
        self.check_place({**src, "path": drive["path"], "size": 0}, self.folder)
        card.unmount(drive)
        fd = card.open_card(drive["path"], src["size"])
        try:
            self._copy(fd, src["size"], c, drive["path"])
        finally:
            os.close(fd)

    def _copy(self, fd, size, c, path):
        img = self.folder / IMAGE
        fresh = not img.exists()
        if fresh and c["done"]:
            raise Problem("The copy of the card is missing from the rescue folder.")
        out = os.open(img, os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW | (os.O_CREAT | os.O_EXCL if fresh else 0), 0o644)
        try:
            if fresh:
                self._try_write(lambda: os.ftruncate(out, size))
                c["done"] = 0
                self.note(img)
                self.save()
            if c["done"]:
                self._same_card(fd, out, c)
            self._first_pass(fd, out, size, c, path)
            self._second_pass(fd, out, size, c, path)
            self._steady(fd, out, c)
            os.fsync(out)
            c["complete"] = True
        finally:
            os.close(out)
            if img.exists():
                self.note(img)
            self.save()
        lost = sum(n for _, n in c["bad"])
        self.say(f"Card copied: {human(size)}" + (f", {human(lost)} couldn't be read" if lost else
                                                  ", every block read"))

    def _try_write(self, write):
        try:
            return write()
        except OSError as e:
            if e.errno in (errno.ENOSPC, errno.EDQUOT):
                raise Problem("The drive with the rescue folder is full. Make some room, then "
                              "start again. It carries on where it stopped.")
            if e.errno == errno.EFBIG:
                raise Problem("The drive with the rescue folder can't hold a file this big.")
            raise Problem(f"The rescue folder can't be written to ({e.strerror}).")

    def _first_pass(self, fd, out, size, c, path):
        at, start, begun = c["done"], c["done"], time.monotonic()
        saved, resumed = time.monotonic(), at
        rewrite = c.get("rewrite", False)        # what's in the file from last time is wrong
        while at < size:
            try:
                self.checkpoint()
                n = min(BLOCK, size - at)
                data = self._read(fd, at, n, path)
            except BaseException:                # stopped, or the card is gone: note how far it got
                self._keep(out, at, c)
                raise
            if data is None:
                c["bad"].append([at, n])
                if len(c["bad"]) >= MANY_ERRORS:
                    self._keep(out, at + n, c)
                    raise Problem("This card is failing: too much of it can't be read. Unplug it. "
                                  "If the videos matter, a data recovery shop has the best chance. "
                                  "What was read so far is kept.")
            # Blocks of zeros are skipped: the file already reads as zeros there. After a
            # restart, the first stretch may hold leftovers, so it is always written.
            elif rewrite or (resumed and at < resumed + (1 << 30)) or data.count(0) != len(data):
                self._try_write(lambda: _pwrite(out, data, at))
            at += n
            now = time.monotonic()
            if now - saved > 5:
                self._keep(out, at, c)
                saved = now
            spent = now - begun
            self.emit("progress", stage="Copying", rel="", done=at, total=size, overall=at / size,
                      left=spent / (at - start) * (size - at) if spent > 3 else None)
        self._keep(out, size, c)

    def _keep(self, out, at, c):
        """The data first, then the note that says it's there."""
        self._try_write(lambda: os.fdatasync(out))
        os.posix_fadvise(out, 0, 0, os.POSIX_FADV_DONTNEED)
        c["done"] = at
        self.save()

    def _read(self, fd, at, n, path):
        """The bytes, or None if the card can't read them. Raises if the card is gone."""
        try:
            data = b""
            while len(data) < n:
                more = os.pread(fd, n - len(data), at + len(data))
                if not more:
                    break
                data += more
            if len(data) == n:
                return data
        except OSError as e:
            if e.errno not in (errno.EIO, errno.EREMOTEIO, errno.ENODATA, errno.EILSEQ, errno.ETIMEDOUT):
                raise Problem(self._gone())
        # A bad spot, or a card that was pulled out? The very first block tells.
        try:
            os.posix_fadvise(fd, 0, SMALL, os.POSIX_FADV_DONTNEED)
            if os.path.exists(path) and len(os.pread(fd, SMALL, 0)) == SMALL:
                return None
        except OSError:
            pass
        raise Problem(self._gone())

    @staticmethod
    def _gone():
        return ("The card was disconnected. Plug it straight into the computer, not into a hub, "
                "choose it again and press Start. It carries on where it stopped.")

    def _second_pass(self, fd, out, size, c, path):
        """Go back to the blocks that failed and save what can be read in small steps."""
        if not c["bad"] or c.get("retried"):
            return
        left, todo = [], list(c["bad"])
        for k, (at, n) in enumerate(todo):
            for pos in range(at, at + n, SMALL):
                self.checkpoint()
                m = min(SMALL, at + n - pos)
                data = self._read(fd, pos, m, path)
                if data is not None:
                    self._try_write(lambda: _pwrite(out, data, pos))
                elif left and left[-1][0] + left[-1][1] == pos:
                    left[-1][1] += m
                else:
                    left.append([pos, m])
            self.emit("progress", stage="Retrying bad spots", rel="", done=k + 1, total=len(todo))
        c["bad"], c["retried"] = left, True
        self._keep(out, size, c)

    def _places(self, c, k):
        """Random blocks that were copied well."""
        bad = [(a, a + n) for a, n in c["bad"]]
        r, out = random.Random(), [0]
        for _ in range(k * 3):
            at = r.randrange(0, max(1, c["done"] - SMALL), SMALL)
            if len(out) < k and not any(a < at + SMALL and at < b for a, b in bad):
                out.append(at)
        return [a for a in out if a + SMALL <= c["done"] and not any(x <= a < y for x, y in bad)]

    def _compare(self, fd, out, places):
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        for at in places:
            try:
                if os.pread(fd, SMALL, at) != os.pread(out, SMALL, at):
                    return False
            except OSError:
                raise Problem(self._gone())
        return True

    def _same_card(self, fd, out, c):
        if not self._compare(fd, out, self._places(c, 48)):
            raise Problem("This isn't the same card, or it was used since. The copy can't be "
                          "continued with it. Start a new rescue for this card.")

    def _steady(self, fd, out, c):
        """Read some of it again. A bad reader or cable returns different data each time."""
        if not self._compare(fd, out, self._places(c, 200)):
            c.update(done=0, bad=[], retried=False, rewrite=True)
            raise Problem("The card reader gave different data the second time, so the copy can't "
                          "be trusted. Try another reader or port, then start again.")

    # ------------------------------------------------------------ files the rescue made

    def note(self, path: Path) -> None:
        s = path.stat()
        self.state["made"][str(path.relative_to(self.folder))] = [s.st_size, s.st_mtime_ns]

    # ------------------------------------------------------------ the whole run

    def run(self, drive: dict | None = None, expected: list | None = None,
            photos: bool = False, everything: bool = False, converted: list | None = None,
            camera: dict | None = None) -> dict:
        """expected: [{"name", "size", "sha256"}] of originals known from before.
        photos: also bring back photos and sound. everything: also files still on the card.
        camera: what a sample clip showed (see sample.py). It only ever adds something.
        converted: folders with converted copies, even broken ones. Their sound may be fine."""
        self._stop.clear()
        self.lock()
        awake = None
        try:
            left = self.folder / self.state.get("building", "none")
            if left.is_file() and left.parent == self.folder / WORK:
                self.note(left)                  # a clip that was cut short by a crash
            awake = keep_awake()
            self.state["camera"] = camera or self.state.get("camera")
            self.state.update(photos=photos, all=everything, finished=False,
                              converted=[str(Path(f).resolve()) for f in converted or []])
            self.copies = None
            self.copy_card(drive)
            return self._search(expected or [])
        finally:
            if awake:
                awake.terminate()
                awake.wait()
            self.unlock()

    def _search(self, expected) -> dict:
        path = self.image_path()
        if not path.is_file() or path.stat().st_size != self.state["source"]["size"]:
            raise Problem(f"The copy of the card isn't there any more: {path}")
        img = volumes.Image(path, self.state["copy"]["bad"])
        try:
            self._look_blank(img)
            todo = self._plan(img, expected)
            # A lost index gets another chance when there is a new pattern to rebuild it from.
            self.pattern_id = _id(self.patterns)
            again = {t["key"] for t in todo if self._media_of(img, t)}
            done = {r["key"]: r for r in self.state["results"]
                    if not (r["key"] in again and r["status"] == "lost" and r.get("tried") != self.pattern_id)}
            results = [done[t["key"]] for t in todo if t["key"] in done]
            self.state["results"] = results
            for r in results:
                self.emit("found", result=r)
            begun, bytes_done = time.monotonic(), 0
            total = sum(t["size"] for t in todo if t["key"] not in done) or 1
            for n, t in enumerate(todo, 1):
                if t["key"] in done:
                    continue
                self.checkpoint()
                spent = time.monotonic() - begun

                def progress(share, stage="Checking", t=t, n=n):
                    part = (bytes_done + t["size"] * min(1, share)) / total
                    self.emit("progress", stage=stage, rel=t["name"], done=n, total=len(todo),
                              overall=part, left=spent / part - spent if part > .03 and spent > 5 else None)
                r = self._bring_back(img, t, expected, progress)
                bytes_done += t["size"]
                results.append(r)
                self.save()
                self.say(f"{WORDS[r['status']].upper()}  {r['name']}" + (f": {r['detail']}" if r["detail"] else ""))
                self.emit("found", result=r)
            self._missing(expected, results)
            self.state["finished"] = True
            self.save()
            self.report()
            return self.summary()
        finally:
            img.close()

    def summary(self) -> dict:
        n = {k: 0 for k in WORDS}
        for r in self.state["results"]:
            n[r["status"]] += 1
        return n

    def _look_blank(self, img):
        r = random.Random(1)
        spots = [r.randrange(0, max(1, img.size - SMALL), SMALL) for _ in range(3000)] + [0]
        full = 0
        for at in spots:
            b = img.read(at, SMALL)
            full += b.count(0) != len(b) and b.count(255) != len(b)
        if not full:
            raise Problem("This card is blank: it was erased completely, for example with a "
                          "low-level format. There is nothing left on it to rescue.")

    # ------------------------------------------------------------ what is there?

    def _plan(self, img, expected) -> list[dict]:
        """Everything worth bringing back, each once, with the best name and the best source."""
        self.emit("progress", stage="Reading the file list", rel="", done=0, total=1)
        entries, grid = [], []
        for v in volumes.volumes(img):
            self.checkpoint()
            entries += v.files()
            grid.append((v.heap, v.cluster, v.busy_at))
        wanted = MP4_LIKE | OTHER_VIDEO | (PHOTOS | SOUND if self.state["photos"] else set())
        media = [e for e in entries if Path(e.path).suffix.lower() in wanted
                 and not Path(e.path).name.startswith("._")]
        here = [e for e in media if not e.deleted]
        lost = [e for e in media if e.deleted]
        self.say(f"File list: {len(lost)} deleted and {len(here)} existing media files")

        marks = self._marks(img)

        def tick(done, total):
            self.checkpoint()
            self.emit("progress", stage="Matching", rel="", done=done, total=max(1, total))
        finder = clips.Finder(img, grid or [(p, 4096, None) for p in volumes.partitions(img)], tick)

        # Clips the card still lists, read through that list. These have names.
        listed, by_start, partly = [], {}, {}
        for e in sorted(media, key=lambda e: e.deleted):
            if e.pieces:
                by_start.setdefault(e.pieces[0][0], e)
            self.checkpoint()
            if Path(e.path).suffix.lower() in MP4_LIKE and e.pieces:
                c = clips.from_list(img, e, finder.cluster_of(e.pieces[0][0])[:2])
                if c and c.score >= 1:
                    listed.append((e, c))
                elif c and c.score and e.sure:
                    partly[c.index_at] = c
        # An index that belongs to a fully listed clip needs no search.
        known = {c.index_at for _, c in listed}
        left = clips.Marks(marks.heads, marks.media,
                           {a: n for a, n in marks.indexes.items() if a not in known})
        for _, c in listed:
            finder.taken.setdefault(c.media_start, c)
        found = finder.run(left)

        out, claimed = [], set()
        for e, c in listed:
            claimed.add(id(e))
            if e.deleted or self.state["all"]:
                out.append(self._task(safe_name(e.path), clip=c, entry=e))
        existing = {e.pieces[0][0] for e in here if e.pieces}
        for c in found:
            first = c.pieces[0][1] if c.pieces else -1
            media_at = c.pieces[1][1] if len(c.pieces) > 1 else -1
            e = by_start.get(c.start) or by_start.get(first) or by_start.get(media_at)
            if (p := partly.get(c.index_at)) and p.score >= c.score:
                c = p                            # the card's own list knew more
            elif e and len(c.pieces) == 1 and e.pieces[0][0] == c.start and e.size >= c.index.high:
                c.size, c.pieces = e.size, [(0, c.start, e.size)]    # to the last byte
            if e:
                claimed.add(id(e))
                if not e.deleted and not self.state["all"] and c.start in existing:
                    continue
            out.append(self._task(self._name(img, c, e, expected), clip=c, entry=e))
        for e in media:
            if id(e) in claimed or (not e.deleted and not self.state["all"]):
                continue
            ext = Path(e.path).suffix.lower()
            if ext == ".dat" or (not e.pieces and e.small is None):
                continue                         # a camera's working name with nothing behind it
            out.append(self._task(safe_name(e.path), entry=e))
        self._orphans(img, marks, out, media)
        self._compare_cameras(img, out)
        self._unique(out)
        self._shared_space(img, out, grid)
        return out

    def _compare_cameras(self, img, tasks):
        """Note the format of every clip. With a sample: the likely ones first, and a name in the
        camera's style. The list itself stays the same, whatever the sample says."""
        camera = self.state.get("camera")
        self.patterns = [{**k, "from": "your sample"} for k in (camera["kinds"] if camera else [])]
        for t in tasks:
            c = t["clip"]
            t["like"], t["format"] = None, ""
            if not (c and c.index.video and c.pieces and c.score):
                continue
            kind = sample.describe(c.index, c.view(img))
            if not kind:
                continue
            t["format"] = sample.words(kind)
            mine = next((k for k in camera["kinds"] if sample.like(k, kind)), None) if camera else None
            if camera:
                t["like"] = mine is not None
            if mine and sample.odd_size(mine, kind["rate"][0]):
                t["odd"] = "its size is unusual for its length, compared with your sample"
            if mine and not t["entry"] and (m := re.match(r"Clip( \d{4}-.+)\.", t["name"])):
                t["name"] = f"{camera['pattern'].rstrip('#').rstrip('_- ') or 'Clip'}{m[1]}{mine.get('ext') or camera['ext']}"
            if c.score >= 1 and len(self.patterns) < 24 and not any(sample.like(k, kind) for k in self.patterns):
                self.patterns.append({**kind, "from": t["name"]})
        if camera:
            tasks.sort(key=lambda t: t["like"] is not True)

    def _media_of(self, img, t):
        """(file, first byte, end) of video without an index, if there is a pattern for it."""
        if not self.patterns or t["clip"] or not t["entry"] or not t["entry"].pieces \
                or not (t.get("orphan") or Path(t["name"]).suffix.lower() in MP4_LIKE):
            return None
        src = volumes.View(img, t["entry"].pieces)
        for kind, at, head, size in clips.walk(src, 0, 64):
            if kind == b"mdat":
                return src, at + head, min(src.size, at + size if size > head else src.size)
        return None

    def _rebuild(self, img, t, progress) -> bool:
        """Try to write a new index, with every pattern there is. The one that plays best wins.

        A pattern can fit perfectly and still have the wrong speed. Between equals, a clip from
        this very card is better evidence than a sample, which may be from another camera.
        """
        got = self._media_of(img, t)
        if not got or got[2] - got[1] < 100_000:
            return False
        src, at, end = got
        best, fewest, perfect = None, None, []
        for kind in sorted(self.patterns, key=lambda k: k["from"] == "your sample"):
            if any(abs(k["fps"] - kind["fps"]) < .01 for k in perfect):
                continue                         # it could only say the same again
            self.checkpoint()
            made = rebuild.index(src, at, end, kind, FRONT - at, lambda _: self.checkpoint(), 60)
            if not made:
                continue
            until = clips.read_index(made[0][8:]).high - FRONT + at
            trial = self.folder / WORK / "trial.mov"
            with open_own(trial, "wb") as f:
                self._try_write(lambda: f.write(_new_front(until - at) + src.read(at, until - at) + made[0]))
            self.note(trial)
            _, bad, frames, _ = self._watch(trial, ["-ignore_editlist", "1"])
            score = len(bad) + 2 * max(0, made[1]["frames"] - frames)
            if frames >= 5 and score < frames and (fewest is None or score < fewest):
                best, fewest = kind, score
            if score == 0:
                perfect.append(kind)
        if not best:
            return False

        def tick(p):
            self.checkpoint()
            progress(.3 * (p - at) / (end - at), "Rebuilding")
        made = rebuild.index(src, at, end, best, FRONT - at, tick)
        ix = made and clips.read_index(made[0][8:])
        if not ix or not ix.video or ix.seconds < SHORTEST:
            return False
        pieces, f = [], FRONT - at
        for pos, n in t["entry"].pieces:
            lo, hi = max(f, FRONT), min(f + n, FRONT + end - at)
            if lo < hi:
                pieces.append((lo, pos + lo - f, hi - lo))
            f += n
        c = clips.Clip(-1, ix, made[0], pieces, ("patch", 0, _new_front(end - at)), made[0],
                       FRONT + end - at + len(made[0]))
        c.media_start = pieces[0][1]
        clips.measure(c.view(img), c, self.checkpoint, (pieces[0][1], 1 << 12))
        t.update(clip=c, size=c.size, rebuilt=made[1], format=sample.words(best))
        name = Path(t["name"])
        if name.suffix.lower() not in MP4_LIKE:
            t["name"] = str(name) + (best.get("ext") or ".mov")
        if self.state.get("camera"):
            t["like"] = any(sample.like(k, best) for k in self.state["camera"]["kinds"])
        notes = [f"New index made with {best['from']} as the pattern, {made[1]['frames']} frames"]
        if made[1]["had_sound"] and not made[1]["sound"]:
            notes.append("Its own sound couldn't be rebuilt")
        if not made[1]["sound"]:                 # nothing in it to measure the speed with
            others = sorted({f"{k['fps']:g}" for k in perfect if k is not best})
            notes.append(f"Its speed, {best['fps']:g} fps, is only taken over from the pattern"
                         + (f". {' or '.join(others)} fps would fit as well" if others else ""))
        if made[1]["speed"]:
            notes.append(f"Its sound says {made[1]['speed']:g} frames per second")
        t["note"] = ". ".join(notes)
        return True

    def _marks(self, img):
        m = self.state["marks"]
        if m:
            return clips.Marks(m["heads"], m["media"], {int(a): n for a, n in m["indexes"].items()})
        begun = time.monotonic()

        def tick(done, total):
            self.checkpoint()
            spent = time.monotonic() - begun
            self.emit("progress", stage="Searching", rel="", done=done, total=total, overall=done / total,
                      left=spent / done * (total - done) if spent > 3 else None)
        m = clips.scan(img, tick)
        self.state["marks"] = {"heads": m.heads, "media": m.media, "indexes": m.indexes}
        self.save()
        self.say(f"Searched {human(img.size)}: {len(m.indexes)} video indexes")
        return m

    @staticmethod
    def _task(name, clip=None, entry=None):
        size = clip.size if clip and clip.pieces else entry.size if entry else 0
        if clip and clip.index_at >= 0:
            key = f"index {clip.index_at}"
        else:
            key = f"file {entry.pieces[0][0] if entry.pieces else entry.path} {entry.size}"
        return {"name": name, "key": key, "clip": clip, "entry": entry, "size": size, "doubts": []}

    @staticmethod
    def _name(img, c, e, expected):
        if e:
            p = Path(safe_name(e.path))
            return p.with_suffix(".MOV").name if p.suffix.lower() == ".dat" else p.name
        fit = [x for x in expected if c.size and x["size"] == c.size]
        if len(fit) == 1:
            return safe_name(fit[0]["name"])
        brand = img.read(c.start + 8, 4) if c.start >= 0 else b""
        apple = brand in (b"", b"qt  ") or any(t.codec in (b"sowt", b"twos", b"lpcm", b"in24") for t in c.index.tracks)
        when = ""
        try:
            t = datetime.datetime(1904, 1, 1) + datetime.timedelta(seconds=c.index.created)
            if 1995 < t.year < 2100:
                when = t.strftime(" %Y-%m-%d %H.%M.%S")
        except OverflowError:
            pass
        return f"Clip{when or f' at {c.index_at >> 20} MB'}.{'mov' if apple else 'mp4'}"

    def _orphans(self, img, marks, out, media):
        """Media that no index points to. It can't be played, but hiding it would be wrong."""
        spans = sorted((a, a + n) for t in out for a, n in self._spans(t))
        spans += [(a, a + n) for e in media if not e.deleted for a, n in e.pieces]
        spans.sort()
        for at in marks.media:
            i = bisect_right(spans, (at, img.size))
            if any(a <= at < b for a, b in spans[max(0, i - 50):i]):
                continue
            part = clips.atom(img, at)
            size = min(part[2], img.size - at) if part else 0
            if size < 1 << 20:
                continue
            t = self._task(f"Video at {at >> 20} MB", entry=volumes.Entry("", size, True, "", [(at, size)]))
            t["key"], t["orphan"] = f"media {at}", True
            out.append(t)

    @staticmethod
    def _unique(tasks):
        """Two clips can share a name: cameras count from 1 again, folders repeat."""
        seen = set()
        for t in tasks:
            stem, ext, n = Path(t["name"]).stem, Path(t["name"]).suffix, 2
            while t["name"].casefold() in seen:
                t["name"] = f"{stem} ({n}){ext}"
                n += 1
            seen.add(t["name"].casefold())

    def _shared_space(self, img, tasks, grid):
        """Note clips whose space now belongs to something else."""
        for t in tasks:
            e, spans = t["entry"], self._spans(t)
            if e and not e.deleted:
                continue
            for heap, size, busy in grid:
                hit = 0
                taken = t.setdefault("bad", [])
                for at, n in spans:
                    if at < heap or any(at >= h > heap for h, _, _ in grid):
                        continue
                    step = max(1, n // size // 20000) * size       # sampled when very long
                    for p in range(at, at + n, step):
                        if busy(p):
                            hit += step
                            taken.append((p, step))
                if hit:
                    t["doubts"].append(f"about {human(min(hit, t['size']))} of it was overwritten by newer files")
        spans = sorted((at, at + n, i) for i, t in enumerate(tasks) for at, n in self._spans(t))
        for k, (a, b, i) in enumerate(spans):
            for a2, b2, j in spans[k + 1:k + 200]:
                if a2 >= b:
                    break
                if i != j:
                    x, y = self._owns(img, tasks[i], a2, min(b, b2)), self._owns(img, tasks[j], a2, min(b, b2))
                    if y and not x:
                        tasks[i]["doubts"].append(f"part of its space is now {tasks[j]['name']}")
                    elif x and not y:
                        tasks[j]["doubts"].append(f"part of its space is now {tasks[i]['name']}")

    @staticmethod
    def _spans(t):
        return t["clip"].spans() if t["clip"] and t["clip"].pieces else t["entry"].pieces if t["entry"] else []

    @staticmethod
    def _owns(img, t, a, b) -> bool:
        """Does this clip have frames that really sit in this part of the image?"""
        c = t["clip"]
        if not c or not c.index.video:
            return False
        v, src = c.index.video, c.view(img)
        for f, pos, n in c.pieces:
            lo, hi = max(a, pos), min(b, pos + n)
            if lo >= hi:
                continue
            i = bisect_right(v.at, lo - pos + f) if len(v.at) else 0
            tried = 0
            while i < len(v.at) and v.at[i] + v.size[i] <= hi - pos + f and tried < 8:
                if clips.frame_fits(src, v.at[i], v.size[i], v):
                    return True
                i += 1
                tried += 1
        return False

    # ------------------------------------------------------------ one clip

    def _bring_back(self, img, t, expected, progress) -> dict:
        blank = t.get("orphan") or not t["clip"]
        if blank and self._rebuild(img, t, progress):
            blank = False
            t["orphan"] = False
        c, e = t["clip"], t["entry"]
        r = {"like": t.get("like"), "format": t.get("format", ""), "tried": self.pattern_id,
             "key": t["key"], "name": t["name"], "status": "lost", "detail": "", "file": "", "parts": [], "sound": None,
             "size": t["size"], "seconds": c.index.seconds if c else 0, "when": e.modified if e else "",
             "spans": self._spans(t)[:200]}
        if t.get("orphan"):
            r["detail"] = "its index was overwritten, so the frames can't be told apart" + (
                "" if self.patterns else ". A sample clip from the same camera may help")
            return self._lost(r, None)
        if c and not (c.pieces and c.score):
            r["detail"] = "its video was overwritten, only the index is left"
            return self._lost(r, c)
        doubts = list(dict.fromkeys(t["doubts"]))
        unread = sum(img.unread(at, n) for at, n in self._spans(t))
        if unread:
            doubts.insert(0, f"{human(unread)} of it couldn't be read from the card")
        if c and c.index.video and c.score < 1:
            doubts.insert(0, f"{max(1, round((1 - c.score) * 100))}% of its frames were overwritten")
        free = shutil.disk_usage(self.folder).free
        if free < t["size"] + (1 << 30):
            raise Problem(f"The rescue folder has {human(free)} free, which isn't enough for "
                          f"{t['name']}. Make some room, then start again. It carries on from here.")
        work = self._free(self.folder / WORK / t["name"])
        self.state["building"] = str(work.relative_to(self.folder))
        self.save()
        try:
            guess = self._build(img, t, work, progress)
            known = self._known(work, t["name"], expected)
            if known:
                return self._keep_file(r, work, "same", "")
            if known is False:
                doubts.append("it isn't identical to the original, so something in it changed")
            ext = work.suffix.lower()
            if ext in PHOTOS and ext not in CAN_PLAY:
                return self._keep_file(r, work, "unchecked", "h265er can't open this kind of photo")
            errors = self._play(work, c, lambda s: progress(.3 + .7 * s))
            if t.get("rebuilt"):
                r["mute"], r["length"] = t["rebuilt"]["had_sound"] and not t["rebuilt"]["sound"], c.index.seconds
                doubts = [d for d in doubts if "isn't identical" not in d]
                if not errors and not doubts:
                    if r["mute"]:
                        self._save_sound(r, c, None, progress)
                    note = t["note"] + (f". {_upper(r['sound']['words'])} saved" if r["sound"] else "")
                    return self._keep_file(r, work, "rebuilt", note)
                doubts.insert(0, t["note"][0].lower() + t["note"][1:])
            if not errors and not doubts:
                if e and not e.sure and not c:
                    return self._keep_file(r, work, "unchecked", "the card didn't say where its pieces were")
                if c and c.index.parts and not c.whole:
                    return self._keep_file(r, work, "unchecked", "what's here plays, but this kind of video never "
                                           "says how long it should be, so its end may be missing")
                look = [t["odd"]] if t.get("odd") else []
                if guess:                        # it plays, but so did another way to join it
                    look.append("it was in pieces, and a frame or a moment of sound at a join may be wrong")
                if self.jumps and c and c.index.video:
                    times = sorted(c.index.video.show)
                    at = ", ".join(_clock(times[min(n, len(times) - 1)]) for n in self.jumps[:3])
                    look.append(f"a flash or a glitch at {at}, worth a look")
                return self._keep_file(r, work, "good", ". ".join(look))
            why = ". ".join(_upper(x) for x in dict.fromkeys(doubts + errors[:1]))
            if ext in PHOTOS | SOUND or not c or not c.index.video:
                if errors and not c and self._nothing(work):
                    r["detail"] = "what's in its place now isn't a video"
                    self.note(work)
                    return self._lost(r, None)
                return self._keep_file(r, work, "damaged", why)
            bad = t.get("bad", []) + img.holes
            clips.exclude(c, [(f + max(0, a - pos), f + min(n, a + k - pos)) for a, k in volumes.join(sorted(bad))
                              for f, pos, n in c.pieces if a < pos + n and a + k > pos])
            parts = self._good_parts(work, c, t["name"], progress)
            r["parts"] = [str(p.relative_to(self.folder)) for p, _, _ in parts]
            r["look"] = self.look
            if self.look:
                errors[:1] = [", ".join(self.look) + " may have a flash or a glitch, worth a look"]
            self._save_sound(r, c, work, progress)
            saved = [x for x in (_which(parts, r["seconds"]), r["sound"] and r["sound"]["words"]) if x]
            if c.score < .02 and not parts:
                r["detail"] = ". ".join(["Nearly all of its picture was overwritten"] + saved)
                self.note(work)
                return r
            r["saved"] = ", ".join(saved)
            return self._keep_file(r, work, "partial" if parts else "damaged",
                                   ". ".join(([_upper(r["saved"])] if saved else []) + [why]))
        except BaseException:
            if work.exists():
                self.note(work)                  # it stays in Work, and may be tidied later
            self.save()
            raise

    def _lost(self, r, c):
        self._save_sound(r, c, None, None)
        if r["sound"]:
            r["detail"] = f"{_upper(r['sound']['words'])} saved. {_upper(r['detail'])}"
        return r

    def _keep_file(self, r, work, status, detail):
        folder = self.folder / VIDEOS / (DAMAGED if status in ("damaged", "partial") else "")
        folder.mkdir(parents=True, exist_ok=True)
        to = self._free(folder / work.name)
        rename_new(work, to)
        fsync_path(folder)
        r.update(status=status, detail=detail, file=str(to.relative_to(self.folder)), size=to.stat().st_size)
        return r

    @staticmethod
    def _free(path: Path) -> Path:
        p, n = path, 2
        while os.path.lexists(p):
            p = path.with_name(f"{path.stem} ({n}){path.suffix}")
            n += 1
        return p

    def _build(self, img, t, path, progress) -> bool:
        """Write the clip. Returns True if one of its joins could not be settled."""
        c, e = t["clip"], t["entry"]
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o644)
        unsure = False
        try:
            if not c:
                if e.small is not None:
                    self._try_write(lambda: _pwrite(fd, e.small, 0))
                at = 0
                for pos, n in e.pieces:
                    self._transfer(img, pos, fd, at, n, lambda k: progress(.3 * k / max(1, t["size"]), "Saving"))
                    at += n
                self._try_write(lambda: os.ftruncate(fd, e.size))
            else:
                for f, pos, n in c.pieces:
                    n = min(n, c.size - f)
                    self._transfer(img, pos, fd, f, n, lambda k, f=f: progress(.3 * (f + k) / max(1, c.size), "Saving"))
                self._try_write(lambda: os.ftruncate(fd, c.size))
                if c.front:
                    self._try_write(lambda: _pwrite(fd, c.front[2], c.front[1]))
                if c.back:
                    self._try_write(lambda: _pwrite(fd, c.back, c.size - len(c.back)))
                for edges, old, new in c.joins:
                    if len(edges) > 1:
                        unsure |= not self._settle(img, fd, path, c, edges, old)
            self._try_write(lambda: os.fsync(fd))
        finally:
            os.close(fd)
        drop_cache(path)
        return unsure

    def _transfer(self, img, pos, fd, at, n, tell):
        """Copy a range. On btrfs and XFS this shares the space with the card's copy."""
        done, share = 0, True
        while done < n:
            self.checkpoint()
            k = min(64 << 20, n - done)
            got = 0
            if share:
                try:
                    got = os.copy_file_range(img.fd, fd, k, pos + done, at + done)
                except OSError:
                    share = False                # the plain way below also words a full drive
            if not got:
                share = False
                b = img.read(pos + done, min(8 << 20, k))
                if not b:
                    break                        # past the end: stays zero, and shows when played
                self._try_write(lambda: _pwrite(fd, b, at + done))
                got = len(b)
            done += got
            tell(done)

    def _settle(self, img, fd, path, c, edges, old) -> bool:
        """Several places are possible for a join. Play the seconds around it with each.

        If more than one plays cleanly, take the one that divides the file most evenly: a file
        is cut at multiples of the cluster size, and that is the larger the rounder.
        """
        v, best = c.index.video, []
        i = max(0, bisect_right(v.at, edges[0]) - 2)
        keys = v.key
        first = 0 if keys is not None else i
        if keys is not None:
            first = max((k for k in keys if k <= i), default=0)
        last = min(len(v.at) - 1, bisect_right(v.at, edges[-1]) + 2)
        now = edges[0]
        for e in edges[:64]:
            if e > now:                          # this much more belongs to the older piece
                b = img.read(old + now, e - now)
                self._try_write(lambda: _pwrite(fd, b, now))
                now = e
            os.fsync(fd)
            if not self._window(path, v.time[first], v.time[last] + .2):
                best.append(e)
        pick = max(best, key=lambda e: e & -e) if best else edges[0]
        if pick < now:
            new = next(n for g, o, n in c.joins if g is edges)
            b = img.read(new + pick, now - pick)
            self._try_write(lambda: _pwrite(fd, b, pick))
        return len(best) == 1

    def _window(self, path, a, b) -> list:
        code, lines, _ = self._ffmpeg(["-ss", f"{max(0, a - .001):.3f}", "-t", f"{b - a:.3f}", "-i", str(path),
                                       "-map", "0:V:0", "-map", "0:a?", "-f", "null", "-"])
        return [l for l in lines if is_error(l)] or ([] if code == 0 else ["stopped"])

    # ------------------------------------------------------------ is it really back?

    def _digest(self, path, fresh=True) -> str:
        return Project._sha256(self, path, fresh)

    def _known(self, path, name, expected) -> bool | None:
        """True: proven identical. False: this should be a known original, but it differs."""
        size = path.stat().st_size
        rows = [x for x in expected if x.get("sha256") and x["size"] == size]
        if not rows:
            return None
        got = self._digest(path)
        if got in {x["sha256"] for x in rows}:
            return True
        return False if any(safe_name(x["name"]).casefold() == name.casefold() for x in rows) else None

    def _play(self, path, c, tell) -> list[str]:
        """Play all of it. Returns what's wrong, in words."""
        try:
            info = probe(path)
        except Problem as e:
            return [str(e)]
        v = video_stream(info)
        length = max(c.index.seconds if c else 0, float(info.get("format", {}).get("duration") or 0)) or 1
        mov = "mov" in info.get("format", {}).get("format_name", "")
        want = c.frames() if c and c.index.video and not c.index.parts else 0
        listed = c.frames() + c.frames_listed if c and c.index.parts else want
        # An edit list can hide frames. All of them have to be there.
        code, bad, frames, self.jumps = self._watch(path, ["-ignore_editlist", "1"] if mov else [],
                                                    lambda t: tell(t / length),
                                                    self._key_places(c.index.video, 0, c.frames()) if want else ())
        bad = [clean(l).replace("[info] ", "") for l in bad]
        out = []
        if v is None and path.suffix.lower() not in SOUND and not (c and not c.index.video):
            out.append("no video in it")
        if listed and frames < listed:
            out.append(f"only {frames} of {listed} frames play")
        if bad or code:
            n = len(bad)
            out.append(f"{n if n < 200 else 'over 200'} error{'s' if n != 1 else ''} while playing"
                       + (f" ({bad[0]})" if bad else ""))
        return out

    def _nothing(self, path) -> bool:
        try:
            return video_stream(probe(path)) is None
        except Problem:
            return True

    def _good_parts(self, path, c, name, progress) -> list:
        """Cut out every stretch that plays without a single error, with its own sound.
        Nothing is re-encoded. Returns [(file, start, end)] in seconds of the original."""
        v = c.index.video
        keys = list(v.key) if v.key is not None else list(range(len(v.at)))
        whole, seen, fine = sum(b - a for a, b in c.good) or 1, 0, []
        piece = self.folder / WORK / "piece.mov"

        def works(i, j):
            # Cut the piece out first: a broken first frame would otherwise spoil them all.
            return self._cut(path, piece, v, i, j) and not self._piece_errors(piece, v, i, j)

        for a, b in c.good:
            inside = keys[bisect_left(keys, a):bisect_left(keys, b)]
            for group, end in self._groups(v, inside, b):
                self.checkpoint()
                progress(.6 + .35 * seen / whole, "Finding good parts in")
                seen += end - group[0]
                if works(group[0], end):
                    fine.append([group[0], end])
                elif len(group) > 1:             # look closer, one group of frames at a time
                    fine += [[i, j] for i, j in zip(group, group[1:] + [end]) if works(i, j)]
        if piece.exists():
            self.note(piece)
        runs = []
        for i, j in fine:
            if runs and runs[-1][1] == i:
                runs[-1][1] = j
            else:
                runs.append([i, j])
        out, self.look = [], []
        for i, j in runs:
            got = self._final_cut(path, v, keys, name, i, j, len(out) + 1)
            if got:
                out.append(got)
        return out

    def _final_cut(self, path, v, keys, name, i, j, n):
        """One finished part. If its start turns out bad, it moves on to the next one."""
        ext = Path(name).suffix if Path(name).suffix.lower() in (".mov", ".mp4", ".m4v") else ".mov"
        for start in keys[bisect_left(keys, i):bisect_left(keys, j)][:12]:
            a, b = v.show[start], self._shown_until(v, start, j)[1]
            if b - a < SHORTEST:
                return None
            for kind in dict.fromkeys((ext, ".mov")):    # MP4 can't hold every kind of sound
                self.checkpoint()
                work = self._free(self.folder / WORK / f"{Path(name).stem}_part{n}_{_mark(a)}-{_mark(b)}{kind}")
                if self._cut(path, work, v, start, j) and not self._piece_errors(work, v, start, j):
                    if self.jumps:
                        self.look.append(f"part {n}")
                    return self._to_videos(work), a, b
                if work.exists():
                    self.note(work)
        return None

    def _to_videos(self, work) -> Path:
        folder = self.folder / VIDEOS
        folder.mkdir(exist_ok=True)
        to = self._free(folder / work.name)
        fsync_path(work)
        rename_new(work, to)
        fsync_path(folder)
        return to

    @staticmethod
    def _groups(v, keys, end):
        """[(starts, end)]: about 5 seconds each, beginning with a frame that stands alone."""
        groups = []
        for k in keys:
            if not groups or v.time[k] - v.time[groups[-1][0]] >= 5:
                groups.append([])
            groups[-1].append(k)
        return list(zip(groups, [g[0] for g in groups[1:]] + [end]))

    @staticmethod
    def _shown_until(v, i, j) -> tuple[int, float]:
        """(frame, time) to stop at. Frames can be stored in another order than they are shown,
        so a cut can lack a picture just before its end. Step back until none is missing."""
        if j < len(v.at):
            later = min(v.show[j:min(j + 64, len(v.at))])
            while j > i + 1 and max(v.show[max(i, j - 64):j]) > later:
                j -= 1
                later = min(later, v.show[j])
        step = (v.time[-1] - v.time[0]) / max(1, len(v.time) - 1)
        return j, max(v.show[max(i, j - 64):j], default=v.show[i]) + step

    def _cut(self, path, to, v, i, j) -> bool:
        j, end = self._shown_until(v, i, j)
        after = min((x for x in v.show[i + 1:min(i + 64, j)] if x > v.show[i]), default=end)
        # Aim a little behind the first frame: the seek goes back to it.
        aim = v.show[i] + min(.02, (after - v.show[i]) / 2)
        code, _, _ = self._ffmpeg(["-ss", f"{aim:.5f}", "-i", str(path), "-t", f"{end - aim:.5f}",
                                   "-map", "0:V:0", "-map", "0:a?", "-c", "copy", "-frames:v", str(j - i),
                                   "-map_metadata", "0", "-avoid_negative_ts", "make_zero", "-y", str(to)])
        return code == 0 and to.exists() and to.stat().st_size > 0

    def _piece_errors(self, path, v, i, j) -> list:
        """Play a cut to the end. The right number of pictures has to come out as well."""
        j = self._shown_until(v, i, j)[0]
        code, bad, frames, self.jumps = self._watch(path, ["-ignore_editlist", "1"], keys=self._key_places(v, i, j))
        if bad or code:
            return bad or ["stopped"]
        # Pictures shown before the first one belong to the stretch before it.
        want = sum(x >= v.show[i] for x in v.show[i:j])
        return ["pictures are missing"] if not frames >= want > 0 else []

    @staticmethod
    def _key_places(v, i, j) -> list[int]:
        """Which pictures, counted in the order they are shown, are full ones."""
        if v.key is None:
            return []
        shown = sorted(v.show[i:j])
        return [bisect_left(shown, v.show[k]) for k in v.key if i <= k < j]

    def _watch(self, path, before=(), tell=None, keys=()) -> tuple[int, list, int, list]:
        """Play everything. Returns (exit code, errors, pictures, times of sudden glitches)."""
        tiny = self.folder / WORK / "glance.raw"
        code, lines, frames = self._ffmpeg(
            [*before, "-i", str(path), "-map", "0:V:0?", "-map", "0:a?", "-fps_mode", "passthrough", "-f", "null", "-",
             "-map", "0:V:0?", "-an", "-fps_mode", "passthrough", "-vf",
             f"scale={GLANCE[0]}:{GLANCE[1]}:flags=area,format=yuv444p", "-f", "rawvideo", "-y", str(tiny)], tell)
        # ffmpeg only mentions in passing that it covered up missing picture areas.
        bad = [l for l in lines if is_error(l) or " concealing " in l]
        jumps = _glitches(tiny.read_bytes(), keys) if tiny.exists() else []
        if tiny.exists():
            self.note(tiny)
        return code, bad, frames, jumps

    # ------------------------------------------------------------ sound on its own

    def _save_sound(self, r, c, path, progress) -> None:
        """Keep the sound of a clip whose picture is incomplete: from a converted copy if there
        is one, or else from the damaged clip itself, as far as it is intact."""
        length = 0.0
        if c:
            length = max((t.seconds for t in c.index.tracks if t.kind == "audio"), default=0.0)
            if not length and c.index.tracks and not r.get("mute"):
                return                           # it never had any sound
        length = length or r.get("length", 0)
        found = []
        for copy in self._converted_for(r, c):
            if got := self._sound_from_copy(copy, r, length):
                found.append(got)
                if got["full"] and not got["silent"]:
                    break
        if c and path and c.pieces and not any(g["full"] and not g["silent"] for g in found):
            if got := self._own_sound(r, c, path, length):
                found.append(got)
        if found:                                # the one with the most real sound in it
            got = max(found, key=lambda g: (not g["silent"], g["seconds"] - g["gaps"]))
            self.state["made"].pop(got["file"], None)
            got["file"] = str(self._to_videos(self.folder / got["file"]).relative_to(self.folder))
            r["sound"] = got

    def _converted(self) -> list[dict]:
        """The converted copies the user pointed to, read once."""
        if self.copies is None:
            self.copies = []
            for folder in self.state.get("converted", []):
                for base, _, names in os.walk(folder):
                    for name in sorted(names):
                        p = Path(base) / name
                        if p.suffix.lower() not in MP4_LIKE | OTHER_VIDEO | SOUND or name.startswith("._"):
                            continue
                        self.checkpoint()
                        self.emit("progress", stage="Reading converted copies", rel=name, done=0, total=1)
                        try:
                            info = probe(p)
                        except (Problem, OSError):
                            continue
                        sound = next((s for s in info["streams"] if s.get("codec_type") == "audio"), None)
                        if not sound:
                            continue
                        tags = {k.lower(): v for k, v in info.get("format", {}).get("tags", {}).items()}
                        self.copies.append({
                            "path": p, "stem": p.stem.casefold(), "codec": sound.get("codec_name", ""),
                            "seconds": float(sound.get("duration") or info["format"].get("duration") or 0),
                            "made": tags.get("creation_time", "")[:19]})
        return self.copies

    def _converted_for(self, r, c) -> list[dict]:
        stem = Path(r["name"]).stem.casefold()
        made = ""
        if c and c.index.created > 0:
            try:
                made = (datetime.datetime(1904, 1, 1)
                        + datetime.timedelta(seconds=c.index.created)).isoformat()[:19]
            except OverflowError:
                pass
        named = [x for x in self._converted() if x["stem"] == stem]
        dated = [x for x in self._converted() if made and x["made"] == made and x not in named]
        for x in named:
            x["date"] = made
        return named + dated

    def _sound_from_copy(self, copy, r, length) -> dict | None:
        ext = {"aac": ".m4a", "alac": ".m4a", "mp3": ".mp3", "opus": ".opus", "flac": ".flac"}.get(
            copy["codec"], ".wav" if copy["codec"].startswith("pcm") else ".mka")
        gap = copy["seconds"] - length
        if length and (gap > 1 or copy["seconds"] < length * .1):
            self.say(f"{copy['path'].name} is {_clock(copy['seconds'])} long, not {_clock(length)}: "
                     f"a different video with the same name, so its sound wasn't used")
            return None
        work = self._free(self.folder / WORK / f"{Path(r['name']).stem}_audio{ext}")
        code, _, _ = self._ffmpeg(["-i", str(copy["path"]), "-map", "0:a", "-c", "copy", "-map_metadata", "0",
                                   str(work)])
        got = self._finish_sound(work, code, length, f"from {copy['path'].name}")
        if got and copy["made"] and copy.get("date") and copy["made"] != copy["date"]:
            got["words"] += ", but the copy has another recording date, so check that it belongs here"
        return got

    def _finish_sound(self, work, code, length, origin, gaps=0.0) -> dict | None:
        """Play the sound to the end and measure it before calling it saved."""
        if not work.exists():
            return None
        self.note(work)
        self.save()
        if code:
            return None
        code, lines, _ = self._ffmpeg(["-i", str(work), "-map", "0:a", "-af", "volumedetect", "-f", "null", "-"])
        if code or any(is_error(l) for l in lines):
            return None
        peak = next((float(m[1]) for l in lines if (m := re.search(r"max_volume: (-?[\d.]+) dB", l))), None)
        info = probe(work)
        seconds = float(info.get("format", {}).get("duration") or 0)
        if not seconds:
            return None
        full = bool(length) and abs(seconds - length) <= .5 and not gaps
        words = "full sound" if full and work.suffix != ".wav" else \
            "full sound, but small damage in it can't be ruled out" if full else \
            f"sound with {_clock(gaps)} missing" if gaps else \
            f"sound for {_clock(seconds)} of {_clock(length)}" if length else \
            f"{_clock(seconds)} of sound, its original length isn't known"
        if peak is None or peak < -70:
            words += ", but it's silent"
        return {"file": str(work.relative_to(self.folder)), "seconds": seconds, "full": full, "words": words,
                "silent": peak is None or peak < -70, "gaps": gaps, "origin": origin, "heard": False}

    def _own_sound(self, r, c, path, length) -> dict | None:
        track = next((t for t in c.index.tracks if t.kind == "audio" and t.chunks), None)
        if not track:
            return None
        bad = self._bad_sound(c, track)
        missing = sum(b - a for a, b in bad)
        if missing > track.seconds * .9:
            return None
        info = probe(path)
        codec = next((s.get("codec_name", "") for s in info["streams"] if s.get("codec_type") == "audio"), "")
        stem = Path(r["name"]).stem
        if codec.startswith("pcm"):
            # Uncompressed sound never reports an error, so silence what sat in damaged space.
            mute = "+".join(f"between(t\\,{a:.3f}\\,{b:.3f})" for a, b in bad[:400])
            ext, keep = ".wav", codec if codec in ("pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_u8", "pcm_f32le") else \
                "pcm_s24le" if "24" in codec else "pcm_s16le"
            work = self._free(self.folder / WORK / f"{stem}_audio{ext}")
            args = (["-af", f"volume=0:enable='{mute}'"] if bad else []) + ["-c:a", keep, "-rf64", "auto"]
        elif not bad:
            ext = {"aac": ".m4a", "alac": ".m4a", "mp3": ".mp3", "opus": ".opus"}.get(codec, ".mka")
            work, args = self._free(self.folder / WORK / f"{stem}_audio{ext}"), ["-c:a", "copy"]
        else:
            return None                          # its intact part is already in the saved parts
        code, _, _ = self._ffmpeg(["-i", str(path), "-map", "0:a:0", *args, str(work)])
        return self._finish_sound(work, code, length or track.seconds, "from the damaged video", missing)

    @staticmethod
    def _bad_sound(c, track) -> list:
        """Times of sound that lies next to frames that no longer fit."""
        v, fits = c.index.video, None
        if v:
            fits = bytearray(len(v.at))
            for a, b in c.good:
                fits[a:b] = b"\1" * (b - a)
        out = []
        for pos, size, start, length in track.chunks:
            ok = any(f <= pos and pos + size <= f + n for f, _, n in clips.join_file(c.pieces)) or \
                clips.covered(c.pieces, pos, size)
            if ok and v:
                i = bisect_right(v.at, pos)
                near = [k for k in (i - 2, i - 1, i, i + 1) if 0 <= k < len(v.at)]
                ok = all(fits[k] for k in near)
            if not ok:
                if out and abs(out[-1][1] - start) < .001:
                    out[-1][1] = start + length
                else:
                    out.append([start, start + length])
        return out

    # ------------------------------------------------------------ what never turned up

    def _missing(self, expected, results):
        have = {r["name"].casefold() for r in results}
        for x in expected:
            name = safe_name(x["name"])
            if x.get("gone") and name.casefold() not in have:
                r = {"key": f"missing {name}", "name": name, "status": "lost", "file": "", "parts": [], "sound": None,
                     "detail": "no trace of it on this card", "size": x["size"], "seconds": 0, "when": "",
                     "spans": [], "length": x.get("seconds", 0)}
                self._lost(r, None)
                if not any(o["key"] == r["key"] for o in results):
                    results.append(r)
                    self.emit("found", result=r)

    # ------------------------------------------------------------ a second copy

    def files(self) -> list[Path]:
        """Every video this rescue saved, damaged ones included."""
        out = []
        for r in self.state["results"]:
            out += [self.folder / f for f in ([r["file"]] if r["file"] else []) + r["parts"]
                    + ([r["sound"]["file"]] if r.get("sound") else [])]
        return out

    def second_copy(self, parent) -> dict:
        """Copy everything to another drive and compare every byte."""
        self._stop.clear()
        parent = Path(parent).resolve()
        here, there = card.disks_under(self.folder), card.disks_under(parent)
        if not here or not there:
            raise Problem("h265er can't tell which drive that folder is on, so it can't promise a "
                          "real second copy there. Choose another folder.")
        if here & there:
            raise Problem("That folder is on the same drive as the rescue. If the drive dies, both "
                          "copies go. Choose a folder on another drive.")
        files = [p for p in self.files() if p.is_file()]
        if not files:
            raise Problem("There are no rescued videos to copy.")
        need = sum(p.stat().st_size for p in files)
        self.lock()
        try:
            target = parent / self.folder.name
            total, done = need or 1, 0
            old = self.state["second"]
            free = shutil.disk_usage(parent).free
            fresh = sum(p.stat().st_size for p in files if not (target / p.relative_to(self.folder / VIDEOS)).exists())
            if free < fresh + (100 << 20):
                raise Problem(f"There's {human(free)} free there, but the videos need {human(fresh)}.")
            for n, p in enumerate(files, 1):
                rel = p.relative_to(self.folder / VIDEOS)
                to = target / rel

                def tell(k, stage="Copying"):
                    self.emit("progress", stage=stage, rel=p.name, done=n, total=len(files),
                              overall=(done + k) / total)
                tell(0)
                want = self._digest(p)
                if to.exists():
                    if self._digest(to) != want:
                        raise Problem(f"A different '{rel}' is already there. Nothing was overwritten. "
                                      f"Choose another folder.")
                else:
                    to.parent.mkdir(parents=True, exist_ok=True)
                    if to.parent.resolve() != to.parent:
                        raise Problem(f"'{to.parent}' is a link to another place. Nothing was copied there.")
                    part = to.with_name(to.name + ".copying")
                    self._plain_copy(p, part, tell)
                    tell(p.stat().st_size, "Comparing")
                    if self._digest(part) != want:
                        raise Problem(f"The copy of {p.name} came out different. Check that drive.")
                    st = p.stat()
                    os.utime(part, ns=(st.st_atime_ns, st.st_mtime_ns))
                    rename_new(part, to)
                    fsync_path(to.parent)
                old[str(p.relative_to(self.folder))] = {"copy": str(to), "sha256": want}
                done += p.stat().st_size
                self.save()
            report = self.folder / "Report.txt"
            if report.exists() and not (target / "Report.txt").exists():
                self._plain_copy(report, target / "Report.txt", lambda k: None)
            self.say(f"Second copy: {len(files)} files, {human(need)}, compared byte by byte: {target}")
            self.report()
            return {"files": len(files), "size": need, "folder": str(target)}
        finally:
            self.unlock()

    def _plain_copy(self, a, b, tell):
        """Real bytes on the other drive. An unfinished one is written again from the start."""
        with open(a, "rb") as i, open_own(Path(b), "wb") as o:
            k = 0
            while chunk := i.read(8 << 20):
                self.checkpoint()
                self._try_write(lambda: o.write(chunk))
                k += len(chunk)
                tell(k)
            self._try_write(o.flush)
            self._try_write(lambda: os.fsync(o.fileno()))

    def unheard(self) -> list[str]:
        return [r["sound"]["file"] for r in self.state["results"] if r.get("sound") and not r["sound"]["heard"]]

    def heard(self, file: str) -> None:
        for r in self.state["results"]:
            if r.get("sound") and r["sound"]["file"] == file:
                r["sound"]["heard"] = True
        self.save()

    def safe_twice(self) -> bool:
        files = [str(p.relative_to(self.folder)) for p in self.files()]
        return bool(files) and all(f in self.state["second"] for f in files)

    # ------------------------------------------------------------ tidying up

    def leftovers(self) -> tuple[int, int]:
        """(files, bytes) in the Work folder that this rescue made."""
        n = size = 0
        for rel, (s, _) in self.state["made"].items():
            p = self.folder / rel
            if p.parent == self.folder / WORK and p.is_file():
                n += 1
                size += p.stat().st_blocks * 512
        return n, size

    def tidy(self) -> int:
        """Remove the copy of the card and unfinished clips. See tidy.py for the conditions."""
        self._stop.clear()
        self.lock()
        try:
            if self.unheard():
                raise Problem("Nothing was removed. Listen to the saved sound first: "
                              + ", ".join(Path(f).name for f in self.unheard()[:3]) + ".")
            if not self.safe_twice():
                raise Problem("Nothing was removed. Not every rescued video has a second copy yet.")
            kept = [(p, self.state["second"][str(p.relative_to(self.folder))]["copy"],
                     self.state["second"][str(p.relative_to(self.folder))]["sha256"]) for p in self.files()]
            _, size = self.leftovers()
            self.emit("progress", stage="Comparing both copies", rel="", done=0, total=1)
            try:
                gone = tidy.erase(self.folder, self.state["made"], kept, self._digest, card.disks_under)
            except ValueError as e:
                raise Problem(f"Nothing was removed: {e}.")
            for p in gone:
                self.state["made"].pop(str(p.relative_to(self.folder)), None)
            self.save()
            self.say(f"Tidied: {len(gone)} temporary files, {human(size)}")
            return size
        finally:
            self.unlock()

    # ------------------------------------------------------------ the report

    def report(self) -> Path:
        s, src = self.summary(), self.state["source"]
        lines = [f"h265er rescue of {src['name']}, {human(src['size'])}", time.strftime("%Y-%m-%d %H:%M"), ""]
        lines.append(", ".join(f"{n} {WORDS[k].lower()}" for k, n in s.items() if n) or "Nothing found")
        lost = sum(n for _, n in self.state["copy"]["bad"])
        if lost:
            lines.append(f"{human(lost)} of the card couldn't be read.")
        for k in WORDS:
            rows = [r for r in self.state["results"] if r["status"] == k]
            if rows:
                lines += ["", WORDS[k]]
                for r in rows:
                    lines.append(f"  {r['name']}  {human(r['size'])}" + (f"  {r['detail']}" if r["detail"] else ""))
        lines += ["", "Identical: the same checksum as the original.",
                  "Good: every frame is there and plays without an error. Small damage can still hide,",
                  "above all in the sound, so watch what matters most.",
                  "Rebuilt: its index was lost and h265er made a new one. It plays without an error, but this",
                  "is experimental, so watch it.",
                  "Partial: the good stretches are in Videos, the whole damaged clip is in Videos/Damaged.", "",
                  "Other kinds of files: PhotoRec can search the copy of the card for them:",
                  f"  photorec '{self.image_path()}'"]
        path = self.folder / "Report.txt"
        tmp = self.folder / "Report.txt.new"
        with open_own(tmp, "w") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, path)
        return path


def _pwrite(fd, data, at):
    view = memoryview(data)
    while view:
        n = os.pwrite(fd, view, at)
        view, at = view[n:], at + n


def _fstype(path) -> str:
    import subprocess
    r = subprocess.run(["findmnt", "-no", "FSTYPE", "--target", str(path)], capture_output=True, text=True)
    return r.stdout.strip()


def _glitches(raw: bytes, keys=()) -> list[int]:
    """Numbers of pictures where an area jumps away and then right back.

    That is what silent damage looks like: garbage appears in one picture, and is healed by the
    next full one (keys) or by the next picture. A jump only counts if it is far bigger than
    what this area does in the rest of the clip. A camera flash looks alike, so this is only
    ever a hint to have a look, never a reason to leave something out.
    """
    size = GLANCE[0] * GLANCE[1] * 3
    pics = [raw[i:i + size] for i in range(0, len(raw) - size + 1, size)]
    if len(pics) < 8:
        return []
    step = max(1, len(pics) // 1500)
    usual = [sorted(abs(b - a) for a, b in zip(x[::step], y[::step]))
             for x, y in ((p[:-1], p[1:]) for p in (raw[k::size] for k in range(size)))]
    limit = [max(JUMP, 3 * u[int(len(u) * .95)]) for u in usual]
    keys, out = sorted(keys), []
    for n in range(1, len(pics) - 1):
        old, new = pics[n - 1], pics[n]
        if old == new:
            continue
        away = [k for k in range(size) if abs(new[k] - old[k]) > limit[k]]
        if not away:
            continue
        i = bisect_right(keys, n)
        for back in {n + 1, keys[i] if i < len(keys) else n + 1}:
            if back < len(pics):
                here, before = pics[back], pics[back - 1]
                if any(abs(here[k] - before[k]) > limit[k] * .7 and abs(here[k] - old[k]) < JUMP * .7
                       for k in away):
                    out.append(n)
                    break
    return out


def _new_front(length: int) -> bytes:
    """The first bytes of a rebuilt file, FRONT of them, for this much media."""
    return struct.pack(">I4s4sI4s", 20, b"ftyp", b"qt  ", 512, b"qt  ") + struct.pack(">I4sQ", 1, b"mdat", length + 16)


def _id(patterns) -> str:
    return hashlib.sha256(json.dumps(patterns, sort_keys=True).encode()).hexdigest()[:16]


def _upper(s: str) -> str:
    return s[:1].upper() + s[1:]


def _clock(s) -> str:
    if s < 60:
        return f"{s:.1f} s"
    s = int(s + .5)
    return f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60}:{s % 60:02}"


def _mark(s) -> str:
    s = int(s + .5)
    return (f"{s // 3600}h" if s >= 3600 else "") + (f"{s // 60 % 60}m" if s >= 60 else "") + f"{s % 60}s"


def _which(parts, total) -> str:
    """Exactly what was saved: "last 1:23 of 4:53"."""
    if not parts:
        return ""
    saved, end = sum(b - a for _, a, b in parts), _clock(total)
    if len(parts) > 1:
        return f"{len(parts)} parts, {_clock(saved)} of {end}"
    _, a, b = parts[0]
    if a < .1 and total - b < .1:
        return f"{_clock(saved)} of {end}"
    where = "first " if a < .1 else "last " if total - b < .1 else ""
    return f"{where}{_clock(saved)} of {end}" + ("" if where else f", from {_clock(a)} on")


def expected_from(project) -> list[dict]:
    """Originals the converter knew. "gone" marks those that aren't where they should be."""
    out = []
    for rel, rec in project.state["files"].items():
        gone = not project.src(rel).exists() and not project.held(rel).exists()
        out.append({"name": Path(rel).name, "size": rec["src_size"], "sha256": rec.get("src_sha256"),
                    "seconds": rec.get("duration", 0), "gone": gone})
    return out


def read_old_log(path) -> list[dict]:
    """Names and sizes from the log of the old h265_batch.sh. It rounded down to whole MB, so
    these only help with names, not with proof."""
    out = {}
    for line in Path(path).read_text("utf-8", "replace").splitlines():
        m = re.search(r"OK:\s+(.+?) → .+? \| (\d+) MB → ", line)
        if m:
            out[m[1]] = {"name": m[1], "size": int(m[2]) << 20, "sha256": None, "gone": True}
    return list(out.values())


def easier_ways() -> list[dict]:
    """Deleted videos often still sit in a Trash folder. Much better than any rescue."""
    places, seen, out = [Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "Trash/files"], set(), []
    for d in card.lsblk():
        for p in card.family(d):
            for m in p.get("mountpoints") or []:
                if m and m != "[SWAP]":
                    places += [Path(m) / f".Trash-{os.getuid()}/files", Path(m) / f".Trash/{os.getuid()}/files",
                               Path(m) / "$RECYCLE.BIN"]
    for place in places:
        try:
            if not place.is_dir() or place.resolve() in seen:
                continue
            seen.add(place.resolve())
            n = size = 0
            for base, _, names in os.walk(place):
                for name in names:
                    if Path(name).suffix.lower() in MP4_LIKE | OTHER_VIDEO - {".ts"} \
                            and Path(name).suffix.lower() != ".dat" and not name.startswith("$I"):
                        n += 1
                        size += os.lstat(os.path.join(base, name)).st_size
        except OSError:
            continue
        if n:
            out.append({"folder": str(place), "count": n, "size": size})
    return out


# ---------------------------------------------------------------- terminal

def main(argv=None) -> int:
    import argparse
    import signal
    import sys

    from core import Stop, human_time, missing_tools
    ap = argparse.ArgumentParser(
        prog="h265er rescue", description="Brings back deleted videos from a card, USB drive or disk. "
        "The card is only read. Without a source, it lists the drives.",
        epilog="Stop with Ctrl+C at any time. To carry on, give the rescue folder as the source.")
    ap.add_argument("source", nargs="?", help="a drive (/dev/sdX), a card image, or an earlier rescue folder")
    ap.add_argument("--to", metavar="FOLDER", help="where the rescue folder goes. Not on the same drive")
    ap.add_argument("--sample", nargs="+", metavar="CLIP", help="healthy clips from the same camera")
    ap.add_argument("--camera", metavar="NAME", help="a camera saved earlier")
    ap.add_argument("--save-camera", metavar="NAME", help="save what the sample showed, for next time")
    ap.add_argument("--converted", nargs="+", metavar="FOLDER", help="folders with converted copies. "
                    "Their sound is used where a picture is lost, even if they are broken")
    ap.add_argument("--was-in", metavar="FOLDER", help="the folder the videos were converted in with h265er. "
                    "Gives names, sizes and checksums")
    ap.add_argument("--old-log", metavar="FILE", help="the log of the old h265_batch.sh. Gives names")
    ap.add_argument("--photos", action="store_true", help="also bring back photos and sound files")
    ap.add_argument("--all", action="store_true", help="also videos that weren't deleted")
    ap.add_argument("--second", metavar="FOLDER", help="then copy everything to another drive too")
    ap.add_argument("--yes", action="store_true", help="don't ask")
    a = ap.parse_args(argv)
    if missing_tools():
        print("Missing: " + ", ".join(missing_tools()))
        return 1
    if not a.source:
        for d in card.drives():
            print(f"{d['path']:14} {human(d['size']):>8}  {d['name']}  {', '.join(d['labels'])}"
                  + (f"  ({d['why']})" if d["why"] else ""))
        for t in easier_ways():
            print(f"\nLook here first: {t['count']} deleted videos are still in the Trash: {t['folder']}")
        return 0
    tty, r = sys.stdout.isatty(), None

    def emit(kind, **d):
        if kind == "log":
            print(("\r\033[K" if tty else "") + printable(d["text"]), flush=True)
        elif kind == "progress" and tty:
            left = f" | {human_time(d['left'])} left" if d.get("left") else ""
            pct = f" {d['overall'] * 100:.0f}%" if "overall" in d else ""
            print(f"\r\033[K{d['stage']} {printable(d['rel'])}{pct}{left}"[:shutil.get_terminal_size().columns - 1],
                  end="", flush=True)
    try:
        camera = None
        if a.sample:
            camera = sample.learn(a.sample)
            for w in camera["warnings"]:
                print("Careful: " + w)
            print(f"Sample: {camera['name']}, " + "; ".join(sample.words(k) for k in camera["kinds"]))
            if a.save_camera:
                print(f"Saved: {sample.keep(camera, a.save_camera)}")
        elif a.camera:
            camera = next((c for c in sample.saved() if c["name"].casefold() == a.camera.casefold()), None)
            if not camera:
                raise Problem("No saved camera has that name. There are: "
                              + (", ".join(c["name"] for c in sample.saved()) or "none"))
        expected = expected_from(Project(a.was_in)) if a.was_in else []
        if a.old_log:
            expected += read_old_log(a.old_log)
        path, drive = Path(a.source).resolve(), None
        if path.is_dir():
            if not is_rescue(path):
                raise Problem("That folder isn't an earlier rescue.")
            r = Rescue(path, emit)
            if not r.state["copy"]["complete"]:
                fits = [d for d in card.drives() if d["size"] == r.state["source"]["size"] and not d["why"]]
                drive = next((d for d in fits if d["path"] == r.state["source"]["path"]), fits[0] if fits else None)
        else:
            if not a.to:
                raise Problem("Say where the rescued videos should go: --to FOLDER")
            if path.is_file():
                source = {"kind": "image", "path": str(path)}
            else:
                drive = next((d for d in card.drives(("disk", "loop")) if d["path"] == str(path)), None)
                if not drive:
                    raise Problem(f"{path} isn't a whole drive. Run 'h265er rescue' to see them.")
                if drive["why"]:
                    raise Problem(f"{drive['why']}. Start another system from USB to rescue this drive.")
                source = {"kind": "card", "path": drive["path"], "size": drive["size"], "name": drive["name"]}
                print(f"{drive['name']}, {human(drive['size'])}, {', '.join(drive['labels'])}. It will be read, "
                      "never written to." + (" It hangs on a USB hub: plug it straight into the computer "
                                             "if you can." if drive["hub"] else ""))
                try:
                    if not a.yes and input("Is this the right drive? [y/N] ").strip().lower() != "y":
                        return 0
                except (EOFError, KeyboardInterrupt):
                    return 0
            r = Rescue.start(new_folder(a.to), source, emit)
        for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(s, lambda *_: r.stop())
        n = r.run(drive, expected, a.photos, a.all, a.converted, camera)
        print("\n" + (", ".join(f"{k} {WORDS[w].lower()}" for w, k in n.items() if k) or "Nothing found"))
        print(f"In {r.folder / VIDEOS}. What happened to each one: {r.folder / 'Report.txt'}")
        if a.second:
            s = r.second_copy(a.second)
            print(f"Second copy: {s['files']} files in {s['folder']}, compared byte by byte")
        return 0 if any(n[k] for k in SAVED) else 1
    except Stop:
        print(f"\nStopped. To carry on: h265er rescue '{r.folder}'")
        return 130
    except (Problem, OSError) as e:
        print(f"\n{e}")
        return 1
