import QtQuick
import "."

// Hairlines that bend around the pointer, like tape under a finger.
Canvas {
    id: root
    property real px: width / 2
    property real py: height / 2
    property real pull: 0
    property bool near: false
    Behavior on pull { NumberAnimation { duration: 420 * App.motion; easing.type: Easing.OutCubic } }
    Behavior on px { NumberAnimation { duration: 180 * App.motion; easing.type: Easing.OutCubic } }
    Behavior on py { NumberAnimation { duration: 180 * App.motion; easing.type: Easing.OutCubic } }
    onNearChanged: pull = near && App.motion > 0 ? 1 : 0
    onPxChanged: requestPaint()
    onPyChanged: requestPaint()
    onPullChanged: requestPaint()
    onWidthChanged: requestPaint()
    onHeightChanged: requestPaint()
    Connections { target: Theme; function onDarkChanged() { root.requestPaint() } }
    onPaint: {
        const c = getContext("2d")
        c.reset()
        c.strokeStyle = Theme.line
        c.lineWidth = 1.2
        const gap = 18
        for (let y = gap; y < height; y += gap) {
            const push = (y - py) / 90
            const lift = pull * 26 * Math.sign(push || 1) * Math.exp(-push * push)
            c.beginPath()
            for (let x = 0; x <= width; x += 12) {
                const d = (x - px) / 110
                const yy = y + lift * Math.exp(-d * d)
                if (x === 0) c.moveTo(x, yy); else c.lineTo(x, yy)
            }
            c.stroke()
        }
    }
}
