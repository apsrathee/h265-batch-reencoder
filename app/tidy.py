"""Removes the temporary files of a rescue: the copy of the card and unfinished clips.

This is one of two places in h265er that can delete, and it is deliberately narrow. It only
considers files that the rescue wrote down as its own, only inside its Work folder, only if
they are exactly as it left them, and only once every rescued video exists twice, on two
different drives. If anything at all looks off, nothing is removed.
"""
from __future__ import annotations

import os
from pathlib import Path

WORK = "Work"


def plan(folder: Path, made: dict, kept: list, digest, disks_under) -> tuple[list[Path], list[str]]:
    """made: {path in the folder: [size, mtime_ns]}. kept: [(first copy, second copy, checksum)].
    Returns (files that may go, reasons why not). One reason is enough to stop everything."""
    folder = Path(folder).resolve()
    work = folder / WORK
    why, go = [], []
    if not kept:
        why.append("no rescued video has a second copy yet")
    if work.is_symlink():
        return [], ["the Work folder is a link"]
    for a, b, want in kept:
        a, b = Path(a), Path(b)
        if not (a.is_file() and b.is_file()) or a.is_symlink() or b.is_symlink():
            why.append(f"{a.name}: a copy is missing")
        elif work in a.resolve().parents or work in b.resolve().parents:
            why.append(f"{a.name}: a copy is inside the Work folder")
        elif not (x := disks_under(a)) or not (y := disks_under(b)) or x & y:
            why.append(f"{a.name}: the copies aren't on two different drives")
        elif digest(a) != want or digest(b) != want:
            why.append(f"{a.name}: a copy has changed")
    for rel, (size, mtime) in made.items():
        p = folder / rel
        if not os.path.lexists(p):
            continue
        s = p.lstat()
        if p.is_symlink() or not p.is_file() or p.resolve() != p or p.parent != work:
            why.append(f"{rel}: not a file in the Work folder")
        elif (s.st_size, s.st_mtime_ns) != (size, mtime):
            why.append(f"{rel}: changed since the rescue made it")
        else:
            go.append(p)
    return go, why


def erase(folder: Path, made: dict, kept: list, digest, disks_under) -> list[Path]:
    folder = Path(folder).resolve()
    # Hold on to the real Work folder from here on. Whatever is put in its place meanwhile, only
    # files in this one can be reached.
    try:
        work = os.open(folder / WORK, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as e:
        raise ValueError(f"the Work folder can't be opened ({e.strerror})")
    try:
        go, why = plan(folder, made, kept, digest, disks_under)   # everything again, right now
        if why:
            raise ValueError("; ".join(why))
        for p in go:
            s = os.stat(p.name, dir_fd=work, follow_symlinks=False)
            if [s.st_size, s.st_mtime_ns] != list(made[str(p.relative_to(folder))]):
                raise ValueError(f"{p.name} changed just now")
            os.unlink(p.name, dir_fd=work)
        return go
    except FileNotFoundError as e:
        raise ValueError(f"{e.filename} is gone")
    finally:
        os.close(work)
