#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Create an isolated Ethernet segment for bhyve tap backends.
set -eu
set -f
PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
export PATH

die()
{
	printf 'desktop-net: %s\n' "$*" >&2
	exit 1
}

valid_interface()
{
	case "$1" in
	"$2"*) unit=${1#"$2"} ;;
	*) return 1 ;;
	esac
	case "$unit" in
	''|*[!0-9]*) return 1 ;;
	esac
	[ "${#1}" -lt 16 ]
}

case "${1:-}" in
status)
	[ "$#" -eq 2 ] && valid_interface "$2" bridge ||
	    die 'usage: desktop-net status bridgeN'
	exec ifconfig "$2"
	;;
create)
	[ "$#" -ge 3 ] || die 'usage: desktop-net create bridgeN tapN [tapN ...]'
	;;
*) die 'usage: desktop-net create|status bridgeN [tapN ...]' ;;
esac

[ "$(uname -s)" = FreeBSD ] && [ "$(id -u)" -eq 0 ] ||
    die 'run on the Adamantium host as root'
bridge=$2
shift 2
valid_interface "$bridge" bridge || die 'invalid bridge name'
names=" $bridge "
for tap in "$@"; do
	valid_interface "$tap" tap || die "invalid tap name $tap"
	case "$names" in
	*" $tap "*) die "duplicate interface $tap" ;;
	esac
	names="$names$tap "
done
for name in $names; do
	if ifconfig "$name" >/dev/null 2>&1; then
		die "$name already exists"
	fi
done

created=
cleanup()
{
	status=$?
	trap - EXIT
	for name in $created; do
		ifconfig "$name" destroy || :
	done
	exit "$status"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

ifconfig "$bridge" create
created=$bridge
for tap in "$@"; do
	ifconfig "$tap" create
	created="$tap $created"
	ifconfig "$bridge" addm "$tap"
	ifconfig "$tap" up
done
ifconfig "$bridge" up
trap - EXIT HUP INT TERM
ifconfig "$bridge"
