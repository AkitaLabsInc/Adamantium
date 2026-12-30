// SPDX-License-Identifier: BSD-2-Clause
// Query only. Never recreate panels or change the user's screen assignments.
(function () {
    if (screenCount !== 1)
        return;
    const active = desktopsForActivity(currentActivity());
    if (active.length !== 1 || active[0].screen !== 0)
        return;
    const saved = panels();
    if (saved.length !== 2 || !saved.every(panel => panel.screen === -1))
        return;
    const top = saved.find(panel => panel.location === "top");
    const dock = saved.find(panel => panel.location === "bottom");
    if (top && dock && top.widgets("org.adamantium.controls").length &&
        top.widgets("org.kde.plasma.systemtray").length &&
        dock.widgets("org.kde.plasma.icontasks").length)
        print("unassigned " + top.id + " " + dock.id);
})();
