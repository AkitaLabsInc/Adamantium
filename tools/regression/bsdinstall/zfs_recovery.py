#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Verify ZFS snapshots, clones, space reclamation, mirror repair and backups in a VM."""

from contextlib import contextmanager
import mmap
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time


HOST = r"""#!/bin/sh
set -eu
umask 077
export PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin LC_ALL=C
test -f /root/workstation-iso-test
test "$(sysctl -n kern.vm_guest)" = kvm
test ! -L /tmp
test -x /usr/local/bin/python3
kldload -n zfs
work=$(mktemp -d /tmp/adam-zfs.XXXXXXXX)
mkdir "$work/members"
mounted=no
cleanup()
{
    if [ "$mounted" = yes ]; then umount "$work/members" || return 1; fi
    rmdir "$work/members"
    for dir in original clone recovered encrypted unlocked; do
        if [ -d "$work/$dir" ]; then rmdir "$work/$dir"; fi
    done
    rmdir "$work"
}
trap cleanup EXIT
# The datasets and their temporary backing store must be siblings.
# Mounting ZFS on tmpfs on ZFS inverts the vnode order on unmount.
mount -t tmpfs -o size=384m tmpfs "$work/members"
mounted=yes
chmod 0700 "$work/members"
/usr/local/bin/python3 -BIu /mnt/zfs_recovery.py --in-guest "$work"
cleanup
trap - EXIT
echo ZFS_RECOVERY_CLEANUP_PASS
"""

VDEV_SIZE = 128 * 1024 * 1024
RECORD = 128 * 1024
MARGIN = 1024 * 1024


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def command(*args):
    return subprocess.check_output(args, text=True, timeout=180).strip()


def verify_workdir(work):
    require(sys.platform.startswith("freebsd") and os.geteuid() == 0 and
            Path(__file__) == Path("/mnt/zfs_recovery.py") and
            Path("/root/workstation-iso-test").is_file() and
            command("sysctl", "-n", "kern.vm_guest") == "kvm",
            "requires the isolated workstation test guest")
    devices = work / "members"
    require(re.fullmatch(r"/tmp/adam-zfs\.[A-Za-z0-9]{8}", str(work)) and
            devices.resolve() == devices and list(work.iterdir()) == [devices] and
            devices.is_mount() and not any(devices.iterdir()), "expected a fresh private mount")
    for path in (work, devices):
        meta = path.stat()
        require(meta.st_uid == 0 and not meta.st_mode & 0o077, "expected private directory")
    require(any(line.split()[:3] == ["tmpfs", str(devices), "tmpfs"]
                for line in command("mount", "-p").splitlines()),
            "expected private tmpfs")


def record_offset(file, payload):
    meta = os.fstat(file.fileno())
    require(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1 and meta.st_size == VDEV_SIZE
            and len(payload) == RECORD, "unexpected mirror file or payload")
    with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as image:
        offset = image.find(payload)
        require(MARGIN <= offset <= VDEV_SIZE - MARGIN - RECORD and offset % 4096 == 0
                and image.find(payload, offset + 1) == -1,
                "expected one aligned test record outside the labels")
    return offset


def damage_copy(left, right, payload):
    # Both descriptors refer to files we created exclusively on tmpfs and
    # retained across export. Never reopen a path to change a mirror member.
    offset = record_offset(left, payload)
    require(record_offset(right, payload) == offset, "mirror records differ")
    i = RECORD // 2
    changed = payload[:i] + bytes([payload[i] ^ 1]) + payload[i + 1:]
    require(os.pwrite(left.fileno(), changed[i:i + 1], offset + i) == 1, "short test write")
    os.fsync(left.fileno())
    require(os.pread(left.fileno(), RECORD, offset) == changed and
            os.pread(right.fileno(), RECORD, offset) == payload,
            "expected exactly one altered copy")
    print("ZFS_SINGLE_COPY_FAULT", offset, RECORD)
    return offset


def verify_repair(status, left, right):
    require(re.search(r"scan:\s+scrub repaired [1-9]\S* in .* with 0 errors", status) and
            "errors: No known data errors" in status, "no completed checksum repair")
    rows = [line.split() for line in status.splitlines()]
    for member, expected in ((left, True), (right, False)):
        counters = [row[1:5] for row in rows if row and row[0] == str(member)]
        require(len(counters) == 1 and len(counters[0]) == 4 and
                counters[0][:3] == ["ONLINE", "0", "0"] and
                counters[0][3].isdigit() and (int(counters[0][3]) > 0) == expected,
                f"unexpected error counters for {member}")


def snapshots(pool, work, manager):
    dataset = pool + "/data"
    original, clone = work / "original", work / "clone"
    command("zfs", "create", "-o", f"mountpoint={original}", dataset)
    source = original / "disk"
    # Use real uncompressed data blocks, too large for an embedded block.
    saved = os.urandom(4 << 20)
    source.write_bytes(saved)
    snap = dataset + "@saved"
    if manager:
        report = manager.manage("snapshot-create", [dataset, "saved"])
        require(not report.get("root_error"), "manager could not verify the root filesystem")
    else:
        command("zfs", "snapshot", snap)
    command("zfs", "clone", "-o", f"mountpoint={clone}", snap, pool + "/copy")
    copy = clone / "disk"
    command("zpool", "sync", pool)
    stats = command("zfs", "list", "-Hp", "-o", "origin,used,referenced", pool + "/copy")
    origin, used, referenced = stats.split("\t")
    require(origin == snap and int(used) < len(saved) <= int(referenced),
            f"expected a space-sharing clone, got {stats}")
    require(copy.read_bytes() == saved, "clone did not start at the snapshot")
    copy.write_bytes(b"private")
    require(source.read_bytes() == saved, "clone changed its origin")
    source.write_bytes(b"changed")
    require(copy.read_bytes() == b"private", "origin changed its clone")
    if manager:
        try:
            manager._plan(manager.status(), "snapshot-destroy", [snap])
        except ValueError as exc:
            require("dependent clone" in str(exc), str(exc))
        else:
            raise RuntimeError("manager allowed removing a clone origin")
        manager.manage("snapshot-rollback", [snap])
        print("ZFS_MANAGER_PASS")
    else:
        command("zfs", "rollback", snap)
    require(source.read_bytes() == saved and copy.read_bytes() == b"private",
            "snapshot rollback lost isolation")
    print(f"ZFS_CLONE_ROLLBACK_PASS source={len(saved)} clone_used={used} "
          f"clone_referenced={referenced}")
    return original


def sparse_disk(pool, directory):
    # FreeBSD truncate -d uses the same SPACECTL_DEALLOC operation as
    # bhyve's file backend. Check file allocation, not physical device TRIM.
    disk = directory / "thin.raw"
    size, offset, length = 32 << 20, 8 << 20, 4 << 20
    before, after = os.urandom(RECORD), os.urandom(RECORD)

    def allocated():
        command("zpool", "sync", pool)
        meta = disk.stat()
        require(meta.st_size == size, "sparse disk changed logical size")
        return meta.st_blocks * 512

    with disk.open("xb") as image:
        image.truncate(size)
        image.seek(offset - RECORD)
        image.write(before)
        image.seek(offset + length)
        image.write(after)
    initial = allocated()
    with disk.open("r+b") as image:
        image.seek(offset)
        image.write(os.urandom(length))
    full = allocated()
    command("truncate", "-d", "-o", str(offset), "-l", str(length), disk)
    trimmed = allocated()
    require(full < size and full - initial >= length and full - trimmed >= length,
            f"unexpected sparse allocation {initial} -> {full} -> {trimmed}")
    with disk.open("rb") as image:
        image.seek(offset - RECORD)
        require(image.read(RECORD) == before and image.read(length) == bytes(length)
                and image.read(RECORD) == after, "unexpected sparse readback")
    print(f"ZFS_SPARSE_RECLAIM_PASS logical={size} initial={initial} written={full} "
          f"trimmed={trimmed} released={full - trimmed}")


@contextmanager
def imported(pool, guid, devices):
    command("zpool", "import", "-d", devices, "-o", "cachefile=none", guid)
    try:
        require(command("zpool", "get", "-Hp", "-o", "value", "guid", pool) == guid,
                "pool identity changed")
        yield
    finally:
        command("zpool", "export", pool)


def identity(name):
    value = command("zfs", "get", "-Hp", "-o", "value", "guid", name)
    require(value.isdecimal() and int(value) > 0, f"missing GUID for {name}")
    return value


def check_copy(dataset, tag, guid, *, restore=False, volume=False):
    require(identity(dataset + tag) == guid, f"wrong snapshot identity for {dataset}{tag}")
    properties = "readonly,volmode" if volume else "readonly,canmount,mounted,mountpoint"
    expected = ["off" if restore else "on"]
    if volume:
        expected += ["none"]
        require(not os.path.lexists("/dev/zvol/" + dataset), f"exposed zvol {dataset}")
    else:
        expected += ["noauto" if restore else "off", "no", "none"]
    values = command("zfs", "list", "-H", "-o", properties, dataset).split("\t")
    require(values == expected, f"unsafe {dataset} properties {values}, expected {expected}")


def volume_node(dataset):
    node = Path("/dev/zvol") / dataset
    for _ in range(100):
        if node.is_char_device() and not node.is_symlink():
            return node
        time.sleep(.05)
    raise RuntimeError(f"missing test zvol {dataset}")


def quota_failure(manager, source, target):
    # Limit only this new, private pool. A failed full receive must not
    # leave a half-created dataset in the way of the next attempt.
    vault = target.split("/")[0]
    command("zfs", "set", "quota=1M", vault)
    try:
        try:
            manager.manage("backup", [source + "@saved", target])
        except ValueError as error:
            message = str(error).lower()
            require("transfer failed" in message and ("space" in message or "quota" in message),
                    f"unexpected quota failure: {error}")
        else:
            raise RuntimeError("backup unexpectedly fit under the test quota")
        require(target not in command("zfs", "list", "-Hr", "-o", "name", vault).splitlines(),
                "partial backup dataset survived the failed receive")
    finally:
        command("zfs", "set", "quota=none", vault)
    print("ZFS_QUOTA_REJECTED")


def interrupted_incremental(source, target, first):
    # The fixture changes just one random record. Drop the end of its
    # stream to exercise a receiver that got past the stream header.
    stream = subprocess.check_output(["zfs", "send", "-c", "-i", source + "@saved",
                                      source + "@later"], timeout=60)
    require(len(stream) > RECORD, "test stream is unexpectedly short")
    result = subprocess.run(["zfs", "receive", "-u", target + "@later"],
                            input=stream[:-512], capture_output=True, timeout=60)
    require(result.returncode != 0 and b"incomplete" in result.stderr.lower(),
            f"expected an incomplete receive: {result.stderr!r}")
    require(command("zfs", "list", "-Hrt", "snapshot", "-o", "name", target) == target + "@saved",
            "interrupted stream changed the backup history")
    check_copy(target, "@saved", first)
    print("ZFS_INTERRUPTED_REJECTED")


def backups(manager, work, pool, guid, vault):
    source, target = pool + "/data", vault + "/backup"
    disk, image = pool + "/volume", vault + "/image"
    with imported(pool, guid, work / "members"):
        original = work / "original" / "disk"
        saved = original.read_bytes()
        first = identity(source + "@saved")
        quota_failure(manager, source, target)
        full = manager.manage("backup", [source + "@saved", target])
        require(full["message"].startswith("Full backup"), full["message"])
        check_copy(target, "@saved", first)
        initial = identity(target)
        # Retrying must leave the original dataset and snapshot intact.
        duplicate = manager.manage("backup", [source + "@saved", target])
        require(duplicate["message"].startswith("Already backed up"), duplicate["message"])
        require(identity(target) == initial, "retry replaced the backup dataset")
        check_copy(target, "@saved", first)
        changed = os.urandom(RECORD)
        with original.open("r+b") as file:
            file.write(changed)
        manager.manage("snapshot-create", [source, "later"])
        latest = identity(source + "@later")
        require(latest != first, "expected a second generation")
        interrupted_incremental(source, target, first)
        # A renamed source snapshot remains a valid base. Rely on
        # identity instead of transferring a second copy of @saved.
        command("zfs", "rename", source + "@saved", source + "@renamed")
        repeated = manager.manage("backup", [source + "@renamed", target])
        require(repeated["message"].startswith("Already backed up") and
                target + "@saved" in repeated["message"], "missed renamed backup")
        incremental = manager.manage("backup", [source + "@later", target])
        require(incremental["message"].startswith("Incremental backup"), incremental["message"])
        require(identity(target) == initial, "incremental replaced the backup dataset")
        check_copy(target, "@saved", first)
        check_copy(target, "@later", latest)
        print("ZFS_BACKUP_PASS full=1 duplicate=1 renamed=1 incremental=1")

        # Only open a character device for the new private test volume.
        command("zfs", "create", "-V", "4M", "-b", "16K", "-o", "volmode=dev", disk)
        block = os.urandom(RECORD)
        with volume_node(disk).open("r+b", buffering=0) as file:
            require(os.pwrite(file.fileno(), block, RECORD) == RECORD, "short zvol write")
        manager.manage("snapshot-create", [disk, "saved"])
        volume_guid = identity(disk + "@saved")
        manager.manage("backup", [disk + "@saved", image])
        check_copy(image, "@saved", volume_guid, volume=True)

    # Recovery must be independent of the original pool. Explicitly mount
    # only the restored filesystems and leave the backups inaccessible.
    require(pool not in command("zpool", "list", "-H", "-o", "name").splitlines(),
            "source pool still imported")
    recovered = work / "recovered"
    for tag, expected, snap in (("@saved", saved, first),
                                ("@later", changed + saved[RECORD:], latest)):
        restored = vault + "/recovered_" + tag[1:]
        manager.manage("restore", [target + tag, restored])
        check_copy(restored, tag, snap, restore=True)
        command("zfs", "set", "mountpoint=" + str(recovered), restored)
        command("zfs", "mount", restored)
        try:
            require((recovered / "disk").read_bytes() == expected, f"bad {tag} restore")
        finally:
            command("zfs", "unmount", restored)
        check_copy(target, tag, snap)
    print("ZFS_RESTORE_PASS source_exported=1 generations=2")
    restored = vault + "/recovered_volume"
    manager.manage("restore", [image + "@saved", restored])
    check_copy(restored, "@saved", volume_guid, restore=True, volume=True)
    command("zfs", "set", "volmode=dev", restored)
    with volume_node(restored).open("rb", buffering=0) as file:
        require(os.pread(file.fileno(), RECORD, RECORD) == block, "bad zvol restore")
    check_copy(image, "@saved", volume_guid, volume=True)
    print("ZFS_VOLUME_RESTORE_PASS source_exported=1 bytes=" + str(RECORD))


def check_locked(dataset):
    props = "encryption,encryptionroot,keyformat,keystatus,mounted"
    values = command("zfs", "list", "-H", "-o", props, dataset).split("\t")
    require(values == ["aes-256-gcm", dataset, "raw", "unavailable", "no"],
            f"expected locked encryption root {dataset}, got {values}")


def encrypted_backups(manager, work, pool, guid, vault):
    source, target = pool + "/encrypted", vault + "/encrypted"
    restored = vault + "/recovered_encrypted"
    original, recovered = work / "encrypted", work / "unlocked"
    expected = os.urandom(RECORD)
    # Keep the random key exclusively in private guest tmpfs and outside
    # both pools. Only its file URI is passed to the ZFS command line.
    with tempfile.NamedTemporaryFile(dir=work / "members") as key:
        key.write(os.urandom(32))
        key.flush()
        location = Path(key.name).as_uri()
        with imported(pool, guid, work / "members"):
            command("zfs", "create", "-o", "encryption=aes-256-gcm", "-o", "keyformat=raw",
                    "-o", "keylocation=" + location, "-o", f"mountpoint={original}", source)
            try:
                (original / "disk").write_bytes(expected)
                manager.manage("snapshot-create", [source, "saved"])
                (original / "change").write_bytes(expected[::-1])
                manager.manage("snapshot-create", [source, "later"])
            finally:
                command("zfs", "unmount", source)
                command("zfs", "unload-key", source)
            for tag in ("@saved", "@later"):
                snap = identity(source + tag)
                check_locked(source)
                manager.manage("backup", [source + tag, target])
                check_locked(source)
                check_locked(target)
                check_copy(target, tag, snap)
            print("ZFS_RAW_BACKUP_PASS full=1 incremental=1 source_locked=1")

        require(pool not in command("zpool", "list", "-H", "-o", "name").splitlines(),
                "encrypted source pool still imported")
        manager.manage("restore", [target + "@later", restored])
        check_copy(restored, "@later", snap, restore=True)
        check_locked(target)
        check_locked(restored)
        command("zfs", "load-key", "-L", location, restored)
        try:
            command("zfs", "set", "mountpoint=" + str(recovered), restored)
            command("zfs", "mount", restored)
            try:
                check_locked(target)
                require((recovered / "disk").read_bytes() == expected and
                        (recovered / "change").read_bytes() == expected[::-1],
                        "encrypted restore data mismatch")
            finally:
                command("zfs", "unmount", restored)
        finally:
            command("zfs", "unload-key", restored)
        check_locked(restored)
        check_locked(target)
    print("ZFS_RAW_RESTORE_PASS source_exported=1 backup_locked=1 bytes=" + str(2 * RECORD))


def guest(work):
    verify_workdir(work)
    manager = None
    if Path("/mnt/zfsmgr.py").is_file():
        sys.path.insert(0, "/mnt")
        import zfsmgr as manager
    pool = "adamtest_" + work.name.split(".")[1]
    devices = work / "members"
    with (devices / "left").open("xb+") as left, (devices / "right").open("xb+") as right:
        for file in (left, right):
            file.truncate(VDEV_SIZE)
        # No force, no pool discovery outside this directory and no cleanup
        # by name unless our own create or GUID-specific import succeeded.
        command("zpool", "create", "-o", "cachefile=none", "-o", "ashift=12",
                "-O", "compression=off", "-O", "atime=off", "-O", "recordsize=128k",
                "-O", "checksum=sha256", "-m", "none", pool, "mirror", left.name, right.name)
        try:
            guid = command("zpool", "get", "-Hp", "-o", "value", "guid", pool)
            require(guid.isdecimal() and int(guid) > 0, "invalid test pool GUID")
            original = snapshots(pool, work, manager)
            sparse_disk(pool, original)
            path = original / "payload"
            payload = os.urandom(RECORD)
            path.write_bytes(payload)
            command("zpool", "sync", pool)
        finally:
            command("zpool", "export", pool)
        offset = damage_copy(left, right, payload)
        with imported(pool, guid, devices):
            command("zpool", "scrub", "-w", pool)
            status = command("zpool", "status", "-pP", pool)
            print(status)
            verify_repair(status, left.name, right.name)
            require(path.read_bytes() == payload, "logical readback failed")
        # A successful read alone could have come exclusively from the good
        # replica. Inspect the very same record on both exported members.
        for file in (left, right):
            require(os.pread(file.fileno(), RECORD, offset) == payload, "unrepaired mirror member")
        print("ZFS_MIRROR_REPAIR_PASS")
    if manager:
        vault = pool + "_vault"
        with (devices / "backup").open("xb+") as file:
            file.truncate(VDEV_SIZE)
            command("zpool", "create", "-o", "cachefile=none", "-m", "none", vault, file.name)
            try:
                backups(manager, work, pool, guid, vault)
                if Path("/mnt/check-encryption").is_file():
                    encrypted_backups(manager, work, pool, guid, vault)
            finally:
                command("zpool", "export", vault)


def main():
    import nested_guest

    parser = nested_guest.options(__doc__, linux=False)
    parser.add_argument("--check-manager", action="store_true",
                        help="also exercise zfsmgr.py backups and restore with the source offline")
    parser.add_argument("--check-encryption", action="store_true",
                        help="include --check-manager and test raw backup with keys unloaded")
    args = parser.parse_args()
    _, payload = nested_guest.prepare(parser, args, HOST)
    shutil.copyfile(__file__, payload / "zfs_recovery.py")
    markers = ["ZFS_CLONE_ROLLBACK_PASS", "ZFS_SPARSE_RECLAIM_PASS", "ZFS_SINGLE_COPY_FAULT",
               "ZFS_MIRROR_REPAIR_PASS", "ZFS_RECOVERY_CLEANUP_PASS"]
    if args.check_manager or args.check_encryption:
        source = Path(__file__).resolve().parents[3] / "usr.sbin/bsdinstall/desktop"
        shutil.copyfile(source / "zfsmgr.py", payload / "zfsmgr.py")
        markers.insert(0, "ZFS_MANAGER_PASS")
        markers[-1:-1] = ["ZFS_QUOTA_REJECTED", "ZFS_INTERRUPTED_REJECTED",
                          "ZFS_BACKUP_PASS", "ZFS_RESTORE_PASS", "ZFS_VOLUME_RESTORE_PASS"]
    if args.check_encryption:
        (payload / "check-encryption").touch()
        markers[-1:-1] = ["ZFS_RAW_BACKUP_PASS", "ZFS_RAW_RESTORE_PASS"]
    nested_guest.run(args)
    log = args.output / "serial.log"
    words = (line.split() for line in log.read_text(errors="replace").splitlines())
    events = [row[0] for row in words if row and row[0] in markers]
    require(events == markers, f"missing or out-of-order ZFS results in {log}")
    print("ZFS snapshot, clone, rollback, sparse reclaim and mirror repair verified")
    if args.check_manager or args.check_encryption:
        print("Full and incremental backup and offline-source filesystem and zvol restore verified")
    if args.check_encryption:
        print("Locked raw backups and offline restore with the original key verified")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--in-guest":
        guest(Path(sys.argv[2]))
    else:
        main()
