#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Run inside an installed Linux radio VM with NetworkManager.
set -eu
die()
{
	printf 'radio-gateway: %s\n' "$*" >&2
	exit 1
}

[ "$#" -eq 1 ] || die 'usage: radio-gateway-setup.sh virtio-ethernet-interface'
[ "$(uname -s)" = Linux ] && [ "$(id -u)" -eq 0 ] ||
    die 'run as root inside the Linux gateway'
iface=$1
case "$iface" in
''|.|..|*[!a-zA-Z0-9_.-]*) die 'invalid interface name' ;;
esac
driver=$(readlink -f "/sys/class/net/$iface/device/driver") ||
    die 'cannot identify the interface driver'
[ "${driver##*/}" = virtio_net ] ||
    die 'select the private VirtIO Ethernet interface'
command -v nmcli >/dev/null || die 'install NetworkManager in this guest'

profile=freebsd-radio-link
if nmcli connection show "$profile" >/dev/null 2>&1; then
	[ "$(nmcli -g connection.interface-name connection show "$profile")" = "$iface" ] ||
	    die 'the existing gateway profile belongs to a different interface'
	nmcli connection modify "$profile" ipv4.method shared \
	    ipv4.addresses 192.168.219.1/24 ipv6.method disabled \
	    connection.autoconnect yes
else
	nmcli connection add type ethernet ifname "$iface" con-name "$profile" \
	    ipv4.method shared ipv4.addresses 192.168.219.1/24 \
	    ipv6.method disabled connection.autoconnect yes
fi
if nmcli -g ipv4.shared-dhcp-range connection show "$profile" >/dev/null 2>&1; then
	nmcli connection modify "$profile" ipv4.shared-dhcp-range \
	    192.168.219.10,192.168.219.200
else
	printf 'Using the automatic DHCP range. Configure all clients by DHCP.\n'
fi
nmcli connection up "$profile"
printf 'Gateway address 192.168.219.1/24 is available on %s.\n' "$iface"
