// SPDX-License-Identifier: BSD-2-Clause
import QtQuick
import org.kde.falkon 1.0 as Falkon
import org.kde.plasma.private.kicker as Kicker

Falkon.PluginInterface {
    // Launch the installed application without passing a URL or arguments.
    Kicker.SimpleFavoritesModel {
        id: tor
        favorites: ["freebsd-falkon-tor.desktop"]
    }

    init: function(state, settingsPath) {}
    unload: function() {}
    testPlugin: function() { return true }

    acceptNavigationRequest: function(tab, url, type, mainFrame) {
        // QWebEnginePage::NavigationTypeLinkClicked is 0. Never handle
        // redirects, subframes, typed URLs or requests from other pages.
        if (!mainFrame || type !== 0 || !tab.current ||
            tab.url !== "file:///usr/local/share/adamantium/start.html" ||
            url !== "adamantium-browser://tor/" || tor.count !== 1)
            return true
        tor.trigger(0, "", null)
        return false
    }
}
