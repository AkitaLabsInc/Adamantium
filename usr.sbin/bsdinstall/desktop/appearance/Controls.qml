// SPDX-License-Identifier: BSD-2-Clause
import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasmoid

PlasmoidItem {
    id: applet
    preferredRepresentation: compactRepresentation
    toolTipMainText: i18n("Control Center")
    toolTipSubText: i18n("Sound, focus and quick settings")
    compactRepresentation: QQC.AbstractButton {
        id: toggle
        Accessible.name: applet.toolTipMainText
        Layout.minimumWidth: Kirigami.Units.gridUnit * 1.8
        Layout.minimumHeight: Kirigami.Units.gridUnit
        hoverEnabled: true
        onClicked: applet.expanded = !applet.expanded
        background: Rectangle {
            radius: 8
            color: Qt.alpha(Kirigami.Theme.textColor, applet.expanded || toggle.down ? 0.20 :
                            toggle.hovered || toggle.visualFocus ? 0.11 : 0)
        }
        Column {
            anchors.centerIn: parent
            spacing: 3
            Repeater {
                model: 2
                Rectangle {
                    required property int index
                    width: Math.round(1.05 * Kirigami.Units.gridUnit)
                    height: Math.round(0.4 * Kirigami.Units.gridUnit)
                    radius: height / 2
                    color: index ? "transparent" : Kirigami.Theme.textColor
                    border.color: Kirigami.Theme.textColor
                    Rectangle {
                        width: parent.height - 3
                        height: width
                        radius: width / 2
                        anchors.verticalCenter: parent.verticalCenter
                        x: parent.index ? parent.width - width - 2 : 2
                        color: parent.index ? Kirigami.Theme.textColor : Kirigami.Theme.backgroundColor
                    }
                }
            }
        }
    }
    fullRepresentation: ControlPanel {
        popupOpen: applet.expanded
        onDismiss: applet.expanded = false
    }
}
