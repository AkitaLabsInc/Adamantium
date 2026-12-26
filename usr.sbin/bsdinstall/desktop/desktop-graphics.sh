#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# PROVIDE: desktop_graphics
# REQUIRE: LOGIN devd kld
# BEFORE: sddm
# KEYWORD: nojail

. /etc/rc.subr

name=desktop_graphics
rcvar=desktop_graphics_enable
start_cmd=desktop_graphics_start
stop_cmd=:

framebuffer_config()
{
	cat <<EOF
# Managed by desktop_graphics.
Section "Device"
	Identifier "Firmware framebuffer"
	Driver "$1"
EndSection
EOF
}

desktop_graphics_start()
{
	# Restore kernel console notices after our automatic graphical boot only.
	if [ "$(/bin/kenv -q adamantium_splash_active)" = YES ]; then
		/sbin/sysctl -q kern.consmute=0 >/dev/null
	fi
	local dir=/usr/local/etc/X11/xorg.conf.d
	local config file node driver temporary
	config="$dir/90-freebsd-desktop-framebuffer.conf"

	# Only remove our unmodified fallback. A configured DRM or NVIDIA
	# device can appear on a subsequent boot after installing its driver.
	if [ -e "$config" ] || [ -L "$config" ]; then
		[ -f "$config" ] && [ ! -L "$config" ] || return 0
		if framebuffer_config scfb | cmp -s "$config" - ||
		    framebuffer_config vesa | cmp -s "$config" -; then
			/bin/rm "$config" || return 1
		else
			return 0
		fi
	fi
	for node in /dev/dri/card* /dev/nvidia[0-9]*; do
		[ ! -c "$node" ] || return 0
	done

	# Leave explicitly configured graphics devices and screens alone.
	for file in /etc/X11/xorg.conf /usr/local/etc/X11/xorg.conf \
	    /etc/X11/xorg.conf.d/*.conf "$dir"/*.conf; do
		[ -f "$file" ] || continue
		if grep -Eiq '^[[:space:]]*Section[[:space:]]+"(Device|Screen|ServerLayout)"' "$file"; then
			return 0
		fi
	done

	# Xorg can probe both modesetting and the firmware framebuffer when
	# no DRM device exists, leaving an unusable screen. Select one driver.
	driver=scfb
	if [ "$(sysctl -n machdep.bootmethod 2>/dev/null)" = BIOS ]; then
		driver=vesa
	fi
	install -d -m 0755 "$dir" || return 1
	temporary=$(mktemp "$dir/.desktop-graphics.XXXXXX") || return 1
	if framebuffer_config "$driver" > "$temporary" &&
	    chmod 0644 "$temporary" && mv -f "$temporary" "$config"; then
		return 0
	fi
	/bin/rm "$temporary"
	return 1
}

load_rc_config "$name"
run_rc_command "$1"
