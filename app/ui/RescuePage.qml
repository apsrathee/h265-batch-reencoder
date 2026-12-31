import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import Parts 1.0
import "."

// One question per screen: which card, how, and then what came back.
Item {
    id: page
    onVisibleChanged: if (visible) { Rescue.look(); if (Rescue.step === 0) Rescue.lookInTrash() }
    Timer { interval: 3000; repeat: true; running: page.visible && Rescue.step === 0; onTriggered: Rescue.look() }

    component Title: Label { font.pixelSize: Theme.large; font.weight: Theme.bold; Layout.fillWidth: true; elide: Text.ElideRight }
    component Soft: Label { color: Theme.soft; wrapMode: Text.WordWrap }

    // ---------------------------------------------------------- 1. which card
    ColumnLayout {
        anchors.fill: parent
        visible: Rescue.step === 0
        spacing: 0
        Title { text: "Bring back deleted videos" }
        Soft {
            Layout.fillWidth: true; Layout.maximumWidth: 640; Layout.topMargin: 6
            text: "Stop using the card or drive right away: anything new on it can overwrite what you want back. h265er only reads it."
        }
        Rectangle {
            visible: Rescue.trash
            Layout.fillWidth: true; Layout.topMargin: 16
            implicitHeight: trashRow.implicitHeight + 20
            radius: Theme.radius; color: Theme.panel
            RowLayout {
                id: trashRow
                anchors.fill: parent; anchors.margins: 10; anchors.leftMargin: 16
                spacing: 16
                Label { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: Rescue.trash }
                Btn { text: "Open Trash"; onClicked: Rescue.openTrash() }
            }
        }
        Label { Layout.topMargin: 22; text: "Where were they?"; font.weight: Theme.bold }
        ListView {
            id: cards
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.topMargin: 8
            clip: true
            model: Rescue.cardRows
            activeFocusOnTab: true
            boundsBehavior: Flickable.StopAtBounds
            spacing: 4
            Keys.onReturnPressed: Rescue.pick(currentIndex)
            delegate: AbstractButton {
                id: row
                required property int index
                required property string name
                required property string labels
                required property string size
                required property string why
                required property string hint
                width: ListView.view.width; height: 60
                enabled: !why && !App.job
                opacity: enabled ? 1 : 0.5
                hoverEnabled: true
                focusPolicy: Qt.StrongFocus
                text: labels
                Accessible.name: labels + ", " + name + ", " + size + (hint ? ", " + hint : "")
                onClicked: Rescue.pick(index)
                background: Rectangle {
                    radius: Theme.radius
                    color: row.hovered ? Theme.raised : Theme.panel
                    Behavior on color { ColorAnimation { duration: Theme.quick } }
                    Ring { on: row.visualFocus || cards.activeFocus && row.ListView.isCurrentItem }
                }
                contentItem: RowLayout {
                    spacing: 16
                    Column {
                        Layout.fillWidth: true; Layout.leftMargin: 14
                        Label { width: parent.width; text: row.labels; font.weight: Theme.bold; elide: Text.ElideRight }
                        Label { width: parent.width; text: row.name; color: Theme.soft; font.pixelSize: Theme.small; elide: Text.ElideRight }
                    }
                    Label { text: row.hint; color: Theme.soft; font.pixelSize: Theme.small }
                    Label { Layout.rightMargin: 16; text: row.size }
                }
            }
            Soft { visible: cards.count === 0; width: parent.width; text: "No drive found. Plug the card in." }
        }
        Row {
            Layout.topMargin: 12
            spacing: Theme.gap
            Btn { text: "Open card image"; enabled: !App.job; onClicked: Rescue.pickImage() }
            Btn { text: "Earlier rescue"; enabled: !App.job; onClicked: Rescue.pickEarlier() }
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
        spacing: 24
        Label { Layout.preferredWidth: 170; Layout.alignment: Qt.AlignTop; topPadding: 9; text: parent.name; font.weight: Theme.bold }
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
    Flickable {
        anchors.fill: parent; anchors.bottomMargin: 62
        visible: Rescue.step === 1
        contentHeight: setup.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: setup.implicitHeight > parent.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff }
        ColumnLayout {
            id: setup
            width: parent.width - 14
            spacing: 20
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4
                Title { text: Rescue.sourceName }
                Soft { Layout.fillWidth: true; Layout.maximumWidth: 680; visible: text; text: Rescue.sourceNote }
            }
            Row2 {
                name: "Save to"
                value: Rescue.place; note: Rescue.placeNote; bad: Rescue.placeBad
                Btn { text: "Change"; Accessible.name: "Change where to save"; onClicked: Rescue.pickPlace() }
            }
            Row2 {
                name: "Sample clip"
                value: Rescue.camera ? Rescue.camera + " (" + Rescue.cameraKinds + ")" : "None"
                bad: Rescue.cameraNote !== ""
                note: Rescue.cameraNote || (Rescue.camera ? "Its kind of video comes first. Everything else is still found."
                    : "Optional. A healthy clip straight from the same camera helps with names and lost indexes.")
                Btn { visible: Rescue.camera && !Rescue.cameraNote && Rescue.cameras.indexOf(Rescue.camera) < 0; text: "Save camera"; onClicked: namer.open() }
                Btn {
                    id: savedBtn
                    visible: !Rescue.camera && Rescue.cameras.length > 0
                    text: "Saved"; Accessible.name: "Saved cameras"
                    onClicked: savedList.open()
                    Popup {
                        id: savedList
                        y: parent.height + 6; x: parent.width - width; padding: 8
                        background: Rectangle { radius: 12; color: Theme.panel; border.width: 1; border.color: Theme.line }
                        contentItem: Column {
                            spacing: 4
                            Repeater { model: Rescue.cameras; Btn { required property string modelData; text: modelData; onClicked: { savedList.close(); Rescue.useCamera(modelData) } } }
                        }
                    }
                }
                Btn { text: Rescue.camera ? "Remove" : "Choose"; Accessible.name: text + " sample clip"; onClicked: Rescue.camera ? Rescue.noCamera() : Rescue.pickSample() }
            }
            Row2 {
                name: "Converted copies"
                value: Rescue.converted || "None"
                note: "Optional. Where a video is damaged, its sound is taken from here, even if the picture in the copy is broken."
                Btn { text: Rescue.converted ? "Remove" : "Choose"; Accessible.name: text + " converted copies"; onClicked: Rescue.converted ? Rescue.noConverted() : Rescue.pickConverted() }
            }
            Row2 {
                name: "Also bring back"
                value: ""
                Toggle { text: "Photos and sound"; checked: Rescue.photos; onToggled: Rescue.photos = checked }
                Toggle { text: "What wasn't deleted"; checked: Rescue.everything; onToggled: Rescue.everything = checked }
            }
        }
    }
    RowLayout {
        visible: Rescue.step === 1
        anchors.bottom: parent.bottom; width: parent.width
        spacing: Theme.gap
        Run { Layout.fillWidth: true; can: !App.job && !Rescue.placeBad; text: "Start rescue"; onGo: Rescue.start() }
        Btn { text: "Back"; implicitHeight: 46; onClicked: Rescue.back() }
    }
    Popup {
        id: namer
        parent: Overlay.overlay; anchors.centerIn: parent
        modal: true; padding: 24
        Overlay.modal: Rectangle { color: Qt.hsla(Theme.hue, 0.6, 0.05, 0.6) }
        background: Rectangle { radius: 14; color: Theme.panel; border.width: 1; border.color: Theme.line }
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
                background: Rectangle { radius: Theme.radius; color: Theme.page; border.width: field.activeFocus ? 2 : 1; border.color: field.activeFocus ? Theme.ring : Theme.line }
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
    ColumnLayout {
        anchors.fill: parent
        visible: Rescue.step === 2
        spacing: 0
        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.gap
            Title { text: Rescue.title }
            Btn { visible: Rescue.finished && App.job === ""; text: "Open folder"; onClicked: Rescue.openFolder() }
            Btn { visible: App.job === ""; text: "New rescue"; onClicked: Rescue.back() }
        }
        Soft { Layout.fillWidth: true; Layout.topMargin: 4; text: Rescue.subtitle }

        CardMap {
            Layout.fillWidth: true; Layout.preferredHeight: 32; Layout.topMargin: 18
            read: Rescue.copied ? 1 : App.job === "rescue" ? App.progress : 0
            spots: Rescue.spots
            colours: ({ empty: Theme.panel, read: Theme.raised, same: Theme.good, good: Theme.good, rebuilt: Theme.soft,
                        partial: Theme.soft, unchecked: Theme.soft, damaged: Theme.bad, lost: Theme.bad })
            Accessible.role: Accessible.Graphic
            Accessible.name: "Where on the card the videos were"
        }

        ListView {
            id: list
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.topMargin: 14
            clip: true
            model: Rescue.foundRows
            activeFocusOnTab: true
            boundsBehavior: Flickable.StopAtBounds
            bottomMargin: 24
            ScrollBar.vertical: ScrollBar { policy: list.contentHeight > list.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff }
            section.property: "group"
            section.delegate: Label {
                required property string section
                visible: section; height: section ? 36 : 0
                text: section === "1" ? "Like your sample" : "Everything else"
                font.weight: Theme.bold
            }
            delegate: Item {
                id: clip
                required property string name
                required property string status
                required property string word
                required property string detail
                required property string facts
                required property var plays
                width: ListView.view.width - 14
                height: Math.max(52, texts.implicitHeight + 16)
                Accessible.role: Accessible.ListItem
                Accessible.name: name + ", " + word + ". " + detail
                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.raised }
                Label { id: state; y: 8; width: 92; text: clip.word; font.weight: Theme.bold; color: page.shade(clip.status) }
                Column {
                    id: texts
                    x: 104; y: 8; width: parent.width - x - (buttons.wide ? 0 : buttons.width + 16)
                    spacing: 2
                    Label { width: parent.width; text: clip.name + (clip.facts ? "   " + clip.facts : ""); elide: Text.ElideRight }
                    Label { width: parent.width; visible: text; text: clip.detail; color: Theme.soft; font.pixelSize: Theme.small; wrapMode: Text.WordWrap }
                    Item { visible: buttons.wide; width: 1; height: visible ? buttons.height + 6 : 0 }
                }
                Flow {
                    id: buttons
                    readonly property bool wide: clip.plays.length > 2
                    x: wide ? 104 : parent.width - width
                    y: wide ? clip.height - height - 9 : 7
                    width: wide ? parent.width - 104 : Math.min(implicitWidth, parent.width / 2)
                    spacing: 6
                    Repeater {
                        model: clip.plays
                        Btn {
                            required property var modelData
                            text: modelData.text; implicitHeight: 34
                            Accessible.name: text + ", " + clip.name
                            onClicked: Rescue.play(modelData.file)
                        }
                    }
                }
            }
        }

        // The next step, one at a time.
        Run {
            Layout.fillWidth: true; Layout.topMargin: 12
            visible: running
            running: App.job === "rescue" || App.job === "second" || App.job === "tidy"
        }
        Run {
            Layout.fillWidth: true; Layout.topMargin: 12
            visible: App.job === "" && !Rescue.finished
            text: "Go on"
            onGo: Rescue.goOn()
        }
        Run {
            Layout.fillWidth: true; Layout.topMargin: 12
            visible: App.job === "" && Rescue.finished && !Rescue.safeTwice && list.count > 0
            text: "Make a second copy"
            onGo: Rescue.pickSecond()
        }
        RowLayout {
            Layout.fillWidth: true; Layout.topMargin: 12
            visible: App.job === "" && Rescue.safeTwice && Rescue.leftover !== ""
            spacing: 16
            Toggle { text: "Clear the copy of the card (" + Rescue.leftover + ")"; checked: Rescue.clear; onToggled: Rescue.clear = checked }
            Soft { Layout.fillWidth: true; visible: Rescue.clear && Rescue.unheard; text: "Listen to the saved sound first: " + Rescue.unheard; elide: Text.ElideRight; wrapMode: Text.NoWrap }
            Item { Layout.fillWidth: true; visible: !(Rescue.clear && Rescue.unheard) }
            Hold { visible: Rescue.clear; enabled: !Rescue.unheard; text: "Hold to clear"; onConfirmed: Rescue.tidy() }
        }
    }
}
