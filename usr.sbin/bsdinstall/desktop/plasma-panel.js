// SPDX-License-Identifier: BSD-2-Clause
// Plasma runs shell-package update scripts once for each desktop user.
(function () {
    const plugin = "org.freebsd.vmbhyve";
    if (!knownWidgetTypes.includes(plugin))
        return;

    const available = panels();
    if (available.concat(desktops()).some(containment => containment.widgets(plugin).length > 0))
        return;

    // Use the panel containing the system tray, preferring the primary
    // display. Desktops with a custom panel-free layout keep that layout.
    const candidates = available.filter(panel => panel.widgets("org.kde.plasma.systemtray").length > 0);
    const panel = candidates.find(candidate => candidate.screen === 0) || candidates[0];
    if (!panel)
        return;

    const tray = panel.widgets("org.kde.plasma.systemtray")[0];
    const widget = panel.addWidget(plugin);
    if (widget)
        widget.index = tray.index;
})();
