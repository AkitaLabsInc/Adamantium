#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Exercise the compiler launch independently of ACPI table generation.
set -eu
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -r -- "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
awk '
    /^basl_run_iasl\(/ { print previous; emit = 1 }
    emit { print }
    emit && /^}/ { exit }
    { previous = $0 }
' ../../../../usr.sbin/bhyve/acpi.c > "$tmp/iasl.inc"

"${CC:-cc}" -std=gnu11 -Wall -Wextra -Werror -iquote "$tmp" \
    iasl_test.c -o "$tmp/iasl test"
"$tmp/iasl test" > "$tmp/out"
printf 'verbose output\n' > "$tmp/expected"
cmp "$tmp/expected" "$tmp/out"
echo 'ACPI compiler arguments, descriptor handling and exit status passed'
