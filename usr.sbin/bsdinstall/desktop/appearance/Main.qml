// SPDX-License-Identifier: BSD-2-Clause
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Rectangle {
    id: root
    color: "#060c13"
    readonly property real scaleUnit: Math.max(0.83, Math.min(width / 1500, height / 1080))
    readonly property real pixels: Math.max(width, height * 16 / 9) * Screen.devicePixelRatio
    readonly property color accent: "#ff9664"
    readonly property color ink: "#f4f6fa"
    readonly property color quiet: "#c3cbd6"
    readonly property int inset: Math.round(32 * scaleUnit)
    property bool manual: users.count === 0
    property bool pending: false
    property string notice: ""
    property date now: new Date()
    readonly property string account: manual ? username.text.trim() : users.currentText

    function focusForm() {
        if (manual && !username.text.length)
            username.forceActiveFocus()
        else
            password.forceActiveFocus()
    }
    function signIn() {
        if (pending || !account || sessions.currentIndex < 0) {
            focusForm()
            return
        }
        notice = ""
        pending = true
        sddm.login(account, password.text, sessions.currentIndex)
        password.clear()
    }

    Connections {
        target: sddm
        function onLoginFailed() {
            root.pending = false
            root.notice = qsTr("Sign-in failed. Check your details and try again.")
            root.focusForm()
        }
        function onLoginSucceeded() { root.notice = "" }
    }
    Timer {
        interval: 1000
        repeat: true
        running: true
        onTriggered: root.now = new Date()
    }
    Image {
        anchors.fill: parent
        fillMode: Image.PreserveAspectCrop
        // SDDM's background chooser can also supply an administrator's own file.
        source: {
            let path = config.background
            if (path === "/usr/local/share/wallpapers/AdamantiumEclipse/contents/images/3840x2160.jpg")
                path = path.replace("3840x2160", root.pixels > 3840 ? "7680x4320" :
                                    root.pixels > 2560 ? "3840x2160" :
                                    root.pixels > 1920 ? "2560x1440" : "1920x1080")
            return path.startsWith("/") ? "file://" + path : path
        }
    }

    component Command: Button {
        id: command
        font.pixelSize: Math.round(14 * root.scaleUnit)
        leftPadding: 13 * root.scaleUnit
        rightPadding: leftPadding
        implicitHeight: 38 * root.scaleUnit
        contentItem: Text {
            text: command.text
            font: command.font
            color: command.hovered || command.activeFocus ? root.ink : root.quiet
            verticalAlignment: Text.AlignVCenter
            horizontalAlignment: Text.AlignHCenter
        }
        background: Rectangle {
            radius: height / 2
            color: command.down ? "#80454e5d" : command.hovered ? "#70384354" : "#70131a26"
            Behavior on color { ColorAnimation { duration: 110 } }
            border.color: command.visualFocus ? root.accent : "#2ee3efff"
        }
    }

    component Picker: ComboBox {
        id: picker
        popup.background: Rectangle {
            color: "#f21a222e"
            radius: 13 * root.scaleUnit
            border.color: "#39deecff"
        }
        font.pixelSize: Math.round(14 * root.scaleUnit)
        implicitHeight: 38 * root.scaleUnit
        implicitWidth: Math.min(270 * root.scaleUnit, label.implicitWidth + 48 * root.scaleUnit)
        leftPadding: 12 * root.scaleUnit
        rightPadding: 30 * root.scaleUnit
        palette.window: "#171d24"
        palette.base: "#171d24"
        palette.text: root.ink
        palette.windowText: root.ink
        palette.buttonText: root.ink
        palette.highlight: "#953e1e"
        palette.highlightedText: "#ffffff"
        contentItem: Text {
            id: label
            text: picker.displayText
            textFormat: Text.PlainText
            horizontalAlignment: picker.count === 1 ? Text.AlignHCenter : Text.AlignLeft
            font: picker.font
            color: root.ink
            elide: Text.ElideRight
            verticalAlignment: Text.AlignVCenter
        }
        indicator: Text {
            visible: picker.count > 1
            anchors.verticalCenter: parent.verticalCenter
            anchors.right: parent.right
            anchors.rightMargin: 10 * root.scaleUnit
            text: "⌄"
            font: picker.font
            color: root.quiet
        }
        background: Rectangle {
            radius: height / 2
            color: !picker.enabled ? "transparent" :
                   picker.pressed || picker.hovered ? "#aa252e39" : "#8009111a"
            border.color: picker.visualFocus ? root.accent : "transparent"
        }
    }

    component Field: TextField {
        id: field
        color: root.ink
        placeholderTextColor: "#aab4c1"
        selectionColor: "#983d19"
        selectedTextColor: "white"
        font.pixelSize: Math.round(16 * root.scaleUnit)
        implicitHeight: 52 * root.scaleUnit
        leftPadding: 20 * root.scaleUnit
        rightPadding: leftPadding
        background: Rectangle {
            radius: height / 2
            color: "#cc0e1520"
            border.color: field.activeFocus ? "#f2a171" : "#576170"
            Behavior on border.color { ColorAnimation { duration: 125 } }
            border.width: Math.max(1, Math.round(1.25 * root.scaleUnit))
        }
    }

    Column {
        anchors.top: parent.top
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.topMargin: Math.max(root.inset, (root.height - form.height) * .17)
        spacing: 2 * root.scaleUnit
        visible: root.height - form.height > 260 * root.scaleUnit
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: Qt.formatTime(root.now, Qt.locale().timeFormat(Locale.ShortFormat))
            color: root.ink
            font.pixelSize: Math.round(50 * root.scaleUnit)
            font.weight: Font.Medium
        }
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: Qt.formatDate(root.now, "dddd, d MMMM")
            color: root.quiet
            font.pixelSize: Math.round(17 * root.scaleUnit)
        }
    }

    // A translucent surface with a fine inside edge. No live shader or
    // compositor dependency on the greeter's restricted graphics session.
    Rectangle {
        anchors.centerIn: form
        width: form.width + Math.round(76 * root.scaleUnit)
        height: form.height + Math.round(66 * root.scaleUnit)
        radius: Math.round(36 * root.scaleUnit)
        gradient: Gradient {
            GradientStop { position: 0; color: "#ad222c3a" }
            GradientStop { position: .48; color: "#85111b29" }
            GradientStop { position: 1; color: "#8c0d1420" }
        }
        border.width: Math.max(1, Math.round(root.scaleUnit))
        border.color: "#30c8ddfb"
    }
    ColumnLayout {
        id: form
        anchors.centerIn: parent
        width: Math.min(parent.width - 104 * root.scaleUnit, 342 * root.scaleUnit)
        spacing: 13 * root.scaleUnit
        enabled: !root.pending
        Signature {
            unit: root.scaleUnit
            Layout.alignment: Qt.AlignHCenter
            Layout.bottomMargin: Math.round(13 * root.scaleUnit)
        }
        Picker {
            id: users
            Layout.alignment: Qt.AlignHCenter
            visible: !root.manual
            enabled: count > 1
            model: userModel
            textRole: "name"
            valueRole: "realName"
            // FreeBSD pw leaves an unexpanded GECOS placeholder on new accounts.
            readonly property string fullName: (currentValue || "").trim()
            displayText: !fullName || fullName === "User &" || fullName === "&" ? currentText : fullName
            currentIndex: userModel.lastIndex >= 0 ? userModel.lastIndex : 0
            rightPadding: count > 1 ? 32 * root.scaleUnit : leftPadding
            font.pixelSize: Math.round(17 * root.scaleUnit)
            Accessible.name: qsTr("User")
            onActivated: {
                password.clear()
                root.notice = ""
                root.focusForm()
            }
        }
        Field {
            id: username
            Layout.fillWidth: true
            visible: root.manual
            placeholderText: qsTr("Username")
            Accessible.name: placeholderText
            onAccepted: password.forceActiveFocus()
        }
        Field {
            id: password
            Layout.fillWidth: true
            focus: true
            placeholderText: qsTr("Password")
            Accessible.name: placeholderText
            echoMode: TextInput.Password
            inputMethodHints: Qt.ImhHiddenText | Qt.ImhNoPredictiveText | Qt.ImhSensitiveData
            rightPadding: height
            onAccepted: root.signIn()
            Button {
                id: submit
                anchors.right: parent.right
                anchors.rightMargin: 7 * root.scaleUnit
                anchors.verticalCenter: parent.verticalCenter
                height: parent.height - 2 * anchors.rightMargin
                width: height
                Accessible.name: qsTr("Sign in")
                enabled: root.account.length > 0 && sessions.currentIndex >= 0
                contentItem: Text {
                    text: "→"
                    font.pixelSize: Math.round(21 * root.scaleUnit)
                    color: "#1b1010"
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                background: Rectangle {
                    radius: height / 2
                    color: submit.hovered || submit.visualFocus ? "#ffc59e" : root.accent
                    Behavior on color { ColorAnimation { duration: 100 } }
                    scale: submit.down ? .91 : 1
                    Behavior on scale { NumberAnimation { duration: 110 } }
                    opacity: submit.enabled ? 1 : 0.5
                }
                onClicked: root.signIn()
            }
        }
        Text {
            Layout.fillWidth: true
            // Keep the account and password fields still as the status changes.
            wrapMode: Text.Wrap
            Layout.minimumHeight: 20 * root.scaleUnit
            verticalAlignment: Text.AlignVCenter
            text: root.pending ? qsTr("Signing in…") : root.notice ||
                    (keyboard.capsLock ? qsTr("Caps Lock is on") : "")
            horizontalAlignment: Text.AlignHCenter
            color: root.notice ? "#ffae94" : root.quiet
            font.pixelSize: Math.round(13 * root.scaleUnit)
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }
        Command {
            Layout.alignment: Qt.AlignHCenter
            Layout.topMargin: -6 * root.scaleUnit
            visible: users.count > 0
            text: root.manual ? qsTr("Choose account") : qsTr("Other user")
            onClicked: {
                password.clear()
                root.notice = ""
                root.manual = !root.manual
                root.focusForm()
            }
        }
    }
    RowLayout {
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: root.inset
        spacing: 9 * root.scaleUnit
        enabled: !root.pending
        Picker {
            id: sessions
            model: sessionModel
            textRole: "name"
            currentIndex: sessionModel.lastIndex >= 0 ? sessionModel.lastIndex : 0
            Accessible.name: qsTr("Desktop session")
            onActivated: root.focusForm()
        }
        Picker {
            model: keyboard.layouts
            textRole: "shortName"
            visible: count > 1
            currentIndex: keyboard.currentLayout
            Accessible.name: qsTr("Keyboard layout")
            onActivated: {
                keyboard.currentLayout = currentIndex
                root.focusForm()
            }
        }
        Item { Layout.fillWidth: true }
        Command {
            visible: sddm.canSuspend
            text: qsTr("Sleep")
            onClicked: sddm.suspend()
        }
        Command {
            visible: sddm.canHibernate
            text: qsTr("Hibernate")
            onClicked: sddm.hibernate()
        }
        Command {
            visible: sddm.canReboot
            text: qsTr("Restart")
            onClicked: sddm.reboot()
        }
        Command {
            visible: sddm.canPowerOff
            text: qsTr("Shut down")
            onClicked: sddm.powerOff()
        }
    }
    Component.onCompleted: focusForm()
}
