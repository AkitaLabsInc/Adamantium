# SPDX-License-Identifier: BSD-2-Clause
"""Exercise guest acceptance and recovery verification using synthetic devices."""

import importlib.util
import json
from pathlib import Path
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


class AcceptanceTests(unittest.TestCase):
    def test_virtualization_and_vulkan_device(self):
        self.assertEqual(vmaccept.environment({"virtualization": {"status": 1, "output": "none"}}, "Linux"),
                         "bare-metal")
        self.assertEqual(vmaccept.environment({"virtualization": {"status": 0, "output": "bhyve"}}, "Linux"),
                         "bhyve")
        self.assertEqual(vmaccept.environment({}, "Linux"), "unknown")
        self.assertEqual(vmaccept.vulkan_device("GPU0:\n deviceName = llvmpipe\nGPU1:\n deviceName = NVIDIA RTX\n", "nvidia"), 1)
        with self.assertRaises(vmaccept.AcceptanceError):
            vmaccept.vulkan_device("GPU0:\n deviceName = llvmpipe\n", "venus")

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
                    baseline = {"pci0:1:0:0": {"id": "248810de", "driver": "ppt"}}
                guest = {"version": 1, "kind": "guest", "os": name, "environment": "bhyve",
                         "passed": True, "checks": checks, "requirements": {"gpu_frames": 120}}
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
            cycle = root / "cachyos-vmm-crash.json"
            report = json.loads(cycle.read_text())
            report["cycles"][0]["guest"] = {"os": {"id": "cachyos"}}
            cycle.write_text(json.dumps(report))
            self.assertFalse(vmaccept.matrix(args))
            self.assertEqual(json.loads(output.read_text())["guests"]["cachyos"]["recovery"]["vmm-crash"]["status"], "pending")

    def test_worker_must_belong_to_runner(self):
        processes = {"output": "10 1 sh vmprofile\n11 10 bhyve bhyve -M\n"
                             "12 11 bhyve bhyve: cachyos (bhyve)\n"
                             "55 54 bhyve bhyve: cachyos\n"}
        with patch.object(vmaccept, "run", return_value=processes):
            self.assertEqual(vmaccept.worker_pid(10, "cachyos"), 12)
            self.assertIsNone(vmaccept.worker_pid(54, "cachyos"))
            self.assertIsNone(vmaccept.worker_pid(10, "another-guest"))

    def test_device_restoration_requires_identity_and_ready_ppt(self):
        baseline = {"pci0:2:0:0": {"id": "248810de", "driver": "ppt"}}
        restored = {"pci0:2:0:0": {"id": "248810de", "driver": "ppt",
                                      "available": "1", "vm": ""}}
        vmaccept.confirm_restored(baseline, restored)
        for setting, value in (("id", "ffffffff"), ("available", "0"), ("vm", "other")):
            failed = {key: dict(state, **{setting: value}) for key, state in restored.items()}
            with self.assertRaises(vmaccept.AcceptanceError):
                vmaccept.confirm_restored(baseline, failed)

    def test_guest_check_records_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            args = type("Args", (), {"os": "cachyos", "scratch": directory,
                         "pci": ["10de:2488"], "usb": ["054c:0ce6"],
                         "gpu": "nvidia", "peer": None,
                         "output": Path(directory) / "report.json"})()
            inventory = {"pci": {"output": "NVIDIA [10de:2488]"},
                         "usb": {"output": "054c:0ce6"},
                         "gpu": {"status": 0, "output": "NVIDIA, 580"},
                         "vulkan": {"status": 0, "output": "deviceName = NVIDIA GPU"}}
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
