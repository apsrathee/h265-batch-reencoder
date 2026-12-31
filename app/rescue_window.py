"""What the Rescue page shows, and what its buttons do. The work itself is in rescue.py."""
from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import Property, QObject, QRectF, QSettings, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QDesktopServices, QPainter
from PySide6.QtQuick import QQuickPaintedItem
from PySide6.QtWidgets import QFileDialog

import card
import rescue
import sample
from core import Problem, human

VIDEO_FILES = "Videos (*.mp4 *.mov *.m4v *.MP4 *.MOV *.M4V)"


class CardMap(QQuickPaintedItem):
    """The whole card, first byte left, last byte right, and what was found where."""
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._spots, self._read, self._colours = [], 0.0, {}
        self.changed.connect(self.update)
        self.widthChanged.connect(self.update)

    def _set(name):
        def setter(self, value):
            setattr(self, name, value.toVariant() if hasattr(value, "toVariant") else value)
            self.changed.emit()
        return setter

    spots = Property("QVariant", lambda s: s._spots, _set("_spots"), notify=changed)
    read = Property(float, lambda s: s._read, _set("_read"), notify=changed)
    colours = Property("QVariant", lambda s: s._colours, _set("_colours"), notify=changed)

    def paint(self, p: QPainter):
        if not self._colours:
            return
        w, h = self.width(), self.height()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self._colours["empty"]))
        p.drawRoundedRect(QRectF(0, 0, w, h), 6, 6)
        p.save()
        p.setClipRect(QRectF(0, 0, w * self._read, h))
        p.setBrush(QColor(self._colours["read"]))
        p.drawRoundedRect(QRectF(0, 0, w, h), 6, 6)
        p.restore()
        for s in self._spots:
            p.setBrush(QColor(self._colours[s["status"]]))
            p.drawRect(QRectF(s["at"] * w, 0, max(1.5, s["share"] * w), h))


class Saver(QObject):
    changed = Signal()
    PICK, SETUP, WORK = 0, 1, 2

    def __init__(self, app, rows):
        super().__init__(app)
        self.app = app
        self.drives: list[dict] = []
        self.cards = rows("path", "name", "size", "labels", "why", "hint", parent=self)
        self.found = rows("key", "name", "status", "word", "detail", "facts", "file", "plays", "group", parent=self)
        self.job: rescue.Rescue | None = None
        self.source: dict | None = None
        self._d = dict(step=self.PICK, place="", placeNote="", placeBad=False, camera="", cameraNote="",
                       cameraKinds="", converted="", photos=False, everything=False, trash="", trashFolder="",
                       second="", clear=False, spots=[])
        self.profile: dict | None = None

    # ------------------------------------------------------------ values for QML

    def _get(name, kind, changed=changed):
        return Property(kind, lambda self: self._d[name], notify=changed)

    step = _get("step", int)
    place = _get("place", str)
    placeNote = _get("placeNote", str)
    placeBad = _get("placeBad", bool)
    camera = _get("camera", str)
    cameraNote = _get("cameraNote", str)
    cameraKinds = _get("cameraKinds", str)
    converted = _get("converted", str)
    trash = _get("trash", str)
    second = _get("second", str)
    spots = _get("spots", "QVariant")

    def set(self, **values):
        self._d.update(values)
        self.changed.emit()

    def _switch(name, changed=changed):
        def setter(self, value):
            if self._d[name] != value and not self.app.worker:
                self.set(**{name: value})
        return Property(bool, lambda self: self._d[name], setter, notify=changed)

    photos = _switch("photos")
    everything = _switch("everything")
    clear = _switch("clear")

    @Property(QObject, constant=True)
    def cardRows(self):
        return self.cards

    @Property(QObject, constant=True)
    def foundRows(self):
        return self.found

    @Property("QVariant", notify=changed)
    def cameras(self):
        return [c["name"] for c in sample.saved()]

    @Property(str, notify=changed)
    def sourceName(self):
        s = self.source
        return f"{s['name']}, {human(s['size'])}" if s else ""

    @Property(str, notify=changed)
    def sourceNote(self):
        s = self.source or {}
        if s.get("solid"):
            return "This is an SSD. Those wipe deleted files by themselves, often within minutes, so there may be little left."
        if s.get("hub"):
            return "It hangs on a USB hub. If you can, plug it straight into the computer: hubs drop out during long copies."
        return ""

    @Property(bool, notify=changed)
    def copied(self):
        return bool(self.job and self.job.state["copy"]["complete"])

    @Property(bool, notify=changed)
    def finished(self):
        return bool(self.job and self.job.state["finished"] and not self.app.worker)

    @Property(bool, notify=changed)
    def safeTwice(self):
        return self.finished and self.job.safe_twice()

    @Property(str, notify=changed)
    def unheard(self):
        return ", ".join(Path(f).name for f in self.job.unheard()) if self.job else ""

    @Property(str, notify=changed)
    def leftover(self):
        n, size = self.job.leftovers() if self.finished else (0, 0)
        return human(size) if n else ""

    @Property(str, notify=changed)
    def title(self):
        if not self.job:
            return ""
        n = self.job.summary()
        whole = n["same"] + n["good"]
        if not self.job.state["finished"]:
            if not self.copied:
                return "Copying the card"
            return f"{whole} back so far" if whole else "Looking for videos"
        if not self.job.state["results"]:
            return "No videos found"
        return f"{whole} of {len(self.job.state['results'])} are back"

    @Property(str, notify=changed)
    def subtitle(self):
        if not self.job:
            return ""
        n = self.job.summary()
        words = [f"{n[k]} {rescue.WORDS[k].lower()}" for k in ("rebuilt", "partial", "damaged", "unchecked", "lost") if n[k]]
        rest = ", ".join(words)
        if self.job.state["finished"]:
            return (rest[0].upper() + rest[1:] + ". " if rest else "") + self._next()
        if not self.copied:
            return "The card is only read. After this step you can unplug it."
        return (rest[0].upper() + rest[1:] + ". " if rest else "") + "The card isn't needed any more, but keep it as it is."

    def _next(self):
        if not self.job.files():
            return "Don't use the card yet: a data recovery shop may still find more."
        if self.job.safe_twice():
            return "Every rescued file now exists on two drives."
        return "Next: play the ones that matter, then make a second copy. Until then, don't use the card."

    # ------------------------------------------------------------ choosing the card

    @Slot()
    def look(self):
        """The drives, again. Cheap, so the page asks every few seconds."""
        if self.app.worker or self._d["step"] != self.PICK:
            return
        self.drives = card.drives()
        rows = []
        for d in self.drives:
            hint = d["why"] or ("SSD: deleted files are usually gone" if d["solid"] else "On a USB hub" if d["hub"] else "")
            rows.append({"path": d["path"], "name": d["name"], "size": human(d["size"]), "why": d["why"], "hint": hint,
                         "labels": ", ".join(d["labels"]) or d["path"]})
        if rows != self.cards.rows:
            self.cards.fill(rows)

    @Slot()
    def lookInTrash(self):
        found = rescue.easier_ways()
        if found:
            n = sum(t["count"] for t in found)
            self.set(trash=f"{n} deleted video{'s are' if n != 1 else ' is'} still in the Trash. Take "
                           f"{'them' if n != 1 else 'it'} from there, that is quicker and safer.",
                     trashFolder=found[0]["folder"])
        else:
            self.set(trash="", trashFolder="")

    @Slot()
    def openTrash(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self._d["trashFolder"]))

    @Slot(int)
    def pick(self, n):
        if self.app.worker or not 0 <= n < len(self.drives) or self.drives[n]["why"]:
            return
        d = self.drives[n]
        if self.job and not self.copied:         # an earlier rescue waits for its card
            self._run(d)
            return
        self._chosen({"kind": "card", **{k: d[k] for k in ("path", "size", "solid", "hub")},
                      "name": d["labels"][0] if d["labels"] else d["name"]})

    @Slot()
    def pickImage(self):
        path, _ = QFileDialog.getOpenFileName(None, "Copy of a card", str(Path.home()),
                                              "Card images (*.img *.dd *.raw *.iso *.bin);;All files (*)")
        if path:
            self.openImage(path)

    @Slot(str)
    def openImage(self, path):
        p = Path(path)
        try:
            self._chosen({"kind": "image", "path": str(p), "size": p.stat().st_size, "name": p.name})
        except OSError as e:
            self.app.say(f"Can't open it: {e.strerror}.", "bad")

    def _chosen(self, source):
        self.job, self.source = None, source
        self.found.fill([])
        converted = self._d["converted"]
        p = self.app.project
        if not converted and p and p.converted.is_dir():
            converted = str(p.converted)         # maybe broken pictures, but their sound counts
        self.set(step=self.SETUP, spots=[], second="", clear=False, converted=converted)
        place = QSettings("h265er", "h265er").value("rescue", "")
        self.setPlace(place if place and Path(place).is_dir() else str(Path.home()))

    @Slot()
    def back(self):
        if not self.app.worker:
            self.job = None
            self.set(step=self.PICK)
            self.look()

    # ------------------------------------------------------------ setting it up

    @Slot()
    def pickPlace(self):
        path = QFileDialog.getExistingDirectory(None, "Folder for the rescued videos", self._d["place"])
        if path:
            self.setPlace(path)

    @Slot(str)
    def setPlace(self, path):
        bad, note = False, ""
        try:
            free = shutil.disk_usage(path).free
            if self.source["kind"] == "card":
                rescue.Rescue.check_place(self.source, path)
                note = f"{human(free)} free. The copy of the card takes up to {human(self.source['size'])} of it."
            elif free < 2 << 30:
                bad, note = True, f"Only {human(free)} free there."
            else:
                note = f"{human(free)} free"
        except (Problem, OSError) as e:
            bad, note = True, str(e)
        self.set(place=str(path), placeBad=bad, placeNote=note)

    @Slot()
    def pickSample(self):
        paths, _ = QFileDialog.getOpenFileNames(None, "Healthy clips from the same camera", str(Path.home()), VIDEO_FILES)
        if paths:
            self.learn(paths)

    @Slot(list)
    def learn(self, paths):
        if self.app.worker:
            return
        try:
            self._camera(sample.learn(paths))
        except (Problem, OSError) as e:
            self.app.say(str(e), "bad")

    @Slot(str)
    def useCamera(self, name):
        p = next((c for c in sample.saved() if c["name"] == name), None)
        if p:
            self._camera(p)

    def _camera(self, profile):
        self.profile = profile
        self.app.dismiss()
        self.set(camera=profile["name"] if profile else "",
                 cameraKinds="; ".join(sample.words(k) for k in profile["kinds"]) if profile else "",
                 cameraNote=profile["warnings"][0] if profile and profile["warnings"] else "")

    @Slot()
    def noCamera(self):
        self._camera(None)

    @Slot(str)
    def saveCamera(self, name):
        if self.profile and name.strip():
            try:
                sample.keep(self.profile, name)
                self.profile = {**self.profile, "name": name.strip()}
                self.set(camera=name.strip())
                self.app.say(f"Saved {name.strip()} for next time.", "good")
            except OSError as e:
                self.app.say(f"Couldn't save it: {e.strerror}.", "bad")

    @Slot()
    def pickConverted(self):
        path = QFileDialog.getExistingDirectory(None, "Folder with converted copies", self._d["converted"] or str(Path.home()))
        if path:
            self.set(converted=path)

    @Slot()
    def noConverted(self):
        self.set(converted="")

    # ------------------------------------------------------------ working

    def _expected(self):
        """Names, sizes and checksums the converter knows, and names from the old script's log."""
        p = self.app.project
        if not p:
            return []
        out = rescue.expected_from(p)
        known = {x["name"].casefold() for x in out}
        for log in p.root.glob("*.log"):
            try:
                if log.stat().st_size < 20 << 20:
                    out += [x for x in rescue.read_old_log(log) if x["name"].casefold() not in known
                            and not (p.root / x["name"]).exists()]
            except OSError:
                continue
        return out

    @Slot()
    def start(self):
        if self.app.worker or self._d["placeBad"]:
            return
        keep = {k: self.source[k] for k in ("kind", "path", "size", "name")}
        try:
            self.job = rescue.Rescue.start(rescue.new_folder(self._d["place"]), keep)
        except (Problem, OSError) as e:
            self.app.say(str(e), "bad")
            return
        QSettings("h265er", "h265er").setValue("rescue", self._d["place"])
        self._run(self.source if keep["kind"] == "card" else None)

    def _run(self, source):
        job, expected = self.job, self._expected()
        drive = None
        if source and not job.state["copy"]["complete"]:
            drive = next((d for d in card.drives(("disk", "loop")) if d["path"] == source["path"]), None)
        self.set(step=self.WORK)
        converted = [self._d["converted"]] if self._d["converted"] else []
        self.app.start_job(
            "rescue", job, lambda: job.run(drive, expected, self._d["photos"], self._d["everything"], converted,
                                           self.profile), self._done, self._failed)

    def _done(self, _):
        self._fill()
        lost = self.job.summary()["lost"]
        self.app.say("Done. Report.txt in the rescue folder says what happened to each video.",
                     "bad" if lost and not self.job.files() else "good", "Open")

    def _failed(self, message):
        self._fill()
        if self.job and not self.job.state["copy"]["complete"]:
            self.app.say(message or "Stopped. It carries on from here when you press Go on.", "bad" if message else "")
        else:
            self.app.say(message or "Stopped. What was found so far is kept.", "bad" if message else "")

    @Slot()
    def goOn(self):
        """Carry on with a rescue that was interrupted."""
        if not self.job or self.app.worker:
            return
        src = self.job.state["source"]
        if self.job.state["copy"]["complete"]:
            self._run(None)
            return
        fits = [d for d in card.drives() if d["size"] == src["size"] and not d["why"]]
        if not fits:
            self.app.say("Plug the card in first. It carries on where it stopped.", "bad")
            return
        self._run(next((d for d in fits if d["path"] == src["path"]), fits[0]))

    @Slot()
    def pickEarlier(self):
        path = QFileDialog.getExistingDirectory(None, "An earlier rescue folder",
                                                QSettings("h265er", "h265er").value("rescue", str(Path.home())))
        if path:
            self.openEarlier(path)

    @Slot(str)
    def openEarlier(self, path):
        if self.app.worker:
            return
        if not rescue.is_rescue(path):
            self.app.say("That isn't a rescue folder. Its name starts with Rescue.", "bad")
            return
        try:
            self.job = rescue.Rescue(path)
        except (Problem, OSError) as e:
            self.app.say(str(e), "bad")
            return
        s = self.job.state
        self.source = {**s["source"]}
        if s.get("camera") and not self.profile:
            self._camera(s["camera"])
        self.set(step=self.WORK, second="", clear=False, photos=s["photos"], everything=s["all"],
                 converted=(s.get("converted") or [""])[0])
        self._fill()

    # ------------------------------------------------------------ results

    def arrived(self, result):
        """One clip is through."""
        rows = [r for r in self.found.rows if r["key"] != result["key"]]
        if len(rows) != len(self.found.rows):
            self.found.fill(rows)
        row = self._row(result)
        # Clips like the sample stay together, on top.
        self.found.insert(sum(r["group"] <= row["group"] for r in self.found.rows), row)
        self._draw()

    def _row(self, r):
        s = self.job.state
        whole = r["status"] in ("same", "good", "rebuilt", "unchecked")
        plays = [{"file": p, "text": f"Part {n}" if len(r["parts"]) > 1 else "Good part"} for n, p in enumerate(r["parts"], 1)]
        if r["file"]:
            plays.append({"file": r["file"], "text": "Play" if whole else "All, damaged"})
        if r.get("sound"):
            plays.append({"file": r["sound"]["file"], "text": "Listen" if not r["sound"]["heard"] else "Listen again"})
        group = "" if not s.get("camera") else "1" if r.get("like") else "2"
        detail = r["detail"]
        return {"key": r["key"], "name": r["name"], "status": r["status"], "word": rescue.WORDS[r["status"]],
                "detail": detail[:1].upper() + detail[1:], "file": r["file"], "plays": plays, "group": group,
                "facts": ", ".join(x for x in (human(r["size"]) if r["size"] else "", r.get("format", "")) if x)}

    def _fill(self):
        rows = [self._row(r) for r in self.job.state["results"]] if self.job else []
        self.found.fill(sorted(rows, key=lambda r: r["group"]))
        self._draw()

    def _draw(self):
        size = self.source["size"] or 1
        self.set(spots=[{"at": a / size, "share": n / size, "status": r["status"]}
                        for r in self.job.state["results"] for a, n in r.get("spans", [])[:40]])

    @Slot(str)
    def play(self, file):
        path = self.job.media(file)
        if not path:
            self.app.say(f"{Path(file).name} isn't there any more.", "bad")
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.app.say("No app is set up to play this.", "bad")
        elif file in self.job.unheard() and not self.app.worker:
            self.job.heard(file)
            for n, r in enumerate(self.found.rows):
                if any(p["file"] == file for p in r["plays"]):
                    self.found.change(n, plays=[{**p, "text": "Listen again" if p["file"] == file else p["text"]}
                                                for p in r["plays"]])
            self.changed.emit()

    @Slot()
    def openFolder(self):
        if self.job:
            videos = self.job.folder / rescue.VIDEOS
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(videos if videos.is_dir() else self.job.folder)))

    # ------------------------------------------------------------ afterwards

    @Slot()
    def pickSecond(self):
        path = QFileDialog.getExistingDirectory(None, "Folder on another drive", str(Path.home()))
        if path:
            self.copyTo(path)

    @Slot(str)
    def copyTo(self, path):
        if not self.finished:
            return

        def done(r):
            self.set(second=r["folder"])
            self.app.say(f"Second copy done: {r['files']} files, {human(r['size'])}, every byte compared.", "good")
        self.app.start_job("second", self.job, lambda: self.job.second_copy(path), done, self._failed)

    @Slot()
    def tidy(self):
        if not self.safeTwice or not self._d["clear"]:
            return

        def done(size):
            self.set(clear=False)
            self.app.say(f"Cleared {human(size)}. The rescued videos weren't touched.", "good")
        self.app.start_job("tidy", self.job, self.job.tidy, done, self._failed)
