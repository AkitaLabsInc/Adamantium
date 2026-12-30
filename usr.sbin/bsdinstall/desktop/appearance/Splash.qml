// SPDX-License-Identifier: BSD-2-Clause
import QtQuick

Rectangle {
    id: root
    property int stage
    readonly property string scene: "Veil"
    readonly property real unit: Math.max(0.8, Math.min(width / 1500, height / 1080))
    color: "#060c13"
    Image {
        id: eclipse
        anchors.fill: parent
        readonly property real pixels: Math.max(width, height * 16 / 9) * Screen.devicePixelRatio
        readonly property string resolution: pixels > 3840 ? "7680x4320.jpg" :
                pixels > 2560 ? "3840x2160.jpg" : pixels > 1920 ? "2560x1440.jpg" : "1920x1080.jpg"
        source: "file:///usr/local/share/wallpapers/AdamantiumEclipse/contents/images/" + resolution
        fillMode: Image.PreserveAspectCrop
    }
    // The first frame keeps the sign-in mark in place. Reveal the desktop
    // wallpaper as Plasma starts, even when KWin is using software rendering.
    Image {
        anchors.fill: parent
        source: root.stage >= 2 ? "file:///usr/local/share/wallpapers/Adamantium" + root.scene +
                "/contents/images/" + (root.scene === "Veil" || root.scene === "Tide"
                ? eclipse.resolution : "3840x2160.jpg") : ""
        asynchronous: true
        fillMode: Image.PreserveAspectCrop
        opacity: status === Image.Ready && root.stage >= 3 ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: 460; easing.type: Easing.InOutQuad } }
    }
    Column {
        anchors.centerIn: parent
        anchors.verticalCenterOffset: root.stage < 2 ? -54 * root.unit : 0
        Behavior on anchors.verticalCenterOffset {
            NumberAnimation { duration: 420; easing.type: Easing.OutCubic }
        }
        spacing: 43 * root.unit
        opacity: root.stage >= 5 ? 0 : 1
        Behavior on opacity { NumberAnimation { duration: 240 } }
        Signature {
            unit: root.unit
            anchors.horizontalCenter: parent.horizontalCenter
        }
        Rectangle {
            width: Math.round(184 * root.unit)
            height: Math.max(3, Math.round(3 * root.unit))
            radius: height / 2
            anchors.horizontalCenter: parent.horizontalCenter
            color: "#4ac8d7eb"
            Rectangle {
                height: parent.height
                radius: parent.radius
                // Use ksplashqml's milestones. No artificial delay or perpetual spinner.
                width: parent.width * Math.min(1, (1 + root.stage) / 6)
                Behavior on width { NumberAnimation { duration: 300; easing.type: Easing.OutCubic } }
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0; color: "#ee612f" }
                    GradientStop { position: 1; color: "#ffc899" }
                }
            }
        }
    }
}
