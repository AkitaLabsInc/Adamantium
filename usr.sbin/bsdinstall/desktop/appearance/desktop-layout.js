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
    const browser = applicationExists("falkon");
    const monitor = applicationExists("plasma-systemmonitor");
    bar.addWidget("org.kde.plasma.kickoff");
    for (const widget of bar.widgets("org.kde.plasma.kickoff")) {
        widget.currentConfigGroup = ["General"];
        widget.writeConfig("icon", "adamantium");
        widget.writeConfig("menuLabel", "");
        // Kickoff's Session preset keeps the Power menu beside the session actions.
        widget.writeConfig("primaryActions", 1);
        widget.writeConfig("systemFavorites", "lock-screen,logout,save-session,switch-user");
        widget.writeConfig("systemApplications", "freebsd-host-settings.desktop,systemsettings.desktop," +
            "org.kde.kinfocenter.desktop,freebsd-updates.desktop");
        const favorites = [files + ".desktop"];
        if (browser)
            favorites.push("org.kde.falkon.desktop");
        favorites.push("freebsd-host-settings.desktop", "systemsettings.desktop",
            "org.kde.konsole.desktop", "freebsd-vmcenter.desktop");
        if (monitor)
            favorites.push("org.kde.plasma-systemmonitor.desktop");
        favorites.push("org.kde.discover.desktop", "freebsd-updates.desktop");
        widget.writeConfig("favorites", favorites.join(","));
    }
    if (!compact && knownWidgetTypes.includes("org.adamantium.workspace"))
        bar.addWidget("org.adamantium.workspace");
    if (!compact && knownWidgetTypes.includes("org.kde.plasma.appmenu"))
        bar.addWidget("org.kde.plasma.appmenu");
    bar.addWidget("org.kde.plasma.panelspacer");
    if (knownWidgetTypes.includes("org.freebsd.vmbhyve"))
        bar.addWidget("org.freebsd.vmbhyve");
    if (knownWidgetTypes.includes("org.adamantium.quicklaunch"))
        bar.addWidget("org.adamantium.quicklaunch");
    if (knownWidgetTypes.includes("org.kde.plasma.folder")) {
        const trash = bar.addWidget("org.kde.plasma.folder");
        if (trash) {
            trash.currentConfigGroup = ["General"];
            trash.writeConfig("url", "trash:/");
            trash.writeConfig("useCustomIcon", true);
            trash.writeConfig("icon", "user-trash");
            trash.writeConfig("previews", false);
        }
    }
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
    const apps = [files];
    if (browser)
        apps.push("org.kde.falkon");
    apps.push("org.kde.konsole", "freebsd-vmcenter");
    if (monitor)
        apps.push("org.kde.plasma-systemmonitor");
    apps.push("freebsd-host-settings");
    if (!compact)
        apps.push("org.kde.discover");
    for (const widget of dock.widgets("org.kde.plasma.icontasks")) {
        widget.currentConfigGroup = ["General"];
        // SortManual lets Plasma persist drag-and-drop changes to the pin order.
        widget.writeConfig("sortingStrategy", 1);
        widget.writeConfig("launchers", apps.map(name => "applications:" + name + ".desktop"));
    }
})();
