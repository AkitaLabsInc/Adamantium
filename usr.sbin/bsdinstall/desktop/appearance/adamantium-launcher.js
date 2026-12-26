// SPDX-License-Identifier: BSD-2-Clause
// Plasma records each update per account. Respect custom launcher icons.
for (const panel of panels()) {
    for (const launcher of panel.widgets("org.kde.plasma.kickoff")) {
        launcher.currentConfigGroup = ["General"];
        const icon = launcher.readConfig("icon", "");
        if (!icon || icon === "start-here-kde" || icon === "start-here-kde-symbolic")
            launcher.writeConfig("icon", "adamantium");
    }
}
