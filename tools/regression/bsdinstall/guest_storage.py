#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise both bhyve block transports in a disposable installed FreeBSD VM."""

from pathlib import Path
import shutil

import nested_guest


# The two disks are created by HOST in the outer snapshot. Require their
# distinct serials, size and queue counts before issuing any guest writes.
GUEST = r"""#!/bin/bash
trap '' HUP
systemctl mask --runtime --now serial-getty@ttyS0.service || true
exec >/dev/ttyS0 2>&1
set -eEu -o pipefail
trap 'echo "STORAGE_FAIL line=$LINENO command=$BASH_COMMAND"; systemctl poweroff --no-block' ERR
phase=@PHASE@
media="@MEDIA@"
test "$(systemd-detect-virt)" = bhyve
grep ^PRETTY_NAME /etc/os-release
mkdir -p /mnt/seed
for mode in $media; do mkdir -p "/mnt/$mode"; done
mount -o ro /dev/sr0 /mnt/seed
if test -d /mnt/seed/bin; then
    tools=$(mktemp -d /opt/fio-tools.XXXXXX)
    cp -a /mnt/seed/bin/. "$tools/"
    chmod u+x "$tools/fio"
    export PATH="$tools:$PATH"
fi
fio --version
lsblk -d -o NAME,SERIAL,SIZE
disk_for() {
    local path
    for path in /sys/block/vd*; do
        if test "$(cat "$path/serial" 2>/dev/null || true)" = "smoke-$1"; then
            test "$(cat "$path/size")" = 393216 || return 1
            echo "${path##*/}"
            return
        fi
    done
    return 1
}
check_queues() {
    local dev queues expected
    dev=$(disk_for "$1")
    queues=(/sys/block/"$dev"/mq/*)
    expected=2
    if test "$1" = legacy; then expected=1; fi
    test "${#queues[@]}" = "$expected"
    echo "STORAGE_QUEUES $1 $dev $expected"
}
verify() {
    (cd "/mnt/$1"; sha256sum -c manifest)
}
for mode in $media; do
    check_queues "$mode"
    dev=$(disk_for "$mode")
    if test "$phase" = write; then
        mkfs.ext4 -q -F -E lazy_itable_init=0,lazy_journal_init=0 "/dev/$dev"
    else
        rc=0
        e2fsck -pf "/dev/$dev" || rc=$?
        test "$rc" -le 1
        e2fsck -fn "/dev/$dev"
    fi
    mount "/dev/$dev" "/mnt/$mode"
done
exercise() {
    cd "/mnt/$1"
    fio --eta=never --name=proof --numjobs=2 --size=8m --rw=randwrite --bs=64k --direct=1 \
        --ioengine=libaio --iodepth=8 --verify=crc32c --do_verify=1 --verify_fatal=1 \
        --end_fsync=1 --group_reporting --output=/run/"$1".fio
    test -f proof.0.0 && test -f proof.1.0
    sha256sum proof.* > manifest
    sync -f .
    if test "$media" = "image zvol"; then
        # Match transfer sizes and transport. The final two passes measure
        # the guest page cache separately from direct reads through ZFS.
        for pass in qd1 qd8 buffered repeat; do
            direct=1
            depth=1
            case "$pass" in
                qd8) depth=8 ;;
                buffered|repeat) direct=0 ;;
            esac
            fio --eta=never --name=read --filename=proof.0.0 --size=8m --rw=randread \
                --bs=16k --direct="$direct" --invalidate=0 --randrepeat=1 --ioengine=libaio --iodepth="$depth" --readonly \
                --output-format=json --output=/run/"$1-$pass".json
            python3 - "$1" "$pass" <<'PYFIO'
import json, sys
backend, phase = sys.argv[1:]
with open(f'/run/{backend}-{phase}.json') as f:
    job = json.load(f)['jobs'][0]
reads = job['read']
if job['error'] or reads['io_bytes'] != 8 * 1024 * 1024:
    raise SystemExit('incomplete read workload')
p = reads['clat_ns']['percentile']
print('STORAGE_READ', backend, phase, reads['iops'], p['50.000000'], p['95.000000'], p['99.000000'])
PYFIO
        done
        dev=$(disk_for "$1")
        limit=$(cat "/sys/block/$dev/queue/discard_max_bytes")
        echo "STORAGE_DISCARD $1 $limit"
        if test "$limit" -gt 0; then
            fstrim -v .
            verify "$1"
            echo "STORAGE_TRIM_PASS $1"
        fi
    fi
    echo "STORAGE_FIO_PASS $1"
}
if test "$phase" = recover; then
    for mode in $media; do
        verify "$mode"
        test -s "/mnt/$mode/live.0.0"
        umount "/mnt/$mode"
        echo "STORAGE_RECOVERY_PASS $mode"
    done
    systemctl poweroff --no-block
    exit 0
fi
jobs=()
for mode in $media; do
    (exercise "$mode") & jobs+=("$!")
done
for job in "${jobs[@]}"; do wait "$job"; done
for mode in $media; do
    umount "/mnt/$mode"
    dev=$(disk_for "$mode")
    id=$(basename "$(readlink -f "/sys/block/$dev/device")")
    test "$(basename "$(readlink -f "/sys/block/$dev/device/driver")")" = virtio_blk
    echo "$id" > /sys/bus/virtio/drivers/virtio_blk/unbind
    test ! -e "/sys/block/$dev"
    echo "$id" > /sys/bus/virtio/drivers/virtio_blk/bind
    udevadm settle --timeout=15
    check_queues "$mode"
    dev=$(disk_for "$mode")
    mount "/dev/$dev" "/mnt/$mode"
    verify "$mode"
    echo "STORAGE_RESET_PASS $mode"
done
# Retain a durable control set. Interrupt independent active writers in
# the other files, leaving the filesystems mounted and their journals dirty.
sync
writers=()
for mode in $media; do
    (cd "/mnt/$mode"; exec fio --eta=never --name=live --size=32m --rw=randwrite --bs=16k \
        --ioengine=libaio --iodepth=8 --direct=1 --fsync=16 --time_based --runtime=120 \
        --output=/run/"$mode".active) &
    writers+=("$!")
done
for n in {1..30}; do
    ready=yes
    for mode in $media; do test -s "/mnt/$mode/live.0.0" || ready=no; done
    if test "$ready" = yes; then break; fi
    sleep 1
done
for mode in $media; do
    test -s "/mnt/$mode/live.0.0"
    sync -f "/mnt/$mode"
done
sleep 2
kill -0 "${writers[0]}"
kill -0 "${writers[1]}"
printf '\nSTORAGE_CUT_NOW\n'
sleep 100
false
"""

HOST = r"""#!/bin/sh
set -eu
test -f /root/workstation-iso-test
kldload -n vmm
mkdir /tmp/block-regression
cd /tmp/block-regression
media="@MEDIA@"
guests="@GUESTS@"
cap=@ARC@
arc()
{
    [ "$media" = "image zvol" ] || return 0
    echo "STORAGE_ARC $1"
    sysctl kstat.zfs.misc.arcstats.size kstat.zfs.misc.arcstats.hits kstat.zfs.misc.arcstats.misses \
        kstat.zfs.misc.arcstats.c_max vm.stats.vm.v_free_count
    zpool iostat -p "$pool"
}
latency()
{
    # Raw loopback round trips include the virtual host's network stack.
    # Avoid any external network and report this separately from disk I/O.
    awk '/time=/{split($0,t,"time="); print t[2]+0}' "$1.ping" | sort -n |
        awk -v phase="$1" '{a[NR]=$1}
            END {if (NR < 40) exit 1
            print "STORAGE_HOST_RTT_MS",phase,NR,a[int((NR*50+99)/100)],
                a[int((NR*95+99)/100)],a[int((NR*99+99)/100)]}'
}
ifconfig lo0 inet 127.0.0.1 up
sysctl net.link.tap.up_on_open=1
if [ "$media" = "image zvol" ]; then
    kldload -n zfs
    if [ "$cap" -gt 0 ]; then
        bytes=$((cap*1024*1024))
        sysctl vfs.zfs.arc.min=33554432 vfs.zfs.arc.max="$bytes"
        test "$(sysctl -n kstat.zfs.misc.arcstats.c_max)" -eq "$bytes"
    fi
    pool=probe$$
    truncate -s 1536m backing.raw
    zpool create -o cachefile=none -O compression=off -O atime=off -O recordsize=16k \
        -m "$PWD/fs" "$pool" "$PWD/backing.raw"
    ping -n -i 0.05 -c 60 127.0.0.1 > idle.ping
    latency idle
fi
for guest in $guests; do
    ifconfig "tap$guest" create
    ifconfig "tap$guest" up
    if [ "$media" = "image zvol" ]; then
        zfs create -V 192m -b 16k "$pool/disk$guest"
        truncate -s 192m "fs/image$guest.raw"
    else
        truncate -s 192m legacy.raw modern.raw
    fi
done
arc start
start()
{
    guest=$1
    disk=/dev/vtbd$((guest+1))
    port=$((3031+guest))
    log=$phase.$guest
    if [ "$media" = "image zvol" ]; then
        first=$PWD/fs/image$guest.raw,modern=true,num_queues=2,serial=smoke-image
        second=/dev/zvol/$pool/disk$guest,modern=true,num_queues=2,serial=smoke-zvol
    else
        first=$PWD/legacy.raw,modern=false,serial=smoke-legacy
        second=$PWD/modern.raw,modern=true,num_queues=2,serial=smoke-modern
    fi
    cp "/mnt/$phase.iso" "$guest.iso"
    : > "$log.log"
    (
        rc=0
        bhyve -c 2 -m 1536M -AHP -s 0,hostbridge -s 1,lpc \
          -s 2,virtio-blk,"$disk",modern=true,num_queues=2 \
          -s 3,virtio-blk,"$first" -s 4,virtio-blk,"$second" \
          -s 5,virtio-net,tap"$guest",modern=true,mac=02:00:00:00:02:02 \
          -s 7,ahci-cd,"$PWD/$guest.iso" -l com1,tcp=127.0.0.1:"$port" \
          -l bootrom,/mnt/BHYVE_UEFI.fd "storage$guest" >"$log.bhyve" 2>&1 || rc=$?
        echo "$rc" >"$log.exit"
    ) &
    (for n in $(jot 80); do
        nc -d 127.0.0.1 "$port" >"$log.log" && exit 0
        sleep 0.2
    done; exit 1) &
    echo "$!" >"$log.reader"
}
for phase in write recover; do
    if [ "$media" = "image zvol" ]; then
        ping -n -i 0.05 127.0.0.1 >"$phase.ping" &
        monitor=$!
    fi
    for guest in $guests; do start "$guest"; done
    cut=no
    for tick in $(jot 400); do
        done_all=yes
        ready=yes
        for guest in $guests; do
            log=$phase.$guest
            [ -s "$log.exit" ] || done_all=no
            if [ $((tick % 20)) -eq 0 ]; then
                echo "Waiting for $log at $tick seconds"
                tail -c 320 "$log.log"
            fi
            if grep -aqE '^STORAGE_FAIL|Kernel panic - not syncing|^\(initramfs\)' "$log.log"; then
                tail -c 1500 "$log.log"
                exit 1
            fi
            if [ "$phase" = write ] && [ "$cut" = no ] && [ -s "$log.exit" ]; then
                tail -c 800 "$log.bhyve"
                tail -c 1200 "$log.log"
                exit 1
            fi
            grep -aq '^STORAGE_CUT_NOW' "$log.log" || ready=no
        done
        [ "$done_all" = no ] || break
        if [ "$phase" = write ] && [ "$cut" = no ] && [ "$ready" = yes ]; then
            for guest in $guests; do bhyvectl --vm="storage$guest" --force-poweroff; done
            cut=yes
        fi
        sleep 1
    done
    if [ "$media" = "image zvol" ]; then
        kill -INT "$monitor"
        wait "$monitor"
        latency "$phase"
    fi
    for guest in $guests; do
        log=$phase.$guest
        echo "STORAGE_GUEST $guest $phase"
        tail -c 900 "$log.bhyve"
        test -s "$log.exit" && test "$(cat "$log.exit")" = 1 || exit 1
        wait "$(cat "$log.reader")"
        grep -aE '^(PRETTY_NAME|fio-|STORAGE_|proof\.|.*recovering journal)' "$log.log" || :
        bhyvectl --vm="storage$guest" --destroy
        if grep -aq '^STORAGE_FAIL' "$log.log"; then exit 1; fi
        for mode in $media; do
            if [ "$phase" = write ]; then
                test "$cut" = yes
                grep -aq "^STORAGE_FIO_PASS $mode" "$log.log"
                grep -aq "^STORAGE_RESET_PASS $mode" "$log.log"
                if [ "$media" = "image zvol" ]; then
                    for pass in qd1 qd8 buffered repeat; do
                        grep -aq "^STORAGE_READ $mode $pass " "$log.log"
                    done
                    grep -aq "^STORAGE_DISCARD $mode [0-9]" "$log.log"
                    if grep -aq "^STORAGE_DISCARD $mode [1-9]" "$log.log"; then
                        grep -aq "^STORAGE_TRIM_PASS $mode" "$log.log"
                    fi
                fi
            else
                grep -aq "^STORAGE_RECOVERY_PASS $mode" "$log.log"
            fi
        done
    done
    arc "$phase"
    echo "$phase verified"
done
if [ "$media" = "image zvol" ]; then
    zpool status -x "$pool" | grep 'is healthy'
    zpool destroy "$pool"
fi
for guest in $guests; do ifconfig "tap$guest" destroy; done
"""


def main():
    parser = nested_guest.options(__doc__)
    parser.add_argument("--fio-dir", type=Path, help="optional self-contained guest fio directory")
    parser.add_argument("--zfs", action="store_true",
                        help="compare a ZFS file and zvol on identical two-queue transports")
    parser.add_argument("--zfs-peer", action="store_true",
                        help="use two independent overlays of the Linux guest on one ZFS pool")
    parser.add_argument("--arc-mib", type=int, default=0,
                        help="limit ARC in the isolated FreeBSD host to 128-1024 MiB")
    args = parser.parse_args()
    if (args.zfs_peer or args.arc_mib) and not args.zfs:
        parser.error("--zfs-peer and --arc-mib require --zfs")
    if args.arc_mib and not 128 <= args.arc_mib <= 1024:
        parser.error("expected an ARC limit of 128-1024 MiB")
    media = "image zvol" if args.zfs else "legacy modern"
    host = HOST.replace("@MEDIA@", media).replace("@ARC@", str(args.arc_mib))
    host = host.replace("@GUESTS@", "0 1" if args.zfs_peer else "0")
    seed, payload = nested_guest.prepare(parser, args, host)
    if args.fio_dir:
        shutil.copytree(args.fio_dir, seed / "bin")
    for phase in ("write", "recover"):
        (seed / "meta-data").write_text(f"instance-id: storage-{phase}\nlocal-hostname: storage\n")
        (seed / "user-data").write_text(GUEST.replace("@PHASE@", phase).replace("@MEDIA@", media))
        nested_guest.make_iso(seed, payload / (phase + ".iso"), "cidata")
    nested_guest.run(args)
    print("All guest disks passed fio verification, queue reinitialization and power-loss recovery")


if __name__ == "__main__":
    main()
