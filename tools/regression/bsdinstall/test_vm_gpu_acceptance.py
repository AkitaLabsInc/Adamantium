# SPDX-License-Identifier: BSD-2-Clause
"""GPU selection for the guest acceptance check, with no live device access."""

from argparse import Namespace
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


EXAMPLES = Path(__file__).resolve().parents[3] / "share/examples/bhyve"
spec = importlib.util.spec_from_file_location("vmaccept", EXAMPLES / "vmaccept.py")
vmaccept = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vmaccept)

NVIDIA = """GPU2:
    deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU
    deviceName = NVIDIA RTX 3070
    driverName = NVIDIA
"""
VENUS = """GPU1:
    deviceType = PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU
    deviceName = Virtio-GPU Venus (NVIDIA RTX 3070)
    driverID = DRIVER_ID_MESA_VENUS
"""


class GuestGpuAcceptance(unittest.TestCase):
    def guest(self, gpu, summary, status=0, driver="NVIDIA RTX 3070, 580.00, 00000000:00:05.0"):
        args = Namespace(os="cachyos", pci=[], usb=[], gpu=gpu, scratch=None,
                         output="-", peer=None, gpu_frames=None if gpu == "virgl" else 10)
        renderer = "gl" if gpu == "virgl" else "vulkan"
        inventory = {"gpu": {"status": 0, "output": driver},
                     renderer: {"status": status, "output": summary}}
        workload = {"gpu_workload": {"status": 0}}
        with patch.object(vmaccept, "probe", side_effect=[inventory, workload]) as probe, \
                patch.object(vmaccept, "guest_os", return_value="cachyos"), \
                patch.object(vmaccept.platform, "system", return_value="Linux"), \
                patch.object(vmaccept, "disk_check", return_value=True), \
                patch.object(vmaccept, "save_report") as save:
            vmaccept.guest_check(args)
        command = probe.call_args.args[0].get("gpu_workload")
        return save.call_args.args[1], command

    def test_virtual_adapter_with_host_name_is_separate_from_passthrough(self):
        for gpu, index in (("nvidia", "2"), ("venus", "1")):
            with self.subTest(gpu=gpu):
                report, command = self.guest(gpu, VENUS + NVIDIA)
                self.assertTrue(report["passed"], report)
                self.assertEqual(command[command.index("--gpu_number") + 1], index)

    def test_do_not_launch_cube_for_failed_or_software_vulkan(self):
        for gpu, summary, status in (
                ("nvidia", NVIDIA, 1), ("nvidia", VENUS, 0),
                ("nvidia", NVIDIA.replace("DISCRETE_GPU", "CPU"), 0),
                ("venus", VENUS.replace("NVIDIA RTX 3070", "llvmpipe"), 0)):
            with self.subTest(gpu=gpu, summary=summary, status=status):
                report, command = self.guest(gpu, summary, status)
                self.assertFalse(report["checks"][gpu + "_vulkan"])
                self.assertFalse(report["checks"]["gpu_workload"])
                self.assertIsNone(command)

    def test_empty_nvidia_inventory_does_not_count_as_a_driver(self):
        report, command = self.guest("nvidia", NVIDIA, driver="No devices were found")
        self.assertFalse(report["checks"]["nvidia_driver"])
        self.assertIsNone(command)

    def test_virgl_requires_successful_glxinfo(self):
        for status in (0, 1):
            report, command = self.guest("virgl", "OpenGL renderer string: virgl", status)
            self.assertEqual(report["checks"]["virgl_renderer"], status == 0)
            self.assertIsNone(command)

    def test_multiple_direct_gpus_require_unambiguous_workload(self):
        report, command = self.guest("nvidia", NVIDIA + NVIDIA.replace("GPU2:", "GPU3:"))
        self.assertTrue(report["checks"]["nvidia_vulkan"])
        self.assertFalse(report["checks"]["gpu_workload"])
        self.assertIsNone(command)
