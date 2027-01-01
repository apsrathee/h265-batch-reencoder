import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import Parts 1.0
import "."

// One question per screen: which card, how, and then what came back.
Item {
    id: page
    property Item stage
    property real over: 0
    readonly property real side: Math.max(Theme.margin, (width - 1160) / 2)
    readonly property real foot: dock.room
    onVisibleChanged: if (visible) { Rescue.look(); if (Rescue.step === 0) Rescue.lookInTrash() }
    Timer { interval: 3000; repeat: true; running: page.visible && Rescue.step === 0; onTriggered: Rescue.look() }

    // Which of the three the dock looks through.
    readonly property Item body: Rescue.step === 0 ? cards : Rescue.step === 1 ? form : list
    component Soft: Label { color: Theme.soft; wrapMode: Text.WordWrap; lineHeight: 1.2 }

    // ---------------------------------------------------------- 1. which card
    ListView {
        id: cards
        anchors.fill: parent
        visible: Rescue.step === 0
        model: Rescue.cardRows
        activeFocusOnTab: true
        boundsBehavior: Flickable.StopAtBounds
        topMargin: Theme.top + 22
        bottomMargin: dock.room + page.over + 14
        ScrollBar.vertical: Bar { list: cards }
        Keys.onReturnPressed: Rescue.pick(currentIndex)
        header: Column {
            width: ListView.view.width
            leftPadding: page.side; rightPadding: page.side
            spacing: 4
            readonly property real inner: width - 2 * page.side
            Label { text: "Bring back deleted videos"; font.pixelSize: Theme.large; font.weight: Theme.bold }
            Soft {
                width: Math.min(640, parent.inner)
                text: "Stop using the card or drive right away: anything new on it can overwrite what you want back. h265er only reads it."
            }
            Item { width: 1; height: 18; visible: trash.visible }
            Rectangle {
                id: trash
                visible: Rescue.trash
                width: parent.inner; height: Math.max(58, trashText.implicitHeight + 24)
                radius: Theme.sheet; color: Theme.panel
                Label { id: trashText; x: 18; width: parent.width - trashBtn.width - 48; height: parent.height; wrapMode: Text.WordWrap; text: Rescue.trash }
                Btn { id: trashBtn; solid: true; anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter; text: "Open Trash"; onClicked: Rescue.openTrash() }
            }
            Label { topPadding: 24; bottomPadding: 12; text: "Where were they?"; font.weight: Theme.bold }
            Soft { visible: cards.count === 0; text: "No drive found. Plug the card in." }
        }
        delegate: AbstractButton {
            id: row
            required property int index
            required property string name
            required property string labels
            required property string size
            required property string why
            required property string hint
            width: ListView.view.width; height: 64
            leftPadding: page.side + 18; rightPadding: page.side + 18; topPadding: 0; bottomPadding: 0
            enabled: !why && !App.job
            hoverEnabled: true
            focusPolicy: Qt.StrongFocus
            text: labels
            Accessible.name: labels + ", " + name + ", " + size + (hint ? ", " + hint : "")
            onClicked: Rescue.pick(index)
            background: Item {
                Card {
                    x: page.side; width: parent.width - 2 * x; height: parent.height
                    first: row.index === 0; last: row.index === cards.count - 1
                    lit: row.hovered && row.enabled
                    Ring { anchors.margins: 4; radius: Theme.radius + 1; on: row.visualFocus || cards.activeFocus && row.ListView.isCurrentItem }
                }
            }
            contentItem: RowLayout {
                spacing: 16
                opacity: row.enabled ? 1 : 0.5
                Column {
                    Layout.fillWidth: true
                    Label { width: parent.width; text: row.labels; font.weight: Theme.bold; elide: Text.ElideRight }
                    Label { width: parent.width; text: row.name; color: Theme.soft; font.pixelSize: Theme.small; elide: Text.ElideRight }
                }
                Label { text: row.hint; color: Theme.soft; font.pixelSize: Theme.small }
                Label { text: row.size }
            }
        }
    }

    // ---------------------------------------------------------- 2. how
    component Row2: RowLayout {
        property string name
        property string value
        property string note
        property bool bad: false
        default property alias buttons: holder.data
        Layout.fillWidth: true
        Layout.leftMargin: 18; Layout.rightMargin: 12; Layout.topMargin: 14; Layout.bottomMargin: 14
        spacing: 24
        Label { Layout.preferredWidth: 150; Layout.alignment: Qt.AlignTop; topPadding: 9; text: parent.name; font.weight: Theme.bold }
        ColumnLayout {
            Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
            spacing: 2
            Label { Layout.fillWidth: true; topPadding: 9; text: parent.parent.value; elide: Text.ElideMiddle }
            Label {
                Layout.fillWidth: true; visible: text; wrapMode: Text.WordWrap
                text: parent.parent.note; color: parent.parent.bad ? Theme.bad : Theme.soft; font.pixelSize: Theme.small
            }
        }
        Row { id: holder; Layout.alignment: Qt.AlignTop; spacing: Theme.gap }
    }
    component Cut: Rectangle { Layout.fillWidth: true; Layout.leftMargin: 18; Layout.rightMargin: 18; implicitHeight: 1; color: Theme.hair }
    Flickable {
        id: form
        anchors.fill: parent
        visible: Rescue.step === 1
        contentHeight: setup.y + setup.height
        boundsBehavior: Flickable.StopAtBounds
        topMargin: Theme.top + 22
        bottomMargin: dock.room + page.over + 14
        ScrollBar.vertical: Bar { list: form }
        Column {
            id: about
            x: page.side; width: parent.width - 2 * x
            spacing: 4
            Label { width: parent.width; text: Rescue.sourceName; font.pixelSize: Theme.large; font.weight: Theme.bold; elide: Text.ElideRight }
            Soft { width: Math.min(680, parent.width); visible: text; text: Rescue.sourceNote }
        }
        Rectangle { anchors.fill: setup; radius: Theme.sheet; color: Theme.panel }
        ColumnLayout {
            id: setup
            x: page.side; y: about.height + 22; width: parent.width - 2 * x
            spacing: 0
            Row2 {
                name: "Save to"
                value: Rescue.place; note: Rescue.placeNote; bad: Rescue.placeBad
                Btn { solid: true; text: "Change"; Accessible.name: "Change where to save"; onClicked: Rescue.pickPlace() }
            }
            Cut {}
            Row2 {
                name: "Sample clip"
                value: Rescue.camera ? Rescue.camera + " (" + Rescue.cameraKinds + ")" : "None"
                bad: Rescue.cameraNote !== ""
                note: Rescue.cameraNote || (Rescue.camera ? "Its kind of video comes first. Everything else is still found."
                    : "Optional. A healthy clip straight from the same camera helps with names and lost indexes.")
                Btn { solid: true; visible: Rescue.camera && !Rescue.cameraNote && Rescue.cameras.indexOf(Rescue.camera) < 0; text: "Save camera"; onClicked: namer.open() }
                Btn {
                    id: savedBtn
                    solid: true
                    visible: !Rescue.camera && Rescue.cameras.length > 0
                    text: "Saved"; Accessible.name: "Saved cameras"
                    onClicked: savedList.open()
                    Pop {
                        id: savedList
                        behind: page.stage; padding: 10
                        contentItem: Column {
                            spacing: 4
                            Repeater { model: Rescue.cameras; Btn { required property string modelData; text: modelData; onClicked: { savedList.close(); Rescue.useCamera(modelData) } } }
                        }
                    }
                }
                Btn { solid: true; text: Rescue.camera ? "Remove" : "Choose"; Accessible.name: text + " sample clip"; onClicked: Rescue.camera ? Rescue.noCamera() : Rescue.pickSample() }
            }
            Cut {}
            Row2 {
                name: "Converted copies"
                value: Rescue.converted || "None"
                note: "Optional. Where a video is damaged, its sound is taken from here, even if the picture in the copy is broken."
                Btn { solid: true; text: Rescue.converted ? "Remove" : "Choose"; Accessible.name: text + " converted copies"; onClicked: Rescue.converted ? Rescue.noConverted() : Rescue.pickConverted() }
            }
            Cut {}
            Row2 {
                name: "Also bring back"
                value: ""
                Toggle { text: "Photos and sound"; checked: Rescue.photos; onToggled: Rescue.photos = checked }
                Item { width: 12; height: 1 }
                Toggle { text: "What wasn't deleted"; checked: Rescue.everything; onToggled: Rescue.everything = checked }
            }
        }
    }
    Sheet {
        id: namer
        behind: page.stage
        onOpened: { field.text = Rescue.camera; field.forceActiveFocus(); field.selectAll() }
        contentItem: Column {
            spacing: 16
            Label { text: "Name this camera"; font.pixelSize: Theme.large; font.weight: Theme.bold }
            TextField {
                id: field
                width: 320; height: 40
                color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.body
                maximumLength: 40
                Accessible.name: "Camera name"
                background: Rectangle { radius: Theme.radius; color: Theme.well; border.width: field.activeFocus ? 2 : 1; border.color: field.activeFocus ? Theme.ring : Theme.line }
                onAccepted: save.click()
            }
            Row {
                spacing: Theme.gap
                Btn { id: save; text: "Save"; enabled: field.text.trim(); onClicked: { Rescue.saveCamera(field.text); namer.close() } }
                Btn { text: "Cancel"; onClicked: namer.close() }
            }
        }
    }

    // ---------------------------------------------------------- 3. what came back
    function shade(s) {
        return s === "same" || s === "good" ? Theme.good : s === "lost" || s === "damaged" ? Theme.bad : Theme.text
    }
    ListView {
        id: list
        anchors.fill: parent
        visible: Rescue.step === 2
        model: Rescue.foundRows
        activeFocusOnTab: true
        boundsBehavior: Flickable.StopAtBounds
        topMargin: Theme.top + 22
        bottomMargin: dock.room + page.over + 14
        ScrollBar.vertical: Bar { list: list }
        header: Column {
            width: ListView.view.width
            leftPadding: page.side; rightPadding: page.side
            spacing: 4
            readonly property real inner: width - 2 * page.side
            RowLayout {
                width: parent.inner
                spacing: Theme.gap
                Label { Layout.fillWidth: true; text: Rescue.title; font.pixelSize: Theme.large; font.weight: Theme.bold; elide: Text.ElideRight }
                Btn { visible: Rescue.finished && App.job === ""; text: "Open folder"; onClicked: Rescue.openFolder() }
                Btn { visible: App.job === ""; text: "New rescue"; onClicked: Rescue.back() }
            }
            Soft { width: parent.inner; text: Rescue.subtitle }
            Item { width: 1; height: 18 }
            CardMap {
                width: parent.inner; height: 32
                read: Rescue.copied ? 1 : App.job === "rescue" ? App.progress : 0
                spots: Rescue.spots
                colours: ({ empty: Theme.faint, read: Theme.line, same: Theme.good, good: Theme.good, rebuilt: Theme.soft,
                            partial: Theme.soft, unchecked: Theme.soft, damaged: Theme.bad, lost: Theme.bad })
                Accessible.role: Accessible.Graphic
                Accessible.name: "Where on the card the videos were"
            }
            Item { width: 1; height: 18 }
        }
        section.property: "group"
        section.delegate: Label {
            required property string section
            x: page.side + 2
            visible: section; height: section ? 46 : 0
            text: section === "1" ? "Like your sample" : "Everything else"
            font.weight: Theme.bold
        }
        delegate: Item {
            id: clip
            required property int index
            required property string name
            required property string status
            required property string word
            required property string detail
            required property string facts
            required property var plays
            width: ListView.view.width
            height: Math.max(56, texts.implicitHeight + 22)
            Accessible.role: Accessible.ListItem
            Accessible.name: name + ", " + word + ". " + detail
            Card {
                x: page.side; width: parent.width - 2 * x; height: parent.height
                first: clip.index === 0 || clip.ListView.previousSection !== clip.ListView.section
                last: clip.index === list.count - 1 || clip.ListView.nextSection !== clip.ListView.section
                Label { x: 18; y: 11; width: 92; text: clip.word; font.weight: Theme.bold; color: page.shade(clip.status) }
                Column {
                    id: texts
                    x: 118; y: 11; width: parent.width - x - 18 - (buttons.wide ? 0 : buttons.width + 8)
                    spacing: 2
                    Label { width: parent.width; text: clip.name + (clip.facts ? "   " + clip.facts : ""); elide: Text.ElideRight }
                    Label { width: parent.width; visible: text; text: clip.detail; color: Theme.soft; font.pixelSize: Theme.small; wrapMode: Text.WordWrap }
                    Item { visible: buttons.wide; width: 1; height: visible ? buttons.height + 6 : 0 }
                }
                Flow {
                    id: buttons
                    readonly property bool wide: clip.plays.length > 2
                    x: wide ? 118 : parent.width - width - 12
                    y: wide ? clip.height - height - 11 : 11
                    width: wide ? parent.width - 136 : Math.min(implicitWidth, parent.width / 2)
                    spacing: 6
                    Repeater {
                        model: clip.plays
                        Btn {
                            required property var modelData
                            solid: true
                            text: modelData.text; implicitHeight: 34
                            Accessible.name: text + ", " + clip.name
                            onClicked: Rescue.play(modelData.file)
                        }
                    }
                }
            }
        }
    }

    Edge { foot: dock.room }

    // ---------------------------------------------------------- the next step, one at a time
    Dock {
        id: dock
        behind: page.body
        side: page.side
        readonly property bool working: App.job === "rescue" || App.job === "second" || App.job === "tidy"
        readonly property string next: Rescue.step === 0 ? "find" : Rescue.step === 1 ? "start" : working ? "work"
            : App.job !== "" ? "" : !Rescue.finished ? "go on"
            : !Rescue.safeTwice && list.count > 0 ? "second" : Rescue.safeTwice && Rescue.leftover !== "" ? "clear" : ""
        visible: next !== ""
        RowLayout {
            visible: dock.next === "find"
            width: parent.width; height: 46
            spacing: Theme.gap
            Label { Layout.fillWidth: true; Layout.leftMargin: 10; elide: Text.ElideRight; color: Theme.soft; text: "Have a copy of the card, or started before?" }
            Btn { text: "Open card image"; implicitHeight: 46; enabled: !App.job; onClicked: Rescue.pickImage() }
            Btn { text: "Earlier rescue"; implicitHeight: 46; enabled: !App.job; onClicked: Rescue.pickEarlier() }
        }
        Run { width: parent.width; end: true; visible: dock.next === "start"; can: !App.job && !Rescue.placeBad; text: "Start rescue"; onGo: Rescue.start() }
        Run { width: parent.width; visible: dock.next === "work"; running: dock.working }
        Run { width: parent.width; end: true; visible: dock.next === "go on"; text: "Go on"; onGo: Rescue.goOn() }
        Run { width: parent.width; end: true; visible: dock.next === "second"; text: "Make a second copy"; onGo: Rescue.pickSecond() }
        Label {
            visible: ["start", "go on", "second"].includes(dock.next)
            x: 10; width: parent.width - 260; height: 46; elide: Text.ElideRight; color: Theme.soft
            text: dock.next === "start" ? "The card is only read, never written to."
                : dock.next === "go on" ? "Carries on where it stopped." : "On another drive, so one failure can't take both."
        }
        RowLayout {
            visible: dock.next === "clear"
            width: parent.width; height: 46
            spacing: 16
            Toggle { Layout.leftMargin: 10; text: "Clear the copy of the card (" + Rescue.leftover + ")"; checked: Rescue.clear; onToggled: Rescue.clear = checked }
            Label { Layout.fillWidth: true; color: Theme.soft; elide: Text.ElideRight; text: Rescue.clear && Rescue.unheard ? "Listen to the saved sound first: " + Rescue.unheard : "" }
            Hold { visible: Rescue.clear; implicitHeight: 46; enabled: !Rescue.unheard; text: "Hold to clear"; onConfirmed: Rescue.tidy() }
        }
    }
}
