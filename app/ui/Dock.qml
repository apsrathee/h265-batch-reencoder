import QtQuick
import "."

// The glass pane at the bottom of a page. It holds the next step; the page scrolls under it.
Item {
    id: root
    property Item behind
    property real side: Theme.margin
    default property alias content: holder.data
    property alias inner: holder
    readonly property real room: visible ? height + Theme.inset : 0
    anchors.bottom: parent.bottom; anchors.bottomMargin: Theme.inset
    x: side - 12; width: parent.width - 2 * x
    height: holder.childrenRect.height + 2 * holder.y
    MouseArea { anchors.fill: parent; hoverEnabled: true; onWheel: wheel => wheel.accepted = true }
    Glass { anchors.fill: parent; behind: root.behind; follow: [root.x, root.y, root.parent.height] }
    Item { id: holder; x: 10; y: 10; width: parent.width - 20; height: childrenRect.height }
}
