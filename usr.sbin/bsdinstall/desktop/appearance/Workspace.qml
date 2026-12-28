// SPDX-License-Identifier: BSD-2-Clause
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasmoid
import org.kde.plasma.workspace.dbus as DBus
import org.kde.taskmanager as TaskManager

PlasmoidItem {
    id: root
    preferredRepresentation: fullRepresentation
    toolTipMainText: i18n("Window Overview")
    toolTipSubText: i18n("Show open windows and desktops")
    TaskManager.TasksModel {
        id: tasks
        groupMode: TaskManager.TasksModel.GroupDisabled
    }
    fullRepresentation: Controls.AbstractButton {
        id: overview
        text: tasks.activeTask.valid
            ? tasks.data(tasks.activeTask, TaskManager.AbstractTasksModel.AppName) || "" : ""
        Accessible.name: text ? i18n("%1 — Window Overview", text) : root.toolTipMainText
        Layout.minimumWidth: Math.min(implicitWidth, 13 * Kirigami.Units.gridUnit)
        Layout.maximumWidth: Layout.minimumWidth
        leftPadding: 7
        rightPadding: 7
        hoverEnabled: true
        background: Rectangle {
            radius: 7
            color: Qt.alpha(Kirigami.Theme.textColor, overview.down ? 0.21 :
                            overview.hovered || overview.visualFocus ? 0.10 : 0)
        }
        contentItem: RowLayout {
            Kirigami.Icon {
                visible: !overview.text
                Layout.preferredWidth: Kirigami.Units.iconSizes.smallMedium
                Layout.preferredHeight: Layout.preferredWidth
                source: Qt.resolvedUrl("display.svg")
                isMask: true
                color: Kirigami.Theme.textColor
            }
            Text {
                visible: overview.text.length > 0
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                color: Kirigami.Theme.textColor
                font.weight: Font.DemiBold
                text: overview.text
                textFormat: Text.PlainText
                elide: Text.ElideRight
                verticalAlignment: Text.AlignVCenter
            }
        }
        onClicked: DBus.SessionBus.asyncCall({
            service: "org.kde.kglobalaccel", path: "/component/kwin",
            iface: "org.kde.kglobalaccel.Component", member: "invokeShortcut",
            arguments: ["Overview"]
        })
    }
}
