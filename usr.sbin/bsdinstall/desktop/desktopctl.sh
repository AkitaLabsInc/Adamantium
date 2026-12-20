#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
set -eu
set -f
PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
export PATH

fail()
{
	echo "desktopctl: $*" >&2
	exit 1
}

root_required()
{
	[ "$(id -u)" -eq 0 ] || fail 'run this operation using sudo'
	[ "$(uname -s)" = FreeBSD ] || fail 'requires FreeBSD'
}

usage()
{
	fail 'usage: desktopctl status|devices|radios|wifi status|wifi scan interface|wifi reconnect interface|ble-scan node [legacy|extended|coded]|vm-cache|audio|audio-latency [auto|frames]|graphics|updates|upgrade|sleep|hibernate|vm profile|vm-start profile'
}

check_sleep()
{
	local journal
	if [ -d /var/run/bhyve-profile/active ]; then
		fail 'shut down the active passthrough VM and complete device recovery before sleeping'
	fi
	set +f
	for journal in /var/run/bhyve-profile/guests/*/active; do
		[ -d "$journal" ] || continue
		if [ -f "$journal/hooks" ] ||
		    grep -q '[^[:space:]]' "$journal/devices" 2>/dev/null; then
			fail 'shut down the passthrough VM and complete device recovery before sleeping'
		fi
	done
	set -f
	if sysctl -a 2>/dev/null | awk '/^dev\.ppt\.[0-9]+\.vm: / && NF > 1 { active=1 } END { exit !active }'; then
		fail 'a guest owns PCI devices. Shut down that guest before sleeping'
	fi
}

wifi_status()
{
	local iface
	for iface in $(ifconfig -g wlan 2>/dev/null); do
		printf '\n%s\n' "$iface"
		ifconfig "$iface"
		timeout 3 wpa_cli -i "$iface" status 2>/dev/null || :
		ifconfig "$iface" list caps 2>/dev/null || :
	done
}

case "${1:-}" in
status)
	uname -KU
	sysctl kern.power.supported_stype kern.power.suspend kern.power.hibernate 2>/dev/null || :
	printf '\nHost memory and storage\n'
	sysctl hw.physmem vm.stats.vm.v_free_count vm.stats.vm.v_wire_count
	zpool list 2>/dev/null || :
	printf '\nVirtual machines\n'
	ls /dev/vmm 2>/dev/null || :
	printf '\nWireless interfaces\n'
	ifconfig -g wlan 2>/dev/null || :
	printf '\nBluetooth controllers\n'
	hccontrol read_node_list 2>/dev/null || :
	;;
audio)
	wpctl status
	LC_ALL=C pactl info
	LC_ALL=C pactl info | grep -q 'Server Name: .*PipeWire' || fail 'the PulseAudio-compatible PipeWire server is unavailable'
	;;
audio-latency)
	[ "$#" -le 2 ] || usage
	if [ "$#" -eq 1 ]; then
		exec pw-metadata -n settings 0
	fi
	case "$2" in
	auto) quantum=0 ;;
	''|0*|*[!0-9]*) fail 'specify auto or a positive number of audio frames' ;;
	*) quantum=$2 ;;
	esac
	[ "$quantum" -le 2147483647 ] 2>/dev/null || fail 'audio quantum is out of range'
	exec pw-metadata -n settings 0 clock.force-quantum "$quantum"
	;;
graphics)
	vulkaninfo --summary
	;;
devices)
	pciconf -lv
	usbconfig list 2>/dev/null || :
	sysctl -a 2>/dev/null | awk '/^dev\.ppt\.[0-9]+\.(vm|available|irq_cpu):/'
	;;
vm-cache)
	[ "$#" -eq 1 ] || usage
	[ -x /usr/local/sbin/vmcache ] || fail 'install the bhyve vmcache example'
	exec /usr/local/sbin/vmcache status
	;;
radios)
	wifi_status
	printf '\nBluetooth controllers\n'
	hccontrol read_node_list 2>/dev/null || :
	printf '\nUSB serial radios\n'
	find /dev -maxdepth 1 -name 'cuaU*' -type c 2>/dev/null |
	    awk '/^\/dev\/cuaU[0-9]+$/'
	printf '\nCommunications tools\n'
	for tool in meshcore-cli desktop-meshtastic rnsd rnstatus wireshark; do
		command -v "$tool" || :
	done
	;;
wifi)
	case "${2:-status}" in
	status)
		[ "$#" -le 2 ] || usage
		wifi_status
		;;
	scan|reconnect)
		[ "$#" -eq 3 ] || usage
		root_required
		ifconfig -g wlan | grep -Fxq "$3" || fail 'select a current wireless interface'
		if [ "$2" = scan ]; then
			exec ifconfig -v "$3" scan
		fi
		exec wpa_cli -i "$3" reassociate
		;;
	*) usage ;;
	esac
	;;
ble-scan)
	[ "$#" -ge 2 ] && [ "$#" -le 3 ] || usage
	root_required
	case "${3:-legacy}" in
	legacy) set -- "$2" ;;
	extended) set -- "$2" -E ;;
	coded) set -- "$2" -E -c ;;
	*) usage ;;
	esac
	node=$1
	shift
	hccontrol -n "$node" le_enable enable
	exec hccontrol -n "$node" le_scan -v -n 0 -t 10 "$@"
	;;
updates|upgrade)
	root_required
	pkg update
	# Explicitly target ports packages, retaining the source-built base system.
	packages=$(pkg query -a '%n' | awk '!/^FreeBSD-/ { print }')
	[ -n "$packages" ] || fail 'no ports packages are installed'
	set -- "$1" $packages
	if [ "$1" = updates ]; then
		shift
		pkg upgrade -n "$@"
	else
		shift
		if bectl check >/dev/null 2>&1; then
			be="desktop-update-$(date +%Y%m%d-%H%M%S)"
			bectl create "$be" || fail 'could not create the update boot environment'
			printf 'Created boot environment %s\n' "$be"
		fi
		pkg upgrade "$@"
	fi
	;;
sleep)
	root_required
	check_sleep
	exec /usr/sbin/zzz
	;;
hibernate)
	root_required
	check_sleep
	case " $(sysctl -n kern.power.supported_stype) " in
	*' fw_hibernate '*) exec /usr/sbin/acpiconf -s 4 ;;
	*) fail 'firmware hibernation is unavailable on this system' ;;
	esac
	;;
vm|vm-start)
	[ "$#" -eq 2 ] || usage
	root_required
	case "$2" in
	''|.|..|-*|*[!a-zA-Z0-9_.-]*) fail 'invalid VM profile name' ;;
	esac
	profile="/etc/bhyve/$2.profile"
	[ -r "$profile" ] || fail "configure $profile using /usr/share/examples/bhyve/README.profile"
	if [ "$1" = vm ]; then
		exec /usr/local/sbin/vmprofile run "$profile"
	fi
	# A supervisor PID file prevents multiple automatic launches of the same
	# profile. The runner still enforces exclusive PCI ownership and recovery.
	install -d -m 0700 /var/run/freebsd-desktop-vms /var/log/freebsd-desktop-vms
	status=0
	/usr/sbin/daemon -f -P "/var/run/freebsd-desktop-vms/$2.pid" \
	    -o "/var/log/freebsd-desktop-vms/$2.log" \
	    /usr/local/sbin/vmprofile run "$profile" || status=$?
	# daemon(8) reports an already locked PID file with exit status 3.
	[ "$status" -ne 3 ] || exit 0
	exit "$status"
	;;
*) usage ;;
esac
