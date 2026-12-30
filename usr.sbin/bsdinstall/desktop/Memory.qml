// SPDX-License-Identifier: BSD-2-Clause
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.ksysguard.faces as Faces
import org.kde.ksysguard.formatter as Units
import org.kde.ksysguard.sensors as Sensors
import org.kde.plasma.plasma5support as Support
import "MemorySample.js" as Memory

Faces.SensorFace {
    id: root
    readonly property bool history: controller.highPrioritySensorIds.indexOf("memory/swap/used") >= 0
    readonly property bool running: visible && !!Window.window && Window.window.visible
                                    && Window.window.visibility !== Window.Minimized
    readonly property color accent: Kirigami.Theme.highlightColor
    readonly property color ink: Kirigami.Theme.textColor
    readonly property color secondary: Kirigami.Theme.positiveTextColor
    property var sample: null
    property var points: []
    Layout.minimumHeight: Kirigami.Units.gridUnit * 5
    Layout.minimumWidth: Kirigami.Units.gridUnit * 7

    function size(bytes) {
        return Units.Formatter.formatValueShowNull(bytes / 1024, Units.Units.UnitKiloByte)
    }
    function reset() {
        sample = null
        points = []
        graph.requestPaint()
    }
    onRunningChanged: if (!running) reset()

    // Do not keep polling while the page is hidden. Only this fixed,
    // unprivileged command is ever passed to the data engine.
    Support.DataSource {
        engine: "executable"
        interval: 2000
        connectedSources: root.running ? ["/sbin/sysctl -n hw.physmem hw.pagesize vm.stats.vm.v_free_count vm.stats.vm.v_inactive_count"] : []
        onNewData: (source, data) => {
            if (!root.running)
                return
            const next = Memory.parse(data.stdout)
            if (!next) {
                root.reset()
                return
            }
            root.sample = next
            if (root.history) {
                const swapBytes = Number(swap.value)
                root.points = root.points.slice(-59).concat([{
                    ram: next.used / next.total,
                    swap: Number.isFinite(swapBytes) ? swapBytes / next.total : null
                }])
            }
            graph.requestPaint()
            stale.restart()
        }
    }
    Timer { id: stale; interval: 9000; onTriggered: root.reset() }
    Sensors.Sensor {
        id: swap
        sensorId: "memory/swap/used"
        enabled: root.running && root.history
    }
    contentItem: ColumnLayout {
        spacing: Kirigami.Units.smallSpacing
        Kirigami.Heading {
            level: 2
            visible: root.controller.showTitle
            text: root.controller.title
            elide: Text.ElideRight
            Layout.fillWidth: true
            horizontalAlignment: root.history ? Text.AlignLeft : Text.AlignHCenter
        }
        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Canvas {
                id: graph
                anchors.fill: parent
                onWidthChanged: requestPaint()
                onHeightChanged: requestPaint()
                onPaint: {
                    const ctx = getContext("2d")
                    ctx.clearRect(0, 0, width, height)
                    if (!root.sample || width < 10 || height < 10)
                        return
                    if (!root.history) {
                        const start = -Math.PI / 2
                        const radius = Math.min(width, height) / 2 - 4
                        ctx.lineWidth = 6
                        ctx.lineCap = "round"
                        ctx.strokeStyle = Qt.rgba(root.ink.r, root.ink.g, root.ink.b, 0.09)
                        ctx.beginPath()
                        ctx.arc(width/2, height/2, radius, 0, Math.PI * 2)
                        ctx.stroke()
                        ctx.strokeStyle = root.accent
                        ctx.beginPath()
                        ctx.arc(width/2, height/2, radius, start, start + Math.PI * 2 * root.sample.used / root.sample.total)
                        ctx.stroke()
                        return
                    }
                    const scale = Math.max(1, ...root.points.map(p => p.swap || 0))
                    ctx.lineWidth = 2
                    ctx.lineCap = "round"
                    for (const field of ["ram", "swap"]) {
                        ctx.strokeStyle = field === "ram" ? root.accent : root.secondary
                        ctx.beginPath()
                        let connected = false
                        for (let i = 0; i < root.points.length; ++i) {
                            const value = root.points[i][field]
                            if (value === null) {
                                connected = false
                                continue
                            }
                            const x = width - 2 - (root.points.length - i - 1) * (width - 4) / 59
                            const y = height - 2 - value * (height - 4) / scale
                            if (!connected) ctx.moveTo(x - 0.1, y)
                            ctx.lineTo(x, y)
                            connected = true
                        }
                        ctx.stroke()
                    }
                }
            }
            Controls.Label {
                anchors.centerIn: parent
                visible: !root.sample || !root.history
                text: !root.sample ? i18n("Unavailable") :
                      root.size(root.sample.used) + "\n" + root.size(root.sample.total)
                font: Kirigami.Theme.smallFont
                horizontalAlignment: Text.AlignHCenter
                Accessible.name: root.sample ? i18n("%1 used of %2", root.size(root.sample.used), root.size(root.sample.total)) : text
                Controls.ToolTip.text: Accessible.name
                Controls.ToolTip.visible: hover.hovered
                HoverHandler { id: hover }
            }
        }
        RowLayout {
            visible: root.history && !!root.sample
            spacing: Kirigami.Units.smallSpacing
            Rectangle { width: 8; height: 8; radius: 4; color: root.accent }
            Controls.Label { text: root.sample ? i18n("RAM  %1", root.size(root.sample.used)) : "" }
            Item { Layout.preferredWidth: Kirigami.Units.gridUnit }
            Rectangle { width: 8; height: 8; radius: 4; color: root.secondary }
            Controls.Label { text: i18n("Swap  %1", swap.formattedValue || "—") }
            Item { Layout.fillWidth: true }
        }
    }
}
