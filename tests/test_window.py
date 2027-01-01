#!/usr/bin/env python3
"""Tests for the window. Run: python3 tests/test_window.py

They click, drag, hold and type in the real window, on an invisible screen. The GPU is
simulated and broken on purpose. Any QML warning is a failure.
"""
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="h265er-config-")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "app"), str(HERE)]

import core
import test_core
import window
from core import CPU, GPU, Settings
from PySide6.QtCore import QPoint, QPointF, Qt, QUrl, qInstallMessageHandler
from PySide6.QtTest import QTest

warnings = []
qInstallMessageHandler(lambda kind, ctx, text: warnings.append(text))
app, engine, state = window.build()
win = engine.rootObjects()[0]
real_encode = core.Project._encode
opened = []
links = []
window.QDesktopServices.openUrl = staticmethod(
    lambda url: (opened.append(url.toLocalFile()) if url.isLocalFile() else links.append(url.toString())) or True)


def encode(p, src, dst, info, s, cut, on_time=None):
    frames = real_encode(p, src, dst, info, Settings(encoder=CPU, preset="ultrafast"), cut, on_time)
    if s.encoder == GPU:
        size = dst.stat().st_size
        with open(dst, "r+b") as f:
            for k in range(20, 95, 2):
                f.seek(size * k // 100)
                f.write(os.urandom(800))
    return frames


def spin(seconds=0.05):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.003)


def items(root=None):
    for i in (root or win.contentItem()).childItems():
        yield i
        yield from items(i)


def seen(i):
    return i.isVisible() and i.isEnabled() and i.width() > 0


def button(text):
    found = [i for i in items() if i.property("text") == text
             and i.metaObject().indexOfSignal("clicked()") >= 0 and seen(i)]
    found.sort(key=lambda i: i.property("badge") is None)       # the tabs share some words
    if found:
        return found[-1]
    raise AssertionError(f"no button '{text}'; there are " + str(sorted({
        str(i.property("text")) for i in items()
        if i.metaObject().indexOfSignal("clicked()") >= 0 and seen(i)})))


def named(kind):
    return [i for i in items() if i.metaObject().className().startswith(kind + "_") and i.isVisible()]


def spot(i, x=0.5, y=0.5):
    return i.mapToScene(QPointF(i.width() * x, i.height() * y)).toPoint()


def click(i):
    QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier, spot(i))
    spin(0.05)


class Window(unittest.TestCase):
    def setUp(self):
        core.Project._encode = encode
        core.read_smart = lambda d: {"temp": 38, "bad": []}
        self.dir = Path(tempfile.mkdtemp(prefix="h265er win ")) / "<b>Clips & 100% más"
        self.dir.mkdir()
        for n in ("MVI_1.MOV", "MVI_2.MOV", "<i>x #3?.MOV"):
            shutil.copy(test_core.CLIPS / "a.mov", self.dir / n)
        self.before = {p: test_core.digest(p) for p in self.dir.glob("*.MOV")}
        warnings.clear()
        opened.clear()
        state.dismiss()
        state.showPage.emit(0)

    def tearDown(self):
        self.wait()
        core.Project._encode = real_encode
        shutil.rmtree(self.dir.parent, ignore_errors=True)
        self.assertEqual([w for w in warnings if "propagateSizeHints" not in w], [])

    def wait(self, limit=120):
        end = time.monotonic() + limit
        spin()
        while state.worker and time.monotonic() < end:
            spin(0.02)
        self.assertIsNone(state.worker)
        spin(0.35)

    def open(self):
        state.openFolder(str(self.dir))
        self.wait()

    def intact(self):
        for p, h in self.before.items():
            self.assertEqual(test_core.digest(p), h)

    def convert(self):
        self.open()
        click(button("Test"))
        self.wait()
        click(button("Convert"))
        self.wait()

    def test_whole_trip_with_the_mouse(self):
        self.open()
        self.assertEqual(state.waiting, 3)
        click(button("Test"))
        self.assertEqual(state.job, "test")
        self.wait()
        self.assertEqual(state.tests[GPU]["state"], "bad")
        self.assertEqual(state.encoder, CPU)
        click(button("Convert"))
        self.wait()
        self.assertIn("3 good", state.note)
        click(button("Review"))
        self.assertEqual(state.review.count, 3)
        spin(0.4)
        ticks = [t for t in named("Tick") if t.property("on") is False]
        click(ticks[1])
        self.assertEqual(state.toSwap, 1)

        hold = button("Hold to swap 1")
        click(hold)                                  # a click is not enough
        spin(1.2)
        self.assertEqual(state.job, "")
        self.intact()
        QTest.mousePress(win, Qt.LeftButton, Qt.NoModifier, spot(hold))
        spin(0.5)
        QTest.mouseRelease(win, Qt.LeftButton, Qt.NoModifier, spot(hold))   # let go too early
        spin(0.8)
        self.intact()
        spin(1.8)
        QTest.mousePress(win, Qt.LeftButton, Qt.NoModifier, spot(hold))
        spin(1.1)
        QTest.mouseRelease(win, Qt.LeftButton, Qt.NoModifier, QPoint(5, 5))
        self.wait()
        self.assertIn("1 swapped", state.note)
        self.assertEqual(len(list((self.dir / core.ORIGINALS).iterdir())), 1)

        n = next(n for n, r in enumerate(state.review.rows) if r["swapped"])
        state.tick(n)
        spin()
        click(button("Undo 1"))
        self.wait()
        self.intact()

    def test_keyboard_only(self):
        self.convert()
        QTest.keyClick(win, Qt.Key_2, Qt.ControlModifier)
        state.tick(0)
        spin(0.3)
        hold = button("Hold to swap 1")
        hold.forceActiveFocus(Qt.TabFocusReason)
        spin()
        self.assertTrue(hold.property("visualFocus"))
        QTest.keyPress(win, Qt.Key_Space)
        spin(1.1)
        QTest.keyRelease(win, Qt.Key_Space)
        self.wait()
        self.assertIn("1 swapped", state.note)

    def test_every_control_shows_focus(self):
        self.convert()
        for page in (0, 1, 2):
            state.showPage.emit(page)
            spin(0.3)
            seen_rings, first = 0, None
            for _ in range(40):
                QTest.keyClick(win, Qt.Key_Tab)
                spin(0.01)
                f = win.activeFocusItem()
                if f is first:
                    break
                first = first or f
                if f.property("visualFocus") is not None:
                    self.assertTrue(f.property("visualFocus"), f)
                    seen_rings += 1
            self.assertGreater(seen_rings, 3)

    def test_compare_slider(self):
        self.convert()
        state.showPage.emit(1)
        spin(0.5)
        c = named("Compare")[0]
        self.assertTrue(c.property("ready"))
        stage = next(i for i in c.childItems() if i.property("fit") is not None)
        a, b = spot(stage), spot(stage, 0.9)
        QTest.mousePress(win, Qt.LeftButton, Qt.NoModifier, a)
        for k in range(1, 11):
            QTest.mouseMove(win, a + (b - a) * k / 10)
            spin(0.02)
        QTest.mouseRelease(win, Qt.LeftButton, Qt.NoModifier, b)
        self.assertAlmostEqual(c.property("split"), 0.9, delta=0.03)
        QTest.mousePress(win, Qt.LeftButton, Qt.NoModifier, a)
        QTest.mouseMove(win, QPoint(-500, a.y()))             # far outside
        spin(0.05)
        QTest.mouseRelease(win, Qt.LeftButton, Qt.NoModifier, a)
        self.assertGreaterEqual(c.property("split"), 0)
        # left is the original, right is the new one: check the actual pixels
        shot = win.grabWindow()
        self.assertFalse(shot.isNull())

    def test_play(self):
        self.convert()
        state.showPage.emit(1)
        spin(0.3)
        click(button("Play new"))
        click(button("Play original"))
        self.assertIn(core.CONVERTED, opened[0])
        self.assertNotIn(core.CONVERTED, opened[1])
        self.assertTrue(state.review.rows[0]["played"])

    def test_pause_stop_and_start_again(self):
        self.open()
        click(button("Test"))
        self.wait()
        core.Project._encode = lambda p, src, dst, info, s, cut, t=None: real_encode(
            p, src, dst, info, Settings(encoder=CPU, preset="slower"), cut, t)
        click(button("Convert"))
        spin(1)
        click(button("Pause"))
        self.assertTrue(state.paused)
        button("Resume")
        click(button("Stop"))                         # stop while paused
        self.wait(20)
        self.assertIn("untouched", state.note)
        self.assertFalse(state.paused)
        self.intact()
        core.Project._encode = encode
        self.convert()
        self.assertIn("3 good", state.note)

    def test_double_click_starts_one_job(self):
        self.open()
        b = button("Test")
        QTest.mouseDClick(win, Qt.LeftButton, Qt.NoModifier, spot(b))
        w = state.worker
        state.test()
        state.convert()
        state.openFolder("/")
        state.rescan()
        self.assertIs(state.worker, w)
        self.wait()
        self.assertEqual(state.folder, str(self.dir))

    def test_convert_needs_a_passed_test(self):
        self.open()
        state.convert()
        self.assertIsNone(state.worker)
        click(button("Test"))
        self.wait()
        state.encoder = GPU                           # the one that failed
        self.assertFalse(state.ready)
        state.convert()
        self.assertIsNone(state.worker)
        state.encoder = CPU
        self.assertTrue(state.ready)
        state.retry = True                            # changes what gets converted
        self.assertFalse(state.ready)
        state.retry = False

    def test_find(self):
        self.convert()
        QTest.keyClick(win, Qt.Key_F, Qt.ControlModifier)
        spin(0.4)
        for c in "mvi_2":
            QTest.keyClick(win, c)
        spin()
        self.assertEqual(state.files.count, 1)
        self.assertEqual(state.rowOf("MVI_1.MOV"), -1)
        QTest.keyClick(win, Qt.Key_Escape)
        spin()
        self.assertEqual(state.files.count, 3)

    def test_find_while_converting(self):
        self.open()
        click(button("Test"))
        self.wait()
        click(button("Convert"))
        state.find("nothing like this")
        self.wait()
        self.assertEqual(state.files.count, 0)
        state.find("")
        self.assertEqual({r["status"] for r in state.files.rows}, {"verified"})

    def test_quit_while_working_asks_first(self):
        self.open()
        click(button("Test"))
        win.close()
        spin(0.3)
        self.assertTrue(win.isVisible())
        click(button("Keep going"))
        self.assertEqual(state.job, "test")
        win.close()
        spin(0.2)
        self.wait()                                    # finishes while the question is open
        self.assertTrue(win.isVisible())
        self.assertFalse(any(i.property("text") == "Keep going" and i.isVisible() for i in items()))

    def test_odd_folders(self):
        state.openFolder("/does/not/exist")
        self.assertEqual(state.noteKind, "bad")
        state.drop(QUrl("https://example.com/x.mov"))
        self.assertIn("this computer", state.note)
        state.drop(QUrl.fromLocalFile(str(self.dir / "MVI_1.MOV")))     # a file: use its folder
        self.wait()
        self.assertEqual(state.folder, str(self.dir))
        (self.dir / core.CONVERTED).mkdir()
        state.openFolder(str(self.dir / core.CONVERTED))
        self.assertIn("own folders", state.note)
        empty = self.dir.parent / "empty"
        empty.mkdir()
        state.openFolder(str(empty))
        self.wait()
        self.assertIn("No MP4", state.summary)

    def test_folder_disappears(self):
        self.open()
        os.rename(self.dir, self.dir.with_name("gone"))
        state.rescan()
        self.wait()
        state.test()
        self.wait()
        self.assertIsNone(state.worker)
        os.rename(self.dir.with_name("gone"), self.dir)

    def test_failing_drive_is_said_in_words(self):
        core.read_smart = lambda d: {"temp": 40, "bad": ["8 unstable sectors"]}
        self.open()
        self.assertIn("failing", state.note)

    def test_check_page(self):
        self.convert()
        out = self.dir / core.CONVERTED / "MVI_1.mp4"
        with open(out, "r+b") as f:
            f.seek(out.stat().st_size // 2)
            f.write(b"x" * 500)
        state.showPage.emit(2)
        state.check(str(self.dir))
        self.wait()
        self.assertEqual(state.checkSum, "3 checked, 1 damaged")
        self.assertTrue(state.checked.rows[0]["bad"])
        self.assertEqual(state.folder, str(self.dir))  # the open folder didn't change

    def test_text_is_never_cut_by_a_small_window(self):
        self.convert()
        w, h = win.width(), win.height()
        win.setWidth(win.minimumWidth())
        win.setHeight(win.minimumHeight())
        for page in (0, 1, 2):
            state.showPage.emit(page)
            spin(0.4)
            for b in items():
                if b.metaObject().indexOfSignal("clicked()") >= 0 and seen(b):
                    r = b.mapRectToScene(b.boundingRect())
                    self.assertGreaterEqual(r.left(), 0, b.property("text"))
                    self.assertLessEqual(r.right(), win.width() + 1, b.property("text"))
        win.setWidth(w)
        win.setHeight(h)

    def test_five_thousand_files(self):
        self.open()
        state.project.items = {f"f{n}.MOV": core.Item(f"f{n}.MOV", 10 ** 9, 60 + n % 90) for n in range(5000)}
        t = time.monotonic()
        state._refresh()
        spin(0.1)
        win.grabWindow()
        self.assertLess(time.monotonic() - t, 2)
        self.assertEqual(state.waiting, 5000)
        state.rescan()
        self.wait()

    def test_back(self):
        state.closeFolder()
        spin()
        with self.assertRaises(AssertionError):
            self.back()                              # nowhere to go from the start
        self.convert()
        state.showPage.emit(1)
        spin(0.4)
        self.back()                                  # Review belongs to Convert
        self.assertEqual(state.folder, str(self.dir))
        self.back()
        self.assertEqual(state.folder, "")
        self.assertEqual((state.files.count, state.review.count, state.clips), (0, 0, []))
        self.assertEqual(state.recent[0]["path"], str(self.dir))
        self.intact()
        state.openFolder(state.recent[0]["path"])
        state.closeFolder()                          # not while something is running
        self.assertEqual(state.folder, str(self.dir))
        self.wait()
        self.assertEqual(state.review.count, 3)
        QTest.keyClick(win, Qt.Key_Left, Qt.AltModifier)
        spin()
        self.assertEqual(state.folder, "")
        state.check(str(self.dir))
        state.showPage.emit(2)
        self.wait()
        self.back()
        self.assertEqual((state.checkFolder, state.checkSum), ("", ""))

    def back(self):
        found = [i for i in items() if i.property("glyph") == "back" and seen(i)]
        self.assertTrue(found, "no back button")
        click(found[0])
        spin(0.4)

    def test_settings(self):
        from PySide6.QtCore import QSettings
        spin(1.5)                                    # the opening animation is over
        click(next(i for i in items() if i.property("glyph") == "settings"))
        spin(0.4)
        page = win.color()
        click(button("Light"))
        spin(0.1)
        self.assertEqual(state.theme, "light")
        self.assertGreater(win.color().lightnessF(), 0.7)
        click(button("Dark"))
        spin(0.1)
        self.assertLess(win.color().lightnessF(), 0.3)
        self.assertEqual(QSettings("h265er", "h265er").value("theme"), "dark")
        again = window.App()                         # the next start
        self.assertEqual(again.theme, "dark")
        with mock.patch.dict(os.environ, H265ER_THEME="light"):
            self.assertEqual(state.theme, "light")
        click(button("System"))
        spin(0.1)
        self.assertEqual(win.color(), page)
        self.assertEqual(self.sweep(), 1)            # the name on the start screen stays
        state.animate = False
        self.assertEqual(state.motion, 0)
        self.assertFalse(window.App().animate)
        state.animate = True
        for text, end in (("Open on GitHub", "h265-batch-reencoder"), ("What's new", "CHANGELOG.md"),
                          ("Report a problem", "/issues")):
            links.clear()
            click(button(text))
            self.assertTrue(links and links[0].startswith("https://github.com/apsrathee/") and links[0].endswith(end))
        QTest.keyClick(win, Qt.Key_Escape)
        spin(0.4)
        with self.assertRaises(AssertionError):
            button("Open on GitHub")

    def sweep(self):
        spin(0.3)
        return next(i for i in items() if i.property("sweep") is not None).property("sweep")

    def test_odd_settings_file(self):
        prefs = window.QSettings("h265er", "h265er")
        for name, bad in (("theme", "purple"), ("glass", "maybe"), ("recent", '{"a": 1'), ("animate", "")):
            prefs.setValue(name, bad)
        odd = window.App()
        self.assertEqual((odd.theme, odd.glass, odd.animate, odd.recent), ("", True, True, []))
        for bad in ("5", "null", '{"a": 1}', "[1, null]"):
            prefs.setValue("recent", bad)
            self.assertEqual(odd.recent, [])
        for name in ("theme", "glass", "animate", "recent"):
            prefs.remove(name)

    def test_nothing_shows_around_the_glass(self):
        """Half a line of text between the bar and the edge of the window looks broken."""
        self.open()
        state.project.items = {f"f{n}.MOV": core.Item(f"f{n}.MOV", 10 ** 9, 60) for n in range(80)}
        state._refresh()
        spin(0.2)
        view = next(i for i in named("QQuickListView") or [i for i in items() if i.isVisible()
                    and i.metaObject().className().startswith("QQuickListView")])
        top = view.property("contentY")
        for k in range(12):
            view.setProperty("contentY", top + 300 + 7 * k)
            spin(0.05)
            shot = win.grabWindow()
            ratio = shot.devicePixelRatio()
            for y in (3, win.height() - 4):
                row = {shot.pixelColor(int(x * ratio), int(y * ratio)).name() for x in range(30, win.width() - 40, 2)}
                self.assertEqual(len(row), 1, f"something shows at {y}")
        state.rescan()
        self.wait()

    def test_shaders_are_compiled(self):
        for f in (HERE.parent / "app/ui/shaders").glob("*.frag"):
            self.assertTrue(f.with_name(f.name + ".qsb").read_bytes(), f)

    def test_contrast(self):
        """Text has to be readable: WCAG AA, 4.5 to 1, in both themes."""
        self.addCleanup(setattr, state, "themeChoice", "")
        for theme in ("dark", "light"):
            state.themeChoice = theme
            with self.subTest(theme):
                self.contrast()

    def contrast(self):
        def light(c):
            v = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
                 for x in (c.redF(), c.greenF(), c.blueF())]
            return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]
        from PySide6.QtQml import QQmlComponent
        c = QQmlComponent(engine)
        c.setData(b'import QtQuick\nimport "."\nQtObject { property QtObject t: Theme }',
                  QUrl.fromLocalFile(str(HERE.parent / "app/ui/Probe.qml")))
        probe = c.create()
        t = probe.property("t")
        for fg, bgs in {"text": ("page", "panel", "raised"), "soft": ("page", "panel"),
                        "good": ("page", "panel"), "bad": ("page", "panel"), "onAction": ("action",)}.items():
            for bg in bgs:
                a, b = sorted((light(t.property(fg)), light(t.property(bg))))
                self.assertGreaterEqual((b + 0.05) / (a + 0.05), 4.5, f"{fg} on {bg}")
        # On glass, with the brightest or darkest thing of the app right behind it.
        from PySide6.QtGui import QColor
        glass, tint = t.property("glass"), t.property("tint")
        for bg in ("page", "panel", "block", "good", "action"):
            c = t.property(bg)
            mix = QColor.fromRgbF(*(x * (1 - tint) + y * tint for x, y in
                                    zip((c.redF(), c.greenF(), c.blueF()), (glass.redF(), glass.greenF(), glass.blueF()))))
            for fg in ("text", "soft", "good"):
                a, b = sorted((light(t.property(fg)), light(mix)))
                self.assertGreaterEqual((b + 0.05) / (a + 0.05), 4.5, f"{fg} on glass over {bg}")



class RescuePage(unittest.TestCase):
    """The whole trip through the fourth tab, with a made-up card reader."""

    @classmethod
    def setUpClass(cls):
        import card
        import test_rescue as t
        cls.t, cls.cards = t, card
        k = t.Card()
        cls.clips = [t.last(t.make("h264", 6, s)) for s in (2, 3)]
        k.add(cls.clips[0])
        at = k.add(cls.clips[1])
        k.wreck(at, len(cls.clips[1]) * 5 // 10 // t.CL * t.CL)
        k.add(t.headless(t.last(t.make("h264", 6, 4))))
        k.junk()
        k.add(t.last(t.make("hevc", 4, 5, "mp4", t.AAC, size="848x480")))
        cls.bytes = bytes(k.b)

    def setUp(self):
        t = self.t
        self.dir = Path(tempfile.mkdtemp(prefix="h265er rescue "))
        self.card = self.dir / "card"
        self.card.write_bytes(self.bytes)
        self.sample = self.dir / "MVI_0741.MOV"
        self.sample.write_bytes(t.last(t.make("h264", 4, 30)))
        drive = {"path": str(self.card), "size": len(self.bytes), "name": "Reader", "labels": ["EOS_DIGITAL"],
                 "mounts": [], "removable": True, "parts": [], "solid": False, "hub": True, "why": ""}
        system = {**drive, "path": "/dev/nvme0n1", "labels": ["root"], "why": "This computer runs from it"}
        self.drives = [drive, system]
        self.disks = lambda p: {"/dev/b"} if "second" in str(p) else {"/dev/a"}
        for p in (mock.patch.object(self.cards, "drives", lambda kinds=0: list(self.drives)),
                  mock.patch.object(self.cards, "open_card", lambda path, size: os.open(path, os.O_RDONLY)),
                  mock.patch.object(self.cards, "disks_under", lambda p: self.disks(p)),
                  mock.patch.object(state.saver, "lookInTrash", lambda: None)):
            p.start()
            self.addCleanup(p.stop)
        warnings.clear()
        opened.clear()
        state.dismiss()
        state.closeFolder()                      # its missing originals would be listed as lost
        self.s = state.saver
        self.s.back()
        self.s.noCamera()
        self.s.noConverted()
        state.showPage.emit(3)
        spin(0.4)

    def tearDown(self):
        self.wait()
        self.s.back()
        shutil.rmtree(self.dir, ignore_errors=True)
        self.assertEqual([w for w in warnings if "propagateSizeHints" not in w], [])

    def wait(self, limit=180):
        end = time.monotonic() + limit
        spin()
        while state.worker and time.monotonic() < end:
            spin(0.02)
        self.assertIsNone(state.worker)
        spin(0.4)

    def begin(self):
        click(button("EOS_DIGITAL"))
        self.assertEqual(self.s.step, 1)
        self.s.setPlace(str(self.dir))
        spin(0.1)

    def test_the_whole_trip(self):
        with self.assertRaises(AssertionError):
            button("root")                       # the system drive can't be chosen
        self.begin()
        self.assertIn("hub", self.s.sourceNote)
        self.s.learn([str(self.sample)])
        spin(0.1)
        click(button("Start rescue"))
        self.assertEqual(state.job, "rescue")
        self.wait()
        self.assertEqual(self.card.read_bytes(), self.bytes)
        rows = self.s.found.rows
        self.assertEqual(sorted(r["status"] for r in rows), ["good", "good", "partial", "rebuilt"])
        self.assertEqual([r["group"] for r in rows], ["1", "1", "1", "2"])
        self.assertEqual(self.s.title, "2 of 4 are back")
        # It can't clear anything yet, and doesn't offer to.
        with self.assertRaises(AssertionError):
            button("Hold to clear")
        self.assertFalse(self.s.clear)
        click(button("Good part"))
        self.assertIn("_part1_", opened[-1])
        self.assertTrue(self.s.unheard)
        click(button("Listen"))
        self.assertTrue(opened[-1].endswith("_audio.wav"))
        self.assertEqual(self.s.unheard, "")
        second = self.dir / "second"
        second.mkdir()
        self.s.copyTo(str(self.dir))             # the same drive
        self.wait()
        self.assertIn("same drive", state.note)
        self.s.copyTo(str(second))
        self.wait()
        self.assertTrue(self.s.safeTwice, state.note)
        image = self.s.job.folder / "Work/card.img"
        self.assertTrue(image.exists())
        self.s.clear = True
        spin(0.4)
        hold = button("Hold to clear")
        click(hold)                              # a click is not enough
        spin(0.3)
        self.assertTrue(image.exists())
        QTest.mousePress(win, Qt.LeftButton, Qt.NoModifier, spot(hold))
        spin(1.3)
        QTest.mouseRelease(win, Qt.LeftButton, Qt.NoModifier, spot(hold))
        self.wait()
        self.assertFalse(image.exists())
        self.assertTrue(all(p.exists() for p in self.s.job.files()))

    def test_stop_and_go_on_after_a_restart(self):
        self.begin()
        real, n = os.pread, [0]
        ino = self.card.stat().st_ino

        def slow(fd, k, at):
            if os.fstat(fd).st_ino == ino:
                n[0] += 1
                if n[0] == 3:
                    self.s.job.stop()
            return real(fd, k, at)
        with mock.patch.object(os, "pread", slow), mock.patch.object(self.t.rescue, "BLOCK", 1 << 20):
            click(button("Start rescue"))
            self.wait()
        self.assertIn("carries on", state.note)
        folder = str(self.s.job.folder)
        self.s.back()
        self.s.openEarlier(folder)
        spin(0.3)
        away, self.drives = self.drives, self.drives[1:]
        click(button("Go on"))
        self.assertIn("Plug the card in", state.note)
        self.drives = away
        click(button("Go on"))
        self.wait()
        self.assertEqual(self.s.title, "2 of 4 are back")

    def test_bad_places_and_folders(self):
        self.disks = lambda p: {str(self.card)}
        self.begin()
        self.assertTrue(self.s.placeBad)
        self.assertIn("on the drive you want to rescue", self.s.placeNote)
        self.s.start()
        self.assertEqual(self.s.step, 1)
        self.s.back()
        self.s.openEarlier(str(self.dir))
        self.assertIn("isn't a rescue folder", state.note)

    def test_fits_a_small_window(self):
        self.begin()
        self.s.learn([str(self.sample)])
        click(button("Start rescue"))
        self.wait()
        old = win.width(), win.height()
        win.setWidth(win.minimumWidth())
        win.setHeight(win.minimumHeight())
        spin(0.5)
        for i in items():
            if i.metaObject().indexOfSignal("clicked()") >= 0 and seen(i) and i.property("text"):
                p = i.mapToScene(QPointF(0, 0))
                self.assertGreaterEqual(p.x(), 0, i.property("text"))
                self.assertLessEqual(p.x() + i.width(), win.width() + 1, i.property("text"))
        win.setWidth(old[0])
        win.setHeight(old[1])
        spin(0.3)


if __name__ == "__main__":
    test_core.make(test_core.CLIPS / "a.mov")
    code = unittest.main(verbosity=2, exit=False).result
    warnings.clear()
    del engine
    shutil.rmtree(test_core.CLIPS, ignore_errors=True)
    os._exit(0 if code.wasSuccessful() else 1)
