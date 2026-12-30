// SPDX-License-Identifier: BSD-2-Clause
// Plasma runs this update once per account. Match only the old default dock.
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
    const old = [pins[0], app("org.kde.konsole"), app("freebsd-vmcenter")];
    const screen = screenGeometry(docks[0].screen);
    if (screen.width >= 1120 && screen.height >= 760)
        old.push(app("org.kde.discover"));
    if (pins.join(",") !== old.join(","))
        return;

    if (applicationExists("plasma-systemmonitor"))
        pins.splice(3, 0, app("org.kde.plasma-systemmonitor"));
    if (applicationExists("falkon"))
        pins.splice(1, 0, app("org.kde.falkon"));
    if (pins.length !== old.length)
        widget.writeConfig("launchers", pins);
})();
