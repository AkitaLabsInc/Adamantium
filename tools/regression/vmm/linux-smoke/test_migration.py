#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise migration verify on ordinary files without a guest or network."""

import os
from pathlib import Path
import shlex
import struct
import subprocess
import tempfile
import unittest


BLOCK = 4096
RECORDS = 1024
COUNT = 13  # Five writes before migration and eight after restore.
RUN = 0x0123456789ABCDEF


class VerifyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.binary = Path(tmp.name) / "migration"
        subprocess.run([
            *shlex.split(os.getenv("CC", "cc")), "-O2", "-Wall", "-Wextra",
            "-Werror", Path(__file__).with_name("migration.c"), "-o", cls.binary,
        ], check=True)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.image = Path(tmp.name) / "scratch.raw"
        with self.image.open("wb") as f:
            f.truncate(BLOCK * RECORDS)
            for seq in range(1, COUNT + 1):
                # Each 16-byte tuple ends with its word offset in the block.
                for word in range(0, BLOCK // 4, 4):
                    f.write(struct.pack("!QII", RUN, seq, word))

    def verify(self, path=None, count=COUNT, run=RUN, error=None):
        result = subprocess.run([
            self.binary, "verify", path or self.image, str(count), f"{run:016x}",
        ], capture_output=True, text=True, timeout=5)
        if error is None:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, f"APP VERIFY count={count} run={run:016x}\n")
        else:
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(error, result.stderr)
            self.assertEqual(result.stdout, "")

    def test_valid_records(self):
        self.verify()

    def test_stale_run(self):
        self.verify(run=RUN ^ 1, error="record 1 differs")

    def test_last_acknowledged_byte(self):
        with self.image.open("r+b") as f:
            f.seek(COUNT * BLOCK - 1)
            f.write(b"\x00")
        self.verify(error=f"record {COUNT} differs")

    def test_off_by_one(self):
        self.verify(count=COUNT + 1, error=f"record {COUNT + 1} differs")
        self.verify(count=COUNT - 1, error="invalid record count")

    def test_short_image(self):
        os.truncate(self.image, BLOCK * RECORDS - 1)
        self.verify(error="requires a 4 MiB scratch image")

    def test_non_regular_image(self):
        link = self.image.with_suffix(".link")
        link.symlink_to(self.image)
        for path in (link, self.image.parent):
            with self.subTest(path=path):
                self.verify(path, error="requires a 4 MiB scratch image")


if __name__ == "__main__":
    unittest.main()
