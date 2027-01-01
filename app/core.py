#!/usr/bin/env python3
"""h265er: the engine behind the window and the terminal command.

The rule everything here is built around: h265er never deletes an original.

  * convert  writes new files into "_h265 new" inside your folder.
  * swap     (separate, only when you ask) MOVES originals into "_h265 old" and
             puts the new files in their place. "undo" reverses it.
  * Deleting "_h265 old" is left to you, in your file manager.

The only deletion in this file is discard_own_file(), which refuses any path that
isn't h265er's own unfinished output. tests/test_core.py checks that it stays so.

Python 3.10+, standard library only. Needs ffmpeg/ffprobe 5.1+.
"""

from __future__ import annotations

import argparse
import array
import ctypes
import errno
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from statistics import median

VERSION = "6.2"
CONVERTED = "_h265 new"
ORIGINALS = "_h265 old"
# Names used by version 5. A folder that already has them keeps them.
CONVERTED_V5 = "_h265 converted"
ORIGINALS_V5 = "_h265 originals"
OWN_FOLDERS = {CONVERTED, ORIGINALS, CONVERTED_V5, ORIGINALS_V5}
PART_SUFFIX = ".h265part.mp4"
VIDEO_EXTS = {".mp4", ".mov"}
GPU, CPU = "hevc_vaapi", "libx265"
STATUS_WORD = {"pending": "Waiting", "working": "Working", "verified": "Good", "failed": "Failed",
               "replaced": "Swapped", "skipped": "Skipped", "hevc": "H.265", "attention": "Needs you"}
ENCODER_LABEL = {GPU: "GPU", CPU: "CPU"}

# --- Check limits. Every single frame and every second of sound has to pass. ---
# Both pictures are averaged down to 96x54 tiles and compared tile by tile (0-255).
# Averaging first cancels out film grain, so the limits can be tight enough to catch
# a small smear, or a dark scene that turned black.
TILE_LUMA_MAX = 8
TILE_CHROMA_MAX = 8
# Similarity of the whole frame, 1.0 = identical. Heavy grain alone brings a good
# encode down to about 0.80, so this limit is only for obvious garbage...
SSIM_MIN = 0.70
# ...and a sudden dip only counts when the tiles are off as well.
SSIM_DROP = 0.08
TILE_SUSPICIOUS = 4
# How far a frame may move in time, in seconds.
TIMING_MAX = 0.03
# The difference between old and new sound has to be this much quieter than the
# sound itself (dB), unless it is below SOUND_FLOOR and so inaudible.
SOUND_MARGIN = 6
SUBWOOFER_MARGIN = 2
SOUND_FLOOR = -50
SOUND_MASKED = 36
# The treble of old and new may differ by this much in loudness (dB).
TREBLE_MARGIN = 12

SAMPLE_SECONDS = 8
SPACE_RESERVE = 1 << 30
MIN_SAVING = 0.05            # below 5% saved, converting isn't worth the quality loss
MAX_FAILURES_IN_A_ROW = 2
STALL_SECONDS = 15 * 60      # an encoder with no progress for this long has hung


class Stop(Exception):
    """The user asked to stop."""


class Problem(Exception):
    """Something the user needs to know about, in plain words."""


@dataclass
class Settings:
    encoder: str = GPU
    qp: int = 18
    crf: int = 18
    preset: str = "medium"
    audio_bitrate: str = "192k"
    vaapi_device: str = os.environ.get("VAAPI_DEVICE", "/dev/dri/renderD128")
    minutes: int = 0         # 0 = no limit
    temp_halt: int = 58
    temp_resume: int = 53
    retry_failed: bool = False


@dataclass
class Item:
    rel: str
    size: int = 0
    duration: float = 0.0
    status: str = "pending"  # pending verified failed replaced skipped hevc attention
    detail: str = ""
    record: dict = field(default_factory=dict)


# ---------------------------------------------------------------- small helpers

def in_words(e: Exception) -> str:
    if isinstance(e, OSError):
        if e.errno == errno.EXDEV:
            return "the two folders are on different drives"
        return e.strerror or str(e)
    return str(e)


def human(n: float) -> str:
    if n >= 1e9:
        return f"{n / 1e9:.1f} GB"
    return f"{n / 1e6:.0f} MB" if n >= 9.95e6 else f"{max(n, 1e5) / 1e6:.1f} MB"


def human_time(seconds: float) -> str:
    m = max(1, round(seconds / 60))
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60} min"


def printable(text: str) -> str:
    """For the terminal and the log: a file name must not be able to move the cursor, start a
    new line or turn the text around."""
    return re.sub("[\0-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", "?", text)


def open_own(path: Path, mode: str):
    """Open one of h265er's own files for writing. Never through a link: a folder from someone
    else could hold one that points at a file of yours."""
    flags = os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        fd = os.open(path, flags | (os.O_APPEND if "a" in mode else 0), 0o644)
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.ENXIO, errno.EISDIR):
            raise Problem(f"'{path}' isn't a normal file. Nothing was changed.")
        raise
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise Problem(f"'{path}' isn't a normal file. Nothing was changed.")
    if "w" in mode:
        os.ftruncate(fd, 0)
    return open(fd, mode, encoding=None if "b" in mode else "utf-8")


def fsync_path(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    except OSError:
        pass                 # some filesystems can't fsync a directory
    finally:
        os.close(fd)


def drop_cache(path: Path) -> None:
    """Make the next read come from the disk, not from RAM.

    Without this, a check right after writing would only prove that the copy in
    memory is good.
    """
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    except OSError:
        pass
    finally:
        os.close(fd)


def rename_new(src: Path, dst: Path) -> None:
    """Rename, with the kernel itself refusing if dst exists.

    A rename never copies: it moves the whole file or fails and changes nothing.
    """
    RENAME_NOREPLACE, AT_FDCWD = 1, -100
    try:
        renameat2 = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError:
        renameat2 = None     # very old C library
    if renameat2:
        if renameat2(AT_FDCWD, os.fsencode(src), AT_FDCWD, os.fsencode(dst), RENAME_NOREPLACE) == 0:
            return
        e = ctypes.get_errno()
        if e not in (errno.EINVAL, errno.ENOSYS):
            raise OSError(e, os.strerror(e), str(src))
    # This filesystem can't do it in one step (NFS, NTFS through ntfs-3g). Look again right
    # before: only a file that another program creates in this very instant could be missed.
    if os.path.lexists(dst):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(dst))
    os.rename(src, dst)


def move_no_overwrite(src: Path, dst: Path) -> None:
    if os.path.lexists(dst):
        raise Problem(f"'{dst}' already exists, so nothing was moved")
    dst.parent.mkdir(parents=True, exist_ok=True)
    rename_new(src, dst)
    fsync_path(dst.parent)
    fsync_path(src.parent)


def discard_own_file(path: Path, converted_dir: Path) -> None:
    """The only deletion in the program. Limited to unfinished *.h265part.mp4
    files inside "_h265 converted"."""
    real = path.resolve()
    if (converted_dir.name not in (CONVERTED, CONVERTED_V5)
            or converted_dir.resolve() not in real.parents
            or path.is_symlink()
            or not real.name.endswith(PART_SUFFIX)):
        raise AssertionError(f"refusing to delete {path}")
    if real.exists():
        os.unlink(real)


# ---------------------------------------------------------------- ffprobe

def probe(path: Path) -> dict:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-of", "json", "-show_streams", "-show_format",
         str(path)], capture_output=True, text=True, errors="replace")
    try:
        info = json.loads(r.stdout or "{}")
    except json.JSONDecodeError:
        info = {}
    if r.returncode or not info.get("streams"):
        raise Problem("can't be read: " + (r.stderr.strip().splitlines() or ["unknown error"])[-1])
    return info


def video_stream(info: dict) -> dict | None:
    for s in info["streams"]:
        if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic"):
            return s
    return None


def audio_streams(info: dict) -> list[dict]:
    return [s for s in info["streams"] if s.get("codec_type") == "audio"]


def as_float(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def frame_rate(stream: dict) -> float:
    for key in ("r_frame_rate", "avg_frame_rate"):
        a, _, b = str(stream.get(key, "")).partition("/")
        fps = as_float(a) / (as_float(b, 1) or 1)
        if 1 <= fps <= 1000:
            return fps
    return 25.0


def why_not_convert(info: dict) -> str:
    """A reason to leave this file alone, or "" if it is safe to convert.

    Converting would silently lose something in each of these cases.
    """
    v = video_stream(info)
    if v is None:
        return "no video in this file"
    videos = [s for s in info["streams"] if s.get("codec_type") == "video"
              and not s.get("disposition", {}).get("attached_pic")]
    if len(videos) > 1:
        return "has more than one video track"
    if v.get("codec_name") in ("av1", "vp9", "vvc"):
        return f"already in an efficient format ({v['codec_name']})"
    if v.get("color_transfer") in ("smpte2084", "arib-std-b67"):
        return "HDR, which would be lost"
    if any(s.get("codec_type") == "subtitle" for s in info["streams"]):
        return "has subtitles, which would be lost"
    if v.get("pix_fmt") not in ("yuv420p", "yuvj420p", "nv12"):
        return f"10-bit, HDR or special colour ({v.get('pix_fmt')}), which would be lost"
    if v.get("field_order", "progressive") not in ("progressive", "unknown"):
        return "interlaced video"
    if as_float(info.get("format", {}).get("duration")) <= 0:
        return "length can't be read"
    return ""


def shape(stream: dict) -> float:
    """Pixel shape: 1.0 for square pixels, which is also what "not set" means."""
    a, _, b = str(stream.get("sample_aspect_ratio", "1:1")).partition(":")
    return as_float(a) / as_float(b) if as_float(a) and as_float(b) else 1.0


def not_kept(old: dict, new: dict) -> str:
    """What the new file doesn't carry over, so the user can decide."""
    lost = []
    if any(s.get("codec_type") == "data" and s.get("codec_tag_string") != "tmcd"
           for s in old["streams"]):
        lost.append("a sensor or data track")
    tags = lambda info: {k.lower(): v for k, v in info.get("format", {}).get("tags", {}).items()}
    o, n = tags(old), tags(new)
    if any("location" in k for k in o) and not any("location" in k for k in n):
        lost.append("the location")
    if "creation_time" in o and "creation_time" not in n:
        lost.append("the recording date inside the file")
    return ", ".join(lost)


# ---------------------------------------------------------------- drive health

def drive_for(folder: Path) -> str | None:
    """Physical disk under a folder, e.g. /dev/sda."""
    try:
        src = subprocess.run(["findmnt", "-nvo", "SOURCE", "--target", str(folder)],
                             capture_output=True, text=True).stdout.split("\n")[0].strip()
        rows = subprocess.run(["lsblk", "-nrso", "NAME,TYPE", src],
                              capture_output=True, text=True).stdout.split("\n")
    except (OSError, IndexError):
        return None
    for row in rows:
        parts = row.split()
        if len(parts) == 2 and parts[1] == "disk":
            return "/dev/" + parts[0]
    return None


def read_smart(device: str | None) -> dict | None:
    """{'temp': int|None, 'bad': [reasons]}, or None if it can't be read."""
    if not device or not shutil.which("smartctl"):
        return None
    cmd = ["smartctl", "-A", "-H", "-j", device]
    if os.geteuid() != 0:
        cmd = ["sudo", "-n"] + cmd       # -n: fail instead of asking for a password
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        data = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    if "temperature" not in data and "ata_smart_attributes" not in data \
            and "nvme_smart_health_information_log" not in data:
        return None
    bad = []
    names = {5: "reallocated", 197: "unstable", 198: "unreadable"}
    for a in data.get("ata_smart_attributes", {}).get("table", []):
        raw = a.get("raw", {}).get("value", 0)
        if a.get("id") in names and raw:
            bad.append(f"{raw} {names[a['id']]} sectors")
    nvme = data.get("nvme_smart_health_information_log", {})
    if nvme.get("media_errors"):
        bad.append(f"{nvme['media_errors']} media errors")
    if nvme.get("critical_warning"):
        bad.append("the drive reports a critical warning")
    if data.get("smart_status", {}).get("passed") is False:
        bad.append("the drive's own health test failed")
    return {"temp": data.get("temperature", {}).get("current"), "bad": bad}


def keep_awake() -> subprocess.Popen | None:
    """Keep the computer from going to sleep until the returned process is ended."""
    if not (shutil.which("systemd-inhibit") and shutil.which("setpriv")):
        return None
    try:
        return subprocess.Popen(
            ["setpriv", "--pdeathsig", "TERM", "systemd-inhibit", "--what=sleep:idle",
             "--who=H.265 Converter", "--why=Converting videos", "sleep", "infinity"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
    except OSError:
        return None


# ---------------------------------------------------------------- jobs

class Job:
    """Anything the window can pause and stop. Runs ffmpeg with a watchdog."""

    def __init__(self, emit=None):
        self.emit = emit or (lambda kind, **data: None)
        self._proc: subprocess.Popen | None = None
        # Reentrant: Ctrl+C can call stop() while this very thread is starting ffmpeg.
        self._proc_lock = threading.RLock()
        self._pauses: set[str] = set()
        self._stop = threading.Event()

    def checkpoint(self) -> None:
        """For loops in Python: waits while paused, raises Stop when stopped."""
        while self._pauses and not self._stop.is_set():
            time.sleep(0.1)
        if self._stop.is_set():
            raise Stop

    def pause(self, why: str = "user") -> None:
        with self._proc_lock:
            self._pauses.add(why)
            if self._proc and self._proc.poll() is None:
                self._proc.send_signal(signal.SIGSTOP)

    def resume(self, why: str = "user") -> None:
        with self._proc_lock:
            self._pauses.discard(why)
            if not self._pauses and self._proc and self._proc.poll() is None:
                self._proc.send_signal(signal.SIGCONT)

    def stop(self) -> None:
        self._stop.set()
        with self._proc_lock:
            if self._proc and self._proc.poll() is None:
                # kill, not terminate: ffmpeg would first finish its queue, which can
                # take minutes, and the unfinished copy is thrown away anyway.
                self._proc.kill()

    def _ffmpeg(self, args: list[str], on_time=None, cwd=None,
                too_big=None) -> tuple[int, list[str], int]:
        """Returns (exit code, log lines, frames written).

        too_big: (file, bytes). Gives up as soon as the file is larger than that.
        """
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "level+info",
               "-progress", "pipe:1"] + args
        if shutil.which("nice"):
            cmd = ["nice", "-n", "19"] + cmd
        if shutil.which("ionice"):
            cmd = ["ionice", "-c", "3"] + cmd
        if shutil.which("setpriv"):
            # If this program is killed, ffmpeg must not keep writing on its own.
            cmd = ["setpriv", "--pdeathsig", "KILL"] + cmd
        if self._stop.is_set():
            raise Stop
        with self._proc_lock:
            p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True, errors="replace", cwd=cwd,
                                 # so that Ctrl+C reaches only us, and we stop it properly
                                 start_new_session=True)
            self._proc = p
            if self._stop.is_set():      # stop() came while it was starting
                p.kill()
            if self._pauses:
                p.send_signal(signal.SIGSTOP)
        # Keep the start and end of the log, and every error up to a sane number.
        head, tail, errors = [], deque(maxlen=200), []

        def read_log():
            for line in p.stderr:
                line = line.rstrip()
                if len(head) < 300:
                    head.append(line)
                else:
                    tail.append(line)
                if is_error(line) and len(errors) < 200:
                    errors.append(line)

        reader = threading.Thread(target=read_log, daemon=True)
        reader.start()
        ended = threading.Event()
        gave_up: list[Problem] = []
        position = [None]

        def watch():
            last, since = None, time.monotonic()
            while not ended.wait(1):
                if too_big and too_big[0].exists() and too_big[0].stat().st_size > too_big[1]:
                    gave_up.append(NoSaving())
                elif self._pauses or position[0] != last:
                    last, since = position[0], time.monotonic()
                elif time.monotonic() - since > STALL_SECONDS:
                    gave_up.append(Problem(f"no progress for {STALL_SECONDS // 60} minutes, "
                                           f"so it was stopped"))
                if gave_up:
                    p.kill()
                    return
        threading.Thread(target=watch, daemon=True).start()
        frames = 0
        for line in p.stdout:
            key, _, value = line.strip().partition("=")
            if key in ("frame", "out_time_us", "total_size"):
                position[0] = (position[0] or {}) | {key: value}
            if key == "frame" and value.strip().isdigit():
                frames = int(value)
            elif key == "out_time_us" and on_time and value.lstrip("-").isdigit():
                on_time(max(0, int(value)) / 1e6)
        p.wait()
        ended.set()
        reader.join()
        p.stdout.close()
        p.stderr.close()
        with self._proc_lock:
            self._proc = None
        if self._stop.is_set():
            raise Stop
        if gave_up:
            raise gave_up[0]
        lines = head + list(tail)
        seen = set(lines)
        return p.returncode, lines + [e for e in errors if e not in seen], frames


# ---------------------------------------------------------------- the project

class Project(Job):
    """One folder of videos."""

    def __init__(self, folder: str | Path, emit=None):
        self.root = Path(folder).expanduser().resolve()
        if not self.root.is_dir():
            raise Problem(f"'{self.root}' isn't a folder")
        if OWN_FOLDERS & set(self.root.parts):
            raise Problem("That's one of h265er's own folders. Pick the one above it.")
        v5 = any((self.root / n).exists() for n in (CONVERTED_V5, ORIGINALS_V5))
        self.converted = self.root / (CONVERTED_V5 if v5 else CONVERTED)
        self.originals = self.root / (ORIGINALS_V5 if v5 else ORIGINALS)
        for own in (self.converted, self.originals):
            if own.is_symlink():
                raise Problem(f"'{own}' is a link to another place. Remove the link first.")
        self.state_path = self.converted / "state.json"
        self.log_path = self.converted / "h265.log"
        super().__init__(emit)
        self.items: dict[str, Item] = {}
        self._lock_file = None
        self.state = self._load_state()

    # --- state and log

    def _load_state(self) -> dict:
        if not self.state_path.exists():
            return {"version": 1, "files": {}}
        try:
            state = json.loads(self.state_path.read_text("utf-8"))
            for rel, rec in state["files"].items():
                if not self._plain(rel):
                    raise ValueError("it names a file outside this folder")
                rec["src_size"] + rec["src_mtime_ns"]
                if rec["status"] in ("verified", "replaced", "replacing"):
                    rec["out_size"] + len(rec["sha256"])
            return state
        except (ValueError, KeyError, AttributeError, TypeError, OSError, RecursionError) as e:
            raise Problem(f"Can't read '{self.state_path}' ({e}). Nothing was changed. "
                          f"Rename that file to start over; your videos aren't affected.")

    def _save_state(self) -> None:
        tmp = self.state_path.with_name("state.json.new")
        with open_own(tmp, "w") as f:
            json.dump(self.state, f, indent=1, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.state_path)
        fsync_path(self.converted)

    def log(self, message: str) -> None:
        line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {printable(message)}"
        if self.converted.is_dir():
            with open_own(self.log_path, "a") as f:
                f.write(line + "\n")
        self.emit("log", text=line)

    def _lock(self) -> None:
        self.converted.mkdir(exist_ok=True)
        for own in (self.state_path, self.state_path.with_name("state.json.new"), self.log_path):
            if own.is_symlink():             # said now, not halfway through a job
                raise Problem(f"'{own}' isn't a normal file. Nothing was changed.")
        # Python files aren't inherited by child processes, so unlike the old
        # script a leftover "sleep" can't keep this lock held.
        self._lock_file = open_own(self.converted / ".lock", "w")
        try:
            fcntl.flock(self._lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._lock_file.close()
            self._lock_file = None
            raise Problem("h265er is already working on this folder.")
        try:
            self.state = self._load_state()   # another copy may have changed it
            self._finish_interrupted_work()
        except BaseException:
            self._unlock()
            raise

    def _unlock(self) -> None:
        if self._lock_file:
            self._lock_file.close()
            self._lock_file = None

    # --- paths

    @staticmethod
    def _plain(rel: str) -> bool:
        """Is this a name that scan() could have written down? state.json is only a file, and it
        may come with a folder from someone else."""
        p = PurePosixPath(rel)
        return bool(p.parts) and str(p) == rel and not p.is_absolute() and ".." not in p.parts \
            and "\0" not in rel and p.parts[0] not in OWN_FOLDERS and p.suffix.lower() in VIDEO_EXTS

    def _at_home(self, *paths: Path) -> None:
        """No folder on the way to these may be a link that leads somewhere else."""
        for path in paths:
            if path.parent.resolve() != path.parent:
                raise Problem(f"'{path.parent}' is, or lies behind, a link to another place")

    def src(self, rel: str) -> Path:
        return self.root / rel

    def out(self, rel: str) -> Path:
        return self.converted / Path(rel).with_suffix(".mp4")

    def part(self, rel: str) -> Path:
        return self.converted / Path(rel).with_suffix(PART_SUFFIX)

    def place(self, rel: str) -> Path:
        """Where the converted file goes when it replaces the original."""
        p = self.src(rel)
        # x.mp4 / x.MP4 keep their exact name.
        return p if p.suffix.lower() == ".mp4" else p.with_suffix(".mp4")

    def held(self, rel: str) -> Path:
        return self.originals / rel

    def preview(self, rel: str) -> Path:
        return self.converted / ".previews" / (hashlib.sha1(rel.encode()).hexdigest()[:16] + ".jpg")

    # --- crash recovery

    def _finish_interrupted_work(self) -> None:
        changed = False
        for rel, rec in self.state["files"].items():
            if rec["status"] == "verified" and self.part(rel).parent.resolve() == self.part(rel).parent \
                    and not self.out(rel).exists() and not self.part(rel).is_symlink() \
                    and self.part(rel).exists() \
                    and self.part(rel).stat().st_size == rec["out_size"]:
                # Power went between "passed" and the rename. The checksum is
                # tested again before this file can replace anything.
                move_no_overwrite(self.part(rel), self.out(rel))
            if rec["status"] == "replacing":
                # Power went in the middle of a move: put it back as it was. If that
                # isn't possible, leave everything and tell the user about this file,
                # without blocking the others.
                try:
                    self._move_back(rel)
                    rec["status"] = "verified"
                except (Problem, OSError) as e:
                    rec["status"] = "attention"
                    rec["detail"] = (f"a swap was interrupted and couldn't be reversed ({e}). "
                                     f"Look for the original here and in {self.originals.name}")
                    self.log(f"NEEDS ATTENTION  {rel}: {rec['detail']}")
                changed = True
        if changed:
            self._save_state()
        for leftover in self.converted.rglob("*" + PART_SUFFIX):
            if leftover.is_symlink() or leftover.parent.resolve() != leftover.parent:
                continue                     # not made by h265er
            discard_own_file(leftover, self.converted)
            self.log(f"Cleared an unfinished conversion: {leftover.name}")

    # --- scanning

    def _walk(self, include_own=False):
        for base, dirs, files in os.walk(self.root):
            if not include_own:
                dirs[:] = [d for d in dirs if d not in OWN_FOLDERS]
            dirs[:] = sorted(d for d in dirs if not d.startswith(".Trash"))
            for name in sorted(files):
                if Path(name).suffix.lower() in VIDEO_EXTS \
                        and not name.startswith("._") \
                        and not name.lower().endswith(PART_SUFFIX):
                    yield Path(base) / name

    def scan(self) -> list[Item]:
        """Look at the folder. Changes nothing."""
        self._stop.clear()
        items: dict[str, Item] = {}
        paths = list(self._walk())
        targets: dict[Path, int] = {}
        for p in paths:
            rel = str(p.relative_to(self.root))
            key = str(self.out(rel)).casefold()   # exFAT and NTFS ignore upper/lower case
            targets[key] = targets.get(key, 0) + 1
        for n, p in enumerate(paths, 1):
            if self._stop.is_set():
                raise Stop
            self.emit("progress", stage="Looking", rel=str(p.relative_to(self.root)), done=n, total=len(paths))
            rel = str(p.relative_to(self.root))
            it = items[rel] = Item(rel)
            rec = self.state["files"].get(rel)
            try:
                rel.encode("utf-8")
            except UnicodeEncodeError:
                it.status, it.detail = "skipped", "the file name has unreadable characters; rename it"
                items[rel.encode("utf-8", "replace").decode()] = items.pop(rel)
                it.rel = rel.encode("utf-8", "replace").decode()
                continue
            if len(os.fsencode(p.stem + PART_SUFFIX)) > 255:
                it.status, it.detail = "skipped", "the file name is too long"
                continue
            if p.is_symlink():
                it.status, it.detail = "skipped", "a link to a file somewhere else"
                continue
            try:
                it.size = p.stat().st_size
            except OSError as e:
                it.status, it.detail = "skipped", f"can't be read ({e.strerror})"
                continue
            if rec and rec["status"] == "attention":
                it.status, it.detail = "attention", rec["detail"]
                continue
            if rec and rec["status"] == "replaced":
                if self.place(rel) == p and it.size == rec["out_size"]:
                    it.status, it.record = "replaced", rec
                    it.detail = f"original is in {self.originals.name}"
                    continue
                if self.held(rel).exists():
                    # Cameras start counting again. This is a new video, not the old one.
                    it.status = "skipped"
                    it.detail = (f"a different video with a name that was already used; rename it, "
                                 f"or clear the older one from {self.originals.name}")
                    continue
                rec = None   # the old original was cleared, so the name is free again
            try:
                info = probe(p)
            except (Problem, OSError) as e:
                it.status, it.detail = "skipped", str(e)
                continue
            it.duration = as_float(info.get("format", {}).get("duration"))
            v = video_stream(info)
            if v and v.get("codec_name") == "hevc":
                it.status, it.detail = "hevc", "already H.265"
                continue
            reason = why_not_convert(info)
            if reason:
                it.status, it.detail = "skipped", reason
            elif targets[str(self.out(rel)).casefold()] > 1:
                it.status, it.detail = "skipped", "another video here has the same name"
            elif rec and not self._same_original(rel, rec):
                it.detail = "changed since it was last converted"
                if self.out(rel).exists():
                    it.status = "skipped"
                    it.detail += f"; remove the old copy from {self.converted.name} to redo it"
            elif rec and rec["status"] == "verified" and not self.out(rel).exists():
                it.detail = "the converted copy is missing, will convert again"
            elif rec and rec["status"] in ("verified", "failed", "skipped"):
                it.status, it.detail, it.record = rec["status"], rec.get("detail", ""), rec
            elif self.out(rel).exists():
                it.status = "skipped"
                it.detail = f"a file with this name is already in {self.converted.name}"
        # Originals that were replaced and had a different name (x.MOV -> x.mp4)
        for rel, rec in self.state["files"].items():
            if rec["status"] == "replaced" and rel not in items and self.held(rel).exists():
                items[rel] = Item(rel, rec["src_size"], rec.get("duration", 0), "replaced",
                                  f"original is in {self.originals.name}", rec)
            elif rec["status"] == "attention" and rel not in items:
                items[rel] = Item(rel, rec["src_size"], 0, "attention", rec["detail"], rec)
        # x.mp4 that came from x.MOV would otherwise also be listed as "already H.265"
        for rel, it in list(items.items()):
            if it.status == "replaced":
                twin = str(self.place(rel).relative_to(self.root))
                if twin != rel:
                    items.pop(twin, None)
        self.items = items
        return list(items.values())

    def _same_original(self, rel: str, rec: dict) -> bool:
        try:
            st = self.src(rel).stat()
        except OSError:
            return False
        return st.st_size == rec["src_size"] and st.st_mtime_ns == rec["src_mtime_ns"]

    def pending(self, s: Settings) -> list[Item]:
        return [i for i in self.items.values()
                if i.status == "pending" or (s.retry_failed and (
                    i.status == "failed"
                    # tried and not smaller; the other encoder may do better
                    or (i.status == "skipped" and i.record)))]

    # --- encode

    def _encode(self, src: Path, dst: Path, info: dict, s: Settings,
                cut: list[str], on_time=None) -> int:
        v = video_stream(info)
        before, enc = [], []
        # Canon files are full-range; say the conversion out loud so that every
        # ffmpeg version does the same thing with brightness.
        vf = "scale=out_range=tv,format="
        if s.encoder == GPU:
            before = ["-vaapi_device", s.vaapi_device]
            vf += "nv12,hwupload"
            enc = ["-c:v", GPU, "-qp", str(s.qp)]
        elif s.encoder == CPU:
            vf += "yuv420p"
            enc = ["-c:v", CPU, "-crf", str(s.crf), "-preset", s.preset]
        else:
            raise Problem(f"Unknown encoder '{s.encoder}'")
        colour = ["-color_range", "tv"]
        for key, flag in (("color_space", "-colorspace"), ("color_primaries", "-color_primaries"),
                          ("color_transfer", "-color_trc")):
            if v.get(key) and v[key] not in ("unknown", "reserved"):
                colour += [flag, v[key]]
        if not self.converted.is_dir():
            # Never recreate it here: after an unplugged drive, this path is just an
            # empty mount point on the system disk.
            raise Problem("the folder is gone")
        self._at_home(dst)
        if dst.is_symlink():
            raise Problem(f"'{dst}' is a link to another place")
        dst.parent.mkdir(parents=True, exist_ok=True)
        discard_own_file(dst, self.converted)
        limit = None if cut else (dst, src.stat().st_size * (1 - MIN_SAVING))
        code, lines, frames = self._ffmpeg(
            before + cut + ["-i", str(src),
                            "-map", "0:V:0", "-map", "0:a?", "-map_metadata", "0",
                            # one frame out for every frame in, so they can be compared 1:1
                            "-fps_mode", "passthrough", "-vf", vf]
            + enc + colour
            + ["-c:a", "aac", "-b:a", s.audio_bitrate,
               "-tag:v", "hvc1", "-movflags", "+faststart", "-y", str(dst)],
            on_time, too_big=limit)
        if code != 0:
            raise Problem("the encoder stopped with an error: " + first_error(lines))
        if frames <= 0:
            raise Problem("the encoder produced no frames")
        return frames

    # --- the check

    def verify(self, src: Path, dst: Path, src_info: dict, frames: int,
               cut: list[str], on_time=None, plant_fault: bool = False) -> dict:
        """Prove that dst shows the same thing as src. Raises Problem if not.

        plant_fault adds a small wrong patch and a wrong tone to dst while comparing,
        and raises Problem if the comparison doesn't notice both.
        """
        drop_cache(dst)
        info = probe(dst)
        v, sv = video_stream(info), video_stream(src_info)
        if v is None or v.get("codec_name") != "hevc":
            raise Problem("the result isn't H.265")
        stored = int(v.get("nb_frames") or 0)
        if stored != frames:
            raise Problem(f"the result holds {stored} frames, but {frames} were encoded")
        expected = int(sv.get("nb_frames") or 0)
        if not cut and expected and abs(expected - frames) > 2:
            raise Problem(f"the original lists {expected} frames, but only {frames} could be read "
                          f"from it, so the original may be damaged")
        if abs(shape(v) / shape(sv) - 1) > 0.01:
            raise Problem("the picture would be shown stretched (wrong aspect ratio)")
        for key in ("color_space", "color_primaries", "color_transfer"):
            if sv.get(key, "unknown") not in ("unknown", "reserved") and v.get(key) != sv[key]:
                raise Problem(f"the colour information differs ({key}: {v.get(key)} "
                              f"instead of {sv[key]})")
        a_out, a_src = audio_streams(info), audio_streams(src_info)
        if len(a_out) != len(a_src):
            raise Problem("a sound track is missing")
        for o, i in zip(a_out, a_src):
            if o.get("channels") != i.get("channels"):
                raise Problem(f"the sound has {o.get('channels')} channels instead of {i.get('channels')}")
        if not cut:
            for o, i in [(v, sv)] + list(zip(a_out, a_src)):
                d_o, d_i = as_float(o.get("duration")), as_float(i.get("duration"))
                if d_i and abs(d_o - d_i) > 0.5:
                    raise Problem(f"the {o['codec_type']} is {d_o:.1f} s long instead of {d_i:.1f} s")

        # /var/tmp is on disk. /tmp is RAM on Fedora, and hours of video add up.
        with tempfile.TemporaryDirectory(prefix="h265check-", dir="/var/tmp") as tmp:
            # Pair frames by number, not by time. Spacing them a little wider than the
            # real frame rate keeps two frames from rounding to the same timestamp.
            # The real times are written down first and compared separately.
            step = 1250 / frame_rate(sv)

            patch = tone = ""
            if plant_fault:
                # one black and one white square: whatever is behind them, one is wrong
                patch = "".join(f"drawbox=x=iw*{x}:y=ih*0.4:w=iw/12:h=iw/12:color={c}:t=fill,"
                                for x, c in ((0.3, "black"), (0.5, "white")))
                # far louder than any sound can be, one tone for each of the two comparisons
                tone = ",aeval='val(ch)+8*sin(2*PI*700*t)+8*sin(2*PI*8000*t)':c=same"

            def prepare(n, name):
                return (f"[{n}:V:0]{patch if n == 0 else ''}metadata=mode=add:key=t:value=1,"
                        f"metadata=mode=print:key=t:file=time-{name}.txt,"
                        f"settb=1/1000,setpts=N*{step:.3f},scale=out_range=tv,format=yuv420p,"
                        f"split=2[{name}1][{name}];[{name}]scale=96:54:flags=area[{name}2];")
            graph = (
                prepare(0, "new") + prepare(1, "old")
                + "[new1][old1]ssim=stats_file=ssim.txt[s];"
                "[new2][old2]blend=all_mode=difference,signalstats"
                # one value per file: a three-hour video has 300,000 frames
                + "".join(f",metadata=mode=print:key=lavfi.signalstats.{c}MAX:file=tile{c}.txt"
                          for c in "YUV") + "[t]")
            maps = ["-map", "[s]", "-map", "[t]"]
            for n in range(len(a_src)):
                part, outputs = sound_graph(n, fault=tone)
                graph += ";" + part
                maps += outputs
            code, lines, _ = self._ffmpeg(
                ["-i", str(dst)] + cut + ["-i", str(src), "-filter_complex", graph]
                + maps + ["-fps_mode", "passthrough", "-f", "null", "-"],
                on_time and (lambda t: on_time(t / 1.25)), cwd=tmp)
            # ffmpeg exits with 0 even when it hits broken data, so the exit code
            # alone proves nothing. Any error line at all is a failure.
            errors = [l for l in lines if is_error(l)]
            if code != 0 or errors:
                if self.check_file(dst):
                    raise Problem("the result is damaged: " + first_error(errors or lines))
                raise Problem("the original has damaged parts: " + first_error(errors or lines))
            metrics = read_metrics(Path(tmp))
            if plant_fault:
                heard = [{(kind, ch) for kind, _, ch in sound_faults(Path(tmp), n) or []} for n in range(len(a_src))]
                if len(metrics["bad"]) != frames or any(
                        len(h) != 2 * (n := int(a.get("channels") or 0)) - (n >= 6) for h, a in zip(heard, a_src)):
                    raise Problem("the check itself doesn't work with this version of ffmpeg: it "
                                  "missed a fault that was planted on purpose")
                return metrics
            had, has = (len(printed(Path(tmp) / f"time-{x}.txt", "time")) for x in ("old", "new"))
            late = compare_times(Path(tmp))
            sound_problem = ""
            for n in range(len(a_src)):
                bad = compare_sound(Path(tmp), n)
                if bad and bad[1] is not None and not metrics["bad"]:
                    # Containers round the start of the sound to a millisecond. Look for
                    # a shift too small to hear, and compare again with it.
                    files = ["-i", str(dst)] + cut + ["-i", str(src)]
                    shift = self._find_shift(files, n, bad[1], Path(tmp))
                    if shift:
                        graph, outputs = sound_graph(n, shift)
                        code, lines, _ = self._ffmpeg(
                            files + ["-filter_complex", graph] + outputs + ["-f", "null", "-"], cwd=tmp)
                        if code == 0 and not any(is_error(l) for l in lines) \
                                and compare_sound(Path(tmp), n) is None:
                            bad = None
                if bad:
                    sound_problem = bad[0]
                    break

        if had != has:
            raise Problem(f"the original has {had} frames, but the result has {has}")
        if metrics["frames"] != frames:
            raise Problem(f"only {metrics['frames']} of {frames} frames could be compared")
        if metrics["bad"]:
            n, why = metrics["bad"][0]
            raise PictureProblem(f"{len(metrics['bad'])} of {frames} frames don't match the "
                                 f"original (first: frame {n}, {why})", metrics)
        if late:
            raise Problem(late)
        if sound_problem:
            raise Problem(sound_problem)
        metrics["not_kept"] = not_kept(src_info, info)
        return metrics

    def _find_shift(self, files: list[str], track: int, second: int, tmp: Path) -> int:
        """Best shift of the old sound in samples at 48 kHz, at most 5 ms either way."""
        reach, size = 240, 4800
        graph = ";".join(f"[{i}:a:{track}]{SOUND},{LOW},aformat=channel_layouts=mono,atrim=start={second}:end={second + 1},"
                         f"aformat=sample_fmts=s16[{o}]" for i, o in ((0, "n"), (1, "o")))
        self._ffmpeg(files + ["-filter_complex", graph]
                     + ["-map", "[n]", "-f", "s16le", "-y", "new.raw",
                        "-map", "[o]", "-f", "s16le", "-y", "old.raw"], cwd=tmp)
        new, old = array.array("h"), array.array("h")
        for a, name in ((new, "new.raw"), (old, "old.raw")):
            data = (tmp / name).read_bytes()
            a.frombytes(data[:len(data) // 2 * 2])
        length = min(len(new), len(old))
        starts = range(reach, length - size - reach, size)
        if not starts:
            return 0
        at = max(starts, key=lambda p: sum(x * x for x in old[p:p + size]))   # loudest part
        piece = new[at:at + size]
        return min(range(-reach, reach + 1), key=lambda k: (
            sum((x - y) ** 2 for x, y in zip(piece, old[at - k:at - k + size])), abs(k)))

    def check_file(self, path: Path, on_time=None) -> list[str]:
        """Play a file start to finish without showing it. Returns the errors found."""
        drop_cache(path)
        code, lines, frames = self._ffmpeg(
            ["-i", str(path), "-map", "0:V?", "-map", "0:a?", "-f", "null", "-"], on_time)
        errors = [clean(l) for l in lines if is_error(l)]
        if code != 0 and not errors:
            errors = ["ffmpeg stopped with an error"]
        return errors

    def _make_preview(self, rel: str, dst: Path, duration: float, worst: float | None) -> None:
        """Original on top, converted below, at three moments."""
        times = [duration * 0.1, duration * 0.5 if worst is None else worst, duration * 0.9]
        pic = self.preview(rel)
        if pic.is_symlink() or pic.parent.resolve() != pic.parent:
            return
        pic.parent.mkdir(exist_ok=True)
        inputs, graph = [], ""
        for n, t in enumerate(times):
            t = max(0.0, min(t, duration - 0.5))
            for m, f in enumerate((self.src(rel), dst)):
                inputs += ["-ss", f"{t:.2f}", "-i", str(f)]
                graph += (f"[{n * 2 + m}:V:0]trim=end_frame=1,scale=960:540:"
                          f"force_original_aspect_ratio=decrease,pad=960:540:-1:-1,setsar=1[f{n}{m}];")
            graph += f"[f{n}0][f{n}1]vstack[c{n}];"
        graph += "[c0][c1][c2]hstack=3[o]"
        try:
            self._ffmpeg(inputs + ["-filter_complex", graph, "-map", "[o]", "-frames:v", "1",
                                   "-q:v", "3", "-update", "1", "-y", str(pic)])
        except Problem:
            pass             # a missing thumbnail must not fail a good file

    # --- sample test

    def sample_test(self, s: Settings) -> dict:
        """Convert and fully check a few short pieces of the real footage.

        Returns {'ok', 'reason', 'seconds', 'bytes', 'count'}; the last three are
        the estimate for the whole folder.
        """
        self._lock()
        try:
            return self._sample_test(s)
        finally:
            self._unlock()

    def _sample_test(self, s: Settings) -> dict:
        todo = self.pending(s)
        if not todo:
            raise Problem("Nothing to convert here.")
        picks = sorted(todo, key=lambda i: i.size)
        picks = list({i.rel: i for i in (picks[-1], picks[len(picks) // 2], picks[0])}.values())
        total = sum(i.duration for i in todo)
        took_encode = took_verify = footage = written = 0.0
        heard = False        # has the sound check been tested on a file with sound?
        tmp = self.converted / ("sample-" + s.encoder + PART_SUFFIX)
        for n, it in enumerate(picks, 1):
            self.emit("progress", stage=f"Testing {ENCODER_LABEL[s.encoder]}", rel=it.rel,
                      done=n - 1, total=len(picks))
            length = min(SAMPLE_SECONDS, it.duration)
            cut = ["-ss", f"{max(0, it.duration / 2 - length / 2):.2f}", "-t", f"{length:.2f}"]
            info = probe(self.src(it.rel))
            try:
                t0 = time.monotonic()
                frames = self._encode(self.src(it.rel), tmp, info, s, cut)
                t1 = time.monotonic()
                written += tmp.stat().st_size
                self.verify(self.src(it.rel), tmp, info, frames, cut)
                t2 = time.monotonic()
                if n == 1 or (audio_streams(info) and not heard):
                    self.verify(self.src(it.rel), tmp, info, frames, cut, plant_fault=True)
                    heard = bool(audio_streams(info))
                took_encode += t1 - t0
                took_verify += t2 - t1
                footage += length
            except Problem as e:
                self.log(f"TEST FAILED  {s.encoder} on {it.rel}: {e}")
                return {"ok": False, "reason": f"{it.rel}: {e}", "seconds": 0, "bytes": 0,
                        "count": len(todo)}
            finally:
                discard_own_file(tmp, self.converted)
        result = {"ok": True, "reason": "", "count": len(todo),
                  "seconds": total * (took_encode + took_verify) / footage,
                  "encode_x": footage / took_encode,
                  "bytes": total * written / footage}
        self.log(f"TEST OK  {s.encoder}: about {human_time(result['seconds'])} for {len(todo)} "
                 f"files, {human(sum(i.size for i in todo))} -> about {human(result['bytes'])}")
        return result

    # --- the batch

    def run(self, s: Settings, device: str | None = None, tested: bool = False) -> dict:
        """Convert everything pending. Originals are only ever read."""
        self._stop.clear()
        device = device or drive_for(self.root)
        self._lock()
        done = threading.Event()
        awake = keep_awake()
        try:
            health = read_smart(device)
            if health and health["bad"]:
                raise Problem(f"{device} shows signs of failing ({', '.join(health['bad'])}). "
                              f"Copy your videos to another drive first.")
            self.log(f"Session start: {self.root} | {ENCODER_LABEL[s.encoder]} | v{VERSION}")
            if health is None:
                self.log(f"Note: can't read the health or temperature of {device}, so there is no "
                         f"heat pause in this session.")
            else:
                threading.Thread(target=self._watch_heat, args=(device, s, done),
                                 daemon=True).start()
            if not tested:
                t = self._sample_test(s)
                if not t["ok"]:
                    raise Problem(f"The {ENCODER_LABEL[s.encoder]} test failed, so nothing was "
                                  f"converted. {t['reason']}")
            return self._run(s)
        finally:
            done.set()
            self.resume("heat")
            if awake:
                awake.terminate()
                awake.wait()
            self._unlock()

    def _watch_heat(self, device: str, s: Settings, done: threading.Event) -> None:
        hot, missed = False, 0
        while not done.wait(15):
            health = read_smart(device)
            temp = health and health["temp"]
            if temp is None:
                missed += 1
                if hot and missed == 40:          # ten minutes: don't stay paused forever
                    hot = False
                    self.resume("heat")
                    self.log("Can't read the drive temperature any more, carrying on")
                continue
            missed = 0
            self.emit("temp", value=temp, hot=hot)
            if not hot and temp >= s.temp_halt:
                hot = True
                self.pause("heat")
                self.log(f"Drive at {temp}°C, pausing until it cools to {s.temp_resume}°C")
            elif hot and temp <= s.temp_resume:
                hot = False
                self.resume("heat")
                self.log(f"Drive back at {temp}°C, carrying on")

    def _run(self, s: Settings) -> dict:
        todo = self.pending(s)
        start = time.monotonic()
        total_len = sum(i.duration for i in todo) or 1
        finished = 0.0
        count = {"verified": 0, "failed": 0, "skipped": 0}
        in_a_row = 0
        note = ""
        for n, it in enumerate(todo, 1):
            if s.minutes and time.monotonic() - start >= s.minutes * 60:
                note = f"Time limit of {s.minutes} min reached. Start again to carry on."
                break
            if in_a_row >= MAX_FAILURES_IN_A_ROW:
                note = (f"Stopped: {in_a_row} files in a row failed the check, so something is "
                        f"wrong with this encoder or drive. All originals are untouched.")
                break
            free = shutil.disk_usage(self.root).free
            if free < it.size + SPACE_RESERVE:
                note = (f"Stopped: {human(free)} free isn't enough for {it.rel}. Review what's "
                        f"done, swap it, then delete {self.originals.name} to make room.")
                break

            def progress(stage):
                def on_time(t):
                    share = min(1.0, t / it.duration) if it.duration else 0
                    here = share / 2 + (0 if stage == "Converting" else 0.5)
                    overall = (finished + it.duration * here) / total_len
                    spent = time.monotonic() - start
                    left = spent / overall - spent if overall > 0.02 else None
                    self.emit("progress", stage=stage, rel=it.rel, done=n, total=len(todo),
                              file=share, overall=overall, left=left)
                return on_time

            self.emit("file", rel=it.rel, status="working", detail="converting")
            status, detail, record = self._one(it, s, progress)
            it.status, it.detail, it.record = status, detail, record
            count[status] += 1
            in_a_row = in_a_row + 1 if status == "failed" else 0
            finished += it.duration
            self.emit("file", rel=it.rel, status=status, detail=detail)
        summary = (f"{count['verified']} good, {count['failed']} failed, {count['skipped']} skipped. "
                   f"Originals untouched.")
        self.log("Session end: " + summary + (" " + note if note else ""))
        return {**count, "note": note, "summary": summary}

    def _one(self, it: Item, s: Settings, progress) -> tuple[str, str, dict]:
        src, part, out = self.src(it.rel), self.part(it.rel), self.out(it.rel)
        try:
            st = src.stat()
        except OSError as e:
            if not self.converted.is_dir():
                raise Problem("The folder is gone. Was the drive unplugged?")
            detail = f"the original can't be read any more ({e.strerror})"
            self.log(f"FAILED  {it.rel}: {detail}")
            return "failed", detail, {}
        rec = {"src_size": st.st_size, "src_mtime_ns": st.st_mtime_ns, "duration": it.duration,
               "encoder": s.encoder, "when": time.strftime("%Y-%m-%d %H:%M:%S")}
        try:
            if out.exists():
                raise Problem(f"a file with this name is already in {self.converted.name}")
            info = probe(src)
            frames = self._encode(src, part, info, s, [], progress("Converting"))
            fps = frames / it.duration if it.duration else 25
            size = part.stat().st_size
            if size > st.st_size * (1 - MIN_SAVING):
                status, detail = "skipped", (f"wouldn't get smaller ({human(st.st_size)} -> "
                                             f"{human(size)})")
            else:
                try:
                    m = self.verify(src, part, info, frames, [], progress("Checking"))
                except PictureProblem as e:
                    self._make_preview(it.rel, part, it.duration, e.metrics["worst"] / fps)
                    raise
                # Kept so that a lost original can be recognised, and proven, by "rescue".
                rec["src_sha256"] = self._sha256(src, fresh=False)
                now = src.stat()
                if (now.st_size, now.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
                    raise Problem("the original changed while it was being converted")
                self._make_preview(it.rel, part, it.duration, m["worst"] / fps)
                os.utime(part, ns=(st.st_atime_ns, st.st_mtime_ns))
                rec.update(out_size=size, sha256=self._sha256(part), frames=frames,
                           ssim_min=m["ssim_min"], ssim_avg=m["ssim_avg"], tile_max=m["tile_max"])
                status = "verified"
                detail = (f"{human(st.st_size)} -> {human(size)}, all {frames} frames match "
                          f"(lowest {m['ssim_min']:.3f})")
                if m["not_kept"]:
                    detail += f". Not kept: {m['not_kept']}"
        except NoSaving:
            status, detail = "skipped", "wouldn't get smaller"
        except (Problem, OSError) as e:
            if not self.converted.is_dir():
                raise Problem("The folder is gone. Was the drive unplugged?")
            if isinstance(e, OSError) and e.errno in (errno.EROFS, errno.EIO):
                raise Problem(f"The drive can't be written to any more ({e.strerror}).")
            if shutil.disk_usage(self.root).free < 32 << 20:
                discard_own_file(part, self.converted)
                raise Problem(f"The drive is full. Make some room, then start again. "
                              f"{it.rel} will be converted again.")
            status, detail = "failed", str(e)
        except Stop:
            discard_own_file(part, self.converted)
            self.log(f"STOPPED  {it.rel}: unfinished copy cleared, original untouched")
            raise
        rec.update(status=status, detail=detail)
        self.state["files"][it.rel] = rec
        self._save_state()   # before the rename; see _finish_interrupted_work
        if status == "verified":
            move_no_overwrite(part, out)
        else:
            discard_own_file(part, self.converted)
        self.log(f"{status.upper()}  {it.rel}: {detail}")
        return status, detail, rec

    def _sha256(self, path: Path, fresh: bool = True) -> str:
        """fresh: read from the disk itself, not from what is still in memory."""
        if fresh:
            drop_cache(path)
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while chunk := f.read(1 << 22):
                h.update(chunk)
                self.checkpoint()
        return h.hexdigest()

    # --- replace and undo: moves only

    def replace(self, rels: list[str]) -> list[tuple[str, str]]:
        """Move originals to "_h265 originals" and converted files into their place.

        Returns [(file, problem)]; an empty problem means it went fine.
        """
        self._stop.clear()
        self._lock()
        results = []
        try:
            for n, rel in enumerate(rels, 1):
                if self._stop.is_set():
                    break
                self.emit("progress", stage="Swapping", rel=rel, done=n, total=len(rels),
                          overall=n / len(rels))
                try:
                    self._replace_one(rel)
                    results.append((rel, ""))
                    self.log(f"SWAPPED  {rel}: original is in {self.originals.name}")
                except (Problem, OSError) as e:
                    results.append((rel, in_words(e)))
                    self.log(f"NOT SWAPPED  {rel}: {in_words(e)}")
        except Stop:
            pass
        finally:
            self._unlock()
        return results

    def _replace_one(self, rel: str) -> None:
        rec = self.state["files"].get(rel)
        if not rec or rec["status"] != "verified":
            raise Problem("this file hasn't passed the check")
        if not self._same_original(rel, rec):
            raise Problem("the original has changed or moved since it was converted")
        out, place = self.out(rel), self.place(rel)
        self._at_home(self.src(rel), self.held(rel), out, place)
        if not out.exists():
            raise Problem("the converted file is missing")
        if self._sha256(out) != rec["sha256"]:
            raise Problem("the converted file is no longer the one that passed the check")
        if place != self.src(rel) and os.path.lexists(place):
            raise Problem(f"'{place.name}' already exists there")
        if os.path.lexists(self.held(rel)):
            raise Problem(f"{self.originals.name} already holds a different video with this name")
        rec["status"] = "replacing"
        self._save_state()
        try:
            move_no_overwrite(self.src(rel), self.held(rel))
            move_no_overwrite(out, place)
        except (OSError, Problem):
            self._move_back(rel)
            rec["status"] = "verified"
            self._save_state()
            raise
        rec["status"] = "replaced"
        self._save_state()

    def _move_back(self, rel: str) -> None:
        """Return to "original in place, converted copy aside" from any halfway point."""
        src, held, out, place = self.src(rel), self.held(rel), self.out(rel), self.place(rel)
        if not held.exists():
            return           # the original never left
        self._at_home(src, held, out, place)
        rec, st = self.state["files"][rel], held.stat()
        if (st.st_size, st.st_mtime_ns) != (rec["src_size"], rec["src_mtime_ns"]):
            raise Problem(f"the file in {self.originals.name} isn't the original of this one")
        # Look before moving anything, so that a clash leaves everything as it is.
        if place != src and os.path.lexists(src):
            raise Problem(f"a different '{src.name}' is there now")
        if place == src and place.exists() and out.exists():
            raise Problem(f"'{out}' already exists")
        if place.exists() and not out.exists():
            move_no_overwrite(place, out)
        move_no_overwrite(held, src)

    def undo(self, rels: list[str]) -> list[tuple[str, str]]:
        self._stop.clear()
        self._lock()
        results = []
        try:
            for rel in rels:
                rec = self.state["files"].get(rel)
                try:
                    if not rec or rec["status"] != "replaced":
                        raise Problem("this file wasn't swapped")
                    if not self.held(rel).exists():
                        raise Problem(f"the original is no longer in {self.originals.name}")
                    rec["status"] = "replacing"      # a power cut from here on is undone
                    self._save_state()               # to the end on the next start
                    try:
                        self._move_back(rel)
                    except (Problem, OSError):
                        rec["status"] = "replaced"
                        self._save_state()
                        raise
                    rec["status"] = "verified"
                    self._save_state()
                    results.append((rel, ""))
                    self.log(f"PUT BACK  {rel}")
                except (Problem, OSError) as e:
                    results.append((rel, in_words(e)))
        finally:
            self._unlock()
        return results

    # --- library check (read-only)

    def check_library(self, only_hevc: bool = True) -> list[tuple[str, list[str]]]:
        """Check every file and report the damaged ones.

        Files this program converted are compared with their stored checksum, which
        catches any change. For the rest there is nothing to compare with: playing
        them through finds broken ones, but can miss a small damaged spot.
        """
        self._stop.clear()
        device, done = drive_for(self.root), threading.Event()
        if read_smart(device):       # reading for hours heats a drive up as well
            threading.Thread(target=self._watch_heat, args=(device, Settings(), done),
                             daemon=True).start()
        awake = keep_awake()
        try:
            return self._check_library(only_hevc)
        finally:
            done.set()
            self.resume("heat")
            if awake:
                awake.terminate()
                awake.wait()

    def _check_library(self, only_hevc: bool) -> list[tuple[str, list[str]]]:
        sums = {}
        for rel, rec in self.state["files"].items():
            if rec["status"] in ("verified", "replaced"):
                p = self.out(rel) if rec["status"] == "verified" else self.place(rel)
                sums[str(p.relative_to(self.root))] = rec["sha256"]
        results = []
        paths = list(self._walk(include_own=True))
        for n, p in enumerate(paths, 1):
            rel = str(p.relative_to(self.root))
            try:
                info = probe(p)
                v = video_stream(info)
                if only_hevc and (v is None or v.get("codec_name") != "hevc"):
                    continue
                length = as_float(info.get("format", {}).get("duration")) or 1

                def on_time(t):
                    self.emit("progress", stage="Checking", rel=rel, done=n, total=len(paths),
                              overall=(n - 1 + min(1, t / length)) / len(paths))
                on_time(0)
                if rel in sums:
                    errors = [] if self._sha256(p) == sums[rel] else [
                        "changed since it was converted and checked"]
                else:
                    errors = self.check_file(p, on_time)
            except (Problem, OSError) as e:
                errors = [str(e)]
            results.append((rel, errors))
            self.emit("checked", rel=rel, errors=errors)
        return results


class NoSaving(Problem):
    """The new file is turning out no smaller than the original."""


class PictureProblem(Problem):
    def __init__(self, message: str, metrics: dict):
        super().__init__(message)
        self.metrics = metrics


# ---------------------------------------------------------------- reading results

def is_error(line: str) -> bool:
    # The level stands at the start of a line, or right after "[hevc @ 0x55...] ".
    if re.search(r"(^|@ 0x[0-9a-f]+\] )\[(error|fatal|panic)\]", line):
        return True
    # Anywhere else it is an error too, unless this is plainly an information line that
    # happens to mention a file called "clip [error].mov".
    return any(tag in line for tag in ("[error]", "[fatal]", "[panic]")) \
        and not re.match(r"(\[[^\]]* @ 0x[0-9a-f]+\] )*\[(info|warning)\]", line)


def clean(line: str) -> str:
    return re.sub(r"\[([\w:#/@]+) @ 0x[0-9a-f]+\] ", r"[\1] ", line).replace("[error] ", "")


def first_error(lines: list[str]) -> str:
    for l in lines:
        if is_error(l):
            return clean(l)
    return clean(lines[-1]) if lines else "no details"


def printed(path: Path, what: str) -> list[float]:
    """Values from a file written by ffmpeg's (a)metadata=print."""
    values = []
    with open(path) as f:
        for line in f:
            if what == "time" and line.startswith("frame:"):
                values.append(as_float(line.rpartition("pts_time:")[2], float("nan")))
            elif what == "value" and not line.startswith("frame:"):
                values.append(as_float(line.rpartition("=")[2], float("nan")))
    return values


def compare_times(folder: Path) -> str:
    new, old = printed(folder / "time-new.txt", "time"), printed(folder / "time-old.txt", "time")
    for n, (a, b) in enumerate(zip(new, old), 1):
        if not abs(a - b) <= TIMING_MAX:
            return f"the timing is off (frame {n} is shown at {a:.2f} s instead of {b:.2f} s)"
    return ""


# Each channel is compared by itself: mixed together, a dead or swapped channel can hide.
# Below 4 kHz the two are subtracted. Above, AAC may legitimately replace hiss with other
# hiss of the same loudness, so there the loudness is compared.
SOUND = "aformat=sample_fmts=flt:sample_rates=48000,aresample=async=1:first_pts=0"
LOW = "lowpass=f=4000,lowpass=f=4000"
HIGH = "highpass=f=5000,highpass=f=5000,lowpass=f=12000"


def sound_graph(n: int, shift: int = 0, fault: str = "") -> tuple[str, list[str]]:
    """Subtract the new sound from the old and write down, second by second and channel by
    channel, how loud the old sound is (soundN.txt), how loud the remainder is (restN.txt),
    and how loud the treble is in both (oldhighN.txt, newhighN.txt)."""
    move = {True: f",adelay={shift}S:all=1", False: f",atrim=start_sample={-shift},"
            f"asetpts=PTS-STARTPTS"}[shift > 0] if shift else ""
    level = ("asetnsamples=48000,astats=metadata=1:reset=1:measure_overall=none:"
             "measure_perchannel=RMS_level,ametadata=mode=print:file=")
    return (f"[0:a:{n}]{SOUND}{fault},asplit[pl{n}][ph{n}];[1:a:{n}]{SOUND}{move},asplit[ql{n}][qh{n}];"
            f"[pl{n}]{LOW}[p{n}];[ql{n}]{LOW},asplit[q{n}][r{n}];"
            # volume=-1 flips the sign. (ffmpeg 7 ignores negative weights in amix.)
            f"[q{n}]volume=-1:precision=float[m{n}];[p{n}][m{n}]amix=normalize=0,{level}rest{n}.txt[w{n}];"
            f"[r{n}]{level}sound{n}.txt[x{n}];"
            f"[ph{n}]{HIGH},{level}newhigh{n}.txt[y{n}];[qh{n}]{HIGH},{level}oldhigh{n}.txt[z{n}]"), \
        [x for o in "wxyz" for x in ("-map", f"[{o}{n}]")]


def loudness(path: Path) -> list[list[float]]:
    """[second][channel] in dB"""
    out = []
    if path.exists():
        for line in path.read_text().splitlines():
            if line.startswith("frame:"):
                out.append([])
            elif out and ".RMS_level=" in line:
                out[-1].append(as_float(line.rpartition("=")[2], float("nan")))
    return out


def sound_faults(folder: Path, track: int) -> list[tuple[str, int, int]] | None:
    """[(kind, second, channel)] where the sound differs. None if it couldn't be compared."""
    old, rest, old_high, new_high = (loudness(folder / f"{x}{track}.txt")
                                     for x in ("sound", "rest", "oldhigh", "newhigh"))
    if not old or max(map(len, (old, rest, old_high, new_high))) - min(map(len, (old, rest, old_high, new_high))) > 1 \
            or len({len(x) for part in (old, rest, old_high, new_high) for x in part}) != 1 or not old[0]:
        return None
    out = []
    for second, rows in enumerate(zip(old, rest, old_high, new_high)):
        # Next to something loud, this much quieter can't be heard, and AAC spends no bits on it.
        masked = max(SOUND_FLOOR, max((x for x in rows[0] + rows[2] if x == x), default=SOUND_FLOOR) - SOUND_MASKED)
        for ch, (o, r, oh, nh) in enumerate(zip(*rows)):
            # AAC keeps only the deepest sound of a subwoofer channel, which is all it should hold.
            sub = ch == 3 and len(rows[0]) >= 6
            if not (r <= masked or r <= o - (SUBWOOFER_MARGIN if sub else SOUND_MARGIN)):
                out.append(("sound", second, ch))
            if sub:
                continue
            if not (oh <= masked and nh <= masked) and not abs(max(oh, masked) - max(nh, masked)) <= TREBLE_MARGIN:
                out.append(("treble", second, ch))
    return out


def compare_sound(folder: Path, track: int) -> tuple[str, int | None] | None:
    """None if the sound matches, else (what's wrong, at which second)."""
    faults = sound_faults(folder, track)
    if faults is None:
        return "the sound couldn't be compared", None
    if not faults:
        return None
    kind, second, ch = faults[0]
    only = "" if len({c for _, _, c in faults}) > 1 or ch == 0 and len(loudness(folder / f"sound{track}.txt")[0]) == 1 \
        else f" in channel {ch + 1}"
    return f"the {kind} is different{only} at {second // 60}:{second % 60:02d}", second


def read_metrics(folder: Path) -> dict:
    ssim = [float(m.group(1)) for m in
            re.finditer(r"All:([\d.]+|nan)", (folder / "ssim.txt").read_text())]
    tiles = list(zip(*(printed(folder / f"tile{c}.txt", "value") for c in "YUV")))
    frames = min(len(ssim), len(tiles))
    bad = []
    for n in range(frames):
        around = median(ssim[max(0, n - 12):n + 13])
        y, u, v = tiles[n]
        if not ssim[n] >= SSIM_MIN:      # written this way round so that nan fails too
            bad.append((n + 1, f"similarity {ssim[n]:.2f}"))
        elif not (y <= TILE_LUMA_MAX and max(u, v) <= TILE_CHROMA_MAX):
            bad.append((n + 1, "part of the picture is wrong"))
        elif ssim[n] < around - SSIM_DROP and max(y, u, v) > TILE_SUSPICIOUS:
            bad.append((n + 1, f"similarity drops to {ssim[n]:.2f}"))
    if not frames:
        return {"frames": 0, "bad": [], "worst": 0, "ssim_min": 0, "ssim_avg": 0, "tile_max": 0}
    worst = bad[0][0] - 1 if bad else min(range(frames), key=lambda n: ssim[n])
    return {"frames": frames, "bad": bad, "worst": worst, "ssim_min": min(ssim[:frames]),
            "ssim_avg": sum(ssim[:frames]) / frames,
            "tile_max": max(max(t) for t in tiles[:frames])}


# ---------------------------------------------------------------- terminal

def missing_tools() -> list[str]:
    return [t for t in ("ffmpeg", "ffprobe") if not shutil.which(t)]


COMMANDS = ("convert", "list", "swap", "undo", "check")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="h265er", description="Makes videos smaller with H.265. Never deletes an original.",
        epilog="Without a command, h265er opens its window.")
    ap.add_argument("command", choices=COMMANDS,
                    help="convert: test, then convert. list: show every file. swap: put the new "
                         "files in place. undo: put the originals back. check: find damaged files")
    ap.add_argument("folder")
    ap.add_argument("--cpu", action="store_true", help="use the CPU: slower, smaller files")
    ap.add_argument("--time", type=int, default=0, metavar="MIN", help="stop between files after MIN minutes")
    ap.add_argument("--retry", action="store_true", help="try failed files again")
    ap.add_argument("--all", action="store_true", help="check: every video, not only H.265")
    ap.add_argument("--yes", action="store_true", help="don't ask")
    ap.add_argument("--drive", help="drive to watch, e.g. /dev/sda (found by itself)")
    ap.add_argument("--version", action="version", version=f"h265er {VERSION}")
    a = ap.parse_args(argv)
    if missing_tools():
        print("Missing: " + ", ".join(missing_tools()))
        return 1
    tty = sys.stdout.isatty()

    def emit(kind, **d):
        if kind == "log":
            print(("\r\033[K" if tty else "") + d["text"], flush=True)
        elif kind == "progress" and tty:
            left = f" | {human_time(d['left'])} left" if d.get("left") else ""
            pct = f" {d['overall'] * 100:.0f}%" if "overall" in d else ""
            print(f"\r\033[K[{d['done']}/{d['total']}]{pct}{left} {d['stage']} {printable(d['rel'])}"[:shutil.get_terminal_size().columns - 1],
                  end="", flush=True)

    def ask(question: str) -> bool:
        if a.yes:
            return True
        old = signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            return input(question + " [y/N] ").strip().lower() == "y"
        except (EOFError, KeyboardInterrupt):
            print()
            return False
        finally:
            signal.signal(signal.SIGINT, old)

    p = None
    try:
        p = Project(a.folder, emit)

        def on_signal(*_):
            p.stop()
        signal.signal(signal.SIGINT, on_signal)
        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGHUP, on_signal)      # terminal window closed

        if a.command == "check":
            results = p.check_library(only_hevc=not a.all)
            damaged = [(r, e) for r, e in results if e]
            print()
            for rel, errors in damaged:
                print(f"DAMAGED  {printable(rel)}\n         {printable(errors[0])}")
            print(f"{len(results)} checked, {len(damaged)} damaged.")
            return 1 if damaged else 0

        items = p.scan()
        print()
        by = lambda st: [i for i in items if i.status == st]
        if a.command == "list":
            for i in items:
                print(f"{STATUS_WORD[i.status]:9} {human(i.size):>8}  {printable(i.rel)}  {printable(i.detail)}")
            return 0
        if a.command in ("swap", "undo"):
            rels = [i.rel for i in by("verified" if a.command == "swap" else "replaced")]
            if not rels:
                print("Nothing to do.")
                return 0
            what = (f"Swap {len(rels)} files? Originals move to '{p.originals.name}'."
                    if a.command == "swap" else f"Put {len(rels)} originals back?")
            if not ask(what):
                return 0
            problems = [r for r in (p.replace if a.command == "swap" else p.undo)(rels) if r[1]]
            for rel, why in problems:
                print(f"LEFT ALONE  {printable(rel)}: {printable(why)}")
            if a.command == "swap":
                print(f"To free the space, delete '{p.originals}' yourself.")
            return 1 if problems else 0

        s = Settings(encoder=CPU if a.cpu else GPU, minutes=a.time, retry_failed=a.retry)
        for i in by("attention") + by("skipped") + by("failed"):
            print(f"{STATUS_WORD[i.status]}: {printable(i.rel)}: {printable(i.detail)}")
        if not p.pending(s):
            print("Nothing to convert.")
            return 0
        t = p.sample_test(s)
        if not t["ok"]:
            print(f"\nThe test failed, so nothing was converted.\n{t['reason']}\n"
                  f"Try the {'GPU: leave out' if a.cpu else 'CPU: add'} --cpu")
            return 1
        print(f"\n{t['count']} files on the {ENCODER_LABEL[s.encoder]}: about "
              f"{human_time(t['seconds'])}, {human(sum(i.size for i in p.pending(s)))} down to "
              f"about {human(t['bytes'])}.")
        if not ask("Start?"):
            return 0
        r = p.run(s, a.drive, tested=True)
        print(f"\n{r['summary']}\n{r['note']}".rstrip())
        if r["verified"]:
            print(f"Watch a few in '{p.converted}', then: h265er swap {shlex.quote(str(p.root))}")
        return 1 if r["failed"] else 0
    except Stop:
        print("\nStopped. Originals untouched.")
        return 130
    except (Problem, OSError) as e:
        print(f"\n{e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
