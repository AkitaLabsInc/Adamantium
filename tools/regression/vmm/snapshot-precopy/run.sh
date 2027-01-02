#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# On a disposable FreeBSD amd64 host with snapshot-enabled bhyve and vmm.
set -eu

[ "$(uname -s -m)" = 'FreeBSD amd64' ] && [ -c /dev/vmmctl ] || {
	echo "Requires FreeBSD amd64 with vmm loaded" >&2
	exit 1
}
umask 077
case "${1:-}" in
--track) track=yes; shift ;;
--expect-unsupported) track=unsupported; shift ;;
*) track=no ;;
esac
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
program=counter
if [ "${1:-}" = --burst ]; then
	program=burst
	shift
fi
if [ "$#" -eq 0 ]; then
	cc -c "$(dirname "$0")/$program.S" -o "$work/$program.o"
	objcopy -O binary -j .text "$work/$program.o" "$work/$program.bin"
	rom=$work/$program.bin
	if [ "$program" = burst ]; then
		cc -O2 "$(dirname "$0")/burst.c" -o "$work/burst"
		helper=$work/burst
	fi
else
	rom=$1
	if [ "$program" = burst ]; then helper=$2; fi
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
if [ "$track" = unsupported ]; then
	if control --check-precopy-track ||
	    control --precopy-track="$work/unsupported"; then
		echo "Unexpected hardware dirty tracking support" >&2
		exit 1
	fi
	[ ! -e "$work/unsupported" ]
	echo "Tracking unavailable, checking ordinary pre-copy"
fi
if [ "$track" = yes ]; then
	control --check-precopy-track
	control --precopy-track="$work/ram"
else
	control --precopy="$work/ram"
fi
first=$(counter "$work/ram")
if [ "$program" = burst ]; then
	if [ "$track" = yes ]; then
		"$helper" bounds "/dev/vmm/$vm"
	fi
	"$helper" trigger "/dev/vmm/$vm"
fi
# The same size and permissions cannot authorize a different inode.
truncate -s 64M "$work/other"
if control --suspend-delta="$work/other" 2>/dev/null; then
	echo "Accepted an unrelated RAM image" >&2
	exit 1
fi
[ ! -e "$work/other.meta" ] && [ ! -e "$work/other.kern" ] || exit 1
if [ "$track" = yes ]; then
	if control --precopy-refresh="$work/other" 2>/dev/null; then
		echo "Refreshed an unrelated RAM image" >&2
		exit 1
	fi
	sleep 1
	stats=$(control --precopy-refresh="$work/ram")
	echo "$stats"
	considered=$(echo "$stats" | awk '/^RAM bytes considered:/ {print $NF}')
	written=$(echo "$stats" | awk '/^RAM bytes written:/ {print $NF}')
	[ "$considered" -lt 67108864 ]
	[ "$written" -ge 4096 ] && [ "$written" -le "$considered" ] || exit 1
	refresh=$(counter "$work/ram")
	if [ "$program" = burst ]; then "$helper" live "$work/ram"; fi
	echo "Counter at live refresh was $refresh"
	[ "$refresh" -gt "$first" ]
	[ ! -e "$work/ram.meta" ] && [ ! -e "$work/ram.kern" ] || exit 1
	if control --precopy-refresh="$work/ram" 2>/dev/null; then
		echo "Refreshed the tracked seed twice" >&2
		exit 1
	fi
fi
sleep 1
finish "$work/ram"
last=$(counter "$work/ram")
[ "$last" -gt "${refresh:-$first}" ]
if [ "$program" = burst ]; then "$helper" final "$work/ram"; fi

launch -r "$work/ram"
control --precopy="$work/resumed"
after=$(counter "$work/resumed")
if [ "$program" = burst ]; then "$helper" final "$work/resumed"; fi
if control --precopy-refresh="$work/resumed" 2>/dev/null; then
	echo "Refreshed an untracked seed" >&2
	exit 1
fi
finish "$work/resumed"
echo "Counter at pre-copy, suspend and restore was $first, $last, $after"
[ "$first" -gt 0 ]
[ "$last" -gt "$first" ]
# A saved IRQ handler could have passed its XMM check just before the
# counter store. Require at least one complete new interrupt on restore.
[ "$after" -gt "$((last + 1))" ]
echo "bhyve RAM pre-copy and restore passed"
