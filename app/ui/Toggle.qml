import QtQuick
import QtQuick.Controls.Basic
import "."

Switch {
    id: root
    implicitHeight: 34
    spacing: 10
    focusPolicy: Qt.StrongFocus
    Keys.onReturnPressed: { toggle(); toggled() }
    indicator: Rectangle {
        y: (root.height - height) / 2
        width: 42; height: 24; radius: 12
        color: root.checked ? Theme.action : Theme.dark ? Theme.line : Theme.block
        Behavior on color { ColorAnimation { duration: Theme.quick } }
        Rectangle {     // squashes while pressed, like something soft
            readonly property int wide: root.down ? 24 : 18
            x: root.checked ? parent.width - wide - 3 : 3
            y: (parent.height - height) / 2
            width: wide; height: root.down ? 16 : 18; radius: height / 2
            color: root.checked ? Theme.onAction : Theme.dark ? Theme.text : "#ffffff"
            Behavior on x { NumberAnimation { duration: Theme.quick; easing.type: Theme.ease } }
            Behavior on width { NumberAnimation { duration: Theme.quick; easing.type: Theme.ease } }
            Behavior on height { NumberAnimation { duration: Theme.quick; easing.type: Theme.ease } }
        }
        Ring { on: root.visualFocus; radius: 16 }
    }
    contentItem: Label { leftPadding: root.text ? 42 + root.spacing : 42; text: root.text }
}
