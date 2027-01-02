#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the offline reuse measurement on synthetic RAM files."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


PAGE = 4096
ZERO = bytes(PAGE)
A, B, C, D, E = (bytes([n]) * PAGE for n in range(1, 6))
FIELDS = ("v pages unchanged changed zero matched unmatched matched_bytes "
          "indexed evicted checks collisions index_bytes buffer_bytes "
          "cpu_ns elapsed_ns").split()


class ReuseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name) / "base"
        cls.final = Path(tmp.name) / "final"
        cls.reuse = Path(tmp.name) / "reuse"
        cls.collision = Path(tmp.name) / "collision"
        for exe, flags in ((cls.reuse, []), (cls.collision, ["-DREUSE_TEST_COLLISION"])):
            subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-O2",
                            "-Wall", "-Wextra", "-Werror", *flags,
                            Path(__file__).with_name("reuse.c"), "-o", exe], check=True)

    def measure(self, exe, **expected):
        images = (self.base.read_bytes(), self.final.read_bytes())
        result = subprocess.run([exe, self.base, self.final], timeout=5,
                                capture_output=True, text=True, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.count("\n"), 1)
        label, *items = result.stdout.split()
        self.assertEqual(label, "REUSE")
        keys, values = zip(*(item.split("=") for item in items))
        self.assertEqual(list(keys), FIELDS)
        self.assertTrue(all(value.isdecimal() for value in values))
        data = dict(zip(keys, map(int, values)))
        self.assertEqual(data["v"], 1)
        self.assertEqual(data["pages"] * PAGE, len(images[0]))
        self.assertEqual(data["unchanged"] + data["changed"], data["pages"])
        self.assertEqual(data["zero"] + data["matched"] + data["unmatched"], data["changed"])
        self.assertEqual(data["matched_bytes"], data["matched"] * PAGE)
        self.assertEqual(data["checks"], data["matched"] + data["collisions"])
        self.assertLessEqual(data["checks"], 4 * (data["changed"] - data["zero"]))
        self.assertEqual(data["index_bytes"], 4194304)
        self.assertEqual(data["buffer_bytes"], 532480)
        for key, value in expected.items():
            self.assertEqual(data[key], value, key)
        self.assertEqual(images, (self.base.read_bytes(), self.final.read_bytes()))

    def test_exact_only(self):
        self.base.write_bytes(A + B + ZERO + ZERO + C + D)
        # Change just the last bit of a page that exists at another offset.
        self.final.write_bytes(B + A + C + ZERO + ZERO + A[:-1] + b"\0")
        for exe in (self.reuse, self.collision):
            self.measure(exe, unchanged=1, zero=1, matched=3, unmatched=1,
                         indexed=4, evicted=0)

    def test_collision_and_eviction(self):
        prefix = A + B + C + D + E
        self.base.write_bytes(prefix + ZERO + ZERO)
        self.final.write_bytes(prefix + A + E)
        self.measure(self.reuse, matched=2, evicted=0, collisions=0)
        # The forced collision evicts A. Four false candidates must all fail.
        self.measure(self.collision, matched=1, unmatched=1, indexed=5,
                     evicted=1, checks=5, collisions=4)

    def test_sparse_and_chunk_boundary(self):
        with self.base.open("wb") as f:
            f.seek(64 * PAGE)
            f.write(A)
        self.final.write_bytes(A + A + 63 * ZERO)
        self.measure(self.reuse, unchanged=62, zero=1, matched=2, indexed=1)
        self.final.write_bytes(self.base.read_bytes())
        self.measure(self.reuse, unchanged=65, changed=0, checks=0)

    def test_invalid_input(self):
        self.base.write_bytes(A)
        link = self.base.with_name("link")
        link.symlink_to(self.base)
        pipe = self.base.with_name("fifo")
        os.mkfifo(pipe)
        for value in (b"", b"x", A + B):
            self.final.write_bytes(value)
            self.reject(self.base, self.final)
        for path in (link, pipe, self.base.parent, self.base.with_name("missing")):
            self.reject(path, self.base)
            self.reject(self.base, path)
        self.reject(self.base)

    def reject(self, *args):
        result = subprocess.run([self.reuse, *args], capture_output=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")


if __name__ == "__main__":
    unittest.main()
