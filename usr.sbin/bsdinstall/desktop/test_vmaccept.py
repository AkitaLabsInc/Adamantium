# SPDX-License-Identifier: BSD-2-Clause
"""Exercise guest acceptance and recovery verification using synthetic devices."""

import importlib.util
import json
from pathlib import Path
import tempfile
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
