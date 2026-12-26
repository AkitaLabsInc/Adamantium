// SPDX-License-Identifier: BSD-2-Clause
import QtQuick
import org.kde.plasma.plasmoid

// Wallpaper only. Plasma owns the clock, unlock form, authentication and power actions.
WallpaperItem {
    id: root
    readonly property real pixels: Math.max(width, height * 16 / 9) * Screen.devicePixelRatio
    readonly property real unit: Math.max(1, Math.min(width / 1500, height / 1080))
    Rectangle {
        anchors.fill: parent
        color: "#060c13"
    }
    Image {
        anchors.fill: parent
        fillMode: Image.PreserveAspectCrop
        source: "file:///usr/local/share/wallpapers/AdamantiumEclipse/contents/images/" +
                (root.pixels > 3840 ? "7680x4320.jpg" : root.pixels > 2560 ? "3840x2160.jpg" :
                 root.pixels > 1920 ? "2560x1440.jpg" : "1920x1080.jpg")
    }
    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            GradientStop { position: 0; color: "#2405111e" }
            GradientStop { position: 0.4; color: "#0005111e" }
            GradientStop { position: 1; color: "#57040810" }
        }
    }
    Row {
        visible: root.height >= 650 && root.width >= 960
        anchors.left: parent.left
        anchors.top: parent.top
        anchors.margins: Math.round(38 * root.unit)
        spacing: Math.round(13 * root.unit)
        Image {
            width: Math.round(35 * root.unit)
            height: width
            sourceSize.width: Math.round(width * Screen.devicePixelRatio)
            source: "file:///usr/local/share/icons/hicolor/scalable/apps/adamantium.svg"
        }
        Text {
            anchors.verticalCenter: parent.verticalCenter
            font.pixelSize: Math.round(12 * root.unit)
            font.letterSpacing: 3 * root.unit
            font.weight: Font.DemiBold
            color: "#edf3fd"
            text: "ADAMANTIUM"
        }
    }
}
