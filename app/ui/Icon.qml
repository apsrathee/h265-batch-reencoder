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
        "options": "M3.4 9 H3.6 M8.9 9 H9.1 M14.4 9 H14.6",
        "settings": "M2 5 H4.2 M8.2 5 H16 M6.2 3 A2 2 0 1 1 6.19 3 M2 13 H9.8 M13.8 13 H16 M11.8 11 A2 2 0 1 1 11.79 11",
        "again": "M15 9 A6 6 0 1 1 12.9 4.4 M13.5 1.5 V5 H10",
        "back": "M11 3.5 L5.5 9 L11 14.5",
        "close": "M4 4 L14 14 M14 4 L4 14",
        "out": "M7 4 H3 V15 H14 V11 M10 3 H15 V8 M15 3 L8 10",
        "tick": "M3.5 9.5 L7.5 13.5 L14.5 5"
    })
    width: 18; height: 18
    preferredRendererType: Shape.CurveRenderer
    ShapePath {
        strokeColor: root.color; strokeWidth: root.name === "options" ? 2.8 : 1.6; fillColor: "transparent"
        capStyle: ShapePath.RoundCap; joinStyle: ShapePath.RoundJoin
        PathSvg { path: root.paths[root.name] || "" }
    }
}
