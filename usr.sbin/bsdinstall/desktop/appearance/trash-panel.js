// SPDX-License-Identifier: BSD-2-Clause
// Keep existing docks and replace the Trash widget in place.
(function () {
    const folder = "org.kde.plasma.folder";
    if (!knownWidgetTypes.includes(folder))
        return;

    for (const panel of panels()) {
        if (panel.location !== "bottom" || !panel.widgets("org.kde.plasma.icontasks").length)
            continue;

        for (const previous of panel.widgets("org.kde.plasma.trash")) {
            const index = previous.index;
            const trash = panel.addWidget(folder);
            if (!trash)
                continue;
            trash.currentConfigGroup = ["General"];
            trash.writeConfig("url", "trash:/");
            trash.writeConfig("useCustomIcon", true);
            trash.writeConfig("icon", "user-trash");
            trash.writeConfig("previews", false);
            trash.index = index;
            previous.remove();
        }
    }
})();
