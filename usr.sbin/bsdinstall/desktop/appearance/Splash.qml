// SPDX-License-Identifier: BSD-2-Clause
import QtQuick

Rectangle {
    id: root
    property int stage
    color: "#0b1017"
    Image {
        anchors.fill: parent
        readonly property real pixels: Math.max(width, height * 16 / 9) * Screen.devicePixelRatio
        source: "file:///usr/local/share/wallpapers/AdamantiumEclipse/contents/images/" +
                (pixels > 3840 ? "7680x4320.jpg" : pixels > 2560 ? "3840x2160.jpg" :
                 pixels > 1920 ? "2560x1440.jpg" : "1920x1080.jpg")
        fillMode: Image.PreserveAspectCrop
    }
    Image {
        anchors.centerIn: parent
        width: Math.min(180, Math.max(88, root.height * 0.115))
        height: width
        sourceSize.width: Math.ceil(width * Screen.devicePixelRatio)
        source: "file:///usr/local/share/icons/hicolor/scalable/apps/adamantium.svg"
        opacity: root.stage >= 5 ? 0 : 1
        Behavior on opacity { NumberAnimation { duration: 240 } }
    }
}
