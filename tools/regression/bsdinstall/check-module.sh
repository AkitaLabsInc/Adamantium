#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Reject mixed lock instrumentation in the matching amd64 test modules.
# This catches a specific GENERIC / GENERIC-NODEBUG mismatch. It does
# not establish kernel ABI compatibility across source revisions.
set -eu

lock_calls()
{
    nm -u "$1" | awk '
        $NF == "__mtx_lock_flags" { debug = 1 }
        $NF == "__mtx_lock_sleep" { fast = 1 }
        END {
            if (!debug && !fast) exit 1
            print debug + 0, fast + 0
        }'
}

installed=$(lock_calls "$1") && candidate=$(lock_calls "$2") &&
    [ "$installed" = "$candidate" ] || {
    echo "Cannot match mutex instrumentation in $2 with $1. Check KERNCONF." >&2
    exit 1
}
