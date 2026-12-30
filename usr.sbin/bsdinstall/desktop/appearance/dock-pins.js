// SPDX-License-Identifier: BSD-2-Clause
// Plasma runs this update once per account. Match only previous defaults.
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
    const browser = app("org.kde.falkon");
    const monitor = app("org.kde.plasma-systemmonitor");
    const settings = app("freebsd-host-settings");
    let index = 1;
    if (pins[index] === browser)
        index++;
    if (pins[index] !== app("org.kde.konsole") || pins[index + 1] !== app("freebsd-vmcenter"))
        return;
    index += 2;
    if (pins[index] === monitor)
        index++;
    if (pins[index] === settings)
        index++;
    if (pins.slice(index).join(",") !== tail.join(","))
        return;

    // If a previous update already ran, the user may have unpinned Falkon.
    const updates = new ConfigFile("plasmashellrc", "Updates");
    const performed = String(updates.readEntry("performed", ""));
    const prior = performed.includes("/adamantium-dock-pins.js") ||
        performed.includes("/adamantium-dock-pins-v2.js");
    const next = [pins[0]];
    if (pins.includes(browser) || (!prior && applicationExists("falkon")))
        next.push(browser);
    next.push(app("org.kde.konsole"), app("freebsd-vmcenter"), ...tail);
    if (next.join(",") !== pins.join(","))
        widget.writeConfig("launchers", next);
})();
