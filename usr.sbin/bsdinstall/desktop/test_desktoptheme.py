# SPDX-License-Identifier: BSD-2-Clause
"""Install the Workstation collection in a staging tree and test palette selection."""

import configparser
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QColor, QIcon, QPalette
from PyQt6.QtWidgets import QApplication

import desktoptheme


def settings(path):
    config = configparser.ConfigParser(interpolation=None)
    config.read_string(path.read_text())
    return config


def luminance(rgb):
    channels = [int(v) / 255 for v in rgb.split(",")]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055)**2.4 for c in channels)
    return 0.2126*r + 0.7152*g + 0.0722*b


class Appearance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        target = tempfile.TemporaryDirectory()
        cls.addClassCleanup(target.cleanup)
        cls.prefix = Path(target.name) / "usr/local"
        cls.share = cls.prefix / "share"
        installer = Path(__file__).parent / "appearance/install.sh"
        subprocess.run(["sh", installer, target.name], check=True)

    def test_global_theme_dependencies_and_contrast(self):
        default = settings(self.prefix / "etc/xdg/kdeglobals")
        self.assertEqual(default["KDE"]["LookAndFeelPackage"], "org.adamantium.desktop.original")
        catalog = (self.share / "adamantium/themes").read_text().splitlines()
        self.assertEqual(len(catalog), 10)
        self.assertEqual(default["KDE"]["widgetStyle"], "Fusion")
        for row in catalog:
            variant, package, scheme, mode, description, window, view, button, accent, selection, *art = row.split("|")
            scene = art[0] if art else variant
            theme = self.share / "plasma/look-and-feel" / package
            metadata = json.loads((theme / "metadata.json").read_text())["KPlugin"]
            self.assertEqual(metadata["Id"], theme.name)
            self.assertEqual(metadata["Name"], "Adamantium " + variant)
            contents = theme / "contents"
            self.assertTrue((contents / "previews/preview.png").read_bytes().startswith(b"\x89PNG"))
            options = settings(contents / "defaults")
            self.assertEqual(options["Wallpaper"]["Image"], "Adamantium" + scene)
            self.assertEqual(options["kdeglobals][KDE"]["widgetStyle"], "Fusion")
            self.assertEqual(options["kcminputrc][Mouse"]["cursorTheme"], "Adwaita")
            self.assertEqual(metadata["Description"], description)
            self.assertEqual((contents / "previews/fullscreenpreview.jpg").resolve(strict=True),
                             self.share / f"wallpapers/Adamantium{scene}/contents/images/3840x2160.jpg")
            splash = options["ksplashrc][KSplash"]["Theme"]
            self.assertEqual(splash, package)
            self.assertIn(f'readonly property string scene: "{scene}"',
                          (contents / "splash/Splash.qml").read_text())
            name = options["kdeglobals][General"]["ColorScheme"]
            colors = settings(self.share / "color-schemes" / (name + ".colors"))
            self.assertEqual(name, scheme)
            self.assertEqual(colors["Colors:Window"]["BackgroundNormal"], window)
            self.assertEqual(colors["Colors:Window"]["ForegroundLink"], accent)
            self.assertEqual(colors["Colors:Selection"]["BackgroundNormal"], selection)
            self.assertEqual(colors["General"]["Name"],
                             "Adamantium Dark" if scheme == "Adamantium" else metadata["Name"])
            self.assertEqual(colors["General"]["ColorScheme"], name)
            for section in ("Window", "View", "Button", "Selection", "Tooltip", "Header", "Complementary"):
                group = colors["Colors:" + section]
                for role in ("ForegroundNormal", "ForegroundInactive", "ForegroundLink"):
                    with self.subTest(scheme=name, section=section, role=role):
                        lo, hi = sorted(luminance(group[key]) for key in ("BackgroundNormal", role))
                        self.assertGreaterEqual((hi + 0.05) / (lo + 0.05), 4.5)

    def test_theme_inspection_tools_preserve_selection(self):
        from themegallery import AppearanceGallery
        with tempfile.TemporaryDirectory() as home, patch.object(desktoptheme, "PREFIX", self.prefix), \
                patch.dict(os.environ, XDG_CONFIG_HOME=home), patch("themegallery.shutil.which") as which:
            which.side_effect = lambda program: program if program != "iconexplorer" else None
            calls = []
            panel = AppearanceGallery(lambda *args: calls.append(args))
            self.addCleanup(panel.close)
            actions = panel.tools.menu().actions()
            self.assertEqual([a.text() for a in actions],
                             ["Plasma Theme Explorer", "Plasma Global Theme Explorer"])
            for action in actions:
                action.trigger()
            panel.cards["Onyx"].click()
            actions[1].trigger()
            self.assertEqual(calls, [("plasmathemeexplorer", "--theme", "adamantium"),
                                     ("lookandfeelexplorer", "--lookandfeel", "org.adamantium.desktop.original"),
                                     ("lookandfeelexplorer", "--lookandfeel", "org.adamantium.desktop.onyx")])
            self.assertEqual(panel.active.name, "Original")
            self.assertFalse((Path(home) / "kdeglobals").exists())

    def test_gallery_preview_apply_undo_and_failure(self):
        from PyQt6.QtCore import QProcess
        from themegallery import AppearanceGallery
        with tempfile.TemporaryDirectory() as home, patch.object(desktoptheme, "PREFIX", self.prefix), \
                patch.dict(os.environ, XDG_CONFIG_HOME=home):
            self.addCleanup(self.app.setPalette, self.app.palette())
            self.addCleanup(QIcon.setThemeName, QIcon.themeName())
            panel = AppearanceGallery()
            self.addCleanup(panel.close)
            self.assertEqual(panel.active.name, "Original")
            self.assertEqual(panel.active.wallpaper, panel.cards["Veil"].theme.wallpaper)
            self.assertNotEqual(panel.active.scheme, panel.cards["Veil"].theme.scheme)
            self.assertEqual(len(panel.cards), 10)
            self.assertTrue(all(not card.image.isNull() for card in panel.cards.values()))
            config = Path(home) / "kdeglobals"
            with patch.object(panel, "run") as command:
                panel.cards["Halo"].click()
                self.assertEqual(panel.selected.name, "Halo")
                command.assert_not_called()
                self.assertFalse(config.exists())
                panel.apply.click()
                command.assert_called_once_with("plasma-apply-lookandfeel", ["-a", "org.adamantium.desktop.halo"])
                self.assertTrue(panel.busy)
                self.assertFalse(panel.isEnabled())
                panel.process.setProgram("plasma-apply-lookandfeel")
                config.write_text("[KDE]\nLookAndFeelPackage=org.adamantium.desktop.halo\n"
                                  "[General]\nColorScheme=AdamantiumHalo\n")
                panel.finished(0, QProcess.ExitStatus.NormalExit)
                command.assert_called_with("plasma-apply-wallpaperimage", [str(panel.selected.wallpaper)])
                panel.process.setProgram("plasma-apply-wallpaperimage")
                panel.finished(0, QProcess.ExitStatus.NormalExit)
                self.assertFalse(panel.busy)
                self.assertEqual(panel.active.name, "Halo")
                self.assertEqual(self.app.palette().window().color(), QColor(21, 21, 43))
                panel.undo.click()
                command.assert_called_with("plasma-apply-lookandfeel", ["-a", "org.adamantium.desktop.original"])
                panel.error(QProcess.ProcessError.FailedToStart)
                self.assertFalse(panel.busy)
                self.assertTrue(panel.isEnabled())
                self.assertTrue(panel.apply.isEnabled())
                self.assertEqual(panel.active.name, "Halo")
                self.assertIn("try again", panel.message.text())

    def test_icons_and_fallbacks_across_families(self):
        from themegallery import icon_styles
        self.addCleanup(QIcon.setThemeName, QIcon.themeName())
        self.addCleanup(QIcon.setThemeSearchPaths, QIcon.themeSearchPaths())
        QIcon.setThemeSearchPaths([str(self.share / "icons")])
        icons = (Path(__file__).parent / "appearance/icon-library").read_text().splitlines()
        self.assertGreaterEqual(len(icons), 80)
        self.assertEqual(len(icon_styles()), 5)
        for style in icon_styles():
            for light in (True, False):
                name = style.package(light)
                QIcon.setThemeName(name)
                root = self.share / "icons" / name
                for spec in icons:
                    where, names, *_ = spec.split("|")
                    for icon in names.split():
                        with self.subTest(theme=name, icon=icon):
                            path = root / "scalable" / where / (icon + ".svg")
                            self.assertTrue(path.is_file())
                            self.assertEqual(ElementTree.parse(path).getroot().get("viewBox"), "0 0 64 64")
                            self.assertFalse(QIcon.fromTheme(icon).pixmap(24, 24).isNull())
                for icon in ("go-previous", "video-display", "document-save", "system-shutdown",
                             "media-playback-start", "edit-undo", "audio-volume-high-symbolic"):
                    self.assertFalse(QIcon.fromTheme(icon).pixmap(16, 16).isNull(), (name, icon))

    def test_app_icons_by_launcher_name_and_style(self):
        from themegallery import icon_styles
        self.addCleanup(QIcon.setThemeName, QIcon.themeName())
        self.addCleanup(QIcon.setThemeSearchPaths, QIcon.themeSearchPaths())
        QIcon.setThemeSearchPaths([str(self.share / "icons")])
        catalog = (self.share / "adamantium/app-icons").read_text().splitlines()
        apps = [row.split("|")[0].split() for row in catalog]
        self.assertGreaterEqual(len(apps), 100)
        aliases = [name for names in apps for name in names]
        self.assertEqual(len(aliases), len(set(aliases)))
        self.assertTrue(set("""
            google-chrome chromium-browser org.kde.falkon brave-browser firefox vivaldi
            claude gemini chatgpt github org.mozilla.Thunderbird code mullvad-vpn
            com.bitwarden.desktop torbrowser betterbird whatsapp spotify org.telegram.desktop
            signal-desktop org.gimp.GIMP org.freecad.FreeCAD org.blender.Blender
            akita-wais akita-ospreyvr akita-supermodem akita-decepticon akita-t150
        """.split()).issubset(aliases))
        artwork = {names[0]: set() for names in apps}
        for style in icon_styles():
            for light in (False, True):
                theme = style.package(light)
                QIcon.setThemeName(theme)
                directory = self.share / "icons" / theme / "scalable/apps"
                shapes = set()
                for names in apps:
                    with self.subTest(theme=theme, app=names[0]):
                        path = directory / (names[0] + ".svg")
                        content = path.read_bytes()
                        paths = ElementTree.fromstring(content).findall(".//{*}path")
                        shapes.add(tuple(p.get("d") for p in paths))
                        artwork[names[0]].add(content)
                        for name in names:
                            self.assertEqual((directory / (name + ".svg")).read_bytes(), content, name)
                            self.assertFalse(QIcon.fromTheme(name).pixmap(16, 16).isNull(), name)
                        image = QIcon.fromTheme(names[0]).pixmap(64, 64).toImage()
                        self.assertFalse(image.isNull())
                        self.assertTrue(any(image.pixelColor(x, y).alpha() > 128
                                            for y in range(0, image.height(), 4)
                                            for x in range(0, image.width(), 4)))
                self.assertEqual(len(shapes), len(apps), theme)
        for name, designs in artwork.items():
            # Five different families, with an inverted Line mark on light backgrounds.
            self.assertEqual(len(designs), 6, name)

    def test_app_icon_browser_search_and_copy_without_applying(self):
        from themegallery import AppearanceGallery, AppIconBrowser
        with tempfile.TemporaryDirectory() as home, patch.object(desktoptheme, "PREFIX", self.prefix), \
                patch.dict(os.environ, XDG_CONFIG_HOME=home):
            panel = AppearanceGallery()
            self.addCleanup(panel.close)
            panel.icons_tab.click()
            icons = panel.icons
            self.assertFalse(icons.browse.isHidden())
            icons.rows["Alloy"].click()
            opened = []
            with patch.object(AppIconBrowser, "exec", lambda dialog: opened.append(dialog)):
                icons.browse.click()
            dialog, = opened
            self.assertEqual(dialog.table.columnCount(), 6)
            self.assertGreaterEqual(dialog.table.rowCount(), 100)
            self.assertFalse(dialog.grab().isNull())
            dialog.search.setText(" ORG.Telegram.Desktop ")
            self.assertEqual(dialog.name.text(), "telegram")
            for col in range(1, 6):
                item = dialog.table.item(dialog.table.currentRow(), col)
                self.assertFalse(item.icon().pixmap(32, 32).isNull())
            with patch.object(QApplication, "clipboard") as clipboard:
                dialog.copy.click()
                clipboard.return_value.setText.assert_called_once_with("telegram")
            dialog.category.setCurrentText("Akita Labs")
            self.assertFalse(dialog.copy.isEnabled())
            self.assertEqual(dialog.name.text(), "")
            dialog.search.clear()
            self.assertTrue(dialog.copy.isEnabled())
            self.assertTrue(dialog.count.text().startswith("5 of "))
            self.assertEqual(icons.active.name, "Studio")
            self.assertEqual(icons.selected.name, "Alloy")
            self.assertFalse((Path(home) / "kdeglobals").exists())

    def test_icon_picker_survives_missing_or_damaged_app_index(self):
        from themegallery import IconGallery, icon_styles
        with tempfile.TemporaryDirectory() as directory, patch.object(desktoptheme, "PREFIX", Path(directory)):
            gallery = IconGallery(icon_styles())
            self.addCleanup(gallery.close)
            self.assertTrue(gallery.browse.isHidden())
            catalog = Path(directory) / "share/adamantium/app-icons"
            catalog.parent.mkdir(parents=True)
            catalog.write_text("../invalid|Example|Tools\n")
            with patch("themegallery.AppIconBrowser") as browser:
                gallery.browse_icons()
                browser.assert_not_called()
            self.assertIn("unavailable", gallery.message.text())
            self.assertEqual(len(gallery.rows), 5)

    def test_settings_finds_the_icon_browser_without_opening_it(self):
        from hostsettings import Workstation
        with tempfile.TemporaryDirectory() as home, patch.object(desktoptheme, "PREFIX", self.prefix), \
                patch.dict(os.environ, XDG_CONFIG_HOME=home):
            window = Workstation("system", initial_refresh=False)
            self.addCleanup(window.deleteLater)
            self.addCleanup(window.close)
            window.timer.stop()
            with patch("themegallery.AppIconBrowser") as browser:
                window.search.setText("Browse app icons")
                window.find_setting()
                self.assertTrue(window.gallery.icons_tab.isChecked())
                self.assertIs(window.destinations["Browse app icons"][1], window.gallery.icons.browse)
                browser.assert_not_called()
            self.assertFalse((Path(home) / "kdeglobals").exists())

    def test_symbol_catalog_and_application_mark(self):
        icons = self.share / "icons"
        mark = "scalable/apps/akita-wais.svg"
        self.assertEqual(ElementTree.parse(icons / "hicolor" / mark).getroot().get("viewBox"), "0 0 177 64")
        self.assertEqual(ElementTree.parse(icons / "Adamantium" / mark).getroot().get("viewBox"), "0 0 64 64")
        names = set()
        for row in (Path(__file__).parent / "appearance/symbols").read_text().splitlines():
            aliases = row.split("|")[0].split()
            for name in aliases:
                self.assertNotIn(name, names)
                names.add(name)
                for style in ("Adamantium", "AdamantiumLight"):
                    path = icons / style / "status"
                    self.assertEqual((path / (name + "-symbolic.svg")).resolve(strict=True),
                                     path / (aliases[0] + ".svg"))
                    self.assertEqual(ElementTree.parse(path / (name + ".svg")).getroot().get("viewBox"),
                                     "0 0 24 24")
        self.assertGreaterEqual(len(names), 110)

    def test_inset_controls_and_onyx(self):
        decoration = self.share / "kwin/decorations/org.adamantium.window/contents/ui/main.qml"
        text = decoration.read_text()
        for key in ("Close", "Minimize", "MaximizeRestore"):
            self.assertIn("DecorationOptions.DecorationButton" + key, text)
        self.assertIn("Accessible.name: caption", text)
        self.assertIn("frame.maximized ?", text)
        self.assertNotIn("ctx.arc(", text)
        for color in ("#ff655e", "#ffbf42", "#48d38b"):
            self.assertNotIn(color, text)
        scheme = settings(self.share / "color-schemes/AdamantiumOnyx.colors")
        for section in ("Window", "View", "Button", "Selection", "Tooltip", "Header", "Complementary"):
            group = scheme["Colors:" + section]
            for key in ("BackgroundNormal", "BackgroundAlternate", "ForegroundNormal",
                        "ForegroundInactive", "ForegroundLink", "DecorationFocus"):
                rgb = [int(c) for c in group[key].split(",")]
                self.assertLessEqual(max(rgb)-min(rgb), 6, (section, key))
        self.assertLess(luminance(scheme["Colors:Window"]["BackgroundNormal"]), .005)

    def test_icon_preview_and_undo_do_not_apply_another_theme(self):
        from PyQt6.QtCore import QProcess
        from themegallery import AppearanceGallery
        with tempfile.TemporaryDirectory() as home, patch.object(desktoptheme, "PREFIX", self.prefix), \
                patch.dict(os.environ, XDG_CONFIG_HOME=home):
            self.addCleanup(QIcon.setThemeName, QIcon.themeName())
            panel = AppearanceGallery()
            self.addCleanup(panel.close)
            panel.icons_tab.click()
            icons = panel.icons
            self.assertEqual(icons.active.name, "Studio")
            config = Path(home) / "kdeglobals"
            with patch.object(panel.process, "start") as start:
                icons.rows["Pulse"].click()
                start.assert_not_called()
                self.assertFalse(config.exists())
                icons.apply.click()
                start.assert_called_once_with(str(self.prefix / "lib/libexec/plasma-changeicons"),
                                              ["AdamantiumPulse"])
                config.write_text("[Icons]\nTheme=AdamantiumPulse\n")
                panel.finished(0, QProcess.ExitStatus.NormalExit)
                self.assertEqual(icons.active.name, "Pulse")
                self.assertEqual(panel.active.name, "Original")
                self.assertFalse(icons.apply.isEnabled())
                icons.undo.click()
                start.assert_called_with(str(self.prefix / "lib/libexec/plasma-changeicons"), ["Adamantium"])
                panel.error(QProcess.ProcessError.FailedToStart)
                self.assertFalse(panel.busy)
                self.assertTrue(icons.apply.isEnabled())
                self.assertEqual(icons.active.name, "Pulse")
                self.assertIn("try again", icons.message.text())

    def test_publisher_and_application_licenses(self):
        from hostsettings import AKITA_ORDER, AppLicenses
        with tempfile.TemporaryDirectory() as temp:
            share = Path(temp)
            shutil.copy(Path(__file__).with_name("AKITA-EVALUATION.txt"), share)
            for app in AKITA_ORDER:
                path = share / "akita" / app
                path.mkdir(parents=True)
                (path / "LICENSE").write_text(f"<{app}>")
            dialog = AppLicenses(None, share)
            self.addCleanup(dialog.close)
            self.assertTrue(dialog.text.isReadOnly())
            self.assertIn("Akita Labs Inc. publishes Adamantium", dialog.text.toPlainText())
            self.assertEqual(dialog.choice.count(), 6)
            for index, name in enumerate(AKITA_ORDER, 1):
                dialog.choice.setCurrentIndex(index)
                self.assertEqual(dialog.text.toPlainText(), f"<{name}>")

    def test_palette_aware_surfaces(self):
        style = self.share / "plasma/desktoptheme/adamantium"
        for frame in ("widgets/panel-background", "dialogs/background", "widgets/tooltip"):
            for prefix in ("", "opaque/"):
                doc = ElementTree.parse(style / (prefix + frame + ".svg"))
                self.assertIsNotNone(doc.find(".//*[@id='current-color-scheme']"))
                center = doc.find(".//*[@id='center']")
                self.assertEqual(center.get("class"), "ColorScheme-Background")
                self.assertEqual(center.get("fill"), "currentColor")

    def test_icon_lookup_at_dock_and_sidebar_sizes(self):
        self.addCleanup(QIcon.setThemeName, QIcon.themeName())
        self.addCleanup(QIcon.setThemeSearchPaths, QIcon.themeSearchPaths())
        QIcon.setThemeSearchPaths([str(self.share / "icons")])
        for name, fallback in (("Adamantium", "Adwaita"), ("AdamantiumLight", "Adwaita")):
            index = settings(self.share / "icons" / name / "index.theme")
            self.assertEqual(index["Icon Theme"]["Inherits"].split(",")[0], fallback)
            QIcon.setThemeName(name)
            for icon in ("adamantium", "adamantium-search", "printer", "cupsprinter",
                         "camera-web", "camera-photo", "media-flash-sd-mmc",
                         "drive-removable-media-usb", "user-trash", "user-trash-full",
                         "preferences-system-network", "adamantium-appearance", "adamantium-hardware",
                         "adamantium-sound", "adamantium-power", "adamantium-vpn", "adamantium-keys",
                         "adamantium-system-controls", "adamantium-lock", "input-keyboard", "video-display",
                         "audio-volume-high-symbolic", "brightness-high", "arrow-down",
                         "drive-removable-media-symbolic", "view-refresh", "go-previous", "edit-find"):
                with self.subTest(theme=name, icon=icon):
                    for size in (16, 64):
                        self.assertFalse(QIcon.fromTheme(icon).pixmap(size, size).isNull())

    def test_generic_qt_respects_light_palette_and_user_overrides(self):
        with tempfile.TemporaryDirectory() as home, patch.object(desktoptheme, "PREFIX", self.prefix), \
                patch.dict(os.environ, XDG_CONFIG_HOME=home):
            defaults = Path(home) / "kdedefaults"
            defaults.mkdir()
            (defaults / "kdeglobals").write_text(
                "[General]\nColorScheme=AdamantiumLight\n[Icons]\nTheme=AdamantiumLight\n")
            (Path(home) / "kdeglobals").write_text("[Colors:Window]\nForegroundLink=32,40,64\n")
            self.addCleanup(QIcon.setThemeName, QIcon.themeName())
            self.addCleanup(self.app.setPalette, self.app.palette())
            QIcon.setThemeName("hicolor")
            palette = self.app.palette()
            palette.setColor(QPalette.ColorRole.Window, QColor("#efefef"))
            self.app.setPalette(palette)
            desktoptheme.plasma_fallback(self.app)
            self.assertEqual(self.app.palette().window().color().name(), "#f4f6f9")
            self.assertEqual(self.app.palette().link().color().name(), "#202840")
            self.assertEqual(QIcon.themeName(), "AdamantiumLight")

    @unittest.skipUnless(all(shutil.which(program) for program in
                             ("dbus-run-session", "plasma-apply-lookandfeel", "kreadconfig6")),
                         "Plasma 6 and D-Bus required")
    def test_plasma_round_trip(self):
        # Do not export the caller's display, configuration or session bus.
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / "config"
            config.mkdir()
            env = dict(PATH=os.environ["PATH"], HOME=temp, XDG_RUNTIME_DIR=temp,
                       XDG_CONFIG_HOME=str(config), QT_QPA_PLATFORM="offscreen",
                       XDG_DATA_DIRS=f"{self.share}:/usr/local/share:/usr/share",
                       XDG_CONFIG_DIRS=f"{config}/kdedefaults:{self.prefix}/etc/xdg:/etc/xdg")
            result = subprocess.run(["dbus-run-session", "--", "sh", "-ec", """
                verify_theme() {
                    plasma-apply-lookandfeel -a "$1"
                    test "$(kreadconfig6 --group KDE --key LookAndFeelPackage)" = "$1"
                    test "$(kreadconfig6 --group Icons --key Theme)" = "$4"
                    test "$(kreadconfig6 --group General --key ColorScheme)" = "$2"
                    test "$(kreadconfig6 --group Colors:Window --key BackgroundNormal)" = "$3"
                    test "$(kreadconfig6 --file ksplashrc --group KSplash --key Theme)" = "$1"
                }
                while IFS='|' read -r scene id scheme mode desc window other; do
                    icons=Adamantium
                    case "$scene" in
                    Onyx) icons=AdamantiumAlloy ;;
                    Halo) icons=AdamantiumPulse ;;
                    Veil) icons=AdamantiumLine ;;
                    Tide) icons=AdamantiumFormaLight ;;
                    *) if test "$mode" = Light; then icons=AdamantiumLight; fi ;;
                    esac
                    verify_theme "$id" "$scheme" "$window" "$icons"
                done < "$1"
                verify_theme org.adamantium.desktop Adamantium 24,27,33 Adamantium
                verify_theme org.adamantium.desktop.original Adamantium 24,27,33 Adamantium
            """, "verify", self.share / "adamantium/themes"], env=env, cwd=temp, timeout=45, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
