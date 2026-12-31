import QtQuick
import QtQuick.Controls.Basic
import "."

// A search icon that opens into a field.
Item {
    id: root
    property bool open: false
    signal edited(string text)
    implicitHeight: 38
    implicitWidth: open ? 240 : 38
    Behavior on implicitWidth { NumberAnimation { duration: Theme.slow; easing.type: Theme.ease } }
    function start() { open = true; field.forceActiveFocus() }
    function end() { field.clear(); open = false }

    Rectangle {
        anchors.fill: parent; radius: Theme.radius
        color: root.open ? Theme.panel : "transparent"
        border.width: root.open ? 1 : 0; border.color: Theme.line
    }
    Btn { kind: "icon"; glyph: "find"; tip: root.open ? "" : "Find (Ctrl+F)"; onClicked: root.open ? field.forceActiveFocus() : root.start() }
    TextField {
        id: field
        visible: root.open
        x: 36; width: parent.width - 40; height: parent.height
        color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.body
        placeholderText: "Find a file"; placeholderTextColor: Theme.soft
        selectionColor: Theme.action; selectedTextColor: Theme.onAction
        background: null
        onTextChanged: root.edited(text)
        Keys.onEscapePressed: root.end()
        onActiveFocusChanged: if (!activeFocus && !text) root.open = false
        Accessible.name: "Find a file"
    }
    Ring { on: field.activeFocus }
}
