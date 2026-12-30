// SPDX-License-Identifier: BSD-2-Clause
import QtQuick
import QtQuick.Shapes
import org.kde.kirigami as Kirigami
import org.kde.kwin.decoration

Decoration {
    id: frame
    Kirigami.Theme.inherit: false
    Kirigami.Theme.colorSet: Kirigami.Theme.Window
    readonly property color surfaceColor: Kirigami.Theme.backgroundColor
    readonly property color inkColor: Kirigami.Theme.textColor
    DecorationOptions { id: options; deco: decoration }
    readonly property int barHeight: Math.max(36, Math.ceil(metrics.height + 18))
    readonly property int hitSize: Math.round(barHeight * 0.64)
    readonly property bool maximized: decoration.client.maximized
    readonly property bool active: decoration.client.active
    readonly property bool reveal: leading.pointed || trailing.pointed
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
        color: frame.surfaceColor
        border.width: frame.maximized ? 0 : 1
        border.color: Qt.alpha(frame.inkColor, frame.active ? 0.22 : 0.12)
        // Keep the client edge square where it meets the application.
        Rectangle {
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
            height: Math.min(parent.height, 12)
            color: parent.color
            visible: !decoration.client.shaded
        }
    }
    // The whole strip remains clickable, including the space around each lens.
    component WindowKey: DecorationButton {
        id: key
        required property color accent
        required property string glyph
        readonly property bool lit: enabled && (frame.active || frame.reveal || hovered || pressed)
        readonly property color surface: lit ? accent : Qt.tint(frame.surfaceColor,
            Qt.alpha(frame.inkColor, enabled ? 0.33 : 0.14))
        width: 2 * Math.round(frame.barHeight * 0.35)
        height: frame.barHeight

        // QPainter keeps the circular edge smooth on the software renderer too.
        Canvas {
            id: lens
            anchors.centerIn: parent
            width: 2 * Math.round(key.height * 0.22)
            height: width
            antialiasing: true
            readonly property color face: key.pressed ? Qt.darker(key.surface, 1.26) : key.surface
            onFaceChanged: requestPaint()
            onPaint: {
                const ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)
                const fill = ctx.createLinearGradient(0, 0, 0, height)
                fill.addColorStop(0, Qt.lighter(face, 1.08))
                fill.addColorStop(1, Qt.darker(face, 1.06))
                ctx.beginPath()
                ctx.arc(width/2, height/2, width/2 - 0.5, 0, 2 * Math.PI)
                ctx.fillStyle = fill
                ctx.fill()
                ctx.strokeStyle = "rgba(0,0,0,0.16)"
                ctx.stroke()
            }
        }
        // Keep the shapes distinguishable without color or a pointing device.
        Shape {
            anchors.centerIn: parent
            width: 12
            height: 12
            scale: lens.width / 20
            opacity: !key.enabled ? 0 : frame.reveal || key.hovered || key.pressed ? 1 : 0.48
            Behavior on opacity { NumberAnimation { duration: 90 } }
            preferredRendererType: Shape.CurveRenderer
            ShapePath {
                strokeWidth: 1.85
                strokeColor: key.lit ? "#291d18" : frame.inkColor
                fillColor: "transparent"
                capStyle: ShapePath.RoundCap
                joinStyle: ShapePath.RoundJoin
                PathSvg { path: key.glyph }
            }
        }
    }
    component WindowButton: DecorationButton {
        id: control
        required property string symbol
        width: frame.hitSize
        height: frame.barHeight
        Text {
            anchors.centerIn: parent
            text: control.symbol
            color: frame.inkColor
            opacity: control.hovered || control.toggled ? 1 : 0.65
        }
    }
    component Buttons: ButtonGroup {
        readonly property bool pointed: hover.hovered
        HoverHandler { id: hover }
        height: frame.barHeight
        explicitSpacer: frame.hitSize
        closeButton: Component {
            WindowKey {
                buttonType: DecorationOptions.DecorationButtonClose
                accent: "#ff655e"
                glyph: "M2.5 2.5L9.5 9.5 M9.5 2.5L2.5 9.5"
            }
        }
        minimizeButton: Component {
            WindowKey {
                buttonType: DecorationOptions.DecorationButtonMinimize
                accent: "#ffbf42"
                glyph: "M2 6H10"
            }
        }
        maximizeButton: Component {
            WindowKey {
                buttonType: DecorationOptions.DecorationButtonMaximizeRestore
                accent: "#48d38b"
                // Corners point inward to restore, outward to maximize.
                glyph: frame.maximized ? "M8 1V4H11 M1 8H4V11"
                                       : "M7 1H11V5 M1 7V11H5"
            }
        }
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
            color: frame.inkColor
            font: options.titleFont
            opacity: frame.active ? 1 : 0.8
        }
    }
}
