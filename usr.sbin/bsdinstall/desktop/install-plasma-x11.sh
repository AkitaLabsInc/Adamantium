#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Also usable on an existing Plasma LTS workstation without reinstalling KDE.
set -eu
PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
export PATH
umask 022

if [ "$(uname -s)" != FreeBSD ] || [ "$(id -u)" != 0 ]; then
	echo 'Run as root on Adamantium.' >&2
	exit 1
fi

if [ "$#" = 1 ] && [ "$1" = --installed ]; then
	/usr/local/sbin/pkg info -e plasma6lts-polkit-kde-agent-1 || {
		echo 'The Plasma LTS authorization agent is required.' >&2
		exit 1
	}
	localbase=/usr/local
elif [ "$#" = 2 ] && [ "$1" = --root ] && [ "${2#/}" != "$2" ]; then
	# setup.sh has already chosen the LTS package set for this root.
	localbase="${2%/}/usr/local"
else
	echo 'usage: install-plasma-x11.sh --installed | --root /target' >&2
	exit 1
fi
assets=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

# Keep the package's desktop entry intact. The session hook checks for
# package or administrator changes before selecting the private copy.
agent=polkit-kde-authentication-agent-1
entry="$localbase/etc/xdg/autostart/$agent.desktop"
if [ -f "$entry" ] &&
    grep -Fxq "Exec=/usr/local/lib/libexec/$agent" "$entry"; then
	xdg="$localbase/share/freebsd-desktop/xdg"
	xinit="$localbase/etc/X11/xinit/xinitrc.d"
	install -d -m 0755 "$xdg/autostart" "$xdg/plasma-workspace/shutdown" "$xinit"
	install -m 0444 "$entry" "$xdg/agent.original"
	candidate=$(mktemp "$xdg/autostart/.agent.XXXXXXXX")
	sed 's|^Exec=|Exec=/usr/bin/env -u SESSION_MANAGER |' "$entry" > "$candidate"
	chmod 0444 "$candidate"
	mv -f "$candidate" "$xdg/autostart/$agent.desktop"
	install -m 0555 "$assets/plasma-agent-stop.sh" \
	    "$xdg/plasma-workspace/shutdown/freebsd-agent.sh"
	install -m 0555 "$assets/plasma-x11.sh" "$xinit/95-freebsd-plasma.sh"
else
	echo 'No matching Plasma LTS authorization agent entry. Skipping the X11 workaround.' >&2
	[ "$1" != --installed ] || exit 1
fi
