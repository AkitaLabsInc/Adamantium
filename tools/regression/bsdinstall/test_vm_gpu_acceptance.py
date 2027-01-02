# SPDX-License-Identifier: BSD-2-Clause
"""GPU selection for the guest acceptance check, with no live device access."""

from argparse import Namespace
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch


EXAMPLES = Path(__file__).resolve().parents[3] / "share/examples/bhyve"
spec = importlib.util.spec_from_file_location("vmaccept", EXAMPLES / "vmaccept.py")
vmaccept = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vmaccept)

NVIDIA = """GPU2:
    vendorID = 0x10de
    deviceID = 0x2488
    deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU
    deviceName = NVIDIA RTX 3070
    driverName = NVIDIA
"""
AMD = """GPU3:
    vendorID = 0x1002
    deviceID = 0x73BF
    deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU
    deviceName = AMD Radeon RX 6800
    driverID = DRIVER_ID_MESA_RADV
"""
AMD_PCI = """01:00.0 VGA compatible controller [0300]: AMD Navi 21 [1002:73bf] (rev c1)
    Subsystem: AMD [1002:0e3a]
    Kernel driver in use: amdgpu
    Kernel modules: amdgpu
01:00.1 Audio device [0403]: AMD [1002:ab28]
    Kernel driver in use: snd_hda_intel
"""
WIN_NVIDIA = dict(PNPDeviceID=r"PCI\VEN_10DE&DEV_2488&SUBSYS_00000000\001",
                  AdapterCompatibility="NVIDIA", DriverVersion="32.0.15.8000",
                  Status="OK", ConfigManagerErrorCode=0)
WIN_AMD = dict(WIN_NVIDIA, PNPDeviceID=r"PCI\VEN_1002&DEV_73BF&SUBSYS_00000000\002",
               AdapterCompatibility="Advanced Micro Devices, Inc.")
VENUS = """GPU1:
    deviceType = PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU
    deviceName = Virtio-GPU Venus (NVIDIA RTX 3070)
    driverID = DRIVER_ID_MESA_VENUS
"""


class GuestGpuAcceptance(unittest.TestCase):
    def guest(self, gpu, summary, status=0, driver="NVIDIA RTX 3070, 580.00, 00000000:00:05.0",
              *, displays=None, pci="", requested=()):
        system = "Windows" if displays is not None else "Linux"
        args = Namespace(os="windows" if displays is not None else "cachyos",
                         pci=list(requested), usb=[], gpu=gpu, scratch=None,
                         output="-", peer=None, gpu_frames=None if gpu == "virgl" else 10)
        renderer = "gl" if gpu == "virgl" else "vulkan"
        inventory = {"gpu": {"status": 0, "output": driver},
                     "pci": {"status": 0, "output": pci},
                     renderer: {"status": status, "output": summary}}
        if displays is not None:
            inventory["display"] = {"status": 0, "output": json.dumps(displays)}
        workload = {"gpu_workload": {"status": 0}}
        with patch.object(vmaccept, "probe", side_effect=[inventory, workload]) as probe, \
                patch.object(vmaccept, "guest_os", return_value=args.os), \
                patch.object(vmaccept.platform, "system", return_value=system), \
                patch.object(vmaccept, "disk_check", return_value=True), \
                patch.object(vmaccept, "save_report") as save:
            vmaccept.guest_check(args)
        if displays is not None:
            query = probe.call_args_list[0].args[0]["display"][-1]
            self.assertIn("Win32_VideoController", query)
            self.assertIn("ConfigManagerErrorCode", query)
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

    def test_windows_requires_healthy_matching_controller(self):
        for gpu, display, selected, index in (("amd", WIN_AMD, "1002:73bf", "3"),
                                              ("nvidia", WIN_NVIDIA, "10de:2488", "2")):
            with self.subTest(gpu=gpu):
                report, command = self.guest(gpu, NVIDIA + AMD, displays=display,
                                             pci=json.dumps(display), requested=[selected])
                self.assertTrue(report["passed"], report)
                self.assertEqual(report["gpu_pci"], selected)
                self.assertEqual(command[command.index("--gpu_number") + 1], index)
            for change in (dict(ConfigManagerErrorCode=43), dict(ConfigManagerErrorCode=None),
                           dict(ConfigManagerErrorCode=False), dict(Status="Error"),
                           dict(AdapterCompatibility="Microsoft"), dict(DriverVersion=""),
                           dict(PNPDeviceID=r"PCI\VEN_1002&DEV_9999")):
                with self.subTest(gpu=gpu, change=change):
                    other = WIN_NVIDIA if gpu == "amd" else WIN_AMD
                    report, command = self.guest(gpu, NVIDIA + AMD,
                                                 displays=[other, dict(display, **change)])
                    self.assertFalse(report["checks"]["windows_display"])
                    self.assertFalse(report["passed"])
                    self.assertIsNone(command)

    def test_windows_invalid_or_ambiguous_inventory(self):
        for output in ("invalid", "null", "[]", json.dumps([WIN_AMD, WIN_AMD])):
            self.assertFalse(vmaccept.windows_display({"status": 0, "output": output},
                                                       "amd", "1002:73bf"))
        self.assertFalse(vmaccept.windows_display({"status": 1, "output": json.dumps(WIN_AMD)},
                                                   "amd", "1002:73bf"))

    def test_amd_driver_bound_to_same_linux_display(self):
        report, command = self.guest("amd", VENUS + NVIDIA + AMD, pci=AMD_PCI)
        self.assertTrue(report["passed"], report)
        self.assertEqual(command[command.index("--gpu_number") + 1], "3")
        for pci in ("", AMD_PCI.replace("0300", "0403"), AMD_PCI.replace("73bf", "73ff"),
                    AMD_PCI.replace("use: amdgpu", "use: vfio-pci").replace("snd_hda_intel", "amdgpu")):
            with self.subTest(pci=pci):
                report, command = self.guest("amd", AMD, pci=pci)
                self.assertFalse(report["checks"]["amd_driver"])
                self.assertIsNone(command)

    def test_vulkan_rejects_unrelated_or_emulated_gpu(self):
        for summary in (AMD.replace("1002", "10de"), AMD.replace("73BF", "73FF"),
                        AMD.replace("DISCRETE", "VIRTUAL"), AMD.replace("DISCRETE_GPU", "CPU"),
                        AMD.replace("RADV", "VENUS"), AMD.replace("RX 6800", "llvmpipe"),
                        AMD.replace("0x73BF", "invalid")):
            with self.subTest(summary=summary):
                report, command = self.guest("amd", summary, pci=AMD_PCI, requested=["1002:73bf"])
                self.assertFalse(report["checks"]["amd_vulkan"])
                self.assertIsNone(command)
        other = NVIDIA.replace("2488", "2684").replace("GPU2", "GPU4")
        report, command = self.guest("nvidia", NVIDIA + other, pci="[10de:2684]", requested=["10de:2684"])
        self.assertTrue(report["passed"], report)
        self.assertEqual(command[command.index("--gpu_number") + 1], "4")
