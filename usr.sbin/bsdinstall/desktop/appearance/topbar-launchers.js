// SPDX-License-Identifier: BSD-2-Clause
function moveLaunchersToTopBar() {
    const quickPlugin = "org.adamantium.quicklaunch";
    const folderPlugin = "org.kde.plasma.folder";
    const dockPlugin = "org.kde.plasma.icontasks";
    const trayPlugin = "org.kde.plasma.systemtray";
    const separatorPlugin = "org.kde.plasma.marginsseparator";

    const availableWidgetTypes = knownWidgetTypes.map(String);
    if (!availableWidgetTypes.includes(quickPlugin))
        return;
    const canTrash = availableWidgetTypes.includes(folderPlugin);

    const openPanels = panels();
    if (!openPanels || openPanels.length === 0)
        return;

    const trayPanels = openPanels.filter(panel => panel.widgets(trayPlugin).length > 0);
    const topCandidates = trayPanels.filter(panel => panel.widgets(dockPlugin).length === 0);
    let top = topCandidates.find(panel => panel.screen === 0) || topCandidates[0]
        || trayPanels.find(panel => panel.screen === 0) || trayPanels[0] || null;
    if (!top || top.widgets(dockPlugin).length > 0)
        return;

    const removeTopVm = () => {
        for (const widget of top.widgets("org.freebsd.vmbhyve"))
            widget.remove();
    };
    // Existing accounts already ran the launcher migration; only drop the
    // relocated VM widget so their top-bar and dock customizations survive.
    if (typeof adamantiumTopbarMigrationOnly !== "undefined" &&
        adamantiumTopbarMigrationOnly) {
        removeTopVm();
        return;
    }

    const docks = openPanels.filter(panel => panel !== top && panel.widgets(dockPlugin).length > 0);

    // Top-bar shortcuts are independent of the user's task manager pins.
    const tray = top.widgets(trayPlugin)[0];
    const insertion = tray && Number.isInteger(tray.index) ? Math.max(0, tray.index) : -1;
    if (top.widgets(quickPlugin).length === 0) {
        const added = top.addWidget(quickPlugin);
        if (!added)
            throw new Error("Could not add Quick Launch");
        if (insertion >= 0)
            added.index = insertion;
    }

    if (!canTrash) {
        removeTopVm();
        return;
    }

    const isTrash = widget => {
        widget.currentConfigGroup = ["General"];
        return widget.readConfig("url", "") === "trash:/";
    };
    const configureTrash = widget => {
        widget.currentConfigGroup = ["General"];
        widget.writeConfig("url", "trash:/");
        widget.writeConfig("useCustomIcon", true);
        widget.writeConfig("icon", "user-trash");
        widget.writeConfig("previews", false);
    };

    const dockTrash = [];
    for (const dock of docks) {
        for (const widget of dock.widgets("org.kde.plasma.trash"))
            dockTrash.push({ panel: dock, widget: widget });
        for (const widget of dock.widgets(folderPlugin)) {
            if (isTrash(widget))
                dockTrash.push({ panel: dock, widget: widget });
        }
    }

    if (!top.widgets(folderPlugin).some(widget => isTrash(widget))) {
        const added = top.addWidget(folderPlugin);
        if (!added)
            throw new Error("Could not add Trash");
        configureTrash(added);
        const currentTray = top.widgets(trayPlugin)[0];
        let trashIndex = currentTray && Number.isInteger(currentTray.index)
            ? Math.max(0, currentTray.index)
            : -1;
        const quick = top.widgets(quickPlugin)[0];
        if (quick && Number.isInteger(quick.index) && quick.index < trashIndex)
            trashIndex = quick.index + 1;
        if (trashIndex >= 0)
            added.index = trashIndex;
    }

    for (const item of dockTrash) {
        let separator = null;
        if (Number.isInteger(item.widget.index)) {
            separator = item.panel.widgets(separatorPlugin)
                .find(widget => widget.index === item.widget.index - 1) || null;
        }
        item.widget.remove();
        if (separator)
            separator.remove();
    }
    removeTopVm();
}

moveLaunchersToTopBar();
