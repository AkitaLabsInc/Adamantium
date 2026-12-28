// SPDX-License-Identifier: BSD-2-Clause
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import org.kde.coreaddons as CoreAddons
import org.kde.kirigami as Kirigami
import org.kde.ksysguard.faces as Faces
import org.kde.ksysguard.formatter as Units
import org.kde.ksysguard.process as Process
import org.kde.taskmanager as Tasks
import "ApplicationGroups.js" as Groups

Faces.SensorFace {
    id: root
    Layout.minimumHeight: Kirigami.Units.gridUnit * 10
    Layout.minimumWidth: Kirigami.Units.gridUnit * 16

    readonly property bool running: visible && !!Window.window && Window.window.visible
                                    && Window.window.visibility !== Window.Minimized
    property var applications: []
    property bool byProgram: false
    property string order: "memory"
    property bool ascending: false
    readonly property var rows: Groups.sorted(applications, search.text, order, ascending)
    readonly property bool narrow: width < Kirigami.Units.gridUnit * 24

    CoreAddons.KUser { id: user }
    Tasks.TasksModel {
        id: tasks
        groupMode: Tasks.TasksModel.GroupDisabled
    }
    Process.ProcessDataModel {
        id: processes
        flatList: true
        enabled: root.running
        enabledAttributes: ["pid", "parentPid", "username", "name", "usage", "vmRSS"]
    }
    Timer {
        interval: 2000
        repeat: true
        running: root.running
        triggeredOnStart: true
        onTriggered: root.refresh()
    }

    function refresh() {
        const windows = []
        for (let i = 0; i < tasks.rowCount(); ++i) {
            const task = tasks.index(i, 0)
            if (!tasks.data(task, Tasks.AbstractTasksModel.IsWindow)
                || tasks.data(task, Tasks.AbstractTasksModel.SkipTaskbar))
                continue
            const pid = Number(tasks.data(task, Tasks.AbstractTasksModel.AppPid))
            if (pid > 0) {
                windows.push({pid, id: tasks.data(task, Tasks.AbstractTasksModel.AppId),
                              name: tasks.data(task, Tasks.AbstractTasksModel.AppName),
                              icon: tasks.data(task, Qt.DecorationRole)})
            }
        }

        const owned = new Map()
        const columns = processes.enabledAttributes
        const cpuColumn = columns.indexOf("usage")
        function value(row, name) {
            const column = columns.indexOf(name)
            return column < 0 ? undefined :
                processes.data(processes.index(row, column), Process.ProcessDataModel.Value)
        }
        const account = user.loginName
        for (let i = 0, n = processes.rowCount(); i < n; ++i) {
            if (!account || value(i, "username") !== account)
                continue
            // Match Plasma's Processes page. 100% is the whole machine.
            const capacity = cpuColumn < 0 ? 0 : processes.data(processes.index(i, cpuColumn),
                                                              Process.ProcessDataModel.Maximum)
            const usage = value(i, "usage")
            owned.set(value(i, "pid"), {
                parent: value(i, "parentPid"), name: value(i, "name"),
                cpu: capacity > 0 && Number.isFinite(usage) ? usage * 100 / capacity : null,
                memory: value(i, "vmRSS")
            })
        }
        const grouped = Groups.applications(windows, owned)
        byProgram = grouped.length === 0 && owned.size > 0
        applications = byProgram ? Groups.programs(owned) : grouped
    }

    function activate(pid) {
        for (let i = 0; i < tasks.rowCount(); ++i) {
            const item = tasks.index(i, 0)
            if (Number(tasks.data(item, Tasks.AbstractTasksModel.AppPid)) === pid
                && tasks.data(item, Tasks.AbstractTasksModel.IsWindow)
                && !tasks.data(item, Tasks.AbstractTasksModel.SkipTaskbar)) {
                tasks.requestActivate(item)
                return
            }
        }
    }

    component Heading: Controls.ToolButton {
        required property string field
        property bool selected: root.order === field
        icon.name: selected ? (root.ascending ? "go-up-symbolic" : "go-down-symbolic") : ""
        icon.width: Kirigami.Units.iconSizes.small
        display: Controls.AbstractButton.TextBesideIcon
        onClicked: {
            root.ascending = selected ? !root.ascending : field === "name"
            root.order = field
        }
    }
    contentItem: ColumnLayout {
        spacing: Kirigami.Units.smallSpacing
        RowLayout {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.smallSpacing
            Kirigami.Heading {
                level: 2
                visible: root.controller.showTitle && !root.narrow
                text: root.controller.title
                elide: Text.ElideRight
                Layout.fillWidth: true
            }
            Item { Layout.fillWidth: true; visible: !root.controller.showTitle }
            Kirigami.SearchField {
                id: search
                Layout.fillWidth: root.narrow
                placeholderText: i18n("Search applications")
            }
        }
        RowLayout {
            Layout.fillWidth: true
            Layout.rightMargin: Kirigami.Units.largeSpacing
            spacing: Kirigami.Units.smallSpacing
            Heading { field: "name"; text: root.byProgram ? i18n("Program") : i18n("Application"); Layout.fillWidth: true }
            Heading { id: count; field: "count"; text: i18n("Processes"); visible: !root.narrow }
            Heading { id: cpu; field: "cpu"; text: i18n("CPU"); Layout.preferredWidth: 5 * Kirigami.Units.gridUnit }
            Heading { id: memory; field: "memory"; text: i18n("Memory"); Layout.preferredWidth: 6 * Kirigami.Units.gridUnit }
        }
        Kirigami.Separator { Layout.fillWidth: true }
        ListView {
            id: table
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            model: root.rows.length
            Controls.ScrollBar.vertical: Controls.ScrollBar {}
            delegate: Controls.ItemDelegate {
                id: row
                required property int index
                // ListView retires old delegates after the filtered rows change.
                readonly property var app: root.rows[index]
                width: table.width
                enabled: !!app
                text: app?.name ?? ""
                onClicked: if (app && !root.byProgram) root.activate(app.pid)
                Controls.ToolTip.text: i18n("Switch to %1", text)
                Controls.ToolTip.visible: hovered && enabled && !root.byProgram
                Controls.ToolTip.delay: Kirigami.Units.toolTipDelay
                leftPadding: Kirigami.Units.largeSpacing
                rightPadding: Kirigami.Units.largeSpacing
                contentItem: RowLayout {
                    spacing: Kirigami.Units.smallSpacing
                    Kirigami.Icon {
                        source: row.app?.icon || "application-x-executable"
                        Layout.preferredWidth: Kirigami.Units.iconSizes.smallMedium
                        Layout.preferredHeight: Layout.preferredWidth
                    }
                    Controls.Label {
                        Layout.fillWidth: true
                        elide: Text.ElideRight
                        textFormat: Text.PlainText
                        text: row.text
                    }
                    Controls.Label {
                        visible: count.visible
                        Layout.preferredWidth: count.width
                        horizontalAlignment: Text.AlignHCenter
                        text: row.app?.count ?? ""
                    }
                    Controls.Label {
                        Layout.preferredWidth: cpu.width
                        horizontalAlignment: Text.AlignHCenter
                        text: !row.app || row.app.cpu === null ? "—" :
                            Units.Formatter.formatValueShowNull(row.app.cpu, Units.Units.UnitPercent)
                    }
                    Controls.Label {
                        Layout.preferredWidth: memory.width
                        horizontalAlignment: Text.AlignHCenter
                        text: !row.app || row.app.memory === null ? "—" :
                            Units.Formatter.formatValueShowNull(row.app.memory, Units.Units.UnitKiloByte)
                    }
                }
            }
            Kirigami.PlaceholderMessage {
                anchors.centerIn: parent
                width: parent.width - 2 * Kirigami.Units.largeSpacing
                visible: table.count === 0
                text: search.text ? i18n("No matching applications") : i18n("Waiting for application windows")
            }
        }
        Controls.Label {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.smallSpacing
            font: Kirigami.Theme.smallFont
            opacity: 0.8
            wrapMode: Text.Wrap
            text: root.byProgram
                ? i18n("Your processes are grouped by program name because window IDs are unavailable. Shared memory can be counted more than once.")
                : i18n("Open apps include their child processes. CPU shows a share of all cores. Resident memory can count shared pages more than once.")
        }
    }
}
