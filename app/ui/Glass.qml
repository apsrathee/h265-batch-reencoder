import QtQuick
import QtQuick.Effects
import "."

// A pane of frosted glass over `behind`. It may never be inside the item it looks through.
// Without a graphics card, or with the effect turned off, it is a plain solid pane.
Item {
    id: root
    property Item behind
    property real radius: Theme.round
    property real tint: Theme.tint
    property color colour: Theme.glass
    property real blur: 1                        // 0..1, how frosted
    property bool flat: false                    // no rim, no lens, no shadow: just frost
    property real shade: Theme.dark ? 0.50 : 0.15
    property real glow: 0                        // 0..1, a glint that follows the pointer
    property point light: Qt.point(0, 0)
    readonly property bool on: Theme.frosted && behind !== null && visible && width > 0 && height > 0
    readonly property int margin: flat ? 0 : 26
    // Set by whoever moves the glass in a way it can't see itself.
    property var follow

    function place() {
        if (!on) return
        const p = root.mapToItem(behind, 0, 0)
        catcher.sourceRect = Qt.rect(p.x, p.y, width, height)
    }
    onOnChanged: place()
    onXChanged: place()
    onYChanged: place()
    onWidthChanged: place()
    onHeightChanged: place()
    onFollowChanged: place()
    Connections { target: root.behind; function onWidthChanged() { root.place() } function onHeightChanged() { root.place() } }
    Component.onCompleted: place()

    Loader {
        id: catcher
        property rect sourceRect
        active: root.on
        anchors.fill: parent
        anchors.margins: -root.margin
        sourceComponent: Item {
            ShaderEffectSource {
                id: grab
                sourceItem: root.behind
                sourceRect: catcher.sourceRect
                // Half the pixels each way. After the blur nobody can tell, and it's four times cheaper.
                textureSize: Qt.size(Math.max(1, Math.ceil(root.width / 2)), Math.max(1, Math.ceil(root.height / 2)))
                width: root.width; height: root.height
                visible: false
            }
            MultiEffect {
                id: frost
                width: root.width; height: root.height
                source: grab
                autoPaddingEnabled: false
                blurEnabled: true
                blurMax: 32; blur: root.blur
                saturation: 0.25
                visible: false
                layer.enabled: true
                layer.smooth: true
            }
            ShaderEffect {
                anchors.fill: parent
                property var source: frost
                property size size: Qt.size(width, height)
                property real margin: root.margin
                property real radius: root.flat ? 0 : root.radius
                property real edge: root.flat ? 0 : Math.min(16, root.height / 3)
                property real bend: 20
                property real shade: root.flat ? 0 : root.shade
                property real shine: root.flat ? 0 : Theme.dark ? 0.26 : 0.40
                property color tint: Qt.alpha(root.colour, root.tint)
                property color shadow: Theme.shadow
                property color under: Theme.page
                property point light: Qt.point(root.light.x + root.margin, root.light.y + root.margin)
                property real glow: root.glow
                fragmentShader: "shaders/glass.frag.qsb"
            }
        }
    }
    Rectangle {
        anchors.fill: parent
        visible: !root.on
        radius: root.flat ? 0 : root.radius
        color: root.flat ? Qt.alpha(Theme.page, 0.7) : root.colour
        border.width: root.flat ? 0 : 1; border.color: Theme.line
    }
}
