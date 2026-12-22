#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-2-Clause
# Invoked by QGA on the x86-64 Linux test guest. Only read the named pad.
set -euo pipefail
export PATH=/usr/bin:/usr/sbin:/bin:/sbin
test "$(systemd-detect-virt)" = bhyve
udevadm settle --timeout=5
for input in /sys/class/input/event*/device; do
    [[ $(cat "$input/name") == bhyve-input-test ]] || continue
    [[ $(cat "$input/uniq") == pad:01 ]]
    [[ $(cat "$input/id/vendor") == fb5d && $(cat "$input/id/product") == 0102 ]]
    event=${input%/device}
    # struct input_event contains a 16-byte timeval, type, code and value.
    timeout 5 dd if="/dev/input/${event##*/}" iflag=fullblock bs=24 count=24 status=none |
        od -An -tu2 -w24 -v | awk '
        $9 == 1 && $10 == 304 && ($11 == 0 || $11 == 1) && $12 == 0 {
            if (pending || (reports && last == $11)) exit 1
            last = $11
            pending = 1
            next
        }
        $9 == 0 && $10 == 0 && pending { pending = 0; reports++; next }
        { exit 1 }
        END { if (reports != 12 || pending) exit 1 }
        '
    echo EVDEV_REPORTS 12
    exit 0
done
echo "Expected VirtIO gamepad missing" >&2
exit 1
