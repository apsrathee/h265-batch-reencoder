import QtQuick
import QtQuick.Controls.Basic
import "."

// A dialog made of glass. Everything behind it goes out of focus.
Popup {
    id: root
    property Item behind                         // the whole window, without the dialogs
    parent: Overlay.overlay
    modal: true
    padding: 24
    anchors.centerIn: parent
    enter: Transition { ParallelAnimation {
        NumberAnimation { property: "scale"; from: 0.96; to: 1; duration: Theme.slow; easing.type: Theme.ease }
        NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.quick } } }
    exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.quick } }
    Overlay.modal: Item {
        Glass { anchors.fill: parent; behind: root.behind; flat: true; colour: Theme.dark ? Theme.page : Qt.hsla(Theme.hue, 0.25, 0.55, 1); tint: Theme.dark ? 0.45 : 0.30 }
        Behavior on opacity { NumberAnimation { duration: Theme.quick } }
    }
    background: Glass { behind: root.behind; radius: 22; follow: root.x + root.y + root.width + root.height }
}
