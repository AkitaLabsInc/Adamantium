# SPDX-License-Identifier: BSD-2-Clause
"""Exercise guest acceptance and recovery verification using synthetic devices."""

import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


EXAMPLES = Path(__file__).resolve().parents[3] / "share" / "examples" / "bhyve"


def load_example(name):
    spec = importlib.util.spec_from_file_location(name, EXAMPLES / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


vmaccept = load_example("vmaccept")
vmbench = load_example("vmbench")
NVIDIA = """GPU1:
    vendorID = 0x10de
    deviceID = 0x2488
    deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU
    deviceName = NVIDIA RTX
"""


def gaming_pci(vm=""):
    # Capture the same fields the real host records, including a controller
    # whose native driver is restored and has no PPT sysctls.
    usb = "ppt1" if vm else "xhci0"
    replies = [f"ppt0@pci0:1:0:0: class=0x030000\n{usb}@pci0:2:0:0: class=0x0c0330"]
    for bus, unit, identity in ((1, "ppt0", "248810de"), (2, usb, "00ff1234")):
        replies.extend((identity, f"{unit} pci{bus} pcib{bus} pci0 pcib0"))
        if unit.startswith("ppt"):
            replies.extend((vm, "0" if vm else "1", "0", "1", "0"))
        replies.append("")  # Optional bridge sysctls
    with patch.object(vmaccept, "run", side_effect=[{"output": line} for line in replies]):
        return vmaccept.pci_state(["pci0:1:0:0", "pci0:2:0:0"])


class AcceptanceTests(unittest.TestCase):
    def test_fixed_rate_wakeups(self):
        raw = {"version": 1, "kind": "vmwake", "scheduled": 4, "period_us": 1000,
               "delay_ns": [800, 2020000, 1020000, 20000]}
        summary = vmbench.wakeup_summary(raw)
        self.assertEqual((summary["samples"], summary["missed"], summary["max"]), (4, 2, 2020))
        for change in ({"kind": "evdev"}, {"scheduled": 5}, {"period_us": 0},
                       {"delay_ns": [1, 1000000, 100, 0]}, {"delay_ns": [1, 2, -1, 4]},
                       {"delay_ns": [1, 2, False, 4]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                vmbench.wakeup_summary({**raw, **change})
        # Nearest rank p99.99 excludes exactly the worst of 10,000 samples.
        stats = vmbench.distribution(range(1, 10001))
        self.assertEqual((stats["p999"], stats["p9999"], stats["max"]), (9990, 9999, 10000))

    @unittest.skipUnless(shutil.which("cc"), "requires a C compiler")
    def test_wakeup_collector(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "vmwake"
            subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                            EXAMPLES / "vmwake.c", "-o", binary], check=True)
            raw = subprocess.check_output([binary, "20", "1000"])
            stats = vmbench.wakeup_summary(json.loads(raw))
            self.assertEqual((stats["period_us"], stats["samples"]), (1000, 20))
            for invalid in (("0", "1000"), ("1", "0"), ("1000001", "1000"), ("1x", "1000")):
                result = subprocess.run([binary, *invalid], capture_output=True)
                self.assertEqual(result.returncode, 2)
                self.assertFalse(result.stdout)

    def test_wakeup_targets_require_equal_schedules_and_strict_tails(self):
        def capture(target, hypervisor):
            stats = dict(vmbench.distribution([1] * 10000), period_us=1000, missed=0)
            return {"version": 1, "target": target, "workload": "timer", "settings": "pinned",
                    "inventory": {"system": "Linux",
                                  "virtualization": {"status": 0, "output": hypervisor}},
                    "measurements": {"wakeup_us": stats}}

        native, guest = capture("native", "none"), capture("guest", "bhyve")
        requirement = {"required": ["wakeup_us"],
                       "limits": {"wakeup_us.p99": {"max_exclusive": 50},
                                  "wakeup_us.p9999": {"max_exclusive": 100},
                                  "wakeup_us.missed": {"max": 0}}}
        stats = guest["measurements"]["wakeup_us"]
        stats.update(p99=49.999, p999=60, p9999=99.999, max=110)
        self.assertTrue(vmaccept.performance_evidence(native, guest, requirement)["passed"])
        for key, value in (("p99", 50), ("p9999", 100)):
            with patch.dict(stats, {key: value}):
                self.assertFalse(vmaccept.performance_evidence(native, guest, requirement)["passed"])
        with patch.dict(stats, period_us=500):
            with self.assertRaisesRegex(vmaccept.AcceptanceError, "periods"):
                vmaccept.performance_evidence(native, guest, requirement)
        with patch.dict(stats, missed=1):
            with self.assertRaisesRegex(vmaccept.AcceptanceError, "distribution"):
                vmaccept.performance_evidence(native, guest, requirement)
        with patch.dict(guest["measurements"], wakeup_us=None):
            with self.assertRaisesRegex(vmaccept.AcceptanceError, "summary"):
                vmaccept.performance_evidence(native, guest, requirement)
        with patch.dict(stats, samples=5000), patch.dict(native["measurements"]["wakeup_us"], samples=5000):
            with self.assertRaises(vmaccept.EvidencePending):
                vmaccept.performance_evidence(native, guest, requirement)

    def test_compare_old_captures(self):
        a = vmbench.distribution([5, 10])
        b = dict(a)
        del a["p9999"]
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            vmbench.compare_distribution("latency", a, b, "µs")
            self.assertNotIn("p9999", output.getvalue())
            self.assertIn("p999", output.getvalue())

    def test_smoke_wakeup_requires_one_complete_guest_run(self):
        raw = {"version": 1, "kind": "vmwake", "scheduled": 10000, "period_us": 1000,
               "delay_ns": [1000] * 10000}
        marker = b"BHYVE_LINUX_WAKEUP\r\n"
        record = json.dumps(raw).encode() + b"\r\n"
        passed = b"BHYVE_LINUX_SMOKE_PASS\r\n"
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "serial.log"
            log.write_bytes(b"host\r\n" + record + marker + record + passed)
            self.assertEqual(vmbench.smoke_wakeup(log)["p9999"], 1)
            for invalid in (marker, marker + record, passed + marker + record,
                            marker + record + passed + marker + record + passed):
                log.write_bytes(invalid)
                with self.assertRaises(ValueError):
                    vmbench.smoke_wakeup(log)

    def test_virtualization_and_vulkan_device(self):
        self.assertEqual(vmaccept.environment({"virtualization": {"status": 1, "output": "none"}}, "Linux"),
                         "bare-metal")
        self.assertEqual(vmaccept.environment({"virtualization": {"status": 0, "output": "bhyve"}}, "Linux"),
                         "bhyve")
        self.assertEqual(vmaccept.environment({}, "Linux"), "unknown")
        matches = vmaccept.vulkan_devices("GPU0:\n deviceName = llvmpipe\n" + NVIDIA, "nvidia")
        self.assertEqual(vmaccept.vulkan_device(matches), 1)
        with self.assertRaises(vmaccept.AcceptanceError):
            vmaccept.vulkan_device(vmaccept.vulkan_devices("GPU0:\n deviceName = llvmpipe\n", "venus"))

    def test_vr_compositor_delta(self):
        before = SimpleNamespace(m_nPid=31, m_nNumFramePresents=200, m_nNumDroppedFrames=5,
                                 m_nNumReprojectedFrames=10)
        after = SimpleNamespace(m_nPid=31, m_nNumFramePresents=300, m_nNumDroppedFrames=8,
                                m_nNumReprojectedFrames=15)
        result = vmbench.vr_delta(before, after)
        self.assertEqual((result["frames"], result["dropped"], result["reprojected"]), (103, 3, 5))
        after.m_nPid = 32
        with self.assertRaises(ValueError):
            vmbench.vr_delta(before, after)

    def test_performance_limits_and_provenance(self):
        native = {"version": 1, "target": "native", "workload": "game", "settings": "1080p",
                  "inventory": {"system": "Linux", "virtualization": {"status": 1, "output": "none"},
                                "gpu": {"output": "GPU 0: RTX (UUID: GPU-a-b)"}},
                  "measurements": {"frame_ms": {"p99": 10}, "latency_us": {"p99": 100}}}
        guest = json.loads(json.dumps(native))
        guest["target"] = "guest"
        guest["inventory"]["virtualization"] = {"status": 0, "output": "bhyve"}
        guest["measurements"]["frame_ms"]["p99"] = 11
        requirement = {"required": ["frame_ms", "latency_us"], "same_gpu": True,
                       "limits": {"frame_ms.p99": {"max_ratio": 1.15}, "latency_us.p99": {"max": 120}}}
        self.assertTrue(vmaccept.performance_evidence(native, guest, requirement)["passed"])
        native["inventory"]["gpu"]["output"] += "\nGPU 1 (UUID: GPU-c-d)"
        with self.assertRaises(vmaccept.EvidencePending):
            vmaccept.performance_evidence(native, guest, requirement)
        native["gpu_uuid"] = "GPU-a-b"
        self.assertTrue(vmaccept.performance_evidence(native, guest, requirement)["passed"])
        guest["measurements"]["frame_ms"]["p99"] = 20
        self.assertFalse(vmaccept.performance_evidence(native, guest, requirement)["passed"])
        guest["inventory"]["virtualization"]["output"] = "kvm"
        with self.assertRaises(vmaccept.EvidencePending):
            vmaccept.performance_evidence(native, guest, requirement)

    def test_matrix_missing_physical_runs_is_pending(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "manifest.json"
            native = root / "native.json"
            native.write_text(json.dumps({"version": 1, "kind": "guest", "os": "cachyos",
                                          "environment": "bare-metal", "passed": True,
                                          "checks": {"operating_system": True, "cpu": True, "disk_read_write": True}}))
            manifest.write_text(json.dumps({"version": 1, "guests": {"cachyos": {"report": "native.json"}}}))
            output = root / "matrix.json"
            args = SimpleNamespace(manifest=manifest, output=output, run=False, allow_crash=False)
            self.assertFalse(vmaccept.matrix(args))
            report = json.loads(output.read_text())
            self.assertEqual(set(report["guests"]), set(vmaccept.OS_NAMES))
            self.assertEqual(report["guests"]["cachyos"]["guest"]["status"], "pending")
            self.assertEqual(report["guests"]["fedora"]["recovery"]["shutdown"]["status"], "pending")
            self.assertIn("vr", report["pending_measurements"])

    def test_physical_wireless_evidence(self):
        link = dict(wpa_state="COMPLETED", key_mgmt="SAE", freq="5955", pmf="2", sae_h2e="1",
                    pairwise_cipher="GCMP-256", group_cipher="CCMP")
        wifi = dict(interface="wlan0", before=link, after=link, same_ap=True, sent=10, received=10)
        report = dict(kind="workstation", host_environment="bare-metal", host_id="id", wifi=wifi, passed=True)
        self.assertEqual(vmaccept.workstation_evidence(report)["frequency_mhz"], 5955)
        with self.assertRaisesRegex(vmaccept.AcceptanceError, "did not complete"):
            vmaccept.workstation_evidence(dict(report, passed=False))
        for changed in (dict(pmf="1"), dict(sae_h2e="0"), dict(key_mgmt="WPA2-PSK"),
                        dict(wpa_state="ASSOCIATING"), dict(sae_h2e=None), dict(pairwise_cipher="TKIP"),
                        dict(group_cipher=None)):
            bad = dict(link, **changed)
            with self.assertRaises(vmaccept.AcceptanceError):
                vmaccept.workstation_evidence(dict(report, wifi=dict(wifi, before=bad, after=bad)))
        for changed in (dict(received=9), dict(after=dict(link, freq="2412")), dict(same_ap=False)):
            with self.assertRaises(vmaccept.AcceptanceError):
                vmaccept.workstation_evidence(dict(report, wifi=dict(wifi, **changed)))
        with self.assertRaises(vmaccept.EvidencePending):
            vmaccept.workstation_evidence(dict(report, host_environment="kvm"))

    def test_wifi_redaction_and_wrong_route(self):
        with patch.object(vmaccept, "run") as run:
            run.side_effect = [{"status": 0, "output": "  interface: wlan0\n"},
                               {"output": "ssid=private\nbssid=02:11:22:33:44:55\nwpa_state=COMPLETED\nfreq=5180"}]
            _, result = vmaccept.wireless_sample("wlan0", "192.0.2.1")
            self.assertNotIn("private", str(result))
            self.assertNotIn("02:11:22:33:44:55", str(result))
            run.side_effect = [{"status": 0, "output": "  interface: em0\n"}]
            with self.assertRaisesRegex(vmaccept.AcceptanceError, "routed"):
                vmaccept.wireless_sample("wlan0", "192.0.2.1")

    def test_wireless_capture(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(vmaccept.platform, "system", return_value="FreeBSD"), \
                patch.object(vmaccept, "host_id", return_value="test-id"), \
                patch.object(vmaccept, "probe", return_value={"virtualization": {"status": 0, "output": "none"}}), \
                patch.object(vmaccept, "run") as run:
            args = SimpleNamespace(interface="wlan0", peer="192.0.2.1", output=Path(directory) / "host.json")
            link = [{"status": 0, "output": "  interface: wlan0\n"}, {"output": "wpa_state=COMPLETED\nssid=private\n"
                     "bssid=02:11:22:33:44:55\npairwise_cipher=CCMP\ngroup_cipher=CCMP\n"
                     "key_mgmt=SAE\nfreq=5955\npmf=2\nsae_h2e=1\n"}]
            run.side_effect = [*link, {"status": 0, "output": "10 packets transmitted, 10 packets received"}, *link]
            self.assertTrue(vmaccept.workstation(args))
            data = args.output.read_text()
            self.assertNotIn("private", data)
            self.assertNotIn("02:11:22:33:44:55", data)
            self.assertNotIn(args.peer, data)
            self.assertEqual(vmaccept.workstation_evidence(json.loads(data))["packets"], 10)
            other = {"output": link[1]["output"].replace("44:55", "44:66")}
            run.side_effect = [*link, {"status": 0, "output": "10 packets transmitted, 10 packets received"},
                               link[0], other]
            self.assertFalse(vmaccept.workstation(args))
            self.assertFalse(json.loads(args.output.read_text())["wifi"]["same_ap"])
            run.side_effect = [*link, subprocess.TimeoutExpired(["ping", args.peer], 30)]
            self.assertFalse(vmaccept.workstation(args))
            self.assertNotIn(args.peer, args.output.read_text())

    def test_workstation_requires_same_host_gpu_usb_and_cycle_count(self):
        config = dict(gpu="nvidia", gpu_frames=120, pci=["10de:2488"], usb=["054c:0ce6"])
        checks = dict.fromkeys(("operating_system", "cpu", "disk_read_write", "network_peer",
                                "nvidia_driver", "nvidia_vulkan", "gpu_workload",
                                "pci_10de:2488", "usb_054c:0ce6"), True)
        guest = dict(kind="guest", os="cachyos", environment="bhyve", passed=True, checks=checks,
                     requirements={"gpu_frames": 120}, gpu_pci="10de:2488")
        baseline = gaming_pci()
        cycles = [dict(number=n, guest=guest, passed=True, assigned=gaming_pci("vm1"), restored=gaming_pci())
                  for n in range(1, 34)]
        report = dict(kind="host", host_environment="bare-metal", host_id="same", expected_os="cachyos",
                      profile="gaming", mode="vmm-crash", vm="vm1", baseline=baseline, passed=True,
                      requested_cycles=len(cycles), cycles=cycles)
        args = "cachyos", "gaming", "vmm-crash", 1, config, {"host_id": "same"}
        self.assertEqual(vmaccept.recovery_evidence(report, *args)["cycles"], 33)
        with self.assertRaisesRegex(vmaccept.AcceptanceError, "Different"):
            vmaccept.recovery_evidence(dict(report, host_id="other"), *args)
        with self.assertRaises(vmaccept.EvidencePending):
            vmaccept.recovery_evidence(dict(report, cycles=cycles[:1], requested_cycles=1), *args)
        gpu = "pci0:1:0:0"
        last = cycles[-1]
        for stage, snapshot in (("baseline", baseline), ("assigned", last["assigned"]),
                                ("restored", last["restored"])):
            for field in ("path", "vm", "available", "reset_error", "needs_bus_reset"):
                with self.subTest(stage=stage, missing=field), patch.dict(snapshot[gpu]):
                    del snapshot[gpu][field]
                    with self.assertRaisesRegex(vmaccept.EvidencePending, gpu):
                        vmaccept.recovery_evidence(report, *args)
        for path in ([], ["ppt0"], ["ppt0", "pci1", ""]):
            with self.subTest(path=path), patch.dict(baseline[gpu], path=path):
                with self.assertRaisesRegex(vmaccept.EvidencePending, gpu):
                    vmaccept.recovery_evidence(report, *args)
        for change in ({"vm": "other"}, {"available": "0"}, {"reset_error": "5"}):
            with self.subTest(baseline=change), patch.dict(baseline[gpu], change):
                with self.assertRaisesRegex(vmaccept.AcceptanceError, gpu):
                    vmaccept.recovery_evidence(report, *args)
        for change in ({"class": "040300"}, {"available": "1"}, {"reset_error": "5"}, {"vm": "other"}):
            with self.subTest(change=change), patch.dict(last["assigned"][gpu], change):
                with self.assertRaisesRegex(vmaccept.AcceptanceError, gpu):
                    vmaccept.recovery_evidence(report, *args)
        with patch.dict(last["assigned"], {"pci0:1:0:1": dict(last["assigned"][gpu])}):
            with self.assertRaisesRegex(vmaccept.AcceptanceError, "PCI"):
                vmaccept.recovery_evidence(report, *args)
        with patch.dict(last["restored"][gpu], needs_bus_reset="1"):
            with self.assertRaisesRegex(vmaccept.AcceptanceError, gpu):
                vmaccept.recovery_evidence(report, *args)
        baseline["pci0:2:0:0"]["class"] = "020000"
        with self.assertRaisesRegex(vmaccept.EvidencePending, "xHCI"):
            vmaccept.recovery_evidence(report, *args)

    def test_windows_gpu_recovery_checks_every_boot_and_host_display(self):
        checks = dict.fromkeys(("operating_system", "cpu", "disk_read_write", "network_peer",
                                "windows_display", "amd_driver", "amd_vulkan", "gpu_workload",
                                "pci_1002:73bf"), True)
        config = dict(gpu="amd", gpu_frames=10, pci=["1002:73bf"])
        guest = dict(kind="guest", os="windows", environment="bhyve", passed=True, checks=checks,
                     requirements=config, gpu_pci="1002:73bf")
        display = {"id": "73bf1002", "driver": "ppt", "class": "030000"}
        baseline = {"pci0:1:0:0": display}
        assigned = {"pci0:1:0:0": dict(display, vm="vm1", available="0")}
        restored = {"pci0:1:0:0": dict(display, vm="", available="1")}
        cycles = [dict(number=n, guest=dict(guest), passed=True, assigned=assigned, restored=restored)
                  for n in (1, 2)]
        report = dict(kind="host", host_environment="bare-metal", expected_os="windows",
                      profile="windows-test", mode="shutdown", vm="vm1", baseline=baseline,
                      passed=True, requested_cycles=2, cycles=cycles)
        args = "windows", "windows-test", "shutdown", 2, config
        self.assertEqual(vmaccept.recovery_evidence(report, *args)["cycles"], 2)
        with patch.dict(checks):
            del checks["windows_display"]
            with self.assertRaisesRegex(vmaccept.EvidencePending, "windows_display"):
                vmaccept.recovery_evidence(report, *args)
        with patch.dict(display, {"class": "040300"}):
            with self.assertRaisesRegex(vmaccept.EvidencePending, "AMD display"):
                vmaccept.recovery_evidence(report, *args)
        with patch.dict(cycles[1]["guest"], gpu_pci="1002:73ff"):
            with self.assertRaisesRegex(vmaccept.AcceptanceError, "requested PCI"):
                vmaccept.recovery_evidence(report, *args)
            with patch.dict(config, pci=[]):
                with self.assertRaisesRegex(vmaccept.AcceptanceError, "Cycle 2"):
                    vmaccept.recovery_evidence(report, *args)

    def test_matrix_full_evidence_and_reset_device_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = {"version": 1, "guests": {}, "required_measurements": ["frame_ms", "latency_us", "vr"]}
            for name in vmaccept.OS_NAMES:
                checks = dict.fromkeys(("operating_system", "cpu", "disk_read_write", "network_peer"), True)
                baseline = {}
                config = {"report": f"{name}.json", "profile": name, "cycles": {}}
                if name == "cachyos":
                    checks.update(nvidia_driver=True, nvidia_vulkan=True, gpu_workload=True,
                                  **{"pci_10de:2488": True})
                    config.update(gpu="nvidia", gpu_frames=120, pci=["10de:2488"])
                    baseline = {"pci0:1:0:0": {"id": "248810de", "class": "030000", "driver": "ppt"}}
                guest = {"version": 1, "kind": "guest", "os": name, "environment": "bhyve",
                         "passed": True, "checks": checks, "requirements": {"gpu_frames": 120}}
                if name == "cachyos":
                    guest["gpu_pci"] = "10de:2488"
                (root / config["report"]).write_text(json.dumps(guest))
                for mode in vmaccept.RECOVERY_MODES if name == "cachyos" else ("shutdown",):
                    path = f"{name}-{mode}.json"
                    config["cycles"][mode] = {"report": path, "minimum": 1}
                    recovered = {"version": 1, "kind": "host", "profile": name, "vm": name,
                                 "expected_os": name, "mode": mode, "host_environment": "bare-metal",
                                 "baseline": baseline, "passed": True, "requested_cycles": 1,
                                 "cycles": [{"number": 1, "passed": True, "guest": guest,
                                             "assigned": {k: dict(v, vm=name) for k, v in baseline.items()},
                                             "restored": {k: dict(v, available="1", vm="") for k, v in baseline.items()}}]}
                    (root / path).write_text(json.dumps(recovered))
                manifest["guests"][name] = config
            native = {"version": 1, "target": "native", "workload": "vr-game", "settings": "same",
                      "inventory": {"system": "Linux", "virtualization": {"status": 1, "output": "none"},
                                    "gpu": {"output": "GPU 0 (UUID: GPU-a-b)"}},
                      "measurements": {"frame_ms": {"p99": 10}, "latency_us": {"p99": 100},
                                       "vr": {"source": "openvr-cumulative", "hmd_serial": "fixture",
                                              "refresh_hz": 90, "frames": 1000, "dropped": 2, "reprojected": 12}}}
            guest = json.loads(json.dumps(native))
            guest["target"] = "guest"
            guest["inventory"]["virtualization"] = {"status": 0, "output": "bhyve"}
            (root / "native.json").write_text(json.dumps(native))
            (root / "guest.json").write_text(json.dumps(guest))
            manifest["performance"] = [{"name": "vr", "native": "native.json", "guest": "guest.json",
                                        "same_gpu": True, "required": manifest["required_measurements"],
                                        "limits": {"frame_ms.p99": {"max_ratio": 1.1},
                                                   "latency_us.p99": {"max": 120}, "vr.dropped_pct": {"max": 1}}}]
            path = root / "manifest.json"
            path.write_text(json.dumps(manifest))
            output = root / "matrix.json"
            args = SimpleNamespace(manifest=path, output=output, run=False, allow_crash=False)
            self.assertTrue(vmaccept.matrix(args))
            args.workstation = True
            self.assertFalse(vmaccept.matrix(args))
            strict = json.loads(output.read_text())
            self.assertEqual(strict["workstation"]["status"], "pending")
            self.assertIn("wakeup_us", strict["pending_measurements"])
            args.workstation = False
            cycle = root / "cachyos-vmm-crash.json"
            report = json.loads(cycle.read_text())
            report["cycles"][0]["guest"] = {"os": {"id": "cachyos"}}
            cycle.write_text(json.dumps(report))
            self.assertFalse(vmaccept.matrix(args))
            self.assertEqual(json.loads(output.read_text())["guests"]["cachyos"]["recovery"]["vmm-crash"]["status"], "pending")

    def test_shipped_workstation_manifest(self):
        # Exercise every link in the shipped manifest with synthetic evidence.
        # Keep the generated files inside the test directory.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def save(path, **fields):
                path = root / path
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_text(json.dumps(dict(version=1, **fields)))

            manifest = json.loads((EXAMPLES / "acceptance.json").read_text())
            args = SimpleNamespace(manifest=root / "acceptance.json", output=root / "matrix.json", run=False)
            args.manifest.write_text(json.dumps(manifest))
            host = dict(host_id="fixture", host_environment="bare-metal", passed=True)
            link = dict(wpa_state="COMPLETED", key_mgmt="WPA2-PSK", freq="5180",
                        pairwise_cipher="CCMP", group_cipher="CCMP")
            save(manifest["workstation"]["report"], kind="workstation", **host, wifi=dict(
                interface="wlan0", before=link, after=link, same_ap=True, sent=10, received=10))
            for name, config in manifest["guests"].items():
                checks = dict.fromkeys(("operating_system", "cpu", "disk_read_write", "network_peer"), True)
                baseline = {}
                if name == "cachyos":
                    checks.update(nvidia_driver=True, nvidia_vulkan=True, gpu_workload=True,
                                  **{"pci_10de:2488": True, "usb_054c:0ce6": True})
                    baseline = gaming_pci()
                guest = dict(kind="guest", os=name, environment="bhyve", passed=True, checks=checks,
                             requirements={"gpu_frames": 120})
                if name == "cachyos":
                    guest["gpu_pci"] = "10de:2488"
                save(config["report"], **guest)
                assigned = gaming_pci(name) if baseline else {}
                for mode, case in config["cycles"].items():
                    cycles = [dict(number=n, guest=guest, passed=True, assigned=assigned, restored=baseline)
                              for n in range(1, case["minimum"] + 1)]
                    save(case["report"], kind="host", expected_os=name, profile=config["profile"], vm=name,
                         mode=mode, requested_cycles=len(cycles), baseline=baseline, cycles=cycles, **host)
            metrics = dict(
                wakeup_us=dict(period_us=1000, samples=100000, p50=10, p95=20, p99=30, p999=50,
                               p9999=99, max=120, missed=0),
                frame_ms=dict(p99=10), latency_us=dict(p99=100),
                hid=dict(device_id="054c:0ce6", duration_seconds=30, report_interval_us=dict(p99=1000), sync_dropped=0),
                shared_probe=dict(rate_hz=1000, scheduled=30000, roundtrip=dict(p99_us=20), missed=0),
                vr=dict(source="openvr-cumulative", hmd_serial="fixture", refresh_hz=90,
                        frames=1000, dropped=1, reprojected=2))
            for item in manifest["performance"]:
                for target, hypervisor in (("native", "none"), ("guest", "bhyve")):
                    save(item[target], target=target, workload=item["name"], settings="same",
                         inventory=dict(system="Linux", virtualization=dict(status=0, output=hypervisor),
                                        gpu=dict(output="GPU 0 (UUID: GPU-a-b)")),
                         measurements={key: metrics[key] for key in item["required"]})
            self.assertTrue(vmaccept.matrix(args), args.output.read_text())
            # Same host, profile name and GPU model, but a different slot or
            # USB controller for one run cannot qualify the whole system.
            modes = manifest["guests"]["cachyos"]["cycles"]
            capture = root / modes["poweroff"]["report"]
            original = capture.read_text()
            for old, new in (("pci0:1:0:0", "pci0:3:0:0"), ("00ff1234", "00ef1234"),
                             ('"vm": "cachyos"', '"vm": "other"')):
                with self.subTest(change=old):
                    capture.write_text(original.replace(old, new))
                    self.assertFalse(vmaccept.matrix(args))
                    result = json.loads(args.output.read_text())["guests"]["cachyos"]["recovery"]
                    self.assertEqual(result["poweroff"]["status"], "failed")
                    self.assertIn("configuration", result["poweroff"]["reason"])
                    self.assertEqual(result["shutdown"]["status"], "passed")
                    self.assertEqual(result["vmm-crash"]["status"], "passed")
            capture.write_text(original)
            # A local relaxation of the manifest cannot lower the Workstation gate.
            wake = next(p for p in manifest["performance"] if p["name"] == "wakeup")
            wake["limits"]["wakeup_us.p9999"] = {"max": 1000}
            args.manifest.write_text(json.dumps(manifest))
            capture = root / wake["guest"]
            sample = json.loads(capture.read_text())
            sample["measurements"]["wakeup_us"]["p9999"] = 100
            capture.write_text(json.dumps(sample))
            self.assertFalse(vmaccept.matrix(args))
            self.assertEqual(json.loads(args.output.read_text())["performance"]["wakeup"]["status"], "failed")

    def test_worker_must_belong_to_runner(self):
        processes = {"output": "10 1 sh vmprofile\n11 10 bhyve bhyve -M\n"
                             "12 11 bhyve bhyve: cachyos (bhyve)\n"
                             "55 54 bhyve bhyve: cachyos\n"}
        with patch.object(vmaccept, "run", return_value=processes):
            self.assertEqual(vmaccept.worker_pid(10, "cachyos"), 12)
            self.assertIsNone(vmaccept.worker_pid(54, "cachyos"))
            self.assertIsNone(vmaccept.worker_pid(10, "another-guest"))

    def test_device_restoration_requires_identity_and_ready_ppt(self):
        baseline = {"pci0:2:0:0": {"id": "248810de", "driver": "ppt", "path": ["ppt0", "pci2", "pcib1"]}}
        restored = {"pci0:2:0:0": {"id": "248810de", "driver": "ppt",
                                      "path": ["ppt3", "pci2", "pcib1"], "available": "1", "vm": ""}}
        vmaccept.confirm_restored(baseline, restored)
        for setting, value in (("id", "ffffffff"), ("available", "0"), ("vm", "other"),
                               ("reset_error", "5"), ("needs_bus_reset", "1"),
                               ("path", ["ppt3", "pci2", "pcib9"])):
            failed = {key: dict(state, **{setting: value}) for key, state in restored.items()}
            with self.subTest(setting=setting), self.assertRaises(vmaccept.AcceptanceError):
                vmaccept.confirm_restored(baseline, failed)

    def test_report_closed_before_windows_replace(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "guest.json"
            target.write_text("old")
            staging = tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False)

            def replace(source, destination):
                self.assertTrue(staging.closed)
                self.assertEqual(json.loads(source.read_text()), {"passed": False})
                self.assertEqual(destination, target)
                raise PermissionError

            with patch.object(vmaccept.tempfile, "NamedTemporaryFile", return_value=staging), \
                 patch.object(vmaccept.os, "replace", side_effect=replace):
                with self.assertRaises(PermissionError):
                    vmaccept.save_report(target, {"passed": False})
            self.assertEqual(target.read_text(), "old")
            self.assertFalse(Path(staging.name).exists())

    def test_guest_check_records_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            args = type("Args", (), {"os": "cachyos", "scratch": directory,
                         "pci": ["10de:2488"], "usb": ["054c:0ce6"],
                         "gpu": "nvidia", "peer": None,
                         "output": Path(directory) / "report.json"})()
            inventory = {"pci": {"output": "NVIDIA [10de:2488]"},
                         "usb": {"output": "054c:0ce6"},
                         "gpu": {"status": 0, "output": "NVIDIA, 580"},
                         "vulkan": {"status": 0, "output": NVIDIA}}
            with patch.object(vmaccept, "guest_os", return_value="cachyos"), \
                 patch.object(vmaccept.platform, "system", return_value="Linux"), \
                 patch.object(vmaccept, "probe", return_value=inventory):
                self.assertTrue(vmaccept.guest_check(args))
                report = json.loads(args.output.read_text())
                self.assertTrue(report["passed"])
                inventory["usb"]["output"] = ""
                self.assertFalse(vmaccept.guest_check(args))
                report = json.loads(args.output.read_text())
                self.assertFalse(report["checks"]["usb_054c:0ce6"])

    def test_hid_distribution(self):
        self.assertEqual(vmbench.distribution([1, 2, 3])["p99"], 3)
        with self.assertRaises(ValueError):
            vmbench.distribution([-1, 5])

    def test_guest_venus_driver_negotiation(self):
        with tempfile.TemporaryDirectory() as directory:
            args = type("Args", (), {"os": "cachyos", "scratch": directory,
                         "pci": [], "usb": [], "gpu": "venus", "peer": None,
                         "output": Path(directory) / "report.json"})()
            with patch.object(vmaccept, "guest_os", return_value="cachyos"), \
                 patch.object(vmaccept.platform, "system", return_value="Linux"), \
                 patch.object(vmaccept, "probe") as probe:
                for status, output, expected in (
                    (0, "driverID = DRIVER_ID_MESA_VENUS", True),
                    (0, "driverName = venus", True),
                    (0, "driverID = DRIVER_ID_MESA_LLVMPIPE", False),
                    (1, "driverName = venus", False),
                ):
                    probe.return_value = {"vulkan": {"status": status, "output": output}}
                    self.assertEqual(vmaccept.guest_check(args), expected)
                    report = json.loads(args.output.read_text())
                    self.assertEqual(report["checks"]["venus_vulkan"], expected)


if __name__ == "__main__":
    unittest.main()
