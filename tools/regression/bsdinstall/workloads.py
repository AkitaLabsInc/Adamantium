#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Check the two workload launch paths on a two-domain FreeBSD installation."""

from pathlib import Path
import shutil

import nested_guest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def main():
    parser = nested_guest.options(__doc__, linux=False)
    parser.add_argument("--vm-bhyve", type=Path, required=True, help="trusted companion source tree")
    parser.add_argument("--python-pkg", type=Path, action="append", default=[])
    args = parser.parse_args()
    args.workload_numa = True
    _, payload = nested_guest.prepare(parser, args, (HERE / "workloads.sh").read_text())
    for index, src in enumerate(args.python_pkg):
        shutil.copyfile(src, payload / f"pkg{index:03}.pkg")
    for tool in ("vmpressure.py", "hostbroker.py", "desktopctl.sh"):
        shutil.copyfile(ROOT / "usr.sbin/bsdinstall/desktop" / tool, payload / tool)
    for tool in ("vm-native", "vm-device", "vm-util"):
        shutil.copyfile(args.vm_bhyve / "lib" / tool, payload / tool)
    shutil.copyfile(ROOT / "share/examples/bhyve/vmprofile.sh", payload / "vmprofile.sh")
    nested_guest.run(args)


if __name__ == "__main__":
    main()
