# SPDX-License-Identifier: BSD-2-Clause
"""Test the mirror probe on small ordinary files, without a live ZFS pool."""

from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import nested_guest
import zfs_recovery as recovery


class MirrorRecovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.size = 4 * 1024 * 1024
        self.offset = recovery.MARGIN
        self.payload = os.urandom(recovery.RECORD)
        self.left, self.right = self.member("left"), self.member("right")

    def member(self, name):
        file = (self.work / name).open("xb+")
        self.addCleanup(file.close)
        file.truncate(self.size)
        os.pwrite(file.fileno(), self.payload, self.offset)
        return file

    def test_exactly_one_bit_on_one_member(self):
        with patch.object(recovery, "VDEV_SIZE", self.size), redirect_stdout(io.StringIO()):
            offset = recovery.damage_copy(self.left, self.right, self.payload)
        self.assertEqual(offset, self.offset)
        left = Path(self.left.name).read_bytes()
        right = Path(self.right.name).read_bytes()
        changed = offset + recovery.RECORD // 2
        self.assertEqual(left[:changed], right[:changed])
        self.assertEqual(left[changed] ^ right[changed], 1)
        self.assertEqual(left[changed + 1:], right[changed + 1:])
        self.assertEqual(right[offset:offset + recovery.RECORD], self.payload)

    def test_rejects_unsafe_record_locations_before_any_write(self):
        with patch.object(recovery, "VDEV_SIZE", self.size):
            for offsets in ((), (0,), (self.offset + 1,), (self.offset * 2,),
                            (self.offset, self.offset * 2), (self.size - recovery.RECORD,)):
                with self.subTest(offsets=offsets):
                    self.right.truncate(0)
                    self.right.truncate(self.size)
                    for offset in offsets:
                        os.pwrite(self.right.fileno(), self.payload, offset)
                    with self.assertRaises(RuntimeError), patch.object(recovery.os, "pwrite") as write:
                        recovery.damage_copy(self.left, self.right, self.payload)
                    write.assert_not_called()
            os.link(self.left.name, self.work / "alias")
            with self.assertRaisesRegex(RuntimeError, "unexpected mirror"):
                recovery.record_offset(self.left, self.payload)

    def test_status_must_identify_repair_of_the_damaged_member(self):
        good = """  scan: scrub repaired 128K in 00:00:01 with 0 errors on Sun Dec 27
          /test/left   ONLINE 0 0 1
          /test/right  ONLINE 0 0 0
errors: No known data errors"""
        recovery.verify_repair(good, "/test/left", "/test/right")
        for old, replacement in (("128K", "0B"), ("0 errors", "1 errors"),
                                 ("0 0 1", "0 0 0"), ("0 0 0", "0 0 1"),
                                 ("left", "unknown"), ("ONLINE", "DEGRADED"),
                                 ("No known data errors", "Permanent errors")):
            with self.subTest(old=old), self.assertRaises(RuntimeError):
                recovery.verify_repair(good.replace(old, replacement), "/test/left", "/test/right")

    def test_host_paths_never_reach_pool_commands(self):
        subprocess.run(["sh", "-n"], input=recovery.HOST, text=True, check=True)
        with patch.object(recovery, "command") as command, self.assertRaises(RuntimeError):
            recovery.guest(self.work)
        command.assert_not_called()

    def test_reclaim_must_release_space_and_preserve_data(self):
        # Simulate a backend acknowledging deallocation without implementing it.
        with patch.object(recovery, "command") as command, self.assertRaisesRegex(
                RuntimeError, "unexpected sparse allocation"):
            recovery.sparse_disk("test", self.work)
        self.assertEqual(command.call_args_list[2].args,
                         ("truncate", "-d", "-o", "8388608", "-l", "4194304", self.work / "thin.raw"))

    def test_pool_command_boundaries(self):
        # A naming collision or failed export must never reach a raw write.
        for failing, expected in (("create", ["create"]),
                                  ("export", ["create", "get", "sync", "export"]),
                                  ("scrub", ["create", "get", "sync", "export", "fault",
                                             "import", "get", "scrub", "export"])):
            work = self.work / f"adam-zfs.{failing}"
            work.mkdir()
            pool = "adamtest_" + failing
            members = work / "members"
            members.mkdir(mode=0o700)
            history = []

            def command(binary, operation, *args):
                self.assertEqual(binary, "zpool")
                history.append(operation)
                if operation == "create":
                    self.assertIn("cachefile=none", args)
                    self.assertEqual(args[-4:], (pool, "mirror", str(members / "left"),
                                                 str(members / "right")))
                elif operation == "import":
                    self.assertEqual(args, ("-d", members, "-o", "cachefile=none", "1234"))
                else:
                    self.assertEqual(args[-1], pool)
                if operation == failing:
                    raise RuntimeError("simulated failure")
                return "1234"

            with self.subTest(failing=failing), patch.object(recovery, "verify_workdir"), \
                    patch.object(recovery, "command", side_effect=command), \
                    patch.object(recovery, "snapshots", return_value=work), \
                    patch.object(recovery, "sparse_disk"), \
                    patch.object(recovery, "damage_copy", side_effect=lambda *a: history.append("fault")):
                with self.assertRaisesRegex(RuntimeError, "simulated failure"):
                    recovery.guest(work)
                self.assertEqual(history, expected)

    def test_snapshot_overlay_and_shutdown_evidence_required(self):
        firmware = self.work / "firmware"
        firmware.write_bytes(b"test")
        for manager in (True, False):
            out = self.work / str(manager)
            argv = ["zfs_recovery.py", "workstation.qcow2", str(out), "--bhyve-uefi", str(firmware)]
            if manager:
                argv.append("--check-manager")

            def run(args):
                self.assertIsNone(args.linux)
                self.assertEqual((out / "payload/zfsmgr.py").exists(), manager)
                events = ["ZFS_CLONE_ROLLBACK_PASS", "ZFS_SPARSE_RECLAIM_PASS",
                          "ZFS_SINGLE_COPY_FAULT 1048576 131072",
                          "ZFS_MIRROR_REPAIR_PASS"]
                if manager:
                    events.insert(0, "ZFS_MANAGER_PASS")
                    events.append("ZFS_RECOVERY_CLEANUP_PASS")
                (out / "serial.log").write_text("\r\n".join(events))

            with patch("sys.argv", argv), patch.object(nested_guest, "run", side_effect=run), \
                    redirect_stdout(io.StringIO()):
                if manager:
                    recovery.main()
                else:
                    with self.assertRaisesRegex(RuntimeError, "missing"):
                        recovery.main()
