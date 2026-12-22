# SPDX-License-Identifier: BSD-2-Clause
"""Offline graphics reports must not turn incomplete runs into passes."""
import tempfile
from pathlib import Path
import unittest

from guest_graphics_summary import compare, read


TIMING = """VULKAN_DEVICE type=4 vendor=10005 device=0000 driver=42 api=1.4.0 name=llvmpipe
VULKAN_FRAMES 32 640x360 submit_to_fence_ns p50=10 p95=20 p99=30
"""
BOOT = """CACHY_COMPLETE
7.3.9-1-cachyos
vulkan-tools 1.4
vulkan-icd-loader 1.4
""" + TIMING + "VULKAN_WAYLAND distinct_samples=12\n"
PROTON = ("steam 1.0\n" + "a" * 64 + "  steam\nSTEAM_ELF32_LOADED\n"
          "123 experimental-11-test\nwine-11.0\n" + TIMING + "PROTON_VULKAN_PASSED\n")


def pair(extra=""):
    return "".join(BOOT + extra + f"Guest {mode} verified\n" for mode in ("reboot", "shutdown")) + "__STATUS__0\n"


class GuestGraphicsTest(unittest.TestCase):
    def parse(self, data, **kwargs):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "serial.log"
            path.write_text(data.replace("\n", "\r\r\n"))
            return read(path, **kwargs)

    def test_paired_windows_and_linux(self):
        data = pair(PROTON)
        runs = self.parse(data, proton=True)
        self.assertEqual(runs[1]["submit_to_fence_ns"]["proton"]["p95"], 20)
        self.assertEqual(runs[0]["packages"]["proton"], "experimental-11-test")
        self.assertIsNone(runs[0]["steam_offline_exit"])
        offline = self.parse(pair(PROTON + "STEAM_OFFLINE_EXIT 254\n"), proton=True)
        self.assertEqual(offline[1]["steam_offline_exit"], 254)
        with self.assertRaises(ValueError):
            self.parse(data, hardware=True)
        self.parse(data.replace("type=4", "type=2"), hardware=True)
        with self.assertRaises(ValueError):
            self.parse(pair(), proton=True)

    def test_multilib_workload(self):
        data = pair().replace(TIMING, TIMING + "VULKAN_ELF32\nlib32-vulkan-icd-loader 1.4\n" + TIMING)
        self.assertEqual(self.parse(data, multilib=True)[0]["submit_to_fence_ns"]["linux32"]["p50"], 10)
        with self.assertRaises(ValueError):
            self.parse(pair(PROTON), multilib=True)
        with self.assertRaises(ValueError):
            self.parse(data.replace("lib32-vulkan-icd-loader 1.4\n", ""))
        with self.assertRaises(ValueError):
            self.parse(pair("STEAM_OFFLINE_EXIT 0\n"))
        with self.assertRaises(ValueError):
            self.parse(data.replace("driver=42", "driver=43", 1))

    def test_incomplete_or_inconsistent(self):
        for before, after in (("p95=20", "p95=31"), ("distinct_samples=12", "distinct_samples=2"),
                              ("__STATUS__0", "__STATUS__1"), ("Guest reboot", "Guest shutdown"),
                              ("vulkan-tools 1.4", "vulkan-tools 1.5"), ("7.3.9", "7.4.1"),
                              (TIMING, ""), (TIMING, TIMING + TIMING)):
            with self.subTest(before=before), self.assertRaises(ValueError):
                self.parse(pair().replace(before, after, 1))

    def test_threshold_and_device_matching(self):
        original = self.parse(pair())
        slower = self.parse(pair().replace("p95=20", "p95=22", 1))
        self.assertFalse(compare(original, slower, 10))
        self.assertEqual(len(compare(original, slower, 9)), 1)
        for limit in (-1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                compare(original, slower, limit)
        with self.assertRaises(ValueError):
            compare(original, self.parse(pair().replace("type=4", "type=2")), 1)
        with self.assertRaises(ValueError):
            compare(original, self.parse(pair(PROTON)), 1)
