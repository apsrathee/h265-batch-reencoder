"""The h265er window. All file handling is in core.py; this connects it to ui/*.qml.

Needs PySide6: sudo dnf install python3-pyside6
"""
from __future__ import annotations

import configparser
import json
import os
import signal
import sys
from pathlib import Path

try:
    from PySide6.QtCore import (
        Property, QAbstractListModel, QModelIndex, QObject, QRectF, QSettings, Qt, QThread, QTimer,
        QUrl, Signal, Slot)
    from PySide6.QtGui import QColor, QDesktopServices, QFontDatabase, QIcon, QPainter
    from PySide6.QtQml import QQmlApplicationEngine, qmlRegisterType
    from PySide6.QtQuick import QQuickPaintedItem
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtWidgets import QApplication, QFileDialog
except ImportError as e:
    sys.exit(f"The window needs PySide6 with Qt Quick ({e}).\n"
             f"Install it with: sudo dnf install python3-pyside6\n"
             f"The terminal version works without it: h265er --help")

import core
from core import CPU, GPU, Problem, Project, Settings, Stop, human, human_time
from rescue_window import CardMap, Saver

HERE = Path(__file__).resolve().parent
REPO = "https://github.com/apsrathee/h265-batch-reencoder"
ORDER = {"attention": 0, "failed": 1, "working": 2, "pending": 2, "verified": 3, "replaced": 4,
         "skipped": 5, "hevc": 6}


class Worker(QThread):
    """Runs one job off the window's thread. Results come back as signals."""
    event = Signal(str, dict)
    result = Signal(object)
    problem = Signal(str)

    def __init__(self, job, parent):
        super().__init__(parent)
        self.job = job

    def run(self):
        try:
            self.result.emit(self.job())
        except Stop:
            self.problem.emit("")
        except (Problem, OSError) as e:
            self.problem.emit(str(e))
        except Exception as e:           # show it; never leave the window stuck
            self.problem.emit(f"Unexpected error ({type(e).__name__}): {e}")


class Rows(QAbstractListModel):
    """A list of dicts for QML."""
    countChanged = Signal()

    def __init__(self, *names, parent=None):
        super().__init__(parent)
        self.names = names
        self.rows: list[dict] = []

    count = Property(int, lambda self: len(self.rows), notify=countChanged)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def roleNames(self):
        return {Qt.UserRole + n: name.encode() for n, name in enumerate(self.names)}

    def data(self, index, role):
        if index.isValid() and 0 <= role - Qt.UserRole < len(self.names):
            return self.rows[index.row()].get(self.names[role - Qt.UserRole])

    def fill(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()
        self.countChanged.emit()

    def change(self, n, **values):
        self.rows[n].update(values)
        self.dataChanged.emit(self.index(n), self.index(n))

    def insert(self, n, row):
        self.beginInsertRows(QModelIndex(), n, n)
        self.rows.insert(n, row)
        self.endInsertRows()
        self.countChanged.emit()


class Strip(QQuickPaintedItem):
    """The film strip: one block per clip, as wide as its running time."""
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._clips, self._share, self._colours = [], 0.0, {}
        self.changed.connect(self.update)
        self.widthChanged.connect(self.update)

    def _set(name):
        def setter(self, value):
            if hasattr(value, "toVariant"):
                value = value.toVariant()
            setattr(self, name, value)
            self.changed.emit()
        return setter

    clips = Property("QVariant", lambda s: s._clips, _set("_clips"), notify=changed)
    share = Property(float, lambda s: s._share, _set("_share"), notify=changed)
    colours = Property("QVariant", lambda s: s._colours, _set("_colours"), notify=changed)

    def _edges(self):
        total = sum(c["length"] for c in self._clips) or 1
        x = 0.0
        for c in self._clips:
            w = c["length"] / total * self.width()
            yield c, x, w
            x += w

    @Slot(float, result=int)
    def at(self, x):
        for n, (_, left, w) in enumerate(self._edges()):
            if left <= x < left + w:
                return n
        return -1

    def paint(self, p: QPainter):
        if not self._colours:
            return
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        h = self.height()
        crowded = len(self._clips) * 5 > self.width()      # no room for gaps
        for c, x, w in self._edges():
            box = QRectF(x, 0, max(1.0, w - (0 if crowded else 2)), h)
            round_ = 0 if crowded else min(4.0, box.width() / 2)
            working = c["status"] == "working"
            p.setBrush(QColor(self._colours["pending" if working else c["status"]]))
            p.drawRoundedRect(box, round_, round_)
            if working:
                p.save()
                p.setClipRect(QRectF(x, 0, box.width() * self._share, h))
                p.setBrush(QColor(self._colours["working"]))
                p.drawRoundedRect(box, round_, round_)
                p.restore()


def motion_factor() -> float:
    """KDE's animation speed setting. 0 means the user turned animations off."""
    ini = configparser.ConfigParser(strict=False, interpolation=None)
    try:
        base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
        ini.read(Path(base) / "kdeglobals", encoding="utf-8")
        return max(0.0, min(2.0, float(ini.get("KDE", "AnimationDurationFactor", fallback="1"))))
    except (configparser.Error, ValueError, OSError):
        return 1.0


class App(QObject):
    """Everything the window shows, and everything its buttons do."""
    changed = Signal()
    progressed = Signal()
    settingsChanged = Signal()
    logged = Signal(str)
    showPage = Signal(int)
    quitNow = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project: Project | None = None
        self.worker: Worker | None = None
        self.active: Project | None = None       # what pause and stop act on
        self.files = Rows("rel", "name", "size", "status", "word", "detail", "picture", parent=self)
        self.review = Rows("rel", "name", "before", "after", "saved", "swapped", "ticked", "played",
                           "detail", parent=self)
        self.checked = Rows("rel", "bad", "detail", parent=self)
        self.row_of: dict[str, int] = {}
        self.played: set[str] = set()
        self._d = dict(job="", stage="", current="", progress=0.0, share=0.0, left="", paused=False,
                       note="", noteKind="", noteAction="", drive="", hot=False, filter="", clips=[],
                       checkFolder="", checkSum="")
        self._tests: dict[str, dict] = {}
        self.prefs = QSettings("h265er", "h265er")
        self.likes = {name: self._like(name) for name in self.LIKES}
        self._encoder, self._minutes, self._retry, self._all = GPU, 0, False, False
        self.closing = False
        self.saver = Saver(self, Rows)
        self.changed.connect(self.saver.changed)
        missing = core.missing_tools()
        if missing:
            self.say(f"{' and '.join(missing)} missing. Install ffmpeg first.", "bad")

    # ------------------------------------------------------------ values for QML

    def _get(name, kind, signal):
        return Property(kind, lambda self: self._d[name], notify=signal)

    job = _get("job", str, changed)
    paused = _get("paused", bool, changed)
    note = _get("note", str, changed)
    noteKind = _get("noteKind", str, changed)
    noteAction = _get("noteAction", str, changed)
    drive = _get("drive", str, changed)
    hot = _get("hot", bool, changed)
    clips = _get("clips", "QVariant", changed)
    checkFolder = _get("checkFolder", str, changed)
    checkSum = _get("checkSum", str, changed)
    stage = _get("stage", str, progressed)
    current = _get("current", str, progressed)
    progress = _get("progress", float, progressed)
    share = _get("share", float, progressed)
    left = _get("left", str, progressed)

    def set(self, signal=None, **values):
        self._d.update(values)
        (signal or self.changed).emit()

    @Property(QObject, constant=True)
    def fileRows(self):
        return self.files

    @Property(QObject, constant=True)
    def reviewRows(self):
        return self.review

    @Property(QObject, constant=True)
    def checkRows(self):
        return self.checked

    @Property(str, notify=changed)
    def quitText(self):
        if self._d["job"] in ("rescue", "second"):
            return "It carries on from here next time. Nothing is lost."
        return "The current file will start over next time. Originals are safe."

    @Property(str, constant=True)
    def version(self):
        return core.VERSION

    # What the settings sheet changes. All of it is remembered.
    LIKES = {"theme": "", "glass": True, "animate": True}

    def _like(self, name):
        usual = self.LIKES[name]
        value = str(self.prefs.value(name, usual)).lower()     # the file holds only text
        if isinstance(usual, bool):
            return value == "true" if value in ("true", "false") else usual
        return value if value in ("light", "dark") else usual

    def _liked(name, kind, signal=settingsChanged):
        def setter(self, value):
            if self.likes[name] != value:
                self.likes[name] = value
                self.prefs.setValue(name, value)
                self.settingsChanged.emit()
        return Property(kind, lambda self: self.likes[name], setter, notify=signal)

    @Property(str, notify=settingsChanged)
    def theme(self):
        """light, dark, or empty to follow the system. H265ER_THEME overrides it."""
        return os.environ.get("H265ER_THEME") or self.likes["theme"]

    themeChoice = _liked("theme", str)
    glass = _liked("glass", bool)
    animate = _liked("animate", bool)

    @Property(bool, constant=True)
    def themeLocked(self):
        return bool(os.environ.get("H265ER_THEME"))

    @Property(bool, constant=True)
    def systemStill(self):
        return motion_factor() == 0

    @Property(float, notify=settingsChanged)
    def motion(self):
        return motion_factor() if self.likes["animate"] else 0.0

    @Slot(str)
    def openPage(self, which):
        """The project's own pages on GitHub, in the browser."""
        QDesktopServices.openUrl(QUrl(REPO + {"issues": "/issues", "news": "/blob/main/CHANGELOG.md"}.get(which, "")))

    @Property(str, notify=changed)
    def folder(self):
        return str(self.project.root) if self.project else ""

    @Property(str, notify=changed)
    def folderName(self):
        return (self.project.root.name or str(self.project.root)) if self.project else ""

    @Property(str, notify=changed)
    def newFolder(self):
        return self.project.converted.name if self.project else core.CONVERTED

    @Property(str, notify=changed)
    def oldFolder(self):
        return self.project.originals.name if self.project else core.ORIGINALS

    def _pending(self):
        return self.project.pending(self._settings()) if self.project else []

    @Property(int, notify=changed)
    def waiting(self):
        return len(self._pending())

    @Property(str, notify=changed)
    def summary(self):
        if not self.project:
            return ""
        todo = self._pending()
        if todo:
            files = "1 file" if len(todo) == 1 else f"{len(todo)} files"
            return f"{files} to convert, {human(sum(i.size for i in todo))}"
        return "Nothing to convert" if self.project.items else "No MP4 or MOV videos here"

    @Property(str, notify=changed)
    def savings(self):
        n = sum(r["saved"] for r in self.review.rows)
        return human(n) if n > 0 else ""

    @Property("QVariant", notify=changed)
    def tests(self):
        out = {}
        for e in (GPU, CPU):
            t = self._tests.get(e)
            out[e] = {"state": "" if t is None else "ok" if t["ok"] else "bad",
                      "time": human_time(t["seconds"]) if t and t["ok"] else "",
                      "size": human(t["bytes"]) if t and t["ok"] else "",
                      "reason": t["reason"] if t else ""}
        return out

    @Property(bool, notify=changed)
    def ready(self):
        return bool(self._tests.get(self._encoder, {}).get("ok")) and self.waiting > 0

    def _setting(name, kind, forget, signal=settingsChanged):
        def setter(self, value):
            if getattr(self, name) != value and not self.worker:
                setattr(self, name, value)
                if forget:
                    self._tests = {}
                self.settingsChanged.emit()
                self.changed.emit()
        return Property(kind, lambda self: getattr(self, name), setter, notify=signal)

    encoder = _setting("_encoder", str, False)
    minutes = _setting("_minutes", int, False)
    retry = _setting("_retry", bool, True)
    checkAll = _setting("_all", bool, False)

    def _settings(self, encoder=None):
        return Settings(encoder=encoder or self._encoder, minutes=self._minutes,
                        retry_failed=self._retry)

    # ------------------------------------------------------------ jobs

    def say(self, text, kind="", action=""):
        self.set(note=text, noteKind=kind, noteAction=action)

    @Slot()
    def dismiss(self):
        self.say("")

    def start_job(self, name, project, job, done, failed=None):
        if self.worker or self.closing:
            return
        self.active = project
        w = self.worker = Worker(job, self)
        project.emit = lambda kind, **d: w.event.emit(kind, d)
        w.event.connect(self._event)
        w.result.connect(lambda r: self._finish(lambda: done(r)))
        w.problem.connect(lambda m: self._finish(lambda: (failed or self._problem)(m)))
        self.set(self.progressed, stage="", current="", progress=0.0, share=0.0, left="")
        self.set(job=name, paused=False, note="")
        w.start()

    def _finish(self, then):
        self.worker.wait()
        self.worker.deleteLater()
        self.worker = None
        # A pause left over from this job must not freeze the next one.
        self.active.resume("user")
        self.active.emit = lambda kind, **d: None
        self.active = None
        self.set(self.progressed, progress=0.0, share=0.0, left="", stage="", current="")
        self.set(job="", paused=False, hot=False)
        if self.closing:
            self.quitNow.emit()
            return
        then()

    def _problem(self, message):
        self._refresh()
        self.say(message or "Stopped. Originals untouched.", "bad" if message else "")

    def _event(self, kind, d):
        if kind == "log":
            self.logged.emit(d["text"])
        elif kind == "progress":
            left = d.get("left")
            self.set(self.progressed, stage=d["stage"], current=d["rel"],
                     progress=min(1.0, d.get("overall", d["done"] / max(1, d["total"]))),
                     share=d.get("file", 0.0) / 2 + (0.5 if d["stage"] == "Checking" else 0),
                     left=f"{human_time(left)} left" if left else "")
        elif kind == "file":
            it = self.project.items[d["rel"]]
            it.status = d["status"]
            it.detail = "" if it.status == "working" else d["detail"]
            if d["rel"] in self.row_of:
                self.files.change(self.row_of[d["rel"]], **self._file_row(it))
            self.set(self.progressed, share=0.0)
            self._draw_clips()
        elif kind == "found":
            self.saver.arrived(d["result"])
        elif kind == "temp":
            self.set(drive=f"Drive {d['value']}°C", hot=d["hot"])
        elif kind == "checked":
            bad = bool(d["errors"])
            self.checked.insert(0 if bad else len(self.checked.rows),
                                {"rel": d["rel"], "bad": bad, "detail": d["errors"][0] if bad else ""})

    @Slot()
    def togglePause(self):
        if self.active:
            paused = not self._d["paused"]
            (self.active.pause if paused else self.active.resume)("user")
            self.set(paused=paused)

    @Slot()
    def stop(self):
        if self.active:
            self.active.stop()

    @Slot()
    def stopAndQuit(self):
        self.closing = True
        if self.worker:
            self.stop()
        else:
            self.quitNow.emit()

    # ------------------------------------------------------------ folder

    @Slot()
    def pickFolder(self):
        path = QFileDialog.getExistingDirectory(None, "Folder with videos",
                                                self.prefs.value("folder", str(Path.home())))
        if path:
            self.openFolder(path)

    @Slot(QUrl)
    def drop(self, url):
        if not url.isLocalFile():
            self.say("Drop a folder from this computer.", "bad")
            return
        path = Path(url.toLocalFile())
        self.openFolder(str(path if path.is_dir() else path.parent))

    @Slot(str)
    def openFolder(self, path):
        if self.worker:
            return
        try:
            project = Project(path)
        except (Problem, OSError, RuntimeError) as e:
            self.say(str(e), "bad")
            return
        self.project = project
        self.prefs.setValue("folder", str(project.root))
        recent = [str(project.root)] + [f for f in self._recent() if f != str(project.root)]
        self.prefs.setValue("recent", json.dumps(recent[:4]))
        self.played.clear()
        self.review.fill([])
        self.rescan()

    def _recent(self):
        try:
            return [f for f in json.loads(self.prefs.value("recent", "[]")) if isinstance(f, str)]
        except (TypeError, ValueError):
            return []

    @Property("QVariant", notify=changed)
    def recent(self):
        """The last folders that still exist: [{path, name}]"""
        return [{"path": f, "name": Path(f).name or f} for f in self._recent() if os.path.isdir(f)]

    @Slot()
    def closeFolder(self):
        """Back to the start. Nothing in the folder changes."""
        if self.worker or not self.project:
            return
        self.project, self._tests = None, {}
        self.row_of = {}
        self.played.clear()
        self.files.fill([])
        self.review.fill([])
        self.set(clips=[], drive="", hot=False, note="", filter="")

    @Slot()
    def rescan(self, note=""):
        p = self.project
        if not p or self.worker:
            return
        self._tests = {}
        self.files.fill([])
        self.set(clips=[], drive="")

        def job():
            p._stop.clear()
            p.state = p._load_state()
            p.scan()
            device = core.drive_for(p.root)
            return device, core.read_smart(device)

        def done(r):
            device, health = r
            self._refresh()
            if health and health["bad"]:
                self.set(drive="Drive failing")
                self.say(f"This drive is failing: {', '.join(health['bad'])}. Copy your videos to "
                         f"another drive first.", "bad")
                return
            self.set(drive=f"Drive {health['temp']}°C" if health and health["temp"] is not None
                     else "No drive temperature")
            if note:
                self.say(*note)
        self.start_job("scan", p, job, done)

    def _file_row(self, i):
        note = i.detail
        if i.status in ("verified", "replaced") and i.record.get("out_size"):
            lost = i.detail.partition("Not kept: ")[2]
            note = f"Now {human(i.record['out_size'])}" + (f". Not kept: {lost}" if lost else "")
        return {"rel": i.rel, "name": i.rel, "size": human(i.size), "status": i.status,
                "word": core.STATUS_WORD[i.status], "detail": note,
                "picture": i.status in ("failed", "verified", "replaced")
                and self.project.preview(i.rel).exists()}

    def _refresh(self):
        self._fill_files()
        self._fill_review()
        self._draw_clips()

    def _sorted(self):
        return sorted(self.project.items.values(), key=lambda i: (ORDER[i.status], i.rel.casefold()))

    def _fill_files(self):
        if not self.project:
            return
        want = self._d["filter"].casefold()
        items = [i for i in self._sorted() if want in i.rel.casefold()]
        self.row_of = {i.rel: n for n, i in enumerate(items)}
        self.files.fill([self._file_row(i) for i in items])

    def _draw_clips(self):
        if self.project:
            # In the order they are converted, which is the order of the scan.
            self.set(clips=[{"status": i.status, "length": i.duration or 1.0, "rel": i.rel}
                            for i in self.project.items.values()])

    @Slot(str)
    def find(self, text):
        self._d["filter"] = text.strip()
        self._fill_files()

    @Slot(str, result=int)
    def rowOf(self, rel):
        return self.row_of.get(rel, -1)

    # ------------------------------------------------------------ convert

    @Slot()
    def test(self):
        p = self.project
        if not p or not self.waiting:
            return
        both = [self._settings(e) for e in (GPU, CPU)]
        self._tests = {}

        def job():
            p._stop.clear()
            return {s.encoder: p.sample_test(s) for s in both}

        def done(results):
            self._tests = results
            good = [e for e in (GPU, CPU) if results[e]["ok"]]
            if good and self._encoder not in good:
                self._encoder = good[0]
                self.settingsChanged.emit()
            self.changed.emit()
            if not good:
                self.say("Both tests failed, so nothing can be converted.", "bad")
        self.start_job("test", p, job, done)

    @Slot()
    def convert(self):
        p, s = self.project, self._settings()
        if not self.ready:
            return

        def done(r):
            self._tests = {}
            self._refresh()
            self.say(r["summary"] + (" " + r["note"] if r["note"] else ""),
                     "bad" if r["failed"] else "good" if r["verified"] else "",
                     "Review" if r["verified"] else "")
        self.start_job("convert", p, lambda: p.run(s, tested=True), done)

    # ------------------------------------------------------------ review

    def _fill_review(self):
        if not self.project:
            return
        ticked = {r["rel"] for r in self.review.rows if r["ticked"]}
        items = [i for i in self.project.items.values() if i.status in ("verified", "replaced")]
        items.sort(key=lambda i: (i.status == "replaced", i.rel.casefold()))
        self.review.fill([{
            "rel": i.rel, "name": i.rel, "before": human(i.record["src_size"]),
            "after": human(i.record["out_size"]),
            "saved": i.record["src_size"] - i.record["out_size"],
            "swapped": i.status == "replaced", "ticked": i.rel in ticked,
            "played": i.rel in self.played, "detail": i.detail} for i in items])
        self.changed.emit()

    @Slot(int)
    def tick(self, n):
        if not self.worker and 0 <= n < len(self.review.rows):
            self.review.change(n, ticked=not self.review.rows[n]["ticked"])
            self.changed.emit()

    @Slot()
    def tickAll(self):
        if self.worker:
            return
        on = not all(r["ticked"] for r in self.review.rows)
        for n in range(len(self.review.rows)):
            self.review.change(n, ticked=on)
        self.changed.emit()

    def _chosen(self, swapped):
        return [r["rel"] for r in self.review.rows if r["ticked"] and r["swapped"] == swapped]

    @Property(int, notify=changed)
    def toSwap(self):
        return len(self._chosen(False))

    @Property(int, notify=changed)
    def toUndo(self):
        return len(self._chosen(True))

    @Property(int, notify=changed)
    def unplayed(self):
        return len([r for r in self._chosen(False) if r not in self.played])

    @Property(bool, notify=changed)
    def allTicked(self):
        return bool(self.review.rows) and all(r["ticked"] for r in self.review.rows)

    @Slot(str, result=QUrl)
    def picture(self, rel):
        path = self.project.preview(rel) if self.project and rel else None
        return QUrl.fromLocalFile(str(path)) if path and path.exists() else QUrl()

    @Slot(str, bool)
    def play(self, rel, new):
        p = self.project
        it = p.items.get(rel) if p else None
        if not it:
            return
        swapped = it.status == "replaced"
        path = (p.place(rel) if swapped else p.out(rel)) if new else \
               (p.held(rel) if swapped else p.src(rel))
        if not path.exists():
            self.say(f"{path.name} isn't there any more.", "bad")
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.say("No app is set up to play this video.", "bad")
        elif new:
            self.played.add(rel)
            for n, r in enumerate(self.review.rows):
                if r["rel"] == rel:
                    self.review.change(n, played=True)
            self.changed.emit()

    @Slot(str)
    def openIn(self, which):
        path = self.project and (self.project.originals if which == "old" else self.project.converted)
        if path and path.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _moved(self, word):
        def done(results):
            bad = [r for r in results if r[1]]
            for r in self.review.rows:
                r["ticked"] = False
            good = f"{len(results) - len(bad)} {word}."
            if bad:
                more = f" and {len(bad) - 1} more" if len(bad) > 1 else ""
                note = (f"{good} Left alone: {bad[0][0]} ({bad[0][1]}){more}.", "bad")
            elif word == "swapped":
                note = (f"{good} To free the space, delete {self.oldFolder} yourself.", "good", "Show")
            else:
                note = (good, "good")
            self.rescan(note)
        return done

    @Slot()
    def swap(self):
        rels, p = self._chosen(False), self.project
        if rels:
            self.start_job("swap", p, lambda: p.replace(rels), self._moved("swapped"))

    @Slot()
    def undo(self):
        rels, p = self._chosen(True), self.project
        if rels:
            self.start_job("undo", p, lambda: p.undo(rels), self._moved("put back"))

    # ------------------------------------------------------------ check

    @Slot()
    def closeCheck(self):
        """Clears the results of the last check from the window. Files aren't touched."""
        if self._d["job"] != "check":
            self.checked.fill([])
            self.set(checkFolder="", checkSum="")

    @Slot()
    def pickCheck(self):
        path = QFileDialog.getExistingDirectory(None, "Folder to check", self.folder or str(Path.home()))
        if path:
            self.check(path)

    @Slot(str)
    def check(self, path):
        if self.worker:
            return
        try:
            p = Project(path)
        except (Problem, OSError, RuntimeError) as e:
            self.say(str(e), "bad")
            return
        self.checked.fill([])
        self.set(checkFolder=str(p.root), checkSum="")
        only = not self._all

        def done(results):
            bad = sum(1 for r in results if r[1])
            self.set(checkSum="No H.265 videos here" if not results else
                     f"{len(results)} checked, {bad} damaged")
        self.start_job("check", p, lambda: p.check_library(only), done)


def build(args=()):
    """The app, its engine and its state. Tests use this too."""
    QQuickStyle.setStyle("Basic")
    app = QApplication.instance() or QApplication(["h265er"])
    app.setApplicationName("h265er")
    app.setApplicationDisplayName("h265er")
    app.setApplicationVersion(core.VERSION)
    app.setDesktopFileName("h265er")
    app.setWindowIcon(QIcon(str(HERE / "icon.svg")))
    for f in sorted((HERE / "fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(f))
    qmlRegisterType(Strip, "Parts", 1, 0, "Strip")
    qmlRegisterType(CardMap, "Parts", 1, 0, "CardMap")
    state = App()
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("App", state)
    engine.rootContext().setContextProperty("Rescue", state.saver)
    engine.load(QUrl.fromLocalFile(str(HERE / "ui" / "Main.qml")))
    if not engine.rootObjects():
        sys.exit("The window couldn't be loaded. It needs Qt Quick 6.7 or newer: "
                 "sudo dnf install qt6-qtdeclarative")
    state.quitNow.connect(app.quit)
    if args:
        QTimer.singleShot(0, lambda: state.openFolder(args[0]))
    return app, engine, state


def main(args) -> int:
    app, engine, state = build(args)
    # Ctrl+C or a logout: stop the job cleanly. The timer lets Python see the signal.
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, lambda *_: state.stopAndQuit())
    tick = QTimer()
    tick.start(300)
    tick.timeout.connect(lambda: None)
    code = app.exec()
    if state.worker:                     # the session ended without asking us
        state.stop()
        state.worker.wait(5000)
    del engine
    return code
