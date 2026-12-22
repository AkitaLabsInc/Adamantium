#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the installed RFB and QGA clients through repeated Linux boot pairs."""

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
if test -f /mnt/seed/dual-xhci; then
    driver=/sys/bus/pci/drivers/xhci_hcd
    primary=0000:00:04.0
    spare=0000:00:09.0
    test -L "$driver/$primary"
    test -L "$driver/$spare"
    events() {
        find "$(readlink -f "$driver/$1")" -name 'event[0-9]*' -type d | sort
    }
    check_tablets() {
        if test -f /mnt/seed/tablet-serials; then
            test "$(cat "$driver/$primary"/usb*/[0-9]*-*/serial)" = desktop-primary
            test "$(cat "$driver/$spare"/usb*/[0-9]*-*/serial)" = desktop-spare
            echo XHCI_SERIAL_PASS
        fi
    }
    check_tablets
    baseline=$(events "$primary")
    test -n "$baseline"
    for pass in 1 2 3; do
        test -n "$(events "$spare")"
        echo "$spare" >"$driver/unbind"
        test ! -e "$driver/$spare"
        test "$(events "$primary")" = "$baseline"
        echo "$spare" >"$driver/bind"
        udevadm settle
        for tick in {1..40}; do
            if test -n "$(events "$spare")"; then break; fi
            sleep 0.25
        done
        test -n "$(events "$spare")"
        test "$(events "$primary")" = "$baseline"
        check_tablets
    done
    echo XHCI_REBIND_PASS
fi
sleep 1
if ! systemctl is-active --quiet "$unit"; then
    journalctl --no-pager -u "$unit" -n 12
    echo AGENT_FAILURE service failed
    exit 1
fi
if test -f /mnt/seed/linuxbox_probe.py; then
    python3 -IB /mnt/seed/linuxbox_probe.py "$(cat /mnt/seed/phase)"
fi
if test -f /mnt/seed/tap_latency.py; then
    python3 -IB /mnt/seed/tap_latency.py client
fi
echo AGENT_READY "$unit"
"""


HOST = r"""#!/bin/sh
set -eu
test -f /root/workstation-iso-test
kldload -n vmm
if [ ! -c /dev/vmmctl ]; then
    echo 'FreeBSD did not initialize vmm. Check the CPU and EPT/NPT messages above.' >&2
    exit 1
fi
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
    if [ -f /mnt/tablet-serials ]; then
        set -- "$@" -s 4,xhci,tablet=serial=desktop-primary -s 9,xhci,tablet=serial=desktop-spare
    elif [ -f /mnt/dual-xhci ]; then
        set -- "$@" -s 4,xhci,tablet -s 9,xhci,tablet
    fi
fi
if [ -f /mnt/pin-vcpus ]; then
    set -- "$@" -p 0:2 -p 1:3
    echo 'Pinning bhyve vCPUs 0 and 1 to FreeBSD CPUs 2 and 3'
fi
base_net=tap0,modern=true,mac=02:00:00:00:02:02
sysctl net.link.tap.up_on_open=1
name=desktop-probe
dir=/var/run/bhyve-view/$name
mkdir -p /var/run/bhyve-view
mkdir -m 0750 "$dir"
cd "$dir"
printf 'vm=%s\nphase=running\nagent=managed\n' "$name" >state
# Retain the first fault before a long trace or subsequent timeout pushes
# the useful diagnostic out of the serial tail. Check through shutdown too.
fault='Kernel panic - not syncing|Oops:|general protection fault|kernel BUG at |invalid opcode:|^\(initramfs\)'
fault="$fault|BUG: (kernel|unable to handle|Bad page|KASAN)|Out of memory: Killed process|oom-kill:|invoked oom-killer:"
guest_fault()
{
    grep -aEq "$fault" "$mode.log"
}
diagnose()
{
    tail -c 620 "$mode.bhyve"
    if guest_fault; then
        echo "First guest fault during $mode"
        grep -aE -m 1 -B 12 -A 60 "$fault" "$mode.log" | head -c 12000
    fi
    tail -c 10000 "$mode.log"
}
for mode in reboot shutdown; do
    net=$base_net
    if [ -f /mnt/performance ]; then
        net=$net,queues=2,rx_direct=true,adaptive_batch=true
    fi
    if [ "$marker" = CACHY ] || [ -f /mnt/tap_latency.py ]; then
        # On last close, an ordinary TAP loses its IP addresses and routes.
        ifconfig tap0 inet 192.0.2.1/24 up
        ifconfig tap0 inet | grep -F 'inet 192.0.2.1 '
    fi
    if [ "$marker" = AGENT ]; then cp /mnt/$mode.iso /tmp/seed.iso; fi
    if [ -f /mnt/tap_latency.py ]; then
        if [ "$mode" = reboot ]; then
            net=$base_net,rx_direct=true
            if [ -f /mnt/fixed-two ]; then net=$net,queues=2; fi
        fi
        echo "TAP timing $net"
        /usr/local/bin/python3 -IB /mnt/tap_latency.py server &
        echo_pid=$!
    fi
    (
        rc=0
        bhyve -c 2 -AHP -s 0,hostbridge -s 1,lpc "$@" \
            -s 2,virtio-blk,/dev/vtbd1,modern=true,num_queues=2 \
            -s 5,virtio-net,"$net" \
            -o pci.0.6.0.device=virtio-console -o pci.0.6.0.modern=true \
            -o pci.0.6.0.port.1.name=org.qemu.guest_agent.0 \
            -o pci.0.6.0.port.1.path=$dir/agent.sock -o pci.0.6.0.port.1.mode=0600 \
            -s 8,fbuf,rfb=unix:$dir/console.sock,rfb_mode=0660,w=1024,h=768,wait \
            -l com1,tcp=127.0.0.1:3031 -l bootrom,/mnt/BHYVE_UEFI.fd \
            "$name" >$mode.bhyve 2>&1 || rc=$?
        echo "$rc" >$mode.exit
    ) &
    : >"$mode.log"
    (for n in $(jot 100); do
        nc -d 127.0.0.1 3031 >$mode.log && exit 0
        sleep 0.2
    done) &
    serial_pid=$!
    trap diagnose EXIT
    /usr/local/bin/python3 -IB /mnt/console_probe.py console
    for tick in $(jot 240); do
        if guest_fault || [ -s "$mode.exit" ] || grep -aq "^${marker}_FAILURE" "$mode.log"; then exit 1; fi
        if grep -aq "^${marker}_READY" "$mode.log"; then break; fi
        if [ $((tick % 30)) -eq 0 ]; then
            echo "Waiting for $marker during $mode at $tick seconds"
            tail -c 400 "$mode.log"
        fi
        sleep 1
    done
    grep -a "^${marker}_READY" "$mode.log"
    if [ -f /mnt/tap_latency.py ]; then
        wait "$echo_pid"
        grep -a '^TAP_RTT_NS continuous 512 ' "$mode.log"
        grep -a '^TAP_RTT_NS idle 512 ' "$mode.log"
    fi
    if [ -f /mnt/dual-xhci ]; then grep -a '^XHCI_REBIND_PASS' "$mode.log"; fi
    if [ -f /mnt/tablet-serials ]; then
        test "$(grep -ac '^XHCI_SERIAL_PASS' "$mode.log")" = 4
        echo "Both tablet serials verified before and after three controller rebinds"
    fi
    if [ -f /mnt/performance ]; then
        bhyvectl --vm="$name" --get-page-sizes >"$mode.ram"
        cat "$mode.ram"
        awk -F= -v role="$marker" '
            /^ram_.*_bytes=/ { sum += $2; n++ }
            /^ram_unmapped_bytes=/ { absent = $2 }
            END { exit !(n == 4 && sum == (role == "CACHY" ? 2048 : 1536) * 1048576 && absent < sum) }
        ' "$mode.ram"
        for cpu in 0 1; do
            bhyvectl --vm="$name" --cpu="$cpu" --get-stats >"$mode.$cpu.stats"
            echo "vcpu $cpu"
            grep '^vlapic hardware post requests' "$mode.$cpu.stats"
            grep '^vlapic fallback IPI requests' "$mode.$cpu.stats"
        done
    fi
    if [ -f /mnt/linuxbox_probe.py ]; then
        /usr/local/bin/python3 -IB /mnt/linuxbox_probe.py "$mode"
    elif [ -f /mnt/linuxbox-cloud ]; then
        grep -a "^LinuxBox /var/lib/linuxbox-writer private state .* loopback-only $mode" "$mode.log"
        grep -a "^LinuxBox /var/lib/linuxbox-reader private state .* loopback-only $mode" "$mode.log"
    fi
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
        if guest_fault; then exit 1; fi
        if [ -s "$mode.exit" ]; then break; fi
        sleep 1
    done
    case "$mode" in reboot) rc=0 ;; shutdown) rc=1 ;; esac
    test "$(cat "$mode.exit")" = "$rc"
    wait "$serial_pid"
    if guest_fault; then exit 1; fi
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
    parser.add_argument("--performance", action="store_true",
                        help="exercise adaptive multiqueue TAP and verify memory and vLAPIC counters")
    parser.add_argument("--linuxbox", action="store_true",
                        help="test private application state and networking in a disposable systemd VM")
    parser.add_argument("--dual-xhci", action="store_true",
                        help="cycle a second tablet controller in the disposable cloud guest")
    parser.add_argument("--tablet-serials", action="store_true",
                        help="assign and verify distinct serials on both --dual-xhci tablets")
    parser.add_argument("--tap-latency", action="store_true",
                        help="compare single-queue direct TAP with adaptive multiqueue in a cloud guest")
    parser.add_argument("--fixed-two", action="store_true",
                        help="use two queues for the fixed TAP baseline to isolate batching")
    parser.add_argument("--pin-vcpus", action="store_true",
                        help="pin bhyve vCPUs to separate FreeBSD CPUs 2 and 3")
    parser.add_argument("--cycles", type=int, default=1, metavar="N",
                        help="run 1 to 25 reboot/shutdown pairs with fresh snapshots and logs")
    args = parser.parse_args()
    if not 1 <= args.cycles <= 25:
        parser.error("--cycles must be between 1 and 25")
    if args.tablet_serials and not args.dual_xhci:
        parser.error("--tablet-serials requires --dual-xhci")
    if args.fixed_two and not args.tap_latency:
        parser.error("--fixed-two requires --tap-latency")
    if args.tap_latency and (args.cachyos_desktop or not args.performance):
        parser.error("--tap-latency needs the cloud-init probe and --performance")
    if args.dual_xhci and args.cachyos_desktop:
        parser.error("--dual-xhci needs the cloud-init probe")
    seed, payload = nested_guest.prepare(parser, args, HOST)
    if args.linuxbox:
        here = Path(__file__).resolve().parent
        target = payload if args.cachyos_desktop else seed
        if not args.cachyos_desktop:
            (payload / "linuxbox-cloud").touch()
        shutil.copyfile(here / "linuxbox_probe.py", target / "linuxbox_probe.py")
        shutil.copyfile(here.parents[2] / "usr.sbin/bsdinstall/desktop/linuxbox.py", target / "linuxbox.py")
    if args.pin_vcpus:
        (payload / "pin-vcpus").touch()
    if args.fixed_two:
        (payload / "fixed-two").touch()
    if args.tap_latency:
        for target in (seed, payload):
            shutil.copyfile(Path(__file__).with_name("tap_latency.py"), target / "tap_latency.py")
    if args.tablet_serials:
        (seed / "tablet-serials").touch()
        (payload / "tablet-serials").touch()
    if args.dual_xhci:
        (seed / "dual-xhci").touch()
        (payload / "dual-xhci").touch()
    if args.performance:
        (payload / "performance").touch()
    shutil.copyfile(Path(__file__).with_name("console_probe.py"), payload / "console_probe.py")
    for i, package in enumerate(args.python_pkg):
        shutil.copyfile(package, payload / f"pkg{i:03}.pkg")
    if args.cachyos_desktop:
        shutil.copyfile(Path(__file__).with_name("cachyos") / "display_probe.py", payload / "display_probe.py")
    else:
        if args.agent_dir:
            shutil.copytree(args.agent_dir, seed / "agent")
        for mode in ("reboot", "shutdown"):
            if args.linuxbox:
                (seed / "phase").write_text(mode)
            (seed / "meta-data").write_text(f"instance-id: console-{mode}\nlocal-hostname: console\n")
            (seed / "user-data").write_text(GUEST)
            nested_guest.make_iso(seed, payload / (mode + ".iso"), "cidata")
    nested_guest.run(args, cycles=args.cycles)
    print("Console frames, reconnection, socket permissions and agent lifecycle passed")


if __name__ == "__main__":
    main()
