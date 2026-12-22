# SPDX-License-Identifier: BSD-2-Clause
"""Check that incomplete or duplicated serial data cannot bias the ZFS report."""

from pathlib import Path
import tempfile
import unittest

from guest_storage_summary import trial


def recording():
    lines = ["STORAGE_READ image qd1 9999 10 20 30", "STORAGE_ARC start",
             "kstat.zfs.misc.arcstats.c_max: 134217728", "kstat.zfs.misc.arcstats.misses: 100"]
    for phase in ("write", "recover"):
        lines.append(f"STORAGE_HOST_RTT_MS {phase} 300 0.05 0.11 0.15")
        for guest in (0, 1):
            lines.append(f"STORAGE_GUEST {guest} {phase}")
            for disk in ("image", "zvol"):
                if phase == "write":
                    for style in ("qd1", "qd8", "buffered", "repeat"):
                        lines.append(f"STORAGE_READ {disk} {style} 1500 100 150 210000")
                    lines.extend([f"STORAGE_RESET_PASS {disk}", f"STORAGE_TRIM_PASS {disk}"])
                else:
                    lines.append(f"STORAGE_RECOVERY_PASS {disk}")
        lines.append(f"STORAGE_ARC {phase}")
        if phase == "recover":
            lines.extend(["kstat.zfs.misc.arcstats.c_max: 134217728", "kstat.zfs.misc.arcstats.misses: 123"])
        lines.append(f"{phase} verified")
    return "\r\r\n".join(lines + ["__STATUS__0"])


class StorageSummaryTest(unittest.TestCase):
    def parse(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "serial.log")
            path.write_text(text)
            return trial(path)

    def test_ignore_progress_and_subtract_baseline(self):
        cap, result, rows = self.parse(recording())
        self.assertEqual((cap, result["arc_misses"]), (134217728, 23))
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows["image/qd1"], [(1500, 210), (1500, 210)])

    def test_incomplete_results(self):
        for field in ("STORAGE_TRIM_PASS image", "STORAGE_RESET_PASS zvol", "STORAGE_RECOVERY_PASS image",
                      "STORAGE_GUEST 1 write", "STORAGE_READ image buffered", "__STATUS__0"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.parse(recording().replace(field, "", 1))

    def test_reject_duplicate_or_invalid_results(self):
        for old, new in [("STORAGE_READ image qd8", "STORAGE_READ image qd1"),
                         ("1500 100", "nan 100"), ("0.11 0.15", "0.12 0.05"),
                         ("misses: 123", "misses: 75")]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                self.parse(recording().replace(old, new, 1))


if __name__ == "__main__":
    unittest.main()
