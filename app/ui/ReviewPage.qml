import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

Item {
    id: page
    property real over: 0
    readonly property real side: Math.max(Theme.margin, (width - 1160) / 2)
    readonly property real foot: dock.room
    readonly property string rel: list.currentItem ? list.currentItem.rel : ""
    readonly property real listWidth: Math.round((width - 2 * side) * 0.40)

    Column {
        visible: App.reviewRows.count === 0
        x: page.side; y: Theme.top + 22
        spacing: 6
        Label { text: "Nothing to review yet"; font.pixelSize: Theme.large; font.weight: Theme.bold }
        Label { text: "Videos that pass the check show up here."; color: Theme.soft }
    }

    Item {
        id: body
        anchors.fill: parent
        visible: App.reviewRows.count > 0
        ListView {
            id: list
            x: page.side - 10; width: page.listWidth + 20; height: parent.height
            model: App.reviewRows
            activeFocusOnTab: true
            boundsBehavior: Flickable.StopAtBounds
            topMargin: Theme.top + 22
            bottomMargin: dock.room + page.over + 14
            // The model is rebuilt after a swap; keep something selected.
            onCountChanged: if (count && currentIndex < 0) currentIndex = 0
            Keys.onSpacePressed: App.tick(currentIndex)
            Keys.onReturnPressed: App.play(page.rel, true)
            ScrollBar.vertical: Bar { list: list; rightPadding: 1; leftPadding: 1; implicitWidth: 8 }
            header: Column {
                x: 10; width: page.listWidth
                spacing: 4
                Label { width: parent.width; elide: Text.ElideRight; text: "Saves " + (App.savings || "nothing"); font.pixelSize: Theme.large; font.weight: Theme.bold }
                Label { text: list.count === 1 ? "1 video passed the check" : list.count + " videos passed the check"; color: Theme.soft }
                Item { width: 1; height: 8 }
                Row {
                    x: 8
                    Tick { on: App.allTicked; Accessible.name: "Tick all"; enabled: !App.job; onClicked: App.tickAll() }
                    Label { height: 38; leftPadding: 6; text: "All"; font.weight: Theme.bold }
                }
                Item { width: 1; height: 0 }
            }
            delegate: Item {
                id: row
                required property int index
                required property string rel
                required property string before
                required property string after
                required property bool swapped
                required property bool ticked
                required property bool played
                readonly property bool now: ListView.isCurrentItem
                width: ListView.view.width; height: 60
                Accessible.role: Accessible.ListItem
                Accessible.name: rel + (swapped ? ", swapped" : "") + (ticked ? ", ticked" : "")
                Card {
                    x: 10; width: page.listWidth; height: parent.height
                    first: row.index === 0; last: row.index === list.count - 1
                    lit: row.now || rowHover.hovered
                    HoverHandler { id: rowHover }
                    TapHandler { onTapped: { list.currentIndex = row.index; list.forceActiveFocus() } }
                    Ring { anchors.margins: 4; radius: Theme.radius + 1; on: row.now && list.activeFocus }
                    RowLayout {
                        anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 18
                        spacing: 6
                        Tick { on: row.ticked; Accessible.name: "Tick " + row.rel; enabled: !App.job; focusPolicy: Qt.NoFocus; onClicked: { list.currentIndex = row.index; App.tick(row.index) } }
                        Column {
                            Layout.fillWidth: true
                            Label { width: parent.width; text: row.rel; elide: Text.ElideMiddle }
                            Label {
                                width: parent.width; elide: Text.ElideRight
                                font.pixelSize: Theme.small; color: Theme.soft
                                text: row.before + " to " + row.after + (row.swapped ? ", swapped" : row.played ? ", played" : "")
                            }
                        }
                    }
                }
            }
        }
        Item {
            id: right
            x: page.side + page.listWidth + 28
            y: Theme.top + 28; width: parent.width - x - page.side; height: parent.height - y - dock.room - page.over - 14
            Compare {
                id: compare
                width: parent.width
                height: Math.min(ready ? width * 9 / 16 + 46 : 30, right.height - buttons.height - 12)
                source: page.rel ? App.picture(page.rel) : ""
            }
            Row {
                id: buttons
                y: compare.height + 12
                spacing: Theme.gap
                Btn { text: "Play new"; enabled: page.rel; onClicked: App.play(page.rel, true) }
                Btn { text: "Play original"; enabled: page.rel; onClicked: App.play(page.rel, false) }
            }
        }
        Edge { foot: dock.room }
    }

    Dock {
        id: dock
        behind: body
        side: page.side
        visible: App.reviewRows.count > 0
        readonly property bool working: App.job === "swap" || App.job === "undo"
        RowLayout {
            width: parent.width; height: 46
            visible: !dock.working
            spacing: Theme.gap
            Label {
                Layout.fillWidth: true; Layout.leftMargin: 10
                elide: Text.ElideRight
                color: Theme.soft
                text: App.toSwap && App.unplayed ? "You haven't played " + App.unplayed + " of these yet"
                    : App.toSwap || App.toUndo ? "Swap moves originals to " + App.oldFolder + ". You can undo it."
                    : "Tick the videos you're happy with."
            }
            Btn { visible: App.toUndo > 0; implicitHeight: 46; text: "Undo " + App.toUndo; enabled: !App.job; onClicked: App.undo() }
            Hold { visible: App.toSwap > 0 || !App.toUndo; implicitHeight: 46; text: App.toSwap ? "Hold to swap " + App.toSwap : "Hold to swap"; enabled: App.toSwap > 0 && !App.job; onConfirmed: App.swap() }
        }
        Run { width: parent.width; visible: running; running: dock.working }
    }
}
