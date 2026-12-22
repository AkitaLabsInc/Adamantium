#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the installed RFB and QGA clients through two Linux boots."""

from pathlib import Path
import shutil

import nested_guest


GUEST = r"""#!/bin/bash
trap '' HUP
systemctl mask --runtime --now serial-getty@ttyS0.service || true
exec >/dev/ttyS0 2>&1
set -eu
trap 'echo "AGENT_FAILURE line=$LINENO"' ERR
test "$(systemd-detect-virt)" = bhyve
grep ^PRETTY_NAME /etc/os-release
mkdir -p /mnt/seed
mount -o ro /dev/sr0 /mnt/seed
if command -v qemu-ga >/dev/null && systemctl cat qemu-guest-agent.service >/dev/null; then
    systemctl start qemu-guest-agent.service
    unit=qemu-guest-agent
elif test -d /mnt/seed/agent; then
    systemctl stop qemu-guest-agent.service || :
    agent=$(mktemp -d /opt/desktop-probe.XXXXXX)
    cp -a /mnt/seed/agent/. "$agent/"
    chmod u+x "$agent/qemu-ga"
    mkdir -p /var/run/qemu-ga /var/lib/qemu
    systemd-run --unit=desktop-probe-agent "$agent/qemu-ga"
    unit=desktop-probe-agent
else
    echo AGENT_FAILURE no qemu-ga installed or supplied
    exit 1
fi
udevadm settle
test -c /dev/virtio-ports/org.qemu.guest_agent.0
sleep 1
if ! systemctl is-active --quiet "$unit"; then
    journalctl --no-pager -u "$unit" -n 12
    echo AGENT_FAILURE service failed
    exit 1
fi
echo AGENT_READY "$unit"
"""


HOST = r"""#!/bin/sh
set -eu
test -f /root/workstation-iso-test
kldload -n vmm
if [ -f /mnt/pkg000.pkg ]; then pkg add -q /mnt/pkg*.pkg; fi
ifconfig lo0 inet 127.0.0.1 up
ifconfig tap0 create
if [ -f /mnt/display_probe.py ]; then
    marker=CACHY
    set -- -m 2048M -s 3,virtio-gpu,size=32M,width=1280,height=720,resource_memory=64M,viewer=true \
        -s 4,xhci,tablet
else
    marker=AGENT
    ifconfig tap0 up
    set -- -m 1536M -s 7,ahci-cd,/tmp/seed.iso
fi
sysctl net.link.tap.up_on_open=1
name=desktop-probe
dir=/var/run/bhyve-view/$name
mkdir -p /var/run/bhyve-view
mkdir -m 0750 "$dir"
cd "$dir"
printf 'vm=%s\nphase=running\nagent=managed\n' "$name" >state
for mode in reboot shutdown; do
    if [ "$marker" = CACHY ]; then
        # On last close, an ordinary TAP loses its IP addresses and routes.
        ifconfig tap0 inet 192.0.2.1/24 up
        ifconfig tap0 inet | grep -F 'inet 192.0.2.1 '
    else
        cp /mnt/$mode.iso /tmp/seed.iso
    fi
    (
        rc=0
        bhyve -c 2 -AHP -s 0,hostbridge -s 1,lpc "$@" \
            -s 2,virtio-blk,/dev/vtbd1,modern=true,num_queues=2 \
            -s 5,virtio-net,tap0,modern=true,mac=02:00:00:00:02:02 \
            -o pci.0.6.0.device=virtio-console -o pci.0.6.0.modern=true \
            -o pci.0.6.0.port.1.name=org.qemu.guest_agent.0 \
            -o pci.0.6.0.port.1.path=$dir/agent.sock -o pci.0.6.0.port.1.mode=0600 \
            -s 8,fbuf,rfb=unix:$dir/console.sock,rfb_mode=0660,w=1024,h=768,wait \
            -l com1,tcp=127.0.0.1:3031 -l bootrom,/mnt/BHYVE_UEFI.fd \
            "$name" >$mode.bhyve 2>&1 || rc=$?
        echo "$rc" >$mode.exit
    ) &
    (for n in $(jot 100); do
        nc -d 127.0.0.1 3031 >$mode.log && exit 0
        sleep 0.2
    done) &
    trap 'tail -c 620 "$mode.bhyve"; tail -c 3500 "$mode.log"' EXIT
    /usr/local/bin/python3 -IB /mnt/console_probe.py console
    for tick in $(jot 240); do
        if [ -s "$mode.exit" ] || grep -aq "^${marker}_FAILURE" "$mode.log"; then exit 1; fi
        if grep -aq "^${marker}_READY" "$mode.log"; then break; fi
        sleep 1
    done
    grep -a "^${marker}_READY" "$mode.log"
    if [ "$marker" = CACHY ]; then
        /usr/local/bin/python3 -IB /mnt/display_probe.py "$mode"
        for tick in $(jot 30); do
            if grep -aq '^CACHY_COMPLETE' "$mode.log"; then break; fi
            sleep 1
        done
        grep -aE '^(CACHY_|linux-cachyos|cachyos-settings|weston |qemu-guest-agent |.*deviceName|.*apiVersion|.*packets transmitted)' "$mode.log"
        grep -aq '^CACHY_COMPLETE' "$mode.log"
        case "$mode" in
            reboot) grep -aq '^CACHY_STORAGE_FIRST' "$mode.log" ;;
            shutdown) grep -aq '^CACHY_STORAGE_REBOOT' "$mode.log" ;;
        esac
        /usr/local/bin/python3 -IB /mnt/console_probe.py "$mode" cachyos
    else
        /usr/local/bin/python3 -IB /mnt/console_probe.py "$mode"
    fi
    for tick in $(jot 90); do
        if [ -s "$mode.exit" ]; then break; fi
        sleep 1
    done
    case "$mode" in reboot) rc=0 ;; shutdown) rc=1 ;; esac
    test "$(cat "$mode.exit")" = "$rc"
    bhyvectl --vm="$name" --destroy
    rm -f agent.sock console.sock
    echo "Guest $mode verified"
    trap - EXIT
done
ifconfig tap0 destroy
"""


def main():
    parser = nested_guest.options(__doc__)
    guest = parser.add_mutually_exclusive_group()
    guest.add_argument("--agent-dir", type=Path, help="optional self-contained qemu-ga directory")
    guest.add_argument("--cachyos-desktop", action="store_true",
                       help="test the installed system from cachyos/make-image.sh instead of cloud-init")
    parser.add_argument("--python-pkg", type=Path, action="append", default=[],
                        help="offline FreeBSD Python package in dependency order")
    args = parser.parse_args()
    seed, payload = nested_guest.prepare(parser, args, HOST)
    shutil.copyfile(Path(__file__).with_name("console_probe.py"), payload / "console_probe.py")
    for i, package in enumerate(args.python_pkg):
        shutil.copyfile(package, payload / f"pkg{i:03}.pkg")
    if args.cachyos_desktop:
        shutil.copyfile(Path(__file__).with_name("cachyos") / "display_probe.py", payload / "display_probe.py")
    else:
        if args.agent_dir:
            shutil.copytree(args.agent_dir, seed / "agent")
        for mode in ("reboot", "shutdown"):
            (seed / "meta-data").write_text(f"instance-id: console-{mode}\nlocal-hostname: console\n")
            (seed / "user-data").write_text(GUEST)
            nested_guest.make_iso(seed, payload / (mode + ".iso"), "cidata")
    nested_guest.run(args)
    print("Console frames, reconnection, socket permissions and agent lifecycle passed")


if __name__ == "__main__":
    main()
