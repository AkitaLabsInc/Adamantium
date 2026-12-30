# SPDX-License-Identifier: BSD-2-Clause
"""Check installed Workstation entry points without executing desktop actions."""

import configparser
from pathlib import Path
import re
import runpy
import shlex
import shutil


def commands(path):
    entry = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    entry.optionxform = str
    entry.read_string(path.read_text(), source=str(path))
    main = entry["Desktop Entry"]
    if main.getboolean("Hidden", False):
        raise ValueError(f"{path} is hidden")
    if "TryExec" in main and not shutil.which(main["TryExec"]):
        raise ValueError(f"{path} cannot find {main['TryExec']}")
    groups = ["Desktop Entry"]
    groups.extend("Desktop Action " + name for name in main.get("Actions", "").split(";") if name)
    for group in groups:
        if group not in entry or not entry[group].get("Exec", "").strip():
            raise ValueError(f"{path} lacks a command for {group}")
        argv = shlex.split(entry[group]["Exec"])
        # The two console launchers wrap another program, one through sudo.
        while True:
            if not argv or not shutil.which(argv[0]):
                raise ValueError(f"{path} cannot launch {group}: {argv}")
            program = Path(argv[0]).name
            if program == "konsole" and "-e" in argv:
                argv = argv[argv.index("-e") + 1:]
            elif program == "sudo":
                argv = argv[1:]
            else:
                break
        yield argv


def installed_entries(source, prefix):
    share = prefix / "share"
    apps = share / "applications"
    autostart = prefix / "etc/xdg/autostart"
    special = {"session.desktop": autostart / "freebsd-desktop.desktop",
               "systemmonitor.desktop": autostart / "adamantium-systemmonitor.desktop"}
    for file in sorted(source.glob("*.desktop")):
        if file.name.startswith("adamantium-"):
            target = share / "plasma/systemsettings/externalmodules" / file.name
        else:
            target = special.get(file.name, apps / ("freebsd-" + file.name))
        if file.read_bytes() != target.read_bytes():
            raise ValueError(f"Installed entry differs from {file}: {target}")
        yield target
    yield share / "kglobalaccel/org.adamantium.search.desktop"
    yield autostart / "vm-bhyve-tray.desktop"
    # Resolve the panel's actual service IDs, plus the menu and dock pins.
    ids = {"org.kde.kinfocenter.desktop", "org.kde.konsole.desktop", "vm-bhyve.desktop",
           "org.kde.dolphin.desktop" if shutil.which("dolphin") else "org.kde.krusader.desktop"}
    if (source / "appearance/start.html").is_file():
        ids.add("org.kde.falkon.desktop")
    if (source / "appearance/dock-pins.js").is_file():
        ids.add("org.kde.plasma-systemmonitor.desktop")
    if (source / "appearance/start.js").is_file():
        ids.add("org.kde.iconexplorer.desktop")
        yield share / "adamantium/applications/org.kde.plasma.themeexplorer.desktop"
        yield share / "adamantium/applications/org.kde.plasma.lookandfeelexplorer.desktop"
    for name in ("QuickLaunch.qml", "ControlPanel.qml"):
        qml = (source / "appearance" / name).read_text()
        ids.update(re.findall(r'"([\w.-]+\.desktop)"', qml))
    for name in sorted(ids):
        yield apps / name
    for name in ("org.kde.discover.desktop", "org.kde.discover.urlhandler.desktop"):
        yield share / "adamantium/applications" / name


def main():
    prefix = Path("/usr/local")
    source = Path("/usr/share/bsdinstall/desktop")
    # R28 and earlier bundled the parsers inside main(). Never call main()
    # here, even when the selected action normally opens a harmless window.
    parsers = {name: runpy.run_path(str(prefix / "bin" / name)).get("parse_args")
               for name in ("desktop-settings", "vmcenter")}
    entries = set(installed_entries(source, prefix))
    count = 0
    for path in sorted(entries):
        for argv in commands(path):
            parse = parsers.get(Path(argv[0]).name)
            if parse:
                try:
                    parse(argv[1:])
                except SystemExit as exc:
                    raise ValueError(f"{path} has invalid arguments: {argv}") from exc
            count += 1
    print(f"DESKTOP_LAUNCHERS_PASSED {len(entries)} entries, {count} commands")


if __name__ == "__main__":
    main()
