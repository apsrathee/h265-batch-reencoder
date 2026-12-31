#!/usr/bin/env python3
"""Tests for the engine. Run: python3 tests/test_core.py

They make small synthetic clips in a temporary folder and use the CPU encoder.
The faults (broken stream, wrong picture, ...) are injected on purpose.
"""
import ast
import hashlib
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import core
from core import CONVERTED, CPU, ORIGINALS, Problem, Project, Settings, Stop

FF = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
FAST = dict(encoder=CPU, preset="ultrafast")
CLIPS = Path(tempfile.mkdtemp(prefix="h265clips-"))


def make(path, seconds=3, vf="noise=alls=6:allf=t", pix="yuvj420p", audio=True, extra=()):
    """Roughly a Canon 600D clip: 1080p25, high bitrate, full range, PCM sound."""
    cmd = FF + ["-f", "lavfi", "-i", f"testsrc2=s=1920x1080:r=25:d={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=440:d={seconds}:r=48000"]
    subprocess.run(cmd + ["-vf", vf, "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "45M",
                          "-minrate", "45M", "-maxrate", "45M", "-bufsize", "20M",
                          "-pix_fmt", pix, "-c:a", "pcm_s16le", *extra, str(path)], check=True)


def setUpModule():
    make(CLIPS / "a.mov")
    make(CLIPS / "b.mov", vf="hflip,noise=alls=6:allf=t")


def tearDownModule():
    shutil.rmtree(CLIPS)


def digest(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="h265 test ünï ")) / "To Hard Drive"
        (self.dir / "sub").mkdir(parents=True)
        self.a = self.dir / "MVI_0714 (Papa's song).MOV"
        self.b = self.dir / "sub" / "MVI_0715.MOV"
        shutil.copy(CLIPS / "a.mov", self.a)
        shutil.copy(CLIPS / "b.mov", self.b)
        os.utime(self.a, (1_700_000_000, 1_700_000_000))
        self.before = {p: digest(p) for p in (self.a, self.b)}
        self.logs = []
        self.p = Project(self.dir, lambda k, **d: self.logs.append(d.get("text", "")) if k == "log" else None)

    def tearDown(self):
        shutil.rmtree(self.dir.parent)

    def convert(self, p=None, **kw):
        p = p or self.p
        p.scan()
        return p.run(Settings(**{**FAST, **kw}), tested=True)

    def assertOriginalsIntact(self):
        for p, h in self.before.items():
            self.assertTrue(p.exists(), f"{p} is gone")
            self.assertEqual(digest(p), h)

    def status(self):
        return {i.rel: i.status for i in Project(self.dir).scan()}


class NormalUse(Base):
    def test_convert_replace_undo(self):
        r = self.convert()
        self.assertEqual((r["verified"], r["failed"]), (2, 0), self.logs)
        self.assertOriginalsIntact()
        out = self.dir / CONVERTED / "MVI_0714 (Papa's song).mp4"
        self.assertEqual(int(out.stat().st_mtime), 1_700_000_000)
        rels = [i.rel for i in self.p.items.values()]
        self.assertTrue(self.p.preview(rels[0]).exists())

        self.assertEqual([x[1] for x in self.p.replace(rels)], ["", ""])
        self.assertTrue(self.a.with_suffix(".mp4").exists())
        self.assertFalse(self.a.exists())
        self.assertEqual(digest(self.dir / ORIGINALS / self.a.name), self.before[self.a])
        self.assertEqual(set(self.status().values()), {"replaced"})
        self.assertEqual(len(self.status()), 2)

        self.assertEqual([x[1] for x in self.p.undo(rels)], ["", ""])
        self.assertOriginalsIntact()
        self.assertEqual(set(self.status().values()), {"verified"})

    def test_mp4_keeps_its_name(self):
        self.b.unlink()
        self.before.pop(self.b)
        clip = self.dir / "clip.MP4"
        subprocess.run(FF + ["-i", self.a, "-c:v", "copy", "-c:a", "aac", clip], check=True)
        h = digest(clip)
        self.convert()
        self.assertEqual(self.p.replace(["clip.MP4"]), [("clip.MP4", "")])
        self.assertEqual(digest(self.dir / ORIGINALS / "clip.MP4"), h)
        self.assertNotEqual(digest(clip), h)
        self.p.undo(["clip.MP4"])
        self.assertEqual(digest(clip), h)

    def test_sample_gives_estimate_and_leaves_nothing(self):
        self.p.scan()
        t = self.p.sample_test(Settings(**FAST))
        self.assertTrue(t["ok"], t)
        self.assertGreater(t["seconds"], 0)
        self.assertGreater(t["bytes"], 0)
        self.assertEqual(list(self.dir.rglob("*.h265part.mp4")), [])

    def test_unsuitable_files_are_left_alone(self):
        make(self.dir / "tenbit.mov", 1, pix="yuv420p10le")
        shutil.copy(self.a, self.dir / "twin.MOV")
        shutil.copy(self.a, self.dir / "twin.mp4")
        s = self.status()
        for n in ("tenbit.mov", "twin.MOV", "twin.mp4"):
            self.assertEqual(s[n], "skipped", n)

    def test_no_sound(self):
        make(self.dir / "silent.mov", 2, audio=False)
        self.assertEqual(self.convert()["verified"], 3, self.logs)

    def test_good_files_are_not_rejected(self):
        """Things phones and other cameras do."""
        self.a.unlink(), self.b.unlink()
        music = ("aevalsrc='0.3*sin(2*PI*220*t)*sin(3*t)+0.2*(random(0)-0.5)|0.3*sin(2*PI*1330*t)'"
                 ":d=3:s=48000")
        x = ["-c:v", "libx264", "-preset", "ultrafast", "-b:v", "20M", "-minrate", "20M", "-maxrate",
             "20M", "-bufsize", "8M", "-pix_fmt", "yuv420p"]

        def clip(name, *args, rate="30"):
            subprocess.run(FF + ["-f", "lavfi", "-i", f"testsrc2=s=1280x720:r={rate}:d=3", "-f",
                                 "lavfi", "-i", music, *x, "-c:a", "aac", *args,
                                 str(self.dir / name)], check=True)
        clip("variable rate.mp4", "-vf", "select='not(between(n,30,41))'", "-fps_mode", "vfr")
        clip("late sound.mov", "-af", "asetpts=PTS+0.3337/TB", "-c:a", "pcm_s16le")
        clip("5996.mov", "-bf", "2", rate="60000/1001")
        clip("wide pixels.mp4", "-aspect", "2.35")
        clip("two tracks.mov", "-map", "0", "-map", "1", "-map", "1")
        clip("flat.mp4")
        subprocess.run(FF + ["-display_rotation", "90", "-i", self.dir / "flat.mp4", "-c", "copy",
                             self.dir / "rotated.mp4"], check=True)
        r = self.convert()
        self.assertEqual((r["verified"], r["failed"]), (7, 0),
                         [(i.rel, i.detail) for i in self.p.items.values()])

    def test_awkward_files_are_left_alone(self):
        os.symlink(self.a, self.dir / "link.MOV")
        os.rename(os.fsencode(self.b), os.fsencode(self.dir) + b"/bad\xff.MOV")
        self.before.pop(self.b)
        (self.dir / "CLIP.mov").write_bytes(self.a.read_bytes())
        (self.dir / "clip.mp4").write_bytes(self.a.read_bytes())
        r = self.convert()
        self.assertEqual(r["verified"], 1, [(i.rel, i.detail) for i in self.p.items.values()])
        self.assertOriginalsIntact()

    def test_no_space(self):
        real = shutil.disk_usage
        shutil.disk_usage = lambda p: real(p)._replace(free=1000)
        try:
            r = self.convert()
        finally:
            shutil.disk_usage = real
        self.assertEqual(r["verified"], 0)
        self.assertIn("free isn't enough", r["note"])


class LastNight(Base):
    """What went wrong on 30 Dec 2026, and its close relatives."""

    def broken_encoder(self, damage):
        real = Project._encode

        def bad(p, src, dst, info, s, cut, on_time=None):
            frames = real(p, src, dst, info, s, cut, on_time)
            damage(dst, src)
            return frames
        Project._encode = bad
        self.addCleanup(setattr, Project, "_encode", real)

    def assertCaught(self, word):
        r = self.convert()
        self.assertEqual((r["verified"], r["failed"]), (0, 2), self.logs)
        self.assertOriginalsIntact()
        details = " ".join(i.detail for i in self.p.items.values())
        self.assertIn(word, details)
        for rel, why in self.p.replace([i.rel for i in self.p.items.values()]):
            self.assertIn("hasn't passed", why)
        self.assertOriginalsIntact()

    def test_damaged_stream(self):
        """Right codec, right length, broken inside: passed the old check."""
        def flip(dst, src):
            size = dst.stat().st_size
            with open(dst, "r+b") as f:
                for part in range(30, 90, 5):
                    f.seek(size * part // 100)
                    f.write(b"\x5a\xa5\x13" * 60)
        self.broken_encoder(flip)
        self.assertCaught("")     # the reason depends on where the damage lands

        # Show that the old script's check really would have accepted this file.
        d = self.p.converted / "old.h265part.mp4"
        self.p._stop.clear()
        info = core.probe(self.a)
        self.p._encode(self.a, d, info, Settings(**FAST), [])
        o = core.probe(d)
        self.assertEqual(core.video_stream(o)["codec_name"], "hevc")
        self.assertLess(abs(float(o["format"]["duration"]) - float(info["format"]["duration"])), 0.06)

    def replace_picture(self, vf):
        def redo(dst, src):
            tmp = dst.with_name("x.mp4")
            subprocess.run(FF + ["-i", dst, "-vf", vf, "-c:v", "libx265", "-preset", "ultrafast",
                                 "-crf", "18", "-x265-params", "log-level=none", "-c:a", "copy",
                                 "-fps_mode", "passthrough", "-tag:v", "hvc1", tmp], check=True)
            os.replace(tmp, dst)
        return redo

    def test_garbage_that_decodes_cleanly(self):
        self.broken_encoder(self.replace_picture("hue=s=0,negate"))
        self.assertCaught("don't match")

    def test_small_smear_in_a_few_frames(self):
        self.broken_encoder(self.replace_picture(
            "drawbox=x=600:y=500:w=128:h=128:color=green:t=fill:enable='between(n,30,33)'"))
        self.assertCaught("4 of 75 frames")

    def test_garbled_line_at_the_bottom(self):
        """The RX 580 bug report: only the last rows are wrong."""
        self.broken_encoder(self.replace_picture("drawbox=x=0:y=1040:w=1920:h=40:color=green:t=fill"))
        self.assertCaught("don't match")

    def test_washed_out_brightness(self):
        self.broken_encoder(self.replace_picture("eq=brightness=0.15"))
        self.assertCaught("don't match")

    def test_silent_sound(self):
        def mute(dst, src):
            tmp = dst.with_name("x.mp4")
            subprocess.run(FF + ["-i", dst, "-c:v", "copy", "-af", "volume=0", "-c:a", "aac", tmp], check=True)
            os.replace(tmp, dst)
        self.broken_encoder(mute)
        self.assertCaught("sound")

    def redo_sound(self, *args):
        def redo(dst, src):
            tmp = dst.with_name("x.mp4")
            subprocess.run(FF + ["-i", dst, *args, "-c:v", "copy", "-c:a", "aac", tmp], check=True)
            os.replace(tmp, dst)
        return redo

    def test_garbled_sound_at_the_same_loudness(self):
        self.broken_encoder(self.redo_sound(
            "-f", "lavfi", "-i", "anoisesrc=d=3:a=0.15:r=48000", "-filter_complex",
            "[0:a]volume=0:enable='between(t,1,2)'[a];[1:a]volume=0:enable='not(between(t,1,2))'[b];"
            "[a][b]amix=normalize=0[o]", "-map", "0:v", "-map", "[o]"))
        self.assertCaught("sound is different at 0:01")

    def test_sound_out_of_sync(self):
        # 137 ms, so that the test tone doesn't line up with itself
        self.broken_encoder(self.redo_sound("-af", "adelay=137.3:all=1,atrim=end=3"))
        self.assertCaught("sound is different")

    def test_wrong_aspect_ratio(self):
        self.broken_encoder(self.redo_sound("-aspect", "4:3"))
        self.assertCaught("aspect ratio")

    def test_dark_scene_turned_black(self):
        for p in (self.a, self.b):
            make(p, 2, vf="lutyuv=y=16+(val-16)*0.07:u=128:v=128", pix="yuv420p")
            self.before[p] = digest(p)
        self.broken_encoder(self.replace_picture("lutyuv=y=16:u=128:v=128"))
        self.assertCaught("don't match")

    def test_wrong_speed(self):
        self.broken_encoder(self.replace_picture("setpts=1.1*PTS"))
        self.assertCaught("timing")

    def test_encoder_that_hangs(self):
        real = core.STALL_SECONDS
        core.STALL_SECONDS = 2
        self.addCleanup(setattr, core, "STALL_SECONDS", real)

        def hang():
            time.sleep(0.7)
            while not self.p._proc:
                time.sleep(0.01)
            os.kill(self.p._proc.pid, signal.SIGSTOP)    # frozen, but not by our own pause
        threading.Thread(target=hang).start()
        r = self.convert(preset="slower")
        self.assertGreaterEqual(r["failed"], 1)
        self.assertIn("no progress", " ".join(i.detail for i in self.p.items.values()))
        self.assertOriginalsIntact()

    def test_missing_frames(self):
        def shorten(dst, src):
            tmp = dst.with_name("x.mp4")
            subprocess.run(FF + ["-i", dst, "-c", "copy", "-frames:v", "60", tmp], check=True)
            os.replace(tmp, dst)
        self.broken_encoder(shorten)
        self.assertCaught("frames")

    def pair(self, codec_args, picture="testsrc2=s=320x180:r=60:d=2", sound=None, name="s.mp4"):
        """A clip made straight from ffmpeg sources, for verify()."""
        out = self.dir / name
        subprocess.run(FF + ["-f", "lavfi", "-i", picture] + (["-f", "lavfi", "-i", sound, "-c:a", "aac", "-b:a", "192k"]
                             if sound else []) + codec_args + ["-pix_fmt", "yuv420p", "-shortest", out], check=True)
        return out

    def refused(self, src, dst, word):
        n = int(core.video_stream(core.probe(dst))["nb_frames"])
        with self.assertRaisesRegex(Problem, word):
            self.p.verify(src, dst, core.probe(src), n, [])

    H264 = ["-c:v", "libx264", "-preset", "ultrafast"]
    HEVC = ["-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=none:crf=8", "-tag:v", "hvc1"]

    def test_a_single_missing_frame(self):
        """At the start, in the middle or at the end, also where nothing in the picture moves."""
        for picture in ("testsrc2=s=320x180:r=60:d=2", "color=blue:s=320x180:r=60:d=2"):
            src = self.pair(self.H264, picture, name="long.mp4")
            for lost in ("eq(n,0)", "eq(n,60)", "eq(n,119)", "gte(n,118)"):
                with self.subTest(picture=picture, lost=lost):
                    dst = self.dir / "short.mp4"
                    subprocess.run(FF + ["-i", src, "-vf", f"select='not({lost})',setpts=N/60/TB", "-r", "60",
                                         *self.HEVC, dst], check=True)
                    self.refused(src, dst, "frames")

    def test_sound_wrong_in_one_channel_or_only_in_the_treble(self):
        a = lambda left, right: f"aevalsrc='{left}|{right}':d=2:s=48000"
        tone, other = "0.3*sin(440*2*PI*t)", "0.29*sin(440*2*PI*t)"
        for why, old, new, word in (
                ("treble gone", "sine=f=10000:d=2:r=48000", "anullsrc=cl=mono:r=48000:d=2", "treble"),
                ("swapped", a(tone, "0"), a("0", tone), "sound is different"),
                ("one channel dead", a(tone, other), a(tone, "0"), "channel 2"),
                ("opposite sign", a(tone, other), a(tone, "-" + other), "channel 2"),
                ("mono", a(tone, other), "sine=f=440:d=2:r=48000", "1 channels instead of 2")):
            with self.subTest(why):
                src = self.pair(self.H264, sound=old, name="old.mp4")
                dst = self.pair(self.HEVC, sound=new, name="new.mp4")
                self.refused(src, dst, word)

    def test_difficult_but_good_sound_passes(self):
        n = lambda c, a, s: f"anoisesrc=c={c}:d=3:r=48000:a={a}:seed={s}"
        six = ";".join(n("pink" if i != 3 else "brown", .5, i) + f"[c{i}]" for i in range(6))
        for why, graph in (
                ("loud white noise", f"{n('white', .9, 1)}[a];{n('white', .9, 2)}[b];[a][b]amerge"),
                ("one faint channel", f"{n('pink', .8, 1)}[a];{n('pink', .01, 2)}[b];[a][b]amerge"),
                ("one empty channel", f"{n('pink', .8, 1)},pan=stereo|c0=c0|c1=0*c0"),
                ("bass and faint hiss", f"sine=f=60:d=3:r=48000,volume=12dB[a];{n('white', .004, 1)}[b];[a][b]amix=normalize=0"),
                ("silence", "anullsrc=cl=stereo:r=48000:d=3"),
                ("telephone", "anoisesrc=c=pink:d=3:r=8000:a=0.5"),
                ("5.1", six + ";" + "".join(f"[c{i}]" for i in range(6)) + "amerge=6,aformat=channel_layouts=5.1")):
            for codec, ext in (("pcm_s16le", "mov"), ("aac", "mp4")):
                with self.subTest(why, codec=codec):
                    src = self.dir / f"x.{ext}"
                    subprocess.run(FF + ["-f", "lavfi", "-i", "color=gray:s=320x180:r=25:d=3", "-filter_complex", graph + "[o]",
                                         "-map", "0:v", "-map", "[o]", *self.H264, "-pix_fmt", "yuv420p", "-c:a", codec,
                                         "-shortest", src], check=True)
                    self.p.converted.mkdir(exist_ok=True)
                    dst, info = self.p.part("x.mov"), core.probe(src)
                    frames = self.p._encode(src, dst, info, Settings(**FAST), ["-t", "2.9"])
                    self.p.verify(src, dst, info, frames, ["-t", "2.9"])
                    self.p.verify(src, dst, info, frames, ["-t", "2.9"], plant_fault=True)

    def test_bad_encoder_is_caught_by_the_sample_before_the_batch(self):
        self.broken_encoder(self.replace_picture("negate"))
        self.p.scan()
        with self.assertRaises(Problem):
            self.p.run(Settings(**FAST))
        self.assertEqual(self.p.state["files"], {})
        self.assertOriginalsIntact()

    def test_a_check_that_sees_nothing_is_refused(self):
        """If a future ffmpeg makes the comparison blind, nothing may be converted."""
        self.p.scan()
        for name, blind in (("sound_faults", lambda folder, track: []),
                            ("read_metrics", lambda f, real=core.read_metrics: {**real(f), "bad": []})):
            real = getattr(core, name)
            setattr(core, name, blind)
            try:
                with self.assertRaises(Problem) as e:
                    self.p.run(Settings(**FAST))
            finally:
                setattr(core, name, real)
            self.assertIn("check itself", str(e.exception))
        self.assertTrue(self.p.sample_test(Settings(**FAST))["ok"])

    def test_batch_stops_after_two_failures(self):
        for n in range(3):
            shutil.copy(self.a, self.dir / f"more{n}.MOV")
        self.broken_encoder(self.replace_picture("negate"))
        r = self.convert()
        self.assertEqual(r["failed"], 2)
        self.assertIn("Stopped", r["note"])

    def test_gpu_failure_does_not_switch_to_cpu(self):
        self.p.scan()
        t = self.p.sample_test(Settings(encoder=core.GPU, vaapi_device="/dev/null"))
        self.assertFalse(t["ok"])


class Interruptions(Base):
    def test_converted_file_changes_after_the_check(self):
        self.convert()
        rel = self.a.name
        with open(self.p.out(rel), "r+b") as f:
            f.seek(5000)
            f.write(b"rot")
        self.assertIn("no longer", dict(self.p.replace([rel]))[rel])
        self.assertOriginalsIntact()

    def test_original_changes_after_the_check(self):
        self.convert()
        with open(self.a, "ab") as f:
            f.write(b"x")
        rel = self.a.name
        self.assertIn("changed", dict(self.p.replace([rel]))[rel])
        self.assertTrue(self.a.exists())

    def test_never_overwrites_another_file(self):
        self.convert()
        other = self.a.with_suffix(".mp4")
        other.write_bytes(b"something else")
        rel = self.a.name
        self.assertIn("already exists", dict(self.p.replace([rel]))[rel])
        self.assertEqual(other.read_bytes(), b"something else")
        self.assertOriginalsIntact()

    def test_power_cut_in_every_step_of_replace(self):
        self.convert()
        rel = self.a.name
        real = core.move_no_overwrite
        for step in (1, 2, 3):
            calls = []

            class PowerCut(BaseException):
                pass

            def cut(src, dst):
                calls.append(1)
                if len(calls) == step:
                    raise PowerCut
                real(src, dst)
                if len(calls) == 2 and step == 3:
                    raise PowerCut
            core.move_no_overwrite = cut
            try:
                with self.assertRaises(PowerCut):
                    self.p.replace([rel])
            finally:
                core.move_no_overwrite = real
            p = Project(self.dir)
            p._lock()
            p._unlock()
            self.assertOriginalsIntact()
            self.assertEqual(self.status()[rel], "verified", f"step {step}")
        self.assertEqual(Project(self.dir).replace([rel]), [(rel, "")])

    def test_failed_second_move_rolls_back(self):
        self.convert()
        rel, real, calls = self.a.name, core.rename_new, []

        def fail_second(a, b):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("disk went away")
            real(a, b)
        core.rename_new = fail_second
        try:
            self.assertIn("disk went away", dict(self.p.replace([rel]))[rel])
        finally:
            core.rename_new = real
        self.assertOriginalsIntact()
        self.assertEqual(self.status()[rel], "verified")

    def test_camera_reuses_a_name(self):
        self.convert()
        rel = self.a.name
        self.p.replace([rel])
        shutil.copy(CLIPS / "b.mov", self.a)          # a new video called MVI_0714.MOV
        new = digest(self.a)
        p = Project(self.dir)
        item = next(i for i in p.scan() if i.rel == rel)
        self.assertEqual(item.status, "skipped")      # not "replaced"
        self.assertIn("different video", item.detail)
        self.assertIn("is there now", dict(p.undo([rel]))[rel])
        self.assertEqual(digest(self.a), new)
        self.assertTrue(self.a.with_suffix(".mp4").exists())
        self.assertEqual(digest(self.dir / ORIGINALS / rel), self.before[self.a])

    def test_name_reused_after_losing_the_record(self):
        self.convert()
        rel = self.a.name
        self.p.replace([rel])
        os.rename(self.p.state_path, self.dir / "old.json")
        os.rename(self.a.with_suffix(".mp4"), self.dir / "elsewhere.mp4")
        shutil.copy(CLIPS / "b.mov", self.a)
        p = Project(self.dir)
        self.convert(p)
        self.assertIn("already holds", dict(p.replace([rel]))[rel])
        self.assertEqual(digest(self.dir / ORIGINALS / rel), self.before[self.a])
        self.assertEqual(self.status()[rel], "verified")

    def test_one_stuck_file_does_not_block_the_rest(self):
        self.convert()
        rel = self.a.name
        self.p.replace([rel])
        self.p.state["files"][rel]["status"] = "replacing"
        self.p._save_state()
        shutil.copy(CLIPS / "b.mov", self.a)
        p = Project(self.dir)
        other = "sub/MVI_0715.MOV"
        self.assertEqual(p.replace([other]), [(other, "")])
        self.assertEqual(self.status()[rel], "attention")

    def test_file_vanishes_during_the_batch(self):
        self.p.scan()
        os.rename(self.a, self.dir.parent / "gone")
        r = self.p.run(Settings(**FAST), tested=True)
        self.assertEqual((r["verified"], r["failed"]), (1, 1))

    def test_stop_while_ffmpeg_is_starting(self):
        """Used to lock up: the signal handler waited for a lock its own thread held."""
        code = (f"import sys, os, signal; sys.path.insert(0, {str(Path(core.__file__).parent)!r})\n"
                f"import core as c; p = c.Project({str(self.dir)!r}); p.scan()\n"
                "signal.signal(signal.SIGINT, lambda *_: p.stop()); real = c.subprocess.Popen\n"
                "def start(cmd, **k):\n x = real(cmd, **k)\n"
                " if '-progress' in cmd: os.kill(os.getpid(), signal.SIGINT)\n return x\n"
                "c.subprocess.Popen = start\n"
                "try: p.run(c.Settings(encoder=c.CPU), tested=True)\n"
                "except c.Stop: print('stopped')\n")
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
        self.assertIn("stopped", r.stdout, r.stderr)
        self.assertOriginalsIntact()

    @unittest.skipUnless(shutil.which("setpriv"), "needs setpriv")
    def test_ffmpeg_stops_when_the_program_is_killed(self):
        code = (f"import sys; sys.path.insert(0, {str(Path(core.__file__).parent)!r})\n"
                f"import core as c; p = c.Project({str(self.dir)!r}); p.scan()\n"
                "p.run(c.Settings(encoder=c.CPU, preset='placebo'), tested=True)")
        q = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL)
        time.sleep(4)
        running = subprocess.run(["pgrep", "-f", f"ffmpeg.*{self.dir.parent.name.split()[-1]}"], capture_output=True)
        self.assertTrue(running.stdout)
        q.kill()
        q.wait()
        time.sleep(1)
        running = subprocess.run(["pgrep", "-f", f"ffmpeg.*{self.dir.parent.name.split()[-1]}"], capture_output=True)
        self.assertFalse(running.stdout)
        self.assertEqual(self.convert()["verified"], 2)
        self.assertEqual(list(self.dir.rglob("*.h265part.mp4")), [])

    def test_rename_never_overwrites(self):
        x, y = self.dir / "x", self.dir / "y"
        x.write_text("x"), y.write_text("y")
        with self.assertRaises(OSError):
            core.rename_new(x, y)
        self.assertEqual((x.read_text(), y.read_text()), ("x", "y"))

    def test_heat_pause_ends_if_the_sensor_disappears(self):
        temps = [60] + [None] * 60
        real = core.read_smart
        core.read_smart = lambda d: {"temp": temps.pop(0), "bad": []} if temps else None

        class Clock:
            def wait(self, _):
                return not temps
        try:
            self.p._watch_heat("/dev/x", Settings(), Clock())
        finally:
            core.read_smart = real
        self.assertEqual(self.p._pauses, set())

    def test_stop_pause_and_resume(self):
        self.p.scan()
        slow = Settings(encoder=CPU, preset="slower")
        caught = []

        def go():
            try:
                self.p.run(slow, tested=True)
            except Stop:
                caught.append(1)
        t = threading.Thread(target=go)
        t.start()
        time.sleep(1.5)
        self.p.pause()
        pid = self.p._proc.pid
        time.sleep(0.3)
        self.assertIn("T", Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0])
        self.p.pause("heat")
        self.p.resume("heat")      # cooling down must not undo the user's pause
        time.sleep(0.3)
        self.assertIn("T", Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0])
        self.p.stop()
        t.join(20)
        self.assertFalse(t.is_alive())
        self.assertEqual(caught, [1])
        self.assertEqual(list(self.dir.rglob("*.h265part.mp4")), [])
        self.assertOriginalsIntact()
        self.p.resume()
        self.assertEqual(self.convert()["verified"], 2)   # lock was released at once

    def test_second_copy_is_refused(self):
        self.p._lock()
        with self.assertRaises(Problem):
            Project(self.dir)._lock()

    def test_unreadable_state_changes_nothing(self):
        self.convert()
        self.p.state_path.write_text("{oops")
        with self.assertRaises(Problem):
            Project(self.dir)
        self.assertOriginalsIntact()

    def test_failing_drive_is_refused(self):
        real = core.read_smart
        core.read_smart = lambda d: {"temp": 40, "bad": ["8 unstable sectors"]}
        try:
            with self.assertRaises(Problem):
                self.convert()
        finally:
            core.read_smart = real

    def test_drive_health_parsing(self):
        out = {"temperature": {"current": 41}, "ata_smart_attributes": {"table": [
            {"id": 5, "raw": {"value": 0}}, {"id": 197, "raw": {"value": 8}}]}}
        real, which = subprocess.run, shutil.which
        core.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a, 4, json.dumps(out), "")
        core.shutil.which = lambda x: "/usr/sbin/" + x
        try:
            self.assertEqual(core.read_smart("/dev/sda"), {"temp": 41, "bad": ["8 unstable sectors"]})
        finally:
            core.subprocess.run, core.shutil.which = real, which


class Niche(Base):
    """Small, odd things that real folders contain."""

    def only(self, name, *args, src=None):
        """A folder with a single odd clip. Returns its item after converting."""
        for p in (self.a, self.b):
            if p.exists():
                p.unlink()
        self.before = {}
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if args or src is None:
            subprocess.run(FF + [*args, str(path)], check=True)
        else:
            shutil.copy(src, path)
        self.before[path] = digest(path)
        r = self.convert()
        self.assertOriginalsIntact()
        return next(i for i in self.p.items.values() if i.rel == name), r

    def test_awkward_names(self):
        for name in ("-y.MOV", "100% %d %05d.mov", "a:b|c?*.MOV", "new\nline.mov", "\"quoted\" 'x' [error].mov",
                     "日本語 गाना 🎤.MOV", "$(touch pwned) `x`.mov", " leading and trailing .MoV",
                     "x" * 230 + ".MOV", "deep/er/est/clip.mov", "dots.in.name.mov", "concat:a.mov"):
            with self.subTest(name):
                it, r = self.only(name, src=CLIPS / "a.mov")
                self.assertEqual(it.status, "verified", it.detail)
                self.assertEqual(self.p.replace([name]), [(name, "")])
                self.assertEqual(self.p.undo([name]), [(name, "")])
                self.assertOriginalsIntact()
                shutil.rmtree(self.p.converted)
                for p in list(self.before):
                    p.unlink()
                self.p = Project(self.dir)

    def test_name_too_long_for_the_temporary_file(self):
        shutil.copy(self.a, self.dir / ("x" * 251 + ".MOV"))
        self.assertEqual(self.convert()["verified"], 2)      # the others still go through
        self.assertEqual(self.status()["x" * 251 + ".MOV"], "skipped")

    def test_error_lines(self):
        for line, bad in (("[error] x", True), ("[hevc @ 0x55d0] [error] CABAC_MAX_BIN : 7", True),
                          ("[a @ 0x1] [b @ 0x2] [fatal] x", True), ("size=1 [h264 @ 0x1f] [error] x", True),
                          ("something [error] unexpected", True), ("[info] Input 'a [error].mov'", False),
                          ("[x @ 0x1f] [info] title: [error]", False), ("[info] fine", False),
                          ("[info] half a line [h264 @ 0x1f] [error] x", True)):
            self.assertEqual(core.is_error(line), bad, line)

    def test_tiny_videos(self):
        v = ["-f", "lavfi", "-i", "testsrc2=s=1280x720:r=25", "-c:v", "libx264", "-qp", "1",
             "-pix_fmt", "yuv420p"]
        for frames in ("1", "2", "7"):
            with self.subTest(frames=frames):
                it, r = self.only(f"short{frames}.mov", *v, "-frames:v", frames)
                self.assertIn(it.status, ("verified", "skipped"), it.detail)
                self.p.scan()
                if self.p.pending(Settings()):
                    self.assertTrue(self.p.sample_test(Settings(**FAST))["ok"])

    def test_sample_test_on_a_short_video(self):
        self.only("short.mov", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=25", "-c:v", "libx264", "-qp",
                  "1", "-pix_fmt", "yuv420p", "-frames:v", "5")
        shutil.rmtree(self.p.converted)
        self.p = Project(self.dir)
        self.p.scan()
        t = self.p.sample_test(Settings(**FAST))
        self.assertTrue(t["ok"], t)

    def test_broken_and_empty_files(self):
        whole = self.a.read_bytes()
        (self.dir / "empty.mov").write_bytes(b"")
        (self.dir / "text.mp4").write_text("not a video")
        (self.dir / "cut.mov").write_bytes(whole[:len(whole) // 2])
        subprocess.run(FF + ["-f", "lavfi", "-i", "sine=d=2", str(self.dir / "sound only.mp4")], check=True)
        (self.dir / "folder.mov").mkdir()
        r = self.convert()
        self.assertEqual(r["verified"], 2, self.logs)
        # A half-copied file has either lost its index (unreadable) or most of its frames.
        cut = self.p.items["cut.mov"]
        self.assertIn(cut.status, ("skipped", "failed"))
        self.assertRegex(cut.detail, "can't be read|may be damaged")
        self.assertOriginalsIntact()

    def test_original_with_damage_inside(self):
        with open(self.a, "r+b") as f:
            for k in range(30, 60, 3):
                f.seek(self.a.stat().st_size * k // 100)
                f.write(os.urandom(4000))
        self.before[self.a] = digest(self.a)
        self.convert()
        it = self.p.items[self.a.name]
        self.assertEqual(it.status, "failed", it.detail)
        self.assertOriginalsIntact()

    def test_other_formats(self):
        for name, codec in (("old.mov", ["-c:v", "mjpeg", "-q:v", "2", "-pix_fmt", "yuvj420p"]),
                            ("xvid.mp4", ["-c:v", "mpeg4", "-q:v", "1"])):
            with self.subTest(name):
                it, r = self.only(name, "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=25:d=2", *codec)
                self.assertEqual(it.status, "verified", it.detail)

    def test_still_being_copied(self):
        self.p.scan()
        real = Project.verify

        def grow(p, *a, **k):
            m = real(p, *a, **k)
            with open(self.a, "ab") as f:
                f.write(b"more")
            return m
        Project.verify = grow
        try:
            self.p.run(Settings(**FAST), tested=True)
        finally:
            Project.verify = real
        self.assertEqual(self.p.items[self.a.name].status, "failed")
        self.assertIn("changed", self.p.items[self.a.name].detail)

    def test_folder_from_version_5(self):
        """Converted with 5.x, opened with 6: same folders, same records, still undoable."""
        self.convert()
        self.p.replace([self.a.name])
        os.rename(self.dir / CONVERTED, self.dir / core.CONVERTED_V5)
        os.rename(self.dir / ORIGINALS, self.dir / core.ORIGINALS_V5)
        p = Project(self.dir)
        got = {i.rel: i.status for i in p.scan()}
        self.assertEqual(got, {self.a.name: "replaced", "sub/MVI_0715.MOV": "verified"})
        self.assertEqual(p.undo([self.a.name]), [(self.a.name, "")])
        self.assertOriginalsIntact()
        self.assertFalse((self.dir / CONVERTED).exists())

    def test_records_that_are_damaged(self):
        self.convert()
        good = self.p.state_path.read_text()
        for bad in ("", "[]", "null", '{"files": {"x": {}}}', '{"files": {"x": 5}}', "[" * 5000,
                    good.replace('"sha256"', '"sha"'), good[:-20]):
            self.p.state_path.write_text(bad)
            with self.assertRaises(Problem, msg=bad[:30]):
                Project(self.dir)
        self.assertOriginalsIntact()

    def test_a_folder_from_someone_else(self):
        """state.json and links prepared by another person must not reach anything outside."""
        self.convert()
        home = self.dir
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside, True)
        mine = outside / "mine.h265part.mp4"
        mine.write_text("mine")
        st, good = mine.stat(), self.p.state_path.read_text()
        up = os.path.relpath(outside, self.p.converted)
        for status in ("verified", "replacing", "replaced"):
            for rel in (f"{up}/mine.mp4", str(outside / "mine.mp4"), f"a/../{up}/mine.mp4", "_h265 old/x.mp4", "", ".",
                        "a//b.mp4", "x.txt"):
                self.p.state_path.write_text(json.dumps({"version": 1, "files": {rel: {
                    "src_size": st.st_size, "src_mtime_ns": st.st_mtime_ns, "out_size": 4, "sha256": "0" * 64,
                    "status": status, "detail": ""}}}))
                with self.assertRaisesRegex(Problem, "outside this folder", msg=rel):
                    Project(home)
        self.p.state_path.write_text(good)
        victim = outside / "victim"
        for name in ("state.json.new", "h265.log", ".lock"):
            victim.write_text("mine")
            link = self.p.converted / name
            link.unlink(missing_ok=True)
            link.symlink_to(victim)
            with self.assertRaisesRegex(Problem, "isn't a normal file"):
                p = Project(home)
                p.scan()
                p.replace([self.a.name])
            self.assertEqual(victim.read_text(), "mine", name)
            link.unlink()
        # a folder inside "_h265 new" or "_h265 old" that leads away
        p = Project(home)
        p.scan()
        (home / "sub").mkdir(exist_ok=True)
        shutil.copy(self.a, home / "sub" / "z.mp4")
        for own in (p.converted, p.originals):
            own.mkdir(exist_ok=True)
            if (own / "sub").exists():
                continue
            (own / "sub").symlink_to(outside)
        before = sorted(x.name for x in outside.iterdir())
        p.scan()
        p.run(Settings(**FAST), tested=True)
        p.replace([f"sub{os.sep}z.mp4"])
        self.assertEqual(sorted(x.name for x in outside.iterdir()), before)
        self.assertEqual(mine.read_text(), "mine")

    def test_names_that_talk_to_the_terminal(self):
        self.assertEqual(core.printable("a\x1b[2Jb\nc\x9b\u202ed"), "a?[2Jb?c??d")

    def test_rename_that_loses_a_race(self):
        """No safe rename, and another program is quicker: its file stays, and so does ours."""
        a, b, real = self.dir / "from", self.dir / "to", core.ctypes.CDLL
        a.write_text("ours")

        class Old:
            def __init__(self, *x, **k):
                pass

            def renameat2(self, *x):
                b.write_text("theirs")
                core.ctypes.set_errno(core.errno.EINVAL)
                return -1
        core.ctypes.CDLL = Old
        try:
            with self.assertRaises(OSError):
                core.move_no_overwrite(a, b)
        finally:
            core.ctypes.CDLL = real
        self.assertEqual((a.read_text(), b.read_text()), ("ours", "theirs"))
        a.unlink(), b.unlink()

    def test_skipped_for_size_can_be_retried(self):
        noise = ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=2", "-vf", "noise=alls=70:allf=t", "-c:v",
                 "libx264", "-b:v", "300k", "-pix_fmt", "yuv420p"]
        it, r = self.only("noisy.mov", *noise)
        self.assertEqual(it.status, "skipped", it.detail)
        self.p.scan()
        self.assertEqual(self.p.pending(Settings()), [])
        self.assertEqual(len(self.p.pending(Settings(retry_failed=True))), 1)

    def test_time_limit(self):
        self.p.scan()
        clock = [0.0]
        real = core.time.monotonic
        core.time.monotonic = lambda: clock.__setitem__(0, clock[0] + 40) or clock[0]
        try:
            r = self.p.run(Settings(**FAST, minutes=1), tested=True)
        finally:
            core.time.monotonic = real
        self.assertIn("Time limit", r["note"])
        self.assertLess(r["verified"], 2)

    def test_stop_during_the_check_and_the_checksum(self):
        for name in ("verify", "_sha256"):
            real = getattr(Project, name)

            def stop_first(p, *a, **k):
                p.stop()
                return real(p, *a, **k)
            setattr(Project, name, stop_first)
            try:
                with self.assertRaises(Stop):
                    self.convert()
            finally:
                setattr(Project, name, real)
            self.assertEqual(list(self.dir.rglob("*.h265part.mp4")), [])
            self.assertOriginalsIntact()
        self.assertEqual(self.convert()["verified"], 2)

    def test_two_folders_inside_each_other(self):
        """Converting a folder, then its parent, must not convert anything twice."""
        inner = Project(self.dir / "sub")
        self.convert(inner)
        inner.replace(["MVI_0715.MOV"])
        got = {i.rel: i.status for i in self.p.scan()}
        self.assertEqual(got, {self.a.name: "pending", "sub/MVI_0715.mp4": "hevc"})

    @unittest.skipIf(os.geteuid() == 0, "root ignores permissions")
    def test_read_only_folder(self):
        os.chmod(self.dir, 0o555)
        try:
            with self.assertRaises((Problem, OSError)):
                self.convert()
        finally:
            os.chmod(self.dir, 0o755)
        self.assertOriginalsIntact()

    def test_drive_goes_away_or_read_only(self):
        """The batch ends at once, and nothing is written where the drive used to be."""
        real = Project._encode
        away = self.dir.parent / "unplugged"

        def unplug(p, *a, **k):
            os.rename(self.dir, away)
            self.dir.mkdir()                      # the empty mount point
            return real(p, *a, **k)

        def read_only(p, *a, **k):
            raise OSError(core.errno.EROFS, "Read-only file system")
        for fault, word in ((unplug, "unplugged"), (read_only, "written")):
            Project._encode = fault
            try:
                with self.assertRaises(Problem) as e:
                    self.convert()
            finally:
                Project._encode = real
            self.assertIn(word, str(e.exception))
            if away.exists():
                self.assertEqual(list(self.dir.iterdir()), [])
                self.dir.rmdir()
                os.rename(away, self.dir)
            self.p = Project(self.dir)
            self.assertOriginalsIntact()
        self.assertEqual(self.convert()["verified"], 2)

    def test_filesystem_without_safe_rename(self):
        real = core.ctypes.CDLL

        class Old:
            def __init__(self, *a, **k):
                pass

            def renameat2(self, *a):
                core.ctypes.set_errno(core.errno.EINVAL)
                return -1
        core.ctypes.CDLL = Old
        try:
            self.convert()
            rel = self.a.name
            self.assertEqual(self.p.replace([rel]), [(rel, "")])
            other = self.a
            other.write_bytes(b"new file in the way")
            self.assertTrue(dict(self.p.undo([rel]))[rel])
            self.assertEqual(other.read_bytes(), b"new file in the way")
        finally:
            core.ctypes.CDLL = real


class Terminal(Base):
    ROOT = Path(core.__file__).resolve().parent.parent

    def h265er(self, *args, answer=""):
        return subprocess.run([sys.executable, str(self.ROOT / "h265er"), *map(str, args)],
                              capture_output=True, text=True, input=answer, timeout=300)

    def test_all_commands(self):
        r = self.h265er("convert", self.dir, "--cpu", answer="n\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(set(self.status().values()), {"pending"})
        r = self.h265er("convert", self.dir, "--cpu", answer="y\n")
        self.assertIn("2 good", r.stdout)
        self.assertIn("h265er swap", r.stdout)
        self.assertIn("Good", self.h265er("list", self.dir).stdout)
        self.assertIn("2 checked, 0 damaged", self.h265er("check", self.dir).stdout)
        self.h265er("swap", self.dir)                       # no answer means no
        self.assertOriginalsIntact()
        self.assertEqual(self.h265er("swap", self.dir, "--yes").returncode, 0)
        self.assertFalse(self.a.exists())
        self.assertEqual(self.h265er("undo", self.dir, "--yes").returncode, 0)
        self.assertOriginalsIntact()

    def test_no_gpu_changes_nothing(self):
        r = self.h265er("convert", self.dir, "--yes")
        self.assertEqual(r.returncode, 1)
        self.assertIn("--cpu", r.stdout)
        self.assertOriginalsIntact()

    def test_wrong_use(self):
        self.assertEqual(self.h265er("convert", "/nope").returncode, 1)
        self.assertEqual(self.h265er("convert").returncode, 2)
        self.assertIn(core.VERSION, self.h265er("--version").stdout)

    def test_install_and_remove(self):
        home = self.dir.parent / "home"
        home.mkdir()
        app = self.dir.parent / "50% \"odd\" $HOME `app`"
        shutil.copytree(self.ROOT, app, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        env = {**os.environ, "HOME": str(home)}
        subprocess.run([str(app / "install.sh")], check=True, env=env, capture_output=True)
        link = home / ".local/bin/h265er"
        r = subprocess.run([str(link), "--version"], capture_output=True, text=True)
        self.assertIn(core.VERSION, r.stdout)
        entry = (home / ".local/share/applications/h265er.desktop").read_text()
        line = next(l for l in entry.splitlines() if l.startswith("Exec="))
        self.assertIn('50%% \\\\"odd\\\\" \\\\$HOME \\\\`app\\\\`', line)
        subprocess.run([str(app / "install.sh"), "--remove"], check=True, env=env, capture_output=True)
        self.assertFalse(os.path.lexists(link))
        link.write_text("someone else's")
        r = subprocess.run([str(app / "install.sh")], env=env, capture_output=True)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(link.read_text(), "someone else's")


class LibraryCheck(Base):
    def test_finds_the_damaged_file(self):
        self.convert()
        out = self.p.out(self.a.name)
        size = out.stat().st_size
        with open(out, "r+b") as f:
            f.seek(size // 2)
            f.write(b"\x5a\xa5\x13" * 400)
        results = dict(Project(self.dir).check_library())
        self.assertEqual(len(results), 2)
        self.assertTrue(results[f"{CONVERTED}/{out.name}"])
        self.assertEqual(results[f"{CONVERTED}/sub/MVI_0715.mp4"], [])

    def test_finds_a_badly_damaged_file_it_has_no_record_of(self):
        self.convert()
        lib = self.dir.parent / "old library"
        lib.mkdir()
        data = bytearray(self.p.out(self.a.name).read_bytes())
        shutil.copy(self.p.out("sub/MVI_0715.MOV"), lib / "good.mp4")
        rnd = random.Random(1)
        for part in range(200, 900, 10):
            at = len(data) * part // 1000
            data[at:at + 2000] = rnd.randbytes(2000)
        (lib / "bad.mp4").write_bytes(data)
        results = dict(Project(lib).check_library())
        self.assertTrue(results["bad.mp4"])
        self.assertEqual(results["good.mp4"], [])


class NeverDeletes(unittest.TestCase):
    def test_only_one_place_can_delete(self):
        """Fails if anyone adds a delete, or a move that can overwrite, elsewhere."""
        here = Path(core.__file__).parent
        banned = {"unlink", "remove", "rmtree", "rmdir", "removedirs", "truncate", "move"}
        # tidy.erase has its own conditions and tests, see test_rescue.py.
        may = {"core.py": {("discard_own_file", "unlink"), ("rename_new", "os.rename"), ("_save_state", "os.replace")},
               "tidy.py": {("erase", "unlink")},
               "rescue.py": {("save", "os.replace"), ("report", "os.replace")},
               "sample.py": {("keep", "os.replace")}}
        names = sorted(p.name for p in here.glob("*.py"))
        self.assertIn("tidy.py", names)
        for name in names:
            tree = ast.parse((here / name).read_text("utf-8"))
            found = []
            for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
                for c in ast.walk(fn):
                    if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute):
                        if c.func.attr in banned:
                            found.append((fn.name, c.func.attr))
                        if c.func.attr in ("rename", "replace") and getattr(c.func.value, "id", "") == "os":
                            found.append((fn.name, "os." + c.func.attr))
            self.assertEqual(set(found), may.get(name, set()), name)

    def test_refuses_anything_that_isnt_its_own(self):
        with tempfile.TemporaryDirectory() as d:
            conv = Path(d) / CONVERTED
            conv.mkdir()
            orig = Path(d) / "x.MOV"
            trick = Path(d) / "x.h265part.mp4"
            finished = conv / "x.mp4"
            link = conv / "l.h265part.mp4"
            for p in (orig, trick, finished):
                p.write_bytes(b"1")
            link.symlink_to(trick)
            for p in (orig, trick, finished, link):
                with self.assertRaises(AssertionError):
                    core.discard_own_file(p, conv)
                self.assertTrue(p.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
