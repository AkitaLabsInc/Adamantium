# SPDX-License-Identifier: BSD-2-Clause
"""Exercise Adamantium placement and the boot-environment state machine."""

from contextlib import nullcontext, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch

import adamantium as control
import beupdate as be


class Management(unittest.TestCase):
    @patch.object(control.os, "geteuid", return_value=0)
    @patch.object(control.subprocess, "check_output", return_value='[{"NAME": "gaming"}]')
    def test_vm_tables(self, output, uid):
        args = SimpleNamespace(operation="list", name=None, json=True)
        self.assertEqual(control.manager(args)["rows"], [{"NAME": "gaming"}])
        self.assertEqual(output.call_args.args[0], [control.VM, "list", "-J"])
        args.operation, args.name = "plan", "gaming"
        control.manager(args)
        self.assertEqual(output.call_args.args[0], [control.VM, "perf", "plan", "-J", "gaming"])
        for name in ("-i", "../../../root", "guest\n", ""):
            args.name = name
            with self.assertRaises(ValueError):
                control.manager(args)

    @patch.object(control.os, "geteuid", return_value=0)
    @patch.object(control.os, "execv", side_effect=SystemExit)
    def test_vm_actions_delegate_single_names(self, execute, uid):
        for action in ("start", "stop"):
            with self.assertRaises(SystemExit):
                control.manager(SimpleNamespace(operation=action, name="cachyos", json=False))
            execute.assert_called_with(control.VM, [control.VM, action, "cachyos"])

    @patch.object(control.subprocess, "run")
    def test_qualification_never_executes_manifest_jobs(self, run):
        report = {"kind": "matrix", "version": 1, "workstation": {"status": "pending"}, "guests": {},
                  "performance": {}, "pending_measurements": ["vr"], "passed": False}
        run.return_value = SimpleNamespace(stdout=json.dumps(report), returncode=1)
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(control.qualify(Path("--run"), False), 1)
            self.assertIn("Wi-Fi and host  pending", output.getvalue())
        self.assertNotIn("--run", run.call_args.args[0])
        self.assertIn("--workstation", run.call_args.args[0])
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(control.qualify(Path("manifest.json"), True), 1)
            self.assertEqual(json.loads(output.getvalue()), report)


class Placement(unittest.TestCase):
    def setUp(self):
        self.device = "pci0:2:0:0"
        self.host = dict(
            cores=[[n, n + 8] for n in range(8)], allowed=list(range(16)),
            domains=[dict(id=0, cpus=[0, 1, 2, 3, 8, 9, 10, 11], available_mib=10000),
                     dict(id=1, cpus=[4, 5, 6, 7, 12, 13, 14, 15], available_mib=8000)],
            caches=[dict(level=3, cpus=[4, 5, 12, 13]), dict(level=3, cpus=[6, 7, 14, 15])],
            memory=dict(total_mib=22000, available_mib=18432, reclaimable_arc_mib=256),
            interrupts=[dict(irq=24, cpus=[12]), dict(irq=25, cpus=list(range(16)))],
            pci={self.device: dict(driver="ppt", unit="ppt0", vm="", available="1", domain=1)})

    def preview(self, *devices):
        return control.placement(self.host, 2, 4096, 1024, list(devices))

    def test_locality_cache_and_irqs(self):
        result = self.preview(self.device)
        self.assertEqual(result["guest_cores"], [[6, 14], [7, 15]])
        self.assertEqual(result["vm_bhyve"]["cpu_affinity"], "6,7")
        self.assertEqual(result["vm_bhyve"]["cpu_numa_domain"], "1")
        self.assertEqual(result["vm_bhyve"]["io_affinity"], "4,12")
        self.assertEqual(result["host_cores"], [[0, 8]])
        self.assertEqual(result["shared_cache_levels"], [3])
        self.assertEqual([r["irq"] for r in result["irq_overlap"]], [25])

    def test_partial_core_and_memory_pressure(self):
        self.host["allowed"].remove(14)
        self.assertNotIn(6, self.preview(self.device)["vm_bhyve"]["cpu_affinity"].split(","))
        self.host["domains"][1]["available_mib"] = 5119
        with self.assertRaisesRegex(ValueError, "no NUMA"):
            self.preview(self.device)
        self.assertEqual(self.preview()["vm_bhyve"]["cpu_numa_domain"], "0")
        self.host["memory"]["available_mib"] = 4096
        with self.assertRaisesRegex(ValueError, "insufficient memory"):
            self.preview()

    def test_unsafe_and_unreported_devices(self):
        for target in (dict(driver="vgapci"), dict(vm="busy"), dict(vm=None), dict(available="0")):
            saved = self.host["pci"][self.device].copy()
            self.host["pci"][self.device].update(target)
            with self.assertRaises(ValueError):
                self.preview(self.device)
            self.host["pci"][self.device] = saved
        with self.assertRaisesRegex(ValueError, "missing PCI"):
            self.preview("pci0:5:0:0")
        with self.assertRaisesRegex(ValueError, "distinct PCI"):
            self.preview(self.device, self.device)
        self.host["pci"][self.device]["domain"] = None
        self.assertIn("no reported NUMA", self.preview(self.device)["warnings"][0])

    def test_no_silent_locality_override(self):
        budget = [1, 2], [3], [[0, 8]], 0
        with self.assertRaisesRegex(ValueError, "PCI locality"):
            control.placement(self.host, None, 4096, 1024, [self.device], budget)

    @patch.object(control, "optional")
    def test_freebsd_formats(self, optional):
        optional.return_value = "dev.ppt.0.%domain: 0\ndev.ppt.0.vm: \ndev.ppt.0.available: 1\n"
        row = control.pci_inventory("ppt0@pci0:2:0:0:\tclass=0x030000 rev=0x01 hdr=0x00 "
                                    "vendor=0x10de device=0x2488 subvendor=0x1234")[self.device]
        self.assertEqual((row["id"], row["domain"], row["vm"]), ("10de:2488", 0, ""))
        optional.side_effect = ["irq24: xhci0  43  2\ncpu0:timer 30 10\nirq27: virtio_pci0 55 8\n",
                                "irq 24 mask: 0, 2-3\n", None]
        irqs = control.interrupts()
        self.assertEqual([i["cpus"] for i in irqs], [[0, 2, 3], None])


class BootEnvironment(unittest.TestCase):
    def state(self, source="NR", target="-"):
        return be.boot_state(f"default\t{source}\t/\t800M\t2026-12-22 12:00\n"
                             f"test\t{target}\t-\t200K\t2026-12-22 13:00\n")

    def receipts(self, current=True, legacy=True):
        record = "1:default:42:test:99\tlocal"
        missing = "-\t-"
        return (f"{be.RECEIPT}\t{record if current else missing}\n"
                f"{be.LEGACY_RECEIPT}\t{record if legacy else missing}\n")

    def test_root_protection(self):
        mounts = {"/": ("zroot/ROOT/default", "zfs"), "/var/vm": ("zroot/vm-bhyve", "zfs"),
                  "/boot/efi": ("/dev/gpt/efiboot0", "msdosfs")}
        self.assertEqual(be.root_dataset(self.state(), mounts), "zroot/ROOT/default")
        for path in ("/usr", "/usr/local/bin", "/etc", "/boot", "/boot/efi", "/var/db", "/var/db/pkg", "/var/cache"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "shared system"):
                be.root_dataset(self.state(), dict(mounts, **{path: ("shared", "zfs")}))
        mounts["/usr/local"] = ("other", "zfs")
        self.assertEqual(be.root_dataset(self.state(), mounts, recovery=True), "zroot/ROOT/default")
        with self.assertRaisesRegex(ValueError, "running root"):
            be.root_dataset(self.state(), {}, recovery=True)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.state("NR", "N")

    @patch.object(be, "run")
    def test_activation_requires_correct_active_and_previous_default(self, run):
        for operation, source, target, options in (
            ("trial", "NR", "-", ("-t", "test")), ("confirm", "R", "N", ("test",)),
            ("rollback", "NR", "T", ("-T",)), ("rollback", "-", "NR", ("default",)),
        ):
            run.side_effect = [self.receipts(), "42", "99", ""]
            be.transition(operation, "test", self.state(source, target), "zroot/ROOT/default")
            run.assert_called_with(be.BECTL, "activate", *options)
        for operation, source, target in (("confirm", "NR", "-"), ("trial", "NR", "T"),
                                          ("rollback", "NR", "-")):
            run.side_effect = [self.receipts(), "42", "99"]
            with self.assertRaises(ValueError):
                be.transition(operation, "test", self.state(source, target), "zroot/ROOT/default")

    @patch.object(be, "run")
    def test_receipt_and_replaced_dataset(self, run):
        conflicting = self.receipts().replace(f"{be.LEGACY_RECEIPT}\t1:default:42:test:99",
                                              f"{be.LEGACY_RECEIPT}\t1:default:42:test:98")
        for values in ([self.receipts(False, False)], [self.receipts().replace("local", "inherited from zroot")],
                       [self.receipts(), "42", "100"], [conflicting]):
            run.side_effect = values
            with self.assertRaises(ValueError):
                be.transition("trial", "test", self.state(), "zroot/ROOT/default")

    @patch.object(be, "run")
    def test_legacy_receipt_still_selects_original_environment(self, run):
        for current, legacy in ((False, True), (True, False), (True, True)):
            run.side_effect = [self.receipts(current, legacy), "42", "99", ""]
            be.transition("trial", "test", self.state(), "zroot/ROOT/default")
            run.assert_called_with(be.BECTL, "activate", "-t", "test")

    @patch.object(be, "mounted", return_value=nullcontext(Path("/tmp/clone")))
    @patch.object(be, "run")
    def test_failed_upgrade_never_sets_receipt_or_activates(self, run, mounted):
        root = "zroot/ROOT/default"
        run.side_effect = [root, "pkg\npython3\n", "42", "", "99",
                           subprocess.CalledProcessError(1, "jail")]
        with self.assertRaises(subprocess.CalledProcessError):
            be.stage("new", self.state(), root)
        self.assertEqual(run.call_args.args[:3], ("/usr/sbin/jail", "-c", "path=/tmp/clone"))
        self.assertFalse(any(c.args[1] in ("set", "activate", "destroy") for c in run.call_args_list))

    @patch.object(be.time, "sleep")
    @patch.object(be, "run")
    @patch.object(be, "filesystems")
    def test_residual_devfs_and_transient_busy(self, mounts, run, sleep):
        root = {"/test": ("z/ROOT/test", "zfs")}
        mounts.side_effect = [dict(root, **{"/test/dev": ("devfs", "devfs")}), root, root]
        run.side_effect = ["", subprocess.CalledProcessError(8, "bectl"), ""]
        be.unmount("test", Path("/test"), "z/ROOT/test")
        self.assertEqual(run.call_args_list[0], call("/sbin/umount", "/test/dev"))
        self.assertEqual(run.call_args_list[1:], [call(be.BECTL, "unmount", "test", quiet=True)] * 2)
        sleep.assert_called_once()
        mounts.side_effect = [dict(root, **{"/test/dev": ("other", "zfs")})]
        with self.assertRaisesRegex(ValueError, "unexpected mount"):
            be.unmount("test", Path("/test"), "z/ROOT/test")
