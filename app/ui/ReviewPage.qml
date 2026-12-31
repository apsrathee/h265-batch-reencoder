import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

Item {
    id: page
    readonly property string rel: list.currentItem ? list.currentItem.rel : ""

    Column {
        visible: App.reviewRows.count === 0
        spacing: 10
        Label { text: "Nothing to review yet"; font.pixelSize: Theme.large; font.weight: Theme.bold }
        Label { text: "Videos that pass the check show up here."; color: Theme.soft }
    }

    ColumnLayout {
        anchors.fill: parent
        visible: App.reviewRows.count > 0
        spacing: 0
        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.gap
            Column {
                Layout.fillWidth: true
                spacing: 6
                Label { text: "Saves " + (App.savings || "nothing"); font.pixelSize: Theme.large; font.weight: Theme.bold }
                Label {
                    width: parent.width; elide: Text.ElideRight
                    color: Theme.soft
                    text: App.toSwap && App.unplayed ? "You haven't played " + App.unplayed + " of these yet"
                        : "Swap moves originals to " + App.oldFolder + ". You can undo it."
                }
            }
            Btn { visible: App.toUndo > 0; text: "Undo " + App.toUndo; enabled: !App.job; onClicked: App.undo() }
            Hold { visible: App.toSwap > 0 || !App.toUndo; text: App.toSwap ? "Hold to swap " + App.toSwap : "Hold to swap"; enabled: App.toSwap > 0 && !App.job; onConfirmed: App.swap() }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.topMargin: 20
            spacing: 28

            ColumnLayout {
                Layout.fillWidth: false
                Layout.preferredWidth: page.width * 0.36
                Layout.fillHeight: true
                spacing: 0
                RowLayout {
                    spacing: 4
                    Tick { on: App.allTicked; Accessible.name: "Tick all"; enabled: !App.job; onClicked: App.tickAll() }
                    Label { text: "All"; color: Theme.soft }
                }
                Item {
                    Layout.fillWidth: true; Layout.fillHeight: true
                    ListView {
                        id: list
                        anchors.fill: parent
                        clip: true
                        model: App.reviewRows
                        activeFocusOnTab: true
                        boundsBehavior: Flickable.StopAtBounds
                        bottomMargin: 24
                        // The model is rebuilt after a swap; keep something selected.
                        onCountChanged: if (count && currentIndex < 0) currentIndex = 0
                        Keys.onSpacePressed: App.tick(currentIndex)
                        Keys.onReturnPressed: App.play(page.rel, true)
                        ScrollBar.vertical: ScrollBar { policy: list.contentHeight > list.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff }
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
                            width: ListView.view.width; height: 58
                            Accessible.role: Accessible.ListItem
                            Accessible.name: rel + (swapped ? ", swapped" : "") + (ticked ? ", ticked" : "")
                            Rectangle {
                                anchors.fill: parent; anchors.margins: 1; radius: Theme.radius
                                color: Theme.panel
                                opacity: row.now ? 1 : rowHover.hovered ? 0.55 : 0
                                border.width: row.now && list.activeFocus ? 2 : 0; border.color: Theme.ring
                                Behavior on opacity { NumberAnimation { duration: Theme.quick } }
                            }
                            HoverHandler { id: rowHover }
                            TapHandler { onTapped: { list.currentIndex = row.index; list.forceActiveFocus() } }
                            RowLayout {
                                anchors.fill: parent; anchors.rightMargin: 18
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
                    Rule { anchors.bottom: parent.bottom; width: parent.width - 10 }
                }
            }
            Item {
                id: side
                Layout.fillWidth: true; Layout.fillHeight: true
                Compare {
                    id: compare
                    width: parent.width
                    height: Math.min(ready ? width * 9 / 16 + 46 : 30, side.height - buttons.height - 12)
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
        }
        Run {
            Layout.fillWidth: true; Layout.topMargin: 12
            visible: running
            running: App.job === "swap" || App.job === "undo"
        }
    }
}
