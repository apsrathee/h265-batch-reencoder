import QtQuick
import QtQuick.Controls.Basic
import "."

Rectangle {
    id: root
    property int current: 0
    property var names: []
    property var badges: []
    implicitHeight: 40
    implicitWidth: row.implicitWidth + 6
    radius: Theme.radius + 3
    color: Theme.well
    Accessible.role: Accessible.PageTabList

    Rectangle {     // the pill that glides
        readonly property Item tab: tabs.count > root.current ? tabs.itemAt(root.current) : null
        x: tab ? tab.x + 3 : 3; y: 3
        width: tab ? tab.width : 0; height: parent.height - 6
        radius: Theme.radius
        color: Theme.lift
        Rectangle {     // light along its upper edge, like the glass it lies in
            anchors.fill: parent; radius: parent.radius; color: "transparent"
            border.width: 1; border.color: Theme.dark ? Qt.alpha("#ffffff", 0.10) : Qt.alpha(Theme.line, 0.35)
        }
        Behavior on x { NumberAnimation { duration: Theme.slow; easing.type: Theme.ease } }
        Behavior on width { NumberAnimation { duration: Theme.slow; easing.type: Theme.ease } }
    }
    Row {
        id: row
        x: 3; y: 3
        Repeater {
            id: tabs
            model: root.names
            AbstractButton {
                id: tab
                required property int index
                required property string modelData
                readonly property int badge: root.badges[index] || 0
                text: modelData
                height: root.height - 6
                width: label.implicitWidth + 28
                focusPolicy: Qt.StrongFocus
                hoverEnabled: true
                Accessible.role: Accessible.PageTab
                Keys.onReturnPressed: click()
                Keys.onRightPressed: { root.current = Math.min(index + 1, tabs.count - 1); tabs.itemAt(root.current).forceActiveFocus(Qt.TabFocusReason) }
                Keys.onLeftPressed: { root.current = Math.max(index - 1, 0); tabs.itemAt(root.current).forceActiveFocus(Qt.TabFocusReason) }
                onClicked: root.current = index
                background: Ring { anchors.margins: 0; radius: Theme.radius; on: tab.visualFocus }
                contentItem: Label {
                    id: label
                    horizontalAlignment: Text.AlignHCenter
                    text: tab.text + (tab.badge ? "  " + tab.badge : "")
                    font.weight: Theme.bold
                    color: root.current === tab.index || tab.hovered ? Theme.text : Theme.soft
                }
            }
        }
    }
}
