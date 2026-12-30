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

# On X11 the desktop can appear while both saved panels stay on screen -1.
# Give the shell time to attach them. Only ask the original D-Bus owner to
# reload, once, after observing the same stranded pair twice.
check_panel_startup()
{
	local script attempt owner reply first
	script=/usr/local/share/adamantium/panel-state.js
	[ -r "$script" ] || return
	for attempt in $(jot 15); do
		owner=$(dbus-send --session --print-reply=literal --reply-timeout=1000 \
		    --dest=org.freedesktop.DBus /org/freedesktop/DBus \
		    org.freedesktop.DBus.GetNameOwner string:org.kde.plasmashell \
		    2>/dev/null | tr -d '[:space:]')
		case "$owner" in :*) break ;; esac
		sleep 1
	done
	case "$owner" in :*) ;; *) return ;; esac
	for attempt in 1 2; do
		sleep 6
		reply=$(dbus-send --session --print-reply=literal --reply-timeout=2500 \
		    --dest="$owner" /PlasmaShell org.kde.PlasmaShell.evaluateScript \
		    "string:$(cat "$script")") || return
		case "$reply" in *"unassigned "*) ;; *) return ;; esac
		if [ "$attempt" = 1 ]; then
			first=$reply
		fi
	done
	[ "$first" = "$reply" ] || return
	printf '\nReloading Plasma shell %s after two unassigned panel checks\n' "$owner"
	dbus-send --session --print-reply=literal --reply-timeout=5000 \
	    --dest="$owner" /PlasmaShell org.kde.PlasmaShell.refreshCurrentShell
}

# Removing applets in a Plasma startup update can leave the dock invisible
# until the next login. Wait for this session's shell to finish loading.
migrate_topbar()
{
	local attempt names script migrate
	script=/usr/local/share/adamantium/topbar-launchers.js
	[ -r "$script" ] || return
	migrate=$(cat "$script") || return
	if [ -e "$state/topbar-initialized" ]; then
		migrate="var adamantiumTopbarMigrationOnly = true; $migrate"
	fi
	for attempt in $(jot 45); do
		names=$(dbus-send --session --print-reply --reply-timeout=1000 \
		    --dest=org.freedesktop.DBus /org/freedesktop/DBus \
		    org.freedesktop.DBus.ListNames) || return
		case "$names" in
		*'"org.kde.PlasmaLoading"'*|*'"org.kde.KSplash"'*) ;;
		*'"org.kde.plasmashell"'*)
			# The splash can close before the first dock frame is visible.
			sleep 5
			dbus-send --session --print-reply=literal --reply-timeout=5000 \
			    --dest=org.kde.plasmashell /PlasmaShell \
			    org.kde.PlasmaShell.evaluateScript "string:$migrate" &&
			    touch "$state/topbar-initialized-v2"
			return
			;;
		esac
		sleep 1
	done
}

# Seed only a new Falkon profile. Leave QupZilla migration to Falkon.
browser_home=/usr/local/share/adamantium/start.html
if [ -x /usr/local/bin/falkon ] && [ -r "$browser_home" ] &&
    [ ! -e "$config/qupzilla" ] && [ ! -L "$config/qupzilla" ] &&
    [ ! -e "$config/falkon" ] && [ ! -L "$config/falkon" ] &&
    mkdir "$config/falkon" && mkdir -p "$config/falkon/profiles/default"; then
	(set -C
	cat > "$config/falkon/profiles/default/settings.ini" <<EOF
[Web-URL-Settings]
homepage=file://$browser_home
newTabUrl=file://$browser_home
afterLaunch=1
EOF
	)
fi

# Keep Falkon's normal extension defaults. Only extend an Adamantium profile
# that has never saved its own extension preferences. Disabling the
# extension in Falkon writes AllowedPlugins and survives future logins.
profile="$config/falkon/profiles/default"
settings="$profile/settings.ini"
if [ -f /usr/local/share/falkon/plugins/adamantiumstart/main.qml ] &&
    [ ! -L "$config/falkon" ] && [ ! -L "$config/falkon/profiles" ] &&
    [ ! -L "$profile" ] && [ -f "$settings" ] && [ ! -L "$settings" ] &&
    grep -Fqx "homepage=file://$browser_home" "$settings" &&
    grep -Fqx "newTabUrl=file://$browser_home" "$settings" &&
    ! grep -Eq '^\[Plugin-Settings\]|^AllowedPlugins=' "$settings" &&
    ! pgrep -U "$(id -u)" -x falkon >/dev/null; then
	plugins=internal:adblock
	if [ "${KDE_FULL_SESSION:-}" = true ] || grep -Fqx 'Backend=KWallet' "$settings"; then
		plugins="$plugins, lib:KDEFrameworksIntegration.so"
	fi
	cat >> "$settings" <<EOF

[Plugin-Settings]
AllowedPlugins=$plugins, qml:adamantiumstart
EOF
fi

# The first-login theme applies to accounts whose theme is still unset.
case "${XDG_CURRENT_DESKTOP:-}" in
*KDE*)
	if [ ! -e "$state/theme-initialized" ]; then
		if ! grep -Eqs '^(ColorScheme|LookAndFeelPackage)=' \
		    "$config/kdeglobals" "$config/kdedefaults/kdeglobals"; then
			mkdir -p "$config/kdedefaults" &&
			    plasma-apply-lookandfeel -a org.adamantium.desktop.original >> "$state/session.log" 2>&1 &&
			    touch "$state/theme-initialized"
		else
			touch "$state/theme-initialized"
		fi
	fi
	if [ ! -e "$state/topbar-initialized-v2" ]; then
		migrate_topbar >> "$state/session.log" 2>&1 &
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

case "${XDG_CURRENT_DESKTOP:-}:${XDG_SESSION_TYPE:-}" in
*KDE*:x11) check_panel_startup 9>&- >> "$state/session.log" 2>&1 & ;;
esac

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
