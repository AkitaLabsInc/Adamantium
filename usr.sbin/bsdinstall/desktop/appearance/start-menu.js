// SPDX-License-Identifier: BSD-2-Clause
// Add Start defaults without moving launchers or rewriting per-activity favorites.
(function () {
    const unset = "__adamantium_unset__";
    for (const panel of panels()) {
        for (const launcher of panel.widgets("org.kde.plasma.kickoff")) {
            launcher.currentConfigGroup = ["General"];
            if (launcher.readConfig("icon", "") !== "adamantium")
                continue;

            if (launcher.readConfig("menuLabel", unset) === unset)
                launcher.writeConfig("menuLabel", "Start");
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
