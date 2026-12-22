#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise desktop-disks on a new, disposable FreeBSD GEOM memory disk."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
from unittest.mock import patch

if len(Path(__file__).resolve().parents) > 3:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "usr.sbin/bsdinstall/desktop"))
import disks


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def main():
    if os.uname().sysname != "FreeBSD" or os.geteuid() != 0:
        raise SystemExit("Requires a disposable FreeBSD system and root")
    name = run("/sbin/mdconfig", "-a", "-t", "swap", "-s", "192m")
    if not re.fullmatch(r"md[0-9]+", name):
        raise RuntimeError("Unexpected memory disk name")

    def apply(op, **params):
        disk = disks.current(name)
        if disk.size != 192 * disks.MIB:
            raise RuntimeError("Memory disk changed")
        disks.apply_operation(json.dumps({"disk": name, "signature": disk.signature(),
                                          "operation": dict(op=op, **params)}))

    try:
        apply("init")
        sectors = disks.MIB // disks.current(name).sector
        apply("add", start=sectors, size=64 * sectors, type="linux-data", label="linuxbox")
        path = "/dev/" + name + "p1"
        for filesystem in ("ext2", "ext3", "ext4"):
            apply("format", index=1, filesystem=filesystem)
            assert disks.ext_size(path) == 64 * disks.MIB
            print(filesystem, "creation passed", flush=True)
        # Keep a file across the filesystem and GPT size changes.
        debugfs = disks.E2DIR + "debugfs"
        run(debugfs, "-w", "-R", "write /etc/hosts /original", path)
        apply("shrink", index=1, size=48 * sectors)
        assert disks.ext_size(path) == 48 * disks.MIB
        assert disks.current(name).parts[0].end == 49 * sectors - 1
        print("Offline ext4 shrink and partition resize passed", flush=True)
        old = disks.current(name)
        destination = disks.move_targets(old, old.parts[0])[0]
        with patch.object(disks, "copy_providers", side_effect=OSError("test failure")):
            try:
                apply("move", index=1, start=destination)
            except OSError as error:
                assert str(error) == "test failure"
            else:
                raise AssertionError("Failed copy accepted")
        assert disks.current(name) == old
        print("GPT rollback after interrupted copy passed", flush=True)
        apply("move", index=1, start=destination)
        moved = disks.current(name)
        assert moved.editable and len(moved.parts) == 1
        assert moved.parts[0].start == destination and moved.parts[0].label == "linuxbox"
        assert run(debugfs, "-R", "cat /original", path) == Path("/etc/hosts").read_text().strip()
        run(disks.E2DIR + "e2fsck", "-fn", path)
        print("Moved partition data verified", flush=True)
        apply("delete", index=1)
        for filesystem, size in (("FAT12", 2), ("FAT16", 32)):
            apply("add", start=sectors, size=size * sectors, type="ms-basic-data")
            apply("format", index=1, filesystem=filesystem)
            assert run("/usr/sbin/fstyp", path) == "msdosfs"
            run("/sbin/fsck_msdosfs", "-n", path)
            apply("delete", index=1)
            print(filesystem, "creation and consistency check passed", flush=True)
    finally:
        run("/sbin/mdconfig", "-d", "-u", name[2:])


if __name__ == "__main__":
    main()
