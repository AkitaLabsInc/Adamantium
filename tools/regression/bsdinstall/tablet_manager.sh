#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Check the manager packaged with the test installation against its bhyve.
set -e
test -f /root/workstation-iso-test
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
tar -C "$tmp" -xf /usr/share/bsdinstall/desktop/vm-bhyve-source.tar.gz \
    lib/vm-config lib/vm-util lib/vm-run
. "$tmp/lib/vm-config"
. "$tmp/lib/vm-util"
. "$tmp/lib/vm-run"

_bus=0 _slot=4 _maxslots=32 _devices=""
NATIVE_DISPLAY=off
VM_CONFIG=xhci_mouse=yes
vm::bhyve_device_mouse
test "$_devices" = ' -s 0:4:0,xhci,tablet'

_devices="" _slot=4
NATIVE_DISPLAY=venus
VM_CONFIG=xhci_mouse_serial=desktop-primary
vm::bhyve_device_mouse
test "$_devices" = ' -s 0:4:0,xhci,tablet=serial=desktop-primary'
rc=0
bhyve -s "${_devices# -s }" -o config.dump=true -o config.validate=true \
    tablet-check >"$tmp/options" || rc=$?
test "$rc" = 1
grep -Fx 'pci.0.4.0.slot.1.device=tablet' "$tmp/options"
grep -Fx 'pci.0.4.0.slot.1.serial=desktop-primary' "$tmp/options"

VM_CONFIG=xhci_mouse_serial=bad,tablet
if vm::bhyve_device_mouse; then exit 1; fi
test "$_slot" = 5
test "$_devices" = ' -s 0:4:0,xhci,tablet=serial=desktop-primary'
echo 'Installed vm-bhyve tablet configuration passed'
