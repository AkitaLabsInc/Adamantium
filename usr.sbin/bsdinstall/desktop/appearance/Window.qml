// SPDX-License-Identifier: BSD-2-Clause
import QtQuick
import org.kde.kwin.decoration

Decoration {
    id: frame
    DecorationOptions { id: options; deco: decoration }
    readonly property int barHeight: Math.max(36, Math.ceil(metrics.height + 18))
    readonly property int hitSize: Math.round(barHeight * 0.64)
    readonly property bool maximized: decoration.client.maximized
    readonly property bool active: decoration.client.active
    FontMetrics { id: metrics; font: options.titleFont }
    function updateBorders() {
        borders.setBorders(1)
        borders.setTitle(barHeight)
        maximizedBorders.setTitle(barHeight)
        extendedBorders.setBorders(5)
    }
    property bool initialized: false
    Component.onCompleted: { initialized = true; updateBorders() }
    onBarHeightChanged: if (initialized) updateBorders()
    alpha: true

    Rectangle {
        anchors.fill: parent
        radius: frame.maximized ? 0 : 10
        color: options.titleBarColor
        border.width: frame.maximized ? 0 : 1
        border.color: Qt.alpha(options.fontColor, frame.active ? 0.22 : 0.12)
        // Keep the client edge square where it meets the application.
        Rectangle {
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
            height: Math.min(parent.height, 12)
            color: parent.color
            visible: !decoration.client.shaded
        }
    }
    component WindowButton: DecorationButton {
        id: control
        property color accent: "transparent"
        required property string symbol
        readonly property bool roundButton: accent.a > 0
        width: frame.hitSize
        height: frame.barHeight
        Rectangle {
            anchors.centerIn: parent
            width: Math.round(frame.hitSize * 0.64)
            height: width
            radius: width / 2
            visible: control.roundButton
            color: !control.enabled ? Qt.alpha(options.fontColor, 0.10)
                : !frame.active && !control.hovered ? Qt.alpha(options.fontColor, 0.32)
                : control.pressed ? Qt.darker(control.accent, 1.22) : control.accent
            border.width: 1
            border.color: "#20131720"
            Text {
                anchors.centerIn: parent
                text: control.symbol
                font.pixelSize: parent.width - 2
                font.weight: Font.Bold
                color: "#241c1f"
                opacity: !control.enabled ? 0 : control.hovered || control.pressed ? 1 : 0.47
                Behavior on opacity { NumberAnimation { duration: 90 } }
            }
        }
        Text {
            visible: !control.roundButton
            anchors.centerIn: parent
            text: control.symbol
            color: options.fontColor
            opacity: control.hovered || control.toggled ? 1 : 0.65
        }
    }
    component Buttons: ButtonGroup {
        height: frame.barHeight
        explicitSpacer: frame.hitSize
        closeButton: Component { WindowButton { buttonType: DecorationOptions.DecorationButtonClose; accent: "#ff756b"; symbol: "×" } }
        minimizeButton: Component { WindowButton { buttonType: DecorationOptions.DecorationButtonMinimize; accent: "#ffc263"; symbol: "−" } }
        maximizeButton: Component { WindowButton { buttonType: DecorationOptions.DecorationButtonMaximizeRestore; accent: "#58d5a3"; symbol: frame.maximized ? "↙" : "↗" } }
        helpButton: Component { WindowButton { buttonType: DecorationOptions.DecorationButtonQuickHelp; symbol: "?" } }
        keepAboveButton: Component { WindowButton { buttonType: DecorationOptions.DecorationButtonKeepAbove; symbol: "↑" } }
        keepBelowButton: Component { WindowButton { buttonType: DecorationOptions.DecorationButtonKeepBelow; symbol: "↓" } }
        allDesktopsButton: Component { WindowButton { buttonType: DecorationOptions.DecorationButtonOnAllDesktops; symbol: "◇" } }
        shadeButton: Component { WindowButton { buttonType: DecorationOptions.DecorationButtonShade; symbol: "⌃" } }
        menuButton: Component { MenuButton { width: frame.hitSize; height: width; y: Math.round((frame.barHeight - height) / 2) } }
        appMenuButton: Component { WindowButton { buttonType: DecorationOptions.DecorationButtonApplicationMenu; symbol: "≡" } }
    }
    Item {
        id: title
        width: parent.width
        height: frame.barHeight
        Component.onCompleted: decoration.installTitleItem(title)
        Buttons {
            id: leading
            anchors.left: parent.left
            anchors.leftMargin: 9
            buttons: options.titleButtonsLeft
        }
        Buttons {
            id: trailing
            anchors.right: parent.right
            anchors.rightMargin: 9
            buttons: options.titleButtonsRight
        }
        Text {
            anchors.centerIn: parent
            width: Math.max(0, parent.width - 2 * Math.max(leading.width, trailing.width) - 40)
            horizontalAlignment: Text.AlignHCenter
            elide: Text.ElideMiddle
            textFormat: Text.PlainText
            text: decoration.client.caption
            color: options.fontColor
            font: options.titleFont
        }
    }
}
