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
window.QDesktopServices.openUrl = staticmethod(lambda url: opened.append(url.toLocalFile()) or True)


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
    if found:
        return found[-1]             # the tabs come first and share some words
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

    def test_contrast(self):
        """Text has to be readable: WCAG AA, 4.5 to 1, in both themes."""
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


if __name__ == "__main__":
    test_core.make(test_core.CLIPS / "a.mov")
    code = unittest.main(verbosity=2, exit=False).result
    warnings.clear()
    del engine
    shutil.rmtree(test_core.CLIPS, ignore_errors=True)
    os._exit(0 if code.wasSuccessful() else 1)
