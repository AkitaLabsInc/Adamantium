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
test "$(systemd-detect-virt)" = bhyve
grep ^PRETTY_NAME /etc/os-release
mkdir -p /mnt/seed /mnt/legacy /mnt/modern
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
    expected=1
    if test "$1" = modern; then expected=2; fi
    test "${#queues[@]}" = "$expected"
    echo "STORAGE_QUEUES $1 $dev $expected"
}
verify() {
    (cd "/mnt/$1"; sha256sum -c manifest)
}
for mode in legacy modern; do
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
    echo "STORAGE_FIO_PASS $1"
}
if test "$phase" = recover; then
    for mode in legacy modern; do
        verify "$mode"
        test -s "/mnt/$mode/live.0.0"
        umount "/mnt/$mode"
        echo "STORAGE_RECOVERY_PASS $mode"
    done
    systemctl poweroff --no-block
    exit 0
fi
(exercise legacy) & legacy_pid=$!
(exercise modern) & modern_pid=$!
wait "$legacy_pid"
wait "$modern_pid"
for mode in legacy modern; do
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
for mode in legacy modern; do
    (cd "/mnt/$mode"; exec fio --eta=never --name=live --size=32m --rw=randwrite --bs=16k \
        --ioengine=libaio --iodepth=8 --direct=1 --fsync=16 --time_based --runtime=120 \
        --output=/run/"$mode".active) &
    writers+=("$!")
done
for n in {1..30}; do
    if test -s /mnt/legacy/live.0.0 && test -s /mnt/modern/live.0.0; then break; fi
    sleep 1
done
for mode in legacy modern; do
    test -s "/mnt/$mode/live.0.0"
    sync -f "/mnt/$mode"
done
sleep 2
kill -0 "${writers[0]}"
kill -0 "${writers[1]}"
printf '\nSTORAGE_CUT_NOW\n'
sleep 30
false
"""

HOST = r"""#!/bin/sh
set -eu
test -f /root/workstation-iso-test
kldload -n vmm
mkdir /tmp/block-regression
cd /tmp/block-regression
truncate -s 192m legacy.raw modern.raw
ifconfig lo0 inet 127.0.0.1 up
ifconfig tap0 create
ifconfig tap0 up
sysctl net.link.tap.up_on_open=1
for phase in write recover; do
    cp /mnt/$phase.iso seed.iso
    (
        rc=0
        bhyve -c 2 -m 1536M -AHP -s 0,hostbridge -s 1,lpc \
          -s 2,virtio-blk,/dev/vtbd1,modern=true,num_queues=2 \
          -s 3,virtio-blk,$PWD/legacy.raw,modern=false,serial=smoke-legacy \
          -s 4,virtio-blk,$PWD/modern.raw,modern=true,num_queues=2,serial=smoke-modern \
          -s 5,virtio-net,tap0,modern=true,mac=02:00:00:00:02:02 \
          -s 7,ahci-cd,$PWD/seed.iso -l com1,tcp=127.0.0.1:3031 \
          -l bootrom,/mnt/BHYVE_UEFI.fd storage >$phase.bhyve 2>&1 || rc=$?
        echo "$rc" >$phase.exit
    ) &
    (for n in $(jot 40); do
        nc -d 127.0.0.1 3031 >$phase.log && exit 0
        sleep 0.2
    done) &
    cut=no
    for tick in $(jot 400); do
        [ ! -s "$phase.exit" ] || break
        if [ $((tick % 15)) -eq 0 ]; then
            echo "Waiting for $phase at $tick seconds"
            tail -c 320 "$phase.log"
        fi
        if [ "$phase" = write ] && [ "$cut" = no ] && grep -aq '^STORAGE_CUT_NOW' "$phase.log"; then
            bhyvectl --vm=storage --force-poweroff
            cut=yes
        fi
        sleep 1
    done
    tail -c 900 "$phase.bhyve"
    grep -aE '^(PRETTY_NAME|fio-|STORAGE_|proof\.|.*recovering journal)' "$phase.log" || :
    tail -c 500 "$phase.log"
    test -s "$phase.exit" && test "$(cat "$phase.exit")" = 1 || exit 1
    bhyvectl --vm=storage --destroy
    if grep -aq '^STORAGE_FAIL' "$phase.log"; then exit 1; fi
    for mode in legacy modern; do
        if [ "$phase" = write ]; then
            test "$cut" = yes
            grep -aq "^STORAGE_FIO_PASS $mode" "$phase.log"
            grep -aq "^STORAGE_RESET_PASS $mode" "$phase.log"
        else
            grep -aq "^STORAGE_RECOVERY_PASS $mode" "$phase.log"
        fi
    done
    echo "$phase verified"
done
ifconfig tap0 destroy
"""


def main():
    parser = nested_guest.options(__doc__)
    parser.add_argument("--fio-dir", type=Path, help="optional self-contained guest fio directory")
    args = parser.parse_args()
    seed, payload = nested_guest.prepare(parser, args, HOST)
    if args.fio_dir:
        shutil.copytree(args.fio_dir, seed / "bin")
    for phase in ("write", "recover"):
        (seed / "meta-data").write_text(f"instance-id: storage-{phase}\nlocal-hostname: storage\n")
        (seed / "user-data").write_text(GUEST.replace("@PHASE@", phase))
        nested_guest.make_iso(seed, payload / (phase + ".iso"), "cidata")
    nested_guest.run(args)
    print("Both block transports passed fio verification, queue reinitialization and power-loss recovery")


if __name__ == "__main__":
    main()
