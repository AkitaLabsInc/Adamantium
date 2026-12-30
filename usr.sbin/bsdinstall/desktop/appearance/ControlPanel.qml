// SPDX-License-Identifier: BSD-2-Clause
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as QQC
import org.kde.kirigami as Kirigami
import org.kde.notificationmanager as Notifications
import org.kde.plasma.private.kicker as Kicker
import org.kde.plasma.workspace.dbus as DBus

Item {
    id: panel
    signal dismiss()
    readonly property int unit: Kirigami.Units.gridUnit
    readonly property color ink: Kirigami.Theme.textColor
    readonly property bool dark: ink.hslLightness > 0.5
    readonly property real available: Math.max(260, Screen.desktopAvailableHeight - 160)
    Layout.minimumWidth: Math.min(Math.max(370, 21 * unit), Screen.desktopAvailableWidth - 50)
    Layout.maximumWidth: Layout.minimumWidth
    Layout.minimumHeight: Math.min(available, page.implicitHeight + 18)
    Layout.maximumHeight: Layout.minimumHeight

    // No shell or user-supplied commands. KDE launches the corresponding desktop entry.
    Kicker.SimpleFavoritesModel { id: appearance; favorites: ["org.adamantium.appearance.desktop"] }
    Kicker.SimpleFavoritesModel { id: workstation; favorites: ["freebsd-host-settings.desktop"] }
    Kicker.SimpleFavoritesModel { id: settings; favorites: ["systemsettings.desktop"] }
    Kicker.SimpleFavoritesModel { id: network; favorites: ["org.adamantium.network.desktop"] }
    Kicker.SimpleFavoritesModel { id: displays; favorites: ["kcm_kscreen.desktop"] }
    Kicker.SimpleFavoritesModel { id: shortcuts; favorites: ["kcm_keys.desktop"] }
    Kicker.SimpleFavoritesModel { id: capture; favorites: ["org.kde.spectacle.desktop"] }
    function launch(app) {
        if (app.count > 0) {
            panel.dismiss()
            app.trigger(0, "", null)
        }
    }
    Notifications.Settings { id: notifications; live: true }
    readonly property var popupPositions: [
        Notifications.Settings.CloseToWidget,
        Notifications.Settings.TopLeft,
        Notifications.Settings.TopCenter,
        Notifications.Settings.TopRight,
        Notifications.Settings.BottomLeft,
        Notifications.Settings.BottomCenter,
        Notifications.Settings.BottomRight
    ]
    function popupPositionLabels() {
        return [
            i18n("Near notification icon"),
            i18n("Top left"),
            i18n("Top center"),
            i18n("Top right"),
            i18n("Bottom left"),
            i18n("Bottom center"),
            i18n("Bottom right")
        ]
    }
    function popupPositionIndex(position) {
        var index = popupPositions.indexOf(position)
        return index < 0 ? 0 : index
    }
    readonly property string popupPositionText: popupPositionLabels()[popupPositionIndex(notifications.popupPosition)]
    Timer {
        id: timeoutSave
        interval: 200
        onTriggered: notifications.save()
    }
    // Plasma can hide the popup window while keeping this item visible.
    property bool popupOpen: visible
    property double now: Date.now()
    readonly property bool focused: notifications.notificationsInhibitedUntil > now
    readonly property bool appFocus: notifications.notificationsInhibitedByApplication
    readonly property bool workspaceFocus: appFocus && notifications.notificationInhibitionReasons.indexOf("Quiet workspace notifications") >= 0
    Timer {
        running: panel.popupOpen && panel.focused
        interval: 1000
        repeat: true
        onTriggered: panel.now = Date.now()
    }
    onPopupOpenChanged: {
        now = Date.now()
        if (!popupOpen)
            pages.currentIndex = 0
    }
    Keys.onEscapePressed: {
        if (pages.currentIndex)
            pages.currentIndex = 0
        else
            panel.dismiss()
    }
    component RoundButton: QQC.AbstractButton {
        id: small
        required property string glyph
        implicitWidth: 34
        implicitHeight: 34
        hoverEnabled: true
        opacity: enabled ? 1 : 0.45
        Accessible.name: text
        QQC.ToolTip.text: text
        QQC.ToolTip.visible: hovered
        QQC.ToolTip.delay: Kirigami.Units.toolTipDelay
        background: Rectangle {
            radius: height / 2
            color: Qt.alpha(panel.ink, small.down ? 0.25 : small.hovered ? 0.15 : 0.075)
            border.color: small.visualFocus ? Kirigami.Theme.focusColor : "transparent"
        }
        Kirigami.Icon {
            anchors.centerIn: parent
            width: 18
            height: 18
            // The matching icon theme supplies the ink for light and dark sessions.
            isMask: false
            source: small.glyph
        }
    }
    component Tile: QQC.AbstractButton {
        id: tile
        required property color tint
        required property string glyph
        required property string caption
        Layout.fillWidth: true
        Layout.preferredWidth: 1
        Layout.preferredHeight: Math.max(72, details.implicitHeight + 28)
        hoverEnabled: true
        opacity: enabled ? 1 : 0.45
        Accessible.name: text + ", " + caption
        background: Rectangle {
            radius: 16
            color: tile.checked ? Qt.alpha(tile.tint, 0.21)
                : Qt.alpha(panel.ink, tile.down ? 0.18 : tile.hovered ? 0.115 : 0.063)
            border.color: tile.visualFocus ? Kirigami.Theme.focusColor : tile.checked ? tile.tint : Qt.alpha(panel.ink, 0.055)
            Behavior on color { ColorAnimation { duration: Kirigami.Units.shortDuration } }
        }
        RowLayout {
            anchors { left: parent.left; right: parent.right; margins: 12; verticalCenter: parent.verticalCenter }
            spacing: 10
            Rectangle {
                implicitWidth: 36
                implicitHeight: 36
                radius: 18
                color: tile.checked ? tile.tint : Qt.alpha(tile.tint, 0.16)
                Kirigami.Icon {
                    anchors.centerIn: parent
                    width: 20
                    height: width
                    source: Qt.resolvedUrl(tile.glyph + ".svg")
                    isMask: true
                    color: tile.checked ? Kirigami.Theme.backgroundColor : tile.tint
                }
            }
            ColumnLayout {
                id: details
                Layout.fillWidth: true
                spacing: 3
                QQC.Label {
                    text: tile.text
                    font.weight: Font.DemiBold
                    Layout.fillWidth: true
                    elide: Text.ElideRight
                }
                QQC.Label {
                    text: tile.caption
                    font: Kirigami.Theme.smallFont
                    opacity: 0.76
                    Layout.fillWidth: true
                    elide: Text.ElideRight
                }
            }
        }
    }
    component Option: Rectangle {
        id: option
        required property string title
        required property string caption
        property bool value
        signal switched(bool enabled)
        Layout.fillWidth: true
        implicitHeight: optionBody.implicitHeight + 22
        radius: 14
        color: Qt.alpha(panel.ink, 0.06)
        border.color: Qt.alpha(panel.ink, 0.05)
        RowLayout {
            id: optionBody
            anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 12 }
            spacing: 10
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                QQC.Label {
                    text: option.title
                    font.weight: Font.DemiBold
                    Layout.fillWidth: true
                    elide: Text.ElideRight
                }
                QQC.Label {
                    text: option.caption
                    font: Kirigami.Theme.smallFont
                    opacity: 0.72
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                }
            }
            QQC.Switch {
                checked: option.value
                Accessible.name: option.title
                onClicked: option.switched(checked)
            }
        }
    }
    QQC.ScrollView {
        anchors { fill: parent; margins: 9 }
        clip: true
        contentWidth: availableWidth
        QQC.ScrollBar.horizontal.policy: QQC.ScrollBar.AlwaysOff
        ColumnLayout {
            id: page
            width: parent.width
            spacing: 14
            RowLayout {
                spacing: 7
                RoundButton {
                    visible: pages.currentIndex > 0
                    text: i18n("Back")
                    glyph: "go-previous"
                    onClicked: pages.currentIndex = 0
                }
                QQC.Label {
                    Layout.fillWidth: true
                    Layout.leftMargin: 5
                    font.pixelSize: Math.round(1.07 * panel.unit)
                    font.weight: Font.DemiBold
                    text: pages.currentIndex === 1 ? i18n("Default shortcuts")
                        : pages.currentIndex === 2 ? i18n("Notifications")
                        : i18n("Control Center")
                    elide: Text.ElideRight
                }
                RoundButton {
                    visible: pages.currentIndex === 0
                    text: i18n("Appearance")
                    glyph: "adamantium-appearance"
                    enabled: appearance.count > 0
                    onClicked: panel.launch(appearance)
                }
                RoundButton {
                    visible: pages.currentIndex === 0
                    text: i18n("Workstation Settings")
                    glyph: "adamantium"
                    enabled: workstation.count > 0
                    onClicked: panel.launch(workstation)
                }
                RoundButton {
                    text: i18n("System Settings")
                    glyph: "adamantium-system-controls"
                    enabled: settings.count > 0
                    onClicked: panel.launch(settings)
                }
                RoundButton {
                    text: i18n("Lock screen")
                    glyph: "adamantium-lock"
                    onClicked: {
                        panel.dismiss()
                        DBus.SessionBus.asyncCall({
                            service: "org.freedesktop.ScreenSaver", path: "/ScreenSaver",
                            iface: "org.freedesktop.ScreenSaver", member: "Lock"
                        })
                    }
                }
            }
            StackLayout {
                id: pages
                onCurrentIndexChanged: if (panel.popupOpen) appear.restart()
                NumberAnimation {
                    id: appear
                    target: pages
                    property: "opacity"
                    from: 0.4
                    to: 1
                    duration: Kirigami.Units.shortDuration
                }
                Layout.fillWidth: true
                Layout.preferredHeight: {
                    var current = itemAt(currentIndex)
                    return current ? current.implicitHeight : 0
                }
                ColumnLayout {
                    spacing: 10
                    GridLayout {
                        Layout.fillWidth: true
                        columns: 2
                        rowSpacing: 10
                        columnSpacing: 10
                        Tile {
                            text: i18n("Focus")
                            glyph: "focus"
                            tint: panel.dark ? "#c0a4ff" : "#6331a3"
                            checked: panel.focused || panel.appFocus
                            caption: panel.focused ? i18n("Until %1", Qt.formatTime(notifications.notificationsInhibitedUntil, "hh:mm"))
                                   : panel.workspaceFocus ? i18n("Workspace settings")
                                   : panel.appFocus ? i18n("Held by an app") : i18n("Quiet for 1 hr")
                            onClicked: {
                                panel.now = Date.now()
                                // App holds are separate from the user's one-hour timer.
                                if (!panel.focused && panel.appFocus) {
                                    if (panel.workspaceFocus) {
                                        DBus.SessionBus.asyncCall({
                                            service: "org.vm_bhyve.Plasma", path: "/org/vm_bhyve/Plasma",
                                            iface: "org.vm_bhyve.Plasma", member: "Activate",
                                            signature: "(ss)", arguments: ["show", "profiles"]
                                        }, reply => { if (reply.value) panel.dismiss(); else pages.currentIndex = 2 },
                                           () => { pages.currentIndex = 2 })
                                    } else {
                                        pages.currentIndex = 2
                                    }
                                    return
                                }
                                if (panel.focused)
                                    notifications.notificationsInhibitedUntil = undefined
                                else
                                    notifications.notificationsInhibitedUntil = new Date(panel.now + 3600000)
                                notifications.save()
                            }
                        }
                        Tile {
                            text: i18n("Screenshot")
                            glyph: "capture"
                            tint: panel.dark ? "#ffae79" : "#9a390c"
                            caption: i18n("Capture screen")
                            enabled: capture.count > 0
                            onClicked: panel.launch(capture)
                        }
                        Tile {
                            text: i18n("Network")
                            glyph: "wifi"
                            tint: panel.dark ? "#78c8ff" : "#075884"
                            caption: i18n("Wi-Fi, Bluetooth")
                            enabled: network.count > 0
                            onClicked: panel.launch(network)
                        }
                        Tile {
                            text: i18n("Displays")
                            glyph: "display"
                            tint: panel.dark ? "#5cdebd" : "#046350"
                            caption: i18n("Scale and layout")
                            enabled: displays.count > 0
                            onClicked: panel.launch(displays)
                        }
                        Tile {
                            Layout.columnSpan: 2
                            text: i18n("Notifications")
                            glyph: "notifications"
                            tint: panel.dark ? "#ffcf70" : "#805000"
                            caption: i18n("%1 · %2 s", panel.popupPositionText, Math.round(notifications.popupTimeout / 1000))
                            onClicked: pages.currentIndex = 2
                        }
                    }
                    // Machines without a supported backlight keep the display settings tile.
                    Loader {
                        source: "Brightness.qml"
                        Layout.fillWidth: true
                        visible: status === Loader.Ready && implicitHeight > 0
                    }
                    Loader {
                        source: "Sound.qml"
                        Layout.fillWidth: true
                        visible: status === Loader.Ready
                    }
                    QQC.AbstractButton {
                        id: more
                        Layout.fillWidth: true
                        implicitHeight: 39
                        hoverEnabled: true
                        text: i18n("Keyboard shortcuts")
                        background: Rectangle {
                            radius: 12
                            color: Qt.alpha(panel.ink, more.hovered || more.visualFocus ? 0.14 : 0.04)
                        }
                        RowLayout {
                            anchors { fill: parent; leftMargin: 14; rightMargin: 14 }
                            spacing: 9
                            Kirigami.Icon { source: "input-keyboard"; implicitWidth: 19; implicitHeight: 19 }
                            QQC.Label { text: more.text; Layout.fillWidth: true }
                            Kirigami.Icon { source: "go-next"; implicitWidth: 16; implicitHeight: 16 }
                        }
                        onClicked: pages.currentIndex = 1
                    }
                }
                ColumnLayout {
                    id: help
                    spacing: 5

                    Repeater {
                        model: [
                            [i18n("Search"), "Meta", "Space"],
                            [i18n("Switch windows"), "Alt", "Tab"],
                            [i18n("Overview"), "Meta", "W"],
                            [i18n("Snap a window"), "Meta", "← ↑ ↓ →"],
                            [i18n("Edit tiles"), "Meta", "T"],
                            [i18n("Clipboard"), "Meta", "V"],
                            [i18n("Peek at desktop"), "Meta", "D"],
                            [i18n("Lock screen"), "Meta", "L"]
                        ]
                        RowLayout {
                            required property var modelData
                            id: row
                            Layout.leftMargin: 6
                            Layout.rightMargin: 6
                            QQC.Label { text: row.modelData[0]; Layout.fillWidth: true; elide: Text.ElideRight }
                            Repeater {
                                model: row.modelData.slice(1)
                                Rectangle {
                                    required property string modelData
                                    radius: 7
                                    implicitHeight: 28
                                    implicitWidth: Math.max(32, key.implicitWidth + 18)
                                    color: Qt.alpha(panel.ink, 0.08)
                                    border.color: Qt.alpha(panel.ink, 0.12)
                                    QQC.Label { id: key; anchors.centerIn: parent; text: parent.modelData; font.weight: Font.DemiBold }
                                }
                            }
                        }
                    }
                    QQC.Label {
                        text: i18n("Meta is the Windows or Command key.")
                        font: Kirigami.Theme.smallFont
                        Layout.topMargin: 9
                        Layout.alignment: Qt.AlignHCenter
                        opacity: 0.76
                    }
                    QQC.Button {
                        Layout.alignment: Qt.AlignHCenter
                        Layout.topMargin: 7
                        icon.name: "input-keyboard"
                        text: i18n("Customize Shortcuts…")
                        enabled: shortcuts.count > 0
                        onClicked: panel.launch(shortcuts)
                    }
                }
                ColumnLayout {
                    id: notificationSettings
                    spacing: 10
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: placement.implicitHeight + 24
                        radius: 14
                        color: Qt.alpha(panel.ink, 0.06)
                        border.color: Qt.alpha(panel.ink, 0.05)
                        ColumnLayout {
                            id: placement
                            anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 12 }
                            spacing: 5
                            QQC.Label {
                                text: i18n("Popup position")
                                font.weight: Font.DemiBold
                            }
                            QQC.ComboBox {
                                id: position
                                Layout.fillWidth: true
                                model: panel.popupPositionLabels()
                                currentIndex: panel.popupPositionIndex(notifications.popupPosition)
                                Accessible.name: i18n("Popup position")
                                onActivated: index => {
                                    notifications.popupPosition = panel.popupPositions[index]
                                    notifications.save()
                                }
                            }
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: duration.implicitHeight + 24
                        radius: 14
                        color: Qt.alpha(panel.ink, 0.06)
                        border.color: Qt.alpha(panel.ink, 0.05)
                        ColumnLayout {
                            id: duration
                            anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 12 }
                            spacing: 3
                            RowLayout {
                                QQC.Label {
                                    text: i18n("Banner duration")
                                    font.weight: Font.DemiBold
                                    Layout.fillWidth: true
                                }
                                QQC.Label {
                                    text: i18n("%1 s", Math.round(notifications.popupTimeout / 1000))
                                    opacity: 0.8
                                }
                            }
                            QQC.Slider {
                                id: timeout
                                Layout.fillWidth: true
                                from: 2
                                to: 30
                                stepSize: 1
                                snapMode: QQC.Slider.SnapAlways
                                value: Math.max(2, Math.min(30, Math.round(notifications.popupTimeout / 1000)))
                                Accessible.name: i18n("Banner duration")
                                onValueChanged: {
                                    const milliseconds = Math.round(value) * 1000
                                    if (milliseconds === notifications.popupTimeout)
                                        return
                                    notifications.popupTimeout = milliseconds
                                    timeoutSave.restart()
                                }
                                onPressedChanged: if (!pressed && timeoutSave.running) {
                                    timeoutSave.stop()
                                    notifications.save()
                                }
                            }
                            QQC.Label {
                                text: i18n("How long alerts stay on screen unless dismissed.")
                                font: Kirigami.Theme.smallFont
                                opacity: 0.72
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                            }
                        }
                    }
                    QQC.Label {
                        text: i18n("Alerts")
                        font.weight: Font.DemiBold
                        Layout.leftMargin: 4
                        Layout.topMargin: 2
                    }
                    Option {
                        title: i18n("Low-priority popups")
                        caption: i18n("Show banners for chat and background notifications")
                        value: notifications.lowPriorityPopups
                        onSwitched: enabled => {
                            notifications.lowPriorityPopups = enabled
                            notifications.save()
                        }
                    }
                    Option {
                        title: i18n("Low-priority history")
                        caption: i18n("Keep low-priority notifications in the list")
                        value: notifications.lowPriorityHistory
                        onSwitched: enabled => {
                            notifications.lowPriorityHistory = enabled
                            notifications.save()
                        }
                    }
                    Option {
                        title: i18n("Banner timer")
                        caption: i18n("Show when a banner is about to disappear")
                        value: notifications.showPopupTimeout
                        onSwitched: enabled => {
                            notifications.showPopupTimeout = enabled
                            notifications.save()
                        }
                    }
                    Option {
                        title: i18n("Urgent alerts in Focus")
                        caption: i18n("Let critical alerts through while Focus is on")
                        value: notifications.criticalPopupsInDoNotDisturbMode
                        onSwitched: enabled => {
                            notifications.criticalPopupsInDoNotDisturbMode = enabled
                            notifications.save()
                        }
                    }
                    Option {
                        title: i18n("Mute notification sounds")
                        caption: i18n("Silence sounds from notifications")
                        value: notifications.notificationSoundsInhibited
                        onSwitched: enabled => {
                            notifications.notificationSoundsInhibited = enabled
                            notifications.save()
                        }
                    }
                    QQC.Label {
                        text: i18n("Background activity")
                        font.weight: Font.DemiBold
                        Layout.leftMargin: 4
                        Layout.topMargin: 2
                    }
                    Option {
                        title: i18n("Application jobs")
                        caption: i18n("Show copy, download and other jobs as notifications")
                        value: notifications.jobsInNotifications
                        onSwitched: enabled => {
                            notifications.jobsInNotifications = enabled
                            notifications.save()
                        }
                    }
                    Option {
                        title: i18n("Persistent job banners")
                        caption: i18n("Keep job banners visible until the job finishes")
                        value: notifications.permanentJobPopups
                        onSwitched: enabled => {
                            notifications.permanentJobPopups = enabled
                            notifications.save()
                        }
                    }
                    Option {
                        title: i18n("Task manager badges")
                        caption: i18n("Show unread counts on task icons")
                        value: notifications.badgesInTaskManager
                        onSwitched: enabled => {
                            notifications.badgesInTaskManager = enabled
                            notifications.save()
                        }
                    }
                    QQC.Label {
                        text: i18n("Automatic Focus")
                        font.weight: Font.DemiBold
                        Layout.leftMargin: 4
                        Layout.topMargin: 2
                    }
                    Option {
                        title: i18n("Fullscreen apps")
                        caption: i18n("Silence notifications while an app is fullscreen")
                        value: notifications.inhibitNotificationsWhenFullscreen
                        onSwitched: enabled => {
                            notifications.inhibitNotificationsWhenFullscreen = enabled
                            notifications.save()
                        }
                    }
                    Option {
                        title: i18n("Screen sharing")
                        caption: i18n("Silence notifications during screen sharing")
                        value: notifications.inhibitNotificationsWhenScreenSharing
                        onSwitched: enabled => {
                            notifications.inhibitNotificationsWhenScreenSharing = enabled
                            notifications.save()
                        }
                    }
                    Option {
                        title: i18n("Mirrored displays")
                        caption: i18n("Silence notifications when displays are mirrored")
                        value: notifications.inhibitNotificationsWhenScreensMirrored
                        onSwitched: enabled => {
                            notifications.inhibitNotificationsWhenScreensMirrored = enabled
                            notifications.save()
                        }
                    }
                }
            }
        }
    }
}
