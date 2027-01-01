import QtQuick
import QtQuick.Controls.Basic
import "."

// A small glass pane that grows out of the button it belongs to.
Popup {
    id: root
    property Item behind
    y: parent.height + 8; x: parent.width - width
    padding: 18
    transformOrigin: Popup.TopRight
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
    enter: Transition { ParallelAnimation {
        NumberAnimation { property: "scale"; from: 0.9; to: 1; duration: Theme.quick; easing.type: Theme.ease }
        NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.quick } } }
    exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.quick * 0.8 } }
    background: Glass { behind: root.behind; radius: 16; follow: [root.x, root.y, root.scale, root.opened] }
}
