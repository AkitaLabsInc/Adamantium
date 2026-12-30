# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the installed theme gallery in a disposable Workstation account."""

from pathlib import Path
import runpy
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

    if not gallery.active or gallery.active.name != "Ember" or len(gallery.cards) != 8:
        raise RuntimeError("A fresh Workstation account must start in Ember")
    baseline = layout()
    capture("Ember")
    config = Path.home() / ".config/plasma-org.kde.plasma.desktop-appletsrc"
    for action in ("Pearl", "Undo", "Tide", "Veil", "Dune", "Bloom", "Aurora", "Halo", "Ember"):
        name = "Ember" if action == "Undo" else action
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
        if layout() != baseline:
            raise RuntimeError(f"Changing to {name} moved panels or changed pinned launchers")
        expected = tuple(map(int, theme.window.split(",")))
        for widget in (app, window.heading):
            if widget.palette().window().color().getRgb()[:3] != expected:
                raise RuntimeError(f"{name} left a stale palette on {widget}")
        print("APPLIED", action, theme.package, flush=True)
        if action == "Pearl":
            capture("Pearl")
        elif action == "Halo":
            window.hide()
            capture("Halo")
            window.show()
    if not window.close():
        raise RuntimeError("Settings failed to close")
    print("APPEARANCE_PASSED", flush=True)


if __name__ == "__main__":
    main()
