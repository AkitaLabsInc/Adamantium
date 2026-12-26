# SPDX-License-Identifier: BSD-2-Clause
# KInfoCenter ships its own distribution identity. Keep the vendor file intact.
case ":${XDG_CONFIG_DIRS:-}:" in
*:/usr/local/share/adamantium/xdg:*) ;;
*) export XDG_CONFIG_DIRS="/usr/local/share/adamantium/xdg:${XDG_CONFIG_DIRS:-/usr/local/etc/xdg:/etc/xdg}" ;;
esac
