pragma Singleton
import QtQuick

// Every shade of the surfaces and text is the same hue (petrol). Marigold is kept for the
// one action that moves you forward; green and red only ever mean good and bad.
QtObject {
    readonly property bool dark: App.theme ? App.theme !== "light" : Application.styleHints.colorScheme !== Qt.Light
    readonly property real hue: 195 / 360

    readonly property color page: dark ? Qt.hsla(hue, 0.48, 0.115, 1) : Qt.hsla(hue, 0.34, 0.93, 1)
    readonly property color panel: dark ? Qt.hsla(hue, 0.42, 0.165, 1) : Qt.hsla(hue, 0.60, 0.985, 1)
    readonly property color raised: dark ? Qt.hsla(hue, 0.38, 0.235, 1) : Qt.hsla(hue, 0.30, 0.865, 1)
    readonly property color line: dark ? Qt.hsla(hue, 0.30, 0.34, 1) : Qt.hsla(hue, 0.25, 0.74, 1)
    readonly property color text: dark ? Qt.hsla(hue, 0.35, 0.95, 1) : Qt.hsla(hue, 0.60, 0.12, 1)
    readonly property color soft: dark ? Qt.hsla(hue, 0.22, 0.73, 1) : Qt.hsla(hue, 0.30, 0.31, 1)
    readonly property color block: dark ? Qt.hsla(hue, 0.30, 0.38, 1) : Qt.hsla(hue, 0.28, 0.66, 1)

    readonly property color action: "#f8bf4b"
    readonly property color onAction: Qt.hsla(hue, 0.70, 0.09, 1)
    readonly property color good: dark ? "#6fd6a8" : "#17684a"
    readonly property color bad: dark ? "#ff9c86" : "#a93420"
    readonly property color ring: dark ? "#f8bf4b" : Qt.hsla(hue, 0.80, 0.24, 1)

    readonly property string font: "Archivo"
    readonly property int small: 14
    readonly property int body: 15
    readonly property int large: 28
    readonly property int bold: 600

    readonly property int gap: 8
    readonly property int margin: 28
    readonly property int radius: 8

    // One easing curve and two speeds. App.motion is 0 when animations are off in KDE.
    readonly property int quick: 140 * App.motion
    readonly property int slow: 260 * App.motion
    readonly property int ease: Easing.OutCubic

    function status(s) {
        if (s === "verified" || s === "replaced") return good
        if (s === "failed" || s === "attention") return bad
        return s === "working" ? text : soft
    }
}
