import QtQuick
import QtQuick.Controls.Basic
import "."

// The button that becomes the progress bar for the job it started.
Item {
    id: root
    property bool running: false
    property bool can: true
    property bool main: true
    property string text
    property string tip
    signal go()
    implicitHeight: 46
    implicitWidth: idle
    property bool end: false                     // the button sits at the right

    readonly property int idle: Math.max(132, label.implicitWidth + 56)
    readonly property int full: width - (running ? controls.width + Theme.gap : 0)

    Rectangle {
        id: bar
        x: root.end ? root.width - root.idle : 0
        width: root.idle
        height: parent.height
        radius: 12
        color: root.running ? Theme.well : Theme.action
        opacity: root.running || root.can ? 1 : 0.45
        clip: true
        // Only the change of state is animated; resizing the window is followed at once.
        states: State {
            when: root.running
            PropertyChanges { bar.x: 0; bar.width: root.full }
        }
        transitions: Transition { NumberAnimation { properties: "x,width"; duration: Theme.slow; easing.type: Theme.ease } }
        Behavior on color { ColorAnimation { duration: Theme.slow } }
        Rectangle {
            visible: root.running
            height: parent.height
            width: parent.width * App.progress
            radius: 12
            color: App.paused || App.hot ? Theme.line : Theme.action
            Behavior on width { NumberAnimation { duration: 500 * App.motion; easing.type: Easing.Linear } }
        }
    }
    Btn {
        id: button
        visible: !root.running
        kind: "main"; text: root.text; tip: root.tip
        x: root.end ? root.width - root.idle : 0
        width: root.idle; height: parent.height
        enabled: root.can
        opacity: 1
        background: Rectangle { color: "transparent"; Ring { radius: 15; on: button.visualFocus } }
        Accessible.name: root.text
        onClicked: root.go()
        contentItem: Label {
            id: label
            text: root.text
            horizontalAlignment: Text.AlignHCenter
            font.weight: Theme.bold; color: Theme.onAction
        }
    }
    // Progress in words. Two copies, so the text stays readable on both colours.
    Repeater {
        model: root.running ? 2 : 0
        Item {
            required property int index
            clip: true
            x: bar.x + (index ? 0 : bar.width * App.progress)
            width: index ? bar.width * App.progress : bar.width * (1 - App.progress)
            height: bar.height
            Label {
                x: 16 + bar.x - parent.x; width: bar.width - 32; height: parent.height
                font.weight: Theme.bold
                elide: Text.ElideMiddle
                color: index && !(App.paused || App.hot) ? Theme.onAction : Theme.text
                Accessible.ignored: index === 1
                text: App.hot ? "Drive is hot. Waiting for it to cool"
                    : App.paused ? "Paused at " + Math.floor(App.progress * 100) + "%"
                    : App.stage ? Math.floor(App.progress * 100) + "%   " + App.stage + " " + App.current
                    : "Starting"
            }
        }
    }
    Row {
        id: controls
        visible: root.running
        anchors.right: parent.right
        spacing: Theme.gap
        Label {
            visible: App.left && !App.paused && !App.hot
            height: root.height; rightPadding: 8; leftPadding: 8
            text: App.left; color: Theme.soft
        }
        Btn { height: root.height; text: App.paused ? "Resume" : "Pause"; onClicked: App.togglePause() }
        Btn { height: root.height; text: "Stop"; onClicked: App.stop() }
    }
}
