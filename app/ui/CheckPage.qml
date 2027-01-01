import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

Item {
    id: page
    property real over: 0
    readonly property real side: Math.max(Theme.margin, (width - 1160) / 2)
    readonly property real foot: dock.room

    ListView {
        id: list
        anchors.fill: parent
        model: App.checkRows
        activeFocusOnTab: count > 0
        boundsBehavior: Flickable.StopAtBounds
        topMargin: Theme.top + 22
        bottomMargin: dock.room + page.over + 14
        ScrollBar.vertical: Bar { list: list }
        header: Column {
            width: ListView.view.width
            leftPadding: page.side; rightPadding: page.side
            spacing: 4
            Label { text: "Find damaged videos"; font.pixelSize: Theme.large; font.weight: Theme.bold }
            Label {
                width: Math.min(620, page.width - 2 * page.side)
                wrapMode: Text.WordWrap; lineHeight: 1.2
                color: Theme.soft
                text: "Plays every H.265 video in a folder and changes nothing. Without the original to compare, small damage can slip through."
            }
            Label {
                visible: App.checkFolder
                width: page.width - 2 * page.side; topPadding: 28; bottomPadding: 14
                elide: Text.ElideMiddle
                font.weight: Theme.bold
                text: App.checkSum || App.checkFolder
            }
        }
        delegate: Item {
            id: row
            required property int index
            required property string rel
            required property bool bad
            required property string detail
            width: ListView.view.width; height: 46
            Accessible.role: Accessible.ListItem
            Accessible.name: rel + ", " + (bad ? "damaged, " + detail : "fine")
            Card {
                id: card
                x: page.side; width: parent.width - 2 * x; height: parent.height
                first: row.index === 0; last: row.index === list.count - 1
                lit: hover.hovered || list.activeFocus && row.ListView.isCurrentItem
                HoverHandler { id: hover }
                RowLayout {
                    anchors.fill: parent; anchors.leftMargin: 18; anchors.rightMargin: 18
                    spacing: 18
                    Label { Layout.preferredWidth: card.width * 0.44; text: row.rel; elide: Text.ElideMiddle }
                    Label { Layout.preferredWidth: 80; text: row.bad ? "Damaged" : "Fine"; font.weight: Theme.bold; color: row.bad ? Theme.bad : Theme.good }
                    Label { id: why; Layout.fillWidth: true; text: row.detail; color: Theme.soft; elide: Text.ElideRight
                        HoverHandler { id: wh }
                        ToolTip.visible: wh.hovered && why.truncated; ToolTip.text: row.detail; ToolTip.delay: 400 }
                }
            }
        }
        Edge { parent: list; foot: dock.room }
    }
    Dock {
        id: dock
        behind: list
        side: page.side
        Toggle { x: 10; height: 46; visible: App.job !== "check"; text: "All formats, not only H.265"; checked: App.checkAll; enabled: !App.job; onToggled: App.checkAll = checked }
        Run {
            width: parent.width
            end: true
            running: App.job === "check"
            can: !App.job
            text: "Choose folder"
            onGo: App.pickCheck()
        }
    }
}
