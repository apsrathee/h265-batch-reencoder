import QtQuick
import "."

// The same mark as icon.svg: one long clip, one short one.
Rectangle {
    id: root
    implicitWidth: 34; implicitHeight: 26
    radius: height * 0.23
    color: "#123b47"
    border.width: Theme.dark ? 1 : 0; border.color: Qt.alpha("#ffffff", 0.14)
    Rectangle { x: root.width * 0.13; y: root.height * 0.17; width: root.width * 0.46; height: root.height * 0.66; radius: root.height * 0.1; color: "#4d93a6" }
    Rectangle { x: root.width * 0.66; y: root.height * 0.17; width: root.width * 0.21; height: root.height * 0.66; radius: root.height * 0.1; color: "#f8bf4b" }
}
