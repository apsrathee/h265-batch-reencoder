import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Effects
import "."

// Original on the left, new on the right. Drag the line, or use the arrow keys.
Item {
    id: root
    property url source
    property int moment: 1
    property real split: 0.5
    readonly property bool ready: whole.status === Image.Ready
    // The picture holds three moments side by side: originals on top, new below.
    readonly property real cw: whole.sourceSize.width / 3
    readonly property real ch: whole.sourceSize.height / 2
    onSourceChanged: { split = 0.5; moment = 1 }

    Image { id: whole; source: root.source; visible: false; cache: false; asynchronous: true }

    Item {
        id: stage
        visible: root.ready
        readonly property real fit: Math.min(parent.width / 16, (parent.height - 46) / 9)
        width: fit * 16; height: fit * 9
        clip: true
        activeFocusOnTab: true
        layer.enabled: Theme.gpu                 // round corners
        layer.effect: MultiEffect { maskEnabled: true; maskSource: corners; maskThresholdMin: 0.5; maskSpreadAtMin: 1 }
        Accessible.role: Accessible.Slider
        Accessible.name: "Compare original and new"
        Keys.onLeftPressed: root.split = Math.max(0, root.split - 0.05)
        Keys.onRightPressed: root.split = Math.min(1, root.split + 0.05)

        Item {
            id: views
            anchors.fill: parent
            Item {      // new, underneath
                anchors.fill: parent; clip: true
                Image {
                    source: root.source; cache: false; asynchronous: true
                    width: stage.width * 3; height: stage.height * 2
                    x: -root.moment * stage.width; y: -stage.height
                }
            }
            Item {      // original, cut off at the line
                width: stage.width * root.split; height: stage.height; clip: true
                Image {
                    source: root.source; cache: false; asynchronous: true
                    width: stage.width * 3; height: stage.height * 2
                    x: -root.moment * stage.width; y: 0
                }
            }
        }
        component Tag: Item {
            property alias text: t.text
            width: t.implicitWidth + 24; height: 30
            Glass { anchors.fill: parent; behind: views; radius: 10; colour: Qt.hsla(Theme.hue, 0.6, 0.08, 1); tint: 0.62; shade: 0; follow: [parent.x, stage.width] }
            Label { id: t; anchors.centerIn: parent; font.pixelSize: Theme.small; font.weight: Theme.bold; color: "#eef6f8" }
        }
        Tag { text: "Original"; x: 10; y: 10; opacity: root.split > 0.2 ? 1 : 0; Behavior on opacity { NumberAnimation { duration: Theme.quick } } }
        Tag { text: "New"; x: stage.width - width - 10; y: 10; opacity: root.split < 0.85 ? 1 : 0; Behavior on opacity { NumberAnimation { duration: Theme.quick } } }

        Rectangle {
            x: stage.width * root.split - 1; width: 2; height: parent.height; color: Theme.action
            Rectangle {     // leans with the speed of the drag
                id: grip
                anchors.centerIn: parent
                width: 14; height: 46; radius: 7; color: Theme.action
                rotation: Math.max(-24, Math.min(24, drag.speed * 0.03))
                Behavior on rotation { SpringAnimation { spring: 4; damping: 0.28 } enabled: App.motion > 0 }
            }
        }
        MouseArea {
            id: drag
            property real speed: 0
            property real lastX: 0
            property double lastT: 0
            anchors.fill: parent
            cursorShape: Qt.SplitHCursor
            function to(x) {
                const now = Date.now()
                if (now > lastT) speed = App.motion > 0 ? (x - lastX) / (now - lastT) * 1000 : 0
                lastX = x; lastT = now
                root.split = Math.max(0, Math.min(1, x / width))
            }
            onPressed: mouse => { lastX = mouse.x; lastT = Date.now(); to(mouse.x) }
            onPositionChanged: mouse => { to(mouse.x); settle.restart() }
            onReleased: speed = 0
            Timer { id: settle; interval: 80; onTriggered: drag.speed = 0 }
        }
        Rectangle { anchors.fill: parent; color: "transparent"; border.width: 2; border.color: Theme.ring; visible: stage.activeFocus }
    }
    Rectangle { id: corners; width: stage.width; height: stage.height; radius: Theme.sheet; visible: false; layer.enabled: Theme.gpu }
    Label {
        visible: !root.ready
        width: parent.width
        color: Theme.soft
        text: whole.status === Image.Loading ? "" : "No picture for this file."
    }
    Tabs {
        visible: root.ready
        y: stage.height + 6
        implicitHeight: 38
        color: "transparent"
        names: ["Start", "Weakest", "End"]
        current: root.moment
        onCurrentChanged: root.moment = current
    }
}
