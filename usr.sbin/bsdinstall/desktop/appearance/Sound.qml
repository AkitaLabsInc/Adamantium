// SPDX-License-Identifier: BSD-2-Clause
import QtQuick
import org.kde.plasma.private.volume as Audio

// Keep the optional audio plugin isolated from the rest of the applet.
Item {
    id: sound
    readonly property var sink: Audio.PreferredDevice.sink
    implicitHeight: output.implicitHeight
    Level {
        id: output
        width: parent.width
        title: i18n("Sound")
        subtitle: sound.sink ? sound.sink.description : i18n("No audio output")
        iconName: muted || !level ? "audio-volume-muted" : level > 0.55 ? "audio-volume-high" : "audio-volume-low"
        enabled: !!sound.sink
        // PulseAudio's PA_VOLUME_NORM is 0x10000. Never boost past it.
        level: sound.sink ? sound.sink.volume / 65536 : 0
        mutable: true
        muted: sound.sink ? sound.sink.muted : false
        onToggle: sound.sink.muted = !sound.sink.muted
        onAdjust: value => {
            sound.sink.volume = Math.round(value * 65536)
            if (value > 0)
                sound.sink.muted = false
        }
    }
}
