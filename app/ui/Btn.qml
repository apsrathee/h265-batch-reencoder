import QtQuick
import QtQuick.Controls.Basic
import "."

// kind: "main" (marigold, one per page), "" (quiet) or "icon"
AbstractButton {
    id: root
    property string kind
    property string glyph
    property string tip
    property bool solid: false                   // lies on a sheet, not on glass
    readonly property bool main: kind === "main"

    implicitHeight: 38
    implicitWidth: kind === "icon" ? 38 : label.implicitWidth + 32
    focusPolicy: Qt.StrongFocus
    hoverEnabled: true
    opacity: enabled ? 1 : 0.45
    Accessible.name: text || tip
    Keys.onReturnPressed: click()
    Keys.onEnterPressed: click()
    ToolTip.visible: hovered && tip
    ToolTip.delay: 500
    ToolTip.text: tip

    // Magnetic: the main button leans towards the pointer by a few pixels.
    transform: Translate {
        x: root.main && hover.hovered ? (hover.point.position.x - root.width / 2) * 0.08 : 0
        y: root.main && hover.hovered ? (hover.point.position.y - root.height / 2) * 0.12 : 0
        Behavior on x { NumberAnimation { duration: Theme.quick; easing.type: Theme.ease } }
        Behavior on y { NumberAnimation { duration: Theme.quick; easing.type: Theme.ease } }
    }
    HoverHandler { id: hover; enabled: root.enabled && Theme.quick > 0 }

    scale: pressed ? 0.97 : 1
    Behavior on scale { NumberAnimation { duration: Theme.quick; easing.type: Theme.ease } }

    background: Rectangle {
        radius: Theme.radius
        color: root.main ? (root.hovered ? Qt.lighter(Theme.action, 1.07) : Theme.action)
             : root.hovered ? Theme.lift : root.kind === "icon" ? "transparent" : root.solid ? Theme.raised : Theme.well
        Behavior on color { ColorAnimation { duration: Theme.quick } }
        Ring { on: root.visualFocus }
    }
    contentItem: Item {
        Icon {
            visible: root.kind === "icon"; anchors.centerIn: parent; name: root.glyph
        }
        Label {
            id: label
            visible: root.kind !== "icon"
            anchors.centerIn: parent
            text: root.text
            font.weight: Theme.bold
            wrapMode: Text.NoWrap
            color: root.main ? Theme.onAction : Theme.text
        }
    }
}
