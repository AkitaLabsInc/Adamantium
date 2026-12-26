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
    readonly property real available: Math.max(260, Screen.desktopAvailableHeight - 160)
    Layout.minimumWidth: Math.min(Math.max(370, 21 * unit), Screen.desktopAvailableWidth - 50)
    Layout.maximumWidth: Layout.minimumWidth
    Layout.minimumHeight: Math.min(available, page.implicitHeight + 18)
    Layout.maximumHeight: Layout.minimumHeight

    // No shell or user-supplied commands. KDE launches the corresponding desktop entry.
    Kicker.SimpleFavoritesModel { id: workstation; favorites: ["freebsd-host-settings.desktop"] }
    Kicker.SimpleFavoritesModel { id: settings; favorites: ["systemsettings.desktop"] }
    Kicker.SimpleFavoritesModel { id: network; favorites: ["org.adamantium.network.desktop"] }
    Kicker.SimpleFavoritesModel { id: displays; favorites: ["kcm_kscreen.desktop"] }
    Kicker.SimpleFavoritesModel { id: capture; favorites: ["org.kde.spectacle.desktop"] }
    function launch(app) {
        if (app.count > 0) {
            panel.dismiss()
            app.trigger(0, "", null)
        }
    }
    Notifications.Settings { id: notifications; live: true }
    property double now: Date.now()
    readonly property bool focused: notifications.notificationsInhibitedUntil > now
    Timer {
        running: panel.visible && panel.focused
        interval: 1000
        repeat: true
        onTriggered: panel.now = Date.now()
    }
    onVisibleChanged: {
        now = Date.now()
        if (!visible)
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
        Accessible.name: text
        QQC.ToolTip.text: text
        QQC.ToolTip.visible: hovered
        QQC.ToolTip.delay: Kirigami.Units.toolTipDelay
        background: Rectangle {
            radius: height / 2
            color: Qt.alpha(panel.ink, small.down ? 0.25 : small.hovered ? 0.15 : 0.075)
            border.color: small.visualFocus ? "#ffab7e" : "transparent"
        }
        Kirigami.Icon {
            anchors.centerIn: parent
            width: 18
            height: 18
            isMask: small.glyph !== "adamantium"
            color: panel.ink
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
        Accessible.name: text + ", " + caption
        background: Rectangle {
            radius: 16
            color: tile.checked ? Qt.alpha(tile.tint, 0.21)
                : Qt.alpha(panel.ink, tile.down ? 0.18 : tile.hovered ? 0.115 : 0.063)
            border.color: tile.visualFocus ? "#ffab7e" : tile.checked ? tile.tint : Qt.alpha(panel.ink, 0.055)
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
                    color: tile.checked ? "#131626" : tile.tint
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
                    visible: pages.currentIndex === 1
                    text: i18n("Back")
                    glyph: "go-previous"
                    onClicked: pages.currentIndex = 0
                }
                QQC.Label {
                    Layout.fillWidth: true
                    Layout.leftMargin: 5
                    font.pixelSize: Math.round(1.07 * panel.unit)
                    font.weight: Font.DemiBold
                    text: pages.currentIndex ? i18n("Default shortcuts") : i18n("Control Center")
                    elide: Text.ElideRight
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
                    glyph: "settings-configure"
                    enabled: settings.count > 0
                    onClicked: panel.launch(settings)
                }
                RoundButton {
                    text: i18n("Lock screen")
                    glyph: "system-lock-screen"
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
                onCurrentIndexChanged: if (panel.visible) appear.restart()
                NumberAnimation {
                    id: appear
                    target: pages
                    property: "opacity"
                    from: 0.4
                    to: 1
                    duration: Kirigami.Units.shortDuration
                }
                Layout.fillWidth: true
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
                            tint: "#c0a4ff"
                            checked: panel.focused
                            caption: checked ? i18n("Until %1", Qt.formatTime(notifications.notificationsInhibitedUntil, "hh:mm")) : i18n("Quiet for 1 hr")
                            onClicked: {
                                panel.now = Date.now()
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
                            tint: "#ffae79"
                            caption: i18n("Capture screen")
                            enabled: capture.count > 0
                            onClicked: panel.launch(capture)
                        }
                        Tile {
                            text: i18n("Network")
                            glyph: "wifi"
                            tint: "#78c8ff"
                            caption: i18n("Wi-Fi, Bluetooth")
                            enabled: network.count > 0
                            onClicked: panel.launch(network)
                        }
                        Tile {
                            text: i18n("Displays")
                            glyph: "display"
                            tint: "#5cdebd"
                            caption: i18n("Scale and layout")
                            enabled: displays.count > 0
                            onClicked: panel.launch(displays)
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
                }
            }
        }
    }
}
