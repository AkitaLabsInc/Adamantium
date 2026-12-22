#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-2-Clause
# Run on the two virtual tablets in a disposable bhyve guest.
set -euo pipefail
export PATH=/usr/bin:/usr/sbin:/bin:/sbin
test "$(systemd-detect-virt)" = bhyve
serials=$1
[[ $serials == yes || $serials == no ]]
udevadm settle --timeout=5
driver=/sys/bus/pci/drivers/xhci_hcd
primary=0000:00:04.0
spare=0000:00:09.0
# Only touch the two known, emulated controllers in this fixture.
for slot in "$primary" "$spare"; do
    test -L "$driver/$slot"
    test "$(cat "$driver/$slot/vendor")" = 0x8086
    test "$(cat "$driver/$slot/device")" = 0x1e31
    test "$(cat "$driver/$slot"/usb*/[0-9]*-*/idVendor)" = fb5d
    test "$(cat "$driver/$slot"/usb*/[0-9]*-*/idProduct)" = 0001
done
events() {
    find "$(readlink -f "$driver/$1")" -name 'event[0-9]*' -type d | sort
}
check_tablets() {
    if [[ $serials == yes ]]; then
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
    udevadm settle --timeout=5
    for tick in {1..40}; do
        if test -n "$(events "$spare")"; then break; fi
        sleep 0.25
    done
    test -n "$(events "$spare")"
    test "$(events "$primary")" = "$baseline"
    check_tablets
done
echo XHCI_REBIND_PASS
