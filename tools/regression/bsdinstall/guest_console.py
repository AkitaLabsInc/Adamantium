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
# The READY marker also waits for the agent, udev and optional devices.
# Record Linux uptime at each boundary so a late boot can be distinguished
# from a slow probe even when the guest eventually passes.
milestone()
{
    read -r uptime idle </proc/uptime
    echo "GUEST_UPTIME_SECONDS $1 $uptime"
}
milestone cloud-init
# Linux can use fewer hardware queues than the device offers.
queues=(/sys/block/vda/mq/[0-9]*)
if test -d "${queues[0]}"; then
    echo "GUEST_BLOCK_QUEUES vda ${#queues[@]}"
fi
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
milestone devices
# Report what Linux bound, even for the no-USB control. An absent driver
# or the wrong controller count must not silently pass as a control run.
shopt -s nullglob
controllers=(/sys/bus/pci/drivers/xhci_hcd/????:??:??.?)
shopt -u nullglob
echo "GUEST_XHCI_CONTROLLERS ${#controllers[@]}"
test "${#controllers[@]}" = "$(cat /mnt/seed/xhci-count)"
if test "${#controllers[@]}" = 1; then
    slot=${controllers[0]}
    test "${slot##*/}" = 0000:00:04.0
    test "$(cat "$slot"/usb*/[0-9]*-*/idVendor)" = fb5d
    test "$(cat "$slot"/usb*/[0-9]*-*/idProduct)" = 0001
fi
if test -f /mnt/seed/dual-xhci; then
    serials=no
    if test -f /mnt/seed/tablet-serials; then serials=yes; fi
    /usr/bin/bash /mnt/seed/xhci.sh "$serials"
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
if test -f /mnt/seed/evdev.sh; then
    /usr/bin/bash /mnt/seed/evdev.sh
fi
if test -f /mnt/seed/tap_latency.py; then
    python3 -IB /mnt/seed/tap_latency.py client
fi
systemctl --no-legend --no-pager --plain --failed --type=service |
    awk '$1 ~ /\.service$/ { print "GUEST_FAILED_UNIT", $1 }'
milestone ready
echo AGENT_READY "$unit"
"""


HOST = r"""#!/bin/sh
set -eu
test -f /root/workstation-iso-test
if [ -f /mnt/vmm.ko ]; then
    sh /mnt/check-module.sh /boot/kernel/vmm.ko /mnt/vmm.ko
    if kldstat -q -n vmm.ko; then kldunload vmm; fi
    kldload /mnt/vmm.ko
else
    kldload -n vmm
fi
if [ -f /mnt/no-vpid ]; then
    test "$(sysctl -n hw.vmm.vmx.initialized)" = 1
    active=$(sysctl -n hw.vmm.vmx.use_vpid)
    echo "VMX VPID enabled $active"
    test "$active" = 0
fi
if [ -f /mnt/ept-4k ] || [ -f /mnt/ept-emulate-ad ]; then
    # A preloaded vmm.ko has already sampled its tunables. Verify the
    # active pmap flags, not just the value in the loader environment.
    flags=$(sysctl -n hw.vmm.ept.pmap_flags)
    echo "EPT pmap flags $flags"
    if [ -f /mnt/ept-4k ] && { [ "$flags" -eq 0 ] || [ $((flags & 256)) -ne 0 ]; }; then
        echo "Expected Intel EPT without PMAP_PDE_SUPERPAGE" >&2
        exit 1
    fi
    if [ -f /mnt/ept-emulate-ad ] && [ $((flags & 512)) -eq 0 ]; then
        echo "Expected Intel EPT with PMAP_EMULATE_AD_BITS" >&2
        exit 1
    fi
fi
hypervisor=/usr/sbin/bhyve
if [ -f /mnt/bhyve ]; then
    install -m 0555 /mnt/bhyve /tmp/bhyve
    hypervisor=/tmp/bhyve
fi
if [ ! -c /dev/vmmctl ]; then
    echo 'FreeBSD did not initialize vmm. Check the CPU and EPT/NPT messages above.' >&2
    exit 1
fi
if [ -f /mnt/pkg000.pkg ]; then pkg add -q /mnt/pkg*.pkg; fi
ifconfig lo0 inet 127.0.0.1 up
ifconfig tap0 create
memory=$(cat /mnt/guest-memory)
vcpus=$(cat /mnt/guest-vcpus)
disk_queues=$(cat /mnt/disk-queues)
disk="2,virtio-blk,/dev/vtbd1,modern=true,num_queues=$disk_queues"
if [ -f /mnt/disk-sequential ]; then
    disk="$disk,sequential=$(cat /mnt/disk-sequential)"
fi
if [ -f /mnt/disk-workers ]; then
    disk="$disk,io_threads=$(cat /mnt/disk-workers)"
fi
echo "Guest block device $disk"
export ADAMANTIUM_TEST_VCPUS="$vcpus"
echo "Guest RAM: $memory MiB, $vcpus vCPU(s), $disk_queues disk queue(s)"
if [ -f /mnt/display_probe.py ]; then
    marker=CACHY
    set -- -m "${memory}M" -s 3,virtio-gpu,size=32M,width=1280,height=720,resource_memory=64M,viewer=true
    if [ -f /mnt/runtime.sh ]; then
        set -- "$@" -s 7,virtio-blk,/dev/vtbd2,ro,modern=true
    fi
else
    marker=AGENT
    ifconfig tap0 up
    set -- -m "${memory}M" -s 7,ahci-cd,/tmp/seed.iso
fi
controllers=$(cat /mnt/xhci-count)
echo "Guest xHCI controllers requested: $controllers"
case "$controllers" in
    0) ;;
    1) set -- "$@" -s 4,xhci,tablet ;;
    2)
        if [ -f /mnt/tablet-serials ]; then
            set -- "$@" -s 4,xhci,tablet=serial=desktop-primary -s 9,xhci,tablet=serial=desktop-spare
        else
            set -- "$@" -s 4,xhci,tablet -s 9,xhci,tablet
        fi ;;
    *) exit 1 ;;
esac
if [ -f /mnt/evdev_source ]; then
    kldload -n uinput
    install -m 0555 /mnt/evdev_source /tmp/evdev_source
    /tmp/evdev_source >/tmp/evdev.path &
    pad=$!
    for tick in $(jot 50); do
        if [ -s /tmp/evdev.path ]; then break; fi
        sleep 0.1
    done
    input=$(cat /tmp/evdev.path)
    test -c "$input"
    # A different device at this event number must never be grabbed.
    if timeout 5 "$hypervisor" -c 1 -m 128M -s 0,hostbridge -s 1,lpc \
        -s 10,virtio-input,"$input",evdev_serial=other \
        -l bootrom,/mnt/BHYVE_UEFI.fd wrong-pad >/tmp/wrong.log 2>&1; then exit 1; fi
    grep -F 'evdev serial mismatch' /tmp/wrong.log || { cat /tmp/wrong.log; exit 1; }
    bhyvectl --vm=wrong-pad --destroy 2>/dev/null || :
    if [ -f /mnt/bhyve ]; then
        # Testing an external binary against an older base image.
        set -- "$@" -s 10,virtio-input,"$input",evdev_serial=pad:01
    else
        # Exercise the manager shipped on the actual installation.
        manager=$(mktemp -d)
        tar -C "$manager" -xf /usr/share/bsdinstall/desktop/vm-bhyve-source.tar.gz \
            lib/vm-config lib/vm-native
        . "$manager/lib/vm-config"
        . "$manager/lib/vm-native"
        NATIVE_SCHEMA_LOADED="" NATIVE_PCI_LOADED=""
        native::require evdev-serial
        VM_CONFIG="input0_path=$input
input0_serial=pad:01"
        _devices="" _opts="" _bus=0 _slot=10 _maxslots=32
        native::add_host_devices
        test "$_devices" = " -s 0:10:0,virtio-input,$input"
        test "$_opts" = " -o pci.0.10.0.evdev_serial=pad:01"
        set -- "$@" $_devices $_opts
        echo "VM manager evdev assignment verified"
    fi
fi
if [ -f /mnt/wired ]; then
    echo "Wiring guest memory"
    set -- "$@" -S
fi
if [ -f /mnt/pin-vcpus ]; then
    set -- "$@" -p 0:2
    if [ "$vcpus" = 2 ]; then set -- "$@" -p 1:3; fi
    echo "Pinning $vcpus bhyve vCPU(s) starting at FreeBSD CPU 2"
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
# A kernfs warning during PID 1 startup preceded allocator faults.
# Preserve the first warning separately from the resulting kernel oops.
warning='WARNING: CPU: [0-9]+ (UID: [0-9]+ )?PID: [0-9]+ at '
memory_warning="${warning}(fs/kernfs/|mm/)"
queue_report()
{
    echo "Block queues offered by bhyve: $disk_queues"
    # The early kernel message is useful if cloud-init never ran.
    grep -aE -m 2 'virtio_blk .* queues|^GUEST_BLOCK_QUEUES ' "$mode.log" | head -c 512
}
guest_fault()
{
    grep -aEq "$fault" "$mode.log"
}
guest_memory_warning()
{
    grep -aEq "$memory_warning" "$mode.log"
}
startup_report()
{
    # Keep the report short and retain early markers on timeout too.
    grep -aE -m 16 '^(GUEST_UPTIME_SECONDS |GUEST_FAILED_UNIT |GUEST_XHCI_CONTROLLERS )' "$mode.log" | head -c 1024
}
diagnose()
{
    # Preserve serial evidence first. Read-only probes run only after a
    # failure, so they neither delay nor wake up a healthy boot.
    tail -c 620 "$mode.bhyve"
    queue_report
    startup_report
    if grep -aEq "$warning" "$mode.log"; then
        echo "First guest warning during $mode"
        grep -aE -m 1 -B 10 -A 50 "$warning" "$mode.log" | head -c 10000
        # A driver warning can precede the actual kernfs or allocator
        # trace by thousands of lines. Keep both when they differ.
        if guest_memory_warning &&
            ! grep -aE -m 1 "$warning" "$mode.log" | grep -aEq "$memory_warning"; then
            echo "First guest kernfs or memory warning during $mode"
            grep -aE -m 1 -B 10 -A 50 "$memory_warning" "$mode.log" | head -c 10000
        fi
    fi
    if guest_fault; then
        echo "First guest fault during $mode"
        grep -aE -m 1 -B 12 -A 60 "$fault" "$mode.log" | head -c 12000
    fi
    if grep -aq 'waiting for udev queue to empty' "$mode.log"; then
        echo "Guest udev timeout during $mode"
        grep -a -m 1 -B 8 -A 4 'waiting for udev queue to empty' "$mode.log" | head -c 3200
    fi
    tail -c 10000 "$mode.log"
    if [ ! -s "$mode.exit" ] && [ -c "/dev/vmm/${name:-}" ]; then
        # Two samples distinguish a stopped guest from one still
        # executing or servicing interrupts with no serial output.
        for sample in 1 2; do
            echo "Guest failure sample $sample during $mode"
            for cpu in 0 1; do
                [ "$cpu" -lt "$vcpus" ] || break
                timeout 3 bhyvectl --vm="$name" --cpu="$cpu" --get-stats || :
                timeout 3 bhyvectl --vm="$name" --cpu="$cpu" \
                    --get-rip --get-rflags --get-intinfo || :
            done
            if [ "$sample" = 1 ]; then sleep 1; fi
        done
    fi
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
        "$hypervisor" -c "$vcpus" -AHP -s 0,hostbridge -s 1,lpc "$@" \
            -s "$disk" \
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
        # A reset can leave useful output even if nc reports failure.
        nc -d 127.0.0.1 3031 >>"$mode.log" && exit 0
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
    startup_report
    queue_report
    if [ "$marker" = AGENT ]; then
        grep -aq "^GUEST_XHCI_CONTROLLERS ${controllers}[[:space:]]*$" "$mode.log"
    fi
    if [ -f /mnt/tap_latency.py ]; then
        wait "$echo_pid"
        grep -a '^TAP_RTT_NS continuous 512 ' "$mode.log"
        grep -a '^TAP_RTT_NS idle 512 ' "$mode.log"
    fi
    if [ -f /mnt/dual-xhci ]; then
        usb_log=$mode.log
        if [ "$marker" = CACHY ]; then
            usb_log=$mode.xhci
            /usr/local/bin/python3 -IB /mnt/guest_workload.py xhci >"$usb_log" ||
                { cat "$usb_log"; exit 1; }
        fi
        grep -a '^XHCI_REBIND_PASS' "$usb_log"
        if [ -f /mnt/tablet-serials ]; then
            test "$(grep -ac '^XHCI_SERIAL_PASS' "$usb_log")" = 4
            echo "Both tablet serials verified before and after three controller rebinds"
        fi
    fi
    if [ -f /mnt/performance ]; then
        bhyvectl --vm="$name" --get-page-sizes >"$mode.ram"
        cat "$mode.ram"
        awk -F= -v mib="$memory" '
            /^ram_.*_bytes=/ { sum += $2; n++ }
            /^ram_unmapped_bytes=/ { absent = $2 }
            END { exit !(n == 4 && sum == mib * 1048576 && absent < sum) }
        ' "$mode.ram"
        for cpu in 0 1; do
            [ "$cpu" -lt "$vcpus" ] || break
            bhyvectl --vm="$name" --cpu="$cpu" --get-stats >"$mode.$cpu.stats"
            echo "vcpu $cpu"
            grep '^vlapic hardware post requests' "$mode.$cpu.stats"
            grep '^vlapic fallback IPI requests' "$mode.$cpu.stats"
        done
    fi
    if [ -f /mnt/evdev.sh ]; then
        if [ "$marker" = CACHY ]; then
            /usr/local/bin/python3 -IB /mnt/guest_workload.py evdev
        else
            grep -a '^EVDEV_REPORTS 12' "$mode.log"
        fi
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
        if [ -f /mnt/vulkan_frames ]; then
            /usr/local/bin/python3 -IB /mnt/guest_workload.py vulkan
        fi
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
    if guest_fault || guest_memory_warning; then exit 1; fi
    bhyvectl --vm="$name" --destroy
    rm -f agent.sock console.sock
    echo "Guest $mode verified"
    trap - EXIT
done
if [ -f /mnt/evdev_source ]; then kill "$pad"; fi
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
    parser.add_argument("--evdev-source", type=Path, help="FreeBSD evdev_source test executable")
    parser.add_argument("--bhyve", type=Path, help="override bhyve in the disposable FreeBSD overlay")
    parser.add_argument("--vmm", type=Path, help="load a matching test vmm.ko on the disposable host")
    parser.add_argument("--no-vpid", action="store_true",
                        help="test Intel VMX without tagged guest translations")
    parser.add_argument("--gaming-media", type=Path,
                        help="private read-only Proton and Steam test media from make-runtime.sh")
    parser.add_argument("--vulkan32-probe", type=Path,
                        help="also exercise the 32-bit Vulkan loader in the multilib test guest")
    parser.add_argument("--vulkan-probe", type=Path,
                        help="Linux vulkan_frames binary for the disposable CachyOS Wayland test")
    parser.add_argument("--linuxbox", action="store_true",
                        help="test private application state and networking in a disposable systemd VM")
    usb = parser.add_mutually_exclusive_group()
    usb.add_argument("--single-xhci", action="store_true",
                     help="attach one tablet controller (cloud default: none, desktop default: one)")
    usb.add_argument("--dual-xhci", action="store_true",
                     help="cycle a second tablet controller in the disposable Linux guest")
    parser.add_argument("--tablet-serials", action="store_true",
                        help="assign and verify distinct serials on both --dual-xhci tablets")
    parser.add_argument("--tap-latency", action="store_true",
                        help="compare single-queue direct TAP with adaptive multiqueue in a cloud guest")
    parser.add_argument("--fixed-two", action="store_true",
                        help="use two queues for the fixed TAP baseline to isolate batching")
    parser.add_argument("--wired", action="store_true",
                        help="wire guest RAM with bhyve -S in the disposable host")
    parser.add_argument("--ept-4k", action="store_true",
                        help="disable Intel EPT superpages before the disposable host loads vmm")
    parser.add_argument("--ept-emulate-ad", action="store_true",
                        help="compare software tracking of Intel EPT accessed and dirty bits")
    parser.add_argument("--pin-vcpus", action="store_true",
                        help="pin bhyve vCPUs starting at FreeBSD CPU 2")
    parser.add_argument("--vcpus", type=int, choices=(1, 2), default=2,
                        help="isolate nested SMP failures with a single guest CPU")
    parser.add_argument("--disk-sequential", choices=("on", "off"),
                        help="override bhyve's ordering of adjacent block requests independently of queue count")
    parser.add_argument("--disk-workers", type=int, metavar="N",
                        help="override bhyve's host block worker count (1 to 32)")
    parser.add_argument("--disk-queues", type=int, choices=(1, 2), default=2,
                        help="isolate VirtIO block multiqueue independently of SMP")
    parser.add_argument("--memory-mib", type=int, choices=(1536, 2048), default=2048,
                        help="guest RAM in MiB, use 1536 to replay the low-memory cloud boot test")
    parser.add_argument("--cycles", type=int, default=1, metavar="N",
                        help="run 1 to 25 reboot/shutdown pairs with fresh snapshots and logs")
    args = parser.parse_args()
    if args.disk_workers is not None and not 1 <= args.disk_workers <= 32:
        parser.error("--disk-workers must be between 1 and 32")
    if not 1 <= args.cycles <= 25:
        parser.error("--cycles must be between 1 and 25")
    if args.gaming_media:
        if not args.vulkan_probe or not args.gaming_media.is_file() or "," in str(args.gaming_media.absolute()):
            parser.error("--gaming-media needs --vulkan-probe and a regular file path without commas")
    if args.vulkan32_probe and not args.vulkan_probe:
        parser.error("--vulkan32-probe needs --vulkan-probe")
    if args.vulkan_probe and not args.cachyos_desktop:
        parser.error("--vulkan-probe needs --cachyos-desktop")
    if args.tablet_serials and not args.dual_xhci:
        parser.error("--tablet-serials requires --dual-xhci")
    if args.cachyos_desktop and args.vcpus != 2:
        parser.error("the CachyOS acceptance image requires two vCPUs")
    if args.fixed_two and not args.tap_latency:
        parser.error("--fixed-two requires --tap-latency")
    if args.tap_latency and (args.cachyos_desktop or not args.performance):
        parser.error("--tap-latency needs the cloud-init probe and --performance")
    seed, payload = nested_guest.prepare(parser, args, HOST)
    if args.linuxbox:
        here = Path(__file__).resolve().parent
        target = payload if args.cachyos_desktop else seed
        if not args.cachyos_desktop:
            (payload / "linuxbox-cloud").touch()
        shutil.copyfile(here / "linuxbox_probe.py", target / "linuxbox_probe.py")
        desktop = here.parents[2] / "usr.sbin/bsdinstall/desktop"
        for module in ("linuxbox.py", "linuxbox_apps.py"):
            shutil.copyfile(desktop / module, target / module)
    if args.bhyve:
        shutil.copyfile(args.bhyve, payload / "bhyve")
    if args.vmm:
        shutil.copyfile(args.vmm, payload / "vmm.ko")
        shutil.copyfile(Path(__file__).with_name("check-module.sh"), payload / "check-module.sh")
    if args.evdev_source:
        shutil.copyfile(args.evdev_source, payload / "evdev_source")
        shutil.copyfile(Path(__file__).with_name("evdev.sh"), payload / "evdev.sh")
        if not args.cachyos_desktop:
            shutil.copyfile(payload / "evdev.sh", seed / "evdev.sh")
    if args.cachyos_desktop and (args.evdev_source or args.dual_xhci or args.vulkan_probe):
        shutil.copyfile(Path(__file__).with_name("guest_workload.py"), payload / "guest_workload.py")
    if args.gaming_media:
        shutil.copyfile(Path(__file__).with_name("cachyos") / "runtime.sh", payload / "runtime.sh")
    if args.vulkan32_probe:
        with args.vulkan32_probe.open("rb") as probe:
            if probe.read(5) != b"\x7fELF\x01":
                parser.error("--vulkan32-probe must be a 32-bit Linux ELF")
        shutil.copyfile(args.vulkan32_probe, payload / "vulkan_frames32")
    if args.vulkan_probe:
        shutil.copyfile(args.vulkan_probe, payload / "vulkan_frames")
    (payload / "guest-memory").write_text(f"{args.memory_mib}\n")
    (payload / "guest-vcpus").write_text(f"{args.vcpus}\n")
    (payload / "disk-queues").write_text(f"{args.disk_queues}\n")
    if args.disk_sequential:
        (payload / "disk-sequential").write_text("true\n" if args.disk_sequential == "on" else "false\n")
    if args.disk_workers:
        (payload / "disk-workers").write_text(f"{args.disk_workers}\n")
    if args.wired:
        (payload / "wired").touch()
    args.loader_settings = []
    if args.no_vpid:
        args.loader_settings.append("set hw.vmm.vmx.use_vpid=0")
        (payload / "no-vpid").touch()
    if args.ept_4k:
        args.loader_settings.append("set hw.vmm.ept.use_superpages=0")
        (payload / "ept-4k").touch()
    if args.ept_emulate_ad:
        args.loader_settings.append("set hw.vmm.ept.use_hw_ad_bits=0")
        (payload / "ept-emulate-ad").touch()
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
    controllers = 2 if args.dual_xhci else int(args.single_xhci or args.cachyos_desktop)
    for directory in (payload, seed):
        (directory / "xhci-count").write_text(f"{controllers}\n")
    if args.dual_xhci:
        target = payload if args.cachyos_desktop else seed
        shutil.copyfile(Path(__file__).with_name("xhci.sh"), target / "xhci.sh")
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
