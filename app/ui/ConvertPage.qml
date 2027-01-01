import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import Parts 1.0
import "."

Item {
    id: page
    property Item stage                          // what dialogs and menus blur
    property real over: 0                        // room the note takes above the dock
    readonly property real side: Math.max(Theme.margin, (width - 1160) / 2)
    readonly property real foot: App.folder ? dock.room : 0
    property bool showLog: false
    signal compare(string rel, Item from)
    function find() { list.positionViewAtBeginning(); list.headerItem.find() }

    // ---------------------------------------------------------- no folder yet
    Item {
        anchors.fill: parent
        visible: !App.folder
        Lines {
            id: lines
            anchors.fill: parent
            near: over.hovered
            to: over.point.position
        }
        HoverHandler { id: over }
        Item {
            id: invite
            anchors.horizontalCenter: parent.horizontalCenter
            y: Math.min(parent.height * 0.56, parent.height - height - 28)
            width: Math.max(420, words.implicitWidth + 64); height: words.implicitHeight + 56
            Glass {
                anchors.fill: parent; behind: lines; radius: 26; blur: 0.45
                tint: Theme.dark ? 0.50 : 0.58
                follow: [invite.x, invite.y]
                light: Qt.point(over.point.position.x - invite.x, over.point.position.y - invite.y)
                glow: over.hovered ? 1 : 0
                Behavior on glow { NumberAnimation { duration: Theme.slow } }
            }
            Column {
                id: words
                anchors.centerIn: parent
                spacing: 8
                Label { anchors.horizontalCenter: parent.horizontalCenter; text: "Drop a folder of videos"; font.pixelSize: Theme.large; font.weight: Theme.bold }
                Label { anchors.horizontalCenter: parent.horizontalCenter; text: "MP4 and MOV. Originals are never deleted."; color: Theme.soft }
                Item { width: 1; height: 8 }
                Btn { anchors.horizontalCenter: parent.horizontalCenter; kind: "main"; text: "Choose folder"; implicitHeight: 46; implicitWidth: 170; onClicked: App.pickFolder() }
                Row {
                    anchors.horizontalCenter: parent.horizontalCenter
                    visible: App.recent.length > 0
                    topPadding: 8
                    spacing: 6
                    Repeater {
                        model: App.recent.slice(0, 3)
                        Btn {
                            required property var modelData
                            text: modelData.name.length > 22 ? modelData.name.slice(0, 20) + "…" : modelData.name
                            tip: modelData.path
                            Accessible.name: "Open " + modelData.name + " again"
                            onClicked: App.openFolder(modelData.path)
                        }
                    }
                }
            }
        }
    }

    // ---------------------------------------------------------- a folder
    Item {
        id: body
        anchors.fill: parent
        visible: App.folder
        ListView {
            id: list
            anchors.fill: parent
            model: App.fileRows
            activeFocusOnTab: true
            boundsBehavior: Flickable.StopAtBounds
            topMargin: Theme.top + 22
            bottomMargin: dock.room + page.over + 14
            onCountChanged: if (App.job === "scan") positionViewAtBeginning()
            onContentYChanged: if (headerItem) headerItem.closeMenu()
            ScrollBar.vertical: Bar { list: list }
            Keys.onReturnPressed: if (currentItem && currentItem.picture) page.compare(currentItem.rel, currentItem)

            header: Column {
                id: head
                function find() { finder.start() }
                function closeMenu() { if (options.opened) options.close() }
                width: ListView.view.width
                leftPadding: page.side; rightPadding: page.side
                spacing: 4
                readonly property real inner: width - 2 * page.side
                RowLayout {
                    width: head.inner
                    spacing: 2
                    Label {
                        Layout.fillWidth: true
                        text: App.folderName
                        font.pixelSize: Theme.large; font.weight: Theme.bold
                        elide: Text.ElideMiddle
                        HoverHandler { id: nameHover }
                        ToolTip.visible: nameHover.hovered; ToolTip.text: App.folder; ToolTip.delay: 500
                    }
                    Btn { kind: "icon"; glyph: "folder"; tip: "Choose folder (Ctrl+O)"; enabled: !App.job; onClicked: App.pickFolder() }
                    Btn { kind: "icon"; glyph: "again"; tip: "Look again (F5)"; enabled: !App.job; onClicked: App.rescan() }
                    Btn {
                        id: optionsBtn
                        kind: "icon"; glyph: "options"; tip: options.opened ? "" : "Options"
                        onClicked: options.opened ? options.close() : options.open()
                        Pop {
                            id: options
                            behind: page.stage
                            contentItem: Column {
                                spacing: 12
                                Label { text: "Stop after"; font.weight: Theme.bold }
                                Segments {
                                    name: "Stop after"
                                    enabled: !App.job
                                    options: [[0, "Never"], [60, "1 h"], [180, "3 h"], [360, "6 h"]]
                                    value: App.minutes
                                    onChosen: v => App.minutes = v
                                }
                                Toggle { text: "Retry failed"; enabled: !App.job; checked: App.retry; onToggled: App.retry = checked }
                                Toggle { text: "Show log"; checked: page.showLog; onToggled: page.showLog = checked }
                            }
                        }
                    }
                }
                Label {
                    width: head.inner; elide: Text.ElideMiddle
                    text: App.job === "scan" ? "Looking at " + App.current : App.summary
                    color: Theme.soft
                }
                Item { width: 1; height: 12 }
                Strip {
                    id: strip
                    width: head.inner; height: 40
                    clips: App.clips
                    share: App.share
                    colours: ({ pending: Theme.block, working: Theme.action, verified: Theme.good, replaced: Theme.good,
                                failed: Theme.bad, attention: Theme.bad, skipped: Theme.faint, hevc: Theme.faint })
                    opacity: App.clips.length ? 1 : 0
                    Behavior on opacity { NumberAnimation { duration: Theme.slow } }
                    Accessible.role: Accessible.Graphic
                    Accessible.name: App.summary
                    MouseArea {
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
                RowLayout {
                    width: head.inner; height: 62
                    visible: App.clips.length > 0
                    Label {
                        Layout.fillWidth: true
                        text: list.count === App.clips.length ? (list.count === 1 ? "1 video" : list.count + " videos")
                            : list.count + " of " + App.clips.length + " videos"
                        font.weight: Theme.bold
                    }
                    Find { id: finder; onEdited: text => App.find(text) }
                }
                Connections { target: App; function onChanged() { if (!App.folder || App.job === "scan") finder.end() } }
            }

            delegate: Item {
                id: row
                required property int index
                required property string rel
                required property string size
                required property string status
                required property string word
                required property string detail
                required property bool picture
                width: ListView.view.width; height: 46
                Accessible.role: Accessible.ListItem
                Accessible.name: rel + ", " + word + ", " + detail
                Card {
                    id: card
                    x: page.side; width: parent.width - 2 * x; height: parent.height
                    first: row.index === 0; last: row.index === list.count - 1
                    lit: rowHover.hovered || (list.activeFocus && row.ListView.isCurrentItem)
                    HoverHandler { id: rowHover }
                    TapHandler { onTapped: { list.currentIndex = row.index; if (row.picture) page.compare(row.rel, row) } }
                    RowLayout {
                        anchors.fill: parent; anchors.leftMargin: 18; anchors.rightMargin: 18
                        spacing: 18
                        Label {
                            id: relName
                            Layout.preferredWidth: card.width * 0.34; text: row.rel; elide: Text.ElideMiddle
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

            footer: Column {                     // stands in for the list while the folder is read
                width: ListView.view.width
                visible: App.job === "scan"
                height: visible ? implicitHeight : 0
                topPadding: 62
                Repeater {
                    model: 7
                    Card {
                        required property int index
                        x: page.side; width: list.width - 2 * x; height: 46
                        first: index === 0; last: index === 6
                        Rectangle { x: 18; y: 16; width: 150 + (index * 67) % 140; height: 14; radius: 4; color: Theme.raised }
                        Rectangle { y: 16; anchors.right: parent.right; anchors.rightMargin: 18; width: 70; height: 14; radius: 4; color: Theme.raised }
                    }
                }
            }
        }
        Edge { foot: dock.room }
    }

    // ---------------------------------------------------------- GPU or CPU, and go
    Dock {
        id: dock
        behind: body
        side: page.side
        readonly property bool working: App.job === "test" || App.job === "convert"
        visible: App.folder && (working || page.showLog || App.waiting > 0 && App.job !== "scan")

        ScrollView {
            id: log
            visible: page.showLog
            width: parent.width; height: visible ? 150 : 0
            background: Rectangle { color: Theme.well; radius: Theme.radius }
            TextArea {
                id: lines2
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
                    if (lines2.length > 200000) lines2.clear()
                    lines2.append(text)
                }
            }
        }
        Item {
            y: log.visible ? log.height + 10 : 0
            width: parent.width; height: visible ? 50 : 0
            visible: dock.working || App.waiting > 0 && App.job !== "scan"
            Row {
                id: picks
                readonly property real each: (parent.width - run.idle - 2 * spacing) / 2
                spacing: Theme.gap
                height: parent.height
                visible: App.job !== "convert" && App.job !== "test"
                Repeater {
                    model: [["hevc_vaapi", "GPU", "Fast, bigger files"], ["libx265", "CPU", "Slow, smallest files"]]
                    AbstractButton {
                        id: pick
                        required property var modelData
                        readonly property var t: App.tests[modelData[0]]
                        readonly property bool on: App.encoder === modelData[0]
                        width: picks.each; height: picks.height
                        enabled: !App.job && t.state !== "bad"
                        focusPolicy: Qt.StrongFocus
                        hoverEnabled: true
                        leftPadding: 14; rightPadding: 12; topPadding: 0; bottomPadding: 0
                        Keys.onReturnPressed: click()
                        Accessible.role: Accessible.RadioButton
                        Accessible.name: modelData[1] + ", " + info.text
                        Accessible.checked: on
                        onClicked: App.encoder = modelData[0]
                        background: Rectangle {
                            radius: 12
                            color: pick.on ? Theme.lift : pick.hovered ? Theme.well : "transparent"
                            Behavior on color { ColorAnimation { duration: Theme.quick } }
                            Ring { radius: 15; on: pick.visualFocus }
                        }
                        contentItem: RowLayout {
                            spacing: 12
                            Rectangle {
                                width: 18; height: 18; radius: 9; color: "transparent"
                                border.width: pick.on ? 6 : 1.6
                                border.color: pick.t.state === "bad" ? Theme.line : pick.on ? (Theme.dark ? Theme.action : Theme.ring) : Theme.soft
                                Behavior on border.width { NumberAnimation { duration: Theme.quick } }
                            }
                            Column {
                                Layout.fillWidth: true
                                Label { text: pick.modelData[1]; font.weight: Theme.bold }
                                Label {
                                    id: info
                                    width: parent.width; elide: Text.ElideRight
                                    font.pixelSize: Theme.small
                                    color: pick.t.state === "bad" ? Theme.bad : Theme.soft
                                    text: pick.t.state === "bad" ? "Failed the test: " + pick.t.reason
                                        : pick.t.state === "ok" ? pick.t.time + ", about " + pick.t.size : pick.modelData[2]
                                    HoverHandler { id: infoHover }
                                    ToolTip.visible: infoHover.hovered && info.truncated; ToolTip.text: info.text
                                }
                            }
                        }
                    }
                }
            }
            Run {
                id: run
                anchors.fill: parent
                end: true
                running: dock.working
                can: !App.job && App.waiting > 0
                text: App.ready ? "Convert" : "Test"
                tip: App.ready ? "" : "Tries both on short pieces of your videos"
                onGo: App.ready ? App.convert() : App.test()
            }
        }
    }
}
