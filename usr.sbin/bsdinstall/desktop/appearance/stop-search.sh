#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# On X11, let KRunner release its scene graph while the display still exists.
# Only address the current owner. A well-known name could start a new process.
[ "${XDG_SESSION_TYPE:-}" = x11 ] && [ -n "${DBUS_SESSION_BUS_ADDRESS:-}" ] || exit 0
owner=$(/usr/local/bin/dbus-send --session --print-reply=literal --reply-timeout=500 \
    --dest=org.freedesktop.DBus /org/freedesktop/DBus \
    org.freedesktop.DBus.GetNameOwner string:org.kde.krunner 2>/dev/null) || exit 0
owner=${owner##* }
case "$owner" in
:*) /usr/bin/timeout 2 /usr/local/bin/kquitapp6 --service "$owner" krunner || : ;;
esac
