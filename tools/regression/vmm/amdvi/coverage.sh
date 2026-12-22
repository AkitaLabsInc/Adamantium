#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Run on the disposable workstation image with the bhyve UEFI payload.
set -eu
test -f /root/workstation-iso-test
name=coverage-$$
tmp=$(mktemp -d)
pid=
cleanup()
{
    if [ -n "$pid" ]; then
        kill "$pid" 2>/dev/null || :
        wait "$pid" || :
        bhyvectl --vm="$name" --destroy
    fi
    rm -rf "$tmp"
}
trap cleanup EXIT
trap 'exit 1' INT TERM HUP
kldload -n vmm
for mode in lazy wired; do
    set --
    if [ "$mode" = wired ]; then set -- -S; fi
    # Pause at the firmware console so both measurements see idle RAM.
    bhyve -c 1 -m 512M -AHP "$@" -s 0,hostbridge -s 1,lpc \
        -s 3,fbuf,rfb=unix:"$tmp/console",wait -s 4,ivshmem,size=16M \
        -l bootrom,/mnt/BHYVE_UEFI.fd "$name" >"$tmp/log" 2>&1 &
    pid=$!
    for i in $(jot 30); do
        kill -0 "$pid" || { cat "$tmp/log"; exit 1; }
        if [ -S "$tmp/console" ]; then break; fi
        sleep 1
    done
    test -S "$tmp/console"
    echo "CPU mappings $mode"
    bhyvectl --vm="$name" --get-memmap
    bhyvectl --vm="$name" --get-page-sizes >"$tmp/maps"
    cat "$tmp/maps"
    awk -F= -v mode="$mode" '
        /^ram_.*_bytes=/ { sum += $2; n++ }
        /^ram_unmapped_bytes=/ { absent = $2 }
        END { exit !(n == 4 && sum == 536870912 &&
            (mode == "wired" ? absent == 0 : absent > 0)) }' "$tmp/maps"
    cleanup
    pid=
    tmp=$(mktemp -d)
done
echo "CPU mapping coverage passed"
