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
	[ "$(uname -s)" = FreeBSD ] || fail 'requires Adamantium'
}

desktop_help()
{
	cat <<'GUIDE'
Adamantium Workstation and Core · Akita Labs Inc.
Usage: desktopctl COMMAND [ARGUMENTS]

Host       status | status-json | workstation-json | hardware-json | vulkan-json
           devices | radios | graphics | workloads | vm-cache
Sound      audio | audio-devices | audio-stats | audio-latency [auto|FRAMES]
Wi-Fi      wifi status
           wifi {capabilities|nearby|saved|scan|scan6|access-points} INTERFACE
           wifi {join|connect|forget|roam|reconnect|recover} INTERFACE
Bluetooth  ble-status NODE | ble-link NODE HANDLE
           ble-scan NODE [auto|legacy|extended|coded [INTERVAL WINDOW [duplicates]]]
Guests     vm PROFILE | vm-start PROFILE | vm-check PROFILE | vm-log PROFILE
           vm-stop NAME [graceful|force] | vm-recover NAME
           vm-agent NAME {ping|info|shutdown|reboot} | vm-pressure {check|preview|run}
           jail start NAME | jail stop NAME JID
Displays   monitor identify iicN | monitor VM {status|host|guest}
Power      sleep [--guests] | hibernate [--guests] | hibernate-storage [PROVIDER|off]
           hibernate-test {sector|image} | sleep-status | sleep-recover
           wake-report | wake-recover
Apps       updates (review) | upgrade (stage on ZFS)

Run session audio commands as the signed-in user. Use Workstation Settings
for interactive Wi-Fi profiles and pairing. Some actions require sudo.
Run adam update for system releases and adam apps --help for app updates.
Press F1 in Workstation Settings for the offline guide.
GUIDE
}

usage()
{
	desktop_help >&2
	exit 1
}

known_wlan()
{
	case "$1" in
	''|-*|*[!a-zA-Z0-9_.-]*) return 1 ;;
	esac
	if ifconfig -g wlan 2>/dev/null | grep -Fxq "$1"; then
		return 0
	fi
	sysrc -a 2>/dev/null | awk -v iface="$1" '
	    /^wlans_[a-zA-Z0-9_]+:/ {
	        sub(/^[^:]+:[[:space:]]*/, "");
	        for (i = 1; i <= NF; i++) if ($i == iface) found = 1;
	    }
	    END { exit !found }'
}

wifi_wait_pong()
{
	local iface="$1" attempt=1
	while [ "$attempt" -le 8 ]; do
		if [ "$(timeout 1 wpa_cli -i "$iface" ping 2>/dev/null)" = PONG ]; then
			return 0
		fi
		if [ "$attempt" -eq 8 ]; then
			return 1
		fi
		sleep 0.25
		attempt=$((attempt + 1))
	done
	return 1
}

wifi_ensure_supplicant()
{
	local iface="$1"
	if [ "$(timeout 1 wpa_cli -i "$iface" ping 2>/dev/null)" = PONG ]; then
		return 0
	fi
	if service wpa_supplicant onestatus "$iface" >/dev/null 2>&1; then
		if wifi_wait_pong "$iface"; then
			return 0
		fi
		service wpa_supplicant restart "$iface" 9>&- >/dev/null 2>&1 ||
		    return 1
	else
		service wpa_supplicant start "$iface" 9>&- >/dev/null 2>&1 ||
		    return 1
	fi
	wifi_wait_pong "$iface"
}

wifi_reconnect_request()
{
	local iface="$1" attempt=1 status
	while [ "$attempt" -le 3 ]; do
		if [ "$(timeout 5 wpa_cli -i "$iface" reconfigure 2>/dev/null)" = OK ]; then
			status=$(timeout 5 wpa_cli -i "$iface" reassociate 2>/dev/null) ||
			    status=
			if [ "$status" = OK ]; then
				printf '%s\n' "$status"
				return 0
			fi
		fi
		if [ "$attempt" -eq 3 ]; then
			return 1
		fi
		sleep 0.25
		attempt=$((attempt + 1))
	done
	return 1
}

wifi_recover()
{
	local iface="$1" status pass started=no
	known_wlan "$iface" || fail 'select a configured wireless interface'
	if ! ifconfig "$iface" >/dev/null 2>&1; then
		service netif start "$iface" 9>&- || fail "cannot recreate $iface"
		started=yes
	fi
	# Starting netif or waiting for a recovering supplicant can already
	# initiate association. Recheck before overriding a live handshake.
	for pass in before after; do
		status=$(timeout 2 wpa_cli -i "$iface" status 2>/dev/null) || status=
		if printf '%s\n' "$status" | grep -Eq '^wpa_state=(SCANNING|AUTHENTICATING|ASSOCIATING|ASSOCIATED|4WAY_HANDSHAKE|GROUP_HANDSHAKE|COMPLETED)$'; then
			return 0
		fi
		[ "$pass" = before ] || break
		if [ "$started" = no ] && ! printf '%s\n' "$status" | grep -q '^wpa_state='; then
			service netif start "$iface" 9>&- >/dev/null 2>&1 || :
		fi
		wifi_ensure_supplicant "$iface" ||
		    fail "cannot restore wpa_supplicant on $iface"
	done
	status=$(wifi_reconnect_request "$iface") ||
	    fail "cannot request reassociation on $iface"
	printf '%s\n' "$status"
}

wifi_reconnect()
{
	local iface="$1" status
	if ! ifconfig -g wlan 2>/dev/null | grep -Fxq "$iface"; then
		fail 'select a current wireless interface'
	fi
	wifi_ensure_supplicant "$iface" ||
	    fail "wpa_supplicant is not responding on $iface"
	status=$(wifi_reconnect_request "$iface") ||
	    fail "cannot request reassociation on $iface"
	printf '%s\n' "$status"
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

monitor_dispatch()
{
	local name="$1" action="$2" monitor="$3"
	if [ "$name" = identify ]; then
		case "$action" in
		iic[0-9]|iic[0-9][0-9]|iic[0-9][0-9][0-9]|\
		iic[0-9][0-9][0-9][0-9]|iic[0-9][0-9][0-9][0-9][0-9])
			exec "$monitor" "$name" "$action"
			;;
		esac
	fi
	case "$name" in
	''|*[!a-zA-Z0-9_.-]*) fail 'invalid VM name' ;;
	esac
	case "$name" in
	[a-zA-Z0-9]*) ;;
	*) fail 'invalid VM name' ;;
	esac
	[ "${#name}" -le 128 ] || fail 'invalid VM name'
	case "$action" in status|host|guest) ;; *) usage ;; esac
	exec "$monitor" "$name" "$action"
}

vm_stop_dispatch()
{
	local name="$1" mode="$2" vm="$3" vmprofile="$4" state_dir="$5" state
	case "$name" in
	''|.|..|-*|*[!a-zA-Z0-9_.-]*) fail 'invalid VM name' ;;
	esac
	case "$mode" in
	graceful|force) ;;
	*) fail 'stop mode must be graceful or force' ;;
	esac
	state="$state_dir/$name"
	if [ -f "$state" ] && [ ! -L "$state" ] && [ -x "$vm" ] &&
	    grep -Fxq 'manager=vm-bhyve' "$state"; then
		exec "$vm" desktop stop "$name" "$mode"
	fi
	exec "$vmprofile" stop "$name" "$mode"
}

case "${1:-}" in
status-json)
	[ "$#" -eq 1 ] || usage
	exec /usr/local/libexec/freebsd-desktop/hoststate
	;;
help|--help|-h)
	[ "$#" -eq 1 ] || usage
	desktop_help
	;;
workstation-json|hardware-json|vulkan-json)
	[ "$#" -eq 1 ] || usage
	exec /usr/local/libexec/freebsd-desktop/hoststate "--${1%-json}"
	;;
status)
	uname -KU
	sysctl kern.power.supported_stype kern.power.suspend kern.power.hibernate 2>/dev/null || :
	sysctl -i hw.hibernate.storage hw.hibernate.required_bytes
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
	[ "$#" -eq 1 ] || usage
	wpctl status
	info=$(LC_ALL=C pactl info)
	printf '%s\n' "$info"
	printf '%s\n' "$info" | grep -q 'Server Name: .*PipeWire' || fail 'the PulseAudio-compatible PipeWire server is unavailable'
	;;
audio-devices)
	[ "$#" -eq 1 ] || usage
	[ -r /dev/sndstat ] || fail 'the host sound device is unavailable'
	devices=$(cat /dev/sndstat)
	printf '%s\n' "$devices"
	sysctl -i hw.snd.default_unit hw.snd.latency hw.snd.latency_profile
	for unit in $(printf '%s\n' "$devices" | sed -n 's/^pcm\([0-9][0-9]*\):.*/\1/p'); do
		sysctl -i "dev.pcm.$unit.%parent" "dev.pcm.$unit.play.vchanrate" \
		    "dev.pcm.$unit.rec.vchanrate"
	done
	mixer -a
	;;
audio-stats)
	[ "$#" -eq 1 ] || usage
	pw-metadata -n settings 0
	pw-top -b -n 1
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
	if [ "$quantum" != 0 ]; then
		settings=$(pw-metadata -n settings 0)
		min=$(printf '%s\n' "$settings" | sed -n "s/.*key:'clock\.min-quantum' value:'\([0-9]*\)'.*/\1/p")
		max=$(printf '%s\n' "$settings" | sed -n "s/.*key:'clock\.max-quantum' value:'\([0-9]*\)'.*/\1/p")
		[ "$min" -gt 0 ] 2>/dev/null && [ "$max" -ge "$min" ] 2>/dev/null ||
		    fail 'cannot determine the current PipeWire quantum bounds'
		[ "$quantum" -ge "$min" ] 2>/dev/null && [ "$quantum" -le "$max" ] 2>/dev/null ||
		    fail "use $min to $max audio frames or auto"
	fi
	pw-metadata -n settings 0 clock.force-quantum "$quantum"
	pw-metadata -n settings 0 | grep -Fq "key:'clock.force-quantum' value:'$quantum'" ||
	    fail 'PipeWire did not retain the requested quantum'
	;;
graphics)
	vulkaninfo --summary
	sysctl -i hw.vmm.user_mem_mapping hw.vmm.remote_user_mem
	;;
devices)
	pciconf -lv
	usbconfig list 2>/dev/null || :
	sysctl -i dev.ppt 2>/dev/null | awk '/^dev\.ppt\.[0-9]+\.(vm|available|irq_cpu|reset_error|reset_method|needs_bus_reset):/'
	;;
vm-cache)
	[ "$#" -eq 1 ] || usage
	[ -x /usr/local/sbin/vmcache ] || fail 'install the bhyve vmcache example'
	exec /usr/local/sbin/vmcache status
	;;
workloads)
	root_required
	[ "$#" -eq 1 ] || usage
	exec /usr/local/libexec/freebsd-desktop/hostbroker.py status
	;;
vm-pressure)
	[ "$#" -eq 2 ] || usage
	case "$2" in check|preview|run) ;; *) usage ;; esac
	root_required
	exec /usr/local/libexec/freebsd-desktop/vmpressure.py "$2"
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
	nearby|saved|join|connect|forget|access-points|roam)
		[ "$#" -eq 3 ] || usage
		root_required
		exec /usr/local/libexec/freebsd-desktop/wifi-profiles "$2" "$3"
		;;
	status)
		[ "$#" -le 2 ] || usage
		wifi_status
		;;
	capabilities)
		[ "$#" -eq 3 ] || usage
		ifconfig -g wlan | grep -Fxq -- "$3" || fail 'select a current wireless interface'
		ifconfig -v "$3" list caps
		ifconfig -v "$3" list chan
		ifconfig -v "$3" list regdomain
		sysctl -i "compat.linuxkpi.80211.$3.radio_caps"
		for capability in modes key_mgmt; do
			printf '\nSupplicant %s\n' "$capability"
			timeout 3 wpa_cli -i "$3" get_capability "$capability" 2>/dev/null || :
		done
		;;
	reconnect|recover)
		[ "$#" -eq 3 ] || usage
		root_required
		# Serialize wake recovery and manual reconnection with a profile
		# trial. Never let a service inherit the profile lock.
		if [ -d /etc/desktop-wifi ]; then
			known_wlan "$3" || fail 'select a configured wireless interface'
			install -d -m 0700 /var/run/desktop-wifi
			exec 9> "/var/run/desktop-wifi/$3.lock"
			lockf -t 0 9 || fail "A Wi-Fi operation is running on $3."
		fi
		if [ "$2" = recover ]; then
			wifi_recover "$3"
		else
			wifi_reconnect "$3"
		fi
		;;
	scan|scan6)
		[ "$#" -eq 3 ] || usage
		root_required
		ifconfig -g wlan | grep -Fxq "$3" || fail 'select a current wireless interface'
		if [ "$2" = scan ] && [ "$(timeout 3 wpa_cli -i "$3" ping 2>/dev/null)" = PONG ]; then
			[ "$(timeout 45 wpa_cli -i "$3" scan_wait 30)" = OK ] ||
			    fail "scan did not complete on $3"
			exec timeout 5 wpa_cli -i "$3" scan_results
		fi
		exec ifconfig -v "$3" "$2"
		;;
	*) usage ;;
	esac
	;;
ble-status)
	[ "$#" -eq 2 ] || usage
	case "$2" in
	''|.|..|-*|*[!a-zA-Z0-9_.-]*) fail 'invalid Bluetooth controller name' ;;
	esac
	hccontrol -n "$2" read_local_version_information
	for command in le_read_local_supported_features le_read_all_local_supported_features \
	    le_read_supported_states le_read_maximum_data_length le_read_suggested_data_length; do
		printf '\n%s\n' "$command"
		hccontrol -n "$2" "$command" || :
	done
	printf '\nController ACL and ISO buffer sizes\n'
	hccontrol -n "$2" le_read_buffer_size -v 2 || hccontrol -n "$2" le_read_buffer_size
	;;
ble-link)
	[ "$#" -eq 3 ] || usage
	case "$2" in
	''|.|..|-*|*[!a-zA-Z0-9_.-]*) fail 'invalid Bluetooth controller name' ;;
	esac
	exec hccontrol -n "$2" le_link_info "$3"
	;;
ble-scan)
	case "$#" in 2|3|5|6) ;; *) usage ;; esac
	root_required
	case "${2:-}" in
	''|.|..|-*|*[!a-zA-Z0-9_.-]*) fail 'invalid Bluetooth controller name' ;;
	esac
	node=$2 mode=${3:-auto} interval=${4:-160} window=${5:-80}
	duplicates=${6:-}
	case "$mode" in
	auto) set -- -A ;;
	legacy) set -- ;;
	extended) set -- -E ;;
	coded) set -- -E -c ;;
	*) usage ;;
	esac
	case "$interval" in ''|*[!0-9]*) usage ;; esac
	case "$window" in ''|*[!0-9]*) usage ;; esac
	if [ "$mode" = legacy ]; then
		[ "$interval" -le 16384 ] || fail 'legacy LE scans require an interval of 4 to 16384'
	fi
	[ "$interval" -ge 4 ] && [ "$interval" -le 65535 ] &&
	    [ "$window" -ge 4 ] && [ "$window" -le "$interval" ] || usage
	case "$duplicates" in '' ) ;; duplicates) set -- "$@" -D ;; *) usage ;; esac
	install -d -m 0700 /var/run/freebsd-desktop-ble
	exec 9> "/var/run/freebsd-desktop-ble/$node.lock"
	lockf -t 0 9 || fail 'a managed scan is already running on this controller'
	hccontrol -n "$node" le_enable enable ||
	    fail "Could not enable LE events on $node. Check the Bluetooth controller."
	# The pairing dialog accepts addresses, including for devices that
	# already have a local Bluetooth hostname.
	exec hccontrol -N -n "$node" le_scan -v -n 0 -t 10 -i "$interval" -w "$window" "$@"
	;;
updates|upgrade)
	[ "$#" -eq 1 ] || usage
	root_required
	if [ "$1" = upgrade ]; then
		fs=$(mount -p | awk '$2 == "/" { print $3 }')
		case "$fs" in
		zfs) exec /usr/local/sbin/adamantiumctl update stage ;;
		ufs) fail 'managed upgrades require a ZFS boot environment. Use desktopctl updates to review packages.' ;;
		*) fail 'cannot identify a supported root filesystem' ;;
		esac
	fi
	exec /usr/local/bin/python3 -BI /usr/local/libexec/freebsd-desktop/packageguard.py preview
	;;
sleep|hibernate)
	root_required
	exec /usr/local/libexec/freebsd-desktop/vmsleep.py "$@"
	;;
hibernate-storage)
	[ "$#" -le 2 ] || usage
	if [ "$#" -eq 2 ]; then
		root_required
		provider=${2#/dev/}
		[ "$provider" != off ] || provider=
		sysctl "hw.hibernate.storage=$provider"
	fi
	exec sysctl -i hw.hibernate.enable hw.hibernate.storage hw.hibernate.storage_uuid hw.hibernate.storage_transport hw.hibernate.required_bytes hw.hibernate.polled_writer
	;;
hibernate-test)
	root_required
	[ "$#" -eq 2 ] || usage
	case "$2" in
	sector) mode=1 ;;
	image) mode=2 ;;
	*) usage ;;
	esac
	exec sysctl "hw.hibernate.polled_test=$mode"
	;;
sleep-status|sleep-recover)
	root_required
	[ "$#" -eq 1 ] || usage
	exec /usr/local/libexec/freebsd-desktop/vmsleep.py "${1#sleep-}"
	;;
wake-recover)
	root_required
	[ "$#" -eq 1 ] || usage
	exec service desktop_sleep recover
	;;
wake-report)
	root_required
	[ "$#" -eq 1 ] || usage
	sysctl -i hw.acpi.sleep_successes hw.acpi.sleep_failures hw.acpi.sleep_bounces \
	    hw.acpi.resume_pending hw.acpi.resume_incomplete \
	    hw.hibernate.dma_test_cycles hw.hibernate.dma_test_endpoints
	devinfo -s -v
	log=/var/log/freebsd-desktop-sleep
	if [ -r "$log/history.log" ]; then
		tail -n 30 "$log/history.log"
	fi
	if [ -r "$log/before.devices" ] && [ -r "$log/after.devices" ]; then
		diff -u "$log/before.devices" "$log/after.devices" || :
	fi
	;;
monitor)
	root_required
	[ "$#" -eq 3 ] || usage
	monitor_dispatch "$2" "$3" /usr/local/libexec/freebsd-desktop/monitor
	;;
jail)
	root_required
	case "${2:-}" in
	start) [ "$#" -eq 3 ] || usage ;;
	stop) [ "$#" -eq 4 ] || usage ;;
	*) usage ;;
	esac
	case "$3" in ''|[-.]*|*[!a-zA-Z0-9_.-]*) fail 'invalid jail name' ;; esac
	case "$3" in *[!0-9]*) ;; *) fail 'expected a named jail' ;; esac
	[ -f "/etc/jail.conf.d/$3.conf" ] || fail 'expected a standalone jail configuration'
	# Share the profile registry lock with vmprofile. Do not undo a
	# reservation during startup, suspend or PCI recovery.
	registry=/var/run/bhyve-profile
	mkdir -p "$registry"
	exec 9> "$registry/lock"
	lockf -t 10 9 || fail 'profile registry is busy'
	[ ! -e "$registry/sleep.guard" ] || fail 'host sleep in progress'
	set +f
	for file in "$registry/active/jails" "$registry"/guests/*/active/jails; do
		[ -f "$file" ] || continue
		if grep -Fxq "$3" "$file"; then
			fail 'a VM workspace has reserved this jail'
		fi
	done
	set -f
	if [ "$2" = start ]; then
		if jls -j "$3" jid 2>/dev/null; then exit 0; fi
		broker=/usr/local/libexec/freebsd-desktop/hostbroker.py
		if [ -e /etc/bhyve/workloads.json ]; then
			"$broker" jail "$3"
		fi
		service jail onestart "$3" 9>&-
		if [ -e /etc/bhyve/workloads.json ] && ! "$broker" bind "$3"; then
			service jail onestop "$3" 9>&- ||
			    fail 'CPU binding failed and jail needs manual recovery'
			fail 'could not apply jail resource policy'
		fi
		jls -j "$3" jid
	else
		case "$4" in ''|0|*[!0-9]*) fail 'expected a jail ID' ;; esac
		[ "$(jls -j "$3" jid)" = "$4" ] || fail 'the selected jail changed'
		service jail onestop "$3" 9>&-
		if jls -j "$3" jid >/dev/null 2>&1; then
			fail 'jail is still running'
		fi
	fi
	;;
vm-agent|vm-recover)
	root_required
	case "${2:-}" in
	''|.|..|-*|*[!a-zA-Z0-9_.-]*) fail 'invalid VM name' ;;
	esac
	manager_state="/var/run/bhyve-profile/vm-bhyve/$2"
	if [ -f "$manager_state" ] && [ -x /usr/local/sbin/vm ] &&
	    grep -Fxq 'manager=vm-bhyve' "$manager_state"; then
		if [ "$1" = vm-recover ]; then
			[ "$#" -eq 2 ] || usage
			exec /usr/local/sbin/vm desktop recover "$2"
		fi
		[ "$#" -eq 3 ] || usage
		case "$3" in ping|info|shutdown|reboot) ;; *) usage ;; esac
		exec /usr/local/sbin/vm desktop agent "$2" "$3"
	fi
	if [ "$1" = vm-recover ]; then
		[ "$#" -eq 2 ] || usage
		exec /usr/local/sbin/vmprofile recover "$2"
	fi
	[ "$#" -eq 3 ] || usage
	case "$3" in ping|info|shutdown|reboot) ;; *) usage ;; esac
	exec /usr/local/libexec/freebsd-desktop/vmagent.py "$2" "$3"
	;;
vm-stop)
	root_required
	case "$#" in 2|3) ;; *) usage ;; esac
	vm_stop_dispatch "$2" "${3:-graceful}" \
	    /usr/local/sbin/vm /usr/local/sbin/vmprofile \
	    /var/run/bhyve-profile/vm-bhyve
	;;
vm|vm-start|vm-check|vm-log)
	[ "$#" -eq 2 ] || usage
	root_required
	case "$2" in
	''|.|..|-*|*[!a-zA-Z0-9_.-]*) fail 'invalid VM profile name' ;;
	esac
	profile="/etc/bhyve/$2.profile"
	[ -r "$profile" ] || fail "configure $profile using /usr/share/examples/bhyve/README.profile"
	case "$1" in
	vm) exec /usr/local/sbin/vmprofile run "$profile" ;;
	vm-check) exec /usr/local/sbin/vmprofile check "$profile" ;;
	vm-log)
		log="/var/log/freebsd-desktop-vms/$2.log"
		[ -r "$log" ] || fail "no launch log for $2"
		exec tail -n 200 "$log"
		;;
	esac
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
