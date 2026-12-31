import QtQuick
import QtQuick.Controls.Basic
import "."

Rectangle {
    id: root
    property int current: 0
    property var names: []
    property var badges: []
    implicitHeight: 42
    implicitWidth: row.implicitWidth + 8
    radius: 12
    color: Theme.panel
    Accessible.role: Accessible.PageTabList

    Rectangle {     // the pill that glides
        readonly property Item tab: tabs.count > root.current ? tabs.itemAt(root.current) : null
        x: tab ? tab.x + 4 : 4; y: 4
        width: tab ? tab.width : 0; height: parent.height - 8
        radius: 8
        color: Theme.raised
        Behavior on x { NumberAnimation { duration: Theme.slow; easing.type: Theme.ease } }
        Behavior on width { NumberAnimation { duration: Theme.slow; easing.type: Theme.ease } }
    }
    Row {
        id: row
        x: 4; y: 4
        Repeater {
            id: tabs
            model: root.names
            AbstractButton {
                id: tab
                required property int index
                required property string modelData
                readonly property int badge: root.badges[index] || 0
                text: modelData
                height: root.height - 8
                width: label.implicitWidth + 32
                focusPolicy: Qt.StrongFocus
                Accessible.role: Accessible.PageTab
                Keys.onReturnPressed: click()
                Keys.onRightPressed: { root.current = Math.min(index + 1, tabs.count - 1); tabs.itemAt(root.current).forceActiveFocus(Qt.TabFocusReason) }
                Keys.onLeftPressed: { root.current = Math.max(index - 1, 0); tabs.itemAt(root.current).forceActiveFocus(Qt.TabFocusReason) }
                onClicked: root.current = index
                background: Ring { anchors.margins: 0; radius: 8; on: tab.visualFocus }
                contentItem: Label {
                    id: label
                    horizontalAlignment: Text.AlignHCenter
                    text: tab.text + (tab.badge ? "  " + tab.badge : "")
                    font.weight: Theme.bold
                    color: root.current === tab.index ? Theme.text : Theme.soft
                }
            }
        }
    }
}
