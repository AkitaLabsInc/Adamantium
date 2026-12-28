# SPDX-License-Identifier: BSD-2-Clause
"""System Monitor default page, sensor discovery and migration tests."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import systemmonitor as monitor


CORE = {"cpu/all/usage", "cpu/cpu0/usage", "memory/physical/used"}
EXTRA = {"gpu/all/usage", "network/vtnet0/upload", "network/vtnet0/network"}
TEMPLATE = r"""# Test page

[Face-1][Appearance]
Title=CPU
Title[de]=Prozessor
[Face-1][Sensors]
highPrioritySensorIds=["cpu/all/usage","cpu/cpu\\\\d+/usage"]

[Face-2][Appearance]
Title=GPU
[Face-2][Sensors]
highPrioritySensorIds=["gpu/all/usage"]
totalSensors=["gpu/all/usage"]

[Face-3][Sensors]
highPrioritySensorIds=["network/(?!all).*/upload","network/(?!all).*/ipv6address"]
totalSensors=["network/(?!all).*/network"]
[Face-3][textonly][General]
groupByTotal=true

[Face-4][Appearance]
Title=Applications

[page]
version=1
Title=Overview
[page][row-0]
isTitle=false
[page][row-0][column-0]
name=column-0
[page][row-0][column-0][section-0]
face=Face-1
[page][row-0][column-0][section-1]
isSeparator=true
face=
[page][row-0][column-0][section-2]
face=Face-2
[page][row-0][column-1]
name=column-1
[page][row-0][column-1][section-0]
face=Face-4
[page][row-1]
isTitle=true
Title=Network
[page][row-2]
isTitle=false
[page][row-2][column-0]
name=column-0
[page][row-2][column-0][section-0]
face=Face-3
"""


class SystemMonitorTests(unittest.TestCase):
    def test_inventory_only_reads_keys_not_descriptions(self):
        output = b'''
    dict entry(
       string "network/vtnet0/upload"
       struct {
          string "network/vtnet0/ipv6address"
       }
    )
    dict entry(
       string "memory/physical/used"
       struct {
          string "RAM"
       }
    )'''
        with patch.object(monitor.subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 0, stdout=output)) as run:
            self.assertEqual(monitor.inventory(), {"network/vtnet0/upload", "memory/physical/used"})
        self.assertIn("--session", run.call_args.args[0])
        self.assertIn("org.kde.ksystemstats1.allSensors", run.call_args.args[0])
        self.assertIn("timeout", run.call_args.kwargs)

    def test_guest_no_gpu_or_nic(self):
        result = monitor.adapt(TEMPLATE, CORE | {"network/all/upload"})
        for text in ("Face-2", "Face-3", "row-1", "row-2", "isSeparator", "Title=Network"):
            self.assertNotIn(text, result)
        for text in ("Title[de]=Prozessor", "face=Face-4", r"cpu/cpu\\\\d+/usage", "# Test page"):
            self.assertIn(text, result)

    def test_preserve_gpu_and_partial_network(self):
        result = monitor.adapt(TEMPLATE, CORE | EXTRA)
        for text in ("face=Face-2", "face=Face-3", "isSeparator=true", "groupByTotal=true",
                     'highPrioritySensorIds=["network/(?!all).*/upload"]'):
            self.assertIn(text, result)
        self.assertNotIn("ipv6address", result)
        result = monitor.adapt(TEMPLATE, CORE | {"network/wlan0/upload"})
        self.assertIn("groupByTotal=false", result)
        self.assertIn("totalSensors=[]", result)

    def test_upstream_page_format_change(self):
        with self.assertRaises(ValueError):
            monitor.adapt(TEMPLATE.replace("version=1", "version=2"), CORE)
        with self.assertRaises(ValueError):
            monitor.adapt(TEMPLATE.replace('["gpu/all/usage"]', 'null'), CORE)

    def test_zfs_uses_provider_io_when_volume_usage_is_missing(self):
        source = TEMPLATE.replace('["gpu/all/usage"]', '["disk/(?!all).*/used"]')
        source = source.replace('totalSensors=["disk/(?!all).*/used"]', '')
        zfs = {"disk/all/used", "disk/vtbd0/read", "disk/vtbd0/write", "disk/vtbd0/name"}
        result = monitor.adapt(source, CORE | zfs)
        self.assertIn("chartFace=" + monitor.TEXT, result)
        self.assertIn('highPrioritySensorIds=["disk/(?!all).*/read","disk/(?!all).*/write"]',
                      result)
        self.assertIn('totalSensors=["disk/(?!all).*/name"]', result)
        self.assertNotIn("/used", result)
        result = monitor.adapt(source, CORE | zfs | {"disk/ada0p1/used"})
        self.assertIn('highPrioritySensorIds=["disk/(?!all).*/used"]', result)
        self.assertNotIn("/read", result)

    def test_process_tables_do_not_require_linux_app_scopes(self):
        for chart, mode in ((monitor.APPLICATIONS, "0"), (monitor.PROCESSES, "3")):
            source = TEMPLATE.replace("Title=Applications", "chartFace=" + chart +
                                      "\nTitle=Applications\n[Face-4][" + chart +
                                      "][General]\nshowToolBar=true")
            result = monitor.adapt(source, CORE)
            self.assertNotIn(monitor.APPLICATIONS, result)
            self.assertIn("chartFace=" + monitor.PROCESSES, result)
            self.assertIn("showToolBar=true", result)
            self.assertIn("userFilterMode=" + mode, result)
            self.assertIn("sortedColumns=name,pid,usage,memory", result)
            self.assertNotIn("netInbound", result)
            self.assertNotIn("netOutbound", result)

    def test_history_embeds_its_headings_in_the_matching_chart(self):
        source = TEMPLATE.replace("Title=Overview", "Title=History")
        source = source.replace("Title=Network", "Title=Network\nTitle[de]=Netzwerk")
        source = source.replace("[Face-3][Sensors]",
                                "[Face-3][Appearance]\ntitle=Network Usage Rate\n"
                                "showTitle=false\n[Face-3][Sensors]")
        result = monitor.adapt(source, CORE | EXTRA)
        self.assertNotIn("isTitle=true", result)
        self.assertIn("showTitle=true", result)
        self.assertIn("Title=Network Usage Rate", result)
        self.assertIn("Title[de]=Netzwerk", result)
        result = monitor.adapt(source, CORE)
        self.assertNotIn("Network", result)
        self.assertNotIn("Netzwerk", result)

    def test_regenerate_our_pages_only(self):
        with tempfile.TemporaryDirectory() as temp:
            stock = Path(temp) / "history.page"
            stock.write_text(TEMPLATE)
            local = Path(temp) / "user/history.page"
            monitor.refresh(stock, local, CORE)
            self.assertNotIn("Face-2", local.read_text())
            inode = local.stat().st_ino
            monitor.refresh(stock, local, CORE)
            self.assertEqual(local.stat().st_ino, inode)
            monitor.refresh(stock, local, CORE | EXTRA)
            self.assertIn("Face-2", local.read_text())
            monitor.refresh(stock, local, CORE | EXTRA | {"network/vtnet0/ipv6address"})
            self.assertFalse(local.exists())
            local.write_text(TEMPLATE)
            monitor.refresh(stock, local, CORE)
            self.assertNotIn("Face-2", local.read_text())
            modified = local.read_text().replace("Title=CPU", "Title=My CPU")
            local.write_text(modified)
            monitor.refresh(stock, local, CORE | EXTRA)
            self.assertEqual(local.read_text(), modified)
            local.write_text("custom")
            monitor.refresh(stock, local, CORE)
            self.assertEqual(local.read_text(), "custom")
            local.unlink()
            local.symlink_to(stock)
            monitor.refresh(stock, local, CORE)
            self.assertTrue(local.is_symlink())
            self.assertEqual(stock.read_text(), TEMPLATE)

    def test_startup_retries_and_does_not_save_on_broken_dbus(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(monitor, "PAGES", Path(temp) / "plasma-systemmonitor"), \
                patch.dict(os.environ, {"XDG_DATA_HOME": temp + "/user"}), \
                patch.object(monitor.time, "sleep"), \
                patch.object(monitor, "inventory", side_effect=[
                    set(), subprocess.TimeoutExpired("dbus-send", 6), CORE, set(), set(), set()]):
            monitor.PAGES.mkdir()
            for name in ("overview.page", "history.page", "applications.page", "processes.page",
                         "custom.page"):
                (monitor.PAGES / name).write_text(TEMPLATE)
            monitor.main()
            pages = Path(temp) / "user/plasma-systemmonitor"
            expected = {"overview.page", "history.page", "applications.page", "processes.page"}
            self.assertEqual({p.name for p in pages.iterdir()}, expected)
            saved = (pages / "history.page").read_bytes()
            with self.assertRaises(SystemExit):
                monitor.main()
            self.assertEqual((pages / "history.page").read_bytes(), saved)


if __name__ == "__main__":
    unittest.main()
