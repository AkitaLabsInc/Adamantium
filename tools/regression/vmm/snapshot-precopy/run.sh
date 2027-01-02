#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# On a disposable FreeBSD amd64 host with snapshot-enabled bhyve and vmm.
set -eu

[ "$(uname -s -m)" = 'FreeBSD amd64' ] && [ -c /dev/vmmctl ] || {
	echo "Requires FreeBSD amd64 with vmm loaded" >&2
	exit 1
}
umask 077
work=$(mktemp -d /tmp/precopy.XXXXXXXX)
vm=${work##*/}
pid=
cleanup()
{
	if [ -n "$pid" ]; then
		kill "$pid" 2>/dev/null || :
		wait "$pid" 2>/dev/null || :
		if [ -c "/dev/vmm/$vm" ]; then
			bhyvectl --vm="$vm" --destroy || :
		fi
	fi
	rm -rf "$work"
}
trap cleanup EXIT
trap 'exit 1' INT TERM HUP
[ ! -e "/dev/vmm/$vm" ]
if [ "$#" -eq 0 ]; then
	cc -c "$(dirname "$0")/counter.S" -o "$work/counter.o"
	objcopy -O binary -j .text "$work/counter.o" "$work/counter.bin"
	rom=$work/counter.bin
else
	rom=$1
fi
[ "$(stat -f %z "$rom")" = 65536 ]
truncate -s 8M "$work/disk.img"

control()
{
	timeout 15 bhyvectl --vm="$vm" --rundir="$work" "$@"
}

launch()
{
	bhyve -HP -c 1 -m 64M -o rundir="$work" -s 0,hostbridge -s 31,lpc \
	    -s 2,virtio-blk,"$work/disk.img" -l bootrom,"$rom" "$@" "$vm" &
	pid=$!
	for delay in 1 2 3 4 5; do
		sleep 1
		kill -0 "$pid"
		if control --check-snapshot 2>/dev/null; then
			return 0
		fi
	done
	echo "Checkpoint IPC unavailable" >&2
	return 1
}

finish()
{
	control --suspend-delta="$1"
	rc=0
	wait "$pid" || rc=$?
	pid=
	[ "$rc" = 5 ] && [ ! -c "/dev/vmm/$vm" ] &&
	    [ -s "$1.kern" ] && [ -s "$1.meta" ]
}

counter()
{
	od -An -tu4 -j32768 -N4 "$1" | tr -d ' '
}

launch
control --precopy="$work/ram"
first=$(counter "$work/ram")
# The same size and permissions cannot authorize a different inode.
truncate -s 64M "$work/other"
if control --suspend-delta="$work/other" 2>/dev/null; then
	echo "Accepted an unrelated RAM image" >&2
	exit 1
fi
[ ! -e "$work/other.meta" ] && [ ! -e "$work/other.kern" ] || exit 1
sleep 1
finish "$work/ram"
last=$(counter "$work/ram")

launch -r "$work/ram"
control --precopy="$work/resumed"
after=$(counter "$work/resumed")
finish "$work/resumed"
echo "Counter at pre-copy, suspend and restore was $first, $last, $after"
[ "$first" -gt 0 ]
[ "$last" -gt "$first" ]
[ "$after" -gt "$last" ]
echo "bhyve RAM pre-copy and restore passed"
