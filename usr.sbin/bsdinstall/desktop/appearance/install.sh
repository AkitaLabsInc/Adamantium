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
login="$share/sddm/themes/adamantium"
style="$share/plasma/desktoptheme/adamantium"
icons="$share/icons/Adamantium"
lock="$share/plasma/wallpapers/org.adamantium.eclipse"
brand="$share/adamantium"
updates="$share/plasma/shells/org.kde.plasma.desktop/contents/updates"
install -d -m 0755 \
    "$share/icons/hicolor/scalable/apps" "$share/icons/hicolor/24x24/apps" \
    "$share/icons/hicolor/48x48/apps" "$share/icons/hicolor/128x128/apps" \
    "$share/icons/hicolor/256x256/apps" "$share/color-schemes" \
    "$login" "$brand/xdg" "$xdg/plasma-workspace/env" "$base/etc/sddm.conf.d"

# Plasma selects a resolution using the package's display geometry.
install -m 0644 "$src/themes" "$brand/"
# The optional last column shares one artwork package across palettes.
for name in Eclipse $(awk -F '|' '{ n = $11 ? $11 : $1; if (!seen[n]++) print n }' "$src/themes"); do
    wallpaper="$share/wallpapers/Adamantium$name"
    install -d -m 0755 "$wallpaper/contents/images"
    case "$name" in
    Veil|Tide|Eclipse) sizes="1920x1080 2560x1440 3840x2160 7680x4320" ;;
    *) sizes=3840x2160 ;;
    esac
    for size in $sizes; do
        install -m 0644 "$src/Adamantium$name-$size.jpg" "$wallpaper/contents/images/$size.jpg"
    done
    cat > "$wallpaper/metadata.json" <<JSON
{
    "KPlugin": {
        "Id": "Adamantium$name",
        "Name": "Adamantium $name",
        "Authors": [{"Name": "Akita Labs Inc."}]
    }
}
JSON
done
install -m 0644 "$src/adamantium.svg" "$share/icons/hicolor/scalable/apps/"
# Use a new icon ID so earlier monochrome variants cannot mask the publisher's mark.
install -m 0644 "$src/Akita-Logo.png" "$share/icons/hicolor/256x256/apps/akita-labs-inc.png"
for icon in akita-decepticon akita-ospreyvr akita-wais; do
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
install -m 0644 "$src/../adamantium-appearance.desktop" "$share/applications/org.adamantium.appearance.desktop"
install -m 0644 "$src/adamantium-search.svg" "$share/icons/hicolor/scalable/apps/"
# Each family owns its app, device and place icons. Its matching Studio
# theme supplies system symbols and the platform fallback chain.
install -m 0644 "$src/icon-styles" "$src/app-icon-credits" "$brand/"
# Keep only the launcher names, display name and group in the gallery index.
cut -d '|' -f 2,6,7 "$src/app-icons" > "$brand/app-icons"
while IFS='|' read -r family description scenes; do
    for mode in Dark Light; do
        suffix=
        light=0
        if [ "$mode" = Light ]; then suffix=Light; light=1; fi
        parent=Adamantium$suffix
        id=Adamantium$family$suffix
        if [ "$family" = Studio ]; then id=$parent; fi
        path="$share/icons/$id"
        install -d -m 0755 "$path"
        if [ "$family" != Studio ]; then
            sed -e "s/^Name=.*/Name=Adamantium $family $mode/" \
                -e "s/^Comment=.*/Comment=$description/" \
                -e "s/^Inherits=.*/Inherits=$parent,Adwaita,AdwaitaLegacy,hicolor/" \
                -e 's@,status$@@' -e '/^\[status\]/,$d' "$src/index.theme" > "$path/index.theme"
        fi
        if [ "$mode" = Light ] && [ "$family" != Line ]; then
            if [ "$family" = Studio ]; then continue; fi
            ln -sfn "../Adamantium$family/scalable" "$path/scalable"
            continue
        fi
        install -d -m 0755 "$path/scalable/apps" "$path/scalable/places" "$path/scalable/devices"
        awk -v style="$family" -v light="$light" -v root="$path/scalable" \
            -f "$src/icons.awk" "$src/icon-library" "$src/app-icons"
    done
done < "$src/icon-styles"
# Each family includes the five app emblems. The original Akita artwork
# (including the full WAIS wordmark) stays in hicolor.
# Studio retains the detailed full-color illustrations for pinned apps.
install -m 0644 "$src/adamantium-search.svg" "$icons/scalable/apps/"
install -m 0644 "$src/index.theme" "$icons/"
for icon in adamantium-vm org.kde.dolphin utilities-terminal utilities-system-monitor \
    plasmadiscover preferences-system preferences-system-network system-software-update; do
    install -m 0644 "$src/$icon.svg" "$icons/scalable/apps/"
done
install -m 0644 "$src/org.kde.dolphin.svg" "$icons/scalable/apps/krusader_user.svg"
install -m 0644 "$src/adamantium-app.svg" "$icons/scalable/apps/adamantium.svg"
install -m 0644 "$src/adamantium-vm.svg" "$share/icons/hicolor/scalable/apps/"
install -m 0644 "$src/adamantium-vm.svg" "$icons/scalable/apps/vm-bhyve.svg"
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
# Use the same geometry for both palettes. Each theme has a readable fallback
# color for applications that do not implement KDE's SVG color substitution.
install_symbols()
{
    variant=$1
    case "$variant" in
    Adamantium) ink="#eff3fa" ;;
    AdamantiumLight) ink="#242832" ;;
    esac
    directory="$share/icons/$variant/status"
    install -d -m 0755 "$directory"
    while IFS='|' read -r names path; do
        set -- $names
        cat > "$directory/$1.svg" <<SVG
<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">
  <path d="$path" fill="none" stroke="$ink" stroke-width="1.9" stroke-linejoin="round" stroke-linecap="round"/>
</svg>
SVG
        for symbol in "$@"; do
            if [ "$symbol" != "$1" ]; then
                ln -sfn "$1.svg" "$directory/$symbol.svg"
            fi
            ln -sfn "$1.svg" "$directory/$symbol-symbolic.svg"
        done
    done < "$src/symbols"
}
install_symbols Adamantium
install_symbols AdamantiumLight
while IFS='|' read -r name start end path; do
    cat > "$icons/scalable/apps/adamantium-$name.svg" <<SVG
<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">
  <defs><linearGradient id="face" x1=".25" y1="0" x2=".65" y2="1">
    <stop stop-color="$start"/><stop offset="1" stop-color="$end"/>
  </linearGradient></defs>
  <rect x="3" y="4" width="58" height="58" rx="15" fill="#080b10" fill-opacity=".45"/>
  <rect x="3" y="3" width="58" height="58" rx="15" fill="url(#face)"/>
  <rect x="4" y="4" width="56" height="56" rx="14" fill="none" stroke="#fff" stroke-opacity=".3"/>
  <path d="$path" fill="none" stroke="#fff" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
</svg>
SVG
done < "$src/settings-icons"
install -m 0644 "$src/desktoptheme.json" "$style/metadata.json"
install -m 0644 "$src/style.conf" "$style/plasmarc"
install -m 0644 "$src/panel.svg" "$style/widgets/panel-background.svg"
install -m 0644 "$src/tasks.svg" "$style/widgets/tasks.svg"
# Use the same corners, floating insets and transparent shadow tiles when
# Plasma disables translucency. Only the panel background becomes opaque.
sed '/class="ColorScheme-Background"/s/ fill-opacity="[^"]*"//g' \
    "$src/panel.svg" > "$style/opaque/widgets/panel-background.svg"
for frame in dialogs/background widgets/tooltip; do
    install -m 0644 "$src/popup.svg" "$style/$frame.svg"
    install -m 0644 "$src/opaque.svg" "$style/opaque/$frame.svg"
done
install -m 0644 "$src/lock.json" "$lock/metadata.json"
install -m 0644 "$src/LockWallpaper.qml" "$lock/contents/ui/main.qml"
install -d -m 0755 "$updates"
# Superseded updates must not run for accounts that have not logged in yet.
rm -f "$updates/adamantium-dock-pins.js" "$updates/adamantium-dock-pins-v2.js" \
    "$updates/freebsd-vmbhyve-panel.js"
install -m 0444 "$src/trash-panel.js" "$updates/adamantium-trash-panel.js"
install -m 0444 "$src/panel-state.js" "$brand/panel-state.js"
install -m 0444 "$src/topbar-launchers.js" "$brand/topbar-launchers.js"
# Plasma records completed update filenames separately for each account.
install -m 0444 "$src/dock-pins.js" "$updates/adamantium-dock-pins-v3.js"
install -m 0444 "$src/start-menu.js" "$updates/adamantium-start-menu-v2.js"
install -m 0644 "$src/Signature.qml" "$login/"
# The original IDs remain valid for existing dark and light accounts.
# Each package supplies its own splash destination. Applying a look never
# requires replacing an existing panel layout.
install -m 0644 "$src/Adamantium.colors" "$share/color-schemes/"
while IFS='|' read -r scene id scheme mode description window view button accent selection artwork; do
    artwork=${artwork:-$scene}
    package="$share/plasma/look-and-feel/$id"
    contents="$package/contents"
    install -d -m 0755 "$contents/layouts" "$contents/previews" "$contents/splash"
    case "$mode" in
    Dark) icons=Adamantium ;;
    Light) icons=AdamantiumLight ;;
    *) exit 1 ;;
    esac
    family=$(awk -F '|' -v scene="$scene" 'index(" " $3 " ", " " scene " ") {print $1}' "$src/icon-styles")
    [ -n "$family" ] || exit 1
    collection=$icons
    if [ "$family" != Studio ]; then collection=Adamantium$family${icons#Adamantium}; fi
    sed -e "s/org.adamantium.desktop.original/$id/" -e "s/Adamantium Original/Adamantium $scene/" \
        -e "s/Veil with graphite and copper/$description/" "$src/metadata.json" > "$package/metadata.json"
    sed -e "s/^Theme=Adamantium$/Theme=$collection/" -e "s/^ColorScheme=.*/ColorScheme=$scheme/" \
        -e "s/^Image=.*/Image=Adamantium$artwork/" -e "s/^Theme=org.adamantium.desktop.original$/Theme=$id/" \
        "$src/defaults" > "$contents/defaults"
    sed "s/readonly property string scene: .*/readonly property string scene: \"$artwork\"/" \
        "$src/Splash.qml" > "$contents/splash/Splash.qml"
    install -m 0644 "$src/Signature.qml" "$contents/splash/"
    install -m 0644 "$src/desktop-layout.js" "$contents/layouts/org.kde.plasma.desktop-layout.js"
    install -m 0644 "$src/preview-$scene.png" "$contents/previews/preview.png"
    ln -sfn "../../../../../wallpapers/Adamantium$artwork/contents/images/3840x2160.jpg" \
        "$contents/previews/fullscreenpreview.jpg"

    # Reuse the light and dark contrast rules and accessibility colors.
    # Keep the default scheme byte-identical to the system-wide kdeglobals.
    if [ "$scheme" != Adamantium ]; then
        awk -v scene="$scene" -v scheme="$scheme" -v window="$window" -v view="$view" \
            -v button="$button" -v accent="$accent" -v selection="$selection" \
            -f "$src/palette.awk" "$src/$icons.colors" > "$share/color-schemes/$scheme.colors"
    fi
done < "$src/themes"
install -m 0644 "$src/Main.qml" "$src/metadata.desktop" "$src/theme.conf" "$login/"
ln -sfn ../../../wallpapers/AdamantiumEclipse/contents/images/1920x1080.jpg "$login/preview.jpg"

install -m 0644 "$src/adamantium-launcher.js" "$updates/"

# User configuration has priority. Do not rewrite files owned by packages,
# follow a local symlink, or reset preferences on subsequent installs.
install -m 0644 "$src/kcm-about-distrorc" "$brand/xdg/"
# A distribution fallback below user and administrator MIME associations.
# Leave the package's translated launcher and private-window action intact.
if [ -x "$base/bin/falkon" ] && [ -f "$share/applications/org.kde.falkon.desktop" ]; then
    plugin="$share/falkon/plugins/adamantiumstart"
    install -d -m 0755 "$brand/applications" "$plugin"
    install -m 0644 "$src/FalkonStart.qml" "$plugin/main.qml"
    install -m 0644 "$src/falkon-start.desktop" "$plugin/metadata.desktop"
    install -m 0644 "$src/mimeapps.list" "$brand/applications/"
    install -m 0644 "$src/start.html" "$src/start.js" "$src/brave-search.xml" \
        "$src/bing-search.xml" "$brand/"
fi
# Open our style and global theme by ID. Keep KDE's translations and
# the original package launchers intact.
explorer_launcher()
{
    entry="$share/applications/org.kde.plasma.$1.desktop"
    [ -x "$base/bin/$2" ] && grep -qsx "Exec=$2" "$entry" || return 0
    install -d -m 0755 "$brand/applications"
    sed "s/^Exec=$2$/Exec=$2 $3/" "$entry" > "$brand/applications/${entry##*/}"
}
explorer_launcher themeexplorer plasmathemeexplorer "--theme adamantium"
explorer_launcher lookandfeelexplorer lookandfeelexplorer "--lookandfeel org.adamantium.desktop.original"
install -d -m 0755 "$base/libexec/freebsd-desktop"
install -m 0555 "$src/kwin-framebuffer.sh" "$base/libexec/freebsd-desktop/kwin-framebuffer"
install -m 0644 "$src/adamantium-env.sh" "$xdg/plasma-workspace/env/"
absent()
{
    [ ! -e "$1" ] && [ ! -L "$1" ]
}
for name in kscreenlockerrc ksplashrc plasmarc kcminputrc kwinrc krunnerrc plasmanotifyrc; do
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
