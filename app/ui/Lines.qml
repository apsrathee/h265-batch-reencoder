import QtQuick
import QtQuick.Effects
import "."

// Hairlines that spell the name and bend around the pointer. One shader draws them all, so
// moving the pointer costs next to nothing, and at rest nothing is drawn again at all.
Item {
    id: root
    property point to: Qt.point(width / 2, height / 2)
    property bool near: false
    property real wordY: height * 0.17
    readonly property real wordSize: Math.min(width * 0.27, height * 0.40)
    property real px: width / 2
    property real py: height / 2
    property real pull: 0
    // Not a binding: any change in Settings would run it again and hide the name.
    property real sweep: 1
    function play() { if (App.motion > 0) opening.restart() }
    Component.onCompleted: play()
    NumberAnimation { id: opening; target: root; property: "sweep"; from: 0; to: 1; duration: 1100 * App.motion; easing.type: Easing.InOutSine }

    FrameAnimation {        // follows like something heavy on a spring, whatever the frame rate
        id: chase
        running: root.visible && App.motion > 0 && (root.near || root.pull > 0.002)
                 && (Math.abs(root.to.x - root.px) + Math.abs(root.to.y - root.py) > 0.2 || Math.abs((root.near ? 1 : 0) - root.pull) > 0.002)
        onTriggered: {
            const dt = Math.min(0.05, frameTime), k = 1 - Math.exp(-dt * 16), s = 1 - Math.exp(-dt * 9)
            if (root.pull < 0.02 && root.near) { root.px = root.to.x; root.py = root.to.y }
            root.px += (root.to.x - root.px) * k
            root.py += (root.to.y - root.py) * k
            root.pull += ((root.near ? 1 : 0) - root.pull) * s
        }
    }

    Item {
        id: word
        width: label.implicitWidth + 40; height: label.implicitHeight + 20
        visible: false
        Text {
            id: label
            anchors.centerIn: parent
            text: "h265er"
            font.family: Theme.font; font.weight: Theme.bold; font.pixelSize: root.wordSize; font.letterSpacing: root.wordSize * 0.01
        }
    }
    MultiEffect {           // soft slopes instead of cliffs
        id: hills
        width: word.width; height: word.height
        source: word
        autoPaddingEnabled: false
        blurEnabled: true; blurMax: 16; blur: 0.65
        visible: false
        layer.enabled: Theme.gpu
    }
    ShaderEffect {
        anchors.fill: parent
        visible: Theme.gpu
        property var source: hills
        property size size: Qt.size(width, height)
        property real gap: 9
        property point pointer: Qt.point(root.px, root.py)
        property real pull: root.pull
        property real rise: 1
        property real sweep: root.sweep
        property vector4d word: Qt.vector4d((root.width - hills.width) / 2, root.wordY, hills.width, hills.height)
        property color color: Theme.dark ? Qt.hsla(Theme.hue, 0.34, 0.27, 1) : Qt.hsla(Theme.hue, 0.24, 0.72, 1)
        property color bright: Theme.dark ? Qt.hsla(Theme.hue, 0.45, 0.80, 1) : Qt.hsla(Theme.hue, 0.65, 0.20, 1)
        fragmentShader: "shaders/lines.frag.qsb"
    }
    Label {                 // no graphics card: just the name
        visible: !Theme.gpu
        anchors.horizontalCenter: parent.horizontalCenter; y: root.wordY
        text: "h265er"; font.pixelSize: root.wordSize; font.weight: Theme.bold; color: Theme.faint
    }
}
