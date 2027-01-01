import QtQuick
import "."

// Where a page slides under the glass it fades a little, so what is on the glass stays clear.
Item {
    id: root
    property real foot: 0                        // room the dock takes
    anchors.fill: parent
    // Between the glass and the edge of the window nothing shows: half a line of text there
    // would only look broken.
    Rectangle { width: parent.width; height: Theme.inset; color: Theme.page }
    Rule { y: Theme.inset; width: parent.width; height: Theme.bar * 0.7; rotation: 180 }
    Rule { width: parent.width; height: Theme.bar * 0.7; anchors.bottom: floor.top; visible: floor.visible }
    Rectangle { id: floor; width: parent.width; height: Theme.inset; anchors.bottom: parent.bottom; color: Theme.page; visible: root.foot > 0 }
}
