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
style="$share/plasma/desktoptheme/adamantium"
icons="$share/icons/Adamantium"
lock="$share/plasma/wallpapers/org.adamantium.eclipse"
brand="$share/adamantium"
updates="$share/plasma/shells/org.kde.plasma.desktop/contents/updates"
install -d -m 0755 "$theme/contents/splash" \
    "$share/icons/hicolor/scalable/apps" "$share/icons/hicolor/24x24/apps" \
    "$share/icons/hicolor/48x48/apps" "$share/icons/hicolor/128x128/apps" \
    "$share/icons/hicolor/256x256/apps" "$share/color-schemes" \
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
for icon in akita-labs akita-decepticon akita-ospreyvr akita-wais; do
    install -m 0644 "$src/$icon.svg" "$share/icons/hicolor/scalable/apps/"
done
for size in 24 48 128; do
    install -m 0644 "$src/akita-t150-$size.png" "$share/icons/hicolor/${size}x${size}/apps/akita-t150.png"
done
install -m 0644 "$src/akita-supermodem.png" "$share/icons/hicolor/256x256/apps/"
install -d -m 0755 "$icons/scalable/apps" "$icons/scalable/devices" "$icons/scalable/places" \
    "$style/widgets" "$style/dialogs" \
    "$style/opaque/widgets" "$style/opaque/dialogs" "$lock/contents/ui"
window="$share/kwin/decorations/org.adamantium.window"
workspace="$share/plasma/plasmoids/org.adamantium.workspace"
install -d -m 0755 "$window/contents/ui" "$workspace/contents/ui" "$share/applications" "$share/kglobalaccel"
install -m 0644 "$src/window.json" "$window/metadata.json"
install -m 0644 "$src/Window.qml" "$window/contents/ui/main.qml"
install -m 0644 "$src/workspace.json" "$workspace/metadata.json"
install -m 0644 "$src/Workspace.qml" "$workspace/contents/ui/main.qml"
install -m 0644 "$src/display.svg" "$workspace/contents/ui/"
for directory in applications kglobalaccel; do
    install -m 0644 "$src/search.desktop" "$share/$directory/org.adamantium.search.desktop"
done
controls="$share/plasma/plasmoids/org.adamantium.controls"
install -d -m 0755 "$controls/contents/ui"
install -m 0644 "$src/controls.json" "$controls/metadata.json"
install -m 0644 "$src/Controls.qml" "$controls/contents/ui/main.qml"
for file in ControlPanel Level Sound Brightness; do
    install -m 0644 "$src/$file.qml" "$controls/contents/ui/"
done
install -m 0644 "$src/focus.svg" "$src/capture.svg" "$src/display.svg" "$src/notifications.svg" \
    "$src/wifi.svg" "$controls/contents/ui/"
quicklaunch="$share/plasma/plasmoids/org.adamantium.quicklaunch"
install -d -m 0755 "$quicklaunch/contents/ui"
install -m 0644 "$src/quicklaunch.json" "$quicklaunch/metadata.json"
install -m 0644 "$src/QuickLaunch.qml" "$quicklaunch/contents/ui/main.qml"
install -m 0644 "$src/network.desktop" "$share/applications/org.adamantium.network.desktop"
install -m 0644 "$src/adamantium-search.svg" "$share/icons/hicolor/scalable/apps/"
install -m 0644 "$src/adamantium-search.svg" "$icons/scalable/apps/"
install -m 0644 "$src/index.theme" "$icons/"
for icon in adamantium-vm org.kde.dolphin utilities-terminal utilities-system-monitor \
    plasmadiscover preferences-system preferences-system-network system-software-update; do
    install -m 0644 "$src/$icon.svg" "$icons/scalable/apps/"
done
install -m 0644 "$src/org.kde.dolphin.svg" "$icons/scalable/apps/krusader_user.svg"
install -m 0644 "$src/adamantium-app.svg" "$icons/scalable/apps/adamantium.svg"
install -m 0644 "$src/adamantium-vm.svg" "$share/icons/hicolor/scalable/apps/"
for icon in camera-photo camera-web drive-removable-media-usb media-flash-sd printer; do
    install -m 0644 "$src/$icon.svg" "$icons/scalable/devices/"
done
install -m 0644 "$src/user-trash.svg" "$src/user-trash-full.svg" "$icons/scalable/places/"
# Solid and the printing tools also use these more specific device names.
ln -sfn media-flash-sd.svg "$icons/scalable/devices/media-flash-sd-mmc.svg"
ln -sfn drive-removable-media-usb.svg "$icons/scalable/devices/drive-removable-media-usb-pendrive.svg"
ln -sfn printer.svg "$icons/scalable/devices/cupsprinter.svg"
# Share the full-color artwork. Symbolic fallbacks need the matching contrast.
install -d -m 0755 "$share/icons/AdamantiumLight"
install -m 0644 "$src/index-light.theme" "$share/icons/AdamantiumLight/index.theme"
ln -sfn ../Adamantium/scalable "$share/icons/AdamantiumLight/scalable"
install -m 0644 "$src/desktoptheme.json" "$style/metadata.json"
install -m 0644 "$src/style.conf" "$style/plasmarc"
install -m 0644 "$src/panel.svg" "$style/widgets/panel-background.svg"
install -m 0644 "$src/tasks.svg" "$style/widgets/tasks.svg"
install -m 0644 "$src/opaque.svg" "$style/opaque/widgets/panel-background.svg"
for frame in dialogs/background widgets/tooltip; do
    install -m 0644 "$src/popup.svg" "$style/$frame.svg"
    install -m 0644 "$src/opaque.svg" "$style/opaque/$frame.svg"
done
install -m 0644 "$src/lock.json" "$lock/metadata.json"
install -m 0644 "$src/LockWallpaper.qml" "$lock/contents/ui/main.qml"
install -d -m 0755 "$updates"
install -m 0444 "$src/trash-panel.js" "$updates/adamantium-trash-panel.js"
install -m 0444 "$src/panel-state.js" "$brand/panel-state.js"
install -m 0444 "$src/topbar-launchers.js" "$brand/topbar-launchers.js"
# Plasma records completed update filenames separately for each account.
install -m 0444 "$src/start-menu.js" "$updates/adamantium-start-menu-v2.js"
install -m 0644 "$src/Signature.qml" "$login/"
install -m 0644 "$src/Signature.qml" "$theme/contents/splash/"
install -m 0644 "$src/Adamantium.colors" "$src/AdamantiumLight.colors" "$share/color-schemes/"
install -m 0644 "$src/Splash.qml" "$theme/contents/splash/"
# Keep the installed dark theme ID and share its splash across both palettes.
install_look_and_feel()
{
    install -d -m 0755 "$1/contents/layouts" "$1/contents/previews"
    install -m 0644 "$src/metadata$2.json" "$1/metadata.json"
    install -m 0644 "$src/defaults$2" "$1/contents/defaults"
    install -m 0644 "$src/desktop-layout.js" "$1/contents/layouts/org.kde.plasma.desktop-layout.js"
    install -m 0644 "$src/preview-$3.png" "$1/contents/previews/preview.png"
    ln -sfn ../../../../../wallpapers/AdamantiumVeil/contents/images/1920x1080.jpg \
        "$1/contents/previews/fullscreenpreview.jpg"
}
install_look_and_feel "$theme" "" dark
install_look_and_feel "$theme.light" "-light" light
install -m 0644 "$src/Main.qml" "$src/metadata.desktop" "$src/theme.conf" "$login/"
ln -sfn ../../../wallpapers/AdamantiumEclipse/contents/images/1920x1080.jpg "$login/preview.jpg"

install -m 0644 "$src/adamantium-launcher.js" "$updates/"

# User configuration has priority. Do not rewrite files owned by packages,
# follow a local symlink, or reset preferences on subsequent installs.
install -m 0644 "$src/kcm-about-distrorc" "$brand/xdg/"
install -d -m 0755 "$base/libexec/freebsd-desktop"
install -m 0555 "$src/kwin-framebuffer.sh" "$base/libexec/freebsd-desktop/kwin-framebuffer"
install -m 0644 "$src/adamantium-env.sh" "$xdg/plasma-workspace/env/"
absent()
{
    [ ! -e "$1" ] && [ ! -L "$1" ]
}
for name in kscreenlockerrc plasmarc breezerc kwinrc krunnerrc plasmanotifyrc; do
    if absent "$xdg/$name"; then
        install -m 0644 "$src/$name" "$xdg/$name"
    fi
done
# The LTS X11 package starts the shortcut service after KWin requests it.
# Allow the session bus to activate the packaged daemon on its first request.
accel="$share/dbus-1/services/org.kde.kglobalaccel.service"
if [ -x "$base/lib/libexec/kglobalacceld" ] && [ -x "$base/bin/kwin_x11" ] && absent "$accel"; then
    install -d -m 0755 "${accel%/*}"
    install -m 0644 "$src/org.kde.kglobalaccel.service" "$accel"
fi
if [ -x "$base/bin/kwin_x11" ] && [ -x "$base/bin/kquitapp6" ] && [ -x "$base/bin/dbus-send" ]; then
    install -d -m 0755 "$xdg/plasma-workspace/shutdown"
    install -m 0555 "$src/stop-search.sh" "$xdg/plasma-workspace/shutdown/adamantium-search.sh"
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

# Opt in only on an installed workstation with the matching loader artwork.
# Leave serial consoles, recovery and installations needing a passphrase alone.
boot=${1%/}/boot
if [ -s "$boot/images/adamantium.png" ] && [ -f "${1%/}/etc/fstab" ] &&
    absent "$boot/loader.conf.d/desktop-appearance.conf" &&
    ! grep -Eq '\.eli([[:space:]]|$)' "${1%/}/etc/fstab" &&
    ! grep -Eiq '^(geom_eli_load|geli_|vfs\.zfs\.key|splash=|boot_mute=|adamantium_quiet=)' "$boot/loader.conf" 2>/dev/null; then
    install -d -m 0755 "$boot/loader.conf.d"
    cat > "$boot/loader.conf.d/desktop-appearance.conf" <<'CONF'
# Press Space for the diagnostic menu. Remove this file for verbose startup.
adamantium_quiet="YES"
splash="/boot/images/adamantium.png"
shutdown_splash="/boot/images/adamantium.png"
CONF
fi
