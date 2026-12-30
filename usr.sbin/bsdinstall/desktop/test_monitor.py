# SPDX-License-Identifier: BSD-2-Clause
"""System Monitor default page, sensor discovery and migration tests."""

import json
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

    def test_aggregate_disk_and_unrelated_history_title(self):
        source = TEMPLATE.replace('["gpu/all/usage"]', '["disk/(?!all).*/used"]')
        result = monitor.adapt(source, CORE | {"disk/all/read", "disk/all/write"})
        self.assertIn('highPrioritySensorIds=["disk/all/read","disk/all/write"]', result)
        self.assertIn("chartFace=" + monitor.TEXT, result)
        # The unavailable Network row must not relabel the next CPU chart.
        extra = TEMPLATE[TEMPLATE.index("[page][row-2]"):].replace("row-2", "row-3").replace("Face-3", "Face-1")
        result = monitor.adapt(source + extra, CORE)
        self.assertIn("row-3", result)
        self.assertNotIn("Title=Network", result)

    def test_process_tables_do_not_require_linux_app_scopes(self):
        for chart in (monitor.APPLICATIONS, monitor.PROCESSES):
            source = TEMPLATE.replace("Title=Applications", "chartFace=" + chart +
                                      "\nTitle=Applications\n[Face-4][" + chart +
                                      "][General]\nshowToolBar=true")
            result = monitor.adapt(source, CORE)
            self.assertNotIn(monitor.APPLICATIONS, result)
            if chart == monitor.APPLICATIONS:
                self.assertIn("chartFace=" + monitor.WINDOWS, result)
                self.assertIn("Title=Applications", result)
                self.assertNotIn("My Processes", result)
                self.assertNotIn(monitor.PROCESSES, result)
            else:
                self.assertIn("chartFace=" + monitor.PROCESSES, result)
                self.assertIn("showToolBar=true", result)
                self.assertIn("userFilterMode=3", result)
                self.assertIn("sortedColumns=name,pid,usage,memory", result)
            self.assertNotIn("netInbound", result)
            self.assertNotIn("netOutbound", result)

    def test_applications_page_preserves_edited_legacy_defaults(self):
        with tempfile.TemporaryDirectory() as dest:
            stock = Path(dest) / "applications.page"
            local = Path(dest) / "personal.page"
            stock.write_text(TEMPLATE.replace("Title=Overview", "Title=Applications")
                             .replace("Title=Applications\n\n[page]", "chartFace=" +
                                      monitor.APPLICATIONS + "\n\n[page]"))
            old = monitor.stamped(b"[page]\nversion=1\nTitle=My Processes\n")
            local.write_bytes(old + b"priority=5\n")
            monitor.refresh(stock, local, CORE)
            self.assertEqual(local.read_bytes(), old + b"priority=5\n")
            local.write_bytes(old)
            monitor.refresh(stock, local, CORE)
            self.assertIn("chartFace=" + monitor.WINDOWS, local.read_text())
            self.assertIn("Title=Applications", local.read_text())

    def test_concurrent_first_write_preserves_other_writer(self):
        with tempfile.TemporaryDirectory() as dest:
            stock = Path(dest) / "applications.page"
            local = Path(dest) / "personal.page"
            stock.write_text(TEMPLATE)

            def publish_other_page(temp, path):
                path.write_text("User's page")
                raise FileExistsError()

            with patch.object(monitor.os, "link", side_effect=publish_other_page):
                monitor.refresh(stock, local, CORE)
            self.assertEqual(local.read_text(), "User's page")
            self.assertEqual(set(Path(dest).iterdir()), {stock, local})

    def test_memory_charts_use_native_page_counts_and_keep_swap(self):
        sensors = CORE | {"memory/physical/total", "memory/swap/used"}
        for ids, kept in (('"memory/physical/used"', '[]'),
                          ('"memory/physical/used","memory/swap/used"', '["memory/swap/used"]')):
            source = TEMPLATE.replace('["gpu/all/usage"]', '[' + ids + ']')
            result = monitor.adapt(source, sensors)
            self.assertIn("chartFace=org.adamantium.memory", result)
            self.assertIn("highPrioritySensorIds=" + kept, result)
            self.assertNotIn("memory/physical/used", result)
        source = TEMPLATE.replace("gpu/all/usage", "memory/swap/used")
        self.assertNotIn(monitor.MEMORY, monitor.adapt(source, sensors))

    def test_freebsd_memory_sample(self):
        try:
            from PyQt6.QtQml import QJSEngine
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("Qt 6 required")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        engine = QJSEngine(app)
        script = Path(__file__).with_name("MemorySample.js").read_text()
        parse = engine.evaluate(script + "\nparse")
        def sample(text):
            return parse.call([engine.toScriptValue(text)]).toVariant()
        self.assertEqual(sample("8530890752\n4096\n1425379\n120796\n"),
                         {"total": 8530890752, "used": 8530890752 - 4096 * (1425379 + 120796)})
        self.assertEqual(sample("4096 4096 0 0"), {"total": 4096, "used": 4096})
        for text in ("", "0 4096 0 0", "4096 0 0 0", "4096 4096 1 1",
                     "4096 4096 0", "4096 4096 -1 0", "4096 4096 0 failed"):
            self.assertIsNone(sample(text))

    def test_grouping_and_sorting(self):
        # Execute the same JavaScript as the sensor face in Qt's engine.
        try:
            from PyQt6.QtQml import QJSEngine
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("Qt 6 required")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        engine = QJSEngine(app)
        code = Path(__file__).with_name("ApplicationGroups.js").read_text()
        result = engine.evaluate(code + """
            const tasks = [{pid: 10, id: "konsole", name: "Terminal"},
                           {pid: 10, id: "konsole", name: "Terminal"},
                           {pid: 12, id: "konsole", name: "Terminal"},
                           {pid: 13, id: "editor", name: "Editor"},
                           {pid: 99, id: "otherUser", name: "Other"}]
            const data = new Map([
                [15, {parent: 14, cpu: 10, memory: 2}],
                [14, {parent: 11, cpu: 0, memory: 1}],
                [10, {parent: 1, cpu: 2, memory: 20}],
                [11, {parent: 10, cpu: 3, memory: 7}],
                [12, {parent: 1, cpu: 4, memory: 10}],
                [13, {parent: 11, cpu: 6, memory: 100}],
                [20, {parent: 21, cpu: 1, memory: 10}],
                [21, {parent: 20, cpu: 1, memory: 10}],
                [22, {parent: 99, cpu: 1, memory: 10}],
            ])
            const apps = applications(tasks, data)
            const byCpu = sorted(apps, "", "cpu", false)
            const missing = applications([{pid: 5}], new Map([[5, {name: "App"}]]))
            const fallback = programs(new Map([
                [1, {name: "app", cpu: 12, memory: 4}],
                [2, {name: "app", cpu: 8, memory: 3}],
            ]))[0]
            JSON.stringify([byCpu.map(item => [item.name, item.cpu, item.memory, item.count]),
                            sorted(apps, "  ED ", "name", true).map(item => item.name),
                            sorted(apps, "", "memory", false)[0].name, missing[0].memory,
                            [fallback.name, fallback.count, fallback.cpu, fallback.memory]])
        """)
        self.assertFalse(result.isError(), result.toString())
        self.assertEqual(json.loads(result.toString()),
                         [[["Terminal", 19, 40, 5], ["Editor", 6, 100, 1]], ["Editor"], "Editor",
                          None, ["app", 2, 20, 7]])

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
