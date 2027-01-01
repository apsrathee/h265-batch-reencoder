import QtQuick
import "."

// The solid sheet a list lies on, drawn row by row, so that it scrolls with the rows.
Rectangle {
    property bool first: false
    property bool last: false
    property bool lit: false                     // under the pointer, or chosen
    color: Theme.panel
    topLeftRadius: first ? Theme.sheet : 0; topRightRadius: first ? Theme.sheet : 0
    bottomLeftRadius: last ? Theme.sheet : 0; bottomRightRadius: last ? Theme.sheet : 0
    Rectangle {
        anchors.fill: parent; anchors.margins: 5
        radius: Theme.radius; color: Theme.raised
        opacity: parent.lit ? 0.75 : 0
        Behavior on opacity { NumberAnimation { duration: Theme.quick } }
    }
    Rectangle {
        visible: !parent.last && !parent.lit
        x: 18; width: parent.width - 36; height: 1; anchors.bottom: parent.bottom
        color: Theme.hair
    }
}
