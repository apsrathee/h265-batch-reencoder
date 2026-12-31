import QtQuick
import QtQuick.Shapes
import "."

Shape {
    id: root
    property string name
    property color color: Theme.text
    readonly property var paths: ({
        "folder": "M2 5 H7 L9 7 H16 V15 H2 Z",
        "find": "M8 3 A5 5 0 1 1 7.99 3 M11.8 11.8 L16 16",
        "options": "M2 5 H16 M2 13 H16 M6 3 V7 M12 11 V15",
        "again": "M15 9 A6 6 0 1 1 12.9 4.4 M13.5 1.5 V5 H10",
        "close": "M4 4 L14 14 M14 4 L4 14",
        "tick": "M3.5 9.5 L7.5 13.5 L14.5 5"
    })
    width: 18; height: 18
    preferredRendererType: Shape.CurveRenderer
    ShapePath {
        strokeColor: root.color; strokeWidth: 1.6; fillColor: "transparent"
        capStyle: ShapePath.RoundCap; joinStyle: ShapePath.RoundJoin
        PathSvg { path: root.paths[root.name] || "" }
    }
}
