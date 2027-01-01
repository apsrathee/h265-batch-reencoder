import QtQuick
import QtQuick.Controls.Basic
import "."

// The scroll bar. It keeps clear of the glass at the top and bottom.
ScrollBar {
    id: root
    property Flickable list
    policy: list && list.contentHeight + list.topMargin + list.bottomMargin > list.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
    topPadding: list ? Math.max(0, list.topMargin) + 6 : 6
    bottomPadding: list ? Math.max(0, list.bottomMargin) + 2 : 2
    rightPadding: 5; leftPadding: 5
    implicitWidth: 16
    minimumSize: 0.08
    contentItem: Rectangle {
        implicitWidth: 6; radius: 3
        color: root.pressed ? Theme.action : root.hovered ? Theme.soft : Theme.line
        Behavior on color { ColorAnimation { duration: Theme.quick } }
    }
}
