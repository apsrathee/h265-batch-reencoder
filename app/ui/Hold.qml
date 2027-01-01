import QtQuick
import QtQuick.Controls.Basic
import "."

// Hold to confirm. A click does nothing except explain itself.
AbstractButton {
    id: root
    property real held: 0
    property bool explain: false
    signal confirmed()

    implicitHeight: 38
    implicitWidth: label.implicitWidth + 36
    focusPolicy: Qt.StrongFocus
    hoverEnabled: true
    opacity: enabled ? 1 : 0.45
    Accessible.description: "Press and hold for one second"

    onPressedChanged: {
        if (pressed) { explain = false; fill.start() }
        else { fill.stop(); if (held < 1 && held > 0) explain = true; back.start() }
    }
    onEnabledChanged: if (!enabled) { fill.stop(); held = 0 }
    Timer { running: root.explain; interval: 1600; onTriggered: root.explain = false }
    // Not scaled by the motion setting: the wait is the point, not decoration.
    NumberAnimation {
        id: fill; target: root; property: "held"; from: 0; to: 1; duration: 900
        onFinished: if (root.pressed && root.enabled) root.confirmed()
    }
    NumberAnimation { id: back; target: root; property: "held"; to: 0; duration: Theme.slow }

    background: Rectangle {
        radius: root.height > 40 ? 12 : Theme.radius
        color: Theme.action
        clip: true
        Rectangle {
            height: parent.height; width: parent.width * root.held
            radius: parent.radius
            color: Qt.hsla(0.11, 0.85, 0.46, 1)
        }
        Ring { on: root.visualFocus }
    }
    contentItem: Item {
        Label {
            id: label
            anchors.centerIn: parent
            text: root.explain ? "Keep holding" : root.text
            font.weight: Theme.bold; color: Theme.onAction; wrapMode: Text.NoWrap
        }
    }
}
