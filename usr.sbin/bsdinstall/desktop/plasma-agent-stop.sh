#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Plasma calls this after a confirmed logout. Identify the agent on this
# session bus only. A user can have more than one graphical login.
PATH=/bin:/usr/bin:/usr/local/bin
export PATH
uid=$(id -u) || exit 1
[ "$uid" != 0 ] && [ "${XDG_SESSION_TYPE:-}" = x11 ] &&
    [ -n "${DBUS_SESSION_BUS_ADDRESS:-}" ] || exit 0

agent=polkit-kde-authentication-agent-1
pid=$(timeout 2 dbus-send --session --print-reply \
    --dest=org.freedesktop.DBus /org/freedesktop/DBus \
    org.freedesktop.DBus.GetConnectionUnixProcessID "string:org.kde.$agent" \
    2>/dev/null | awk '$1 == "uint32" { print $2 }')
case "$pid" in ''|*[!0-9]*|0|1) exit 0 ;; esac

# The name may have changed hands. Never signal an arbitrary bus client.
[ "$(ps -p "$pid" -o uid= | tr -d ' ')" = "$uid" ] || exit 0
procstat -b "$pid" | awk -v pid="$pid" -v path="/usr/local/lib/libexec/$agent" '
    $1 == pid && $4 == path && NF == 4 { found = 1 }
    END { exit !found }' || exit 0
kill -TERM "$pid" 2>/dev/null || :
