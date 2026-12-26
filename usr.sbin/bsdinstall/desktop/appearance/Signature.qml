// SPDX-License-Identifier: BSD-2-Clause
import QtQuick

Column {
    id: mark
    required property real unit
    spacing: Math.round(10 * unit)
    Image {
        anchors.horizontalCenter: parent.horizontalCenter
        width: Math.round(106 * mark.unit)
        height: width
        sourceSize.width: Math.round(width * Screen.devicePixelRatio)
        source: "file:///usr/local/share/icons/hicolor/scalable/apps/adamantium.svg"
    }
    Text {
        anchors.horizontalCenter: parent.horizontalCenter
        text: "ADAMANTIUM"
        color: "#f4f7fc"
        font.weight: Font.DemiBold
        font.pixelSize: Math.round(17 * mark.unit)
        font.letterSpacing: 5 * mark.unit
        leftPadding: font.letterSpacing
    }
}
