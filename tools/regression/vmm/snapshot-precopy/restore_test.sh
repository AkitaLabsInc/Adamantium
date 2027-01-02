#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Exercise the production restore workers without a VMM or kernel build.
set -eu
cd "$(dirname "$0")"
bhyve=../../../../usr.sbin/bhyve
tmp=$(mktemp -d)
trap 'rm -r -- "$tmp"' EXIT
trap 'exit 1' HUP INT TERM

awk '
    /^#define[[:space:]]+(KB|MB|SNAPSHOT_CHUNK)[[:space:]]/ { print }
    /^vm_restore_reclaim\(/ { print previous; emit = 1 }
    /^vm_restore_part\(/ { last = 1 }
    emit { print }
    last && /^}/ { exit }
    { previous = $0 }
' "$bhyve/snapshot.c" > "$tmp/restore.inc"

"${CC:-cc}" -std=gnu11 -pthread -Wall -Wextra -Werror -iquote "$tmp" \
    -iquote "$bhyve" restore_test.c "$bhyve/snapshot_precopy.c" -o "$tmp/restore"
"$tmp/restore"
