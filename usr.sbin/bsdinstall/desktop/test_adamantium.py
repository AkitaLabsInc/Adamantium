# SPDX-License-Identifier: BSD-2-Clause
"""Exercise Adamantium placement and the boot-environment state machine."""

from contextlib import nullcontext, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch

import adamantium as control
import beupdate as be
import zfsmgr as zfs


class Management(unittest.TestCase):
    def test_offline_manual_command(self):
        import akitalabs
        with patch.object(akitalabs, "inventory") as inventory, patch.object(akitalabs, "_main") as run:
            for app in akitalabs.APP_ORDER:
                for section in ([], ["setup"], ["user"]):
                    argv = ["adam", "akita", "manual", app, *section]
                    with self.subTest(argv=argv), patch.object(control.sys, "argv", argv), \
                         redirect_stdout(io.StringIO()) as output:
                        self.assertEqual(control.main(), 0)
                        self.assertEqual(output.getvalue(), "\n".join(
                            akitalabs.read_manual(app, part) for part in section or ("setup", "user")))
            for args in ("akita manual", "akita manual wais other", "akita install wais user",
                         "--json akita manual wais"):
                with patch.object(control.sys, "argv", ["adam", *args.split()]), \
                     redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                    control.main()
                self.assertEqual(error.exception.code, 2)
            inventory.assert_not_called()
            run.assert_not_called()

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

    def test_named_plan_displays_strict_broker_memory(self):
        args = SimpleNamespace(guest="game", cores=None, memory_mib=None, reserve_mib=None, pci=[])
        spec = dict(cpus=[4, 5], io="fg", memory_mib=4096)
        config = dict(guests={"game": spec}, io_cpus={"fg": [6]}, desktop_cpus=[0], host_mib=1024)
        report = dict(strict_memory=True, available_mib=5120)
        with tempfile.TemporaryDirectory() as root, \
             patch.object(control.os, "geteuid", return_value=0), \
             patch.object(control, "inventory", return_value=dict(self.host, interrupts=[])), \
             patch.object(control.broker, "ROOT", Path(root)), \
             patch.object(control.Path, "is_dir", return_value=False), \
             patch.object(control.broker, "load", return_value=config), \
             patch.object(control.broker, "report", return_value=report):
            data = control.preview(args)
        self.assertEqual(data["available_mib"], 5120)
        with redirect_stdout(io.StringIO()) as output:
            control.display("plan", data)
        self.assertIn("Available 5120 free above target", output.getvalue())
        self.assertNotIn("including", output.getvalue())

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
                  "/boot/efi": ("/dev/gpt/efiboot0", "msdosfs"),
                  "/compat/linux/proc": ("linprocfs", "linprocfs"),
                  "/compat/linux/sys": ("linsysfs", "linsysfs"),
                  "/compat/linux/dev": ("devfs", "devfs"),
                  "/compat/linux/dev/fd": ("fdescfs", "fdescfs"),
                  "/compat/linux/dev/shm": ("tmpfs", "tmpfs")}
        self.assertEqual(be.root_dataset(self.state(), mounts), "zroot/ROOT/default")
        for path in ("/usr", "/usr/local/bin", "/etc", "/boot", "/boot/efi", "/var/db", "/var/db/pkg", "/var/cache",
                     "/compat", "/compat/linux", "/compat/linux/dev", "/compat/linux/proc",
                     "/compat/linux/dev/shm", "/compat/linux/dev/unrelated"):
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
            ("confirm", "R", "N", ("test",)),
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

    @patch.object(be, "mounted")
    @patch.object(be, "run")
    def test_missing_platform_record_blocks_trial_but_allows_rollback(self, run, mounted):
        for current, legacy in ((False, True), (True, False), (True, True)):
            record = self.receipts(current, legacy)
            for invalid in ("-\t-", "abcd\tlocal", "1" * 64 + "\tinherited from zroot"):
                run.reset_mock()
                run.side_effect = [record, "42", "99", invalid]
                with self.subTest(current=current, legacy=legacy, invalid=invalid), \
                        self.assertRaisesRegex(ValueError, "stage a new update"):
                    be.transition("trial", "test", self.state(), "zroot/ROOT/default")
                run.assert_called_with(be.ZFS, "get", "-H", "-o", "value,source",
                                       be.PLATFORM, "zroot/ROOT/test")
            run.side_effect = [record, "42", "99", ""]
            be.transition("rollback", "test", self.state("-", "NR"), "zroot/ROOT/test")
            run.assert_called_with(be.BECTL, "activate", "default")
        mounted.assert_not_called()

    @patch.object(be, "status")
    @patch.object(be, "mounted", return_value=nullcontext(Path("/tmp/clone")))
    @patch.object(be.platformfiles, "snapshot")
    @patch.object(be, "run")
    def test_trial_rechecks_candidate_and_running_platform(self, run, snapshot, mounted, status):
        saved = {"/usr/sbin/bhyve": "original"}
        changed = {"/usr/sbin/bhyve": "changed"}
        receipt = be.platformfiles.digest((saved, ["pkg"])) + "\tlocal\n"
        for candidate, running, target, state, error in (
                (saved, saved, "99", self.state(), None),
                (changed, saved, "99", self.state(), "changed since staging"),
                (saved, changed, "99", self.state(), "/usr/sbin/bhyve"),
                (saved, saved, "100", self.state(), "boot environments changed"),
                (saved, saved, "99", self.state("NR", "T"), "boot environments changed")):
            with self.subTest(error=error, target=target):
                run.reset_mock()
                snapshot.reset_mock()
                mounted.reset_mock()
                run.side_effect = [self.receipts(), "42", "99", receipt, "pkg", target, "42", ""]
                status.return_value = state
                snapshot.side_effect = [candidate, running]
                if error:
                    with self.assertRaisesRegex(ValueError, error):
                        be.transition("trial", "test", self.state(), "zroot/ROOT/default")
                    self.assertFalse(any(c.args[:2] == (be.BECTL, "activate") for c in run.call_args_list))
                else:
                    be.transition("trial", "test", self.state(), "zroot/ROOT/default")
                    run.assert_called_with(be.BECTL, "activate", "-t", "test")
                    self.assertEqual(snapshot.call_args_list, [call(Path("/tmp/clone")), call(Path("/"))])
                mounted.assert_called_once_with("test", "zroot/ROOT/test")

    @patch.object(be, "mounted", return_value=nullcontext(Path("/tmp/clone")))
    @patch.object(be.platformfiles, "snapshot", return_value={})
    @patch.object(be, "run")
    def test_app_installed_after_staging_requires_fresh_clone(self, run, snapshot, mounted):
        receipt = be.platformfiles.digest(({}, ["pkg"])) + "\tlocal"
        run.side_effect = [self.receipts(), "42", "99", receipt, "pkg\neditor\n"]
        with self.assertRaisesRegex(ValueError, "installed packages changed"):
            be.transition("trial", "test", self.state(), "zroot/ROOT/default")
        self.assertFalse(any(c.args[:2] == (be.BECTL, "activate") for c in run.call_args_list))

    @patch.object(be, "filesystems", return_value={"/": ("zroot/ROOT/default", "zfs")})
    @patch.object(be, "status")
    def test_installs_share_update_lock_and_wait_for_trial(self, status, mounts):
        with tempfile.TemporaryDirectory() as temp, patch.object(be, "UPDATE_LOCK", temp + "/lock"):
            for state in (self.state("NR", "T"), self.state("R", "N")):
                status.return_value = state
                with self.assertRaisesRegex(ValueError, "resolve the current boot"), be.live_install():
                    self.fail()
            status.return_value = self.state()
            with be.live_install(), self.assertRaisesRegex(ValueError, "in progress"), be.update_lock():
                self.fail()
            mounts.return_value = {"/": ("disk", "ufs")}
            status.reset_mock()
            with be.live_install():
                status.assert_not_called()

    @patch.object(be.packageguard, "updates", return_value=False)
    @patch.object(be, "run")
    def test_empty_app_selection_creates_no_clone(self, run, preview):
        root = "zroot/ROOT/default"
        run.side_effect = [root, "pkg\npython3\n"]
        with self.assertRaisesRegex(be.NoAppUpdates, "no eligible"):
            be.stage("new", self.state(), root)
        preview.assert_called_once_with(False)
        self.assertEqual(run.call_count, 2)

    @patch.object(be.packageguard, "updates", return_value=True)
    def test_stage_publishes_only_unchanged_platform(self, preview):
        root = "zroot/ROOT/default"
        initial = self.state()
        del initial["entries"]["test"]
        for change in (False, True):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp:
                clone = Path(temp).resolve()
                kernel = clone / "boot/kernel/kernel"
                kernel.parent.mkdir(parents=True)
                kernel.write_text("original")
                expected = be.platformfiles.digest((be.platformfiles.snapshot(clone), ["pkg", "python3"]))

                def command(*args, **kwargs):
                    if args[:2] == (be.ZFS, "list"):
                        return root
                    if args[0] == "/usr/local/sbin/pkg-static":
                        return "pkg\npython3\n"
                    if args[:2] == (be.ZFS, "get"):
                        return "42" if args[-1] == root else "99"
                    if args[0] == "/usr/sbin/jail":
                        self.assertIn(f"path={clone}", args)
                        if change:
                            kernel.write_text("modified")
                        else:
                            app = clone / "usr/local/bin/editor"
                            app.parent.mkdir(parents=True)
                            app.write_text("new")
                    return ""

                with patch.object(be, "run", side_effect=command) as run, \
                        patch.object(be, "mounted", return_value=nullcontext(clone)), \
                        patch.object(be, "status", return_value=self.state()), redirect_stderr(io.StringIO()):
                    if change:
                        with self.assertRaisesRegex(ValueError, "/boot/kernel/kernel"):
                            be.stage("test", initial, root)
                        self.assertFalse(any(c.args[1] == "set" for c in run.call_args_list))
                    else:
                        be.stage("test", initial, root)
                        self.assertTrue((clone / "usr/local/bin/editor").is_file())
                        record = "1:default:42:test:99"
                        run.assert_called_with(be.ZFS, "set", f"{be.RECEIPT}={record}",
                                               f"{be.LEGACY_RECEIPT}={record}",
                                               f"{be.PLATFORM}={expected}", "zroot/ROOT/test")
                    self.assertFalse(any(c.args[1] in ("activate", "destroy") for c in run.call_args_list))

    @patch.object(be.platformfiles, "snapshot", return_value={})
    @patch.object(be, "mounted", return_value=nullcontext(Path("/tmp/clone")))
    @patch.object(be, "run")
    @patch.object(be.packageguard, "updates", return_value=True)
    def test_failed_upgrade_never_sets_receipt_or_activates(self, preview, run, mounted, snapshot):
        root = "zroot/ROOT/default"
        run.side_effect = [root, "pkg\npython3\n", "42", "", "99",
                           subprocess.CalledProcessError(1, "jail")]
        with self.assertRaises(subprocess.CalledProcessError), redirect_stderr(io.StringIO()):
            be.stage("new", self.state(), root)
        snapshot.assert_called_once_with(Path("/tmp/clone"))
        self.assertEqual(run.call_args.args[:3], ("/usr/sbin/jail", "-c", "path=/tmp/clone"))
        self.assertFalse(any(c.args[1] in ("set", "activate", "destroy") for c in run.call_args_list))

    @patch.object(be.time, "sleep")
    @patch.object(be, "run")
    @patch.object(be, "filesystems")
    def test_residual_devfs_and_transient_busy(self, mounts, run, sleep):
        root = {"/test": ("z/ROOT/test", "zfs")}
        mounts.side_effect = [dict(root, **{"/test/dev": ("devfs", "devfs")}), root, root]
        run.side_effect = ["", subprocess.CalledProcessError(8, "bectl"), ""]
        with redirect_stderr(io.StringIO()):
            be.unmount("test", Path("/test"), "z/ROOT/test")
        self.assertEqual(run.call_args_list[0], call("/sbin/umount", "/test/dev"))
        self.assertEqual(run.call_args_list[1:], [call(be.BECTL, "unmount", "test", quiet=True)] * 2)
        sleep.assert_called_once()
        mounts.side_effect = [dict(root, **{"/test/dev": ("other", "zfs")})]
        with self.assertRaisesRegex(ValueError, "unexpected mount"):
            be.unmount("test", Path("/test"), "z/ROOT/test")

    @patch.object(be.time, "sleep")
    @patch.object(be, "run")
    @patch.object(be, "filesystems")
    def test_busy_mount_timeout_and_replacement_never_force(self, mounts, run, sleep):
        root = {"/test": ("z/ROOT/test", "zfs")}
        run.side_effect = subprocess.CalledProcessError(8, "bectl", stderr="busy")
        mounts.return_value = root
        with patch.object(be.time, "monotonic", side_effect=[0, 1, 3, 60, 91]), \
                redirect_stderr(io.StringIO()), self.assertRaisesRegex(ValueError, "cannot unmount"):
            be.unmount("test", Path("/test"), "z/ROOT/test")
        self.assertEqual(run.call_args_list, [call(be.BECTL, "unmount", "test", quiet=True)] * 4)
        for changed in ({"/test": ("other", "zfs")}, dict(root, **{"/test/etc": ("other", "ufs")})):
            run.reset_mock()
            mounts.side_effect = [root, root, changed]
            with redirect_stderr(io.StringIO()), self.assertRaisesRegex(ValueError, "mount changed"):
                be.unmount("test", Path("/test"), "z/ROOT/test")
            run.assert_called_once_with(be.BECTL, "unmount", "test", quiet=True)


class ZfsManagement(unittest.TestCase):
    POOL_LIST = ("zroot\t1099511627776\t1073741824\t1098437885952\t0\t1\t1.00x\tONLINE\n")
    POOL_STATUS = ("  pool: zroot\n state: ONLINE\n  scan: scrub repaired 0B in 00:01:00 "
                   "with 0 errors on Sun Dec  1 00:00:00 2026\nconfig:\n\tzroot ONLINE\n"
                   " errors: No known data errors\n")

    def dataset(self, name, kind="filesystem", used=1024, avail=2048, refer=512,
                mountpoint="/mnt", compression="lz4", readonly="off", quota="none",
                origin="-", mounted="no"):
        return "\t".join((name, kind, str(used), str(avail), str(refer), mountpoint,
                          compression, readonly, quota, origin, mounted)) + "\n"

    def row(self, name, kind="filesystem", mounted=False, origin="", compression="lz4"):
        return {"name": name, "pool": name.split("/", 1)[0], "type": kind, "used": 1024,
                "avail": 2048, "refer": 512, "mountpoint": "/mnt", "compression": compression,
                "readonly": False, "quota": None, "origin": origin, "mounted": mounted}

    def snapshot(self, name):
        dataset, snapshot = name.split("@")
        return {"name": name, "dataset": dataset, "snapshot": snapshot,
                "pool": dataset.split("/", 1)[0], "used": 128, "refer": 512,
                "creation": 1700000000, "creation_text": ""}

    def pool(self, scrub_active=False, scrub_paused=False):
        return {"name": "zroot", "size": 1099511627776, "alloc": 1073741824,
                "free": 1098437885952, "frag": 0, "cap": 1, "dedup": "1.00x",
                "health": "ONLINE", "state": "ONLINE", "scan": "",
                "errors": "No known data errors", "scrub_active": scrub_active,
                "scrub_paused": scrub_paused}

    def report(self):
        return {
            "available": True, "error": "", "root": "zroot/ROOT/default",
            "boot_environments": [{"name": "default", "flags": "NR", "mount": "/"}],
            "protected": ["zroot", "zroot/ROOT", "zroot/ROOT/default",
                          "zroot/ROOT/default/usr", "zroot/ROOT/old"],
            "pools": [self.pool()],
            "datasets": [
                self.row("zroot", mounted=True),
                self.row("zroot/ROOT", mounted=False),
                self.row("zroot/ROOT/default", mounted=True),
                self.row("zroot/ROOT/default/usr"),
                self.row("zroot/ROOT/old"),
                self.row("zroot/home", mounted=True),
                self.row("zroot/home/child"),
                self.row("zroot/vol", kind="volume"),
                self.row("zroot/clone", origin="zroot/home@snap1"),
            ],
            "snapshots": [self.snapshot("zroot/home@snap1"),
                          self.snapshot("zroot/ROOT/default@boot")],
        }

    def test_parsers(self):
        pools = zfs.parse_pool_list(self.POOL_LIST)
        self.assertEqual(pools[0]["name"], "zroot")
        self.assertEqual(pools[0]["size"], 1099511627776)
        self.assertEqual(pools[0]["dedup"], "1.00x")
        status = zfs.parse_pool_status(self.POOL_STATUS)
        self.assertEqual(status["zroot"]["state"], "ONLINE")
        self.assertIn("scrub repaired", status["zroot"]["scan"])
        self.assertEqual(status["zroot"]["errors"], "No known data errors")
        zfs._merge_pool_status(pools, status)
        self.assertEqual(pools[0]["state"], "ONLINE")
        self.assertFalse(pools[0]["scrub_active"])
        paused = [self.pool()]
        zfs._merge_pool_status(paused, zfs.parse_pool_status(
            "pool: zroot\n state: DEGRADED\n scan: scrub paused since Dec 1\n"
            " errors: 1 data errors\n"))
        self.assertTrue(paused[0]["scrub_active"])
        self.assertTrue(paused[0]["scrub_paused"])
        self.assertEqual(paused[0]["errors"], "1 data errors")
        resilver = [self.pool()]
        zfs._merge_pool_status(resilver, zfs.parse_pool_status(
            "pool: zroot\n state: ONLINE\n scan: resilver in progress since Dec 1\n"
            " errors: No known data errors\n"))
        self.assertFalse(resilver[0]["scrub_active"])
        self.assertTrue(resilver[0]["resilver_active"])
        for bad in ("too\tfew\n", "a\tb\tc\td\te\tf\tg\th\textra\n",
                    "mirror\t1\t2\t3\t4\t5\t6\tONLINE\n",
                    "1pool\t1\t2\t3\t4\t5\t6\tONLINE\n"):
            with self.assertRaises(ValueError):
                zfs.parse_pool_list(bad)
        self.assertEqual(zfs.parse_pool_list("no pools available\n"), [])
        self.assertEqual(zfs.parse_datasets("no datasets available\n"), [])
        self.assertEqual(zfs.parse_snapshots("no datasets available\n"), [])
        datasets = zfs.parse_datasets(
            self.dataset("zroot/home", used=4096, avail=8192, refer=1024, mounted="yes") +
            self.dataset("zroot/clone", origin="zroot/home@snap1", mounted="-") +
            self.dataset("zroot/vol", kind="volume", quota="1048576") +
            self.dataset("zroot/.hidden") + self.dataset("zroot/%recv") +
            self.dataset("zroot/with space"))
        self.assertEqual((datasets[0]["used"], datasets[0]["avail"], datasets[0]["mounted"]),
                         (4096, 8192, True))
        self.assertEqual(datasets[1]["origin"], "zroot/home@snap1")
        self.assertFalse(datasets[1]["mounted"])
        self.assertEqual(datasets[2]["quota"], 1048576)
        self.assertEqual([row["name"] for row in datasets[3:]],
                         ["zroot/.hidden", "zroot/%recv", "zroot/with space"])
        snaps = zfs.parse_snapshots(
            "zroot/home@backup\t1024\t2048\t1700000000\t22\t9\n"
            "zroot/home@legacy\t-\t2048\tWed Dec 31 12:00 2026\t25\t8\n"
            "zroot/home@backup%1\t-\t2048\t1700000000\t29\t11\n"
            "vault/renamed@saved\t-\t2048\t1700000000\t22\t400\n"
            "zroot/another@copy\t-\t2048\t1700000000\t22\t401\n"
            "vault/home@backup\t-\t2048\t1700000000\t30\t402\n")
        self.assertEqual(snaps[0]["other_pool_copies"], ["vault/renamed@saved"])
        self.assertEqual(snaps[-1]["other_pool_copies"], [])
        self.assertEqual(zfs._history({"snapshots": snaps}, "vault/renamed"),
                         {"vault/renamed@saved": ("22", 400)})
        self.assertEqual(snaps[0]["snapshot"], "backup")
        self.assertEqual(snaps[0]["creation"], 1700000000)
        self.assertEqual(snaps[1]["creation"], None)
        self.assertEqual(snaps[1]["creation_text"], "Wed Dec 31 12:00 2026")
        self.assertEqual(snaps[2]["snapshot"], "backup%1")
        for bad in ("zroot/home\t1\t2\t3\t4\t5\n", "zroot/home@a@b\t1\t2\t3\t4\t5\n",
                    "-bad@snap\t1\t2\t3\t4\t5\n", "zroot/home@snap\t1\t2\t3\t-\t5\n",
                    "zroot/home@snap\t1\t2\t3\t4\t0\n"):
            with self.assertRaises(ValueError):
                zfs.parse_snapshots(bad)
        self.assertTrue(zfs._valid_pool("tank"))
        self.assertTrue(zfs._valid_pool("a" * 239))
        self.assertFalse(zfs._valid_pool("a" * 240))
        for bad in ("1pool", "-pool", "pool%x", "zroot/home",
                    "mirror", "raidz", "draid", "anymirror", "anyraid"):
            self.assertFalse(zfs._valid_pool(bad))
        self.assertTrue(zfs._valid_dataset("zroot"))
        self.assertTrue(zfs._valid_dataset("zroot/" + "a" * 249))
        self.assertFalse(zfs._valid_dataset("zroot/" + "a" * 250))
        self.assertTrue(zfs._valid_dataset("zroot/.hidden"))
        self.assertTrue(zfs._valid_dataset("zroot/%recv"))
        self.assertFalse(zfs._valid_dataset("zroot/.."))
        self.assertTrue(zfs._valid_dataset("zroot/" + "/".join(["a"] * 49)))
        self.assertFalse(zfs._valid_dataset("zroot/" + "/".join(["a"] * 50)))
        self.assertTrue(zfs._valid_snapshot("zroot@" + "a" * 249))
        self.assertFalse(zfs._valid_snapshot("zroot@" + "a" * 250))
        self.assertTrue(zfs._valid_snapshot("zroot/home@backup%1"))
        self.assertFalse(zfs._valid_snapshot("zroot/home@.."))

    def test_probe_and_protection(self):
        def command(*args, timeout=15):
            if args[0] == zfs.ZPOOL and "list" in args:
                return self.POOL_LIST
            if args[0] == zfs.ZPOOL and "status" in args:
                return self.POOL_STATUS
            if args[0] == zfs.ZFS and "filesystem,volume" in args:
                return (self.dataset("zroot", mounted="yes") +
                        self.dataset("zroot/ROOT") +
                        self.dataset("zroot/ROOT/default", mounted="yes") +
                        self.dataset("zroot/ROOT/default/usr") +
                        self.dataset("zroot/ROOT/old") +
                        self.dataset("zroot/home"))
            if args[0] == zfs.ZFS and "snapshot" in args:
                return "zroot/home@snap1\t128\t512\t1700000000\t99\t24\n"
            if args[0] == zfs.MOUNT:
                return "zroot/ROOT/default\t/\tzfs\trw\t0\t0\n"
            if args[0] == zfs.BECTL:
                return "default\tNR\t/\nold\t-\t-\n"
            raise AssertionError(args)

        with patch.object(zfs, "command", side_effect=command):
            report = zfs.probe()
        self.assertTrue(report["available"])
        self.assertEqual(report["root"], "zroot/ROOT/default")
        self.assertEqual(report["pools"][0]["health"], "ONLINE")
        self.assertEqual(report["pools"][0]["errors"], "No known data errors")
        self.assertEqual(report["datasets"][2]["mounted"], True)
        self.assertEqual(report["snapshots"][0]["name"], "zroot/home@snap1")
        self.assertEqual(len(report["boot_environments"]), 2)
        self.assertEqual(report["protected"],
                         ["zroot", "zroot/ROOT", "zroot/ROOT/default",
                          "zroot/ROOT/default/usr", "zroot/ROOT/old"])
        self.assertEqual(zfs._protected("zroot/ROOT/default", [
            {"name": "zroot"}, {"name": "zroot/ROOT"},
            {"name": "zroot/ROOT/default"}, {"name": "zroot/ROOT/old"},
            {"name": "zroot/home"}]),
            ["zroot", "zroot/ROOT", "zroot/ROOT/default", "zroot/ROOT/old"])
        self.assertEqual(zfs._be_datasets("zroot/ROOT/default", [
            {"name": "zroot"}, {"name": "zroot/ROOT"},
            {"name": "zroot/ROOT/default"}, {"name": "zroot/ROOT/default/usr"},
            {"name": "zroot/ROOT/old"}, {"name": "zroot/home"}]),
            {"zroot/ROOT", "zroot/ROOT/default", "zroot/ROOT/default/usr", "zroot/ROOT/old"})
        self.assertEqual(zfs._be_datasets("zroot", [
            {"name": "zroot"}, {"name": "zroot/home"}]), set())
        self.assertTrue(zfs.inside_boot_environment(
            "zroot/ROOT/default/usr", "zroot/ROOT/default", [
                {"name": "zroot/ROOT/default"}, {"name": "zroot/home"}]))
        self.assertFalse(zfs.inside_boot_environment(
            "zroot/home", "zroot/ROOT/default", [{"name": "zroot/home"}]))
        self.assertFalse(zfs.inside_boot_environment("zroot", "zroot", [{"name": "zroot"}]))
        self.assertEqual(zfs._protected("zroot", [{"name": "zroot"}, {"name": "zroot/home"}]),
                         ["zroot"])
        self.assertEqual(zfs._protected("zroot/ROOT", [
            {"name": "zroot"}, {"name": "zroot/ROOT"}, {"name": "zroot/home"}]),
            ["zroot", "zroot/ROOT"])
        calls = []

        def no_pools(*args, timeout=15):
            calls.append(args)
            if args[0] == zfs.ZPOOL and "list" in args:
                return "no pools available\n"
            raise AssertionError(args)

        with patch.object(zfs, "command", side_effect=no_pools):
            empty = zfs.probe()
        self.assertTrue(empty["available"])
        self.assertEqual(empty["error"], "")
        self.assertEqual((empty["root"], empty["pools"], empty["datasets"],
                          empty["snapshots"], empty["protected"], empty["boot_environments"]),
                         ("", [], [], [], [], []))
        self.assertEqual(len(calls), 1)
        with patch.object(zfs, "command", side_effect=ValueError("zpool not found")):
            unavailable = zfs.probe()
        self.assertFalse(unavailable["available"])
        self.assertIn("zpool not found", unavailable["error"])
        with patch.object(zfs, "command", side_effect=ValueError("zpool not found")):
            with self.assertRaisesRegex(ValueError, "zpool not found"):
                zfs.status()

    def backup_fixture(self, existing=False):
        report = self.report()
        report["pools"].append(dict(self.pool(), name="vault"))
        report["datasets"].append(self.row("vault"))
        if existing:
            report["datasets"].append(dict(self.row("vault/copy"), readonly=True))
        return report

    def test_transfer_rejects_invalid_or_unsafe_targets_before_send(self):
        report = self.backup_fixture()
        with patch.object(zfs, "command") as run:
            for op, target in (("backup", "zroot/other"), ("restore", "zroot/home"),
                               ("restore", "zroot/ROOT/other"), ("restore", "zroot/home/child/new"),
                               ("restore", "zroot/vol/child"), ("restore", "vault"),
                               ("backup", "vault/bad name"), ("backup", "vault/../data"),
                               ("backup", "vault/absent/new"), ("restore", "zroot/scratch/new"),
                               ("restore", "zroot/clone")):
                with self.subTest(target=target), self.assertRaises(ValueError):
                    zfs._transfer(report, op, "zroot/home@snap1", target)
            report["root_error"] = "cannot verify root"
            with self.assertRaisesRegex(ValueError, "cannot verify root"):
                zfs._transfer(report, "backup", "zroot/home@snap1", "vault/copy")
            run.assert_not_called()

    def test_full_backup_protection_and_identity(self):
        for encrypted, flag in (("off", "-c"), ("aes-256-gcm", "-w")):
            settings = {"readonly": "on", "mountpoint": "none", "canmount": "off",
                        zfs.BACKUP_SOURCE: "45"}
            props = [{"guid": "45", "encryption": encrypted},
                     dict(settings, encryption=encrypted), {"guid": "20"}]
            with (self.subTest(encrypted=encrypted), patch.object(zfs, "_stream") as stream,
                  patch.object(zfs, "_properties", side_effect=props),
                  patch.object(zfs, "_history", return_value={"zroot/home@snap1": ("20", 7)})):
                result = zfs._transfer(self.backup_fixture(), "backup", "zroot/home@snap1", "vault/copy")
                self.assertIn("Full backup", result)
                self.assertIn("Excluded 1 descendant", result)
                send, receive = stream.call_args.args
                self.assertEqual(send, [zfs.ZFS, "send", flag, "zroot/home@snap1"])
                self.assertEqual(receive[:3], [zfs.ZFS, "receive", "-u"])
                self.assertEqual(receive[-1], "vault/copy@snap1")
                self.assertNotIn("-F", receive)
                for key, value in settings.items():
                    self.assertIn(f"{key}={value}", receive)

    def test_restore_zvol_requires_correct_snapshot_and_stays_hidden(self):
        report = self.backup_fixture()
        report["snapshots"].append(self.snapshot("zroot/vol@clean"))
        with (patch.object(zfs, "_stream") as stream, patch.object(zfs, "_properties",
              side_effect=[{"guid": "33", "encryption": "off"}, {"readonly": "off", "volmode": "none"},
                           {"guid": "202"}]),
              patch.object(zfs, "_history", return_value={"zroot/vol@clean": ("101", 15)})):
            with self.assertRaisesRegex(ValueError, "verification failed"):
                zfs._transfer(report, "restore", "zroot/vol@clean", "vault/new")
            self.assertIn("volmode=none", stream.call_args.args[1])
            self.assertNotIn("mountpoint=none", stream.call_args.args[1])

    def test_backup_incremental_only_from_matching_latest_snapshot(self):
        report = self.backup_fixture(existing=True)
        source = {"zroot/home@snap1": ("48", 7), "zroot/home@older": ("18", 2)}
        previous = {"vault/copy@older": ("18", 550)}
        settings = {"readonly": "on", "mountpoint": "none", "canmount": "off",
                    zfs.BACKUP_SOURCE: "17"}
        for copies, expected in [(previous, "Incremental"),
                                 ({"vault/copy@renamed": ("18", 550)}, "Incremental"),
                                 ({"vault/copy@renamed": ("48", 901)}, "Already"),
                                 ({"vault/copy@snap1": ("48", 900)}, "Already"),
                                 ({"vault/copy@snap1": ("78", 900)}, None),
                                 ({"vault/copy@older": ("81", 450)}, None),
                                 ({**previous, "vault/copy@foreign": ("44", 701)}, None),
                                 ({}, None)]:
            with (self.subTest(copies=copies), patch.object(zfs, "_stream") as stream,
                  patch.object(zfs, "_properties", side_effect=[
                      {"guid": "17", "encryption": "off"}, settings, settings, {"guid": "48"}]),
                  patch.object(zfs, "_history", side_effect=[source, copies])):
                if expected:
                    result = zfs._transfer(report, "backup", "zroot/home@snap1", "vault/copy")
                    self.assertIn(expected, result)
                    if expected == "Already":
                        self.assertIn(next(iter(copies)), result)
                else:
                    with self.assertRaises(ValueError):
                        zfs._transfer(report, "backup", "zroot/home@snap1", "vault/copy")
                if expected == "Incremental":
                    self.assertEqual(stream.call_args.args[0][-3:],
                                     ["-i", "zroot/home@older", "zroot/home@snap1"])
                    self.assertEqual(stream.call_args.args[1],
                                     [zfs.ZFS, "receive", "-u", "vault/copy@snap1"])
                else:
                    stream.assert_not_called()

    def test_backup_markers_cannot_be_inherited_or_mismatched(self):
        with patch.object(zfs, "command", return_value=(
                f"{zfs.BACKUP_SOURCE}\t17\tinherited from vault\n")):
            with self.assertRaisesRegex(ValueError, "not an Adamantium backup"):
                zfs._properties("vault/copy", zfs.BACKUP_SOURCE)
        with patch.object(zfs, "command", return_value=f"{zfs.BACKUP_SOURCE}\t18\tlocal\n"):
            with self.assertRaisesRegex(ValueError, "expected"):
                zfs._check_target("vault/copy", {zfs.BACKUP_SOURCE: "17"})

    def test_encrypted_backup_never_accepts_an_unencrypted_copy(self):
        props = [{"guid": "17", "encryption": "aes-256-gcm"},
                 {"readonly": "on", "mountpoint": "none", "canmount": "off",
                  zfs.BACKUP_SOURCE: "17", "encryption": "off"}]
        with (patch.object(zfs, "_stream") as stream,
              patch.object(zfs, "_properties", side_effect=props),
              patch.object(zfs, "_history", return_value={"zroot/home@snap1": ("48", 7)})):
            with self.assertRaisesRegex(ValueError, "expected encryption"):
                zfs._transfer(self.backup_fixture(existing=True), "backup",
                              "zroot/home@snap1", "vault/copy")
            stream.assert_not_called()

    def test_binary_stream_forwards_data_and_requires_both_exits(self):
        python = control.sys.executable
        send = [python, "-c", "import sys; sys.stdout.buffer.write(bytes(range(256)) * 4096)"]
        receive = [python, "-c", "import sys; sys.exit(sys.stdin.buffer.read()!=bytes(range(256))*4096)"]
        zfs._stream(send, receive)
        for sender, reader in (([python, "-c", send[-1] + "; sys.exit(2)"], receive),
                               (send, [python, "-c", "import sys; sys.exit(3)"]),
                               (send, ["/no/such/receiver"])):
            with self.subTest(reader=reader), self.assertRaisesRegex(ValueError, "transfer failed"):
                zfs._stream(sender, reader)

    def test_plan_snapshots_and_datasets(self):
        report = self.report()
        plan = lambda op, *args: zfs._plan(report, op, list(args))
        self.assertEqual(plan("snapshot-create", "zroot/home", "backup"),
                         ((zfs.ZFS, "snapshot", "zroot/home@backup"),
                          "Created snapshot 'zroot/home@backup'."))
        for dataset, name in (("zroot/home", "snap1"), ("zroot/home", "bad name"),
                              ("zroot/home", "-bad"), ("missing", "backup"),
                              ("zroot/home", "a" * 64)):
            with self.subTest(dataset=dataset, name=name), self.assertRaises(ValueError):
                plan("snapshot-create", dataset, name)
        self.assertEqual(plan("snapshot-destroy", "zroot/ROOT/default@boot")[0],
                         (zfs.ZFS, "destroy", "zroot/ROOT/default@boot"))
        with self.assertRaisesRegex(ValueError, "dependent clone"):
            plan("snapshot-destroy", "zroot/home@snap1")
        self.assertEqual(plan("snapshot-rollback", "zroot/home@snap1")[0],
                         (zfs.ZFS, "rollback", "zroot/home@snap1"))
        with self.assertRaisesRegex(ValueError, "protected"):
            plan("snapshot-rollback", "zroot/ROOT/default@boot")
        with self.assertRaisesRegex(ValueError, "unknown snapshot"):
            plan("snapshot-rollback", "zroot/home@missing")
        nested_snapshot = self.report()
        nested_snapshot["snapshots"].append(self.snapshot("zroot/ROOT/default/usr@boot"))
        with self.assertRaisesRegex(ValueError, "protected"):
            zfs._plan(nested_snapshot, "snapshot-rollback",
                      ["zroot/ROOT/default/usr@boot"])
        with self.assertRaisesRegex(ValueError, "protected"):
            zfs._plan(nested_snapshot, "dataset-destroy", ["zroot/ROOT/default/usr"])
        self.assertEqual(plan("dataset-create", "zroot/home", "new"),
                         ((zfs.ZFS, "create", "zroot/home/new"),
                          "Created dataset 'zroot/home/new'."))
        self.assertEqual(plan("dataset-create", "zroot", "new")[0],
                         (zfs.ZFS, "create", "zroot/new"))
        pool_root = self.report()
        pool_root["root"] = "zroot"
        pool_root["protected"] = ["zroot"]
        self.assertEqual(zfs._plan(pool_root, "dataset-create", ["zroot", "new"])[0],
                         (zfs.ZFS, "create", "zroot/new"))
        for parent, name in (("zroot/ROOT/default", "new"), ("zroot/ROOT", "new"),
                             ("zroot/ROOT/default/usr", "new"), ("zroot/ROOT/old", "new"),
                             ("zroot/vol", "new"), ("zroot/home", "child"),
                             ("zroot/home", "bad/name"), ("zroot/home", ".hidden"),
                             ("missing", "new")):
            with self.subTest(parent=parent, name=name), self.assertRaises(ValueError):
                plan("dataset-create", parent, name)
        self.assertEqual(plan("dataset-destroy", "zroot/home/child")[0],
                         (zfs.ZFS, "destroy", "zroot/home/child"))
        with self.assertRaisesRegex(ValueError, "protected"):
            plan("dataset-destroy", "zroot/ROOT/old")
        for name in ("zroot", "zroot/ROOT"):
            with self.assertRaisesRegex(ValueError, "protected"):
                zfs._plan(self.report(), "dataset-destroy", [name])
        mounted = self.report()
        for row in mounted["datasets"]:
            if row["name"] == "zroot/home":
                row["mounted"] = True
        with self.assertRaisesRegex(ValueError, "mounted"):
            zfs._plan(mounted, "dataset-destroy", ["zroot/home"])
        copy = self.report()
        copy["datasets"].append(self.row("zroot/parent"))
        copy["datasets"].append(self.row("zroot/parent/kid"))
        with self.assertRaisesRegex(ValueError, "child datasets"):
            zfs._plan(copy, "dataset-destroy", ["zroot/parent"])
        copy = self.report()
        copy["datasets"].append(self.row("zroot/snapme"))
        copy["snapshots"].append(self.snapshot("zroot/snapme@one"))
        with self.assertRaisesRegex(ValueError, "has snapshots"):
            zfs._plan(copy, "dataset-destroy", ["zroot/snapme"])
        copy = self.report()
        copy["datasets"].append(self.row("zroot/source"))
        copy["datasets"].append(self.row("zroot/source-clone", origin="zroot/source@snap"))
        with self.assertRaisesRegex(ValueError, "dependent clones"):
            zfs._plan(copy, "dataset-destroy", ["zroot/source"])

    def test_unverified_root_preserves_inventory_but_blocks_dataset_changes(self):
        datasets = (self.dataset("zroot/ROOT/current version", mounted="yes") +
                    self.dataset("zroot/ROOT/old"))
        snapshots = "zroot/ROOT/current version@boot\t0\t100\t1700000000\t23\t19\n"
        mounted = "zroot/ROOT/current version /\t\t\tzfs\trw\t0 0\n"

        def probe(mount):
            results = [self.POOL_LIST, self.POOL_STATUS, datasets, snapshots, mount, ""]
            with patch.object(zfs, "command", side_effect=results):
                report = zfs.probe()
            self.assertTrue(report["available"], report["error"])
            return report

        report = probe(mounted)
        self.assertEqual(report["root"], "zroot/ROOT/current version")
        self.assertIn("zroot/ROOT/old", report["protected"])
        ufs = probe("/dev/ada0p2 / ufs rw 1 1\n")
        self.assertFalse(ufs.get("root_error"))
        self.assertEqual(zfs._plan(ufs, "dataset-create", ["zroot/ROOT/old", "child"])[0],
                         (zfs.ZFS, "create", "zroot/ROOT/old/child"))
        for mount in (ValueError("mount timed out"), "", "devfs /dev devfs rw 0 0\n",
                      mounted + mounted, "-invalid / zfs rw 0 0\n",
                      "zroot/ROOT/missing / zfs rw 0 0\n"):
            with self.subTest(mount=mount):
                report = probe(mount)
                self.assertIn("Cannot verify", report["root_error"])
                self.assertEqual(len(report["snapshots"]), 1)
                self.assertEqual(zfs._plan(report, "scrub-start", ["zroot"])[0],
                                 (zfs.ZPOOL, "scrub", "zroot"))
                self.assertEqual(zfs._plan(report, "snapshot-create", ["zroot/ROOT/old", "safe"])[0],
                                 (zfs.ZFS, "snapshot", "zroot/ROOT/old@safe"))
                with patch.object(zfs, "require_host_root"), \
                        patch.object(zfs, "locked", return_value=nullcontext()), \
                        patch.object(zfs, "status", return_value=report), \
                        patch.object(zfs, "command") as command:
                    for operation, args in (("dataset-create", ["zroot/ROOT/old", "child"]),
                                            ("dataset-destroy", ["zroot/ROOT/old"]),
                                            ("backup", ["zroot/ROOT/current version@boot", "vault/old"]),
                                            ("restore", ["zroot/ROOT/current version@boot", "zroot/rescue"]),
                                            ("snapshot-rollback", ["zroot/ROOT/current version@boot"])):
                        with self.assertRaisesRegex(ValueError, "Cannot verify"):
                            zfs.manage(operation, args)
                    command.assert_not_called()

    def test_snapshot_commands_require_one_known_target(self):
        report = self.report()
        long_dataset = "zroot/" + "x" * 247
        report["datasets"].append(self.row(long_dataset))
        self.assertEqual(zfs._plan(report, "snapshot-create", [long_dataset, "x"])[0],
                         (zfs.ZFS, "snapshot", long_dataset + "@x"))
        with self.assertRaisesRegex(ValueError, "too long"):
            zfs._plan(report, "snapshot-create", [long_dataset, "xx"])
        for suffix in ("%", "last%", "%first", "first%last"):
            target = "zroot/home@" + suffix
            report["snapshots"].append(self.snapshot(target))
            with self.assertRaisesRegex(ValueError, "range"):
                zfs._plan(report, "snapshot-destroy", [target])
        report["snapshots"].append(self.snapshot("zroot/ROOT/new@boot"))
        with self.assertRaisesRegex(ValueError, "unknown dataset"):
            zfs._plan(report, "snapshot-rollback", ["zroot/ROOT/new@boot"])

    def test_plan_scrub_and_clear(self):
        report = self.report()
        self.assertEqual(zfs._plan(report, "scrub-start", ["zroot"])[0],
                         (zfs.ZPOOL, "scrub", "zroot"))
        with self.assertRaisesRegex(ValueError, "no active scrub"):
            zfs._plan(report, "scrub-stop", ["zroot"])
        self.assertEqual(zfs._plan(report, "clear", ["zroot"])[0],
                         (zfs.ZPOOL, "clear", "zroot"))
        report["pools"] = [self.pool(scrub_active=True)]
        with self.assertRaisesRegex(ValueError, "already scrubbing"):
            zfs._plan(report, "scrub-start", ["zroot"])
        self.assertEqual(zfs._plan(report, "scrub-stop", ["zroot"])[0],
                         (zfs.ZPOOL, "scrub", "-s", "zroot"))
        report["pools"] = [self.pool(scrub_active=True, scrub_paused=True)]
        self.assertEqual(zfs._plan(report, "scrub-start", ["zroot"])[0],
                         (zfs.ZPOOL, "scrub", "zroot"))
        report["pools"] = [dict(self.pool(), resilver_active=True)]
        with self.assertRaisesRegex(ValueError, "resilvering"):
            zfs._plan(report, "scrub-start", ["zroot"])
        with self.assertRaisesRegex(ValueError, "no active scrub"):
            zfs._plan(report, "scrub-stop", ["zroot"])
        for operation in ("scrub-start", "scrub-stop", "clear"):
            for name in ("missing", "-zroot", "zroot/home", ""):
                with self.subTest(operation=operation, name=name), self.assertRaises(ValueError):
                    zfs._plan(self.report(), operation, [name])

    def test_manage_status_mutations_and_lock(self):
        report = self.report()
        with patch.object(zfs, "status", return_value=report) as status:
            self.assertEqual(zfs.manage("status", []), report)
        status.assert_called_once_with()
        for operation, args in (("status", ["extra"]), ("unknown", []),
                                ("snapshot-destroy", []), ("snapshot-destroy", ["a", "b"])):
            with self.subTest(operation=operation, args=args), self.assertRaises(ValueError):
                zfs.manage(operation, args)
        updated = dict(report, message="Created snapshot 'zroot/home@backup'.")
        with patch.object(zfs, "require_host_root") as root, \
             patch.object(zfs, "locked", return_value=nullcontext()) as lock, \
             patch.object(zfs, "status", side_effect=[report, updated]), \
             patch.object(zfs, "command") as command:
            result = zfs.manage("snapshot-create", ["zroot/home", "backup"])
        root.assert_called_once_with()
        lock.assert_called_once_with()
        command.assert_called_once_with(zfs.ZFS, "snapshot", "zroot/home@backup")
        self.assertEqual(result["message"], updated["message"])
        with patch.object(zfs, "require_host_root", side_effect=ValueError("requires root")), \
             patch.object(zfs, "locked") as lock, patch.object(zfs, "status") as status, \
             patch.object(zfs, "command") as command:
            with self.assertRaisesRegex(ValueError, "requires root"):
                zfs.manage("scrub-start", ["zroot"])
        lock.assert_not_called()
        status.assert_not_called()
        command.assert_not_called()
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(zfs, "LOCK", str(Path(tmp) / "lock")):
                with zfs.locked():
                    with self.assertRaisesRegex(ValueError, "in progress"):
                        with zfs.locked():
                            pass

    def test_display_and_cli(self):
        report = self.report()
        with redirect_stdout(io.StringIO()) as output:
            zfs.display(report)
        text = output.getvalue()
        self.assertIn("zroot  ONLINE", text)
        self.assertIn("Datasets", text)
        self.assertIn("zroot/home", text)
        self.assertIn("Snapshots", text)
        self.assertIn("zroot/home@snap1", text)
        with redirect_stdout(io.StringIO()) as output:
            zfs.display(dict(report, message="Destroyed dataset 'zroot/home/child'."))
        text = output.getvalue()
        self.assertIn("Destroyed dataset 'zroot/home/child'.", text)
        self.assertNotIn("Datasets", text)
        with redirect_stdout(io.StringIO()) as output:
            zfs.display({"available": False, "error": "zpool not found"})
        self.assertIn("ZFS unavailable: zpool not found", output.getvalue())
        for argv in (["adamantiumctl", "--json", "zfs", "status"],
                     ["adamantiumctl", "zfs", "status", "--json"]):
            with self.subTest(argv=argv), patch.object(zfs, "manage", return_value=report) as manage, \
                 patch.object(control.sys, "argv", argv), redirect_stdout(io.StringIO()) as output:
                self.assertEqual(control.main(), 0)
                self.assertEqual(manage.call_args, call("status", []))
                payload = json.loads(output.getvalue())
                self.assertEqual((payload["version"], payload["kind"], payload["available"]),
                                 (1, "zfs", True))
        with patch.object(zfs, "manage", return_value=dict(report, message="Started scrub on pool 'zroot'.")), \
             patch.object(control.sys, "argv", ["adamantiumctl", "zfs", "scrub-start", "zroot"]), \
             redirect_stdout(io.StringIO()) as output:
            self.assertEqual(control.main(), 0)
        self.assertIn("Started scrub on pool 'zroot'.", output.getvalue())
        with patch.object(zfs, "manage", side_effect=ValueError("invalid pool name")), \
             patch.object(control.sys, "argv", ["adamantiumctl", "zfs", "scrub-start", "bad/pool"]), \
             redirect_stderr(io.StringIO()) as output:
            self.assertEqual(control.main(), 1)
        self.assertIn("invalid pool name", output.getvalue())
