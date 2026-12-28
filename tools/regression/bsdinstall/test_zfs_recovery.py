# SPDX-License-Identifier: BSD-2-Clause
"""Test the mirror probe on small ordinary files, without a live ZFS pool."""

from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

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

    def test_backup_verification_checks_identity_and_isolation(self):
        for restore, volume, properties in (
                (False, False, "on\toff\tno\tnone"),
                (True, False, "off\tnoauto\tno\tnone"),
                (False, True, "on\tnone"),
                (True, True, "off\tnone")):
            with self.subTest(restore=restore, volume=volume), \
                    patch.object(recovery.os.path, "lexists", return_value=False) as exposed, \
                    patch.object(recovery, "command") as command:
                def check():
                    recovery.check_copy("vault/data", "@save", "123", restore=restore, volume=volume)

                command.side_effect = ["123", properties]
                check()
                for guid in ("124", "0", "-"):
                    command.side_effect = [guid]
                    with self.assertRaisesRegex(RuntimeError, "GUID|identity"):
                        check()
                for wrong in ("off\tdev", "on\toff\tyes\tnone", "on\ton\tno\t/data"):
                    command.side_effect = ["123", wrong]
                    with self.assertRaisesRegex(RuntimeError, "unsafe"):
                        check()
                if volume:
                    exposed.return_value = True
                    command.side_effect = ["123"]
                    with self.assertRaisesRegex(RuntimeError, "exposed zvol"):
                        check()

    def test_no_restore_after_a_failed_source_export(self):
        (self.work / "original").mkdir()
        (self.work / "original/disk").write_bytes(b"old")
        manager = Mock()
        manager.manage.side_effect = [
            {"message": "Full backup"}, {"message": "Already backed up"}, {},
            {"message": "Already backed up to 'vault/backup@saved'."},
            {"message": "Incremental backup"}, {}, {}]

        def command(binary, operation, *args):
            if operation == "export":
                raise RuntimeError("export failed")
            return "123"

        with patch.object(recovery, "command", side_effect=command), \
                patch.object(recovery, "quota_failure"), \
                patch.object(recovery, "interrupted_incremental"), \
                patch.object(recovery, "identity", side_effect=["1", "2", "2", "3", "2", "4"]), \
                patch.object(recovery, "check_copy"), \
                patch.object(recovery, "volume_node", return_value=Path(self.left.name)), \
                redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, "export failed"):
            recovery.backups(manager, self.work, "original_pool", "123", "vault")
        self.assertEqual([call.args[0] for call in manager.manage.call_args_list], [
            "backup", "backup", "snapshot-create", "backup", "backup", "snapshot-create", "backup"])

    def test_encrypted_copy_must_stay_locked(self):
        row = "aes-256-gcm\tvault/data\traw\tunavailable\tno"
        with patch.object(recovery, "command", return_value=row) as command:
            recovery.check_locked("vault/data")
            for old, new in (("aes-256-gcm", "off"), ("vault/data", "vault"),
                             ("unavailable", "available"), ("no", "yes"), ("raw", "-")):
                command.return_value = row.replace(old, new)
                with self.subTest(old=old), self.assertRaisesRegex(RuntimeError, "locked"):
                    recovery.check_locked("vault/data")

    def test_encrypted_restore_failure_unmounts_unloads_and_removes_key(self):
        for name in ("members", "encrypted", "unlocked"):
            (self.work / name).mkdir()
        manager = Mock()
        calls = []

        def command(binary, operation, *args):
            calls.append((operation, args[-1]))
            if operation == "get":
                return "123"
            if operation == "list":
                return "vault"
            if operation == "load-key":
                key, = (self.work / "members").iterdir()
                self.assertEqual(key.stat().st_size, 32)
                self.assertEqual(key.stat().st_mode & 0o777, 0o600)
                self.assertEqual(args, ("-L", key.as_uri(), "vault/recovered_encrypted"))
            if operation == "mount":
                (self.work / "unlocked/disk").write_bytes(b"bad")

        with patch.object(recovery, "command", side_effect=command), \
                patch.object(recovery, "check_locked"), patch.object(recovery, "check_copy"), \
                redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, "data mismatch"):
            recovery.encrypted_backups(manager, self.work, "source", "123", "vault")
        self.assertEqual(list((self.work / "members").iterdir()), [])
        self.assertLess(calls.index(("unload-key", "source/encrypted")), calls.index(("export", "source")))
        self.assertLess(calls.index(("export", "source")), calls.index(("load-key", "vault/recovered_encrypted")))
        self.assertEqual(calls[-2:], [("unmount", "vault/recovered_encrypted"),
                                      ("unload-key", "vault/recovered_encrypted")])
        self.assertEqual([call.args for call in manager.manage.call_args_list[-3:]], [
            ("backup", ["source/encrypted@saved", "vault/encrypted"]),
            ("backup", ["source/encrypted@later", "vault/encrypted"]),
            ("restore", ["vault/encrypted@later", "vault/recovered_encrypted"])])

    def test_snapshot_overlay_and_shutdown_evidence_required(self):
        firmware = self.work / "firmware"
        firmware.write_bytes(b"test")
        for mode in ("manager", "encryption", "missing-interruption", "missing-encryption", "missing-cleanup"):
            manager = mode != "missing-cleanup"
            encrypted = mode.endswith("encryption")
            out = self.work / mode
            argv = ["zfs_recovery.py", "workstation.qcow2", str(out), "--bhyve-uefi", str(firmware)]
            if manager:
                argv.append("--check-encryption" if encrypted else "--check-manager")

            def run(args):
                self.assertIsNone(args.linux)
                self.assertEqual((out / "payload/zfsmgr.py").exists(), manager)
                self.assertEqual((out / "payload/check-encryption").exists(), encrypted)
                events = ["ZFS_CLONE_ROLLBACK_PASS", "ZFS_SPARSE_RECLAIM_PASS",
                          "ZFS_SINGLE_COPY_FAULT 1048576 131072",
                          "ZFS_MIRROR_REPAIR_PASS"]
                if manager:
                    events.insert(0, "ZFS_MANAGER_PASS")
                    events.append("ZFS_QUOTA_REJECTED")
                    if mode != "missing-interruption":
                        events.append("ZFS_INTERRUPTED_REJECTED")
                    events.extend(["ZFS_BACKUP_PASS", "ZFS_RESTORE_PASS",
                                   "ZFS_VOLUME_RESTORE_PASS"])
                    if mode == "encryption":
                        events.extend(["ZFS_RAW_BACKUP_PASS", "ZFS_RAW_RESTORE_PASS"])
                    events.append("ZFS_RECOVERY_CLEANUP_PASS")
                (out / "serial.log").write_text("\r\n".join(events))

            with patch("sys.argv", argv), patch.object(nested_guest, "run", side_effect=run), \
                    redirect_stdout(io.StringIO()):
                if not mode.startswith("missing-"):
                    recovery.main()
                else:
                    with self.assertRaisesRegex(RuntimeError, "missing"):
                        recovery.main()
