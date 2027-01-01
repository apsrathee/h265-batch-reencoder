pragma Singleton
import QtQuick

// Every shade of the surfaces and text is the same hue (petrol). Marigold is kept for the
// one action that moves you forward; green and red only ever mean good and bad.
QtObject {
    readonly property bool dark: App.theme ? App.theme !== "light" : Application.styleHints.colorScheme !== Qt.Light
    readonly property real hue: 195 / 360

    // Three depths: the page, the sheets that hold content, and what stands out on a sheet.
    readonly property color page: dark ? Qt.hsla(hue, 0.50, 0.085, 1) : Qt.hsla(hue, 0.30, 0.885, 1)
    readonly property color panel: dark ? Qt.hsla(hue, 0.42, 0.145, 1) : Qt.hsla(hue, 0.50, 0.975, 1)
    readonly property color raised: dark ? Qt.hsla(hue, 0.38, 0.220, 1) : Qt.hsla(hue, 0.30, 0.880, 1)
    readonly property color line: dark ? Qt.hsla(hue, 0.30, 0.33, 1) : Qt.hsla(hue, 0.25, 0.72, 1)
    readonly property color hair: dark ? Qt.hsla(hue, 0.35, 0.195, 1) : Qt.hsla(hue, 0.28, 0.895, 1)
    readonly property color text: dark ? Qt.hsla(hue, 0.35, 0.95, 1) : Qt.hsla(hue, 0.60, 0.12, 1)
    readonly property color soft: dark ? Qt.hsla(hue, 0.22, 0.73, 1) : Qt.hsla(hue, 0.30, 0.29, 1)
    readonly property color block: dark ? Qt.hsla(hue, 0.32, 0.42, 1) : Qt.hsla(hue, 0.30, 0.60, 1)
    readonly property color faint: dark ? Qt.hsla(hue, 0.34, 0.195, 1) : Qt.hsla(hue, 0.26, 0.80, 1)

    readonly property color action: "#f8bf4b"
    readonly property color onAction: Qt.hsla(hue, 0.70, 0.09, 1)
    readonly property color good: dark ? "#6fd6a8" : "#125c41"
    readonly property color bad: dark ? "#ff9c86" : "#9c2e1c"
    readonly property color ring: dark ? "#f8bf4b" : Qt.hsla(hue, 0.80, 0.24, 1)

    // Glass. Its tint is strong enough for text to pass 4.5 to 1 on anything that slides below.
    property bool gpu: false                     // Main sets this once Qt knows how it draws
    readonly property bool frosted: gpu && App.glass
    readonly property color glass: dark ? Qt.hsla(hue, 0.46, 0.135, 1) : Qt.hsla(hue, 0.55, 0.985, 1)
    readonly property real tint: dark ? 0.77 : 0.80
    readonly property color well: dark ? Qt.hsla(hue, 0.60, 0.03, 0.34) : Qt.hsla(hue, 0.45, 0.25, 0.10)
    readonly property color lift: dark ? Qt.hsla(hue, 0.45, 0.80, 0.16) : Qt.hsla(hue, 0.50, 1.0, 0.92)
    readonly property color shadow: Qt.hsla(hue, 0.70, 0.04, 1)

    readonly property string font: "Archivo"
    readonly property int small: 13
    readonly property int body: 15
    readonly property int large: 30
    readonly property int bold: 600

    readonly property int gap: 8
    readonly property int margin: 28             // sides of the content
    readonly property int inset: 16              // sides of whatever floats
    readonly property int bar: 58                // height of the top bar
    readonly property int top: bar + inset       // where content may start to be hidden
    readonly property int radius: 9              // controls; the glass around them is inset wider
    readonly property int sheet: 14              // sheets that hold content
    readonly property int round: 19              // floating glass

    // One easing curve and two speeds. App.motion is 0 when animations are off.
    readonly property int quick: 140 * App.motion
    readonly property int slow: 240 * App.motion
    readonly property int ease: Easing.OutCubic

    function status(s) {
        if (s === "verified" || s === "replaced") return good
        if (s === "failed" || s === "attention") return bad
        return s === "working" ? text : soft
    }
}
