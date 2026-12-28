# SPDX-License-Identifier: BSD-2-Clause
"""Follow Plasma colors and icons even with Qt's generic Unix platform theme."""

import configparser
import os
from pathlib import Path
import re

from PyQt6.QtGui import QColor, QIcon, QPalette

PREFIX = Path("/usr/local")


def plasma_fallback(app):
    """Pick up kdeglobals when Qt falls back to its generic Unix theme."""
    if QIcon.themeName() not in ("", "hicolor"):
        return
    config = configparser.ConfigParser(strict=False, interpolation=None, delimiters=("=",))
    home = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    if not home.is_absolute():
        home = Path.home() / ".config"
    try:
        preferences = [home / "kdedefaults/kdeglobals", home / "kdeglobals"]
        config.read(PREFIX / "etc/xdg/kdeglobals", encoding="utf-8")
        system_scheme = config.get("General", "ColorScheme", fallback="")
        config.read(preferences, encoding="utf-8")
        icons = config.get("Icons", "Theme", fallback="")
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", icons):
            QIcon.setThemeName(icons)
        # Only replace Qt's factory palette on a stock Adamantium scheme.
        palette = app.palette()
        scheme = config.get("General", "ColorScheme", fallback="")
        if (scheme not in ("Adamantium", "AdamantiumLight") or
                palette.window().color() != QColor("#efefef")):
            return
        # KDE can store just the selected scheme name in kdedefaults. Use
        # its palette before applying explicit per-user color overrides.
        if scheme != system_scheme:
            config.read([PREFIX / "share/color-schemes" / (scheme + ".colors"),
                         *preferences], encoding="utf-8")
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
    except (configparser.Error, UnicodeError, ValueError):
        return
