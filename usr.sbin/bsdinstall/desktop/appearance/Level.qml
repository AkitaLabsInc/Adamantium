// SPDX-License-Identifier: BSD-2-Clause
import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Rectangle {
    id: card
    required property string title
    required property string subtitle
    required property string iconName
    required property real level
    property bool mutable: false
    property bool muted: false
    readonly property bool dark: Kirigami.Theme.textColor.hslLightness > 0.5
    readonly property color accent: dark ? "#ffa475" : "#a53a0c"
    signal toggle()
    signal adjust(real value)
    implicitHeight: row.implicitHeight + 25
    radius: 16
    color: Qt.alpha(Kirigami.Theme.textColor, 0.063)
    border.color: Qt.alpha(Kirigami.Theme.textColor, 0.055)
    ColumnLayout {
        id: row
        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 15 }
        spacing: 3
        RowLayout {
            spacing: 11
            QQC.AbstractButton {
                id: button
                enabled: card.mutable
                Accessible.name: card.muted ? i18n("Unmute") : i18n("Mute")
                Accessible.ignored: !card.mutable
                implicitWidth: 32
                implicitHeight: 32
                hoverEnabled: true
                onClicked: card.toggle()
                background: Rectangle {
                    radius: height / 2
                    color: Qt.alpha(Kirigami.Theme.textColor, button.hovered || button.visualFocus ? 0.27 : 0.08)
                }
                Kirigami.Icon {
                    anchors.centerIn: parent
                    source: card.iconName
                    width: 19
                    height: width
                    isMask: true
                    color: card.muted ? card.accent : Kirigami.Theme.textColor
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 0
                QQC.Label {
                    text: card.title
                    font.weight: Font.DemiBold
                }
                QQC.Label {
                    text: card.subtitle
                    textFormat: Text.PlainText
                    font: Kirigami.Theme.smallFont
                    opacity: 0.75
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                }
            }
            QQC.Label {
                visible: card.enabled
                text: card.muted ? i18n("Muted") : i18n("%1%", Math.round(card.level * 100))
                opacity: 0.84
            }
        }
        QQC.Slider {
            id: slider
            Layout.fillWidth: true
            implicitHeight: 28
            leftPadding: 1
            rightPadding: 1
            stepSize: 0.01
            value: card.level
            Accessible.name: card.title
            onMoved: card.adjust(value)
            background: Rectangle {
                x: slider.leftPadding
                y: (slider.height - height) / 2
                width: slider.availableWidth
                height: 9
                radius: height / 2
                color: Qt.alpha(Kirigami.Theme.textColor, 0.16)
                Rectangle {
                    x: slider.mirrored ? parent.width - width : 0
                    width: parent.width * slider.position
                    height: parent.height
                    radius: parent.radius
                    color: card.muted ? Kirigami.Theme.disabledTextColor : card.accent
                }
            }
            handle: Rectangle {
                x: slider.leftPadding + slider.visualPosition * (slider.availableWidth - width)
                y: (slider.height - height) / 2
                width: 18
                height: width
                radius: width / 2
                color: slider.pressed ? "#ffc2a3" : "#f8fbff"
                border.color: slider.visualFocus ? Kirigami.Theme.focusColor : card.dark ? "#2c152234" : "#8b152234"
                border.width: slider.visualFocus ? 3 : 1
            }
        }
    }
}
