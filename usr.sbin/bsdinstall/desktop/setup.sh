#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Install the desktop profile into an installed FreeBSD root.
set -eu
PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
export PATH
umask 022

fail()
{
	echo "desktop setup: $*" >&2
	exit 1
}

[ "$(id -u)" -eq 0 ] && [ "$(uname -s)" = FreeBSD ] ||
    fail 'run as root on FreeBSD'
[ "$#" -ge 1 ] && [ "$#" -le 2 ] || fail 'usage: setup.sh root [auto|nvidia|intel|amd|radeon|none]'
case "$1" in
/*) target=${1%/} ;;
*) fail 'target must be an absolute path' ;;
esac
[ -x "$target/bin/sh" ] && [ -f "$target/etc/passwd" ] || fail 'target is not an installed system'
assets=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
graphics=${2:-auto}
case "$graphics" in
auto|nvidia|intel|amd|radeon|none) ;;
*) fail 'invalid graphics driver choice' ;;
esac
flavor=${BSDINSTALL_PLASMA_FLAVOR:-auto}
session=${BSDINSTALL_PLASMA_SESSION:-auto}
case "$flavor" in auto|latest|lts) ;; *) fail 'invalid Plasma release choice' ;; esac
case "$session" in auto|wayland|x11) ;; *) fail 'invalid Plasma session choice' ;; esac

# Resolve the intended graphics backend before choosing Plasma. Current SDDM
# only presents Wayland sessions when a DRM device is available at login.
if [ "$graphics" = auto ]; then
	graphics=$(pciconf -l 2>/dev/null | awk '
	    /class=0x03/ && /vendor=0x10de/ { nvidia = 1 }
	    /class=0x03/ && /vendor=0x8086/ { intel = 1 }
	    /class=0x03/ && /vendor=0x1002/ { amd = 1 }
	    END { if (intel) print "intel"; if (amd) print "amd";
	          if (nvidia) print "nvidia"; }')
	graphics=${graphics:-none}
fi
drm_expected=yes
if [ "$graphics" = none ]; then
	drm_expected=no
	for node in /dev/dri/card*; do
		if [ -c "$node" ]; then
			drm_expected=yes
			break
		fi
	done
fi

in_target()
{
	chroot "${target:-/}" "$@"
}

install_packages()
{
	ASSUME_ALWAYS_YES=yes in_target /usr/sbin/pkg install -y "$@"
}

# The administrator group policy is password-authenticated. Keep an existing
# local policy and validate the complete sudoers configuration.
install_sudo()
{
	install_packages sudo
	in_target /etc/rc.d/ldconfig start
	sudoers="$target/usr/local/etc/sudoers"
	dir="$target/usr/local/etc/sudoers.d"
	install -d -m 0750 "$dir"
	[ -f "$sudoers" ] || fail 'sudoers is unavailable'
	if ! grep -Eq '^[[:space:]]*([@#]includedir)[[:space:]]+/usr/local/etc/sudoers.d([[:space:]]|$)' "$sudoers"; then
		candidate=$(mktemp "$sudoers.XXXXXX")
		cat "$sudoers" > "$candidate"
		printf '\n@includedir /usr/local/etc/sudoers.d\n' >> "$candidate"
		chmod 0440 "$candidate"
		if ! in_target /usr/local/sbin/visudo -c -f "${candidate#"$target"}"; then
			rm -f "$candidate"
			fail 'sudoers validation failed'
		fi
		mv -f "$candidate" "$sudoers"
	fi
	if [ ! -e "$dir/90-desktop-wheel" ]; then
		install -m 0440 "$assets/sudo-wheel.conf" "$dir/90-desktop-wheel"
		if ! in_target /usr/local/sbin/visudo -c; then
			rm -f "$dir/90-desktop-wheel"
			fail 'sudoers validation failed'
		fi
	else
		in_target /usr/local/sbin/visudo -c
	fi
}

if ! in_target /usr/sbin/pkg -N >/dev/null 2>&1; then
	ASSUME_ALWAYS_YES=yes in_target /usr/sbin/pkg bootstrap -y
fi
install_sudo

# Select the current packages from the configured ports repositories.  The
# default repository on CURRENT already tracks Latest.
arch=$(in_target /usr/bin/uname -m)
. "$assets/plasma-select.sh"
selection=$(select_plasma "$flavor" "$session" "$drm_expected" "$arch")
plasma=${selection%% *}
session=${selection#* }
set -- "$plasma-plasma" konsole dolphin sddm xorg xwayland dbus "$plasma-ksshaskpass" \
    pipewire wireplumber pulseaudio wifimgr vulkan-loader vulkan-tools mesa-dri python3 \
    debootstrap xauth consolekit2 polkit "$plasma-polkit-kde-agent-1" "$plasma-xdg-desktop-portal-kde"
if [ "$session" = x11 ]; then
	set -- "$@" "$plasma-kwin-x11"
fi
if ! in_target /usr/sbin/pkg info -e pipewire-spa-oss >/dev/null 2>&1; then
	set -- "$@" pipewire-spa-oss-ng
fi
case "$arch" in
amd64|aarch64)
	# The Linux base package validates the running kernel at install time.
	if [ "$(sysctl -n kern.features.linux64 2>/dev/null || :)" != 1 ]; then
		kldload linux64 || fail 'unable to load the Linux compatibility kernel module'
	fi
	if ! in_target /usr/sbin/pkg info -g -e 'linux_base-*' >/dev/null 2>&1; then
		set -- "$@" linux_base-rl9
	fi
	;;
esac
install_packages "$@"
# Use the default Python flavor from the installed interpreter.
python_flavor=$(in_target /usr/local/bin/python3 -c \
    'import sys; print("py%d%d" % sys.version_info[:2])')
install_packages "$python_flavor-qt6-pyqt"
in_target /usr/local/bin/python3 -c 'from PyQt6 import QtWidgets'

# Build the manager from the local source bundle provided with this release.
# Preserve any configured datastore and first-boot vm-bhyve service settings.
install_vm_manager()
(
	source=${BSDINSTALL_VM_BHYVE_SOURCE:-}
	bundle="$assets/vm-bhyve-source.tar.gz"
	[ -n "$source" ] || [ -r "$bundle" ] || exit 0
	install_packages "$python_flavor-pyside6" || exit 1
	in_target /usr/local/bin/python3 -c 'from PySide6 import QtWidgets' || exit 1
	install -d -m 0755 "$target/var/tmp" || exit 1
	staging=$(mktemp -d "$target/var/tmp/desktop-vm-bhyve.XXXXXX") || exit 1
	trap 'rm -rf "$staging"' EXIT
	trap 'exit 1' HUP INT TERM
	if [ -n "$source" ]; then
		[ -f "$source/lib/vm-native" ] && [ -f "$source/Makefile" ] ||
		    fail 'invalid vm-bhyve source checkout'
		tar -C "$source" --exclude=__pycache__ --exclude='*.pyc' \
		    -cf "$staging/source.tar" Makefile vm vm.8 lib os sample-templates rc.d src ui || exit 1
		tar -C "$staging" -xf "$staging/source.tar" || exit 1
		rm -f "$staging/source.tar" || exit 1
	else
		tar -C "$staging" -xf "$bundle" || exit 1
	fi
	in_target /usr/bin/make -C "${staging#"$target"}" install || exit 1
	existing=$(in_target /usr/sbin/sysrc -n vm_dir 2>/dev/null) || existing=
	if [ -z "$existing" ]; then
		dataset=$(mount -p | awk -v dir="${target:-/}" '$2 == dir && $3 == "zfs" {print $1;exit}')
		vm_dir=/var/vm
		if [ -n "$dataset" ]; then
			pool=${dataset%%/*}
			storage=$(mount -p | awk -v dir="$target/var/vm" '$2 == dir && $3 == "zfs" {print $1;exit}')
			if [ -z "$storage" ] && [ ! -e "$target/var/vm" ] &&
			    ! zfs list -H "$pool/vm-bhyve" >/dev/null 2>&1; then
				zfs create -o mountpoint=/var/vm "$pool/vm-bhyve" || exit 1
				storage=$(mount -p | awk -v dir="$target/var/vm" '$2 == dir && $3 == "zfs" {print $1;exit}')
			fi
			[ -z "$storage" ] || vm_dir="zfs:$storage"
		fi
		if [ "$vm_dir" = /var/vm ]; then
			install -d -m 0700 "$target/var/vm" || exit 1
		fi
		in_target /usr/sbin/sysrc "vm_dir=$vm_dir" vm_enable=YES || exit 1
	fi
)

install_vm_manager || fail 'vm-bhyve desktop manager installation failed'

extra_failed=0
# An installed system has no separate firmware selection step.
if [ -z "$target" ]; then
	in_target /usr/sbin/fwget -q pci usb || extra_failed=1
fi
for package in e2fsprogs-core waypipe wl-clipboard xclip wireshark reticulum socat "$python_flavor-pyserial" \
    "$python_flavor-meshcore_cli" "$python_flavor-pipx"; do
	install_packages "$package" || extra_failed=1
done
case "$arch" in
amd64)
	# The guest owns its gaming runtime and graphics stack.
	install_packages bhyve-firmware || extra_failed=1
	install_packages moonlight-qt || extra_failed=1
	install_packages virglrenderer || extra_failed=1
	if [ -f "$target/boot/kernel/vmm.ko" ]; then
		install -d -m 0755 "$target/boot/loader.conf.d"
		printf 'vmm_load="YES"\n' > "$target/boot/loader.conf.d/desktop-vmm.conf"
	fi
	;;
esac

# Driver packages use the normal ports/kmods ABI selection. An administrator
# may select an older supported driver manually on older hardware.
for driver in $graphics; do
	case "$driver" in
	nvidia)
		if ! install_packages nvidia-drm-kmod; then
			extra_failed=1
			continue
		fi
		in_target /usr/sbin/sysrc 'kld_list+=nvidia-drm'
		if [ "$arch" = amd64 ]; then
			install_packages linux-nvidia-libs || extra_failed=1
		fi
		install -d -m 0755 "$target/boot/loader.conf.d"
		install -m 0644 "$assets/nvidia.conf" "$target/boot/loader.conf.d/desktop-nvidia.conf"
		;;
	intel|amd|radeon)
		if ! install_packages drm-kmod; then
			extra_failed=1
			continue
		fi
		case "$driver" in
		intel) module=i915kms ;;
		amd) module=amdgpu ;;
		radeon) module=radeonkms ;;
		esac
		in_target /usr/sbin/sysrc "kld_list+=$module"
		;;
	none) ;;
	esac
done

# The tools are local desktop components managed by this install profile.
localbase="$target/usr/local"
install -d -m 0755 "$localbase/libexec/freebsd-desktop" "$localbase/sbin" \
    "$localbase/bin" "$localbase/etc/rc.d" "$localbase/etc/xdg/autostart" \
    "$localbase/etc/xdg" "$localbase/etc/pulse/client.conf.d" \
    "$localbase/etc/sddm.conf.d" "$localbase/share/applications" \
    "$localbase/share/polkit-1/actions"
install -m 0555 "$assets/desktopctl.sh" "$localbase/sbin/desktopctl"
install -m 0555 "$assets/desktop-net.sh" "$localbase/sbin/desktop-net"
install -m 0555 "$assets/meshtastic.sh" "$localbase/bin/desktop-meshtastic"
if [ ! -e "$localbase/bin/meshtastic" ] && [ ! -L "$localbase/bin/meshtastic" ]; then
	ln -s desktop-meshtastic "$localbase/bin/meshtastic"
fi
install -m 0555 "$assets/linuxbox.py" "$localbase/bin/linuxbox"
install -m 0444 "$assets/linuxbox_diagnostics.py" "$localbase/libexec/freebsd-desktop/linuxbox_diagnostics.py"
install -m 0444 "$assets/linuxbox_exchange.py" "$localbase/libexec/freebsd-desktop/linuxbox_exchange.py"
install -m 0555 "$assets/linuxbox-create.sh" "$localbase/libexec/freebsd-desktop/linuxbox-create"
install -m 0555 "$assets/linuxbox-net.sh" "$localbase/libexec/freebsd-desktop/linuxbox-net"
install -m 0555 "$assets/disks.py" "$localbase/bin/desktop-disks"
install -m 0555 "$assets/vmcenter.py" "$localbase/bin/vmcenter"
install -m 0555 "$assets/monitor.py" "$localbase/libexec/freebsd-desktop/monitor"
install -d -m 0755 "$target/etc/bhyve/monitors"
install -m 0444 "$assets/rfbclient.py" "$localbase/libexec/freebsd-desktop/rfbclient.py"
install -m 0444 "$assets/sharedframe.py" "$localbase/libexec/freebsd-desktop/sharedframe.py"
install -m 0555 "$assets/vmagent.py" "$localbase/libexec/freebsd-desktop/vmagent.py"
install -m 0555 "$assets/hostbroker.py" "$localbase/libexec/freebsd-desktop/hostbroker.py"
install -m 0555 "$assets/vmpressure.py" "$localbase/libexec/freebsd-desktop/vmpressure.py"
install -m 0555 "$assets/vmsleep.py" "$localbase/libexec/freebsd-desktop/vmsleep.py"
install -m 0555 "$assets/hoststate.py" "$localbase/libexec/freebsd-desktop/hoststate"
install -m 0555 "$assets/desktop-admin.py" "$localbase/libexec/freebsd-desktop/desktop-admin"
install -m 0555 "$assets/hostsettings.py" "$localbase/bin/desktop-settings"
install -m 0555 "$assets/wifi-profiles.sh" "$localbase/libexec/freebsd-desktop/wifi-profiles"
install -d -m 0700 "$target/etc/desktop-wifi"
if [ ! -e "$target/etc/wpa_supplicant.conf" ] && [ ! -L "$target/etc/wpa_supplicant.conf" ]; then
	(umask 077; set -C; printf '%s\n' 'ctrl_interface=/var/run/wpa_supplicant' \
	    'update_config=0' > "$target/etc/wpa_supplicant.conf")
fi
install -m 0555 "$assets/leaudio.py" "$localbase/bin/desktop-leaudio"
install -m 0555 "$assets/plasma-login.py" "$localbase/libexec/freebsd-desktop/plasma-login"
if [ -f "$localbase/share/plasma/plasmoids/org.freebsd.vmbhyve/metadata.json" ]; then
	updates="$localbase/share/plasma/shells/org.kde.plasma.desktop/contents/updates"
	install -d -m 0755 "$updates"
	install -m 0444 "$assets/plasma-panel.js" "$updates/freebsd-vmbhyve-panel.js"
fi
install -m 0444 "$assets/org.freebsd.desktop.policy" "$localbase/share/polkit-1/actions/org.freebsd.desktop.policy"
install -m 0555 "$assets/session.sh" "$localbase/libexec/freebsd-desktop/session"
install -m 0555 "$assets/desktop-sleep.sh" "$localbase/etc/rc.d/desktop_sleep"
install -m 0555 "$assets/desktop-pressure.sh" "$localbase/etc/rc.d/desktop_pressure"
for entry in disks bluetooth gaming vmcenter updates communications host-settings; do
	install -m 0644 "$assets/$entry.desktop" "$localbase/share/applications/freebsd-$entry.desktop"
done
install -m 0644 "$assets/session.desktop" "$localbase/etc/xdg/autostart/freebsd-desktop.desktop"
install -m 0644 "$assets/pulse.conf" "$localbase/etc/pulse/client.conf.d/90-desktop.conf"
if [ ! -e "$localbase/etc/sddm.conf.d/90-desktop.conf" ]; then
	install -m 0644 "$assets/sddm.conf" "$localbase/etc/sddm.conf.d/90-desktop.conf"
fi

# ConsoleKit authenticates the standard Plasma power menu. Preserve local
# overrides; unmanaged or active VMs require the explicit managed sleep UI.
ck_scripts="$localbase/lib/ConsoleKit/scripts"
for mode in suspend hibernate; do
	script="$ck_scripts/ck-system-$mode"
	if [ -f "$script.sample" ] && { [ ! -e "$script" ] || cmp -s "$script.sample" "$script"; }; then
		install -m 0555 "$assets/consolekit-power.sh" "$script"
	fi
done
if [ ! -e "$localbase/etc/xdg/kdeglobals" ]; then
	install -m 0644 "$assets/kdeglobals" "$localbase/etc/xdg/kdeglobals"
fi
for toolkit in gtk-3.0 gtk-4.0; do
	install -d -m 0755 "$localbase/etc/$toolkit"
	if [ ! -e "$localbase/etc/$toolkit/settings.ini" ]; then
		install -m 0644 "$assets/gtk-settings.ini" "$localbase/etc/$toolkit/settings.ini"
	fi
done

if [ -r "$target/usr/share/examples/bhyve/vmprofile.sh" ]; then
	install -m 0555 "$target/usr/share/examples/bhyve/vmprofile.sh" "$localbase/sbin/vmprofile"
	install -d -m 0755 "$target/etc/bhyve"
fi
if [ -r "$target/usr/share/examples/bhyve/vmcache.py" ]; then
	install -m 0555 "$target/usr/share/examples/bhyve/vmcache.py" "$localbase/sbin/vmcache"
fi
if [ -r "$target/usr/share/examples/bhyve/vmbench.py" ]; then
	install -m 0555 "$target/usr/share/examples/bhyve/vmbench.py" "$localbase/bin/vmbench"
fi
if [ -r "$target/usr/share/examples/bhyve/vmaccept.py" ]; then
	install -m 0555 "$target/usr/share/examples/bhyve/vmaccept.py" "$localbase/bin/vmaccept"
fi

# The base HID daemon can start before any Bluetooth input devices are paired.
if [ ! -e "$target/etc/bluetooth/bthidd.conf" ] && [ ! -L "$target/etc/bluetooth/bthidd.conf" ]; then
	install -d -m 0755 "$target/etc/bluetooth"
	(umask 077; set -C; : > "$target/etc/bluetooth/bthidd.conf")
fi
in_target /usr/sbin/sysrc dbus_enable=YES linux_enable=YES \
    hcsecd_enable=YES sdpd_enable=YES bthidd_enable=YES desktop_sleep_enable=YES
# On bare metal, set up login only after all required packages and tools exist.
in_target /usr/local/libexec/freebsd-desktop/plasma-login "$session"
in_target /usr/sbin/sysrc sddm_enable=YES
if [ "$extra_failed" -ne 0 ]; then
	fail 'desktop installed with incomplete graphics, firmware, streaming or communications packages. Retry the profile'
fi
printf 'Desktop profile installed. The display manager starts at the next boot.\n'
