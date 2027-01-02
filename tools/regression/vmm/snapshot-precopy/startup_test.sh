#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Exercise vCPU registration and IPC readiness without booting a guest.
set -eu
cd "$(dirname "$0")"
bhyve=../../../../usr.sbin/bhyve
tmp=$(mktemp -d)
trap 'rm -r -- "$tmp"' EXIT
trap 'exit 1' HUP INT TERM

awk '
    /^static atomic_bool ipc_ready;/ { print }
    /^(checkpoint_restore_hold|checkpoint_cpu_add|ipc_enable|handle_message)\(/ {
        print previous; emit = 1
    }
    emit { print }
    /^}/ { emit = 0 }
    { previous = $0 }
' "$bhyve/snapshot.c" "$bhyve/ipc.c" > "$tmp/startup.inc"

"${CC:-cc}" -std=gnu11 -pthread -Wall -Wextra -Werror -iquote "$tmp" \
    startup_test.c -o "$tmp/startup"
"$tmp/startup"
