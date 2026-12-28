#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Verify ZFS snapshots, clone isolation, space reclamation and mirror repair in a VM."""

import mmap
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys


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
    for dir in original clone; do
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


def snapshots(pool, work):
    dataset = pool + "/data"
    original, clone = work / "original", work / "clone"
    command("zfs", "create", "-o", f"mountpoint={original}", dataset)
    source = original / "disk"
    # Use real uncompressed data blocks, too large for an embedded block.
    saved = os.urandom(4 << 20)
    source.write_bytes(saved)
    snap = dataset + "@saved"
    manager = None
    if Path("/mnt/zfsmgr.py").is_file():
        sys.path.insert(0, "/mnt")
        import zfsmgr as manager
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


def guest(work):
    verify_workdir(work)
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
            original = snapshots(pool, work)
            sparse_disk(pool, original)
            path = original / "payload"
            payload = os.urandom(RECORD)
            path.write_bytes(payload)
            command("zpool", "sync", pool)
        finally:
            command("zpool", "export", pool)
        offset = damage_copy(left, right, payload)
        command("zpool", "import", "-d", devices, "-o", "cachefile=none", guid)
        try:
            require(command("zpool", "get", "-Hp", "-o", "value", "guid", pool) == guid,
                    "pool identity changed")
            command("zpool", "scrub", "-w", pool)
            status = command("zpool", "status", "-pP", pool)
            print(status)
            verify_repair(status, left.name, right.name)
            require(path.read_bytes() == payload, "logical readback failed")
        finally:
            command("zpool", "export", pool)
        # A successful read alone could have come exclusively from the good
        # replica. Inspect the very same record on both exported members.
        for file in (left, right):
            require(os.pread(file.fileno(), RECORD, offset) == payload, "unrepaired mirror member")
        print("ZFS_MIRROR_REPAIR_PASS")


def main():
    import nested_guest

    parser = nested_guest.options(__doc__, linux=False)
    parser.add_argument("--check-manager", action="store_true",
                        help="also exercise this checkout's zfsmgr.py from the read-only CD")
    args = parser.parse_args()
    _, payload = nested_guest.prepare(parser, args, HOST)
    shutil.copyfile(__file__, payload / "zfs_recovery.py")
    markers = ["ZFS_CLONE_ROLLBACK_PASS", "ZFS_SPARSE_RECLAIM_PASS", "ZFS_SINGLE_COPY_FAULT",
               "ZFS_MIRROR_REPAIR_PASS", "ZFS_RECOVERY_CLEANUP_PASS"]
    if args.check_manager:
        source = Path(__file__).resolve().parents[3] / "usr.sbin/bsdinstall/desktop"
        shutil.copyfile(source / "zfsmgr.py", payload / "zfsmgr.py")
        markers.insert(0, "ZFS_MANAGER_PASS")
    nested_guest.run(args)
    log = args.output / "serial.log"
    words = (line.split() for line in log.read_text(errors="replace").splitlines())
    events = [row[0] for row in words if row and row[0] in markers]
    require(events == markers, f"missing or out-of-order ZFS results in {log}")
    print("ZFS snapshot, clone, rollback, sparse reclaim and mirror repair verified")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--in-guest":
        guest(Path(sys.argv[2]))
    else:
        main()
