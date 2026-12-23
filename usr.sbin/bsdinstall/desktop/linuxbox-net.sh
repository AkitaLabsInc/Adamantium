#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Host-side VNET hooks, including for Linux userlands without FreeBSD tools.
set -efu
PATH=/sbin:/bin:/usr/sbin:/usr/bin
export PATH
umask 077

fail()
{
	echo "linuxbox-net: $*" >&2
	exit 1
}

[ "$(id -u)" = 0 ] && [ "$(uname -s)" = FreeBSD ] || fail 'requires root on Adamantium'
[ "$#" -ge 2 ] || fail 'missing action or jail name'
action=$1
name=$2
case "$name" in ''|[-_]*|*[!a-zA-Z0-9_-]*) fail 'invalid jail name' ;; esac
case "$name" in *[!0-9]*) ;; *) fail 'numeric jail name' ;; esac
[ "${#name}" -le 63 ] || fail 'jail name too long'

if [ "$action" != down ]; then
	[ "$#" -eq 5 ] || fail 'expected bridge, IPv4/prefix and gateway'
	bridge=$3
	address=$4
	gateway=$5
	case "$bridge" in
	-)
		[ "$address" = - ] && [ "$gateway" = - ] || fail 'loopback takes no address'
		;;
	bridge[0-9]*)
		case "${bridge#bridge}" in *[!0-9]*) fail 'invalid bridge' ;; esac
		ifconfig -g bridge | grep -Fxq "$bridge" || fail 'select an existing bridge'
		case "$address" in ''|*[!0-9./]*) fail 'invalid address' ;; esac
		case "$gateway" in -) ;; ''|*[!0-9.]*) fail 'invalid gateway' ;; esac
		awk -v addr="$address" -v gw="$gateway" '
		function ipv4(s,   a,n,i) {
			if (split(s,a,"[.]") != 4 || a[1] == 0 || a[1] == 127 || a[1] >= 224) exit 1
			n=0
			for (i=1; i<=4; i++) {
				if (a[i] !~ /^(0|[1-9][0-9]*)$/ || a[i] > 255) exit 1
				n=n*256+a[i]
			}
			return n
		}
		BEGIN {
			if (split(addr,p,"/") != 2 || p[2] !~ /^[1-9][0-9]?$/ || p[2] > 30) exit 1
			size=2^(32-p[2])
			ip=ipv4(p[1])
			if (ip%size == 0 || ip%size == size-1) exit 1
			if (gw == "-") exit 0
			g=ipv4(gw)
			if (g == ip || g%size == 0 || g%size == size-1 || int(ip/size) != int(g/size)) exit 1
		}' || fail 'expected a usable IPv4 address and optional on-link gateway'
		;;
	*) fail 'invalid bridge' ;;
	esac
fi
case "$action" in
check) exit 0 ;;
up) ;;
down) [ "$#" -eq 2 ] || exit 1 ;;
*) fail 'invalid action' ;;
esac

run=/var/run/linuxbox
install -d -m 0700 "$run"
state="$run/$name.net"
exec 8>"$run/$name.lock"
lockf -t 5 8 || fail 'network operation in progress'
if [ "$action" = down ]; then
	[ -e "$state" ] || exit 0
	read -r host tag < "$state" || fail 'unreadable interface record'
	printf '%s\n' "$host" | grep -Eq '^epair[0-9]+a$' || fail 'invalid interface record'
	if ifconfig "$host" >/dev/null 2>&1; then
		ifconfig "$host" | awk -v tag="$tag" '$1=="description:" && $2==tag { found=1 } END { exit !found }' ||
		    fail 'interface identity changed, retaining network record'
		ifconfig "$host" destroy
	fi
	rm -f "$state"
	exit 0
fi

[ ! -e "$state" ] || fail 'network already configured'
[ "$(jls -j "$name" vnet)" = new ] || fail 'requires a private network stack'
ifconfig -j "$name" lo0 inet 127.0.0.1/8 up
[ "$bridge" != - ] || exit 0
host=$(ifconfig epair create)
peer=${host%a}b
tmp=
cleanup()
{
	trap - EXIT HUP INT TERM
	ifconfig "$host" destroy || return
	rm -f "$state"
	[ -z "$tmp" ] || rm -f "$tmp"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
tmp=$(mktemp "$run/$name.XXXXXXXX")
tag="linuxbox-${tmp##*/}"
ifconfig "$host" description "$tag" up
printf '%s %s\n' "$host" "$tag" > "$tmp"
mv "$tmp" "$state"
# Recreating an epair otherwise leaves peers with stale ARP entries after
# a quick restart. Keep the first locally assigned peer address for this jail.
identity=/var/db/linuxbox/network
install -d -m 0700 "$identity"
if [ ! -f "$identity/$name.mac" ]; then
	mac=$(ifconfig "$peer" | awk '$1 == "ether" {print $2; exit}')
	[ -n "$mac" ] || fail 'epair has no MAC address'
	tmp=$(mktemp "$identity/$name.XXXXXXXX")
	printf '%s\n' "$mac" > "$tmp"
	mv "$tmp" "$identity/$name.mac"
else
	read -r mac < "$identity/$name.mac"
	printf '%s\n' "$mac" | grep -Eq '^([[:xdigit:]]{2}:){5}[[:xdigit:]]{2}$' ||
	    fail 'invalid stored interface address'
	ifconfig "$peer" ether "$mac"
fi
ifconfig "$peer" vnet "$name"
ifconfig "$bridge" addm "$host"
ifconfig -j "$name" "$peer" inet "$address" up
if [ "$gateway" != - ]; then
	route -j "$name" add default "$gateway"
fi
trap - EXIT HUP INT TERM
