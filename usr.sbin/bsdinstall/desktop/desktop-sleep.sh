#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# PROVIDE: desktop_sleep
# REQUIRE: devd
# KEYWORD: nojail suspend resume

. /etc/rc.subr

name=desktop_sleep
rcvar=desktop_sleep_enable
start_cmd=:
stop_cmd=:
extra_commands="suspend resume recover"
suspend_cmd=desktop_suspend
resume_cmd=desktop_resume
recover_cmd=desktop_recover

sleep_log=/var/log/freebsd-desktop-sleep
wifi_state=/var/run/freebsd-desktop-wifi-before
bluetooth_state=/var/run/freebsd-desktop-bluetooth-before

bluetooth_identity()
{
	local unit
	unit=${1#ubt}
	unit=${unit%hci}
	case "$unit" in ''|*[!0-9]*) return 1 ;; esac
	sysctl -n "dev.ubt.$unit.%pnpinfo" "dev.ubt.$unit.%location" 2>/dev/null |
	    tr '\n' ' '
}

capture()
{
	local phase="$1" tmp
	umask 077
	install -d -m 0700 "$sleep_log" || return 1
	tmp=$(mktemp "$sleep_log/$phase.XXXXXX") || return 1
	{
		date -u
		sysctl kern.power hw.acpi 2>&1
		pciconf -l
		ifconfig -a
		if [ "$phase" = after ]; then
			devinfo -v
			timeout 2 usbconfig list
		fi
		dmesg -a | tail -120
	} > "$tmp" 2>&1
	mv -f "$tmp" "$sleep_log/$phase.log"
	{
		pciconf -l
		timeout 2 usbconfig list
		ifconfig -g wlan
		timeout 2 hccontrol read_node_list
	} > "$sleep_log/$phase.devices" 2>/dev/null
}

desktop_suspend()
{
	local iface reason node identity
	if ! reason=$(/usr/local/libexec/freebsd-desktop/vmsleep.py preflight 2>&1); then
		logger -t desktop_sleep "$reason"
		if [ -n "${RC_SUSPEND_VETO:-}" ]; then
			printf '%s\n' "$reason" > "$RC_SUSPEND_VETO"
		else
			/usr/sbin/acpiconf -k 16
		fi
		return 1
	fi
	umask 077
	: > "$wifi_state"
	for iface in $(ifconfig -g wlan 2>/dev/null); do
		if timeout 1 wpa_cli -i "$iface" status 2>/dev/null | grep -qx 'wpa_state=COMPLETED'; then
			printf '%s\n' "$iface" >> "$wifi_state"
		fi
	done
	: > "$bluetooth_state"
	for node in $(timeout 2 hccontrol read_node_list 2>/dev/null |
	    awk 'NR > 1 && $1 ~ /^ubt[0-9]+hci$/ { print $1 }'); do
		identity=$(bluetooth_identity "$node")
		[ -n "$identity" ] && printf '%s\t%s\n' "$node" "$identity" >> "$bluetooth_state"
	done
	capture before
}

desktop_resume()
{
	# Driver recovery and guest restart can take time after the kernel has
	# resumed. Do not delay other rc.resume services.
	/usr/sbin/daemon -f -o "$sleep_log/vm-resume.log" \
	    /usr/local/etc/rc.d/desktop_sleep recover
}

desktop_recover()
{
	local iface status delay node identity current dev result
	capture after
	if [ -f "$wifi_state" ]; then
		while IFS= read -r iface; do
			[ -n "$iface" ] || continue
			result=failed
			for delay in 1 2 4 8; do
				status=$(timeout 2 wpa_cli -i "$iface" status 2>/dev/null)
				if printf '%s\n' "$status" | grep -qx 'wpa_state=COMPLETED'; then
					result=associated
					break
				fi
				# wifi recover leaves an active handshake alone and
				# recreates a missing configured interface if needed.
				timeout 10 /usr/local/sbin/desktopctl wifi recover "$iface" >/dev/null 2>&1 || :
				sleep "$delay"
			done
			if timeout 2 wpa_cli -i "$iface" status 2>/dev/null | grep -qx 'wpa_state=COMPLETED'; then
				result=associated
			fi
			logger -t desktop_sleep "Wi-Fi $iface: $result"
		done < "$wifi_state"
		rm -f "$wifi_state"
	fi
	if [ -f "$bluetooth_state" ]; then
		while IFS="$(printf '\t')" read -r node identity; do
			[ -n "$node" ] && [ -n "$identity" ] || continue
			dev=${node%hci}
			result=failed
			for delay in 1 2 4; do
				current=$(bluetooth_identity "$node")
				if [ -n "$current" ] && [ "$current" = "$identity" ]; then
					if timeout 2 hccontrol -n "$node" read_local_version_information >/dev/null 2>&1; then
						result=ready
						break
					fi
					if ngctl info "$dev:" >/dev/null 2>&1; then
						timeout 12 service bluetooth restart "$dev" >/dev/null 2>&1 || :
					fi
				fi
				sleep "$delay"
			done
			if [ "$(bluetooth_identity "$node")" = "$identity" ] &&
			    timeout 2 hccontrol -n "$node" read_local_version_information >/dev/null 2>&1; then
				result=ready
			fi
			logger -t desktop_sleep "Bluetooth $node: $result"
		done < "$bluetooth_state"
		rm -f "$bluetooth_state"
	fi
	{
		printf '%s ' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
		sysctl -i hw.acpi.sleep_successes hw.acpi.sleep_failures hw.acpi.sleep_bounces |
		    tr '\n' ' '
		printf '\n'
	} >> "$sleep_log/history.log"
	/usr/local/libexec/freebsd-desktop/vmsleep.py resume
}

load_rc_config "$name"
: ${desktop_sleep_enable:=NO}
run_rc_command "$1"
