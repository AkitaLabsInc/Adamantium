#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Install the Workstation software center without replacing KDE-owned files.
set -eu
umask 022
[ "$#" = 1 ] || exit 64
case "$1" in /*) target=${1%/} ;; *) exit 64 ;; esac
src=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
base="$target/usr/local"
brand="$base/share/adamantium"
helper="$base/libexec/freebsd-desktop"
sh "$src/install-package-policy.sh" "$1"
install -d -m 0755 "$base/bin" "$helper" "$brand/applications" "$brand/xdg/autostart" \
    "$base/share/applications" "$base/share/polkit-1/actions" "$base/etc/xdg/plasma-workspace/env"
install -m 0555 "$src/discover.py" "$base/bin/adamantium-discover"
install -m 0444 "$src/desktoptheme.py" "$helper/"
install -m 0555 "$src/portsapps.py" "$src/releasecheck.py" "$src/packageguard.py" "$src/platformfiles.py" "$helper/"
install -m 0444 "$src/org.adamantium.software.policy" "$base/share/polkit-1/actions/"
install -m 0644 "$src/updates.desktop" "$base/share/applications/freebsd-updates.desktop"

# Match the installed service IDs so existing pins and URL associations work.
# Preserve translations and the file/URL field codes from both Plasma branches.
for entry in org.kde.discover org.kde.discover.urlhandler; do
	vendor="$base/share/applications/$entry.desktop"
	[ -f "$vendor" ] || continue
	tmp=$(mktemp "$brand/applications/.$entry.XXXXXXXX")
	sed -e 's|^Exec=plasma-discover --mode update$|Exec=/usr/local/bin/adamantium-discover --updates|' \
	    -e 's|^Exec=plasma-discover |Exec=/usr/local/bin/adamantium-discover |' \
	    -e 's|^Actions=Updates;$|Actions=Updates;Addons;|' "$vendor" > "$tmp"
	grep -q '^Exec=/usr/local/bin/adamantium-discover %' "$tmp" || {
		echo "Cannot identify the Discover launcher in $vendor" >&2
		rm -f "$tmp"
		exit 1
	}
	cat >> "$tmp" <<'EOF'

[Desktop Action Addons]
Name=Plasma Add-ons
Icon=preferences-desktop
Exec=/usr/local/bin/adamantium-discover --addons
EOF
	chmod 0644 "$tmp"
	mv -f "$tmp" "$brand/applications/$entry.desktop"
done
# Suppress PackageKit's generic OS-upgrade prompt. Use the guarded Ports helper for apps.
cat > "$brand/xdg/autostart/org.kde.discover.notifier.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Discover Notifier
Hidden=true
EOF
install -m 0644 "$src/appearance/adamantium-env.sh" "$base/etc/xdg/plasma-workspace/env/"
