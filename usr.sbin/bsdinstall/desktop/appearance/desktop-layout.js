// SPDX-License-Identifier: BSD-2-Clause
// Plasma uses this layout on a new desktop or an explicit layout reset.
for (const desktop of desktopsForActivity(currentActivity()))
    desktop.wallpaperPlugin = "org.kde.image";

(function () {
    if (panels().length)
        return;
    const dock = new Panel;
    dock.location = "bottom";
    const geometry = screenGeometry(dock.screen);
    const compact = geometry.width < 1120 || geometry.height < 760;
    dock.alignment = "center";
    dock.lengthMode = "fit";
    dock.floating = true;
    dock.opacity = "translucent";
    dock.height = 2 * Math.round(Math.min(3.3 * gridUnit, Math.max(44, geometry.height / 16)) / 2);

    dock.addWidget("org.kde.plasma.kickoff");
    dock.addWidget("org.kde.plasma.pager");
    dock.addWidget("org.kde.plasma.icontasks");
    dock.addWidget("org.kde.plasma.marginsseparator");
    if (knownWidgetTypes.includes("org.freebsd.vmbhyve"))
        dock.addWidget("org.freebsd.vmbhyve");
    // Preserve the input method panel for the same locales as Plasma's template.
    if ("as bn bo brx doi gu hi ja kn kok ko ks lep mai ml mni mr ne or pa sa sat sd si ta te th ur vi zh_CN zh_TW".split(" ").includes(languageId))
        dock.addWidget("org.kde.plasma.kimpanel");
    dock.addWidget("org.kde.plasma.systemtray");
    dock.addWidget("org.kde.plasma.digitalclock");

    const files = applicationExists("dolphin") ? "org.kde.dolphin" : "org.kde.krusader";
    const apps = [files, "org.kde.konsole", "freebsd-vmcenter",
                  "org.kde.plasma-systemmonitor", "org.kde.discover", "systemsettings"];
    for (const widget of dock.widgets("org.kde.plasma.icontasks")) {
        widget.currentConfigGroup = ["General"];
        const launchers = apps.filter(name => !compact ||
            (name !== "org.kde.plasma-systemmonitor" && name !== "org.kde.discover"));
        widget.writeConfig("launchers", launchers.map(name =>
            "applications:" + name + ".desktop").join(","));
    }
    for (const widget of dock.widgets("org.kde.plasma.kickoff")) {
        widget.currentConfigGroup = ["General"];
        widget.writeConfig("icon", "adamantium");
        widget.writeConfig("favorites", [files + ".desktop", "org.kde.konsole.desktop",
            "freebsd-vmcenter.desktop", "systemsettings.desktop", "org.kde.plasma-systemmonitor.desktop",
            "org.kde.discover.desktop", "freebsd-adamantium.desktop", "freebsd-updates.desktop"].join(","));
    }
    for (const clock of dock.widgets("org.kde.plasma.digitalclock")) {
        clock.currentConfigGroup = ["Appearance"];
        clock.writeConfig("showDate", true);
        clock.writeConfig("dateFormat", "custom");
        clock.writeConfig("customDateFormat", "ddd d MMM");
    }
})();
