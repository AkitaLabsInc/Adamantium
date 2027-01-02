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
    /^struct restore_bulk {/ { bulk = 1 }
    bulk { print }
    bulk && /^};/ { bulk = 0 }
    /^struct restore_work {/ { emit = 1 }
    /^restore_seed\(/ { last = 1 }
    emit { print }
    last && /^}/ { exit }
' "$bhyve/snapshot.h" "$bhyve/snapshot.c" > "$tmp/restore.inc"
awk '
    /^(check_host_memory|open_prepare_seed|prepare_memory)\(/ {
        print previous
        emit = 1
    }
    emit { print }
    /^}/ { emit = 0 }
    { previous = $0 }
' "$bhyve/bhyverun.c" > "$tmp/prepare.inc"

"${CC:-cc}" -std=gnu11 -pthread -Wall -Wextra -Werror -iquote "$tmp" \
    -iquote "$bhyve" restore_test.c "$bhyve/snapshot_precopy.c" -o "$tmp/restore"
"$tmp/restore"
"${CC:-cc}" -std=gnu11 -Wall -Wextra -Werror sparse_test.c -o "$tmp/sparse"
(cd "$tmp" && ./sparse)

reject()
{
    if "$tmp/restore" "$1" > "$tmp/out" 2> "$tmp/error" || [ -s "$tmp/out" ]; then
        echo "unexpected rehearsal result for $1" >&2
        exit 1
    fi
}

mkdir "$tmp/.vm-migration"
seed="$tmp/.vm-migration/ram"
echo prepare-v1 > "$tmp/expected"
"$tmp/restore" probe > "$tmp/out"
cmp "$tmp/expected" "$tmp/out"
reject relative
reject "$seed"
reject "$tmp"
mkfifo "$tmp/fifo"
reject "$tmp/fifo"
touch "$seed"
chmod 600 "$seed"
reject "$seed"
truncate -s 4095 "$seed"
reject "$seed"
truncate -s 4096 "$seed"
chmod 640 "$seed"
reject "$seed"
chmod 600 "$seed"
ln -s "$seed" "$tmp/link"
ln -s "$tmp/.vm-migration" "$tmp/dir"
reject "$tmp/link"
reject "$tmp/dir/ram"
ln "$seed" "$tmp/hard"
reject "$seed"
unlink "$tmp/hard"
echo 'PREPARED 4096' > "$tmp/expected"
"$tmp/restore" "$seed" > "$tmp/out"
cmp "$tmp/expected" "$tmp/out"
# Simulate 160 MiB available. A 24 MiB image just fits with both buffers
# and the 128 MiB reserve. One additional page must fail admission.
truncate -s 25165824 "$seed"
echo 'PREPARED 25165824' > "$tmp/expected"
"$tmp/restore" "$seed" > "$tmp/out"
cmp "$tmp/expected" "$tmp/out"
truncate -s 25169920 "$seed"
reject "$seed"
echo "RAM rehearsal protocol, file checks and host reserve passed"
