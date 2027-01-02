#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Exercise LAPIC checkpoint races with a deterministic clock and callout.
set -eu
cd "$(dirname "$0")"
sys=../../../../sys
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' HUP INT TERM

mkdir "$tmp/x86"
cp "$sys/x86/include/apicreg.h" "$tmp/x86/"
awk '
    /^struct bintime {/ { emit = 1 }
    /^(bintime_add|bintime_sub|bintime_mul|bttosbt)\(/ { print previous; emit = 1 }
    /^#define[[:space:]]+bintime_cmp\(/ { macro = 1 }
    emit || macro { print }
    /^}/ { emit = 0 }
    !/\\$/ { macro = 0 }
    { previous = $0 }
' "$sys/sys/time.h" > "$tmp/bintime.inc"

# These conversions are only exposed to kernel and standalone builds.
awk '
    /^#define[[:space:]]+(BT2FREQ|FREQ2BT)\(/ { macro = 1 }
    macro { print }
    !/\\$/ { macro = 0 }
' "$sys/sys/time.h" > "$tmp/frequency.inc"

# Use the production timer, snapshot and restore code, including the callback
# that can run even while all the vCPUs are paused.
awk '
    /^#define VLAPIC_BUS_FREQ/ { print }
    /^vlapic_(timer_divisor|get_ccr_locked|get_ccr|dcr_write_handler|icrtmr_write_handler|callout_handler|get_lvt_field|periodic_timer|snapshot|restore_time)\(/ {
        print previous; emit = 1
    }
    emit { print }
    /^}/ { emit = 0 }
    { previous = $0 }
' "$sys/amd64/vmm/io/vlapic.c" > "$tmp/vlapic.inc"

"${CC:-cc}" -std=gnu11 -Wall -Werror -iquote "$sys" -I "$tmp" \
    lapic_test.c -o "$tmp/lapic_test"
"$tmp/lapic_test"
