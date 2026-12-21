#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Run as root on a disposable FreeBSD host with no network on 192.0.2.0/24.
set -eu
PATH=/sbin:/usr/sbin:/bin:/usr/bin
export PATH

[ "$(uname -s)" = FreeBSD ] && [ "$(id -u)" = 0 ] || exit 77
if ifconfig -a inet | grep -q 'inet 192\.0\.2\.'; then
	echo "192.0.2.0/24 already in use" >&2
	exit 77
fi
src=${1:-"$(dirname "$0")/../../../usr.sbin/bsdinstall/desktop"}
dir=$(mktemp -d /tmp/linuxbox-test.XXXXXXXX)
name=lbt${dir##*.}
bridge=
cleanup()
{
	jail -f "$dir/jail.conf" -r "$name" 2>/dev/null || :
	[ -z "$bridge" ] || ifconfig "$bridge" destroy
	rm -f "/var/db/linuxbox/network/$name.mac" "/var/run/linuxbox/$name.lock"
	rm -rf "$dir"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
mkdir "$dir/root"
install -m 0555 "$src/linuxbox-net.sh" "$dir/net"
bridge=$(ifconfig bridge create)
ifconfig "$bridge" inet 192.0.2.1/24 up
if "$dir/net" check "$name" "$bridge" 192.0.2.2/24 192.0.3.1; then
	echo "accepted an off-link gateway" >&2
	exit 1
fi
cat > "$dir/jail.conf" <<CONF
$name {
    path = "$dir/root";
    persist;
    vnet;
    exec.created = "$dir/net up $name $bridge 192.0.2.2/24 192.0.2.1";
    exec.release = "$dir/net down $name";
}
CONF
for round in 1 2; do
	jail -f "$dir/jail.conf" -c "$name"
	[ "$(jls -j "$name" vnet)" = new ]
	read -r host tag < "/var/run/linuxbox/$name.net"
	ifconfig -j "$name" lo0 | grep -q 'inet 127.0.0.1'
	route -j "$name" -n get default | grep -q 'gateway: 192.0.2.1'
	ping -c 2 -t 5 192.0.2.2
	mac=$(cat "/var/db/linuxbox/network/$name.mac")
	[ "$round" = 1 ] || [ "$mac" = "$previous" ]
	previous=$mac
	jail -f "$dir/jail.conf" -r "$name"
	[ ! -e "/var/run/linuxbox/$name.net" ]
	if ifconfig "$host" >/dev/null 2>&1; then
		echo "epair leaked" >&2
		exit 1
	fi
done
echo "LinuxBox VNET startup, restart and teardown passed"
