#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Install the offline Plasma profile and exercise its real SDDM session."""

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import re
import secrets
import selectors
import shlex
import shutil
import subprocess
import time

from workstation_iso import AUTOBOOT_PROMPT, Console, GuestCommandError, check_console, optical_drive
from rfbclient import ConsoleSession


USER = "desktoptest"
HOME_DIR = "/home/" + USER
# Only for the desktop user on the isolated, disposable test disk.
TEST_PASSWORD = "password"
DISPLAY_KIT = "/usr/local/libexec/desktop-profile-pair"

SESSION_PROBE = """#!/bin/sh
set -eu
exec >"$HOME/desktop-profile.log" 2>&1
trap 'echo "DESKTOP_SESSION_STATUS=$?"' EXIT
set -x
test "$(id -u)" -ne 0
case "$XDG_CURRENT_DESKTOP" in *KDE*) ;; *) exit 1 ;; esac
test -w "${XDG_CONFIG_HOME:-$HOME/.config}"
test -n "$XDG_RUNTIME_DIR"
test "$(stat -f '%u:%Lp' "$XDG_RUNTIME_DIR")" = "$(id -u):700"
test -r /dev/sndstat
test -w /dev/dsp0
oss_ready()
{
    timeout 2 pw-dump | python3 -I -c '
import json, sys
classes = {props.get("media.class") for node in json.load(sys.stdin)
           if node.get("type") == "PipeWire:Interface:Node"
           and (props := node.get("info", {}).get("props", {})).get("api.freebsd-oss.dsp-path")}
sys.exit(not {"Audio/Sink", "Audio/Source"} <= classes)'
}
for attempt in $(jot 90); do
    if timeout 2 pw-cli info 0 >/dev/null 2>&1 &&
        timeout 2 wpctl status >"$HOME/wpctl.log" &&
        timeout 2 pactl info | grep -q 'Server Name: .*PipeWire' &&
        oss_ready; then
        break
    fi
    sleep 1
done
timeout 2 pw-cli info 0
timeout 3 wpctl status
timeout 3 pactl info | grep 'Server Name: .*PipeWire'
oss_ready
python3 -I -c 'from PyQt6 import QtWidgets; from PySide6 import QtDBus'
scheme=BreezeDark
if [ -r /usr/share/misc/adamantium-release ]; then
    read -r product channel build base osreldate arch ports packages commit < /usr/share/misc/adamantium-release
    test "$(freebsd-version -u)" = "$base"
    test "$(uname -s)" = FreeBSD
    test "$(uname -U)" = "$osreldate"
    if [ -f /usr/local/etc/adamantium/edition ]; then
        test /usr/local/bin/adam -ef /usr/local/bin/adamantium
        adam version | grep -F "Adamantium Workstation $product"
        test "$(adam version)" = "$(adamantium version)"
    fi
    /usr/local/sbin/adamantiumctl version | grep -F "Adamantium $product ($build, $channel)"
    /usr/local/sbin/adamantiumctl --json version | python3 -c '
import json, sys
d = json.load(sys.stdin)
assert d["kind"] == "version" and d["upstream"] == sys.argv[1]
assert d["abi"] == "FreeBSD:" + sys.argv[1].split(".")[0] + ":" + sys.argv[2]
assert d["ports"] == sys.argv[3] and d["packages"] == sys.argv[4] and d["upstream_commit"] == sys.argv[5]
' "$base" "$arch" "$ports" "$packages" "$commit"
fi
if [ -d /usr/share/bsdinstall/desktop/appearance ]; then
    scheme=Adamantium
    kreadconfig6 --file kcm-about-distrorc --group General --key Name | grep -x Adamantium
    package=org.adamantium.desktop
    if [ -d /usr/local/share/plasma/look-and-feel/org.adamantium.desktop.original ]; then
        package=org.adamantium.desktop.original
        kreadconfig6 --file ksplashrc --group KSplash --key Theme | grep -Fx "$package"
        kreadconfig6 --file kscreenlockerrc --group Greeter --key WallpaperPlugin | grep -Fx org.adamantium.eclipse
    fi
    kreadconfig6 --group KDE --key LookAndFeelPackage | grep -Fx "$package"
    test -s /usr/local/share/sddm/themes/adamantium/Main.qml
    for scene in Veil Eclipse Tide; do
        if [ -r /usr/share/misc/adamantium-release ]; then
            test -s /usr/local/share/wallpapers/Adamantium$scene/contents/images/1920x1080.jpg
        fi
        for size in 2560x1440 3840x2160 7680x4320; do
            test -s /usr/local/share/wallpapers/Adamantium$scene/contents/images/$size.jpg
        done
    done
fi
# Older qualification ISOs predate the Workstation settings modules.
if [ -f /usr/share/bsdinstall/desktop/adamantium-network.desktop ]; then
    test -s /usr/local/share/plasma/look-and-feel/org.adamantium.desktop.light/metadata.json
    test -s /usr/local/share/icons/AdamantiumLight/index.theme
    test -s /usr/local/share/color-schemes/AdamantiumLight.colors
    test -x /usr/local/libexec/freebsd-desktop/systemmonitor
    test -x /usr/local/bin/bash
    test -x /usr/local/bin/sudo
    test -s /usr/local/share/ksysguard/sensorfaces/org.adamantium.applications/contents/ui/FullRepresentation.qml
    for guest in alpine fedora-silverblue nobara steamos; do
        test -s "/usr/local/lib/vm-bhyve/os/$guest.conf"
    done
    timeout 25 /usr/local/libexec/freebsd-desktop/systemmonitor
    # System Monitor rewrites pages without comments when it saves them.
    # Check the live layout and verify the generator's stamp on fresh files.
    defaults=$(mktemp -d "$XDG_RUNTIME_DIR/monitor-test.XXXXXXXX")
    XDG_DATA_HOME="$defaults" timeout 25 /usr/local/libexec/freebsd-desktop/systemmonitor
    if [ -f /usr/share/bsdinstall/desktop/Memory.qml ]; then
        test -s /usr/local/share/ksysguard/sensorfaces/org.adamantium.memory/contents/ui/MemorySample.js
        for page in overview history; do
            grep -Fxq 'chartFace=org.adamantium.memory' "$defaults/plasma-systemmonitor/$page.page"
            ! grep -Fq 'memory/physical/used' "$defaults/plasma-systemmonitor/$page.page" || exit 1
        done
    fi
    for page in overview history applications processes; do
        grep -Fxq '[page]' \
            "${XDG_DATA_HOME:-$HOME/.local/share}/plasma-systemmonitor/$page.page"
        grep -q '^# Adamantium sensor defaults ' "$defaults/plasma-systemmonitor/$page.page"
    done
    timeout 25 systemsettings --list >"$HOME/settings-modules.log" 2>&1
    if [ -f /usr/share/bsdinstall/desktop/appearance/themes ]; then
        grep -E '^adamantium-appearance[[:space:]]' "$HOME/settings-modules.log"
        kreadconfig6 --group KDE --key widgetStyle | grep -Fx Fusion
        kreadconfig6 --file kcminputrc --group Mouse --key cursorTheme | grep -Fx Adwaita
        test -s /usr/local/share/icons/Adwaita/cursors/left_ptr
    fi
    for module in adamantium-network adamantium-vpn adamantium-devices adamantium-workstation \
        kcm_printer_manager kcm_device_automounter kcm_kamera kcm_proxy \
        kcm_about-distro kcm_lookandfeel kcm_keys kcm_kscreen kcm_pulseaudio kcm_powerdevilprofilesconfig; do
        grep -E "^$module[[:space:]]" "$HOME/settings-modules.log"
    done
    /usr/local/sbin/desktopctl workstation-json | python3 -I -c '
import json, sys
data = json.load(sys.stdin)
assert isinstance(data["connections"]["links"], list)
assert set(data["connections"]["vpn"]["available"]) == {"wireguard", "openvpn"}
assert data["connections"]["encrypted"]
assert isinstance(data["devices"]["queues"], list)
assert "Local printing available" in data["devices"]["printing"]
'
fi
kreadconfig6 --group General --key ColorScheme | grep -Fx "$scheme"
expected=$(kreadconfig6 --file /usr/local/share/color-schemes/$scheme.colors \
    --group Colors:Window --key BackgroundNormal)
test -n "$expected"
test "$(kreadconfig6 --group Colors:Window --key BackgroundNormal)" = "$expected"
for attempt in $(jot 90); do
    if timeout 3 dbus-send --session --print-reply=literal --dest=org.vm_bhyve.Plasma \\
        /org/vm_bhyve/Plasma org.vm_bhyve.Plasma.GetState >"$HOME/vm-state.log" &&
        grep -Eq '"ready"[[:space:]]*:[[:space:]]*true' "$HOME/vm-state.log"; then
        break
    fi
    sleep 1
done
cat "$HOME/vm-state.log"
grep -Eq '"ready"[[:space:]]*:[[:space:]]*true' "$HOME/vm-state.log"
test -s /usr/local/share/plasma/plasmoids/org.freebsd.vmbhyve/metadata.json
applets="${XDG_CONFIG_HOME:-$HOME/.config}/plasma-org.kde.plasma.desktop-appletsrc"
if [ -f /usr/share/bsdinstall/desktop/appearance/install.sh ] &&
    grep -Fq adamantium-dock-pins-v3.js /usr/share/bsdinstall/desktop/appearance/install.sh; then
    for attempt in $(jot 60); do
        ! grep -qsx 'plugin=org.freebsd.vmbhyve' "$applets" && break
        sleep 1
    done
    ! grep -qx 'plugin=org.freebsd.vmbhyve' "$applets"
else
    for attempt in $(jot 60); do
        grep -qsx 'plugin=org.freebsd.vmbhyve' "$applets" && break
        sleep 1
    done
    grep -x 'plugin=org.freebsd.vmbhyve' "$applets"
fi
if [ -f /usr/share/bsdinstall/desktop/appearance/Controls.qml ]; then
    for plugin in org.adamantium.controls org.kde.plasma.icontasks org.kde.plasma.kickoff; do
        grep -Fx "plugin=$plugin" "$applets"
    done
    if [ -f /usr/share/bsdinstall/desktop/appearance/QuickLaunch.qml ]; then
        timeout 30 python3 -I /usr/local/libexec/desktop_launchers.py
        if [ -f /usr/share/bsdinstall/desktop/appearance/start.html ]; then
            cmp /usr/share/bsdinstall/desktop/appearance/start.html /usr/local/share/adamantium/start.html
            for mime in text/html application/xhtml+xml x-scheme-handler/http x-scheme-handler/https; do
                timeout 10 xdg-mime query default "$mime" | grep -Fx org.kde.falkon.desktop
            done
            timeout 10 xdg-settings get default-web-browser | grep -Fx org.kde.falkon.desktop
            if [ -f /usr/share/bsdinstall/desktop/browserpages.py ]; then
                for page in apps handbook tor-session; do
                    test -s "/usr/local/share/adamantium/$page.html"
                done
                grep -q 'Adamantium Handbook' /usr/local/share/adamantium/handbook.html
                grep -q 'adamantium-browser://discover/' /usr/local/share/adamantium/apps.html
                timeout 10 xdg-mime query default x-scheme-handler/adamantium-browser | grep -Fx freebsd-browser.desktop
                test -x /usr/local/libexec/freebsd-desktop/falkon-jail
                test -x /usr/local/bin/tor
                appearance=/usr/share/bsdinstall/desktop/appearance
                if [ -f "$appearance/FalkonStart.qml" ]; then
                    plugin=/usr/local/share/falkon/plugins/adamantiumstart
                    cmp "$appearance/FalkonStart.qml" "$plugin/main.qml"
                    cmp "$appearance/falkon-start.desktop" "$plugin/metadata.desktop"
                    cmp "$appearance/../adamantium-falkon.rules" /usr/local/share/polkit-1/rules.d/50-adamantium-falkon.rules
                    grep -F 'qml:adamantiumstart' "$HOME/.config/falkon/profiles/default/settings.ini"
                fi
                ! pgrep -x tor >/dev/null || exit 1
                echo DESKTOP_BROWSER_GUIDES_PASSED
            fi
            echo DESKTOP_BROWSER_PASSED
        fi
        if [ -f /usr/share/bsdinstall/desktop/appearance/start.js ]; then
            for asset in start.js brave-search.xml bing-search.xml; do
                cmp "/usr/share/bsdinstall/desktop/appearance/$asset" "/usr/local/share/adamantium/$asset"
            done
            cmp /usr/share/bsdinstall/desktop/appearance/Akita-Logo.png /usr/local/share/icons/hicolor/256x256/apps/akita-labs-inc.png
            grep -Fx 'Exec=plasmathemeexplorer --theme adamantium' /usr/local/share/adamantium/applications/org.kde.plasma.themeexplorer.desktop
            grep -Fx 'Exec=lookandfeelexplorer --lookandfeel org.adamantium.desktop.original' /usr/local/share/adamantium/applications/org.kde.plasma.lookandfeelexplorer.desktop
            echo DESKTOP_EXPLORER_PASSED
        fi
        if [ -s /usr/share/bsdinstall/desktop/HELP.md ]; then
            /usr/local/sbin/desktopctl --help | grep 'Adamantium Workstation and Core'
            timeout 10 /usr/local/sbin/desktopctl audio
            timeout 10 adam apps --help | grep rollback
            timeout 10 adam --json network vpn list | python3 -I -c 'import json, sys; assert "profiles" in json.load(sys.stdin)'
        fi
        manuals=/usr/share/bsdinstall/desktop/manuals
        if [ -d "$manuals" ]; then
            test -s "$manuals/README.md"
            for app in wais ospreyvr supermodem decepticon t150; do
                for guide in setup user; do
                    timeout 10 adam akita manual "$app" "$guide" | cmp - "$manuals/$app-$guide.md"
                done
            done
        fi
        for action in version inventory vm plan network upgrade system update apps zfs qualify; do
            timeout 10 adam "$action" --help >/dev/null
        done
        # The session migrates an existing dock after the splash screen closes.
        for attempt in $(jot 60); do
            grep -qsx 'plugin=org.adamantium.quicklaunch' "$applets" && break
            sleep 1
        done
        grep -Fx 'plugin=org.adamantium.quicklaunch' "$applets"
        if [ -f /usr/share/bsdinstall/desktop/appearance/dock-pins.js ]; then
            appearance=/usr/share/bsdinstall/desktop/appearance
            update=adamantium-dock-pins.js
            settings=
            v3=
            if grep -Fq adamantium-dock-pins-v3.js "$appearance/install.sh"; then
                update=adamantium-dock-pins-v3.js
                v3=1
                cmp "$appearance/QuickLaunch.qml" /usr/local/share/plasma/plasmoids/org.adamantium.quicklaunch/contents/ui/main.qml
            elif grep -Fq adamantium-dock-pins-v2.js "$appearance/install.sh"; then
                update=adamantium-dock-pins-v2.js
                settings=freebsd-host-settings
                cmp "$appearance/QuickLaunch.qml" /usr/local/share/plasma/plasmoids/org.adamantium.quicklaunch/contents/ui/main.qml
            fi
            cmp "$appearance/dock-pins.js" "/usr/local/share/plasma/shells/org.kde.plasma.desktop/contents/updates/$update"
            files=org.kde.krusader
            if command -v dolphin >/dev/null; then files=org.kde.dolphin; fi
            if [ -n "$v3" ]; then
                apps="$files org.kde.falkon org.kde.konsole freebsd-vmcenter"
            else
                apps="$files org.kde.falkon org.kde.konsole freebsd-vmcenter org.kde.plasma-systemmonitor $settings"
            fi
            pins=
            for app in $apps; do
                test -s "/usr/local/share/applications/$app.desktop"
                pins="${pins:+$pins,}applications:$app.desktop"
            done
            # Compact screens leave Discover in the application menu.
            grep -Fx -e "launchers=$pins" -e "launchers=$pins,applications:org.kde.discover.desktop" "$applets"
            echo DESKTOP_DOCK_PASSED
        fi
        if grep -F 'applications:org.adamantium.search.desktop' "$applets"; then
            echo 'Search remains pinned in the dock' >&2
            exit 1
        fi
        grep -F 'url=trash:/' "$applets"
    else
        grep -F 'applications:org.adamantium.search.desktop' "$applets"
    fi
    kreadconfig6 --file kwinrc --group org.kde.kdecoration2 --key theme | grep -Fx org.adamantium.window
    kreadconfig6 --file krunnerrc --group General --key FreeFloating | grep -Fx true
    if [ -f /usr/share/bsdinstall/desktop/appearance/stop-search.sh ]; then
        test -x /usr/local/etc/xdg/plasma-workspace/shutdown/adamantium-search.sh
    fi
fi
bus_owner()
{
    timeout 5 dbus-send --session --print-reply=literal --dest=org.freedesktop.DBus \\
        /org/freedesktop/DBus org.freedesktop.DBus.GetNameOwner \\
        "string:$1"
}
agent=org.kde.polkit-kde-authentication-agent-1
for attempt in $(jot 30); do
    agent_owner=$(bus_owner "$agent") && test -n "$agent_owner" && break
    sleep 1
done
test -n "$agent_owner"
owner=
for portal in FileChooser Settings OpenURI; do
    timeout 15 dbus-send --session --print-reply --dest=org.freedesktop.portal.Desktop \\
        /org/freedesktop/portal/desktop org.freedesktop.DBus.Properties.Get \\
        string:org.freedesktop.portal.$portal string:version | grep 'uint32'
    current=$(bus_owner org.freedesktop.portal.Desktop)
    test -n "$current"
    test -z "$owner" || test "$current" = "$owner"
    owner=$current
done
# An autostart entry can finish before the first usable desktop frame.
# Check both the running shell and the same portal instance after startup.
session_log=${XDG_STATE_HOME:-$HOME/.local/state}/freebsd-desktop/session.log
offset=0
if [ -f "$session_log" ]; then
    offset=$(stat -f %z "$session_log")
fi
shell_owner=$(bus_owner org.kde.plasmashell | tr -d '[:space:]')
shell=$(pgrep -U "$(id -u)" -x plasmashell)
if [ "$1" = settled ]; then
    for attempt in $(jot 60); do
        pgrep -U "$(id -u)" -x ksplashqml >/dev/null || break
        sleep 1
    done
    ! pgrep -U "$(id -u)" -x ksplashqml >/dev/null || exit 1
    # A deliberate startup recovery must be logged for this exact shell.
    # A second replacement, a crash or a portal change still fails the run.
    current=$(pgrep -U "$(id -u)" -x plasmashell)
    if [ "$current" != "$shell" ]; then
        tail -c "+$((offset + 1))" "$session_log" | grep -Fx \\
            "Reloading Plasma shell $shell_owner after two unassigned panel checks"
        shell=$current
    fi
    sleep 5
    # Saved applet settings can look correct while a panel is still hidden.
    if [ "${XDG_SESSION_TYPE:-}" = x11 ] && [ -f /usr/share/bsdinstall/desktop/appearance/Controls.qml ]; then
        for attempt in $(jot 15); do
            panels=0
            for window in $(xprop -root _NET_CLIENT_LIST | grep -oE '0x[[:xdigit:]]+'); do
                if xprop -id "$window" _NET_WM_WINDOW_TYPE | grep -qw _NET_WM_WINDOW_TYPE_DOCK &&
                    LC_ALL=C xwininfo -id "$window" | grep -q 'Map State: IsViewable'; then
                    panels=$((panels + 1))
                fi
            done
            [ "$panels" -ge 2 ] && break
            sleep 1
        done
        if [ "$panels" -lt 2 ]; then
            echo "Expected the top panel and dock, found $panels visible panels" >&2
            xwininfo -root -tree | grep plasmashell >&2
            exit 1
        fi
    fi
fi
test "$(pgrep -U "$(id -u)" -x plasmashell)" = "$shell"
test "$(bus_owner org.freedesktop.portal.Desktop)" = "$owner"
test "$(bus_owner "$agent")" = "$agent_owner"
set +x
umask 077
printf '%s\\n' "$DBUS_SESSION_BUS_ADDRESS" > "$HOME/desktop-test-bus"
printf '%s\\n' "$XDG_RUNTIME_DIR" > "$HOME/desktop-test-runtime"
printf '%s\\n' "$DISPLAY" > "$HOME/desktop-test-display"
printf '%s\\n' "${XAUTHORITY:-$HOME/.Xauthority}" > "$HOME/desktop-test-xauth"
echo DESKTOP_SESSION_PASSED
"""


def password_hash(password):
    return subprocess.check_output(["openssl", "passwd", "-6", "-stdin"],
                                   input=password + "\n", text=True).strip()


def make_payload(args, root_hash):
    out = args.output
    stage = out / "payload"
    stage.mkdir()
    desktop_hash = password_hash(TEST_PASSWORD)
    if args.filesystem == "zfs":
        partition = """export nonInteractive=YES
export ZFSBOOT_DISKS=vtbd0
export ZFSBOOT_VDEV_TYPE=stripe
export ZFSBOOT_CONFIRM_LAYOUT=
export ZFSBOOT_POOL_NAME=zroot
export ZFSBOOT_SWAP_SIZE=2g
"""
    else:
        partition = 'PARTITIONS="vtbd0 GPT { auto freebsd-ufs / }"\n'
    graphics = "nvidia" if getattr(args, "private_nvidia", False) else "none"
    selection = getattr(args, "akita_apps", None)
    if selection is not None:
        partition += "export BSDINSTALL_AKITA_APPS=" + shlex.quote(" ".join(selection)) + "\n"
    auto = getattr(args, "default_workstation", False)
    profile = "desktop" if auto else "desktop-lts"
    session = "" if auto else "export BSDINSTALL_PLASMA_SESSION=x11\n"
    (stage / "install.conf").write_text(partition + f"""DISTRIBUTIONS="base.txz kernel.txz lib32.txz"
export BSDINSTALL_DESKTOP_PROFILE={profile}
export BSDINSTALL_DESKTOP_GRAPHICS={graphics}
{session}#!/bin/sh
set -eu
sysrc hostname=desktop-profile-test
sysrc dumpdev=NO
test -x /usr/local/bin/vm-bhyve-plasma
test -x /usr/local/bin/vmcenter
touch /root/workstation-iso-test
""")
    (stage / "account.sh").write_text(f"""#!/bin/sh
set -eu
test -f /root/workstation-iso-test
printf '%s\\n' {shlex.quote(root_hash)} | pw usermod root -H 0
if pw usershow {USER} >/dev/null 2>&1; then
    printf '%s\\n' {shlex.quote(desktop_hash)} | pw usermod {USER} -H 0
else
    printf '%s\\n' {shlex.quote(desktop_hash)} | pw useradd -n {USER} \\
        -d {HOME_DIR} -m -s /bin/sh -G wheel,video,audio,dialer -H 0
fi
# Use a fixed serial terminal size on the disposable root account.
printf '%s\\n' 'PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin' \\
    'export PATH' 'stty rows 25 cols 80' 'PS1="# "' > /root/.profile
install -m 0555 /mnt/profile-session /usr/local/libexec/desktop-profile-test
install -m 0444 /mnt/desktop_launchers.py /usr/local/libexec/desktop_launchers.py
install -d -o {USER} -g {USER} -m 0700 {HOME_DIR}/.config {HOME_DIR}/.config/autostart
install -m 0600 -o {USER} -g {USER} /mnt/probe.desktop {HOME_DIR}/.config/autostart/
""")
    if graphics == "nvidia":
        with (stage / "account.sh").open("a") as account:
            account.write("""test "$(pkg query '%v' nvidia-kmod)" = 620.85.02.1600033_1
pkg check -s nvidia-kmod
test "$(sha256 -q /boot/modules/nvidia.ko)" = de275d5f59d35ef0fa3b77d58891e0b86ec64790860f5e831654710672e9a9e2
echo NVIDIA_PACKAGE_VERIFIED
""")
    (stage / "profile-session").write_text(SESSION_PROBE)
    shutil.copyfile(Path(__file__).with_name("desktop_launchers.py"), stage / "desktop_launchers.py")
    (stage / "account.sh").chmod(0o600)
    if getattr(args, "check_hardware", False):
        shutil.copyfile(Path(__file__).with_name("hardware_page.py"), stage / "hardware_page.py")
        with (stage / "account.sh").open("a") as account:
            account.write("install -m 0444 /mnt/hardware_page.py /usr/local/libexec/hardware_page.py\n")
    if getattr(args, "check_appearance", False):
        shutil.copyfile(Path(__file__).with_name("appearance_page.py"), stage / "appearance_page.py")
        with (stage / "account.sh").open("a") as account:
            account.write("install -m 0444 /mnt/appearance_page.py /usr/local/libexec/appearance_page.py\n")
    if getattr(args, "appimage_window", None):
        shutil.copyfile(args.appimage_window, stage / "Window.AppImage")
        with (stage / "account.sh").open("a") as account:
            account.write("""pkg info -e linux-rl9-xorg-libs
install -m 0444 /mnt/Window.AppImage /usr/local/libexec/Window.AppImage
""")
    if getattr(args, "test_kernel", None):
        shutil.copyfile(args.test_kernel, stage / "kernel")
        with (stage / "account.sh").open("a") as account:
            account.write("""test "$(sysctl -n kern.vm_guest)" = kvm
install -m 0555 /mnt/kernel /boot/kernel/kernel.qa
mv /boot/kernel/kernel.qa /boot/kernel/kernel
""")
    if getattr(args, "display_pair", None):
        (stage / "display-samples").write_text(f"{args.display_samples}\n")
        (stage / "display-samples").chmod(0o444)
        if getattr(args, "display_damage", False):
            (stage / "display-damage").touch()
        if getattr(args, "display_pin_vcpus", False):
            (stage / "display-pin-vcpus").touch()
        shutil.copyfile(args.display_pair[1], stage / "BHYVE_UEFI.fd")
        if getattr(args, "display_bhyve", None):
            shutil.copyfile(args.display_bhyve, stage / "bhyve")
        for name in ("display_pair.py", "display_pair.sh"):
            shutil.copyfile(Path(__file__).with_name("cachyos") / name, stage / name)
        # Stage only the display files during single-user setup. Keeping
        # the payload CD mounted through VM startup left it to the kernel
        # to unmount during emergency shutdown after a failed probe.
        with (stage / "account.sh").open("a") as account:
            account.write(f"""kit={DISPLAY_KIT}
install -d -m 0711 "$kit"
install -m 0400 /mnt/BHYVE_UEFI.fd /mnt/display_pair.sh "$kit/"
install -m 0444 /mnt/display_pair.py /mnt/display-samples "$kit/"
if [ -f /mnt/bhyve ]; then
    install -m 0500 /mnt/bhyve "$kit/"
else
    rm -f "$kit/bhyve"
fi
for option in display-damage display-pin-vcpus; do
    if [ -f "/mnt/$option" ]; then
        install -m 0400 "/mnt/$option" "$kit/$option"
    else
        rm -f "$kit/$option"
    fi
done
""")
    timing = "early" if args.early_logout else "settled"
    (stage / "probe.desktop").write_text(f"""[Desktop Entry]
Type=Application
Name=Desktop profile regression
Exec=/usr/local/libexec/desktop-profile-test {timing}
OnlyShowIn=KDE;
Terminal=false
""")
    subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-R",
                    "-V", "DESKTOP_PROFILE_TEST", "-o",
                    out / "payload.iso", stage], check=True)


@contextmanager
def machine(args, disk, install=False, boot_handler=None, *, headless=False):
    out = args.output
    stage = "installer" if install else "installed"
    firmware = out / (stage + ".fd")
    shutil.copyfile(args.vars, firmware)
    cmd = ["qemu-system-x86_64", "-enable-kvm", "-cpu", args.cpu,
           "-smp", "4", "-m", "8192", "-machine", "q35",
           "-nic", "none", "-display", "none", "-monitor", "none",
           "-serial", "stdio",
           "-drive", f"if=pflash,format=raw,readonly=on,file={args.code}",
           "-drive", f"if=pflash,format=raw,file={firmware}",
           "-drive", f"if=virtio,format=qcow2,file={disk}"]
    if not install and getattr(args, "isolated_link", False):
        # An isolated virtual Ethernet segment with no path to the host or
        # internet. Exercise the real FreeBSD ifconfig and netstat formats.
        cmd += ["-netdev", "hubport,id=testport,hubid=0",
                "-device", "virtio-net-pci,netdev=testport"]
    if not install and getattr(args, "resolution", None):
        cmd += ["-device", "VGA,vgamem_mb=64"]
    else:
        cmd += ["-vga", "std"]
    if not headless:
        cmd += ["-device", "qemu-xhci", "-device", "usb-tablet",
                "-device", "ich9-intel-hda", "-device", "hda-duplex,audiodev=noaudio",
                "-audiodev", "none,id=noaudio"]
    payload = out / "payload.iso"
    if install:
        cmd += optical_drive(args.iso, "q35", "UEFI", payload=payload) + ["-boot", "order=d"]
    else:
        cmd += optical_drive(payload, "q35", "UEFI")
    if not install and not headless:
        cmd += ["-vnc", f"unix:{out / 'vnc.sock'}"]
    if not install and getattr(args, "display_pair", None):
        cmd[cmd.index("-smp") + 1] = "8"
        cmd[cmd.index("-m") + 1] = "16384"
        for _ in range(2):
            cmd += ["-drive", f"if=virtio,format=raw,snapshot=on,file={args.display_pair[0].absolute()}"]
    with (selectors.DefaultSelector() as selector,
          (out / (stage + ".log")).open("wb") as log,
          subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, bufsize=0) as process):
        try:
            console = Console(process, selector, log)
            if boot_handler is None:
                console.boot(install)
            else:
                boot_handler(console)
            yield console
            console.send("sync; halt -p" if install else "sync; shutdown -p now")
            if console.wait_for_exit(90):
                raise RuntimeError("QEMU did not shut down cleanly")
            check_console(out / (stage + ".log"))
        except Exception as failure:
            # Preserve diagnostic logs and the package database when the
            # test shell is still responsive after an assertion failure.
            if process.poll() is None:
                try:
                    console.send("sync; halt -p")
                    console.wait_for_exit(20)
                except (OSError, subprocess.TimeoutExpired):
                    pass
                # The original command failed before the normal post-halt
                # check. Surface any additional kernel diagnostic alongside it.
                try:
                    check_console(out / (stage + ".log"))
                except RuntimeError as diagnostic:
                    raise failure from diagnostic
            raise
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


def snapshot(reader, target, timeout=20, greeter=False, resolution=None):
    from PIL import Image

    deadline = time.monotonic() + timeout
    reader.resume_display()
    while time.monotonic() < deadline:
        result = reader.snapshot()
        if result.frame:
            frame = result.frame
            picture = Image.frombytes("RGB", (frame.width, frame.height),
                                      bytes(frame.pixels), "raw", "BGRX")
            # SDDM's process and X socket can exist before its themed
            # password field is visible. Avoid typing into an empty frame.
            if greeter and picture.resize((16, 16)).getcolors(16) is not None:
                time.sleep(0.2)
                continue
            if resolution and f"{frame.width}x{frame.height}" != resolution:
                raise RuntimeError(f"{target.name} expected {resolution}, got {picture.size}")
            picture.save(target)
            return
        if not reader.is_alive():
            raise RuntimeError(result.message)
        time.sleep(0.2)
    raise TimeoutError("No graphical console frame")


def keys(reader, symbols):
    for symbol in symbols:
        reader.key(symbol, True)
        reader.key(symbol, False)
        time.sleep(0.04)


def prepare_other_disks(c):
    c.command("printf '%s\\n' 'export nonInteractive=YES' 'DISTRIBUTIONS=missing.txz' "
              "'export ZFSBOOT_DISKS=vtbd0' >/tmp/missing.conf")
    c.command("timeout 45 env BSDINSTALL_LOG=/tmp/missing.log bsdinstall script "
              "/tmp/missing.conf </dev/null >/tmp/missing.out 2>&1; "
              "test $? -eq 1 && grep -F 'Workstation media verification failed' "
              "/tmp/missing.log /tmp/missing.out && ! gpart show vtbd0")
    c.command("timeout 45 env nonInteractive=YES ZFSBOOT_DISKS='vtbd0 vtbd0' "
              "BSDINSTALL_LOG=/tmp/duplicate.log bsdinstall zfsboot "
              "</dev/null >/tmp/duplicate.out 2>&1; test $? -eq 1 && "
              "grep -F 'missing, repeated or in use' /tmp/duplicate.log && ! gpart show vtbd0")
    # Exercise multi-disk installation inside the disposable VM. Keep a
    # mounted pool, an encrypted provider and a conflicting GPT label.
    c.command("disk=$(mdconfig -a -t swap -s 192m) && mkdir /tmp/owner && "
              "zpool create -R /tmp/owner keeper $disk && touch /tmp/owner/keeper/marker && "
              "zpool get -H -o value guid keeper >/tmp/keeper.guid")
    c.command("disk=$(mdconfig -a -t swap -s 64m) && geli onetime $disk && "
              "echo $disk >/tmp/crypt && test -c /dev/$disk.eli")
    c.command("disk=$(mdconfig -a -t swap -s 64m) && gpart create -s gpt $disk && "
              "gpart add -t efi -l efiboot0 -s 32m $disk && "
              "sha256 -q /dev/gpt/efiboot0 >/tmp/other-esp.sha256 && "
              "echo /dev/gpt/efiboot0 >/tmp/bsdinstall-esps")
    c.command("timeout 45 env nonInteractive=YES ZFSBOOT_DISKS=vtbd0 "
              "ZFSBOOT_POOL_NAME=keeper BSDINSTALL_LOG=/tmp/conflict.log "
              "bsdinstall zfsboot </dev/null >/tmp/conflict.out 2>&1; "
              "test $? -eq 1 && grep -F 'already imported' /tmp/conflict.log && "
              "test -f /tmp/owner/keeper/marker && ! gpart show vtbd0")
    print("Missing distribution, repeated disk and imported pool rejected before partitioning",
          flush=True)


def check_other_disks(c):
    c.command('test "$(zpool get -H -o value guid keeper)" = "$(cat /tmp/keeper.guid)" && '
              'test -f /tmp/owner/keeper/marker && test -c /dev/$(cat /tmp/crypt).eli && '
              'test "$(sha256 -q /dev/gpt/efiboot0)" = "$(cat /tmp/other-esp.sha256)" && '
              '! zpool list -H zroot')
    c.command("grep -E '^/dev/gpt/efiboot1[[:space:]]+/boot/efi[[:space:]]' "
              "/tmp/bsdinstall_etc/fstab && mount -t msdosfs /dev/gpt/efiboot1 /mnt && "
              "test -s /mnt/efi/boot/bootx64.efi && test -s /mnt/efi/freebsd/loader.efi && "
              "umount /mnt && zpool export keeper && geli detach $(cat /tmp/crypt)")
    print("Unrelated pool, GELI and ESP preserved, primary EFI loaders installed", flush=True)


def check_logout(c, marker):
    # Do not source the test account's environment in the root shell.
    command = ('export DBUS_SESSION_BUS_ADDRESS=$(cat "$HOME/desktop-test-bus"); '
               'timeout 20 dbus-send --session --print-reply --dest=org.kde.Shutdown '
               '/Shutdown org.kde.Shutdown.logout')
    c.command(f"su - {USER} -c {shlex.quote(command)}")
    # Waiting for the greeter alone misses crashes during session teardown.
    settled = (f"! pgrep -x -U {USER} plasmashell >/dev/null && "
               f"! pgrep -U {USER} -f '/polkit-kde-authentication-agent-1' >/dev/null && "
               "pgrep -f '^/usr/local/bin/sddm-greeter' >/dev/null")
    c.command(f"for i in $(jot 60); do {settled} && break; sleep 1; done; "
              f"{settled} && sleep 2 && grep -q '{marker}' /var/log/messages && "
              f"sed -n '/{marker}/,$p' /var/log/messages")


def desktop_command(c, invocation):
    command = ('export DISPLAY=$(cat "$HOME/desktop-test-display") '
               'XAUTHORITY=$(cat "$HOME/desktop-test-xauth") '
               'XDG_RUNTIME_DIR=$(cat "$HOME/desktop-test-runtime") '
               'DBUS_SESSION_BUS_ADDRESS=$(cat "$HOME/desktop-test-bus"); '
               + invocation)
    c.command(f"su - {USER} -c {shlex.quote(command)}")


def check_hardware(c, reader, screens, resolution, *, require_link=False):
    marker = "hardware-" + secrets.token_hex(6)
    log = f"{HOME_DIR}/{marker}.log"
    desktop_command(c, f"( /usr/local/bin/python3 -IB /usr/local/libexec/hardware_page.py {marker}; "
                    f"echo HW_EXIT=$? ) >{log} 2>&1 </dev/null &")
    c.command(f"for i in $(jot 105); do grep -qsE '^HW_(SHOWN|EXIT=)' {log} && break; sleep 1; done; "
              f"cat {log}; grep -x HW_SHOWN {log}", 125)
    try:
        reader.pointer(5, 100, 0)
        time.sleep(0.5)
        snapshot(reader, screens / "hardware.png", resolution=resolution)
    finally:
        desktop_command(c, f"touch {marker}")
    c.command(f"for i in $(jot 15); do grep -qs '^HW_EXIT=' {log} && break; sleep 1; done; "
              f"cat {log}; grep -x HW_EXIT=0 {log}", 30)
    if require_link:
        c.command(f"grep -x LINK_SAMPLE_PASSED {log}")


def pulse_in_panels(path, slots):
    """On the monochrome Onyx desktop, Pulse adds color to both panels."""
    from PIL import Image

    with Image.open(path) as image:
        width, height = image.size

        def color_pixels(x, top):
            count = 0
            for y in range(top, top + 32):
                rgb = image.getpixel((x, y))[:3]
                if max(rgb) - min(rgb) > 32:
                    count += 1
            return count

        if sum(color_pixels(x, 0) for x in range(width - 130)) < 80:
            return False

        # During a shell reload the launchers briefly overlap on the left.
        # Count distinct icons, allowing small gaps within the Pulse artwork.
        icons = []
        for x in range(width):
            pixels = color_pixels(x, height - 48)
            if not pixels:
                continue
            if not icons or x - icons[-1][1] > 12:
                icons.append([x, x, 0])
            icons[-1][1] = x
            icons[-1][2] += pixels
        spans = [(left, right) for left, right, pixels in icons if pixels >= 80]
        return len(spans) == slots and abs(spans[0][0] + spans[-1][1] - width) < 40


def check_appearance(c, reader, screens, resolution):
    # Only older layouts add an extra task when Workstation Settings opens.
    c.send("awk -F, '/^launchers=applications:/ { n = NF + "
           "(index($0, \"applications:freebsd-host-settings.desktop\") == 0) } "
           "END { print \"DOCK_SLOTS=\" n+0 }' "
           f"{HOME_DIR}/.config/plasma-org.kde.plasma.desktop-appletsrc")
    slots = int(c.expect(rb"DOCK_SLOTS=(\d+)\r?\n")[1])
    c.expect(rb"# ")
    if slots < 2:
        raise RuntimeError("Missing pinned applications in the default dock")
    marker = "appearance-" + secrets.token_hex(6)
    log = f"{HOME_DIR}/{marker}.log"
    # su does not inherit Plasma's configuration search path.
    desktop_command(c, 'export XDG_CURRENT_DESKTOP=KDE XDG_SESSION_TYPE=x11 '
                    'XDG_CONFIG_DIRS="$HOME/.config/kdedefaults:/usr/local/share/adamantium/xdg:'
                    '/usr/local/share/freebsd-desktop/xdg:/usr/local/etc/xdg:/etc/xdg"; '
                    f"( /usr/local/bin/python3 -IB /usr/local/libexec/appearance_page.py {marker}; "
                    f"echo APPEARANCE_EXIT=$? ) >{log} 2>&1 </dev/null &")
    for name in ("Original", "Pearl", "Ember", "Halo", "Onyx", "Desktop", "Icons", "Pulse"):
        c.command(f"for i in $(jot 150); do grep -qsE '^(PREVIEW {name}|APPEARANCE_EXIT=)' {log} "
                  f"&& break; sleep 1; done; cat {log}; grep -x 'PREVIEW {name}' {log}", 165)
        try:
            reader.pointer(5, 100, 0)
            time.sleep(2)
            path = screens / f"appearance-{name.lower()}.png"
            snapshot(reader, path, resolution=resolution)
            if name == "Pulse":
                deadline = time.monotonic() + 12
                while not pulse_in_panels(path, slots):
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"Pulse icons did not settle in the top bar and all {slots} dock slots")
                    time.sleep(0.5)
                    snapshot(reader, path, resolution=resolution)
                print(f"Pulse icons visible in the top bar and all {slots} dock slots", flush=True)
        finally:
            desktop_command(c, f"touch {marker}.{name}")
    c.command(f"for i in $(jot 55); do grep -qs '^APPEARANCE_EXIT=' {log} && break; sleep 1; done; "
              f"cat {log}; grep -x APPEARANCE_PASSED {log} && grep -x APPEARANCE_EXIT=0 {log}", 65)
    print("All ten Workstation themes, five icon styles and Undo passed", flush=True)


def check_appimage(c, reader, screens):
    # An installed disk may already contain a previous test extraction.
    cache = f"{HOME_DIR}/appimage-test-{secrets.token_hex(6)}"
    entry = f"{cache}/linuxbox/appimages/$(sha256 -q /usr/local/libexec/Window.AppImage)/AppRun"
    desktop_command(c, "/usr/local/bin/linuxbox appimage /usr/local/libexec/Window.AppImage "
                    f"--launcher windowtest --title WindowTest && mkdir -m 700 {cache}")
    for phase in ("cold", "warm"):
        log = f"{HOME_DIR}/window-{phase}.log"
        desktop_command(c, f"(XDG_CACHE_HOME={cache} /usr/local/bin/vmcenter --quick; echo APP_EXIT=$?) "
                        f">{log} 2>&1 </dev/null &")
        time.sleep(3)
        keys(reader, [ord(key) for key in "windowtest"] + [0xff0d])
        try:
            c.command(f"for i in $(jot 25); do grep -qs '^APPIMAGE_WINDOW_SHOWN' {log} "
                      f"&& break; sleep 1; done; grep -x APPIMAGE_WINDOW_SHOWN {log}", 40)
            snapshot(reader, screens / f"appimage-{phase}.png")
            keys(reader, [ord("b")])
            c.command(f"for i in $(jot 15); do grep -qs '^APP_EXIT=' {log} && break; "
                      f"sleep 1; done; grep -x APPIMAGE_WINDOW_INPUT {log} && "
                      f"grep -x APP_EXIT=0 {log}", 30)
            if phase == "cold":
                desktop_command(c, f"stat -f %i {entry} >{cache}/first-inode")
            else:
                desktop_command(c, f'test "$(stat -f %i {entry})" = "$(cat {cache}/first-inode)"')
        except (GuestCommandError, TimeoutError):
            snapshot(reader, screens / f"appimage-{phase}-failed.png")
            c.command(f"tail -20 {log}")
            raise
        print(f"Quick Launch AppImage window and keyboard passed ({phase})", flush=True)


def check_displays(c, reader, screens, launcher=False):
    c.command(f"sh {DISPLAY_KIT}/display_pair.sh start")
    flag = " --launcher" if launcher else ""
    desktop_command(c, f'(/usr/local/bin/python3 -IB {DISPLAY_KIT}/display_pair.py{flag}; '
                    'echo VIEWER_EXIT=$?) >display-pair.log 2>&1 </dev/null &')
    log = f"{HOME_DIR}/display-pair.log"
    try:
        stages = ["DISPLAY_PAIR_VISIBLE", "DISPLAY_PAIR_PASSED"]
        if launcher:
            stages.insert(0, "QUICK_LAUNCH_VISIBLE")
        for marker in stages:
            c.command(f"for i in $(jot 220); do grep -qsE '^({marker}|Traceback|VIEWER_EXIT)' {log} "
                      f"&& break; sleep 1; done; cat {log} && grep -qx {marker} {log}", 240)
            if marker == "QUICK_LAUNCH_VISIBLE":
                snapshot(reader, screens / "quick-launch.png")
            elif marker == "DISPLAY_PAIR_VISIBLE":
                snapshot(reader, screens / "displays.png")
        # The last window can close successfully and still trigger an
        # exception during Qt teardown. Wait for the interpreter itself.
        c.command(f"for i in $(jot 15); do grep -qs '^VIEWER_EXIT=' {log} && break; "
                  f"sleep 1; done; grep -x VIEWER_EXIT=0 {log} && "
                  f"! grep -q '^Traceback' {log}", 30)
        c.command(f"sh {DISPLAY_KIT}/display_pair.sh stop", 210)
    except (GuestCommandError, TimeoutError):
        snapshot(reader, screens / "displays-failed.png")
        c.command(f"sh {DISPLAY_KIT}/display_pair.sh status")
        raise


def check_session(args, c, password, screens):
    # Only the synthetic account should change files inside its home.
    c.command(f"su - {USER} -c 'rm -f desktop-profile.log desktop-test-bus'")
    # Overlays reuse /var/log/messages from the previous boot.
    marker = "profile-begin-" + secrets.token_hex(6)
    c.command(f"logger -p user.notice -t desktop-profile {marker}")
    c.command("for i in $(jot 90); do test -S /tmp/.X11-unix/X0 && "
              "pgrep -f '^/usr/local/bin/sddm-greeter' >/dev/null && break; sleep 1; done; "
              "(test -S /tmp/.X11-unix/X0 && pgrep -f '^/usr/local/bin/sddm-greeter') || "
              "{ ps axww | grep -E 'sddm|Xorg|dbus'; "
              "tail -100 /var/log/sddm.log /var/log/Xorg.0.log; exit 1; }", 120)
    reader = ConsoleSession(args.output / "vnc.sock")
    reader.start()
    try:
        for attempt in range(3):
            snapshot(reader, screens / "sddm.png", timeout=120, greeter=True,
                     resolution=args.resolution)
            time.sleep(2)
            reader.key(0xffe3, True)
            keys(reader, [ord("a")])
            reader.key(0xffe3, False)
            keys(reader, [ord(letter) for letter in password] + [0xff0d])
            try:
                c.command("for i in $(jot 40); do "
                          "pgrep -f '^/usr/local/bin/sddm-greeter' >/dev/null || break; "
                          "sleep 1; done; "
                          "! pgrep -f '^/usr/local/bin/sddm-greeter' >/dev/null", 120)
                break
            except GuestCommandError:
                if attempt == 2:
                    raise
                c.command("pgrep -f '^/usr/local/bin/sddm-greeter'")
        c.command(f"for i in $(jot 180); do if pgrep -U {USER} -x plasmashell >/dev/null; "
                  f"then break; fi; sleep 1; done; pgrep -U {USER} -x plasmashell", 300)
        c.command("ck-list-sessions")
        c.command(f"pgrep -U {USER} -f '/polkit-kde-authentication-agent-1' >/dev/null")
        c.command(f"for i in $(jot 240); do grep -qs '^DESKTOP_SESSION_STATUS=' "
                  f"{HOME_DIR}/desktop-profile.log && break; sleep 1; done; "
                  f"cat {HOME_DIR}/desktop-profile.log && "
                  f"grep -x DESKTOP_SESSION_PASSED {HOME_DIR}/desktop-profile.log", 330)
        snapshot(reader, screens / "plasma.png", resolution=args.resolution)
        if getattr(args, "check_hardware", False):
            check_hardware(c, reader, screens, args.resolution,
                           require_link=getattr(args, "isolated_link", False))
        if getattr(args, "check_appearance", False):
            check_appearance(c, reader, screens, args.resolution)
        if args.appimage_window:
            check_appimage(c, reader, screens)
        if args.display_pair:
            check_displays(c, reader, screens, args.display_launcher)
        if args.exercise_search:
            # A hidden KRunner can crash when X11 disconnects during logout.
            # Open it through the installed shortcut and keep the process alive.
            reader.key(0xffeb, True)
            keys(reader, [ord(" ")])
            reader.key(0xffeb, False)
            c.command(f"for i in $(jot 20); do pgrep -U {USER} -x krunner >/dev/null "
                      f"&& break; sleep 1; done; pgrep -U {USER} -x krunner")
            time.sleep(2)
            keys(reader, [ord(letter) for letter in "konsole"])
            time.sleep(2)
            snapshot(reader, screens / "search.png", resolution=args.resolution)
            keys(reader, [0xff1b])
            c.command(f"pgrep -U {USER} -x krunner")
    finally:
        reader.stop()
        reader.join(timeout=10)
    # Supply the password with echo off, never in a logged shell command.
    c.send(f"su - {USER} -c 'sudo -k -p %p-authenticate: /usr/bin/id -u'")
    c.expect(rb"desktoptest-authenticate:")
    c.send(password)
    c.expect(rb"\r?\n0\r?\n")
    c.expect(rb"# ")
    check_logout(c, marker)


def set_resolution(c, resolution):
    """Select the actual firmware mode, independent of the host display."""
    c.expect(AUTOBOOT_PROMPT, 180)
    c.process.stdin.write(b"3")
    c.expect(rb"OK ", 40)
    c.send("set LINES=128", loader=True)
    c.loader_prompt("set LINES=128")
    c.send("gop list", loader=True)
    modes = c.loader_prompt("gop list")
    match = re.search(rb"mode ([0-9]+): " + resolution.encode() + rb"x32,", modes)
    if not match:
        raise RuntimeError(f"Firmware has no {resolution} mode")
    c.send("gop set " + match[1].decode(), loader=True)
    c.expect(rb"OK ", 40)
    c.send("gop get", loader=True)
    c.expect(resolution.encode() + rb"x32", 30)
    c.expect(rb"OK ", 30)
    c.start_kernel()


def check_login(args, disk, root_password):
    with machine(args, disk) as c:
        c.command("mount -uw / && test -f /root/workstation-iso-test")
        if args.filesystem == "zfs":
            c.command("zfs mount -a && mount -t zfs | grep ' on / '", 90)
            c.command("zfs list -H zroot/vm-bhyve && "
                      "test \"$(sysrc -n vm_dir)\" = zfs:zroot/vm-bhyve && bectl list")
        if getattr(args, "akita_apps", None) is not None:
            c.command("/usr/local/bin/python3 -I /usr/local/libexec/freebsd-desktop/akitaoffline.py verify && "
                      "/usr/local/bin/adam akita list >/tmp/akita.list && cat /tmp/akita.list")
            for app in ("wais", "ospreyvr", "supermodem", "decepticon", "t150"):
                state = "installed" if app in args.akita_apps else "available offline"
                c.command(f"grep -qx '{app}[[:space:]]{state}' /tmp/akita.list")
            print("Offline Akita Labs selection verified after ejecting media", flush=True)
        if not args.installed_disk:
            c.command("printf 'int main(void) { return 0; }\\n' >/tmp/desktop-cc.c && "
                      "cc --version && cc /tmp/desktop-cc.c -o /tmp/desktop-cc && "
                      "/tmp/desktop-cc && cc -m32 /tmp/desktop-cc.c -o /tmp/desktop-cc32 && "
                      "/tmp/desktop-cc32", 120)
        c.command("mount -t cd9660 /dev/iso9660/DESKTOP_PROFILE_TEST /mnt && "
                  "sh /mnt/account.sh && umount /mnt")
        c.command("pkg query '%n-%v' xdg-desktop-portal && "
                  "/usr/local/libexec/xdg-desktop-portal --version && "
                  "pkg info -e plasma6lts-plasma && pkg info -e pipewire && "
                  "pkg info -e sudo && /usr/local/sbin/visudo -c")
        c.command("stat -f '%Su:%Sg:%Mp%Lp' /usr/local/libexec/dbus-daemon-launch-helper | "
                  "grep -x root:messagebus:4750 && "
                  "test -z \"$(find /var/tmp -name 'desktop-ports.*' -print)\"")
        c.command("test -x /usr/local/lib/vm-bhyve/vm-lockfd && "
                  "test -x /usr/local/lib/vm-bhyve/vm-waitchange && "
                  "/usr/local/sbin/vm desktop features -T")
        # Boot normally after preparing the disposable account. Keep the
        # serial getty for the regression while ConsoleKit tracks the
        # firmware-selected primary video console.
        c.command("sed -i '' '/^ttyu0[[:space:]]/s/onifconsole/on/' /etc/ttys && "
                  "grep '^ttyu0' /etc/ttys")
        c.send("sync; reboot")
        if args.resolution:
            set_resolution(c, args.resolution)
        c.expect(rb"login: ", 300)
        c.send("root")
        c.expect(rb"[Pp]assword:")
        c.send(root_password)
        c.expect(rb"# ")
        # In the disposable guest, keep the first fault if KDE restarts a
        # process that crashes again after the display has disconnected.
        c.command("sysctl 'kern.corefile=%N.%P.core'")
        if args.test_kernel:
            c.command("echo TEST_KERNEL $(sha256 -q /boot/kernel/kernel) && "
                      "test \"$(sysctl -n debug.witness.watch)\" -ge 1")
        for cycle in range(1, args.login_cycles + 1):
            screens = args.output
            if cycle > 1:
                screens = screens / f"login-{cycle:02d}"
                screens.mkdir()
            check_session(args, c, TEST_PASSWORD, screens)
            print(f"Returned to SDDM after login {cycle}/{args.login_cycles}", flush=True)
    print("Authenticated Plasma login, portals, audio, sudo, VM D-Bus and logout passed",
          flush=True)


def latency_summary(values):
    ordered = sorted(values)
    summary = {f"p{p}": ordered[(len(values) * p + 99) // 100 - 1] for p in (50, 95, 99)}
    return {**summary, "max": ordered[-1]}


def display_latencies(log, samples):
    """Read each complete batch once, including when the shell reprints it."""
    report = {}
    for vm in ("Atlas", "Boreal"):
        rows = re.findall(rf"^PAIR_KEY_FRAME_US {vm} ([0-9 ]+)$", log, re.M)
        values = next((row for row in map(str.split, rows) if len(row) == samples), None)
        if values is None:
            raise ValueError(f"Incomplete key measurements for {vm}, expected {samples}")
        times = list(map(int, values))
        summary = latency_summary(times)
        report[vm] = {"samples_us": times, "summary_us": summary}
        worst = re.search(rf"^PAIR_WORST_US {vm} (\d+) (\d+) (\d+) (\d+) (\d+)$", log, re.M)
        if worst:
            count, total, before, copy, qt = map(int, worst.groups())
            if count != samples or total != summary["max"] or not 0 <= total - before - copy - qt <= 2:
                raise ValueError(f"Inconsistent timing breakdown for {vm}")
            report[vm]["worst_us"] = {"input_to_scanout": before, "scanout_to_reader": copy,
                                      "reader_to_canvas": qt}
        # Compare guest-local durations by key index. Host and guest
        # timestamps are in different clock domains.
        rows = re.findall(rf"^PAIR_PAINT_US {vm} (.*)$", log, re.M)
        if rows:
            paints = next((r.split() for r in rows if len(r.split()) == samples), None)
            if not paints or not all(value.isdecimal() for value in paints):
                raise ValueError(f"Incomplete paint measurements for {vm}")
            paint = list(map(int, paints))
            report[vm]["guest_paint"] = {"samples_us": paint, "summary_us": latency_summary(paint)}
        rows = re.findall(rf"^PAIR_DISPATCH_US {vm} (.*)$", log, re.M)
        if rows:
            pairs = next((r.split() for r in rows if len(r.split()) == samples), None)
            if not pairs or not worst:
                raise ValueError(f"Incomplete dispatch measurements for {vm}")
            sent, after = [], []
            for item, elapsed in zip(pairs, times):
                send, capture = map(int, item.split("/"))
                if not -1 <= send <= capture <= elapsed or capture < 0:
                    raise ValueError(f"Inconsistent dispatch measurements for {vm}")
                sent.append(send if send >= 0 else None)
                after.append(capture - send if send >= 0 else None)
            for name, series in (("input_to_send", sent), ("send_to_scanout", after)):
                measured = [value for value in series if value is not None]
                report[vm][name] = {"samples_us": series, "count": len(measured),
                                    "summary_us": latency_summary(measured) if measured else None}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--resolution", choices=("1920x1080", "2560x1440", "3840x2160"),
                        help="set UEFI display mode and verify both captured frames")
    parser.add_argument("--filesystem", default="zfs", choices=("zfs", "ufs"))
    parser.add_argument("--installed-disk", type=Path,
                        help="test login on a temporary overlay of an existing regression disk")
    parser.add_argument("--test-kernel", type=Path,
                        help="boot a matching WITNESS kernel in a temporary --installed-disk overlay")
    parser.add_argument("--login-cycles", type=int, default=1,
                        help="repeat complete SDDM login and logout on the same boot")
    parser.add_argument("--exercise-search", action="store_true",
                        help="open Meta+Space search and test logout with KRunner loaded")
    parser.add_argument("--default-workstation", action="store_true",
                        help="use the recommended desktop profile with automatic Plasma selection")
    parser.add_argument("--check-appearance", action="store_true",
                        help="exercise ten themes, five icon styles and Undo in the disposable Plasma account")
    parser.add_argument("--isolated-link", action="store_true",
                        help="add an isolated VirtIO interface for installed system counters")
    parser.add_argument("--check-hardware", action="store_true",
                        help="exercise the installed Hardware page under software rendering in Plasma")
    parser.add_argument("--appimage-window", type=Path,
                        help="open the trusted appimage_window.c Type 2 probe twice via Quick Launch")
    parser.add_argument("--akita-apps", nargs="*",
                        choices=("wais", "ospreyvr", "supermodem", "decepticon", "t150"),
                        help="select and verify offline apps, or use without IDs to check none")
    parser.add_argument("--private-nvidia", action="store_true",
                        help="install and check the pinned NVIDIA package in a fresh test VM")
    parser.add_argument("--display-pair", type=Path, nargs=2, metavar=("CACHYOS_RAW", "BHYVE_UEFI"),
                        help="boot two isolated copies of the CachyOS test guest in Plasma")
    parser.add_argument("--display-damage", action="store_true",
                        help="exercise 2D damage tracking on Atlas during --display-pair")
    parser.add_argument("--display-bhyve", type=Path,
                        help="run both desktop guests with a test bhyve in the disposable test kit")
    parser.add_argument("--display-pin-vcpus", action="store_true",
                        help="pin Atlas to CPUs 2-3 and Boreal to CPUs 4-5 in the test host")
    parser.add_argument("--display-samples", type=int, metavar="N",
                        help="measure 1 to 1024 paired key responses per VM (default 64)")
    parser.add_argument("--display-launcher", action="store_true",
                        help="test Quick Launch and pin shortcuts in the disposable Plasma account")
    parser.add_argument("--early-logout", action="store_true",
                        help="stress startup by skipping the splash and desktop settling wait")
    parser.add_argument("--cpu", default="host")
    parser.add_argument("--code", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_CODE.4m.fd"))
    parser.add_argument("--vars", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_VARS.4m.fd"))
    args = parser.parse_args()
    if args.default_workstation and args.installed_disk:
        parser.error("--default-workstation needs a fresh installation")
    if args.private_nvidia and args.installed_disk:
        parser.error("--private-nvidia needs a fresh installation")
    if args.test_kernel and not args.installed_disk:
        parser.error("--test-kernel needs a disposable --installed-disk overlay")
    if args.appimage_window and args.login_cycles != 1:
        parser.error("use one login cycle with --appimage-window")
    if (args.display_bhyve or args.display_damage or args.display_launcher or args.display_pin_vcpus or
            args.display_samples is not None) and not args.display_pair:
        parser.error("display options require --display-pair")
    if args.display_samples is None:
        args.display_samples = 64
    elif not 1 <= args.display_samples <= 1024:
        parser.error("--display-samples must be between 1 and 1024")
    if args.display_pair and (args.login_cycles != 1 or "," in str(args.display_pair[0].absolute())):
        parser.error("use one login cycle and a comma-free disk path with --display-pair")
    if args.login_cycles < 1:
        parser.error("--login-cycles must be positive")
    args.output = args.output.absolute()
    if any("," in str(p) for p in (args.output, args.iso, args.code, args.vars)):
        parser.error("QEMU paths must not contain commas")
    args.output.mkdir(mode=0o700)
    root_password = secrets.token_hex(10)
    make_payload(args, password_hash(root_password))
    disk = args.output / "disk.qcow2"
    if args.installed_disk:
        subprocess.run(["qemu-img", "create", "-f", "qcow2", "-F", "qcow2",
                        "-b", args.installed_disk.absolute(), disk], check=True)
    else:
        subprocess.run(["qemu-img", "create", "-f", "qcow2", disk, "48G"], check=True)
        with machine(args, disk, True) as c:
            if args.filesystem == "zfs":
                prepare_other_disks(c)
            c.command("mount -t cd9660 /dev/iso9660/DESKTOP_PROFILE_TEST /mnt && "
                      "cp /mnt/install.conf /tmp/install.conf && umount /mnt")
            c.command("BSDINSTALL_LOG=/tmp/desktop-install.log bsdinstall script "
                      "/tmp/install.conf </dev/null >/tmp/profile.log 2>&1 || "
                      "{ tail -100 /tmp/profile.log; exit 1; }", 3600)
            c.command("tail -20 /tmp/profile.log")
            if args.filesystem == "zfs":
                check_other_disks(c)
        print("Full desktop profile was installed", flush=True)
    check_login(args, disk, root_password)
    if args.display_pair:
        log = (args.output / "installed.log").read_text(errors="replace")
        report = display_latencies(log, args.display_samples)
        (args.output / "display-latency.json").write_text(json.dumps(report, indent=2) + "\n")
        for vm, data in report.items():
            print(vm, "key to canvas (µs)", data["summary_us"])


if __name__ == "__main__":
    main()
