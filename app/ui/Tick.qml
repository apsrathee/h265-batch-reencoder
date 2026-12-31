import QtQuick
import QtQuick.Controls.Basic
import "."

// Fills like liquid rising in a glass.
AbstractButton {
    id: root
    property bool on: false
    implicitWidth: 38; implicitHeight: 38
    focusPolicy: Qt.StrongFocus
    Accessible.role: Accessible.CheckBox
    Accessible.checked: on
    Keys.onReturnPressed: click()
    background: Item {
        Rectangle {
            id: glass
            anchors.centerIn: parent
            width: 22; height: 22; radius: 6
            color: "transparent"
            border.width: 1.6; border.color: root.on ? Theme.action : Theme.soft
            clip: true
            Rectangle {
                width: parent.width; height: parent.height * level; y: parent.height - height
                property real level: root.on ? 1 : 0
                radius: 6
                color: Theme.action
                Behavior on level { NumberAnimation { duration: Theme.slow; easing.type: Easing.OutBack } }
            }
        }
        Ring { anchors.margins: 3; on: root.visualFocus }
    }
    contentItem: Item {
        Icon {
            anchors.centerIn: parent; name: "tick"; color: Theme.onAction; scale: 0.85
            opacity: root.on ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: Theme.quick } }
        }
    }
}
