import QtQuick
import QtQuick.Controls.Basic
import "."

// A few choices in a row, exactly one of them on. The pill glides to it.
Rectangle {
    id: root
    property var options: []                     // [[value, text], ...]
    property var value
    property string name
    signal chosen(var value)
    readonly property int now: options.findIndex(o => o[0] === value)
    implicitHeight: 36
    implicitWidth: row.implicitWidth + 6
    radius: Theme.radius + 3
    color: Theme.well
    opacity: enabled ? 1 : 0.5
    Accessible.role: Accessible.Grouping
    Accessible.name: name
    Rectangle {
        readonly property Item to: items.count > root.now && root.now >= 0 ? items.itemAt(root.now) : null
        visible: to
        x: to ? to.x + 3 : 3; y: 3; width: to ? to.width : 0; height: root.height - 6
        radius: Theme.radius
        color: Theme.action
        Behavior on x { NumberAnimation { duration: Theme.slow; easing.type: Theme.ease } }
        Behavior on width { NumberAnimation { duration: Theme.slow; easing.type: Theme.ease } }
    }
    Row {
        id: row
        x: 3; y: 3
        Repeater {
            id: items
            model: root.options
            AbstractButton {
                id: one
                required property var modelData
                required property int index
                readonly property bool on: root.now === index
                height: root.height - 6
                width: t.implicitWidth + 24
                focusPolicy: Qt.StrongFocus
                hoverEnabled: true
                text: modelData[1]
                Accessible.role: Accessible.RadioButton
                Accessible.name: root.name + ", " + text
                Accessible.checked: on
                Keys.onReturnPressed: click()
                onClicked: root.chosen(modelData[0])
                background: Ring { anchors.margins: 0; radius: Theme.radius; on: one.visualFocus }
                contentItem: Label {
                    id: t
                    horizontalAlignment: Text.AlignHCenter
                    text: one.text; font.weight: Theme.bold
                    color: one.on ? Theme.onAction : one.hovered ? Theme.text : Theme.soft
                }
            }
        }
    }
}
