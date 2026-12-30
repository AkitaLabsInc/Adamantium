// SPDX-License-Identifier: BSD-2-Clause
// Plasma runs this update once per account. Match only the two previous defaults.
(function () {
    const task = "org.kde.plasma.icontasks";
    const saved = panels();
    const docks = saved.filter(panel => panel.location === "bottom" && panel.widgets(task).length);
    if (docks.length !== 1 || docks[0].widgets(task).length !== 1 ||
        !docks[0].widgets("org.kde.plasma.pager").length ||
        !saved.some(panel => panel.location === "top" && panel.widgets("org.adamantium.controls").length))
        return;

    const widget = docks[0].widgets(task)[0];
    widget.currentConfigGroup = ["General"];
    const pins = String(widget.readConfig("launchers", "")).split(",");
    const app = name => "applications:" + name + ".desktop";
    if (pins[0] !== app("org.kde.dolphin") && pins[0] !== app("org.kde.krusader"))
        return;
    const screen = screenGeometry(docks[0].screen);
    const tail = screen.width >= 1120 && screen.height >= 760 ? [app("org.kde.discover")] : [];
    const tools = [app("org.kde.konsole"), app("freebsd-vmcenter")];
    const browser = app("org.kde.falkon");
    const monitor = app("org.kde.plasma-systemmonitor");
    const previous = [pins[0], browser, ...tools, monitor, ...tail];
    const original = [pins[0], ...tools, ...tail];
    const current = pins.join(",");
    if (current !== previous.join(",") && current !== original.join(","))
        return;

    // If the previous update already ran, the user may have unpinned
    // both new apps. Do not undo that choice.
    if (current === original.join(",")) {
        const updates = new ConfigFile("plasmashellrc", "Updates");
        if (String(updates.readEntry("performed", "")).includes("/adamantium-dock-pins.js"))
            return;
    }
    const next = [pins[0]];
    if (pins.includes(browser) || applicationExists("falkon"))
        next.push(browser);
    next.push(...tools);
    if (pins.includes(monitor) || applicationExists("plasma-systemmonitor"))
        next.push(monitor);
    next.push(app("freebsd-host-settings"), ...tail);
    widget.writeConfig("launchers", next);
})();
