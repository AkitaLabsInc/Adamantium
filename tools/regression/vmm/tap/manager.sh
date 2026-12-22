#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Exercise the installed manager and the actual bhyve configuration schema.
set -e
test -f /root/workstation-iso-test
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
tar -C "$tmp" -xf /usr/share/bsdinstall/desktop/vm-bhyve-source.tar.gz \
    lib/vm-config lib/vm-util lib/vm-native
. "$tmp/lib/vm-config"
. "$tmp/lib/vm-util"
. "$tmp/lib/vm-native"
VM_CONFIG='network0_backend=tap
network0_queues=2
network0_rx_direct=yes
network0_batch_size=32
network0_adaptive_batch=auto'
_num=0
_emulation=virtio-net
_devices=virtio-net,tap0
NATIVE_MODERN=auto
native::features -T >"$tmp/features"
for option in batch-size adaptive-batch; do
    grep -Fx "$(printf '%s\tYes' "$option")" "$tmp/features"
done
native::network_options
test "$_devices" = 'virtio-net,tap0,modern=true,queues=2,rx_direct=true,batch_size=32,adaptive_batch=true'
rc=0
bhyve -s "4,$_devices" -o config.dump=true -o config.validate=true tap-check >"$tmp/options" || rc=$?
test "$rc" = 1
for pair in queues=2 rx_direct=true batch_size=32 adaptive_batch=true; do
    grep -Fx "pci.0.4.0.$pair" "$tmp/options"
done
echo 'Installed vm-bhyve adaptive TAP configuration passed'
