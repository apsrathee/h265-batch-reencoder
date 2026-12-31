import QtQuick
import "."

// Keyboard focus. Always drawn, never removed.
Rectangle {
    property bool on: false
    anchors.fill: parent
    anchors.margins: -4
    radius: Theme.radius + 4
    color: "transparent"
    border.width: 2
    border.color: Theme.ring
    visible: on
}
