# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Manual offline controls for the pinned #45 camera benchmark."""
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
import prepare_macos_camera as prep
import measure_macos_camera as bench


class CameraInput(unittest.TestCase):
    def test_pins(self):
        digests = [bytes.fromhex(s) for s in prep.SOURCES]
        self.assertEqual(len(set(digests)), 32)
        self.assertEqual(hashlib.sha256(b"".join(digests)).hexdigest(),
                         "fd6fd66f292676492145866d4cbda3194216c32eea9129262b1c0aafd77ce9b2")
        self.assertEqual(prep.CLIP, "a26c9627c86f048d1c64d5b3e7572a9be9280f27568e218887a30590b57d4931")

    def test_transfer(self):
        # Exact integer comparison at each half-step of the 8-bit result.
        # All positive finite half values below 1 have denominator 2**24.
        d = 2 ** 24
        for word, got in enumerate(prep.TABLE):
            e, f = (word >> 10) & 31, word & 1023
            if e == 31:
                self.assertIsNone(got)
            elif word & 0x8000:
                self.assertEqual(got, 0)
            elif word >= 0x3c00:
                self.assertEqual(got, 255)
            else:
                n = (1024 + f) << (e - 1) if e else f
                if 1000 * n < 18 * d:
                    self.assertEqual(got, (9 * 255 * n + d) // (2 * d))
                else:
                    # Invert the transfer at the two rounding boundaries.
                    # Raising to 20 removes the fractional exponent 9/20.
                    v = (1099 * 510) ** 20 * n ** 9
                    t = 99 * 510 + 2000 * got
                    self.assertLessEqual((t - 1000) ** 20 * d ** 9, v)
                    self.assertLess(v, (t + 1000) ** 20 * d ** 9)
        self.assertEqual(len(prep.TABLE), 65536)

    def test_crop_and_channel_order(self):
        row = bytearray(3 * 8192)
        for c, value in enumerate((0.25, 0.5, 1.0)):
            for x in (127, 128, 3967, 3968):
                struct.pack_into("<e", row, 8192 * c + 2 * x, value)
        expected = bytes((125, 180, 255, 255))
        self.assertEqual(prep.row_bgra(memoryview(row)),
                         expected + b"\0\0\0\xff" * 3838 + expected)
        struct.pack_into("<e", row, 128 * 2, float("inf"))
        with self.assertRaises(ValueError):
            prep.row_bgra(memoryview(row))

    def test_wrong_input_and_existing_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "clip.bgra"
            src = root / "02_3a_00640.exr"
            for entry in ("directory", "fifo"):
                item = root / entry
                if entry == "directory":
                    item.mkdir()
                else:
                    os.mkfifo(item)
                with self.assertRaises((ValueError, OSError)):
                    prep.read_picture(item, prep.SOURCES[0])
            for shape in ("short", "wrong", "long", "symlink"):
                if shape == "symlink":
                    src.rename(root / "actual")
                    src.symlink_to("actual")
                else:
                    with src.open("wb") as file:
                        file.truncate(53119147 + {"short": -1, "wrong": 0, "long": 1}[shape])
                with self.assertRaises(OSError if shape == "symlink" else ValueError):
                    prep.prepare(root, out)
                self.assertFalse(out.exists())
            out.write_bytes(b"keep")
            with self.assertRaises(FileExistsError):
                prep.prepare(root, out)
            self.assertEqual(out.read_bytes(), b"keep")


class CameraProcess(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("HYPERCINE_CAMERA_PROBE"), "optional compiled Mac reader")
    def test_bad_arguments_and_files(self):
        def refuse(args, expected):
            proc = subprocess.run([os.environ["HYPERCINE_CAMERA_PROBE"], *args],
                                  capture_output=True, timeout=30)
            self.assertEqual((proc.returncode, proc.stdout, proc.stderr),
                             (1, b"", ("FAIL " + expected + "\n").encode("ascii")))

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "no camera.bgra"
            args = [src, "filmscan1", "full", "serial", "cpu"]
            for invalid in (args[:-1], args + ["extra"]):
                refuse(invalid, "expected CLIP QUALITY full|off serial|overlap cpu|metal")
            for i in range(1, 5):
                refuse(args[:i] + ["invalid"] + args[i+1:], "profile" if i == 1 else "option")
            refuse(args, "camera benchmark")
            refuse([tmp, *args[1:]], "camera benchmark")
            for n in (-1, 1, 0):
                with src.open("wb") as file:
                    file.truncate(32 * prep.FRAME_BYTES + n)
                refuse(args, "camera benchmark" if n else "clip SHA")
            link = Path(tmp) / "alias"
            link.symlink_to(src.name)
            refuse([link, *args[1:]], "linked input")
            fifo = Path(tmp) / "pipe"
            os.mkfifo(fifo)
            refuse([fifo, *args[1:]], "camera benchmark")


class CameraReports(unittest.TestCase):
    def test_schedule(self):
        plan = list(bench.jobs())
        self.assertEqual(len(plan), 120)
        self.assertEqual(plan[0], ("filmscan1", "full", "serial", "cpu"))
        for q in bench.QUALITIES:
            for mode in bench.MODES:
                orders = [j[3] for j in plan if j[:3] == (q, *mode)]
                self.assertEqual(len(orders), 5)
                self.assertEqual(set(orders), {"cpu", "metal"})
        self.assertEqual(bench.stats(list(range(20, 0, -1))),
                         dict(n=20, minimum=1, maximum=20, mean=10.5, p50=10, p95=19))
        with self.assertRaises(ValueError):
            bench.summarize([])
        with self.assertRaises(ValueError):
            bench.distinct([("fill", 1), ("fill", 1)])

    def test_rejections(self):
        # Fabricated counters are used only to isolate the checker.
        # The real CLI pins must reject them before any local test override.
        from unittest.mock import patch
        q = "filmscan1"
        job = (q, "full", "serial", "cpu")
        frames = [dict(index=i, cpu_ms=2, metal_ms=1, input="11" * 32, packet="22" * 32,
                       bytes=64, limiter=0, previous=64 if i else 0, over=0,
                       tables="33" * 32, coefficients="44" * 32) for i in range(32)]
        run = dict(quality=q, hash="full", schedule="serial", first="cpu", clip=prep.CLIP, equal=True,
                   cpu_wall=65, metal_wall=33, fill=0, workspace=126489600, device_peak=1, rss=1,
                   frames=frames, end=[32, 0, 64, 0], stage_ms=dict.fromkeys(bench.STAGES, 1),
                   power=[[0, 0], [1, 0], [1, 1]],
                   dispatch=dict(commands=32, waits=32, color=32, wavelets=864, uploads=32,
                                 overlapped_uploads=0, upload_bytes=32 * prep.FRAME_BYTES, readbacks=0,
                                 readback_bytes=0, buffers=42, generation=1))
        trace = b"".join(struct.pack("<5I", i, 64, 0, 64 if i else 0, 0) +
                         bytes.fromhex("11" * 32 + "22" * 32 + "33" * 32) for i in range(32))
        pins = (hashlib.sha256(trace).hexdigest(), hashlib.sha256(b"D" * 1024).hexdigest())
        with self.assertRaisesRegex(ValueError, "CPU reference"):
            bench.check(run, job)
        with patch.dict(bench.EXPECTED, {q: pins}):
            bench.check(run, job)
            for target, key, wrong in [
                    (run, "equal", 1), (run, "clip", "00" * 32), (run, "first", "metal"),
                    (run, "power", [[0, 0]]), (run, "power", [[0, 0], [4, 0], [0, 0]]),
                    (run, "power", [[0, 0], [0, True], [0, 0]]),
                    (run, "end", [32, 0, 63, 0]), (run, "rss", True), (run, "fill", 1),
                    (run, "metal_wall", 31), (run["stage_ms"], "wait", float("nan")),
                    (run["stage_ms"], "hash", 0), (run["stage_ms"], "gpu_batch", 0),
                    (run["stage_ms"], "entropy", 0),
                    (run["dispatch"], "commands", 31), (run["dispatch"], "readbacks", False),
                    (frames[1], "index", 0), (frames[1], "previous", 0),
                    (frames[0], "cpu_ms", -1), (frames[-1], "metal_ms", float("inf")),
                    (frames[2], "packet", "ab" * 32), (frames[3], "coefficients", "-"),
                    (frames[4], "tables", "cd" * 32), (frames[5], "input", "ef" * 32)]:
                with self.subTest(key=key), patch.dict(target, {key: wrong}):
                    with self.assertRaises(ValueError):
                        bench.check(run, job)
            bench.check(run, job)


if __name__ == "__main__":
    unittest.main()
