# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the same shared-frame C protocol and viewer worker on a local map."""

from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import time
import unittest

from sharedframe import SharedFrameSession


class FrameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory()
        cls.root = Path(cls.work.name)
        source = Path(__file__).resolve().parents[3] / "share/examples/bhyve/vmframe.c"
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("C compiler unavailable")
        cls.producer = cls.root / "vmframe"
        cls.library = cls.root / "vmframe.so"
        subprocess.run([cc, "-std=c11", "-O2", str(source), "-o", str(cls.producer)], check=True)
        subprocess.run([cc, "-std=c11", "-O2", "-shared", "-fPIC", "-DVMFRAME_LIBRARY",
                        str(source), "-o", str(cls.library)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.work.cleanup()

    def setUp(self):
        self.region = self.root / "region"
        with self.region.open("wb") as file:
            file.truncate(1024 * 1024)
        self.session = SharedFrameSession(self.region, 1024 * 1024, self.library)
        self.session.start()
        self.addCleanup(self.stop_reader)

    def stop_reader(self):
        self.session.stop()
        self.session.join(3)
        self.assertFalse(self.session.is_alive())

    def frame(self):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            status = self.session.snapshot()
            if status.frame is not None:
                return status.frame
            if not self.session.is_alive():
                self.fail(status.message)
            time.sleep(.005)
        self.fail("shared frame did not arrive")

    def publish(self, width, height, frames):
        subprocess.run([str(self.producer), "publish", str(self.region), "1",
                        str(width), str(height)], input=frames, check=True)

    def test_latest_and_restart(self):
        first = b"\x00\x00\xff\xff" * 16
        latest = b"\xff\x00\x00\xff" * 16
        self.publish(4, 4, first + latest)
        frame = self.frame()
        if frame.pixels != latest:
            frame = self.frame()
        self.assertEqual(frame.pixels, latest)
        self.publish(8, 4, b"\x11\x22\x33\xff" * 32)
        frame = self.frame()
        self.assertEqual((frame.width, frame.height), (8, 4))
        self.assertEqual(frame.pixels, b"\x11\x22\x33\xff" * 32)

    def test_invalid_dimensions(self):
        # The malformed guest cannot cause an oversized host allocation.
        self.publish(4, 4, b"\0" * 64)
        self.frame()
        span = ((1024 * 1024 - 4096) // 2) & ~63
        with self.region.open("r+b") as file:
            file.seek(16)
            file.write(struct.pack("<Q", 2))
            file.seek(4096)
            file.write(struct.pack("<QQII", 4, 0, 0xffffffff, 0xffffffff))
        self.session.join(3)
        self.assertFalse(self.session.is_alive())
        self.assertIn("Invalid shared", self.session.snapshot().message)

    def test_unavailable_scanout(self):
        self.publish(4, 4, b"\x11" * 64)
        self.frame()
        with self.region.open("r+b") as file:
            file.seek(16)
            file.write(struct.pack("<Q", 0))
        deadline = time.monotonic() + 3
        while self.session.snapshot().connected and time.monotonic() < deadline:
            time.sleep(.005)
        self.assertFalse(self.session.snapshot().connected)
        self.assertTrue(self.session.is_alive())
        self.publish(4, 4, b"\x22" * 64)
        self.assertEqual(self.frame().pixels, b"\x22" * 64)


if __name__ == "__main__":
    unittest.main()
