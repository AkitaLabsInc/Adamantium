# SPDX-License-Identifier: BSD-2-Clause
# KInfoCenter ships its own distribution identity. Keep the vendor file intact.
case ":${XDG_CONFIG_DIRS:-}:" in
*:/usr/local/share/adamantium/xdg:*) ;;
*) export XDG_CONFIG_DIRS="/usr/local/share/adamantium/xdg:${XDG_CONFIG_DIRS:-/usr/local/etc/xdg:/etc/xdg}" ;;
esac

# Use the Workstation launchers ahead of the packaged Discover entries.
case ":${XDG_DATA_DIRS:-}:" in
*:/usr/local/share/adamantium:*) ;;
*) export XDG_DATA_DIRS="/usr/local/share/adamantium:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}" ;;
esac

# The X11 firmware framebuffer has no hardware refresh clock. Avoid the GL
# window-thumbnail path on this display. Respect an explicit Qt backend.
if [ "${XDG_SESSION_TYPE:-}" = x11 ] &&
    [ -z "${QT_QUICK_BACKEND+x}" ] && [ -z "${KDEWM+x}" ] &&
    [ -x /usr/local/bin/kwin_x11 ] &&
    [ -x /usr/local/libexec/freebsd-desktop/kwin-framebuffer ] &&
    grep -qs 'Identifier "Firmware framebuffer"' /usr/local/etc/X11/xorg.conf.d/90-freebsd-desktop-framebuffer.conf; then
    export KDEWM=/usr/local/libexec/freebsd-desktop/kwin-framebuffer
fi
