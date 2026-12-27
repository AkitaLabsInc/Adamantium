// SPDX-License-Identifier: BSD-2-Clause
// Plasma uses this layout on a new desktop or an explicit layout reset.
for (const desktop of desktopsForActivity(currentActivity()))
    desktop.wallpaperPlugin = "org.kde.image";

(function () {
    if (panels().length)
        return;
    const bar = new Panel;
    bar.location = "top";
    const geometry = screenGeometry(bar.screen);
    const compact = geometry.width < 1120 || geometry.height < 760;
    bar.floating = false;
    bar.opacity = "translucent";
    bar.height = 2 * Math.round(Math.max(30, 1.6 * gridUnit) / 2);

    const files = applicationExists("dolphin") ? "org.kde.dolphin" : "org.kde.krusader";
    bar.addWidget("org.kde.plasma.kickoff");
    for (const widget of bar.widgets("org.kde.plasma.kickoff")) {
        widget.currentConfigGroup = ["General"];
        widget.writeConfig("icon", "adamantium");
        widget.writeConfig("menuLabel", "Start");
        // Kickoff's Session preset keeps the Power menu beside the session actions.
        widget.writeConfig("primaryActions", 1);
        widget.writeConfig("systemFavorites", "lock-screen,logout,save-session,switch-user");
        widget.writeConfig("systemApplications", "freebsd-host-settings.desktop,systemsettings.desktop," +
            "org.kde.kinfocenter.desktop,freebsd-updates.desktop");
        widget.writeConfig("favorites", [files + ".desktop", "freebsd-host-settings.desktop",
            "systemsettings.desktop", "org.kde.konsole.desktop", "freebsd-vmcenter.desktop",
            "org.kde.plasma-systemmonitor.desktop", "org.kde.discover.desktop",
            "freebsd-updates.desktop"].join(","));
    }
    if (!compact && knownWidgetTypes.includes("org.adamantium.workspace"))
        bar.addWidget("org.adamantium.workspace");
    if (!compact && knownWidgetTypes.includes("org.kde.plasma.appmenu"))
        bar.addWidget("org.kde.plasma.appmenu");
    bar.addWidget("org.kde.plasma.panelspacer");
    if (knownWidgetTypes.includes("org.freebsd.vmbhyve"))
        bar.addWidget("org.freebsd.vmbhyve");
    // Preserve the input method panel for the same locales as Plasma's template.
    if ("as bn bo brx doi gu hi ja kn kok ko ks lep mai ml mni mr ne or pa sa sat sd si ta te th ur vi zh_CN zh_TW".split(" ").includes(languageId))
        bar.addWidget("org.kde.plasma.kimpanel");
    bar.addWidget("org.kde.plasma.systemtray");
    if (knownWidgetTypes.includes("org.adamantium.controls"))
        bar.addWidget("org.adamantium.controls");
    bar.addWidget("org.kde.plasma.digitalclock");
    for (const clock of bar.widgets("org.kde.plasma.digitalclock")) {
        clock.currentConfigGroup = ["Appearance"];
        clock.writeConfig("showDate", !compact);
        clock.writeConfig("dateFormat", "custom");
        clock.writeConfig("customDateFormat", "ddd d MMM");
        clock.writeConfig("dateDisplayFormat", 1);
        clock.writeConfig("autoFontAndSize", false);
        clock.writeConfig("fontSize", 10);
    }

    const dock = new Panel;
    dock.location = "bottom";
    dock.alignment = "center";
    dock.lengthMode = "fit";
    dock.floating = true;
    dock.opacity = "translucent";
    dock.height = 2 * Math.round(Math.min(4.2 * gridUnit, Math.max(44, geometry.height / 15)) / 2);
    dock.addWidget("org.kde.plasma.pager");
    dock.addWidget("org.kde.plasma.icontasks");
    const apps = [files, "org.adamantium.search", "org.kde.konsole", "freebsd-vmcenter",
                  "org.kde.plasma-systemmonitor", "org.kde.discover", "systemsettings"];
    for (const widget of dock.widgets("org.kde.plasma.icontasks")) {
        widget.currentConfigGroup = ["General"];
        const launchers = apps.filter(name => !compact ||
            (name !== "org.kde.plasma-systemmonitor" && name !== "org.kde.discover"));
        widget.writeConfig("launchers", launchers.map(name =>
            "applications:" + name + ".desktop").join(","));
    }
    if (!compact && knownWidgetTypes.includes("org.kde.plasma.folder")) {
        dock.addWidget("org.kde.plasma.marginsseparator");
        const trash = dock.addWidget("org.kde.plasma.folder");
        if (trash) {
            // Open the Trash in the dock and keep KDE's file actions.
            trash.currentConfigGroup = ["General"];
            trash.writeConfig("url", "trash:/");
            trash.writeConfig("useCustomIcon", true);
            trash.writeConfig("icon", "user-trash");
            trash.writeConfig("previews", false);
        }
    }
})();
