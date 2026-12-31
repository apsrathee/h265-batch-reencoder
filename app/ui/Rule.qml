import QtQuick
import "."

// Fades a list out at its edge. The steps follow a curve, so there is no visible band.
Rectangle {
    property color to: Theme.page
    height: 36
    gradient: Gradient {
        GradientStop { position: 0.00; color: Qt.alpha(to, 0.00) }
        GradientStop { position: 0.19; color: Qt.alpha(to, 0.05) }
        GradientStop { position: 0.36; color: Qt.alpha(to, 0.18) }
        GradientStop { position: 0.53; color: Qt.alpha(to, 0.41) }
        GradientStop { position: 0.72; color: Qt.alpha(to, 0.72) }
        GradientStop { position: 1.00; color: Qt.alpha(to, 1.00) }
    }
}
