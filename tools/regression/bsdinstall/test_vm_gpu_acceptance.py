# SPDX-License-Identifier: BSD-2-Clause
"""GPU selection for the guest acceptance check, with no live device access."""

from argparse import ArgumentTypeError, Namespace
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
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
WIN_NVIDIA = dict(PNPDeviceID=r"PCI\VEN_10DE&DEV_2488&SUBSYS_C9031028&REV_A1\001",
                  AdapterCompatibility="NVIDIA", DriverVersion="32.0.15.8000",
                  Status="OK", ConfigManagerErrorCode=0)
WIN_AMD = dict(WIN_NVIDIA, PNPDeviceID=r"PCI\VEN_1002&DEV_73BF&SUBSYS_0E3A1002\002",
               AdapterCompatibility="Advanced Micro Devices, Inc.")
SMI = "NVIDIA GeForce RTX 3070, 620.85.02, 00000000:02:00.0, 0x248810DE"
BDF = "pci0:2:0:0"
VENUS = """GPU1:
    deviceType = PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU
    deviceName = Virtio-GPU Venus (NVIDIA RTX 3070)
    driverID = DRIVER_ID_MESA_VENUS
"""


class GuestGpuAcceptance(unittest.TestCase):
    def guest(self, gpu, summary, status=0, driver=SMI,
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
            commands = probe.call_args_list[0].args[0]
            query = commands["display"][-1]
            self.assertIn("Win32_VideoController", query)
            self.assertIn("ConfigManagerErrorCode", query)
            self.assertIn("LastBootUpTime", commands["windows_boot"][-1])
            if gpu == "nvidia":
                self.assertIn("pci.device_id", commands["gpu"][1])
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

    def test_windows_nvidia_smi_must_report_selected_pci_model_once(self):
        for driver in (SMI.replace("2488", "2204"), SMI + "\n" + SMI, SMI.split(", 0x")[0],
                       SMI.replace("620.85.02", "N/A"), SMI.replace("02:00.0", "02:00.9")):
            with self.subTest(driver=driver):
                report, command = self.guest("nvidia", NVIDIA, displays=WIN_NVIDIA, driver=driver)
                self.assertFalse(report["checks"]["nvidia_driver"])
                self.assertIsNone(command)
        report, _ = self.guest("nvidia", NVIDIA, displays=WIN_NVIDIA,
                               driver=SMI.replace("2488", "2204") + "\n" + SMI)
        self.assertTrue(report["passed"])
        self.assertEqual(report["inventory"]["gpu_workload"]["gpu_number"], 2)
        self.assertEqual(report["inventory"]["gpu_workload"]["requested_frames"], 10)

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

    def evidence(self, gpu="nvidia"):
        pci, display = (("10de:2488", WIN_NVIDIA) if gpu == "nvidia" else ("1002:73bf", WIN_AMD))
        pnp = dict(InstanceId=display["PNPDeviceID"], Status="OK")
        guest, _ = self.guest(gpu, NVIDIA + AMD, displays=display,
                              pci=json.dumps([pnp]), requested=[pci])
        guest["environment"] = "bhyve"
        guest["checks"]["network_peer"] = True
        guest["requirements"]["peer"] = "192.0.2.1"
        guest["inventory"].update(virtualization={"status": 0, "output": '{"Model":"BHYVE"}'},
                                  peer={"status": 0, "output": "3 replies"})
        baseline = {"id": pci[5:] + pci[:4], "class": "030000", "driver": "vgapci",
                    "subsystem": "1028:c903" if gpu == "nvidia" else "1002:0e3a",
                    "path": ["vgapci0", "pci2", "pcib2"]}
        report = dict(version=1, kind="host", profile="windows-test", vm="win", expected_os="windows",
                      mode="shutdown", requested_cycles=2, host="FreeBSD-16.0-CURRENT-amd64",
                      host_id="a" * 64, host_environment="bare-metal", passed=True,
                      baseline={BDF: baseline}, cycles=[])
        for number in (1, 2):
            unit = f"ppt{number}"
            first = dict(baseline, driver="ppt", vm="win", available="0", reset_error="0",
                         needs_bus_reset="0", path=[unit, "pci2", "pcib2"], ppt_unit=unit,
                         intx_interrupts=10, intx_rearms=9)
            last = dict(first, intx_interrupts=14, intx_rearms=13)
            boot = dict(BuildNumber="26100", ProductType=1, BootTime=133000000000000000 + number)
            cycle = dict(number=number, passed=True, runner_status=0, guest=deepcopy(guest),
                         intx_before={BDF: first}, assigned={BDF: last}, restored={BDF: deepcopy(baseline)})
            cycle["guest"]["inventory"]["windows_boot"] = {"status": 0, "output": json.dumps(boot)}
            report["cycles"].append(cycle)
        return report

    def qualify(self, report, require_intx=True):
        return vmaccept.windows_gpu_evidence(report, "windows-test", BDF, 10, require_intx)

    def test_offline_windows_report_command(self):
        report = self.evidence()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.json"
            command = [sys.executable, "-B", str(EXAMPLES / "vmaccept.py"), "windows-gpu",
                       "--report", str(path), "--profile", "windows-test", "--device", BDF,
                       "--min-frames", "10", "--require-intx"]
            for count, expected in ((13, "passed"), (10, "pending"), (8, "failed")):
                report["cycles"][1]["assigned"][BDF]["intx_rearms"] = count
                path.write_text(json.dumps(report))
                check = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(check.returncode, 0 if expected == "passed" else 1,
                                 check.stderr + check.stdout)
                result = json.loads(check.stdout)
                self.assertEqual(result["status"], expected, result)
                if expected == "passed":
                    self.assertEqual(result["subsystem"], "1028:c903")
                    self.assertEqual(result["boots"][1]["intx_rearms"], 4)
                    self.assertEqual(result["boots"][0]["nvidia_smi"]["driver"], "620.85.02")
        self.assertEqual(self.qualify(self.evidence("amd"))["pci"], "1002:73bf")

    def test_board_must_match_host_through_assignment_and_recovery(self):
        report = self.evidence()
        for phase in ("intx_before", "assigned", "restored"):
            with self.subTest(phase=phase), self.assertRaises(vmaccept.AcceptanceError):
                bad = deepcopy(report)
                bad["cycles"][1][phase][BDF]["subsystem"] = "1028:ffff"
                self.qualify(bad)
        for replacement in ("1028C903", "C9041028", "C9031027", "C903"):
            with self.subTest(board=replacement), self.assertRaisesRegex(
                    vmaccept.AcceptanceError, "subsystem"):
                # The two Windows probes agree on every boot. Neither identifies
                # the board that FreeBSD assigned.
                bad = deepcopy(report)
                for cycle in bad["cycles"]:
                    for probe in ("display", "pci"):
                        item = cycle["guest"]["inventory"][probe]
                        item["output"] = item["output"].replace("C9031028", replacement)
                self.qualify(bad)
        del report["baseline"][BDF]["subsystem"]
        with self.assertRaises(vmaccept.EvidencePending):
            self.qualify(report)

    def test_same_windows_configuration_across_ordered_boots(self):
        report = self.evidence()
        for probes, old, new in (
                (["windows_boot"], "26100", "22631"),
                (["windows_boot"], "133000000000000002", "132000000000000000"),
                (["display", "pci"], "001", "002"),
                (["display"], "32.0.15.8000", "32.0.15.8001"),
                (["gpu"], "620.85.02", "620.90.03"),
                (["gpu"], "02:00.0", "03:00.0")):
            with self.subTest(change=new), self.assertRaises(vmaccept.AcceptanceError):
                bad = deepcopy(report)
                for probe in probes:
                    item = bad["cycles"][1]["guest"]["inventory"][probe]
                    item["output"] = item["output"].replace(old, new)
                self.qualify(bad)
        # PPT and Vulkan enumeration may vary between boots.
        inventory = report["cycles"][1]["guest"]["inventory"]
        inventory["vulkan"]["output"] = inventory["vulkan"]["output"].replace("GPU2:", "GPU0:")
        inventory["gpu_workload"]["gpu_number"] = 0
        inventory["pci"]["output"] = inventory["pci"]["output"].replace("C903", "c903")
        self.assertEqual([boot["vulkan_index"] for boot in self.qualify(report)["boots"]], [2, 0])

    def test_uses_profile_selectors_and_preserves_original_evidence(self):
        for selector in ("pci1:2:0:0", "pci0:256:0:0", "pci0:2:32:0", "pci0:2:0:8", "ppt7"):
            with self.subTest(selector=selector), self.assertRaises(ArgumentTypeError):
                vmaccept.pci_selector(selector)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.json"
            path.write_text(json.dumps(self.evidence()))
            with self.assertRaises(vmaccept.AcceptanceError):
                vmaccept.windows_gpu(Namespace(report=path, output=path))
            self.assertEqual(json.loads(path.read_text())["kind"], "host")

    def test_offline_rechecks_guest_probes_even_if_check_flags_passed(self):
        report = self.evidence()
        for probe, change in (
                ("windows_boot", report["cycles"][0]["guest"]["inventory"]["windows_boot"]),
                ("windows_boot", {"output": '{"BuildNumber":"26100","ProductType":3,"BootTime":1}'}),
                ("virtualization", {"output": '{"Model":"QEMU"}'}),
                ("display", {"output": json.dumps(dict(WIN_NVIDIA, ConfigManagerErrorCode=43))}),
                ("pci", {"output": json.dumps(dict(InstanceId="different", Status="OK"))}),
                ("gpu", {"output": SMI.replace("2488", "2204")}),
                ("gpu", {"status": 1}), ("vulkan", {"output": VENUS}),
                ("gpu_workload", {"gpu_number": 3}), ("gpu_workload", {"requested_frames": 9}),
                ("gpu_workload", {"status": 1})):
            with self.subTest(probe=probe, change=change), self.assertRaises(vmaccept.AcceptanceError):
                bad = deepcopy(report)
                bad["cycles"][1]["guest"]["inventory"][probe].update(change)
                self.qualify(bad)

    def test_offline_requires_physical_recovery_and_repeated_interrupts_per_boot(self):
        report = self.evidence()
        for field, bad in (("host", "Linux"), ("host_environment", "bhyve"),
                           ("profile", "other"), ("requested_cycles", 3)):
            with self.subTest(field=field), self.assertRaises(vmaccept.AcceptanceError):
                self.qualify({**report, field: bad})
        for change in (dict(intx_interrupts=11), dict(intx_rearms=2**64), dict(intx_rearms=True),
                       dict(ppt_unit="ppt4"), dict(vm="other"), dict(reset_error="16")):
            with self.subTest(change=change), self.assertRaises(vmaccept.AcceptanceError):
                bad = deepcopy(report)
                bad["cycles"][1]["assigned"][BDF].update(change)
                self.qualify(bad)
        del report["cycles"][0]["intx_before"]
        with self.assertRaises(vmaccept.EvidencePending):
            self.qualify(report)
        self.assertNotIn("intx_interrupts", self.qualify(report, False)["boots"][0])

    def test_counter_capture_uses_the_current_unit(self):
        lines = [f"ppt7@{BDF}: class=0x030000 rev=0xa1 hdr=0x00 vendor=0x10de "
                 "device=0x2488 subvendor=0x1028 subdevice=0xC903", "248810de", "ppt7 pci2 pcib2",
                 "win", "0", "0", "1", "0", "123\n121", ""]
        with patch.object(vmaccept, "run", side_effect=[{"output": row} for row in lines]) as run:
            state = vmaccept.pci_state([BDF], intx_device=BDF)[BDF]
        run.assert_any_call("sysctl", "-n", "dev.ppt.7.intx_interrupts", "dev.ppt.7.intx_rearms")
        self.assertEqual((state["ppt_unit"], state["intx_interrupts"], state["intx_rearms"]),
                         ("ppt7", 123, 121))
        self.assertEqual(state["subsystem"], "1028:c903")

    def test_failed_ssh_attempt_does_not_count_towards_intx(self):
        args = Namespace(ssh="windows-test", os="windows", guest_command="check",
                         timeout=30, intx_device=BDF)
        proc = Namespace(pid=123, poll=lambda: None)
        report = self.evidence()
        cycle = report["cycles"][0]
        responses = [{"status": 255}, {"status": 0, "output": json.dumps(cycle["guest"])}]
        # The device interrupted during boot, then stayed idle during the probe.
        samples = [cycle.pop("intx_before"), cycle["assigned"]]
        with patch.object(Path, "exists", return_value=True), \
                patch.object(vmaccept, "worker_pid", return_value=456), \
                patch.object(vmaccept, "pci_state", side_effect=samples) as state, \
                patch.object(vmaccept.time, "sleep"), \
                patch.object(vmaccept, "run", side_effect=responses):
            self.assertEqual(vmaccept.wait_ready(proc, "win", args, cycle), cycle["guest"])
        self.assertEqual(state.call_count, 2)
        with self.assertRaises(vmaccept.EvidencePending):
            self.qualify(report)
