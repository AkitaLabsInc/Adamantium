# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the same shared-frame C protocol and viewer worker on a local map."""

import ctypes
import gc
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from sharedframe import PixelBuffers, SharedFrameSession, shared_endpoint


class EndpointTests(unittest.TestCase):
    def test_buffer_reuse_waits_for_last_slice(self):
        pool = PixelBuffers()
        data = pool.acquire(64)
        address = ctypes.addressof(data)
        view = memoryview(data).cast("B")[4:8]
        del data
        gc.collect()
        other = pool.acquire(64)
        self.assertNotEqual(ctypes.addressof(other), address)
        del view
        gc.collect()
        recycled = pool.acquire(64)
        self.assertEqual(ctypes.addressof(recycled), address)
        more = pool.acquire(64)
        del other, recycled, more
        gc.collect()
        self.assertEqual(len(pool.free), 2)
        self.assertEqual(len(pool.acquire(32)), 32)

    def test_display_requires_trusted_device(self):
        with patch.object(Path, "lstat") as lstat:
            info = lstat.return_value
            info.st_uid = info.st_gid = 0
            info.st_mode = stat.S_IFCHR | 0o640
            self.assertEqual(shared_endpoint("desktop", "gpu"),
                             Path("/dev/vmm.io/desktop.gpu"))
            for uid, gid, mode in ((1000, 0, 0o640), (0, 1000, 0o640),
                                   (0, 0, 0o660), (0, 0, 0o644), (0, 0, 0o740)):
                with self.subTest(uid=uid, gid=gid, mode=mode):
                    info.st_mode = stat.S_IFCHR | mode
                    info.st_uid, info.st_gid = uid, gid
                    self.assertIsNone(shared_endpoint("desktop", "gpu"))
            info.st_uid = info.st_gid = 0
            info.st_mode = stat.S_IFLNK | 0o640
            self.assertIsNone(shared_endpoint("desktop", "gpu"))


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
        self.assertGreater(frame.capture_ns, 0)
        self.assertLessEqual(frame.capture_ns, frame.read_ns)
        self.assertLessEqual(frame.read_ns, time.monotonic_ns())
        self.publish(8, 4, b"\x11\x22\x33\xff" * 32)
        frame = self.frame()
        self.assertEqual((frame.width, frame.height), (8, 4))
        self.assertEqual(frame.pixels, b"\x11\x22\x33\xff" * 32)

    def test_coalesce_until_consumed(self):
        from queue import Queue
        wakes = Queue()
        self.session.frame_ready = wakes.put
        self.publish(4, 4, b"\x11" * 64)
        self.assertIs(wakes.get(timeout=3), self.session)
        self.publish(4, 4, b"\x22" * 64)
        deadline = time.monotonic() + 3
        while self.session._updates < 2 and time.monotonic() < deadline:
            time.sleep(.005)
        self.assertEqual(self.frame().pixels, b"\x22" * 64)
        self.assertTrue(wakes.empty())
        self.publish(4, 4, b"\x33" * 64)
        self.assertIs(wakes.get(timeout=3), self.session)
        self.assertEqual(self.frame().pixels, b"\x33" * 64)

    def test_published_pixels_remain_stable(self):
        self.publish(4, 4, b"\x10" * 64)
        retained = self.frame().pixels[:12]
        self.assertTrue(retained.readonly)
        for value in range(1, 7):
            self.publish(4, 4, bytes([value]) * 64)
            self.assertEqual(self.frame().pixels, bytes([value]) * 64)
        self.assertEqual(retained, b"\x10" * 12)

    def test_invalid_dimensions(self):
        # The malformed guest cannot cause an oversized host allocation.
        self.publish(4, 4, b"\0" * 64)
        self.frame()
        with self.region.open("r+b") as file:
            file.seek(16)
            file.write(struct.pack("<Q", 2))
            file.seek(4096)
            file.write(struct.pack("<QQII", 4, 0, 0xffffffff, 0xffffffff))
        self.session.join(3)
        self.assertFalse(self.session.is_alive())
        self.assertIn("Invalid shared", self.session.snapshot().message)

    def test_minimized_waits_for_resume(self):
        self.publish(4, 4, b"\x11" * 64)
        self.frame()
        self.session.set_visible(False)
        time.sleep(.04)
        self.publish(4, 4, b"\x22" * 64)
        time.sleep(.05)
        self.assertIsNone(self.session.snapshot().frame)
        self.session.set_visible(True)
        self.assertEqual(self.frame().pixels, b"\x22" * 64)
        # Cleanup must also wake a sleeping reader.
        self.session.set_visible(False)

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
