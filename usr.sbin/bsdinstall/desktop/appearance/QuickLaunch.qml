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

    readonly property int buttonSize: Math.round(Kirigami.Units.gridUnit * 1.8)
    Layout.minimumWidth: buttonSize
    Layout.preferredWidth: buttonSize
    Layout.maximumWidth: buttonSize

    preferredRepresentation: compactRepresentation
    toolTipMainText: i18n("Search")
    toolTipSubText: i18n("Search applications and files")
    fullRepresentation: Item {}

    compactRepresentation: QQC.AbstractButton {
        id: button
        implicitWidth: root.buttonSize
        implicitHeight: root.buttonSize
        Layout.minimumWidth: root.buttonSize
        Layout.minimumHeight: root.buttonSize
        hoverEnabled: true
        enabled: search.count > 0
        opacity: enabled ? 1 : 0.45
        Accessible.name: root.toolTipMainText
        Accessible.description: root.toolTipSubText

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
            source: "adamantium-search"
        }

        onClicked: search.trigger(0, "", null)
    }
}
