# SPDX-License-Identifier: BSD-2-Clause
# Sourced by rc.subr for SDDM. Re-evaluate the display at every start.
adamantium_sddm_egl()
{
	local config vendor node
	config=/usr/local/etc/X11/xorg.conf.d/90-freebsd-desktop-framebuffer.conf
	vendor=/usr/local/share/glvnd/egl_vendor.d

	# NVIDIA 620 can fault in libnvidia-egl-gbm while Xorg initializes
	# software GLX. Restrict EGL discovery only for our firmware fallback.
	[ -r "$vendor/10_nvidia.json" ] && [ -r "$vendor/50_mesa.json" ] &&
	    [ ! -L "$config" ] && [ -f "$config" ] &&
	    grep -Fxq '# Managed by desktop_graphics.' "$config" &&
	    grep -Eq '^[[:space:]]*Driver "(scfb|vesa)"$' "$config" || return 0
	for node in /dev/dri/card* /dev/nvidia[0-9]*; do
		[ ! -c "$node" ] || return 0
	done
	# Keep local overrides, including those in a separate service env file.
	[ -z "${sddm_env_file:-}" ] && [ -z "${__EGL_VENDOR_LIBRARY_FILENAMES+x}" ] &&
	    [ -z "${__EGL_VENDOR_LIBRARY_DIRS+x}" ] || return 0
	case ${sddm_env:-} in
	*__EGL_VENDOR_LIBRARY_FILENAMES=*|*__EGL_VENDOR_LIBRARY_DIRS=*) return 0 ;;
	esac
	sddm_env="${sddm_env:+$sddm_env }__EGL_VENDOR_LIBRARY_FILENAMES=$vendor/50_mesa.json"
}
adamantium_sddm_egl
unset -f adamantium_sddm_egl
