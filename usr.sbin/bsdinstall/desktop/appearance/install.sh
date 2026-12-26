#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Install only the graphical profile's data. All paths used inside the
# running desktop are relative to the target, never the installer mount.
set -eu
umask 022
[ "$#" = 1 ] || exit 64
case "$1" in /*) base=${1%/}/usr/local ;; *) exit 64 ;; esac
src=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
share="$base/share"
xdg="$base/etc/xdg"
theme="$share/plasma/look-and-feel/org.adamantium.desktop"
login="$share/sddm/themes/adamantium"
brand="$share/adamantium"
install -d -m 0755 "$theme/contents/splash" "$theme/contents/previews" \
    "$share/icons/hicolor/scalable/apps" "$share/color-schemes" \
    "$login" "$brand/xdg" "$xdg/plasma-workspace/env" "$base/etc/sddm.conf.d"

# Plasma selects a resolution using the package's display geometry.
for name in Veil Tide Eclipse; do
    wallpaper="$share/wallpapers/Adamantium$name"
    install -d -m 0755 "$wallpaper/contents/images"
    for size in 1920x1080 2560x1440 3840x2160 7680x4320; do
        install -m 0644 "$src/Adamantium$name-$size.jpg" "$wallpaper/contents/images/$size.jpg"
    done
    cat > "$wallpaper/metadata.json" <<JSON
{
    "KPlugin": {
        "Id": "Adamantium$name",
        "Name": "Adamantium $name",
        "Authors": [{"Name": "Adamantium"}]
    }
}
JSON
done
install -m 0644 "$src/adamantium.svg" "$share/icons/hicolor/scalable/apps/"
install -m 0644 "$src/Adamantium.colors" "$share/color-schemes/"
install -m 0644 "$src/metadata.json" "$theme/"
install -m 0644 "$src/defaults" "$theme/contents/"
install -m 0644 "$src/Splash.qml" "$theme/contents/splash/"
ln -sfn ../../../../../wallpapers/AdamantiumVeil/contents/images/1920x1080.jpg \
    "$theme/contents/previews/fullscreenpreview.jpg"
install -m 0644 "$src/Main.qml" "$src/metadata.desktop" "$src/theme.conf" "$login/"
ln -sfn ../../../wallpapers/AdamantiumEclipse/contents/images/1920x1080.jpg "$login/preview.jpg"

updates="$share/plasma/shells/org.kde.plasma.desktop/contents/updates"
install -d -m 0755 "$updates"
install -m 0644 "$src/adamantium-launcher.js" "$updates/"

# User configuration has priority. Do not rewrite files owned by packages,
# follow a local symlink, or reset preferences on subsequent installs.
install -m 0644 "$src/kcm-about-distrorc" "$brand/xdg/"
install -m 0644 "$src/adamantium-env.sh" "$xdg/plasma-workspace/env/"
absent()
{
    [ ! -e "$1" ] && [ ! -L "$1" ]
}
if absent "$xdg/kscreenlockerrc"; then
    install -m 0644 "$src/kscreenlockerrc" "$xdg/kscreenlockerrc"
fi
if absent "$xdg/kdeglobals"; then
    candidate=$(mktemp "$xdg/.adamantium.XXXXXX")
    trap 'rm -f "$candidate"' EXIT
    cat "$src/Adamantium.colors" "$src/../kdeglobals" > "$candidate"
    chmod 0644 "$candidate"
    mv "$candidate" "$xdg/kdeglobals"
    trap - EXIT
fi
if absent "$base/etc/sddm.conf.d/90-desktop.conf"; then
    install -m 0644 "$src/../sddm.conf" "$base/etc/sddm.conf.d/90-desktop.conf"
fi
