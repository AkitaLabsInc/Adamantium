#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Install the Workstation or Core profile into an installed FreeBSD root.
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
    fail 'run as root on Adamantium'
[ "$#" -ge 1 ] && [ "$#" -le 2 ] || fail 'usage: setup.sh root [auto|nvidia|intel|amd|radeon|none|core]'
case "$1" in
/*) target=${1%/} ;;
*) fail 'target must be an absolute path' ;;
esac
[ -x "$target/bin/sh" ] && [ -f "$target/etc/passwd" ] || fail 'target is not an installed system'
assets=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
graphics=${2:-auto}
graphics_request=$graphics
case "$graphics" in
auto|nvidia|intel|amd|radeon|none|core) ;;
*) fail 'invalid graphics driver choice' ;;
esac
if [ "$graphics" = core ] && [ -z "${BSDINSTALL_VM_BHYVE_SOURCE:-}" ] &&
    [ ! -r "$assets/vm-bhyve-source.tar.gz" ]; then
	fail 'Core requires a bundled vm-bhyve manager or BSDINSTALL_VM_BHYVE_SOURCE'
fi
if [ "$graphics" != core ]; then
	flavor=${BSDINSTALL_PLASMA_FLAVOR:-auto}
	session=${BSDINSTALL_PLASMA_SESSION:-auto}
	case "$flavor" in auto|latest|lts) ;; *) fail 'invalid Plasma release choice' ;; esac
	case "$session" in auto|wayland|x11) ;; *) fail 'invalid Plasma session choice' ;; esac

	# Resolve the intended graphics backend before choosing Plasma. Current SDDM
	# only presents Wayland sessions when a DRM device is available at login.
	. "$assets/plasma-select.sh"
	if [ "$graphics" = auto ]; then
		graphics=$(pciconf -l 2>/dev/null | desktop_graphics_drivers)
	fi
	drm_expected=no
	for node in /dev/dri/card*; do
		if [ -c "$node" ]; then
			drm_expected=yes
			break
		fi
	done
fi

repo_work=
repo_config=

cleanup_repo()
{
	[ -n "$repo_work" ] || return 0
	rm -rf "$repo_work" || return 1
	repo_work=
	repo_config=
}

in_target()
{
	if [ "$1" = /usr/sbin/pkg ] && [ -n "$repo_config" ]; then
		shift
		chroot "${target:-/}" /usr/sbin/pkg -o "REPOS_DIR=$repo_config" \
		    -o REPO_AUTOUPDATE=no "$@"
		return $?
	fi
	chroot "${target:-/}" "$@"
}

packages_for()
{
	awk -v group="$1" -v prefix="${2:-}" '$1 == group {
	    for (i = 2; i <= NF; i++) print prefix $i
	}' "$assets/desktop-packages"
}

install_packages()
{
	# A reapplication without matching media may reuse installed packages.
	# Do not reopen an upstream source to repair a platform installation.
	if [ "$reuse_platform" = yes ]; then
		local package
		for package in "$@"; do
			in_target /usr/sbin/pkg info -e "$package" >/dev/null || {
				echo "Missing $package. Use matching Adamantium installation media." >&2
				return 1
			}
		done
		return 0
	fi
	ASSUME_ALWAYS_YES=yes in_target /usr/sbin/pkg install -y "$@"
}

# Older offline media may predate a package group. Inspect its local manifest
# only after the native Python bootstrap has completed.
media_package()
{
	in_target /usr/local/bin/python3 -I -c '
import json, sys
files = json.load(sys.stdin)["files"]
print("yes" if any(item.get("name") == sys.argv[1] for item in files) else "no")
' "$1" < "$repo_source/bundle.json"
}

# The administrator group policy is password-authenticated. Keep an existing
# local policy and validate the complete sudoers configuration.
install_sudo()
{
	install_packages sudo python3
	in_target /etc/rc.d/ldconfig start
	# Both editions provide Bash without changing login shells or /bin/sh.
	bash_profile=yes
	if [ -n "$repo_work" ]; then
		bash_profile=$(media_package bash)
	elif [ "$reuse_platform" = yes ] && ! in_target /usr/sbin/pkg info -e bash >/dev/null; then
		bash_profile=no
	fi
	if [ "$bash_profile" = yes ]; then
		install_packages bash
		in_target /bin/test -x /usr/local/bin/bash || fail 'Bash is unavailable'
	else
		echo "This older installation or media lacks Bash. Use current Adamantium media to add it." >&2
	fi
	in_target /bin/test -x /usr/local/bin/sudo || fail 'sudo is unavailable'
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

# Build the manager from the local source bundle provided with this release.
# Preserve any configured datastore and first-boot vm-bhyve service settings.
install_vm_manager()
(
	source=${BSDINSTALL_VM_BHYVE_SOURCE:-}
	bundle="$assets/vm-bhyve-source.tar.gz"
	goal=install
	if [ "$graphics" = core ]; then
		goal=install-core
	else
		[ -n "$source" ] || [ -r "$bundle" ] || exit 0
		in_target /usr/local/bin/python3 -c 'from PySide6 import QtWidgets' || exit 1
	fi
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
	# A source-minimal installation can still use the clang installed
	# with its Mesa/PipeWire package dependencies. Full base images ship cc.
	if in_target /bin/test -x /usr/bin/cc; then
		in_target /usr/bin/make -C "${staging#"$target"}" "$goal" || exit 1
	else
		compiler=
		for path in "$target"/usr/local/llvm*/bin/clang; do
			[ -x "$path" ] && compiler=${path#"$target"}
		done
		[ -n "$compiler" ] || fail 'a native FreeBSD C compiler is needed to install vm-bhyve'
		in_target /usr/bin/make -C "${staging#"$target"}" CC="$compiler" \
		    LDFLAGS=-fuse-ld=lld "$goal" || exit 1
	fi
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

install_host_tools()
{
	if [ -n "$repo_work" ]; then
		# Do not leave the package closure on the installed system.
		cleanup_repo || fail 'could not remove the temporary desktop repository'
		trap - EXIT HUP INT TERM
	fi
	# An installed system has no separate firmware selection step.
	if [ -z "$target" ] && [ "$reuse_platform" != yes ]; then
		if [ "$repo_source" = online ] || [ ! -f "$repo_source/bundle.json" ]; then
			in_target /usr/sbin/fwget -q pci usb || extra_failed=1
		else
			. /usr/libexec/bsdinstall/offline-firmware.subr
			BSDINSTALL_OFFLINE_FIRMWARE="$(dirname "$repo_source")/freebsd-firmware"
			BSDINSTALL_PKG_STATIC="$(dirname "$repo_source")/local/sbin/pkg-static"
			firmware=$(in_target /usr/sbin/fwget -q -n pci usb) || extra_failed=1
			for package in $firmware; do
				in_target /usr/sbin/pkg info -e "$package" >/dev/null && continue
				offline_firmware_install / "$package" || extra_failed=1
			done
		fi
	fi
	case "$arch" in
	amd64)
		# The guest owns its gaming runtime and graphics stack.
		if [ -f "$target/boot/kernel/vmm.ko" ]; then
			install -d -m 0755 "$target/boot/loader.conf.d"
			printf 'vmm_load="YES"\n' > "$target/boot/loader.conf.d/desktop-vmm.conf"
		fi
		;;
	esac

	install_vm_manager || fail 'vm-bhyve manager installation failed'
	install -d -m 0755 "$localbase/libexec/freebsd-desktop" "$localbase/sbin" \
	    "$localbase/bin" "$localbase/etc/rc.d" "$target/etc/bhyve/monitors"
	install -m 0555 "$assets/desktopctl.sh" "$localbase/sbin/desktopctl"
	install -m 0555 "$assets/monitor.py" "$localbase/libexec/freebsd-desktop/monitor"
	install -m 0555 "$assets/hoststate.py" "$localbase/libexec/freebsd-desktop/hoststate"
	install -m 0555 "$assets/wifi-profiles.sh" "$localbase/libexec/freebsd-desktop/wifi-profiles"
	install -m 0555 "$assets/desktop-sleep.sh" "$localbase/etc/rc.d/desktop_sleep"
	install -m 0555 "$assets/desktop-pressure.sh" "$localbase/etc/rc.d/desktop_pressure"
	install -m 0555 "$assets/adamantium-tor.sh" "$localbase/etc/rc.d/adamantium_tor"
	for module in adamantium networksettings securedns vpnsettings beupdate packageguard platformfiles portsapps releasecheck zfsmgr torsettings mullvadsettings tailscalesettings gnupgsettings akitalabs akitaoffline; do
		install -m 0555 "$assets/$module.py" "$localbase/libexec/freebsd-desktop/$module.py"
	done
	ln -sf ../libexec/freebsd-desktop/adamantium.py "$localbase/sbin/adamantiumctl"
	public_commands install
	# Preserve scripts using the previous command name with one backend.
	ln -sf adamantiumctl "$localbase/sbin/adamaniumctl"
	install -m 0555 "$assets/vmsleep.py" "$localbase/libexec/freebsd-desktop/vmsleep.py"
	install -m 0555 "$assets/vmagent.py" "$localbase/libexec/freebsd-desktop/vmagent.py"
	install -m 0555 "$assets/vmpressure.py" "$localbase/libexec/freebsd-desktop/vmpressure.py"
	install -m 0555 "$assets/hostbroker.py" "$localbase/libexec/freebsd-desktop/hostbroker.py"
	if [ -r "$target/usr/share/examples/bhyve/vmprofile.sh" ]; then
		install -m 0555 "$target/usr/share/examples/bhyve/vmprofile.sh" "$localbase/sbin/vmprofile"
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
}

# Keep one signed repository active at a time. Package scripts need the
# target's users and groups. A temporary copy avoids mounting the ISO
# back inside the ZFS target.
activate_offline_repo()
{
	local source="$1" name="$2"
	if [ -z "$target" ]; then
		ln -s "$source" "$repo_work/$name"
	else
		echo "Staging the signed $name repository on the installation target..."
		mkdir "$repo_work/$name"
		cp -R "$source/All" "$source/meta.conf" "$source/data.pkg" \
		    "$source/packagesite.pkg" "$repo_work/$name/" ||
		    fail 'unable to stage offline packages, check the media and available disk space'
	fi
	cat > "$repo_work/conf/desktop.conf" <<EOF
$name: {
    url: "file://${repo_work#"$target"}/$name",
    enabled: yes,
    mirror_type: "none",
    signature_type: "fingerprints",
    fingerprints: "/usr/share/keys/pkg"
}
EOF
	in_target /usr/sbin/pkg update -f -r "$name" ||
	    fail "offline $name repository signature or catalogue verification failed"
}

# Check both public names before provisioning and again after installing
# packages. Never replace a local executable or redirect an existing link.
public_commands()
{
	local command_path name link
	link=../libexec/freebsd-desktop/adamantium.py
	for name in adam adamantium; do
		command_path="$target/usr/local/bin/$name"
		if [ -e "$command_path" ] || [ -L "$command_path" ]; then
			[ -L "$command_path" ] && [ "$(readlink "$command_path")" = "$link" ] ||
			    fail "preserved existing command at $command_path"
		fi
	done
	link=../libexec/freebsd-desktop/akitalabs.py
	command_path="$target/usr/local/bin/akita-labs-launch"
	if [ -e "$command_path" ] || [ -L "$command_path" ]; then
		[ -L "$command_path" ] && [ "$(readlink "$command_path")" = "$link" ] ||
		    fail "preserved existing command at $command_path"
	fi
	[ "$1" = install ] || return 0
	link=../libexec/freebsd-desktop/adamantium.py
	for name in adam adamantium; do
		command_path="$target/usr/local/bin/$name"
		[ -L "$command_path" ] || ln -s "$link" "$command_path"
	done
	link=../libexec/freebsd-desktop/akitalabs.py
	command_path="$target/usr/local/bin/akita-labs-launch"
	[ -L "$command_path" ] || ln -s "$link" "$command_path"
}

public_commands check
reuse_platform=no
repo_source=${BSDINSTALL_DESKTOP_REPOSITORY:-/usr/freebsd-desktop}
if [ "$repo_source" != online ] && { [ -e "$repo_source" ] ||
    [ -n "${BSDINSTALL_DESKTOP_REPOSITORY:-}" ]; }; then
	case "$repo_source" in
	/*) ;;
	*) fail 'offline desktop repository must be an absolute path' ;;
	esac
	[ -r "$repo_source/bundle.json" ] && [ -r "$repo_source/meta.conf" ] ||
	    fail 'offline desktop package repository is unavailable'
	if ! in_target /usr/sbin/pkg -N >/dev/null 2>&1; then
		. /usr/libexec/bsdinstall/offline-firmware.subr
		BSDINSTALL_OFFLINE_FIRMWARE="$(dirname "$repo_source")/freebsd-firmware"
		BSDINSTALL_PKG_STATIC="$(dirname "$repo_source")/local/sbin/pkg-static"
		offline_firmware_available && offline_firmware_bootstrap "${target:-/}" ||
		    fail 'offline package installer could not be initialized'
	fi
	repo_work=$(mktemp -d "$target/var/tmp/desktop-ports.XXXXXXXX")
	trap 'cleanup_repo || { echo "Unable to remove temporary desktop repository" >&2; exit 1; }' EXIT
	trap 'exit 1' HUP INT TERM
	mkdir "$repo_work/conf"
	repo_config="${repo_work#"$target"}/conf"
	activate_offline_repo "$repo_source" FreeBSD-desktop
elif [ -e "$target/usr/local/etc/adamantium/edition" ]; then
	reuse_platform=yes
elif ! in_target /usr/sbin/pkg -N >/dev/null 2>&1; then
	ASSUME_ALWAYS_YES=yes in_target /usr/sbin/pkg bootstrap -y
fi
install_sudo
localbase="$target/usr/local"
arch=$(in_target /usr/bin/uname -m)
extra_failed=0
if [ "$graphics" = core ]; then
	if [ "$arch" = amd64 ]; then
		install_packages $(packages_for guest)
	fi
	install_host_tools
	if [ -f "$target/usr/share/misc/adamantium-release" ]; then
		sh "$assets/install-package-policy.sh" "${target:-/}" core || fail 'unable to install Core package policy'
	fi
	[ "$extra_failed" -eq 0 ] || fail 'Core installed with incomplete firmware'
	echo "Adamantium Core installed. Use adamantiumctl inventory and vm list after boot."
	exit 0
fi

# Select the desktop packages from the configured ports repositories.
case "$arch" in
amd64|aarch64)
	# Linux userland packages validate the running kernel at install time.
	if [ "$(sysctl -n kern.features.linux64 2>/dev/null || :)" != 1 ]; then
		kldload linux64 || fail 'unable to load the Linux compatibility kernel module'
	fi
	;;
esac
driver_failed=0
graphics_packages=
for driver in $graphics; do
	case "$driver" in
	nvidia)
		if ! install_packages nvidia-drm-kmod; then
			driver_failed=1
			continue
		fi
		in_target /usr/sbin/sysrc 'kld_list+=nvidia-drm'
		graphics_packages="$graphics_packages nvidia-drm-kmod"
		if [ "$arch" = amd64 ]; then
			if install_packages linux-nvidia-libs; then
				graphics_packages="$graphics_packages linux-nvidia-libs"
			else
				extra_failed=1
			fi
		fi
		install -d -m 0755 "$target/boot/loader.conf.d"
		install -m 0644 "$assets/nvidia.conf" "$target/boot/loader.conf.d/desktop-nvidia.conf"
		drm_expected=yes
		;;
	intel|amd|radeon)
		if ! install_packages drm-kmod; then
			driver_failed=1
			continue
		fi
		case "$driver" in
		intel) module=i915kms ;;
		amd) module=amdgpu ;;
		radeon) module=radeonkms ;;
		esac
		in_target /usr/sbin/sysrc "kld_list+=$module"
		graphics_packages="$graphics_packages drm-kmod"
		drm_expected=yes
		;;
	none) ;;
	esac
done
if [ "$driver_failed" -ne 0 ]; then
	[ "$graphics_request" = auto ] || fail 'requested graphics driver could not be installed'
	echo 'Graphics driver package unavailable. Selecting a session using the remaining graphics devices.' >&2
	extra_failed=1
fi
selection=$(select_plasma "$flavor" "$session" "$drm_expected" "$arch")
plasma=${selection%% *}
session=${selection#* }
if [ "$plasma" = plasma6lts ]; then
	set -- $(packages_for desktop) $(packages_for lts)
else
	set -- $(packages_for desktop) $(packages_for latest)
fi
# Earlier Workstation media has CUPS and bsdisks through Plasma but no
# camera or FUSE stack. Never fall back to the Internet on these installs.
devices_profile=yes
connectivity_profile=yes
browser_profile=yes
browser_proxy=yes
if [ "$reuse_platform" = yes ]; then
	devices_profile=no
	connectivity_profile=no
	browser_profile=no
	browser_proxy=no
elif [ -n "$repo_work" ]; then
	devices_profile=$(media_package webcamd)
	connectivity_profile=$(media_package blocky)
	browser_profile=$(media_package falkon)
	browser_proxy=$(media_package tor)
fi
if [ "$browser_profile" = yes ]; then
	set -- "$@" $(packages_for browser)
	if [ "$browser_proxy" = yes ]; then
		set -- "$@" $(packages_for browser-proxy)
	fi
fi
if [ "$devices_profile" = yes ]; then
	set -- "$@" $(packages_for devices)
else
	echo "Using the device support already available on this system or media."
fi
if [ "$connectivity_profile" = yes ]; then
	set -- "$@" $(packages_for connectivity)
else
	echo "Using the network tools already available on this system or media."
fi
set -- "$@" $(packages_for waypipe-libs)
if [ -z "$repo_work" ] || [ ! -d "$repo_source/waypipe" ]; then
	set -- "$@" $(packages_for waypipe)
fi
if ! in_target /usr/sbin/pkg info -e pipewire-spa-oss >/dev/null 2>&1; then
	set -- "$@" $(packages_for oss)
fi
case "$arch" in
amd64|aarch64)
	if ! in_target /usr/sbin/pkg info -g -e 'linux_base-*' >/dev/null 2>&1; then
		set -- "$@" $(packages_for linux)
	fi
	;;
esac
# Use the default Python flavor from the installed interpreter.
python_flavor=$(in_target /usr/local/bin/python3 -c \
    'import sys; print("py%d%d" % sys.version_info[:2])')
set -- "$@" sudo "$python_flavor-qt6-pyqt" $graphics_packages
if [ -n "${BSDINSTALL_VM_BHYVE_SOURCE:-}" ] || [ -r "$assets/vm-bhyve-source.tar.gz" ]; then
	set -- "$@" "$python_flavor-pyside6"
fi
if [ "$arch" = amd64 ]; then
	set -- "$@" $(packages_for guest)
	# Linux X11 clients and diagnostics need this runtime even without
	# NVIDIA. Leave older installations intact on a media-free reapply.
	if [ "$reuse_platform" != yes ]; then
		set -- "$@" $(packages_for linux-x11)
	fi
fi
required_packages="$*"
extra_packages="$(packages_for extra) $(packages_for python-extra "$python_flavor-")"
if [ "$arch" = amd64 ]; then
	extra_packages="$extra_packages $(packages_for amd64)"
fi
# Resolve the complete profile in one transaction. Subsequent optional
# package requests must retain all of the required desktop packages.
if ! install_packages $required_packages $extra_packages; then
	install_packages $required_packages
	for package in $extra_packages; do
		install_packages $required_packages "$package" || extra_failed=1
	done
fi
if [ "$browser_profile" = yes ]; then
	[ -x "$localbase/bin/falkon" ] &&
	    [ -r "$localbase/share/applications/org.kde.falkon.desktop" ] ||
	    fail 'Falkon or its KDE launcher is missing'
fi
# Keep the main desktop dependencies on their selected snapshot. Only the
# Waypipe package can come from the separate signed repository.
if [ -n "$repo_work" ] && [ -d "$repo_source/waypipe" ]; then
	activate_offline_repo "$repo_source/waypipe" FreeBSD-waypipe
	install_packages -r FreeBSD-waypipe waypipe || fail 'could not install signed Waypipe'
fi
in_target /usr/sbin/pkg info -e waypipe >/dev/null &&
    in_target /usr/local/bin/waypipe --version || fail 'Waypipe is unavailable'
# Some signed snapshots include the fixed portal but lack Plasma and
# PySide6. Install the full desktop first, then update only the portal
# from its own signed catalogue. Core never enters this path.
if [ -n "$repo_work" ] && [ -d "$repo_source/portal-update" ]; then
	activate_offline_repo "$repo_source/portal-update" FreeBSD-portal
	install_packages -r FreeBSD-portal xdg-desktop-portal ||
	    fail 'could not install the signed desktop portal update'
fi
for package in $required_packages; do
	in_target /usr/sbin/pkg info -e "$package" >/dev/null ||
	    fail "required desktop package $package is missing after installation"
done
for package in $extra_packages; do
	in_target /usr/sbin/pkg info -e "$package" >/dev/null || extra_failed=1
done
in_target /usr/local/bin/python3 -c 'from PyQt6 import QtWidgets'
# Historical signed media can still install offline.
portal_version=$(in_target /usr/sbin/pkg query '%v' xdg-desktop-portal) ||
    fail 'unable to identify the installed desktop portal'
case "$(in_target /usr/sbin/pkg version -t "$portal_version" 1.22.2)" in
'>'|'=') ;;
*)
	if [ -n "$repo_work" ] && [ -d "$repo_source/portal-update" ]; then
		fail 'the offline portal update did not install version 1.22.2 or newer'
	fi
	echo "Warning: xdg-desktop-portal $portal_version may crash on login. Update to 1.22.2 or newer before desktop testing." >&2
	;;
esac
case " $graphics_packages " in
*' nvidia-drm-kmod '*)
	nv_module=/boot/modules/nvidia.ko
	nv_digest=$(in_target /sbin/sha256 -q "$nv_module") ||
	    fail "cannot verify the installed NVIDIA module $nv_module"
	nv_affected=ca9fc60f7a144ed83e7c07f0c1fac70d7a6d8475703f0fa63ed32ee9e640d9b2
	nv_fixed=de275d5f59d35ef0fa3b77d58891e0b86ec64790860f5e831654710672e9a9e2
	if [ -n "$repo_work" ] && [ -f "$repo_source/private-nvidia.pkg" ] &&
	    [ "$nv_digest" != "$nv_fixed" ]; then
		# Only private media can opt in. Never unload an active driver or
		# replace an unrelated build, even if it has the same port name.
		[ "$nv_digest" = "$nv_affected" ] &&
		    [ "$(in_target /usr/sbin/pkg query '%v' nvidia-kmod)" = 620.85.02.1600033 ] &&
		    [ "$(sysctl -n kern.osreldate)" = 1600033 ] ||
		    fail 'private NVIDIA update requires the matching 1600033 kernel and base driver'
		if [ -z "$target" ] && kldstat -q -n nvidia.ko; then
			fail 'install the private NVIDIA update offline with the driver inactive'
		fi
		install -m 0600 "$repo_source/private-nvidia.pkg" "$repo_work/nvidia-kmod.pkg"
		nv_archive="${repo_work#"$target"}/nvidia-kmod.pkg"
		[ "$(in_target /sbin/sha256 -q "$nv_archive")" = \
		    4d8ee3fbd969af22e6e547633bbc7f456b65bb82b0267907ec9d2439506d26a0 ] ||
		    fail 'private NVIDIA package checksum failed'
		in_target /usr/sbin/pkg add -f "$nv_archive" &&
		    in_target /usr/sbin/pkg check -s nvidia-kmod &&
		    [ "$(in_target /sbin/sha256 -q "$nv_module")" = "$nv_fixed" ] ||
		    fail 'private NVIDIA driver installation or integrity check failed'
		echo 'Installed the private NVIDIA 620.85.02 driver with WITNESS lifecycle fixes.'
	elif [ "$nv_digest" = "$nv_affected" ]; then
		echo 'Warning: affected NVIDIA 620.85.02 module. Keep WITNESS enabled and avoid live unload. See tools/tools/nvidia-witness in the updated source tree.' >&2
	fi
	;;
esac
# D-Bus launches privileged system services through this helper. A package
# install that resolved groups against the live ISO can leave it root:wheel.
dbus_helper=/usr/local/libexec/dbus-daemon-launch-helper
if [ -e "$target$dbus_helper" ]; then
	[ "$(in_target /usr/bin/stat -f '%Su:%Sg:%Mp%Lp' "$dbus_helper")" = root:messagebus:4750 ] ||
	    fail 'the D-Bus activation helper has incorrect ownership or permissions'
fi

install_host_tools
install -d -m 0755 "$localbase/etc/xdg/autostart" \
    "$localbase/etc/xdg" "$localbase/etc/pulse/client.conf.d" \
    "$localbase/etc/sddm.conf.d" "$localbase/share/applications" \
    "$localbase/share/desktop-directories" \
    "$localbase/etc/xdg/menus/applications-merged" \
    "$localbase/share/polkit-1/actions"
install -m 0555 "$assets/desktop-net.sh" "$localbase/sbin/desktop-net"
install -m 0555 "$assets/meshtastic.sh" "$localbase/bin/desktop-meshtastic"
if [ ! -e "$localbase/bin/meshtastic" ] && [ ! -L "$localbase/bin/meshtastic" ]; then
	ln -s desktop-meshtastic "$localbase/bin/meshtastic"
fi
install -m 0555 "$assets/linuxbox.py" "$localbase/bin/linuxbox"
install -m 0444 "$assets/linuxbox_apps.py" "$localbase/libexec/freebsd-desktop/linuxbox_apps.py"
install -m 0444 "$assets/linuxbox_diagnostics.py" "$localbase/libexec/freebsd-desktop/linuxbox_diagnostics.py"
install -m 0444 "$assets/linuxbox_exchange.py" "$localbase/libexec/freebsd-desktop/linuxbox_exchange.py"
install -m 0555 "$assets/linuxbox-create.sh" "$localbase/libexec/freebsd-desktop/linuxbox-create"
install -m 0555 "$assets/linuxbox-net.sh" "$localbase/libexec/freebsd-desktop/linuxbox-net"
install -m 0555 "$assets/disks.py" "$localbase/bin/desktop-disks"
install -m 0555 "$assets/vmcenter.py" "$localbase/bin/vmcenter"
for module in desktoptheme themegallery networkpanel vmworkspace vmquick browserpages; do
	install -m 0444 "$assets/$module.py" "$localbase/libexec/freebsd-desktop/$module.py"
done
install -m 0444 "$assets/rfbclient.py" "$localbase/libexec/freebsd-desktop/rfbclient.py"
install -m 0444 "$assets/sharedframe.py" "$localbase/libexec/freebsd-desktop/sharedframe.py"
install -m 0555 "$assets/desktop-admin.py" "$localbase/libexec/freebsd-desktop/desktop-admin"
install -m 0555 "$assets/browser-action.py" "$localbase/libexec/freebsd-desktop/browser-action"
install -m 0555 "$assets/falkon-jail.py" "$localbase/libexec/freebsd-desktop/falkon-jail"
install -m 0644 "$assets/browser.desktop" "$localbase/share/applications/freebsd-browser.desktop"
install -m 0644 "$assets/falkon-tor.desktop" "$localbase/share/applications/freebsd-falkon-tor.desktop"
install -m 0555 "$assets/devices.py" "$localbase/libexec/freebsd-desktop/devices.py"
install -m 0555 "$assets/hostsettings.py" "$localbase/bin/desktop-settings"
# Plasma discovers external System Settings modules outside the application menu.
modules="$localbase/share/plasma/systemsettings/externalmodules"
install -d -m 0755 "$modules"
for section in network vpn devices workstation appearance; do
	install -m 0644 "$assets/adamantium-$section.desktop" "$modules/"
done
install -d -m 0700 "$target/etc/desktop-wifi"
if [ ! -e "$target/etc/wpa_supplicant.conf" ] && [ ! -L "$target/etc/wpa_supplicant.conf" ]; then
	(umask 077; set -C; printf '%s\n' 'ctrl_interface=/var/run/wpa_supplicant' \
	    'update_config=0' > "$target/etc/wpa_supplicant.conf")
fi
install -m 0555 "$assets/leaudio.py" "$localbase/bin/desktop-leaudio"
install -m 0555 "$assets/plasma-login.py" "$localbase/libexec/freebsd-desktop/plasma-login"
if [ "$plasma" = plasma6lts ]; then
	sh "$assets/install-plasma-x11.sh" --root "${target:-/}"
fi
if [ -f "$localbase/share/plasma/plasmoids/org.freebsd.vmbhyve/metadata.json" ]; then
	updates="$localbase/share/plasma/shells/org.kde.plasma.desktop/contents/updates"
	install -d -m 0755 "$updates"
	install -m 0444 "$assets/plasma-panel.js" "$updates/freebsd-vmbhyve-panel.js"
fi
install -m 0444 "$assets/org.freebsd.desktop.policy" "$localbase/share/polkit-1/actions/org.freebsd.desktop.policy"
install -d -m 0755 "$localbase/share/polkit-1/rules.d"
install -m 0444 "$assets/adamantium-falkon.rules" "$localbase/share/polkit-1/rules.d/50-adamantium-falkon.rules"
install -m 0555 "$assets/session.sh" "$localbase/libexec/freebsd-desktop/session"
install -m 0555 "$assets/desktop-graphics.sh" "$localbase/etc/rc.d/desktop_graphics"
# A standalone rc.conf.d/sddm file belongs to the administrator.
sddm_rc="$localbase/etc/rc.conf.d/sddm"
if [ ! -L "$sddm_rc" ] && { [ ! -e "$sddm_rc" ] || [ -d "$sddm_rc" ]; }; then
	mkdir -p "$sddm_rc"
	install -m 0444 "$assets/sddm-egl.sh" "$sddm_rc/90-adamantium-egl"
	install -m 0444 "$assets/sddm-shutdown.sh" "$sddm_rc/91-adamantium-shutdown"
fi
for entry in disks bluetooth gaming vmcenter quick-launch appimage communications host-settings adamantium; do
	install -m 0644 "$assets/$entry.desktop" "$localbase/share/applications/freebsd-$entry.desktop"
done
# Retain the verified media for offline use after the installer is ejected.
# The cache is data only. No service, driver or app is installed by default.
akita_cache="$localbase/share/adamantium/akita"
if [ -r /usr/freebsd-akita/manifest.json ]; then
	install -d -m 0755 "$localbase/share/adamantium"
	[ ! -L "$akita_cache" ] || fail 'Akita Labs cache must be a directory'
	if [ ! -e "$akita_cache" ]; then
		tmp_akita=$(mktemp -d "$localbase/share/adamantium/.akita.XXXXXX")
		cp -R /usr/freebsd-akita/. "$tmp_akita/"
		chmod 0755 "$tmp_akita"
		mv "$tmp_akita" "$akita_cache"
	fi
	install -m 0444 "$assets/AKITA-EVALUATION.txt" "$localbase/share/adamantium/"
	in_target /usr/local/bin/python3 -I /usr/local/libexec/freebsd-desktop/akitaoffline.py verify ||
	    fail 'unable to verify Akita Labs installation files'
fi
if [ -n "${BSDINSTALL_AKITA_APPS:-}" ]; then
	(
		set -f
		for app in $BSDINSTALL_AKITA_APPS; do
			case "$app" in
			wais|ospreyvr|supermodem|decepticon|t150) ;;
			*) fail 'invalid Akita Labs selection' ;;
			esac
			if [ ! -f "$target/var/db/adamantium-akita/$app" ]; then
				in_target /usr/local/bin/akita-labs-launch install "$app" ||
				    fail "unable to install $app"
			fi
		done
	)
fi
install -m 0644 "$assets/akita-labs.menu" "$localbase/etc/xdg/menus/applications-merged/akita-labs.menu"
install -m 0644 "$assets/akita-labs.directory" "$localbase/share/desktop-directories/akita-labs.directory"
for entry in akita-labs akita-wais akita-t150 akita-ospreyvr akita-supermodem akita-decepticon; do
	install -m 0644 "$assets/$entry.desktop" "$localbase/share/applications/freebsd-$entry.desktop"
done
# Retain existing pinned launchers while presenting a single menu entry.
legacy_entry="$localbase/share/applications/freebsd-adamanium.desktop"
if [ -f "$legacy_entry" ]; then
	legacy_tmp=$(mktemp "$localbase/share/applications/.adamantium.XXXXXX")
	install -m 0644 "$assets/adamantium.desktop" "$legacy_tmp"
	printf '\nNoDisplay=true\n' >> "$legacy_tmp"
	# Replace the old entry itself, including a previous symlink.
	mv -f "$legacy_tmp" "$legacy_entry"
fi
install -m 0644 "$assets/session.desktop" "$localbase/etc/xdg/autostart/freebsd-desktop.desktop"
install -m 0555 "$assets/systemmonitor.py" "$localbase/libexec/freebsd-desktop/systemmonitor"
face="$localbase/share/ksysguard/sensorfaces/org.adamantium.applications"
install -d -m 0755 "$face/contents/ui"
install -m 0644 "$assets/monitor-applications.json" "$face/metadata.json"
install -m 0644 "$assets/monitor-applications.faceproperties" "$face/contents/faceproperties"
install -m 0644 "$assets/Applications.qml" "$face/contents/ui/FullRepresentation.qml"
install -m 0644 "$assets/ApplicationGroups.js" "$face/contents/ui/"
ln -sfn FullRepresentation.qml "$face/contents/ui/CompactRepresentation.qml"
face="$localbase/share/ksysguard/sensorfaces/org.adamantium.memory"
install -d -m 0755 "$face/contents/ui"
install -m 0644 "$assets/monitor-memory.json" "$face/metadata.json"
install -m 0644 "$assets/monitor-applications.faceproperties" "$face/contents/faceproperties"
install -m 0644 "$assets/Memory.qml" "$face/contents/ui/FullRepresentation.qml"
install -m 0644 "$assets/MemorySample.js" "$face/contents/ui/"
ln -sfn FullRepresentation.qml "$face/contents/ui/CompactRepresentation.qml"
install -m 0644 "$assets/systemmonitor.desktop" "$localbase/etc/xdg/autostart/adamantium-systemmonitor.desktop"
install -m 0644 "$assets/pulse.conf" "$localbase/etc/pulse/client.conf.d/90-desktop.conf"
sh "$assets/appearance/install.sh" "${target:-/}" || fail 'unable to install Adamantium desktop artwork and defaults'
if [ -f "$localbase/share/adamantium/start.html" ]; then
	in_target /usr/local/bin/python3 -I /usr/share/bsdinstall/desktop/browserpages.py ||
	    fail 'unable to build the offline Adamantium browser guides'
fi
if [ -f "$target/usr/share/misc/adamantium-release" ]; then
	sh "$assets/install-discover.sh" "${target:-/}" || fail 'unable to install Adamantium Discover and package policy'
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
for toolkit in gtk-3.0 gtk-4.0; do
	install -d -m 0755 "$localbase/etc/$toolkit"
	settings="$localbase/etc/$toolkit/settings.ini"
	# Only migrate the exact old dark-only default. Respect local overrides.
	if [ ! -L "$settings" ] && { [ ! -e "$settings" ] ||
	    printf '%s\n' '[Settings]' 'gtk-application-prefer-dark-theme=1' | cmp -s - "$settings"; }; then
		install -m 0644 "$assets/gtk-settings.ini" "$settings"
	fi
done

# The base HID daemon can start before any Bluetooth input devices are paired.
if [ ! -e "$target/etc/bluetooth/bthidd.conf" ] && [ ! -L "$target/etc/bluetooth/bthidd.conf" ]; then
	install -d -m 0755 "$target/etc/bluetooth"
	(umask 077; set -C; : > "$target/etc/bluetooth/bthidd.conf")
fi
in_target /usr/sbin/sysrc dbus_enable=YES linux_enable=YES \
    hcsecd_enable=YES sdpd_enable=YES bthidd_enable=YES desktop_sleep_enable=YES \
    adamantium_tor_enable=YES
in_target /usr/local/bin/python3 -I /usr/local/libexec/freebsd-desktop/devices.py --configure
if [ "$arch" = amd64 ] && [ -r "$target/boot/kernel/linux_ntsync.ko" ]; then
	in_target /usr/sbin/sysrc 'kld_list+=linux_ntsync'
fi
install -d -m 0755 "$target/boot/loader.conf.d"
if [ ! -e "$target/boot/loader.conf.d/desktop-power.conf" ]; then
	printf 'hw.acpi.suspend_require_ack="1"\n' > "$target/boot/loader.conf.d/desktop-power.conf"
fi
# On bare metal, set up login only after all required packages and tools exist.
in_target /usr/local/libexec/freebsd-desktop/plasma-login "$session"
if [ -f "$target/boot/loader.conf.d/desktop-appearance.conf" ] &&
    ! grep -Eq '^[[:space:]]*rc_startmsgs[[:space:]]*=' \
    "$target/etc/rc.conf" "$target/etc/rc.conf.local" 2>/dev/null; then
	# Suppress routine service announcements only. Keep warnings and errors.
	in_target /usr/sbin/sysrc rc_startmsgs=NO
fi
in_target /usr/sbin/sysrc desktop_graphics_enable=YES sddm_enable=YES
if [ "$extra_failed" -ne 0 ]; then
	fail 'desktop installed with incomplete graphics, firmware, streaming or communications packages. Retry the profile'
fi
printf 'Desktop profile installed. The display manager starts at the next boot.\n'
