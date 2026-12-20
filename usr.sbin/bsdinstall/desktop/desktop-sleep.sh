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
extra_commands="suspend resume"
suspend_cmd=desktop_suspend
resume_cmd=desktop_resume

sleep_log=/var/log/freebsd-desktop-sleep
wifi_state=/var/run/freebsd-desktop-wifi-before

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
}

desktop_suspend()
{
	local iface
	umask 077
	: > "$wifi_state"
	for iface in $(ifconfig -g wlan 2>/dev/null); do
		if timeout 1 wpa_cli -i "$iface" status 2>/dev/null | grep -qx 'wpa_state=COMPLETED'; then
			printf '%s\n' "$iface" >> "$wifi_state"
		fi
	done
	capture before
}

desktop_resume()
{
	local iface status
	if [ -f "$wifi_state" ]; then
		while IFS= read -r iface; do
			[ -n "$iface" ] || continue
			status=$(timeout 2 wpa_cli -i "$iface" status 2>/dev/null)
			# Leave an association or handshake in progress to the supplicant.
			# The recovery path also handles a missing cloned wlan interface.
			if ! printf '%s\n' "$status" | grep -Eq '^wpa_state=(COMPLETED|SCANNING|ASSOCIATING|ASSOCIATED|4WAY_HANDSHAKE|GROUP_HANDSHAKE)$'; then
				if /usr/local/sbin/desktopctl wifi recover "$iface" >/dev/null 2>&1; then
					logger -t desktop_sleep "Requested Wi-Fi recovery on $iface"
				else
					logger -t desktop_sleep "Wi-Fi recovery failed on $iface"
				fi
			fi
		done < "$wifi_state"
		rm -f "$wifi_state"
	fi
	capture after
}

load_rc_config "$name"
: ${desktop_sleep_enable:=NO}
run_rc_command "$1"
