// SPDX-License-Identifier: BSD-2-Clause
// Retire the original top-bar label without changing custom icons or labels.
(function () {
    const unset = "__adamantium_unset__";
    for (const panel of panels()) {
        if (panel.location !== "top")
            continue;
        for (const launcher of panel.widgets("org.kde.plasma.kickoff")) {
            launcher.currentConfigGroup = ["General"];
            if (launcher.readConfig("icon", "") !== "adamantium")
                continue;

            const label = launcher.readConfig("menuLabel", unset);
            if (label === unset || label === "Start")
                launcher.writeConfig("menuLabel", "");
            if (launcher.readConfig("primaryActions", unset) === unset &&
                launcher.readConfig("systemFavorites", unset) === unset) {
                launcher.writeConfig("primaryActions", 1);
                launcher.writeConfig("systemFavorites", "lock-screen,logout,save-session,switch-user");
            }
            if (launcher.readConfig("systemApplications", unset) === unset)
                launcher.writeConfig("systemApplications", "freebsd-host-settings.desktop,systemsettings.desktop," +
                    "org.kde.kinfocenter.desktop,freebsd-updates.desktop");
        }
    }
})();
