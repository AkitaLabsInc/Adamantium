#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Run the VMX snapshot helpers against simulated VMCS fields.
set -eu
cd "$(dirname "$0")"
sys=../../../../sys
tmp=$(mktemp -d)
trap 'rm -r -- "$tmp"' EXIT
trap 'exit 1' HUP INT TERM

awk '
    /^#define[[:space:]]+VM_INTINFO_(VECTOR|RSVD|VALID)/ { print }
' "$sys/amd64/include/vmm.h" > "$tmp/events.inc"
awk '
    /^vmx_snapshot_pir\(/ { print previous; emit = 1 }
    /^#define[[:space:]]+VMX_EVENTS_V1/ { emit = block = 1 }
    /^vmx_snapshot_events\(/ { block = 0 }
    emit { print }
    /^}/ && !block { emit = 0 }
    { previous = $0 }
' "$sys/amd64/vmm/intel/vmx.c" >> "$tmp/events.inc"

"${CC:-cc}" -std=gnu11 -Wall -Wextra -Werror -iquote "$tmp" \
    -iquote "$sys/amd64/vmm/intel" vmx_event_test.c -o "$tmp/events"
"$tmp/events"
