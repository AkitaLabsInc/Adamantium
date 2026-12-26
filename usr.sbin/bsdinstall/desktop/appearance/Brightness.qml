// SPDX-License-Identifier: BSD-2-Clause
import QtQuick
import org.kde.plasma.private.brightnesscontrolplugin as Power

Column {
    id: screens
    spacing: 10
    Power.ScreenBrightnessControl { id: control; isSilent: true }
    Repeater {
        model: control.displays
        Level {
            required property string displayName
            required property string label
            required property int brightness
            required property int maxBrightness
            width: screens.width
            visible: maxBrightness > 0 && control.isBrightnessAvailable
            title: i18n("Brightness")
            subtitle: label
            iconName: "brightness-high"
            level: maxBrightness > 0 ? brightness / maxBrightness : 0
            onAdjust: value => control.setBrightness(displayName, Math.max(1, Math.round(maxBrightness * value)))
        }
    }
}
