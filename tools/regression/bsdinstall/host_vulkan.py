#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Run a native FreeBSD Vulkan readback workload in an installed disk snapshot."""

from pathlib import Path
import shutil

import nested_guest


HOST = r"""#!/bin/sh
set -eu
test -f /root/workstation-iso-test
export PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
if [ ! -x /libexec/ld-elf32.so.1 ] || [ ! -s /usr/lib32/libc++.so.1 ]; then
    echo "Install the matching amd64 lib32 distribution for the Mesa dependency set" >&2
    exit 1
fi
pkg add -q /mnt/pkg*.pkg
pkg info -x 'vulkan-(loader|tools)|mesa-dri'
export XDG_RUNTIME_DIR=/tmp/graphics
export XDG_CACHE_HOME="$XDG_RUNTIME_DIR/cache"
install -d -m 0700 -o nobody "$XDG_RUNTIME_DIR"
install -m 0555 /mnt/vulkan_frames /tmp/vulkan_frames
# Use the packaged CPU ICD explicitly. A hardware test must select a
# separate render device and cannot be certified by this snapshot.
export VK_DRIVER_FILES=/usr/local/share/vulkan/icd.d/lvp_icd.x86_64.json
test -r "$VK_DRIVER_FILES"
su -m nobody -c 'vulkaninfo --summary' >/tmp/info
grep -E 'driver(Name|Info)|deviceName|deviceType|apiVersion' /tmp/info
su -m nobody -c '/tmp/vulkan_frames'
if su -m nobody -c '/tmp/vulkan_frames llvmpipe'; then exit 1; fi
echo 'FreeBSD Vulkan readback passed and hardware gate rejected software'
"""


def main():
    parser = nested_guest.options(__doc__, linux=False)
    parser.add_argument("--probe", type=Path, required=True, help="FreeBSD vulkan_frames executable")
    parser.add_argument("--pkg", type=Path, action="append", required=True,
                        help="FreeBSD Mesa and Vulkan packages in dependency order")
    args = parser.parse_args()
    _, payload = nested_guest.prepare(parser, args, HOST)
    for index, src in enumerate(args.pkg):
        shutil.copyfile(src, payload / f"pkg{index:03}.pkg")
    shutil.copyfile(args.probe, payload / "vulkan_frames")
    nested_guest.run(args)


if __name__ == "__main__":
    main()
