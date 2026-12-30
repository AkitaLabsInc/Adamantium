# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the installed theme gallery in a disposable Workstation account."""

from pathlib import Path
import runpy
import subprocess
import sys
import time


def layout():
    config = Path.home() / ".config/plasma-org.kde.plasma.desktop-appletsrc"
    return sorted(line for line in config.read_text().splitlines()
                  if line.startswith(("plugin=", "launchers=", "location=", "formfactor=")))


def main():
    marker = Path.home() / sys.argv[1]
    settings = runpy.run_path("/usr/local/bin/desktop-settings")
    app = settings["settings_application"]()
    window = settings["Workstation"]("appearance", initial_refresh=False)
    window.timer.stop()
    window.statusBar().clearMessage()
    gallery = window.gallery
    window.show()

    def wait(check, seconds=45):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            app.processEvents()
            if check():
                return
            time.sleep(0.04)
        raise RuntimeError("Timed out waiting for the theme change")

    def capture(name):
        print("PREVIEW", name, flush=True)
        wait(marker.with_suffix("." + name).exists)

    if not gallery.active or gallery.active.name != "Original" or len(gallery.cards) != 10:
        raise RuntimeError("A fresh Workstation account must start in Original")
    baseline = layout()
    icons = gallery.icons
    if len(icons.rows) != 5 or not icons.active or icons.active.name != "Studio":
        raise RuntimeError("Missing Adamantium icon styles")
    if hasattr(icons, "browse"):
        from PyQt6.QtGui import QIcon
        if icons.browse.isHidden():
            raise RuntimeError("Missing application icon catalog")
        for row in icons.rows.values():
            for light in (False, True):
                directory = row.family.directory(light) / "scalable/apps"
                for name in ("org.kde.falkon", "chatgpt", "bitwarden", "org.gimp.GIMP", "akita-wais"):
                    if QIcon(str(directory / (name + ".svg"))).pixmap(24, 24).isNull():
                        raise RuntimeError(f"Cannot render {name} in {directory}")
    capture("Original")
    config = Path.home() / ".config/plasma-org.kde.plasma.desktop-appletsrc"
    for action in ("Pearl", "Undo", "Ember", "Tide", "Veil", "Dune", "Bloom", "Aurora", "Halo", "Onyx", "Original"):
        name = "Original" if action == "Undo" else action
        if action == "Undo":
            gallery.undo.click()
        else:
            previous = gallery.active
            gallery.cards[name].click()
            if gallery.active != previous or gallery.busy:
                raise RuntimeError(f"Preview unexpectedly changed the desktop to {name}")
            gallery.apply.click()
        wait(lambda: not gallery.busy)
        theme = gallery.active
        if not theme or theme.name != name or gallery.apply.isEnabled():
            raise RuntimeError(f"Failed to apply {name}. {gallery.message.text()}")
        wait(lambda: str(theme.wallpaper) in config.read_text(), 10)
        splash = subprocess.check_output(["kreadconfig6", "--file", "ksplashrc", "--group", "KSplash",
                                          "--key", "Theme"], text=True).strip()
        if splash != theme.package:
            raise RuntimeError(f"{name} left the session splash set to {splash}")
        if layout() != baseline:
            raise RuntimeError(f"Changing to {name} moved panels or changed pinned launchers")
        expected = tuple(map(int, theme.window.split(",")))
        for widget in (app, window.heading):
            if widget.palette().window().color().getRgb()[:3] != expected:
                raise RuntimeError(f"{name} left a stale palette on {widget}")
        expected_style = next(row.family for row in icons.rows.values() if name in row.family.themes)
        if icons.active != expected_style:
            raise RuntimeError(f"Wrong icons in {name}. Expected {expected_style.name}, got {icons.active}")
        print("APPLIED", action, theme.package, flush=True)
        if action in ("Pearl", "Ember"):
            capture(action)
        elif action == "Halo":
            window.hide()
            capture("Halo")
            window.show()
        elif action == "Onyx":
            capture("Onyx")
            window.hide()
            capture("Desktop")
            window.show()
            gallery.icons_tab.click()
            capture("Icons")
            for family in ("Pulse", "Undo", "Line", "Forma", "Studio", "Alloy"):
                previous = icons.active
                target = "Alloy" if family == "Undo" else family
                if family == "Undo":
                    icons.undo.click()
                else:
                    icons.rows[family].click()
                    if icons.active != previous or gallery.busy:
                        raise RuntimeError(f"Preview applied {family} before confirmation")
                    icons.apply.click()
                wait(lambda: not gallery.busy)
                if icons.active != icons.rows[target].family or icons.apply.isEnabled():
                    raise RuntimeError(f"Failed to apply {family} icons. {icons.message.text()}")
                if layout() != baseline or str(theme.wallpaper) not in config.read_text():
                    raise RuntimeError("Icon style changed the layout or wallpaper")
                if app.palette().window().color().getRgb()[:3] != expected:
                    raise RuntimeError("Icon style changed the color scheme")
                print("ICONS", family, icons.active.name, flush=True)
                if family == "Pulse":
                    capture("Pulse")
            gallery.themes_tab.click()
    if not window.close():
        raise RuntimeError("Settings failed to close")
    print("APPEARANCE_PASSED", flush=True)


if __name__ == "__main__":
    main()
