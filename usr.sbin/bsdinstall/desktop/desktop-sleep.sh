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
wake_lock=/var/run/freebsd-desktop-wake.lock
device_state=/var/run/freebsd-desktop-devices-before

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
	local reason
	if reason=$(
		{
			umask 077
			exec 7> "$wake_lock" && lockf -t 0 7 && desktop_suspend_locked
		} 2>&1
	); then
		return 0
	fi
	logger -t desktop_sleep "$reason"
	if [ -n "${RC_SUSPEND_VETO:-}" ]; then
		printf '%s\n' "${reason:-Desktop wake recovery is still active}" > "$RC_SUSPEND_VETO"
	else
		/usr/sbin/acpiconf -k 16
	fi
	return 1
}

desktop_suspend_locked()
{
	local iface reason node identity
	if ! reason=$(/usr/local/libexec/freebsd-desktop/vmsleep.py preflight 2>&1); then
		printf '%s\n' "$reason" >&2
		return 1
	fi
	umask 077
	# Record devices that are awake before this transition. Recovery must
	# leave explicitly suspended devices and changed hardware alone.
	devinfo -v | sed -e 's/^[[:space:]]*//' -e '/ (suspended)$/d' \
	    -e '/ (disabled)$/d' > "$device_state"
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
	capture before || :
	return 0
}

desktop_resume()
{
	# Driver recovery and guest restart can take time after the kernel has
	# resumed. Do not delay other rc.resume services.
	install -d -m 0700 "$sleep_log" || return 1
	/usr/sbin/daemon -f -o "$sleep_log/vm-resume.log" \
	    /usr/local/etc/rc.d/desktop_sleep recover
}

desktop_recover()
(
	umask 077
	exec 7> "$wake_lock" && lockf -t 0 7 && desktop_recover_locked
)

recover_devices()
{
	local pass pending line identity dev
	[ -f "$device_state" ] || return 0
	for pass in 1 2 3; do
		pending=$(devinfo -s -v 2>/dev/null) || return 1
		[ -n "$pending" ] || break
		printf '%s\n' "$pending" | while IFS= read -r line; do
			identity=${line% (suspended)}
			dev=${identity%% *}
			[ -n "$dev" ] && grep -Fxq -- "$identity" "$device_state" || continue
			# A successful parent resume may already have resumed children.
			devinfo -s -v | grep -Fxq -- "$line" || continue
			if timeout -k 2 12 devctl resume "$dev"; then
				logger -t desktop_sleep "Resumed $dev on attempt $pass"
			else
				logger -t desktop_sleep "Resume $dev failed on attempt $pass"
			fi
		done
		[ "$pass" -eq 3 ] || sleep "$pass"
	done
	# A failed scan truncates the redirect before devinfo runs. Do not treat
	# that empty file as proof that every suspended device has resumed.
	if ! devinfo -s -v > "$sleep_log/pending.devices"; then
		rm -f "$sleep_log/pending.devices"
		return 1
	fi
	# Keep the pre-sleep inventory available for a subsequent explicit retry.
	[ -s "$sleep_log/pending.devices" ] || rm -f "$device_state"
}

desktop_recover_locked()
{
	local iface status delay node identity current dev result
	capture after
	recover_devices || logger -t desktop_sleep 'Unable to enumerate suspended devices'
	if [ -f "$wifi_state" ]; then
		: > "$wifi_state.next"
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
			[ "$result" = associated ] || printf '%s\n' "$iface" >> "$wifi_state.next"
		done < "$wifi_state"
		mv -f "$wifi_state.next" "$wifi_state"
		[ -s "$wifi_state" ] || rm -f "$wifi_state"
	fi
	if [ -f "$bluetooth_state" ]; then
		: > "$bluetooth_state.next"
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
			[ "$result" = ready ] || printf '%s\t%s\n' "$node" "$identity" >> "$bluetooth_state.next"
		done < "$bluetooth_state"
		mv -f "$bluetooth_state.next" "$bluetooth_state"
		[ -s "$bluetooth_state" ] || rm -f "$bluetooth_state"
	fi
	{
		printf '%s ' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
		sysctl -i hw.acpi.sleep_successes hw.acpi.sleep_failures hw.acpi.sleep_bounces \
		    hw.acpi.resume_pending hw.acpi.resume_incomplete |
		    tr '\n' ' '
		printf '\n'
	} >> "$sleep_log/history.log"
	/usr/local/libexec/freebsd-desktop/vmsleep.py resume
}

load_rc_config "$name"
: ${desktop_sleep_enable:=NO}
run_rc_command "$1"
