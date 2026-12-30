// SPDX-License-Identifier: BSD-2-Clause
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as QQC
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasmoid
import org.kde.plasma.private.kicker as Kicker

PlasmoidItem {
    id: root

    Kicker.SimpleFavoritesModel {
        id: search
        favorites: ["org.adamantium.search.desktop"]
    }
    Kicker.SimpleFavoritesModel {
        id: settings
        favorites: ["freebsd-host-settings.desktop"]
    }
    Kicker.SimpleFavoritesModel {
        id: monitor
        favorites: ["org.kde.plasma-systemmonitor.desktop"]
    }

    readonly property int buttonWidth: Math.round(Kirigami.Units.gridUnit * 1.8)
    readonly property int buttonHeight: buttonWidth
    property var hoveredButton: null

    Layout.minimumWidth: buttonWidth * 3
    Layout.preferredWidth: buttonWidth * 3
    Layout.maximumWidth: buttonWidth * 3

    component LaunchButton: QQC.AbstractButton {
        id: button
        required property var launcher
        required property string glyph
        required property string caption
        required property string hint

        implicitWidth: root.buttonWidth
        implicitHeight: root.buttonHeight
        hoverEnabled: true
        enabled: launcher.count > 0
        opacity: enabled ? 1 : 0.45

        Accessible.name: caption
        Accessible.description: hint
        onHoveredChanged: {
            if (hovered)
                root.hoveredButton = button
            else if (root.hoveredButton === button)
                root.hoveredButton = null
        }

        background: Rectangle {
            radius: 8
            color: Qt.alpha(Kirigami.Theme.textColor,
                button.down ? 0.20 : (button.hovered || button.visualFocus ? 0.11 : 0))
            border.color: button.visualFocus ? Kirigami.Theme.focusColor : "transparent"
        }

        Kirigami.Icon {
            anchors.centerIn: parent
            width: Kirigami.Units.iconSizes.smallMedium
            height: width
            source: button.glyph
        }

        onClicked: launcher.trigger(0, "", null)
    }

    preferredRepresentation: compactRepresentation
    // Let Plasma position one tooltip outside the panel for the whole group.
    toolTipMainText: hoveredButton ? hoveredButton.caption : i18n("Quick Launch")
    toolTipSubText: hoveredButton ? hoveredButton.hint : ""

    // Plasma treats an applet without a full representation as permanently expanded;
    // the empty full representation keeps this applet in its compact top-bar form.
    fullRepresentation: Item {}

    compactRepresentation: Row {
        spacing: 0
        Layout.minimumWidth: root.buttonWidth * 3
        Layout.preferredWidth: root.buttonWidth * 3
        Layout.minimumHeight: root.buttonHeight

        LaunchButton {
            launcher: search
            glyph: "adamantium-search"
            caption: i18n("Search")
            hint: i18n("Search applications and files")
        }
        LaunchButton {
            launcher: settings
            glyph: "preferences-system"
            caption: i18n("Workstation Settings")
            hint: i18n("Change appearance and workstation settings")
        }
        LaunchButton {
            launcher: monitor
            glyph: "utilities-system-monitor"
            caption: i18n("System Monitor")
            hint: i18n("Monitor system resources")
        }
    }
}
