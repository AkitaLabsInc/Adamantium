#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Sourced by SDDM's Xsession. Keep changes local to a Plasma X11 login.
# The LTS agent faults in XSMP teardown. Start the same agent outside
# XSMP and let Plasma's post-logout hook terminate it instead.

if [ "${1:-}" = /usr/local/bin/startplasma-x11 ] &&
    [ "${XDG_SESSION_TYPE:-}" = x11 ] && [ "$(id -u)" -gt 0 ]; then
	_freebsd_xdg=/usr/local/share/freebsd-desktop/xdg
	_freebsd_agent=polkit-kde-authentication-agent-1.desktop
	_freebsd_config=${XDG_CONFIG_HOME:-$HOME/.config}
	if [ ! -e "$_freebsd_config/autostart/$_freebsd_agent" ] &&
	    [ ! -L "$_freebsd_config/autostart/$_freebsd_agent" ] &&
	    [ -x "$_freebsd_xdg/plasma-workspace/shutdown/freebsd-agent.sh" ] &&
	    [ -r "$_freebsd_xdg/autostart/$_freebsd_agent" ] &&
	    cmp -s "/usr/local/etc/xdg/autostart/$_freebsd_agent" \
	    "$_freebsd_xdg/agent.original"; then
		# Respect explicit system and site overrides earlier in the search path.
		if (
			IFS=:
			set -f
			for dir in ${XDG_CONFIG_DIRS:-/usr/local/etc/xdg:/etc/xdg}; do
				[ "$dir" != "$_freebsd_xdg" ] || exit 1
				[ "$dir" != /usr/local/etc/xdg ] || exit 0
				[ ! -e "$dir/autostart/$_freebsd_agent" ] || exit 1
			done
			exit 1
		); then
			export XDG_CONFIG_DIRS="$_freebsd_xdg:${XDG_CONFIG_DIRS:-/usr/local/etc/xdg:/etc/xdg}"
		fi
	fi
	unset _freebsd_xdg _freebsd_agent _freebsd_config
fi
