#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Check a trusted short-lived Type 2 AppImage in a disposable Workstation VM."""

from pathlib import Path
import shutil

import nested_guest


SETUP = r"""#!/bin/sh
set -eu
test -f /root/workstation-iso-test
test "$(sysctl -n kern.vm_guest)" = kvm
test "$(id -u desktoptest)" -gt 0
export PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
if [ "$(df -T / | awk 'NR == 2 {print $2}')" = zfs ]; then zfs mount -a; fi
/etc/rc.d/ldconfig start
service linux onestart
test "$(sysctl -n kern.features.linux64)" = 1
dir=$(mktemp -d /tmp/appimage.XXXXXXXX)
if [ -f /mnt/linuxbox.py ]; then
    touch "$dir/candidate"
    install -m 0555 /mnt/linuxbox.py /usr/local/bin/linuxbox
    install -m 0444 /mnt/linuxbox_apps.py /mnt/vmworkspace.py /usr/local/libexec/freebsd-desktop/
    install -m 0555 /mnt/vmagent.py /usr/local/libexec/freebsd-desktop/vmagent.py
fi
install -m 0444 /mnt/Probe.AppImage /mnt/appimage_latency.py /mnt/probe.sh "$dir/"
chmod 0711 "$dir"
su - desktoptest -c "sh $dir/probe.sh $dir"
"""


PROBE = r"""#!/bin/sh
set -eu
test "$(id -u)" -gt 0
export PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
work=$(mktemp -d "$HOME/appimage-test.XXXXXXXX")
cd "$work"
export XDG_DATA_HOME="$work/data" XDG_CACHE_HOME="$work/cache"
export XDG_CONFIG_HOME="$work/config" XDG_STATE_HOME="$work/state"
test "$(linuxbox run native uname -s)" = Linux
echo LINUX_ABI_PASS
digest=$(sha256 -q "$1/Probe.AppImage")
image="$work/data/linuxbox/images/$digest.AppImage"
entry="$work/cache/linuxbox/appimages/$digest/AppRun"
linuxbox appimage "$1/Probe.AppImage" --launcher primary
test ! -e "$entry"
inode=$(stat -f %i "$image")
linuxbox appimage "$1/Probe.AppImage" --launcher secondary
test "$(stat -f %i "$image")" = "$inode"
linuxbox launch primary
extracted=$(stat -f %i "$entry")
linuxbox launch secondary
test "$(stat -f %i "$entry")" = "$extracted"
test "$(sha256 -q "$image")" = "$digest"
echo APPIMAGE_SHARED_PASS
if [ -f "$1/candidate" ]; then
    # This is a private, newly populated test library in a QEMU snapshot.
    mv "$work/cache" "$work/previous"
    chmod 0700 "$image"
    printf x >>"$image"
    if linuxbox launch primary >rejected 2>&1; then exit 1; fi
    grep -q 'Damaged AppImage' rejected
    test ! -e "$entry"
    echo APPIMAGE_DAMAGED_REJECTED
fi
python3 -B "$1/appimage_latency.py" "$1/Probe.AppImage" --samples 16
echo APPIMAGE_GUEST_PASS
"""


def main():
    parser = nested_guest.options(__doc__, linux=False)
    parser.add_argument("--image", type=Path, required=True,
                        help="trusted x86-64 CLI AppImage that exits successfully without arguments")
    parser.add_argument("--installed", action="store_true", help="use the installed launcher instead")
    args = parser.parse_args()
    _, payload = nested_guest.prepare(parser, args, SETUP)
    shutil.copyfile(args.image, payload / "Probe.AppImage")
    shutil.copyfile(Path(__file__).with_name("appimage_latency.py"), payload / "appimage_latency.py")
    (payload / "probe.sh").write_text(PROBE)
    if not args.installed:
        desktop = Path(__file__).resolve().parents[3] / "usr.sbin/bsdinstall/desktop"
        for module in ("linuxbox.py", "linuxbox_apps.py", "vmworkspace.py", "vmagent.py"):
            shutil.copyfile(desktop / module, payload / module)
    # The shell keeps the CD's test.sh open until it returns.
    args.after_setup = lambda console: console.command("umount /mnt")
    nested_guest.run(args)
    log = (args.output / "serial.log").read_text(errors="replace").splitlines()
    markers = ["LINUX_ABI_PASS", "APPIMAGE_SHARED_PASS"]
    if not args.installed:
        markers.append("APPIMAGE_DAMAGED_REJECTED")
    markers.append("APPIMAGE_GUEST_PASS")
    if [row for row in log if row in markers] != markers:
        raise RuntimeError("Missing or out-of-order Linux ABI and AppImage results")
    print("Linux ABI, shared image, extraction and launch checks passed")


if __name__ == "__main__":
    main()
