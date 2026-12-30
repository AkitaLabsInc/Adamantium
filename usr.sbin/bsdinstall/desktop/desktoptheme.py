# SPDX-License-Identifier: BSD-2-Clause
"""Follow Plasma colors and icons even with Qt's generic Unix platform theme."""

import configparser
import os
from pathlib import Path
import re

from PyQt6.QtGui import QColor, QIcon, QPalette

PREFIX = Path("/usr/local")

# Scope these rules to the application content. Native confirmation dialogs
# keep the platform's default, destructive and cancel button treatments.
WORKSTATION_STYLE = """
    QLineEdit#search {
        padding: 6px 5px; border-radius: 10px; background: palette(base);
        border: 1px solid rgba(132, 146, 164, 55);
    }
    QLineEdit#search:focus { border-color: palette(link); }
    QWidget#workstation QPushButton, QWidget#workstation QToolButton#history {
        padding: 6px 10px; border-radius: 8px;
        background: rgba(119, 144, 178, 34); border: 1px solid rgba(127, 139, 158, 62);
    }
    QWidget#workstation QToolButton#history { padding: 7px; }
    QWidget#workstation QPushButton:hover, QWidget#workstation QToolButton#history:hover {
        background: rgba(119, 144, 178, 60);
    }
    QWidget#workstation QPushButton:pressed, QWidget#workstation QToolButton#history:pressed {
        background: rgba(119, 144, 178, 88);
    }
    QWidget#workstation QPushButton:focus, QWidget#workstation QToolButton#history:focus {
        border-color: palette(link);
    }
    QWidget#workstation QPushButton:disabled, QWidget#workstation QToolButton#history:disabled {
        background: rgba(119, 144, 178, 14); border-color: rgba(127, 139, 158, 34);
    }
"""


def preferences():
    home = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    if not home.is_absolute():
        home = Path.home() / ".config"
    return [home / "kdedefaults/kdeglobals", home / "kdeglobals"]


def catalog():
    path = PREFIX / "share/adamantium/themes"
    if not path.is_file():
        path = Path(__file__).with_name("appearance") / "themes"
    return [line.split("|") for line in path.read_text(encoding="utf-8").splitlines()]


def plasma_fallback(app, *, refresh=False):
    """Pick up kdeglobals when Qt falls back to its generic Unix theme."""
    if not refresh and QIcon.themeName() not in ("", "hicolor"):
        return
    config = configparser.ConfigParser(strict=False, interpolation=None, delimiters=("=",))
    try:
        files = preferences()
        config.read(PREFIX / "etc/xdg/kdeglobals", encoding="utf-8")
        system_scheme = config.get("General", "ColorScheme", fallback="")
        config.read(files, encoding="utf-8")
        icons = config.get("Icons", "Theme", fallback="")
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", icons):
            QIcon.setThemeName(icons)
        # Only replace Qt's factory palette on a stock Adamantium scheme.
        palette = app.palette()
        scheme = config.get("General", "ColorScheme", fallback="")
        if not refresh and palette.window().color() != QColor("#efefef"):
            return
        if not any(row[2] == scheme for row in catalog()):
            return
        # KDE can store just the selected scheme name in kdedefaults. Use
        # its palette before applying explicit per-user color overrides.
        if scheme != system_scheme:
            config.read([PREFIX / "share/color-schemes" / (scheme + ".colors"),
                         *files], encoding="utf-8")
        for role, group, key in (
            ("Window", "Window", "BackgroundNormal"), ("WindowText", "Window", "ForegroundNormal"),
            ("Base", "View", "BackgroundNormal"), ("AlternateBase", "View", "BackgroundAlternate"),
            ("Text", "View", "ForegroundNormal"), ("PlaceholderText", "View", "ForegroundInactive"),
            ("Button", "Button", "BackgroundNormal"), ("ButtonText", "Button", "ForegroundNormal"),
            ("Highlight", "Selection", "BackgroundNormal"), ("HighlightedText", "Selection", "ForegroundNormal"),
            ("Link", "Window", "ForegroundLink"), ("LinkVisited", "Window", "ForegroundVisited"),
            ("ToolTipBase", "Tooltip", "BackgroundNormal"),
            ("ToolTipText", "Tooltip", "ForegroundNormal"),
        ):
            rgb = config.get("Colors:" + group, key).split(",")
            if len(rgb) != 3 or not all(0 <= int(v) <= 255 for v in rgb):
                return
            palette.setColor(QPalette.ColorRole[role], QColor(*map(int, rgb)))
        for role in ("Text", "ButtonText", "WindowText"):
            palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole[role],
                             palette.placeholderText().color())
        app.setPalette(palette)
    except (configparser.Error, OSError, UnicodeError, ValueError, IndexError):
        return
