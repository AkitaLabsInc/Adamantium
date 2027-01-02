#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Portable PIT round-trip test. No VMM, kernel build or VM is required.
set -eu
cd "$(dirname "$0")"
sys=../../../../sys
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' HUP INT TERM

# Use FreeBSD's actual fixed-point arithmetic on non-FreeBSD test hosts.
awk '
    /^struct bintime {/ { emit = 1 }
    /^(bintime_add|bintime_sub|bttosbt)\(/ { print previous; emit = 1 }
    /^#define[[:space:]]+bintime_(clear|cmp)\(/ { macro = 1 }
    emit || macro { print }
    /^}/ { emit = 0 }
    !/\\$/ { macro = 0 }
    { previous = $0 }
' "$sys/sys/time.h" > "$tmp/bintime.inc"

# Include the production channel layout, timer I/O, callout and restore code.
awk '
    /^#define[[:space:]]+VATPIT_LOCK\(/ { emit = 1 }
    /^vatpit_handler\(/ { last = 1 }
    /^vatpit_(snapshot|restore_time)\(/ { print previous; emit = 1 }
    emit { print }
    last && /^}/ { emit = 0 }
    { previous = $0 }
' "$sys/amd64/vmm/io/vatpit.c" > "$tmp/vatpit.inc"

"${CC:-cc}" -std=gnu11 -Wall -Werror -iquote "$sys" -iquote "$tmp" \
    timer_test.c -o "$tmp/timer_test"
"$tmp/timer_test"
