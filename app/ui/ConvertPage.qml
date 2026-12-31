import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import Parts 1.0
import "."

Item {
    id: page
    signal compare(string rel, Item from)
    function find() { finder.start() }

    // ---------------------------------------------------------- no folder yet
    Item {
        anchors.fill: parent
        visible: !App.folder
        Lines {
            anchors.fill: parent
            near: over.hovered
            px: over.hovered ? over.point.position.x : width / 2
            py: over.hovered ? over.point.position.y : height / 2
        }
        HoverHandler { id: over }
        Rectangle {
            anchors.fill: invite
            anchors.margins: -28; anchors.leftMargin: -Theme.margin
            color: Theme.page
        }
        Column {
            id: invite
            anchors.verticalCenter: parent.verticalCenter
            spacing: 18
            Label { text: "Drop a folder of videos"; font.pixelSize: Theme.large; font.weight: Theme.bold }
            Label { text: "MP4 and MOV. Originals are never deleted."; color: Theme.soft }
            Btn { kind: "main"; text: "Choose folder"; height: 46; onClicked: App.pickFolder() }
        }
    }

    // ---------------------------------------------------------- a folder
    ColumnLayout {
        anchors.fill: parent
        visible: App.folder
        spacing: 0

        RowLayout {
            Layout.fillWidth: true
            spacing: 4
            Label {
                Layout.fillWidth: true
                text: App.folderName
                font.pixelSize: Theme.large; font.weight: Theme.bold
                elide: Text.ElideMiddle
                HoverHandler { id: nameHover }
                ToolTip.visible: nameHover.hovered; ToolTip.text: App.folder; ToolTip.delay: 500
            }
            Find { id: finder; onEdited: text => App.find(text) }
            Btn { kind: "icon"; glyph: "folder"; tip: "Choose folder (Ctrl+O)"; enabled: !App.job; onClicked: App.pickFolder() }
            Btn { kind: "icon"; glyph: "again"; tip: "Look again (F5)"; enabled: !App.job; onClicked: App.rescan() }
            Btn {
                id: optionsBtn
                kind: "icon"; glyph: "options"; tip: options.opened ? "" : "Options"
                onClicked: options.opened ? options.close() : options.open()
                Popup {     // grows out of the button that opened it
                    id: options
                    y: parent.height + 6; x: parent.width - width
                    padding: 18
                    transformOrigin: Popup.TopRight
                    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
                    enter: Transition { ParallelAnimation {
                        NumberAnimation { property: "scale"; from: 0.85; to: 1; duration: Theme.quick; easing.type: Theme.ease }
                        NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.quick } } }
                    exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.quick } }
                    background: Item {
                        // shadow in the same hue as the page, not grey
                        Rectangle { anchors.fill: parent; anchors.margins: -5; anchors.topMargin: 0; radius: 16; color: Qt.hsla(Theme.hue, 0.7, 0.06, Theme.dark ? 0.35 : 0.10) }
                        Rectangle { anchors.fill: parent; radius: 12; color: Theme.panel; border.width: 1; border.color: Theme.line }
                    }
                    contentItem: Column {
                        spacing: 12
                        enabled: !App.job
                        Row {
                            spacing: 10
                            Label { text: "Stop after"; height: 34 }
                            Repeater {
                                model: [[0, "Never"], [60, "1 h"], [180, "3 h"], [360, "6 h"]]
                                AbstractButton {
                                    id: choice
                                    required property var modelData
                                    readonly property bool on: App.minutes === modelData[0]
                                    height: 34; width: t.implicitWidth + 20
                                    focusPolicy: Qt.StrongFocus
                                    Keys.onReturnPressed: click()
                                    Accessible.role: Accessible.RadioButton; Accessible.name: modelData[1]; Accessible.checked: on
                                    onClicked: App.minutes = modelData[0]
                                    background: Rectangle { radius: 6; color: choice.on ? Theme.action : choice.hovered ? Theme.raised : "transparent"; Ring { on: choice.visualFocus } }
                                    contentItem: Label { id: t; horizontalAlignment: Text.AlignHCenter; text: choice.modelData[1]; color: choice.on ? Theme.onAction : Theme.text; font.weight: choice.on ? Theme.bold : 400 }
                                }
                            }
                        }
                        Toggle { text: "Retry failed"; checked: App.retry; onToggled: App.retry = checked }
                        Toggle { text: "Show log"; checked: log.visible; onToggled: log.visible = checked }
                    }
                }
            }
        }
        Label {
            text: App.job === "scan" ? "Looking at " + App.current : App.summary
            Layout.fillWidth: true; Layout.topMargin: 2; elide: Text.ElideMiddle
            color: Theme.soft
        }

        Strip {
            id: strip
            Layout.fillWidth: true
            Layout.preferredHeight: 40
            Layout.topMargin: 20
            clips: App.clips
            share: App.share
            colours: ({ pending: Theme.block, working: Theme.action, verified: Theme.good, replaced: Theme.good,
                        failed: Theme.bad, attention: Theme.bad, skipped: Theme.raised, hevc: Theme.raised })
            opacity: App.clips.length ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: Theme.slow } }
            Accessible.role: Accessible.Graphic
            Accessible.name: App.summary
            MouseArea {
                id: strips
                property int n: -1
                anchors.fill: parent
                hoverEnabled: true
                onPositionChanged: mouse => n = strip.at(mouse.x)
                onExited: n = -1
                onClicked: { const r = n < 0 ? -1 : App.rowOf(App.clips[n].rel); if (r >= 0) { list.currentIndex = r; list.positionViewAtIndex(r, ListView.Center) } }
                ToolTip.visible: n >= 0 && n < App.clips.length
                ToolTip.text: n >= 0 && n < App.clips.length ? App.clips[n].rel : ""
            }
        }

        // ------------------------------------------------------ GPU or CPU
        Column {
            Layout.fillWidth: true
            Layout.topMargin: 16
            visible: App.waiting > 0 && App.job !== "scan" && App.job !== "convert"
            Repeater {
                model: [["hevc_vaapi", "GPU", "Fast, bigger files"], ["libx265", "CPU", "Slow, smallest files"]]
                AbstractButton {
                    id: pick
                    required property var modelData
                    readonly property var t: App.tests[modelData[0]]
                    readonly property bool on: App.encoder === modelData[0]
                    width: parent.width; height: 48
                    enabled: !App.job && t.state !== "bad"
                    focusPolicy: Qt.StrongFocus
                    hoverEnabled: true
                    Keys.onReturnPressed: click()
                    Accessible.role: Accessible.RadioButton
                    Accessible.name: modelData[1] + ", " + info.text
                    Accessible.checked: on
                    onClicked: App.encoder = modelData[0]
                    background: Item {
                        // Sticks out past the text, so the text keeps one left edge.
                        Rectangle { anchors.fill: parent; anchors.leftMargin: -12; anchors.rightMargin: -12; radius: Theme.radius; color: Theme.panel; opacity: pick.hovered || pick.on ? 1 : 0; Behavior on opacity { NumberAnimation { duration: Theme.quick } } }
                        Ring { anchors.leftMargin: -14; anchors.rightMargin: -14; anchors.topMargin: 0; anchors.bottomMargin: 0; on: pick.visualFocus }
                    }
                    contentItem: RowLayout {
                        spacing: 14
                        Rectangle {
                            width: 18; height: 18; radius: 9; color: "transparent"
                            border.width: pick.on ? 6 : 1.6
                            border.color: pick.t.state === "bad" ? Theme.line : pick.on ? Theme.action : Theme.soft
                            Behavior on border.width { NumberAnimation { duration: Theme.quick } }
                        }
                        Label { text: pick.modelData[1]; font.weight: Theme.bold; Layout.preferredWidth: 40 }
                        Label {
                            id: info
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                            color: pick.t.state === "bad" ? Theme.bad : Theme.soft
                            text: pick.t.state === "bad" ? "Failed the test: " + pick.t.reason
                                : pick.t.state === "ok" ? "Passed the test" : pick.modelData[2]
                            HoverHandler { id: infoHover }
                            ToolTip.visible: infoHover.hovered && info.truncated; ToolTip.text: info.text
                        }
                        Label { visible: pick.t.state === "ok"; text: pick.t.time; font.weight: Theme.bold; horizontalAlignment: Text.AlignRight; Layout.preferredWidth: 100 }
                        Label { visible: pick.t.state === "ok"; text: pick.t.size; font.weight: Theme.bold; horizontalAlignment: Text.AlignRight; Layout.preferredWidth: 90 }
                    }
                }
            }
        }

        Run {
            Layout.fillWidth: true
            Layout.topMargin: 16
            visible: App.waiting > 0 || ["test", "convert"].includes(App.job)
            running: App.job === "test" || App.job === "convert"
            can: !App.job && App.waiting > 0
            text: App.ready ? "Convert" : "Test"
            tip: App.ready ? "" : "Tries both on short pieces of your videos"
            onGo: App.ready ? App.convert() : App.test()
        }

        // ------------------------------------------------------ files
        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.topMargin: 20
            Layout.minimumHeight: 60

            Column {    // stands in for the list, then hands over to it
                anchors.fill: parent
                clip: true
                opacity: App.job === "scan" ? 1 : 0
                visible: opacity > 0
                Behavior on opacity { NumberAnimation { duration: Theme.slow } }
                Repeater {
                    model: 8
                    Item {
                        required property int index
                        width: parent.width; height: 44
                        Rectangle { y: 15; width: 150 + (index * 67) % 140; height: 14; radius: 4; color: Theme.panel }
                        Rectangle { y: 15; anchors.right: parent.right; width: 70; height: 14; radius: 4; color: Theme.panel }
                    }
                }
            }
            ListView {
                id: list
                anchors.fill: parent
                clip: false
                model: App.fileRows
                opacity: App.job === "scan" ? 0 : 1
                visible: opacity > 0
                Behavior on opacity { NumberAnimation { duration: Theme.slow } }
                activeFocusOnTab: true
                boundsBehavior: Flickable.StopAtBounds
                bottomMargin: 24
                ScrollBar.vertical: ScrollBar { policy: list.contentHeight > list.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff }
                Keys.onReturnPressed: if (currentItem && currentItem.picture) page.compare(currentItem.rel, currentItem)
                delegate: Item {
                    id: row
                    required property int index
                    required property string rel
                    required property string size
                    required property string status
                    required property string word
                    required property string detail
                    required property bool picture
                    width: ListView.view.width; height: 44
                    Accessible.role: Accessible.ListItem
                    Accessible.name: rel + ", " + word + ", " + detail
                    Rectangle {
                        anchors.fill: parent; anchors.leftMargin: -12; anchors.rightMargin: -12
                        radius: Theme.radius
                        color: Theme.panel
                        opacity: rowHover.hovered || (list.activeFocus && row.ListView.isCurrentItem) ? 1 : 0
                    }
                    HoverHandler { id: rowHover }
                    TapHandler { onTapped: { list.currentIndex = row.index; if (row.picture) page.compare(row.rel, row) } }
                    RowLayout {
                        anchors.fill: parent
                        anchors.rightMargin: 14
                        spacing: 16
                        Label {
                            id: relName
                            Layout.preferredWidth: row.width * 0.36; text: row.rel; elide: Text.ElideMiddle
                            HoverHandler { id: nh }
                            ToolTip.visible: nh.hovered && relName.truncated; ToolTip.text: row.rel; ToolTip.delay: 400
                        }
                        Label { text: row.size; color: Theme.soft; horizontalAlignment: Text.AlignRight; Layout.preferredWidth: 64 }
                        Label { text: row.word; font.weight: Theme.bold; color: Theme.status(row.status); Layout.preferredWidth: 76 }
                        Label {
                            id: why
                            Layout.fillWidth: true; text: row.detail; color: Theme.soft; elide: Text.ElideRight
                            HoverHandler { id: wh }
                            ToolTip.visible: wh.hovered && why.truncated; ToolTip.text: row.detail; ToolTip.delay: 400
                        }
                        Label { visible: row.picture && rowHover.hovered; text: "Compare"; font.weight: Theme.bold }
                    }
                }
            }
            Rectangle {     // rows scrolling up disappear under the header
                y: -20; width: parent.width + 24; x: -12; height: 20; color: Theme.page
            }
            Rule { anchors.bottom: parent.bottom; x: -12; width: parent.width + 10 }
        }

        ScrollView {
            id: log
            visible: false
            Layout.fillWidth: true
            Layout.preferredHeight: 130
            background: Rectangle { color: Theme.panel; radius: Theme.radius }
            TextArea {
                id: lines
                readOnly: true
                color: Theme.text
                font.family: "monospace"; font.pixelSize: 13
                font.features: { "zero": 1, "ss19": 1 }     // slashed zeros
                wrapMode: TextArea.WrapAnywhere
                textFormat: TextEdit.PlainText
                background: null
                Accessible.name: "Log"
            }
            Connections {
                target: App
                function onLogged(text) {
                    if (lines.length > 200000) lines.clear()
                    lines.append(text)
                }
            }
        }
    }
}
