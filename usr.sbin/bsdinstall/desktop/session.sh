#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Invoked by the graphical user's XDG autostart session.
PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
export PATH
umask 077
uid=$(id -u)
[ "$uid" -ne 0 ] || exit 1
config=${XDG_CONFIG_HOME:-$HOME/.config}
state=${XDG_STATE_HOME:-$HOME/.local/state}/freebsd-desktop
mkdir -p "$state" || exit 1

# The first-login theme applies to accounts whose theme is still unset.
case "${XDG_CURRENT_DESKTOP:-}" in
*KDE*)
	if [ ! -e "$state/theme-initialized" ]; then
		if [ ! -r "$config/kdeglobals" ] ||
		    ! grep -Eq '^(ColorScheme|LookAndFeelPackage)=' "$config/kdeglobals"; then
			mkdir -p "$config/kdedefaults" &&
			    plasma-apply-lookandfeel -a org.kde.breezedark.desktop >> "$state/session.log" 2>&1 &&
			    touch "$state/theme-initialized"
		else
			touch "$state/theme-initialized"
		fi
	fi
	;;
esac

[ -n "${XDG_RUNTIME_DIR:-}" ] && [ -d "$XDG_RUNTIME_DIR" ] || {
	echo 'A user-owned XDG_RUNTIME_DIR is required for PipeWire' >> "$state/session.log"
	exit 1
}
runtime_identity=$(stat -f '%u:%Lp:%d:%i' "$XDG_RUNTIME_DIR") || exit 1
case "$runtime_identity" in
"$uid:700:"*) ;;
*) echo 'XDG_RUNTIME_DIR must be private and owned by the session user' >> "$state/session.log"; exit 1 ;;
esac

exec 9> "$XDG_RUNTIME_DIR/freebsd-desktop-audio.lock"
lockf -s -t 0 9 || exit 0

owned_pids=
child_alive()
{
	[ "$(ps -p "$1" -o ppid= 2>/dev/null | tr -d '[:space:]')" = "$$" ]
}

stop_audio()
{
	local pid
	for pid in $owned_pids; do
		child_alive "$pid" && kill "$pid" 2>/dev/null
	done
	owned_pids=
}

trap stop_audio EXIT
trap 'exit 0' HUP INT TERM

runtime_alive()
{
	[ "$(stat -f '%u:%Lp:%d:%i' "$XDG_RUNTIME_DIR" 2>/dev/null)" = "$runtime_identity" ]
}

pulse_ready()
{
	LC_ALL=C timeout 2 pactl info 2>/dev/null |
	    grep -q 'Server Name: .*PipeWire'
}

start_audio()
{
	local attempt=0
	if ! timeout 2 pw-cli info 0 >/dev/null 2>&1; then
		pipewire 9>&- >> "$state/pipewire.log" 2>&1 &
		owned_pids="$! $owned_pids"
	fi
	while ! timeout 1 pw-cli info 0 >/dev/null 2>&1; do
		attempt=$((attempt + 1))
		[ "$attempt" -lt 10 ] || return 1
		sleep 0.2
	done
	# The WirePlumber port installs a PipeWire context.exec configuration.
	# Start it explicitly only if it did not start with PipeWire.
	if ! pgrep -U "$uid" -x wireplumber >/dev/null; then
		sleep 1
		if ! pgrep -U "$uid" -x wireplumber >/dev/null; then
			wireplumber 9>&- >> "$state/wireplumber.log" 2>&1 &
			owned_pids="$! $owned_pids"
		fi
	fi
	if ! pulse_ready; then
		if timeout 2 pactl info >/dev/null 2>&1; then
			echo 'An existing PulseAudio server is using the session socket.' >> "$state/session.log"
			return 1
		fi
		pipewire-pulse 9>&- >> "$state/pipewire-pulse.log" 2>&1 &
		owned_pids="$! $owned_pids"
	fi
	attempt=0
	while ! pulse_ready; do
		attempt=$((attempt + 1))
		[ "$attempt" -lt 10 ] || return 1
		sleep 0.2
	done
}

# Keep the daemons owned by this launcher tied to the PAM runtime directory.
# Retry after an unexpected child exit and leave externally managed servers alone.
failures=0
while runtime_alive; do
	if start_audio; then
		failures=0
		[ -n "$owned_pids" ] || exit 0
		while runtime_alive; do
			for pid in $owned_pids; do
				child_alive "$pid" || break 2
			done
			sleep 5
		done
	else
		failures=$((failures + 1))
		printf 'Audio servers did not become ready (attempt %s)\n' "$failures" >> "$state/session.log"
	fi
	stop_audio
	[ "$failures" -lt 3 ] || exit 1
	sleep 2
done
