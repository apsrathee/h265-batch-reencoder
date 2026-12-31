"""Learn how a camera writes its videos, from healthy clips of the same camera.

What is learned is a hint, never a filter: it decides what is looked at first, how clips
without a name are called, and it is the reference for rebuilding a lost index. Everything
else on the card is still found, in the same way as without a sample.

The sample is opened for reading only. A saved camera profile holds technical details, no
picture, no sound, no place and no serial number.
"""
from __future__ import annotations

import base64
import json
import os
import re
from collections import Counter
from pathlib import Path

import clips
import volumes
from core import Problem, clean, probe

MODELS = re.compile(rb"(Canon (?:EOS|PowerShot|IXUS)[ \w]{0,24}|NIKON [\w ]{1,20}|HERO\d+[\w ]{0,12}|ILCE-\w{1,8}"
                    rb"|DMC-\w{1,8}|DC-[A-Z]\w{1,8}|FUJIFILM [\w-]{1,12}|OLYMPUS [\w-]{1,20})")
CHAT = re.compile(r"(?i)(^VID-\d{8}-WA\d+|whatsapp|telegram|^video_\d{4}-\d\d-\d\d_\d\d-)")
# Only long, exact words: a short one would turn up by chance somewhere in a megabyte of video.
TOOLS = re.compile(rb"(Lavf\d\d\.[\d.]+|Lavc\d\d\.[\d.]+|HandBrake|x264 - core|x265 \(build|Adobe Premiere"
                   rb"|DaVinci Resolve|Final Cut|com\.apple\.iMovie|KineMaster|Shotcut|Kdenlive)")
MAX_KINDS = 12


def learn(paths) -> dict:
    """{"name", "pattern", "ext", "kinds": [...], "warnings": [...], "files"} for healthy clips."""
    kinds, warnings, names, model = [], [], [], ""
    for path in paths:
        path = Path(path)
        try:
            img = volumes.Image(path)
        except (OSError, ValueError):
            raise Problem(f"Can't read {path.name}.")
        try:
            kind, moov, brand, order = _read(img, path)
            head = img.read(0, 1 << 20)
        finally:
            img.close()
        tool = TOOLS.search(moov) or TOOLS.search(head)
        if tool or CHAT.search(path.stem):
            what = clean(tool[1].decode("latin-1")) if tool else "its name"
            warnings.append(f"{path.name} looks converted, edited or sent through a chat app ({what}). "
                            "Use a clip straight from the camera.")
        kind.update(brand=brand, order=order, ext=path.suffix)
        same = next((k for k in kinds if like(k, kind)), None)
        if same:
            merge(same, kind)
        elif len(kinds) < MAX_KINDS:
            kinds.append(kind)
        names.append(path)
        model = model or _model(path, moov)
    if not kinds:
        raise Problem("Choose at least one clip.")
    v = kinds[0]
    return {"version": 1, "name": model or f"Camera {v['width']}x{v['height']}",
            "pattern": pattern([p.stem for p in names]), "ext": names[0].suffix, "kinds": kinds,
            "warnings": warnings, "files": len(names)}


def _read(img, path):
    order, moov, at = [], None, 0
    for name, at, head, size in clips.walk(img, 0, 4096):
        order.append(name.decode("latin-1"))
        if name == b"moov" and moov is None and size <= clips.MAX_INDEX and at + size <= img.size:
            moov = img.read(at, size)
            index = clips.read_index(moov[head:])
    if moov is None or not index:
        raise Problem(f"{path.name} can't be used as a sample: it isn't an MP4 or MOV clip, or it is damaged.")
    if index.parts:
        raise Problem(f"{path.name} can't be used as a sample: it is a streamed kind of MP4.")
    if not index.video or clips.quick(img, index.video, 400) < 1 or index.high > img.size:
        raise Problem(f"{path.name} can't be used as a sample: it is damaged itself.")
    brand = img.read(8, 4).decode("latin-1") if order[0] == "ftyp" else ""
    kind = describe(index, img)
    if kind is None:
        raise Problem(f"{path.name} can't be used as a sample: its format isn't known here.")
    return kind, moov, brand, order[:12]


def describe(index, src) -> dict | None:
    """The technical details of one clip."""
    v = index.video
    if not v or len(v.entry) < 86 or not v.scale or len(v.at) < 2:
        return None
    types, n = set(), len(v.at)
    if v.codec in clips.LENGTHS or v.codec in clips.LENGTHS_HEVC:
        for i in range(min(n, 300)):
            types |= {h for _, h, _ in clips.slices(src, v.at[i], v.size[i], v.prefix, v.codec in clips.LENGTHS_HEVC)}
    a = next((t for t in index.tracks if t.kind == "audio" and t.chunks), None)
    sound = None
    if a and a.entry:
        sizes = Counter(size for _, size, _, _ in a.chunks)
        secs, total = sum(c[3] for c in a.chunks), sum(c[1] for c in a.chunks)
        plain = a.codec in clips.PLAIN_SOUND
        sound = {"codec": a.codec.decode("latin-1"), "entry": base64.b64encode(a.entry).decode(),
                 "scale": a.scale, "plain": plain, "chunks": [s for s, _ in sizes.most_common(48)],
                 "bytes": round(total / (secs * a.scale)) if plain and secs and a.scale else 0}
        if plain and not sound["bytes"]:
            sound["plain"] = False
    rate = sum(v.size) / v.seconds if v.seconds else 0
    return {"codec": v.codec.decode("latin-1"), "entry": base64.b64encode(v.entry).decode(),
            "width": int.from_bytes(v.entry[32:34], "big"), "height": int.from_bytes(v.entry[34:36], "big"),
            "fps": round((n - 1) / (v.time[-1] - v.time[0]), 3) if v.time[-1] > v.time[0] else 0,
            "scale": v.scale, "step": v.step, "prefix": v.prefix, "types": sorted(types),
            "biggest": max(v.size), "rate": [rate, rate], "sound": sound}


def like(a: dict, b: dict) -> bool:
    """Same camera setting? Frame size, codec and frame rate have to agree."""
    return a["codec"] == b["codec"] and (a["width"], a["height"]) == (b["width"], b["height"]) \
        and abs(a["fps"] - b["fps"]) <= max(a["fps"], b["fps"]) * .02


def merge(a: dict, b: dict) -> None:
    a["rate"] = [min(a["rate"][0], b["rate"][0]), max(a["rate"][1], b["rate"][1])]
    a["biggest"], a["types"] = max(a["biggest"], b["biggest"]), sorted({*a["types"], *b["types"]})
    if a["sound"] and b["sound"] and a["sound"]["codec"] == b["sound"]["codec"]:
        a["sound"]["chunks"] = list(dict.fromkeys(a["sound"]["chunks"] + b["sound"]["chunks"]))[:48]


def odd_size(kind: dict, rate: float) -> bool:
    """Far too big or small for its length, compared with the sample."""
    lo, hi = kind["rate"]
    return bool(lo) and not lo / 5 <= rate <= hi * 5


def words(kind: dict) -> str:
    names = {"avc1": "H.264", "avc3": "H.264", "hvc1": "H.265", "hev1": "H.265", "av01": "AV1",
             "jpeg": "Motion JPEG", "mjpa": "Motion JPEG", "mjpb": "Motion JPEG", "mp4v": "MPEG-4"}
    codec = kind["codec"]
    return f"{kind['width']}×{kind['height']}, {kind['fps']:g} fps, " \
           f"{names.get(codec, 'ProRes' if codec.startswith('ap') else codec)}"


def pattern(stems) -> str:
    """MVI_0739 -> MVI_####. Only for names a camera gives by itself (up to four plain signs,
    then four digits). Anything longer was typed by a person and is nobody's business."""
    found = Counter(m[1] + "####" for s in stems if (m := re.fullmatch(r"([A-Z0-9_]{1,4})\d{4}", s)))
    return found.most_common(1)[0][0] if found else ""


def _model(path, moov) -> str:
    try:
        tags = {k.lower(): v for k, v in probe(path).get("format", {}).get("tags", {}).items()}
    except (Problem, OSError):
        tags = {}
    pick = lambda part: next((v for k, v in tags.items() if k.rsplit(".", 1)[-1] == part), "")
    make, model = pick("make"), pick("model")
    if model:
        return clean(model if model.lower().startswith(make.lower()) else f"{make} {model}").strip()[:40]
    m = MODELS.search(moov)
    return " ".join(clean(m[1].decode("latin-1")).split())[:40] if m else ""


# ---------------------------------------------------------------- saved cameras

def home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "h265er" / "cameras"


def saved() -> list[dict]:
    out = []
    for p in sorted(home().glob("*.json")) if home().is_dir() else []:
        try:
            out.append(check(json.loads(p.read_text("utf-8"))))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue                             # a broken profile is no reason to stop
    return out


def check(p: dict) -> dict:
    """A profile is a file anyone could have edited, so look before relying on it."""
    p["name"] + p["pattern"] + p["ext"]
    for k in p["kinds"]:
        base64.b64decode(k["entry"], validate=True)
        int(k["width"]) + int(k["height"]) + float(k["fps"]) + int(k["scale"]) + int(k["biggest"])
        float(k["rate"][0]) + float(k["rate"][1])
        if min(k["width"], k["height"], k["fps"], k["scale"], k["biggest"]) <= 0 or k["step"] < 0:
            raise ValueError("odd profile")
        if k["prefix"] not in (1, 2, 3, 4) or not all(0 <= t < 64 for t in k["types"]):
            raise ValueError("odd profile")
        if k["sound"]:
            base64.b64decode(k["sound"]["entry"], validate=True)
            int(k["sound"]["bytes"])
            if min([k["sound"]["scale"], *k["sound"]["chunks"]]) <= 0 or k["sound"]["plain"] and k["sound"]["bytes"] <= 0:
                raise ValueError("odd profile")
    if not p["kinds"]:
        raise ValueError("empty profile")
    return p


def keep(profile: dict, name: str = "") -> Path:
    """Save it for next time. Saving under the same name replaces the older one."""
    profile = {**profile, "warnings": [], "name": " ".join(clean(name or profile["name"]).split())[:40] or "Camera"}
    file = re.sub(r"[^\w .-]", "_", profile["name"]).strip(". ") or "Camera"
    home().mkdir(parents=True, exist_ok=True)
    path = home() / f"{file}.json"
    tmp = path.with_suffix(".new")
    tmp.write_text(json.dumps(profile, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return path
