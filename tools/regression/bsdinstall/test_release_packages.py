# SPDX-License-Identifier: BSD-2-Clause
"""Offline release catalogue and staging regressions."""

import importlib.util
import hashlib
import io
import json
import struct
import subprocess
from pathlib import Path
import tarfile
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib
from unittest.mock import patch

import usb_boot


ROOT = Path(__file__).resolve().parents[3] / "release/tools"


def module(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


fetch = module("fetch_desktop", "fetch-desktop-firmware.py")
stage = module("stage_desktop", "stage-desktop-firmware.py")
verify = module("verify_desktop", "verify-desktop-iso.py")
usb = module("desktop_usb", "desktop-usb-image.py")


class DesktopAppearance(unittest.TestCase):
    desktop = ROOT.parents[1] / "usr.sbin/bsdinstall/desktop"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name) / "installed system"
        self.local = self.target / "usr/local"
        self.xdg = self.local / "etc/xdg"
        self.sddm = self.local / "etc/sddm.conf.d/90-desktop.conf"

    def install(self):
        subprocess.run(["sh", self.desktop / "appearance/install.sh", self.target], check=True)

    def test_app_icon_catalog_and_credits(self):
        self.install()
        assets = self.desktop / "appearance"
        installed = self.local / "share/adamantium"
        self.assertEqual((installed / "app-icon-credits").read_bytes(),
                         (assets / "app-icon-credits").read_bytes())
        index = []
        for line in (assets / "app-icons").read_text().splitlines():
            context, names, bright, shade, path, title, category, *_ = line.split("|")
            self.assertEqual(context, "apps")
            index.append("|".join((names, title, category)))
        self.assertEqual((installed / "app-icons").read_text().splitlines(), index)

    def test_invalid_icon_data_is_rejected(self):
        (self.target / "apps").mkdir(parents=True)
        spec = 'apps|example|#ffaaee|#003344|M0 0H1V1Z|Example|Tools'
        for record in (spec.replace("example", "../outside"), spec + "\n" + spec,
                       spec.replace("M0", 'M0"/>'), spec + '|#123456;url(other)',
                       spec + '|#123456;#ffffff@invalid'):
            with self.subTest(record=record):
                result = subprocess.run(["awk", "-v", "style=Studio", "-v", f"root={self.target}",
                                         "-f", self.desktop / "appearance/icons.awk"],
                                        input=record + "\n", text=True)
                self.assertNotEqual(result.returncode, 0)

    def test_theme_assets_and_identity(self):
        self.install()
        share = self.local / "share"
        for scene in ("Veil", "Tide", "Eclipse"):
            package = share / "wallpapers" / ("Adamantium" + scene)
            plugin = json.loads((package / "metadata.json").read_text())["KPlugin"]
            self.assertEqual(plugin["Id"], package.name)
            for size in ("1920x1080", "2560x1440", "3840x2160", "7680x4320"):
                image = package / "contents/images" / (size + ".jpg")
                self.assertEqual(verify.digest(image), verify.digest(
                    self.desktop / "appearance" / f"Adamantium{scene}-{size}.jpg"))
        package = "org.adamantium.desktop.original"
        self.assertIn("LookAndFeelPackage=" + package, (self.xdg / "kdeglobals").read_text())
        self.assertIn("Theme=" + package, (self.xdg / "ksplashrc").read_text())
        theme = share / "plasma/look-and-feel" / package / "contents"
        self.assertEqual((theme / "previews/fullscreenpreview.jpg").resolve(strict=True),
                         share / "wallpapers/AdamantiumVeil/contents/images/3840x2160.jpg")
        self.assertIn("Image=AdamantiumVeil", (theme / "defaults").read_text())
        self.assertIn("defaultWallpaperTheme=AdamantiumVeil",
                      (share / "plasma/desktoptheme/adamantium/plasmarc").read_text())
        splash = (theme / "splash/Splash.qml").read_text()
        self.assertIn("AdamantiumEclipse", splash)
        self.assertIn('readonly property string scene: "Veil"', splash)
        login = share / "sddm/themes/adamantium"
        self.assertTrue((login / "preview.jpg").is_file())
        self.assertIn("QtVersion=6", (login / "metadata.desktop").read_text())
        self.assertIn("Current=adamantium", self.sddm.read_text())
        self.assertIn("AdamantiumEclipse", (login / "theme.conf").read_text())
        self.assertIn("AdamantiumEclipse", (self.xdg / "kscreenlockerrc").read_text())
        self.assertIn("ColorScheme=Adamantium", (self.xdg / "kdeglobals").read_text())
        self.assertIn("Name=Adamantium", (share / "adamantium/xdg/kcm-about-distrorc").read_text())

    def test_browser_defaults_require_the_native_launcher(self):
        share = self.local / "share"
        defaults = share / "adamantium/applications/mimeapps.list"
        self.install()
        self.assertFalse(defaults.exists())
        extension = share / "falkon/plugins/adamantiumstart"
        self.assertFalse(extension.exists())
        binary = self.local / "bin/falkon"
        binary.parent.mkdir(exist_ok=True)
        binary.touch(mode=0o755)
        desktop = share / "applications/org.kde.falkon.desktop"
        desktop.write_text("[Desktop Entry]\nExec=falkon %u\n")
        custom = self.xdg / "mimeapps.list"
        custom.write_text("[Default Applications]\ntext/html=personal.desktop;\n")
        self.install()
        self.assertIn("text/html=personal.desktop;", custom.read_text())
        self.assertEqual(desktop.read_text(), "[Desktop Entry]\nExec=falkon %u\n")
        self.assertEqual(defaults.read_text().splitlines(), ["[Default Applications]"] + [
            mime + "=org.kde.falkon.desktop;" for mime in
            ("x-scheme-handler/http", "x-scheme-handler/https", "text/html", "application/xhtml+xml")] +
            ["x-scheme-handler/adamantium-browser=freebsd-browser.desktop;"])
        page = (share / "adamantium/start.html").read_text()
        self.assertIn('action="https://duckduckgo.com/"', page)
        self.assertIn('src="start.js" defer', page)
        self.assertIn('script-src \'self\'', page)
        self.assertEqual((share / "adamantium/start.js").read_bytes(),
                         (self.desktop / "appearance/start.js").read_bytes())
        for file, src in (("main.qml", "FalkonStart.qml"), ("metadata.desktop", "falkon-start.desktop")):
            self.assertEqual((extension / file).read_bytes(), (self.desktop / "appearance" / src).read_bytes())
        for host in ("duckduckgo.com", "search.brave.com", "www.google.com",
                     "www.bing.com", "www.startpage.com"):
            self.assertIn(f'data-url="https://{host}/', page)
        for region in ("com", "eu"):
            self.assertIn(f'href="https://vault.bitwarden.{region}/"', page)
        for name, host in (("brave-search", "search.brave.com"), ("bing-search", "www.bing.com")):
            self.assertIn(f'href="{name}.xml"', page)
            engine = ET.parse(share / f"adamantium/{name}.xml")
            self.assertEqual(engine.find("{*}Url").get("template"),
                             f"https://{host}/search?q={{searchTerms}}")

    def test_theme_explorer_selects_our_style_without_editing_the_sdk(self):
        share = self.local / "share"
        name = "org.kde.plasma.themeexplorer.desktop"
        overlay = share / "adamantium/applications" / name
        self.install()
        self.assertFalse(overlay.exists())
        self.assertEqual((share / "icons/hicolor/256x256/apps/akita-labs-inc.png").read_bytes(),
                         (self.desktop / "appearance/Akita-Logo.png").read_bytes())
        binary = self.local / "bin/plasmathemeexplorer"
        binary.parent.mkdir(exist_ok=True)
        binary.touch(mode=0o755)
        original = share / "applications" / name
        contents = "[Desktop Entry]\nName=Plasma Theme Explorer\nName[fr]=Thèmes\nExec=plasmathemeexplorer\n"
        original.write_text(contents)
        global_name = "org.kde.plasma.lookandfeelexplorer.desktop"
        (binary.parent / "lookandfeelexplorer").touch(mode=0o755)
        (original.parent / global_name).write_text("[Desktop Entry]\nExec=lookandfeelexplorer\n")
        self.install()
        self.assertEqual(original.read_text(), contents)
        self.assertEqual(overlay.read_text(), contents.rstrip() + " --theme adamantium\n")
        self.assertIn("Exec=lookandfeelexplorer --lookandfeel org.adamantium.desktop.original\n",
                      (overlay.parent / global_name).read_text())

    def test_appearance_packaging_and_frame_slices(self):
        assets = self.desktop / "appearance"
        expected = {"appearance/" + file.name for file in assets.iterdir() if file.is_file()}
        installer = (self.desktop.parent / "Makefile").read_text().split()
        self.assertEqual(expected, {s.removeprefix("desktop/") for s in installer
                                    if s.startswith("desktop/appearance/")})
        self.assertEqual(expected, {s for s in verify.DESKTOP_FILES if s.startswith("appearance/")})
        self.install()
        share = self.local / "share"
        style = share / "plasma/desktoptheme/adamantium"
        for path in ("widgets/panel-background.svg", "dialogs/background.svg",
                     "opaque/widgets/panel-background.svg", "opaque/widgets/tooltip.svg"):
            svg = ET.parse(style / path)
            parts = {e.get("id") for e in svg.iter()}
            for prefix in ("", "mask-", "shadow-"):
                for name in ("center", "left", "right", "top", "bottom", "topright", "topleft",
                             "bottomright", "bottomleft"):
                    self.assertIn(prefix + name, parts)
        self.assertIn("name=adamantium", (self.xdg / "plasmarc").read_text())
        self.assertIn("Theme=Adamantium", (self.xdg / "kdeglobals").read_text())
        apps = share / "icons/Adamantium/scalable/apps"
        for name in ("adamantium", "org.kde.dolphin", "krusader_user", "utilities-terminal",
                     "adamantium-vm", "utilities-system-monitor", "plasmadiscover", "preferences-system",
                     "adamantium-settings"):
            self.assertEqual(ET.parse(apps / (name + ".svg")).getroot().get("viewBox"), "0 0 64 64")
        self.assertIn("Icon=adamantium-settings", (self.desktop / "host-settings.desktop").read_text())
        search = "appearance/adamantium-search.svg"
        for path in (apps / "adamantium-search.svg",
                     share / "icons/hicolor/scalable/apps/adamantium-search.svg"):
            self.assertEqual(path.read_bytes(), (self.desktop / search).read_bytes())

    def test_floating_panel_keeps_its_inset_without_a_shadow(self):
        self.install()
        style = self.local / "share/plasma/desktoptheme/adamantium"
        for prefix in ("", "opaque"):
            panel = ET.parse(style / prefix / "widgets/panel-background.svg")
            center = panel.find(".//*[@id='center']")
            self.assertEqual(center.get("fill-opacity", "1"), "1" if prefix else "0.81")
            for edge, size in (("left", 4), ("top", 4), ("right", 4), ("bottom", 8)):
                hint = panel.find(f".//*[@id='shadow-hint-{edge}-margin']")
                self.assertEqual(hint.get("width" if edge in ("left", "right") else "height"), str(size))
            for part in ("center", "left", "right", "top", "bottom", "topright", "topleft",
                         "bottomright", "bottomleft"):
                tile = panel.find(f".//*[@id='shadow-{part}']")
                self.assertEqual((tile[0] if len(tile) else tile).get("fill-opacity"), "0", part)
            for frame in ("dialogs/background.svg", "widgets/tooltip.svg"):
                popup = ET.parse(style / prefix / frame)
                self.assertGreater(float(popup.find(".//*[@id='shadow-center']").get("fill-opacity")), 0)

    def test_shared_signature_and_native_unlock(self):
        self.install()
        share = self.local / "share"
        theme = share / "plasma/look-and-feel/org.adamantium.desktop.original/contents"
        login = share / "sddm/themes/adamantium"
        self.assertEqual((theme / "splash/Signature.qml").read_bytes(), (login / "Signature.qml").read_bytes())
        layout = theme / "layouts/org.kde.plasma.desktop-layout.js"
        self.assertEqual(layout.read_bytes(), (self.desktop / "appearance/desktop-layout.js").read_bytes())
        wallpaper = share / "plasma/wallpapers/org.adamantium.eclipse"
        plugin = json.loads((wallpaper / "metadata.json").read_text())["KPlugin"]["Id"]
        self.assertIn("WallpaperPlugin=" + plugin, (self.xdg / "kscreenlockerrc").read_text())
        self.assertIn("WallpaperItem {", (wallpaper / "contents/ui/main.qml").read_text())
        self.assertFalse((theme / "lockscreen").exists())

    def test_workstation_controls_and_window_decoration(self):
        updates = self.local / "share/plasma/shells/org.kde.plasma.desktop/contents/updates"
        updates.mkdir(parents=True)
        for stale in ("adamantium-dock-pins.js", "adamantium-dock-pins-v2.js",
                      "freebsd-vmbhyve-panel.js"):
            (updates / stale).write_text("stale")
        self.install()
        share = self.local / "share"
        update = updates / "adamantium-trash-panel.js"
        self.assertEqual(update.read_bytes(), (self.desktop / "appearance/trash-panel.js").read_bytes())
        self.assertFalse(update.with_name("adamantium-topbar-launchers.js").exists())
        self.assertEqual(update.with_name("adamantium-dock-pins-v3.js").read_bytes(),
                         (self.desktop / "appearance/dock-pins.js").read_bytes())
        for stale in ("adamantium-dock-pins.js", "adamantium-dock-pins-v2.js",
                      "freebsd-vmbhyve-panel.js"):
            self.assertFalse(update.with_name(stale).exists())
        topbar = share / "adamantium/topbar-launchers.js"
        self.assertEqual(topbar.read_bytes(), (self.desktop / "appearance/topbar-launchers.js").read_bytes())
        self.assertEqual((share / "adamantium/panel-state.js").read_bytes(),
                         (self.desktop / "appearance/panel-state.js").read_bytes())
        start = update.with_name("adamantium-start-menu-v2.js")
        self.assertEqual(start.read_bytes(), (self.desktop / "appearance/start-menu.js").read_bytes())
        self.assertFalse(update.with_name("adamantium-start-menu.js").exists())
        for name, source_name in (("controls", "Controls"), ("quicklaunch", "QuickLaunch"),
                                  ("workspace", "Workspace"), ("window", "Window")):
            folder = "kwin/decorations" if name == "window" else "plasma/plasmoids"
            plugin = share / folder / ("org.adamantium." + name)
            metadata = json.loads((plugin / "metadata.json").read_text())
            self.assertEqual(metadata["KPlugin"]["Id"], plugin.name)
            source = self.desktop / "appearance" / (source_name + ".qml")
            self.assertEqual((plugin / "contents/ui/main.qml").read_bytes(), source.read_bytes())
        quicklaunch = share / "plasma/plasmoids/org.adamantium.quicklaunch/contents/ui/main.qml"
        self.assertIn('toolTipMainText: hoveredButton ? hoveredButton.caption : i18n("Quick Launch")',
                      quicklaunch.read_text())
        self.assertNotIn("QQC.ToolTip", quicklaunch.read_text())
        for desktop in ("org.adamantium.search.desktop", "freebsd-host-settings.desktop",
                        "org.kde.plasma-systemmonitor.desktop"):
            self.assertIn(desktop, quicklaunch.read_text())
        for caption in ("Search", "Workstation Settings", "System Monitor"):
            self.assertIn(f'caption: i18n("{caption}")', quicklaunch.read_text())
        appearance = share / "applications/org.adamantium.appearance.desktop"
        self.assertIn("Exec=/usr/local/bin/desktop-settings --page appearance", appearance.read_text())
        workspace = share / "plasma/plasmoids/org.adamantium.workspace/contents/ui"
        self.assertEqual((workspace / "display.svg").read_bytes(),
                         (self.desktop / "appearance/display.svg").read_bytes())
        controls = share / "plasma/plasmoids/org.adamantium.controls/contents/ui"
        source = (controls / "ControlPanel.qml").read_text()
        self.assertIn('favorites: ["org.adamantium.appearance.desktop"]', source)
        for icon in ("adamantium-appearance", "adamantium-system-controls", "adamantium-lock"):
            self.assertIn(f'glyph: "{icon}"', source)
        header = source.split("component RoundButton:", 1)[1].split("component Tile:", 1)[0]
        self.assertIn("isMask: false", header)
        for file in ("Level", "Brightness", "Sound", "ControlPanel"):
            self.assertTrue((controls / (file + ".qml")).is_file())
        for file in ("wifi", "focus", "display", "capture"):
            ET.parse(controls / (file + ".svg"))
        kwin = (self.xdg / "kwinrc").read_text().splitlines()
        self.assertIn("theme=org.adamantium.window", kwin)
        self.assertIn("ButtonsOnLeft=XIA", kwin)
        self.assertIn("ButtonsOnRight=", kwin)
        self.assertIn("FreeFloating=true", (self.xdg / "krunnerrc").read_text())
        launch = share / "applications/org.adamantium.search.desktop"
        self.assertIn("X-KDE-Shortcuts=Meta+Space", launch.read_text())
        self.assertEqual(launch.read_bytes(), (share / "kglobalaccel" / launch.name).read_bytes())
        self.assertFalse((self.xdg / "kglobalshortcutsrc").exists())

    def test_shortcut_activation_respects_installed_services(self):
        service = self.local / "share/dbus-1/services/org.kde.kglobalaccel.service"
        self.install()
        self.assertFalse(service.exists())
        for program in ("bin/kwin_x11", "lib/libexec/kglobalacceld"):
            path = self.local / program
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch(mode=0o755)
        self.install()
        self.assertIn("Exec=/usr/local/lib/libexec/kglobalacceld", service.read_text())
        for path in (service, self.xdg / "kwinrc", self.xdg / "krunnerrc"):
            path.write_text("Custom defaults\n")
        self.install()
        for path in (service, self.xdg / "kwinrc", self.xdg / "krunnerrc"):
            self.assertEqual(path.read_text(), "Custom defaults\n")

    def test_search_logout_only_contacts_existing_x11_owner(self):
        stop = self.xdg / "plasma-workspace/shutdown/adamantium-search.sh"
        self.install()
        self.assertFalse(stop.exists())
        programs = self.local / "bin"
        programs.mkdir(exist_ok=True)
        for name in ("dbus-send", "kquitapp6", "kwin_x11"):
            (programs / name).touch(mode=0o755)
        self.install()
        self.assertTrue(stop.stat().st_mode & 0o111)
        script = stop.read_text().replace("/usr/local/bin/dbus-send", "lookup")
        script = script.replace("/usr/bin/timeout 2 /usr/local/bin/kquitapp6", "quit_search")

        def logout(session="x11", bus="session", owner="   :1.42"):
            env = {"XDG_SESSION_TYPE": session, "DBUS_SESSION_BUS_ADDRESS": bus,
                   "OWNER": owner}
            mocks = """
lookup() {
    [ "$6" = org.freedesktop.DBus.GetNameOwner ] &&
        [ "$7" = string:org.kde.krunner ] && [ -n "$OWNER" ] &&
        printf %s "$OWNER"
}
quit_search() { echo "$@"; }
"""
            return subprocess.check_output(["sh", "-c", mocks + script], env=env, text=True)

        self.assertEqual(logout(), "--service :1.42 krunner\n")
        self.assertEqual(logout(owner=""), "")
        self.assertEqual(logout(owner="org.kde.krunner"), "")
        self.assertEqual(logout(session="wayland"), "")
        self.assertEqual(logout(bus=""), "")

    def test_framebuffer_backend_is_local_to_x11_kwin(self):
        self.install()
        wrapper = self.local / "libexec/freebsd-desktop/kwin-framebuffer"
        self.assertTrue(wrapper.stat().st_mode & 0o111)
        self.assertIn('exec /usr/local/bin/kwin_x11 "$@"', wrapper.read_text())
        env = self.xdg / "plasma-workspace/env/adamantium-env.sh"
        window_manager = self.local / "bin/kwin_x11"
        window_manager.parent.mkdir(exist_ok=True)
        window_manager.touch(mode=0o755)
        config = self.local / "etc/X11/xorg.conf.d/90-freebsd-desktop-framebuffer.conf"
        config.parent.mkdir(parents=True)
        check = (env.read_text().replace("/usr/local/", "/test/") +
                 '\nprintf "%s %s" "${KDEWM:-default}" "${QT_QUICK_BACKEND:-default}"')
        # Mirror the installed paths in a private test tree, including spaces.
        check = check.replace("/test/", '"$BASE"/')
        def run(session="x11", **settings):
            return subprocess.check_output(["sh", "-c", check], text=True,
                env={"XDG_SESSION_TYPE": session, "BASE": str(self.local), **settings})
        self.assertEqual(run(), "default default")
        config.write_text('Identifier "Firmware framebuffer"\n')
        self.assertEqual(run(), str(wrapper) + " default")
        self.assertEqual(run("wayland"), "default default")
        self.assertEqual(run(KDEWM="custom"), "custom default")
        self.assertEqual(run(QT_QUICK_BACKEND="software"), "default software")
        config.write_text('Identifier "Administrator display"\n')
        self.assertEqual(run(), "default default")

    def test_boot_splash_preserves_configuration_and_passphrase_prompts(self):
        boot = self.target / "boot"
        (boot / "images").mkdir(parents=True)
        (boot / "images/adamantium.png").write_bytes(b"test")
        (self.target / "etc").mkdir()
        fstab = self.target / "etc/fstab"
        fstab.write_text("/dev/ada0p2.eli / ufs rw 1 1\n")
        config = boot / "loader.conf.d/desktop-appearance.conf"
        self.install()
        self.assertFalse(config.exists())
        fstab.write_text("/dev/ada0p2 / ufs rw 1 1\n")
        (boot / "loader.conf").write_text('splash="/boot/local.png"\n')
        self.install()
        self.assertFalse(config.exists())
        (boot / "loader.conf").write_text("")
        self.install()
        self.assertIn('adamantium_quiet="YES"', config.read_text())
        config.write_text('adamantium_quiet="NO"\n')
        self.install()
        self.assertEqual(config.read_text(), 'adamantium_quiet="NO"\n')

    def test_service_messages_respect_explicit_preferences(self):
        setup = (self.desktop / "setup.sh").read_text()
        start = setup.index('if [ -f "$target/boot/loader.conf.d/desktop-appearance.conf" ]')
        snippet = setup[start:setup.index("in_target /usr/sbin/sysrc desktop_graphics_enable", start)]
        command = 'target=$1; in_target() { echo "$@"; }\n' + snippet

        def plan():
            return subprocess.check_output(["sh", "-c", command, "check", self.target], text=True)

        etc = self.target / "etc"
        etc.mkdir(parents=True)
        (etc / "rc.conf").write_text("# rc_startmsgs=YES\n")
        self.assertEqual(plan(), "")
        flag = self.target / "boot/loader.conf.d/desktop-appearance.conf"
        flag.parent.mkdir(parents=True)
        flag.touch()
        self.assertIn("rc_startmsgs=NO", plan())
        for path in (etc / "rc.conf", etc / "rc.conf.local"):
            path.write_text('  rc_startmsgs="YES"\n')
            self.assertEqual(plan(), "")
            path.unlink()

    def test_install_preserves_local_choices_and_package_files(self):
        self.xdg.mkdir(parents=True)
        vendor = self.xdg / "kcm-about-distrorc"
        vendor.write_text("Vendor defaults\n")
        self.install()
        lock = self.xdg / "kscreenlockerrc"
        lock.unlink()
        lock.symlink_to("local-lock-config")
        for path in (self.sddm, self.xdg / "kdeglobals"):
            path.write_text("Custom defaults\n")
        self.install()
        self.assertTrue(lock.is_symlink())
        self.assertFalse(lock.exists())
        self.assertEqual(vendor.read_text(), "Vendor defaults\n")
        for path in (self.sddm, self.xdg / "kdeglobals"):
            self.assertEqual(path.read_text(), "Custom defaults\n")


class USBImage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "disc.iso"
        self.target = Path(tmp.name) / "stick.img"
        self.capacity = 512 * 512
        data = bytearray(256 * 512)
        data[510:512] = b"\x55\xaa"
        data[450] = 0xee
        struct.pack_into("<II", data, 454, 1, 255)
        data[32768:32775] = b"\x01CD001\x01"
        struct.pack_into("<I", data, 32768 + 80, 55)
        struct.pack_into(">I", data, 32768 + 84, 55)
        table = bytearray(32 * 512)
        for offset, kind, first, last in ((0, usb.BOOT, 34, 58), (128, usb.EFI, 80, 100)):
            struct.pack_into("<16s16xQQ", table, offset, kind, first, last)
        for here, other, entries in ((1, 255, 2), (255, 1, 223)):
            fields = [b"EFI PART", 65536, 92, 0, 0, here, other, 34, 222,
                      bytes(range(16)), entries, 128, 128, zlib.crc32(table)]
            fields[3] = zlib.crc32(usb.HEADER.pack(*fields))
            usb.HEADER.pack_into(data, here * 512, *fields)
            data[entries * 512:(entries + 32) * 512] = table
        self.source.write_bytes(data)

    def test_relocate_backup_and_preserve_payload(self):
        original = self.source.read_bytes()
        usb.create(self.source, self.target, self.capacity)
        result = self.target.read_bytes()
        self.assertEqual(len(result), self.capacity)
        self.assertEqual(usb.HEADER.unpack_from(result, 512)[5:9], (1, 511, 34, 478))
        self.assertEqual(usb.HEADER.unpack_from(result, -512)[5:9], (511, 1, 34, 478))
        self.assertEqual(result[1024:223 * 512], original[1024:223 * 512])
        self.assertEqual(result[223 * 512:256 * 512], bytes(33 * 512))
        self.assertEqual(self.source.read_bytes(), original)

    def test_equal_capacity_and_one_sector_larger(self):
        # Old and new backup tables overlap when enlarged by one sector.
        original = self.source.read_bytes()
        for delta in (0, 512):
            path = self.target.with_suffix(f".{delta}")
            usb.create(self.source, path, len(original) + delta)
            image = path.read_bytes()
            self.assertEqual(image[1024:223 * 512], original[1024:223 * 512])
            self.assertEqual(image[-33 * 512:-512], original[-33 * 512:-512])
            self.assertEqual(usb.HEADER.unpack_from(image, -512)[5], len(image) // 512 - 1)
            if delta == 0:
                self.assertEqual(image, original)

    def test_boot_affinity_respects_allowed_cpus(self):
        with patch.object(usb_boot.os, "sched_getaffinity", return_value={7, 4}, create=True), \
                patch.object(usb_boot.shutil, "which", return_value="/usr/bin/taskset"):
            self.assertEqual(usb_boot.affinity("xhci", "auto"), ["taskset", "-c", "4"])
            self.assertEqual(usb_boot.affinity("xhci", "unrestricted"), [])
            self.assertEqual(usb_boot.affinity("ehci", "auto"), [])
            self.assertEqual(usb_boot.affinity("xhci", "7"), ["taskset", "-c", "7"])
            for arg in ("-1", "0", "1-7"):
                with self.assertRaises(ValueError):
                    usb_boot.affinity("xhci", arg)

    def test_usb_stop_on_failed_boot(self):
        output = self.target.parent / "results"
        argv = ["usb_boot", str(self.source), str(output), "--rounds", "3",
                "--boot-cpu", "unrestricted"]
        with patch("sys.argv", argv), patch("builtins.print"), \
                patch.object(usb_boot, "boot", side_effect=[None, RuntimeError]) as boot:
            with self.assertRaises(RuntimeError):
                usb_boot.main()
            self.assertEqual([call.args[1:] for call in boot.call_args_list],
                             [("round-01-discovery", False), ("round-01-priority", True)])

    def test_efi_control_uses_its_own_image(self):
        output = self.target.parent / "efi-test"
        argv = ["usb_boot", "--efi-probe", str(output), "--boot-cpu", "unrestricted"]
        with patch("sys.argv", argv), patch("builtins.print"), \
                patch.object(usb_boot, "probe_image", return_value=self.source) as build, \
                patch.object(usb_boot, "boot") as boot:
            usb_boot.main()
            build.assert_called_once_with(output)
            self.assertEqual([call.args[1:] for call in boot.call_args_list],
                             [("discovery", False), ("priority", True)])
            self.assertEqual(boot.call_args.args[0].image, self.source)

    def test_never_overwrite_and_reject_invalid_size(self):
        for value in (4096, self.capacity + 1):
            with self.assertRaises(ValueError):
                usb.create(self.source, self.target, value)
        self.assertFalse(self.target.exists())
        self.target.symlink_to(self.source)
        with self.assertRaises(FileExistsError):
            usb.create(self.source, self.target, self.capacity)
        with self.assertRaises(FileExistsError):
            usb.create(self.source, self.source, self.capacity)

    def test_reject_damage_and_remove_partial_output(self):
        data = bytearray(self.source.read_bytes())
        for position in (510, 528, 1024, 32768, -1024, -512):
            data[position] ^= 1
            self.source.write_bytes(data)
            with self.subTest(offset=position), self.assertRaises(ValueError):
                usb.create(self.source, self.target, self.capacity)
            self.assertFalse(self.target.exists())
            data[position] ^= 1
        self.source.write_bytes(data)
        with patch.object(usb.os, "fsync", side_effect=OSError), self.assertRaises(OSError):
            usb.create(self.source, self.target, self.capacity)
        self.assertFalse(self.target.exists())


class ReleasePackages(unittest.TestCase):
    def test_waypipe_and_connectivity_profiles(self):
        groups = fetch.package_groups()
        self.assertTrue({"bash", "sudo"} <= set(groups["bootstrap"]))
        self.assertEqual(set(groups["connectivity"]), {"wireguard-tools", "openvpn", "blocky"})
        self.assertEqual(groups["browser"], ["falkon"])
        abi = "FreeBSD:16:amd64"
        packages = {name: {"name": name, "version": "1", "abi": abi, "origin": "test/" + name}
                    for group, names in groups.items() for name in names if group != "waypipe"}
        packages["python312"] = {"version": "1"}
        packages["python3"]["deps"] = {"python312": {"version": "1"}}
        for group in ("python", "python-extra"):
            for name in groups[group]:
                packages["py312-" + name] = packages.pop(name)
        deps = {name: {"version": "1", "origin": packages[name]["origin"]}
                for name in groups["waypipe-libs"]}
        waypipe = {"name": "waypipe", "abi": abi, "origin": "net/waypipe", "deps": deps}
        with self.assertRaisesRegex(ValueError, "waypipe"):
            fetch.desktop_profiles(packages)
        combined = fetch.desktop_profiles(packages | {"waypipe": waypipe})
        self.assertEqual(combined, fetch.desktop_profiles(packages, waypipe=waypipe))
        for selected in combined.values():
            self.assertTrue({"bash", "sudo", "waypipe", "falkon", *groups["connectivity"]} <= selected)
        core = fetch.core_selection(packages)
        self.assertTrue({"bash", "sudo"} <= core)
        self.assertTrue(core.isdisjoint({"waypipe", "falkon", *groups["connectivity"]}))
        for change in ({"abi": "FreeBSD:15:amd64"}, {"origin": "test/waypipe"},
                       {"deps": {}}, {"deps": deps | {"other": {"version": "1"}}},
                       {"deps": deps | {"zstd": dict(deps["zstd"], version="2")}},
                       {"deps": deps | {"zstd": dict(deps["zstd"], origin="test/other")}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                fetch.desktop_profiles(packages, waypipe=waypipe | change)
        with self.assertRaisesRegex(ValueError, "unnecessary"):
            fetch.desktop_profiles(packages | {"waypipe": waypipe}, waypipe=waypipe)

    def test_eva_python_is_in_core_and_desktop_profiles(self):
        groups = {name: names for name, names in fetch.package_groups().items()
                  if name != "waypipe"}
        self.assertEqual(groups["eva"], ["python314", "py314-sqlite3", "uv"])
        catalogue = {name: {"version": "1"} for names in groups.values() for name in names}
        catalogue["python312"] = {"version": "1"}
        catalogue["python3"]["deps"] = {"python312": {"version": "1"}}
        for group in ("python", "python-extra"):
            for name in groups[group]:
                catalogue["py312-" + name] = catalogue.pop(name)
        profiles = fetch.desktop_profiles(catalogue, groups)
        self.assertEqual(set(profiles), {"desktop", "desktop-lts"})
        for selected in (*profiles.values(), fetch.core_selection(catalogue, groups)):
            self.assertTrue({"python314", "py314-sqlite3", "uv"} <= selected)

    def test_waypipe_supplement_is_checked_separately(self):
        abi = "FreeBSD:16:amd64"
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder) / "repo"
            disc = Path(folder) / "disc"
            disc.mkdir()
            (disc / "METALOG").touch()
            for profile, name in (("workstation", "zstd"), ("waypipe", "waypipe")):
                directory = repo if profile == "workstation" else repo / "waypipe"
                (directory / "All").mkdir(parents=True)
                records = []
                for item in ("packagesite.pkg", "data.pkg", "meta.conf"):
                    path = directory / item
                    path.write_text(profile)
                    records.append({"file": item, "sha256": verify.digest(path)})
                archive = directory / "All" / (name + ".pkg")
                with tarfile.open(archive, "w") as tar:
                    payload = json.dumps({"name": name, "version": "1", "origin": "net/waypipe",
                                          "abi": abi, "deps": {"zstd": {"version": "1"}}}).encode()
                    header = tarfile.TarInfo("+COMPACT_MANIFEST")
                    header.size = len(payload)
                    tar.addfile(header, io.BytesIO(payload))
                records.append({"file": "All/" + archive.name, "name": name,
                                "version": "1", "sha256": verify.digest(archive)})
                bundle = {"version": 1, "abi": abi, "repository": "test", "profile": profile,
                          "files": records}
                if profile == "workstation":
                    bundle["waypipe"] = "separate"
                (directory / "bundle.json").write_text(json.dumps(bundle))
                if profile == "workstation":
                    with self.assertRaisesRegex(ValueError, "missing Waypipe supplement"):
                        stage.stage_desktop(stage.Disc(disc), repo, abi)
            staging = stage.Disc(disc)
            stage.stage_desktop(staging, repo, abi)
            staging.finish()
            root = disc / "usr/freebsd-desktop"
            self.assertIn("waypipe/All/waypipe.pkg", (disc / "METALOG").read_text())
            components = verify.desktop_components
            with patch.object(verify, "desktop_components",
                              side_effect=lambda *args: components(*args) if len(args) == 3 else {}):
                self.assertEqual(verify.verify_packages(root), (2, {"waypipe": "1"}))
                data = json.loads((root / "bundle.json").read_text())
                data["files"][-1]["version"] = "2"
                (root / "bundle.json").write_text(json.dumps(data))
                with self.assertRaisesRegex(ValueError, "Incompatible Waypipe dependencies"):
                    verify.verify_packages(root)
                (root / "waypipe/All/waypipe.pkg").write_text("broken")
                with self.assertRaisesRegex(ValueError, "Desktop archive changed"):
                    verify.verify_packages(root)

    def test_one_pass_verified_cache(self):
        data = b"package data" * 200000
        digest = hashlib.sha256(data).hexdigest()
        value = int.from_bytes(hashlib.blake2b(data).digest(), "little")
        alphabet = "ybndrfg8ejkmcpqxot1uwisza345h769"
        pkg = "2$" + "".join(alphabet[(value >> shift) & 31] for shift in range(0, 512, 5))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "archives"
            targets = [root / str(n) / "app.pkg" for n in range(3)]
            with (patch.object(fetch, "request_slot"),
                  patch.object(fetch.urllib.request, "urlopen", side_effect=lambda *a, **kw: io.BytesIO(data)) as get,
                  fetch.concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool):
                results = list(pool.map(lambda t: fetch.download("example", t, pkg, cache), targets))
                self.assertEqual(results, [digest] * 3)
                self.assertEqual(get.call_count, 1)
                entry, = cache.glob("*.pkg")
                self.assertTrue(all(t.read_bytes() == data and not t.samefile(entry) for t in targets))
                entry.write_bytes(b"bad archive")
                targets[0].write_bytes(b"bad output")
                self.assertEqual(fetch.download("example", targets[0], pkg, cache), digest)
                self.assertEqual(get.call_count, 2)
                self.assertEqual(entry.read_bytes(), data)
                self.assertEqual(fetch.download("example", targets[0], digest), digest)
                self.assertEqual(get.call_count, 2)
                with self.assertRaisesRegex(ValueError, "checksum"):
                    fetch.download("example", targets[1], "0" * 64, cache)
                self.assertEqual(targets[1].read_bytes(), data)
                self.assertEqual(list(cache.glob("*.pkg")), [entry])

    def test_portal_update_matches_existing_desktop(self):
        abi = "FreeBSD:16:amd64"
        portal = "xdg-desktop-portal"
        bundle = {"abi": abi, "files": [{"file": "data.pkg"},
                  {"name": portal, "version": "1.22.1_2"}, {"name": "glib", "version": "1"}]}
        packages = {portal: {"abi": abi, "version": "1.22.2",
                             "deps": {"glib": {"version": "1"}}}}
        self.assertEqual(fetch.portal_selection(packages, bundle, abi), {portal})
        with self.assertRaisesRegex(ValueError, "1.22.2"):
            fetch.portal_selection({portal: dict(packages[portal], version="1.22.1_2")}, bundle, abi)
        with self.assertRaisesRegex(ValueError, "ABI"):
            fetch.portal_selection(packages, bundle, "FreeBSD:15:amd64")
        for dep in ("glib", "missing"):
            packages[portal]["deps"] = {dep: {"version": "2"}}
            with self.assertRaisesRegex(ValueError, dep):
                fetch.portal_selection(packages, bundle, abi)

    def test_separate_portal_catalogue(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo, disc = root / "repo", root / "disc"
            disc.mkdir()
            (disc / "METALOG").write_text("")
            portal = "xdg-desktop-portal"
            for src, profile, version in ((repo, "workstation", "1.22.1_2"),
                                          (repo / "portal-update", "portal-update", "1.22.2")):
                (src / "All").mkdir(parents=True)
                records = []
                for name in ("meta.conf", "data.pkg", "packagesite.pkg", "All/portal.pkg"):
                    path = src / name
                    path.write_text(version)
                    records.append({"file": name, "sha256": verify.digest(path)})
                records[-1].update(name=portal, version=version)
                (src / "bundle.json").write_text(json.dumps({
                    "version": 1, "profile": profile, "abi": "FreeBSD:16:amd64", "files": records}))
            staging = stage.Disc(disc)
            stage.stage_desktop(staging, repo, "FreeBSD:16:amd64")
            staging.finish()
            media = disc / "usr/freebsd-desktop"
            self.assertEqual((media / "data.pkg").read_text(), "1.22.1_2")
            self.assertEqual((media / "portal-update/data.pkg").read_text(), "1.22.2")
            self.assertIn("portal-update/All/portal.pkg", (disc / "METALOG").read_text())
            with patch.object(verify, "desktop_components",
                              side_effect=[{portal: "1.22.1_2"}, {portal: "1.22.2"}]):
                count, components = verify.verify_packages(media)
                self.assertEqual(count, 2)
                self.assertEqual(components[portal], "1.22.2")
                self.assertEqual(components["original_portal"], "1.22.1_2")
            (media / "portal-update/All/portal.pkg").write_bytes(b"damaged")
            with patch.object(verify, "desktop_components", return_value={portal: "1.22.1_2"}):
                with self.assertRaisesRegex(ValueError, "Desktop archive changed"):
                    verify.verify_packages(media)

    def test_mesa_firmware_fallback_respects_devices_and_overrides(self):
        desktop = ROOT.parents[1] / "usr.sbin/bsdinstall/desktop"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("10_nvidia.json", "50_mesa.json"):
                (root / name).touch()
            config = root / "90-freebsd-desktop-framebuffer.conf"
            rc = (desktop / "sddm-egl.sh").read_text()
            rc = rc.replace("/usr/local/etc/X11/xorg.conf.d", tmp)
            rc = rc.replace("/usr/local/share/glvnd/egl_vendor.d", tmp).replace("/dev/", tmp + "/")

            def select(value="FOO=bar", **env):
                return subprocess.check_output(
                    ["sh", "-ec", rc + '\nprintf %s "$sddm_env"'],
                    env=dict(sddm_env=value, PATH="/bin:/usr/bin", **env), text=True)

            self.assertEqual(select(), "FOO=bar")
            config.write_text('Driver "scfb"\n')
            self.assertEqual(select(), "FOO=bar")
            for driver in ("scfb", "vesa"):
                config.write_text(f'# Managed by desktop_graphics.\n  Driver "{driver}"\n')
                self.assertEqual(select(), f"FOO=bar __EGL_VENDOR_LIBRARY_FILENAMES={root}/50_mesa.json")
            self.assertEqual(select(sddm_env_file="/admin"), "FOO=bar")
            self.assertEqual(select(__EGL_VENDOR_LIBRARY_DIRS="/other"), "FOO=bar")
            explicit = "__EGL_VENDOR_LIBRARY_FILENAMES=/admin"
            self.assertEqual(select(explicit), explicit)
            (root / "dri").mkdir()
            for device in (root / "nvidia0", root / "dri/card1"):
                device.symlink_to("/dev/null")
                self.assertEqual(select(), "FOO=bar")
                device.unlink()
            (root / "10_nvidia.json").unlink()
            self.assertEqual(select(), "FOO=bar")

    def test_private_nvidia_is_pinned_to_archive_module_and_base(self):
        setup = (ROOT.parents[1] / "usr.sbin/bsdinstall/desktop/setup.sh").read_text()
        self.assertEqual(verify.PRIVATE_NVIDIA, stage.PRIVATE_NVIDIA)
        for digest in (verify.PRIVATE_MODULE, verify.PRIVATE_NVIDIA):
            self.assertIn(digest, setup)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "METALOG").touch()
            repo = root / "desktop-ports"
            repo.mkdir()
            archive = root / "replacement.pkg"
            archive.write_bytes(b"local package")
            base = {"name": "nvidia-kmod", "sha256":
                    "17d2563ceef66b3bdd149b45bfb748365c0ac6826c57be2ab157976bd0e90ee7"}
            bundle = {"abi": "FreeBSD:16:amd64", "files": [{}, {}, {}, base]}
            (repo / "bundle.json").write_text(json.dumps(bundle))
            original = {"nvidia-kmod": "620.85.02.1600033", "nvidia.ko_sha256":
                        "ca9fc60f7a144ed83e7c07f0c1fac70d7a6d8475703f0fa63ed32ee9e640d9b2"}
            replacement = {"nvidia-kmod": "620.85.02.1600033_1", "nvidia.ko_sha256": verify.PRIVATE_MODULE}
            disc = stage.Disc(root)
            with self.assertRaisesRegex(ValueError, "Unverified private"):
                stage.stage_private_nvidia(disc, root, archive)
            pin = verify.digest(archive)
            with patch.object(stage, "PRIVATE_NVIDIA", pin):
                stage.stage_private_nvidia(disc, root, archive)
            media = root / "usr/freebsd-desktop"
            with patch.object(verify, "PRIVATE_NVIDIA", pin), \
                    patch.object(verify, "verify_bundle", return_value=bundle), \
                    patch.object(verify, "desktop_components", side_effect=[
                        original.copy(), replacement, original, original, original, original]):
                count, versions = verify.verify_packages(media)
                self.assertEqual(count, 2)
                self.assertEqual(versions["nvidia.ko_sha256"], verify.PRIVATE_MODULE)
                with self.assertRaisesRegex(ValueError, "Unexpected NVIDIA"):
                    verify.verify_packages(media)
                bundle["abi"] = "FreeBSD:15:amd64"
                with self.assertRaisesRegex(ValueError, "Incompatible base"):
                    verify.verify_packages(media)
                bundle["abi"] = "FreeBSD:16:amd64"
                (media / "private-nvidia.pkg").write_bytes(b"modified")
                with self.assertRaisesRegex(ValueError, "Unverified private"):
                    verify.verify_packages(media)

    def test_qualification_checks_actual_package_versions_and_module(self):
        components = {"xdg-desktop-portal": "1.22.1_2", "nvidia-kmod": "620.85.02.1600033",
                      "nvidia.ko_sha256": "ca9fc60f7a144ed83e7c07f0c1fac70d7a6d8475703f0fa63ed32ee9e640d9b2"}
        self.assertEqual(len(verify.known_issues(components)), 2)
        setup = (ROOT.parents[1] / "usr.sbin/bsdinstall/desktop/setup.sh").read_text()
        self.assertIn(components["nvidia.ko_sha256"], setup)
        self.assertIn("1.22.2", setup)
        components["nvidia.ko_sha256"] = "a" * 64
        for version in ("1.22.1_10", "1.22.2rc1", "unknown"):
            components["xdg-desktop-portal"] = version
            self.assertEqual(len(verify.known_issues(components)), 1)
        for version in ("1.22.2", "1.22.2_1,1", "1.23.0"):
            components["xdg-desktop-portal"] = version
            self.assertEqual(verify.known_issues(components), [])

    def test_package_identity_comes_from_archive(self):
        frontend = dict(name="xdg-desktop-portal", version="1.22.2", file="frontend.pkg")
        with patch.object(subprocess, "check_output", return_value=json.dumps(
                {**frontend, "version": "1.22.1_2"}).encode()):
            with self.assertRaisesRegex(ValueError, "Incorrect package identity"):
                verify.desktop_components(ROOT, [frontend])
        for entries in ([], [frontend, frontend]):
            with self.assertRaisesRegex(ValueError, "Expected one"):
                verify.desktop_components(ROOT, entries)

    def test_required_desktop_assets_are_installed_and_verified(self):
        installer = ROOT.parents[1] / "usr.sbin/bsdinstall"
        makefile = (installer / "Makefile").read_text().split()
        packaged = {token.removeprefix("desktop/") for token in makefile
                    if token.startswith("desktop/")}
        manuals = installer / "desktop/manuals"
        self.assertEqual({"manuals/" + path.name for path in manuals.glob("*.md")},
                         {name for name in packaged if name.startswith("manuals/")})
        self.assertIn("${DESKTOPDIR}/manuals", makefile)
        self.assertEqual(packaged, set(verify.DESKTOP_FILES))
        for filename in verify.DESKTOP_FILES:
            with self.subTest(filename=filename):
                self.assertTrue((installer / "desktop" / filename).is_file())
                self.assertIn("desktop/" + filename, makefile)
                self.assertIn(verify.ASSETS + "/" + filename, verify.EXPECTED["base.txz"])
                source = "usr/src/usr.sbin/bsdinstall/desktop/" + filename
                self.assertIn(source, verify.EXPECTED["src.txz"])
        examples = (ROOT.parents[1] / "share/examples/Makefile").read_text().split()
        for path, source in verify.HOST_TOOLS.items():
            self.assertIn(Path(path).name, examples)
            self.assertIn(path, verify.EXPECTED["base.txz"])
            self.assertIn("usr/src/" + source, verify.EXPECTED["src.txz"])

    def test_both_manager_targets_are_required(self):
        def archive(paths, makefile=b"install-core: helpers\ninstall-ui:\n", headers=None):
            stream = io.BytesIO()
            with tarfile.open(fileobj=stream, mode="w:gz") as bundle:
                for name in paths:
                    content = makefile if name == "Makefile" else b"test"
                    info = tarfile.TarInfo(name)
                    info.pax_headers = headers or {}
                    info.size = len(content)
                    bundle.addfile(info, io.BytesIO(content))
            return stream.getvalue()

        verify.verify_manager(archive(verify.MANAGER_FILES), None)
        for prefix in ("LIBARCHIVE", "SCHILY"):
            with self.assertRaisesRegex(ValueError, "host extended attributes"):
                verify.verify_manager(archive(
                    verify.MANAGER_FILES, headers={prefix + ".xattr.$LXMOD": "1"}), None)
        with self.assertRaisesRegex(ValueError, "install-core"):
            verify.verify_manager(archive(verify.MANAGER_FILES, b"install-ui:\n"), None)
        with self.assertRaisesRegex(ValueError, "Missing manager files"):
            verify.verify_manager(archive(verify.MANAGER_FILES - {"src/vm-lockfd.c"}), None)

    def test_graphics_detection_excludes_guest_and_subvendor(self):
        script = ROOT.parents[1] / "usr.sbin/bsdinstall/desktop/plasma-select.sh"

        def drivers(rows):
            return subprocess.check_output(
                ["sh", "-c", '. "$1"; desktop_graphics_drivers', "sh", script],
                text=True, input=rows).split()

        guest = ("ppt0@pci0:2:0:0: class=0x030000 vendor=0x10de subvendor=0x1002\n"
                 "hdac0@pci0:2:0:1: class=0x040300 vendor=0x10de\n")
        host = "vgapci0@pci0:0:2:0: class=0x030000 vendor=0x8086 subvendor=0x10de\n"
        self.assertEqual(drivers(guest), ["none"])
        self.assertEqual(drivers(guest + host), ["intel"])
        self.assertEqual(drivers(host + host + guest.replace("ppt0", "vgapci1")),
                         ["intel", "nvidia"])

    def test_dependency_versions_are_pinned(self):
        catalogue = {
            "app": {"version": "1", "deps": {"lib": {"version": "2"}}},
            "lib": {"version": "2", "deps": {"runtime": {"version": "3"}}},
            "runtime": {"version": "3"},
        }
        self.assertEqual(fetch.dependency_closure(catalogue, {"app"}),
                         {"app", "lib", "runtime"})
        catalogue["lib"]["version"] = "1"
        with self.assertRaisesRegex(ValueError, "Unresolved dependency"):
            fetch.dependency_closure(catalogue, {"app"})
        with self.assertRaisesRegex(ValueError, "missing"):
            fetch.dependency_closure(catalogue, {"absent"})

    def test_core_closure_does_not_require_desktop_packages(self):
        groups = {
            "bootstrap": ["pkg", "ca_root_nss", "sudo"],
            "guest": ["bhyve-firmware"],
            "desktop": ["plasma", "xorg"],
        }
        catalogue = {name: {"version": "1"} for name in
                     ("pkg", "ca_root_nss", "sudo", "python3", "python312", "bhyve-firmware")}
        catalogue["python3"]["deps"] = {"python312": {"version": "1"}}
        self.assertEqual(fetch.core_selection(catalogue, groups), set(catalogue))
        del catalogue["python312"]
        with self.assertRaisesRegex(ValueError, "Unresolved dependency"):
            fetch.core_selection(catalogue, groups)

    def test_linuxbox_runtime_is_explicit_without_nvidia(self):
        # Keep the Linux interpreter when a newer X11 package drops its
        # transitive dependency. Core needs only the native Python.
        groups = fetch.package_groups()
        runtime = {"linux-rl9-xorg-libs", "linux-rl9-python39"}
        self.assertTrue(runtime.issubset(groups["linux-x11"]))
        groups = {name: groups[name] for name in ("bootstrap", "guest", "linux-x11", "linux")}
        groups.update(desktop=["python3"], latest=["plasma6-plasma"], lts=["plasma6lts-plasma"])
        catalogue = {name: {"version": "1"} for names in groups.values() for name in names}
        catalogue["python312"] = {"version": "1"}
        catalogue["python3"]["deps"] = {"python312": {"version": "1"}}
        for selected in fetch.desktop_profiles(catalogue, groups).values():
            self.assertTrue(runtime.issubset(selected))
        self.assertTrue(runtime.isdisjoint(fetch.core_selection(catalogue, groups)))

    def test_package_paths_and_digest(self):
        self.assertEqual(fetch.package_path({"path": "All/Hashed/test-1~2$abcd.pkg"}),
                         "All/Hashed/test-1~2$abcd.pkg")
        for path in ("../test.pkg", "All/../test.pkg", "All/https://example.org/a.pkg",
                     "All/invalid name.pkg", "All/manifest.json"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                fetch.package_path({"path": path})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "package"
            data = b"example"
            path.write_bytes(data)
            self.assertTrue(fetch.archive_matches(path, hashlib.sha256(data).hexdigest()))
            self.assertFalse(fetch.archive_matches(path, "0" * 64))

    def test_plasma_profiles_do_not_mix_incompatible_dependencies(self):
        groups = ("desktop python3\nlatest plasma6-desktop dolphin\n"
                  "lts plasma6lts-desktop krusader\npython pyside6\n")
        catalogue = {
            name: {"version": "1"} for name in
            ("python3", "python312", "py312-pyside6", "plasma6-desktop",
             "plasma6lts-desktop", "dolphin", "krusader")
        }
        catalogue["python3"]["deps"] = {"python312": {"version": "1"}}
        catalogue["dolphin"]["deps"] = {"plasma6-desktop": {"version": "1"}}
        with patch.object(Path, "read_text", return_value=groups):
            self.assertEqual(fetch.desktop_selection(catalogue), set(catalogue))
            catalogue["krusader"]["deps"] = {"plasma6-desktop": {"version": "1"}}
            with self.assertRaisesRegex(ValueError, "Plasma lts profile"):
                fetch.desktop_selection(catalogue)

    def test_reject_upstream_updaters_in_media_and_installation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "base.txz"
            for command in verify.UPSTREAM_UPDATERS:
                with self.subTest(command=command), patch.object(verify.subprocess, "check_output",
                                                                  return_value=f"'/{command}'\n"):
                    with self.assertRaisesRegex(ValueError, "Upstream system updater"):
                        verify.verify_update_commands(root)
                with tarfile.open(path, "w:xz") as archive:
                    archive.addfile(tarfile.TarInfo("./" + command))
                (root / "MANIFEST").write_text(f"base.txz {verify.digest(path)} 1\n")
                with self.assertRaisesRegex(ValueError, "Upstream system updater"):
                    verify.verify_distsets(root)
            with patch.object(verify.subprocess, "check_output", return_value="'/var/db/freebsd-update'\n"):
                verify.verify_update_commands(root)

    def test_installer_command_cannot_be_a_directory(self):
        command = "usr/libexec/bsdinstall/desktop"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "base.txz"
            member = tarfile.TarInfo(command)
            member.type = tarfile.DIRTYPE
            member.mode = 0o755
            with tarfile.open(path, "w:xz") as archive:
                archive.addfile(member)
            (root / "MANIFEST").write_text(f"base.txz {verify.digest(path)} 1\n")
            with patch.object(verify, "EXPECTED", {"base.txz": (command,)}):
                with self.assertRaisesRegex(ValueError, "not an executable installer"):
                    verify.verify_distsets(root)

    def test_live_kernel_modules_and_programs_match_install_sets(self):
        for key in verify.LIVE_BINARIES:
            name = "base.txz" if key in verify.BASE_PROGRAMS else "kernel.txz"
            self.assertIn(key, verify.EXPECTED[name])
            with self.subTest(binary=key), tempfile.TemporaryDirectory() as folder, \
                    patch.object(verify, "EXPECTED", {name: (key,)}):
                root = Path(folder)
                path = root / name
                live = root / "live" / key
                live.parent.mkdir(parents=True)
                live.write_bytes(b"good")
                live.chmod(0o755)
                with tarfile.open(path, "w:xz") as archive:
                    member = tarfile.TarInfo("./" + key)
                    member.mode, member.size = 0o555, 4
                    archive.addfile(member, io.BytesIO(b"good"))
                (root / "MANIFEST").write_text(f"{name} {verify.digest(path)} 1\n")
                verify.verify_distsets(root, live=root / "live")
                live.write_bytes(b"old!")
                with self.assertRaisesRegex(ValueError, "binaries differ"):
                    verify.verify_distsets(root, live=root / "live")
                if key in verify.BASE_PROGRAMS:
                    live.write_bytes(b"good")
                    live.chmod(0o644)
                    with self.assertRaisesRegex(ValueError, "not executable"):
                        verify.verify_distsets(root, live=root / "live")

    def test_packaged_regressions_must_be_executable(self):
        key = "usr/tests/usr.sbin/bhyve/uart_backend_test"
        self.assertIn(key, verify.EXPECTED["tests.txz"])
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(verify, "EXPECTED", {"tests.txz": (key,)}):
            root = Path(folder)
            path = root / "tests.txz"
            with tarfile.open(path, "w:xz") as archive:
                member = tarfile.TarInfo(key)
                member.mode, member.size = 0o444, 4
                archive.addfile(member, io.BytesIO(b"test"))
            (root / "MANIFEST").write_text(f"tests.txz {verify.digest(path)} 1\n")
            with self.assertRaisesRegex(ValueError, "executable regression test"):
                verify.verify_distsets(root)

    def test_installer_library_required_and_matches_live_source(self):
        key = "usr/libexec/bsdinstall/zfsboot.subr"
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(verify, "EXPECTED", {"base.txz": (key,)}):
            root = Path(folder)
            archive_path = root / "base.txz"
            source = root / verify.INSTALLER[key]
            live = root / "live" / key
            for path in (source, live):
                path.parent.mkdir(parents=True)
                path.write_bytes(b"lib")
            for present in (False, True):
                with tarfile.open(archive_path, "w:xz") as archive:
                    if present:
                        member = tarfile.TarInfo(key)
                        member.size, member.mode = 3, 0o444
                        archive.addfile(member, io.BytesIO(b"lib"))
                (root / "MANIFEST").write_text(
                    f"base.txz {verify.digest(archive_path)} {int(present)}\n")
                if not present:
                    with self.assertRaisesRegex(ValueError, "is missing"):
                        verify.verify_distsets(root)
            verify.verify_distsets(root, root, live=root / "live")
            live.write_bytes(b"stale")
            with self.assertRaisesRegex(ValueError, "Live installer mismatch"):
                verify.verify_distsets(root, root, live=root / "live")
            source.write_bytes(b"new")
            with self.assertRaisesRegex(ValueError, "Installer source mismatch"):
                verify.verify_distsets(root, root)

    def test_offline_catalogue_staging_rejects_invalid_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo, disc = root / "repo", root / "disc"
            repo.mkdir()
            disc.mkdir()
            (disc / "METALOG").write_text("")
            records = []
            for name in ("meta.conf", "data.pkg", "packagesite.pkg", "All/Hashed/test.pkg"):
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(name.encode())
                records.append({"file": name, "sha256": hashlib.sha256(name.encode()).hexdigest()})
            manifest = {"abi": "FreeBSD:16:amd64", "version": 1, "files": records}
            (repo / "bundle.json").write_text(json.dumps(manifest))
            target = stage.Disc(disc)
            stage.stage_desktop(target, repo, manifest["abi"])
            target.finish()
            self.assertEqual((disc / "usr/freebsd-desktop/All/Hashed/test.pkg").read_bytes(),
                             b"All/Hashed/test.pkg")
            for name in ("meta.conf", "data.pkg", "packagesite.pkg", "All/Hashed/test.pkg",
                         "bundle.json"):
                self.assertIn("./usr/freebsd-desktop/" + name + " type=file",
                              (disc / "METALOG").read_text())
            (repo / "All/Hashed/test.pkg").write_bytes(b"damaged")
            with self.assertRaisesRegex(ValueError, "checksum failed"):
                stage.stage_desktop(stage.Disc(disc), repo, manifest["abi"])
            records[0]["file"] = "../outside"
            (repo / "bundle.json").write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "Invalid desktop bundle filename"):
                stage.stage_desktop(stage.Disc(disc), repo, manifest["abi"])
