#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Exercise bhyve's migration path with an in-memory TAP and one PCI record.
set -eu
cd "$(dirname "$0")"
bhyve=../../../../usr.sbin/bhyve
tmp=$(mktemp -d)
trap 'rm -r -- "$tmp"' EXIT
trap 'exit 1' HUP INT TERM

awk '
    /^struct (virtio_net_rxhdr|tap_priv) {/ { emit = 1 }
    /^#define[[:space:]]+(NETBE_TAP_FRAMES|VTNET_RX_)/ { print }
    /^#define[[:space:]]+JSON_.*_KEY[[:space:]]/ { print }
    /^#define JSON_GET_(INT|STRING)_OR_RETURN\(/ { emit = 1 }
    /^(buf_to_iov|tap_recv|netbe_is_tap|netbe_tap_(hold|stage))\(/ ||
    /^pci_vtnet_(announce|early_announce|resume|save_rx|restore_rx)\(/ ||
    /^(vm_snapshot_buf|vm_get_snapshot_size|vm_reset_snapshot_buffer|vm_snapshot_device)\(/ ||
    /^(lookup_check_dev|lookup_dev|vm_announce_taps|restore_vm_mem)\(/ {
        print previous
        emit = 1
    }
    emit { print }
    /^}/ { emit = 0 }
    { previous = $0 }
' "$bhyve"/iov.c \
    "$bhyve"/net_backends.h "$bhyve"/net_backends_priv.h "$bhyve"/net_backends.c \
    "$bhyve"/pci_virtio_net.c "$bhyve"/snapshot.c > "$tmp/announce.inc"

"${CC:-cc}" -std=gnu11 -pthread -Wall -Wextra -Werror -iquote "$tmp" \
    announce_test.c -o "$tmp/announce"
"$tmp/announce"
