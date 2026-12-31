import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

ApplicationWindow {
    id: win
    width: Math.min(1080, Screen.desktopAvailableWidth || 1080)
    height: Math.min(760, Screen.desktopAvailableHeight || 760)
    minimumWidth: 760; minimumHeight: 560
    visible: true
    title: App.folderName ? App.folderName + " - h265er" : "h265er"
    color: Theme.page
    palette.toolTipBase: Theme.raised
    palette.toolTipText: Theme.text

    onClosing: close => {
        if (App.job) { close.accepted = false; quit.open() }
    }
    Connections { target: App; function onShowPage(n) { tabs.current = n } }

    Shortcut { sequence: "Ctrl+1"; onActivated: tabs.current = 0 }
    Shortcut { sequence: "Ctrl+2"; onActivated: tabs.current = 1 }
    Shortcut { sequence: "Ctrl+3"; onActivated: tabs.current = 2 }
    Shortcut { sequence: "Ctrl+4"; onActivated: tabs.current = 3 }
    Shortcut { sequences: [StandardKey.Find]; enabled: App.folder !== ""; onActivated: { tabs.current = 0; convert.find() } }
    Shortcut { sequences: [StandardKey.Open]; enabled: !App.job; onActivated: App.pickFolder() }
    Shortcut { sequences: [StandardKey.Refresh]; enabled: !App.job; onActivated: App.rescan() }
    Shortcut { sequences: [StandardKey.Quit]; onActivated: win.close() }

    DropArea {
        anchors.fill: parent
        enabled: !App.job
        onDropped: drop => { if (drop.hasUrls) { tabs.current = 0; App.drop(drop.urls[0]) } }
        Rectangle {
            anchors.fill: parent; anchors.margins: 8; z: 10
            visible: parent.containsDrag
            color: Qt.alpha(Theme.page, 0.85); radius: 14
            border.width: 2; border.color: Theme.action
            Label { anchors.centerIn: parent; text: "Drop to open"; font.pixelSize: Theme.large; font.weight: Theme.bold }
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: Theme.margin
        anchors.topMargin: 20
        spacing: 24

        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.gap
            Tabs {
                id: tabs
                Layout.leftMargin: -4
                names: ["Convert", "Review", "Check", "Rescue"]
                badges: [0, App.reviewRows.count, 0, 0]
            }
            Item { Layout.fillWidth: true }
            Label {
                text: App.hot ? App.drive + ", too hot. Paused" : App.drive
                color: App.hot || App.drive === "Drive failing" ? Theme.bad : Theme.soft
                HoverHandler { id: driveHover }
                ToolTip.visible: driveHover.hovered && App.drive === "No drive temperature"
                ToolTip.text: "It can't pause for a hot drive. The README has a one-time setup."
            }
        }

        Item {
            Layout.fillWidth: true; Layout.fillHeight: true
            ConvertPage { id: convert; anchors.fill: parent; visible: tabs.current === 0; onCompare: (rel, from) => peek.show(rel, from) }
            ReviewPage { anchors.fill: parent; visible: tabs.current === 1 }
            CheckPage { anchors.fill: parent; visible: tabs.current === 2 }
            RescuePage { anchors.fill: parent; visible: tabs.current === 3 }
        }

        Rectangle {     // results and problems, in place, never in a pop-up
            Layout.fillWidth: true
            Layout.preferredHeight: Math.max(48, noteText.implicitHeight + 24)
            visible: App.note
            radius: Theme.radius
            color: Theme.panel
            Accessible.role: Accessible.AlertMessage
            Accessible.name: App.note
            RowLayout {
                anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 6
                spacing: 12
                Label {
                    id: noteText
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap; maximumLineCount: 4; elide: Text.ElideRight
                    text: App.note
                    color: App.noteKind === "bad" ? Theme.bad : App.noteKind === "good" ? Theme.good : Theme.text
                }
                Btn {
                    visible: App.noteAction && !(App.noteAction === "Review" && tabs.current === 1)
                    text: App.noteAction
                    onClicked: App.noteAction === "Review" ? tabs.current = 1 : App.noteAction === "Open" ? Rescue.openFolder() : App.openIn("old")
                }
                Btn { kind: "icon"; glyph: "close"; tip: "Close"; onClicked: App.dismiss() }
            }
        }
    }

    component Sheet: Popup {
        parent: Overlay.overlay
        modal: true
        padding: 24
        Overlay.modal: Rectangle { color: Qt.hsla(Theme.hue, 0.6, 0.05, 0.6) }
        background: Rectangle { radius: 14; color: Theme.panel; border.width: 1; border.color: Theme.line }
    }
    Sheet {
        id: peek
        property string rel
        function show(r, from) {
            rel = r
            transformOriginY = from.mapToItem(null, 0, 0).y
            open()
        }
        property real transformOriginY: 0
        transformOrigin: transformOriginY > win.height * 0.66 ? Popup.Bottom : transformOriginY < win.height * 0.4 ? Popup.Top : Popup.Center
        anchors.centerIn: parent
        width: Math.min(win.width - 60, 960); height: Math.min(win.height - 60, 660)
        enter: Transition { ParallelAnimation {
            NumberAnimation { property: "scale"; from: 0.94; to: 1; duration: Theme.quick; easing.type: Theme.ease }
            NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.quick } } }
        exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.quick } }
        contentItem: ColumnLayout {
            spacing: 14
            RowLayout {
                Label { Layout.fillWidth: true; text: peek.rel; font.weight: Theme.bold; elide: Text.ElideMiddle }
                Btn { kind: "icon"; glyph: "close"; tip: "Close"; onClicked: peek.close() }
            }
            Compare { Layout.fillWidth: true; Layout.fillHeight: true; source: peek.opened || peek.visible ? App.picture(peek.rel) : "" }
        }
    }
    Sheet {
        id: quit
        anchors.centerIn: parent
        contentItem: Column {
            spacing: 18
            Label { text: "Still working"; font.pixelSize: Theme.large; font.weight: Theme.bold }
            Label { text: App.quitText; color: Theme.soft }
            Row {
                spacing: Theme.gap
                Btn { text: "Keep going"; focus: true; onClicked: quit.close() }
                Btn { text: "Stop and quit"; onClicked: { quit.close(); App.stopAndQuit() } }
            }
        }
        // The job can finish while this is open.
        Connections { target: App; function onChanged() { if (!App.job) quit.close() } }
    }
}
