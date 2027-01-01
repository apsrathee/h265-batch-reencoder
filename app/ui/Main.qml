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

    // One level up inside the current page. The tabs are neighbours, not steps, so they don't count,
    // except Review, which is only ever about the folder that is open in Convert.
    readonly property string backTo: tabs.current === 0 ? (App.folder && !App.job ? "Back to the start" : "")
        : tabs.current === 1 ? "Back to Convert"
        : tabs.current === 2 ? (App.checkFolder && App.job !== "check" ? "Close these results" : "")
        : Rescue.step > 0 && !App.job ? "Back to the drives" : ""
    function back() {
        if (!backTo) return
        if (tabs.current === 0) App.closeFolder()
        else if (tabs.current === 1) tabs.current = 0
        else if (tabs.current === 2) App.closeCheck()
        else Rescue.back()
    }

    Shortcut { sequence: "Ctrl+1"; onActivated: tabs.current = 0 }
    Shortcut { sequence: "Ctrl+2"; onActivated: tabs.current = 1 }
    Shortcut { sequence: "Ctrl+3"; onActivated: tabs.current = 2 }
    Shortcut { sequence: "Ctrl+4"; onActivated: tabs.current = 3 }
    Shortcut { sequence: "Alt+Left"; onActivated: win.back() }
    Shortcut { sequence: "Ctrl+,"; onActivated: settings.open() }
    Shortcut { sequences: [StandardKey.Find]; enabled: App.folder !== ""; onActivated: { tabs.current = 0; convert.find() } }
    Shortcut { sequences: [StandardKey.Open]; enabled: !App.job; onActivated: { tabs.current = 0; App.pickFolder() } }
    Shortcut { sequences: [StandardKey.Refresh]; enabled: !App.job; onActivated: App.rescan() }
    Shortcut { sequences: [StandardKey.Quit]; onActivated: win.close() }

    Item {
        id: stage                                // everything but the dialogs, which blur it
        anchors.fill: parent

        Binding {
            target: Theme; property: "gpu"
            value: stage.GraphicsInfo.api !== GraphicsInfo.Software && stage.GraphicsInfo.api !== GraphicsInfo.Unknown
        }

        Item {
            id: scene                            // everything the bar and the note float over
            anchors.fill: parent
            Rectangle { anchors.fill: parent; color: Theme.page }
            ConvertPage { id: convert; anchors.fill: parent; visible: tabs.current === 0; stage: stage; over: note.room; onCompare: (rel, from) => peek.show(rel, from) }
            ReviewPage { id: review; anchors.fill: parent; visible: tabs.current === 1; over: note.room }
            CheckPage { id: check; anchors.fill: parent; visible: tabs.current === 2; over: note.room }
            RescuePage { id: rescue; anchors.fill: parent; visible: tabs.current === 3; stage: stage; over: note.room }
        }

        // -------------------------------------------------- the bar
        Item {
            id: bar
            x: Theme.inset; y: Theme.inset; width: parent.width - 2 * x; height: Theme.bar
            MouseArea { id: barMouse; anchors.fill: parent; hoverEnabled: true; onWheel: wheel => wheel.accepted = true }
            Glass { anchors.fill: parent; behind: scene; follow: bar.x; light: Qt.point(barMouse.mouseX, barMouse.mouseY); glow: barMouse.containsMouse ? 1 : 0; Behavior on glow { NumberAnimation { duration: Theme.slow } } }
            Row {
                id: brand
                x: 10; height: parent.height
                spacing: 6
                Btn {
                    anchors.verticalCenter: parent.verticalCenter
                    kind: "icon"; glyph: "back"; tip: win.backTo
                    Accessible.name: win.backTo || "Back"
                    // Nowhere to go back to: it makes room for the name.
                    visible: width > 1
                    width: win.backTo ? 38 : 0; clip: width < 38
                    enabled: win.backTo !== ""
                    opacity: win.backTo ? 1 : 0
                    Behavior on width { NumberAnimation { duration: Theme.slow; easing.type: Theme.ease } }
                    Behavior on opacity { NumberAnimation { duration: Theme.quick } }
                    onClicked: win.back()
                }
                Item { width: win.backTo ? 0 : 4; height: 1 }
                Logo { anchors.verticalCenter: parent.verticalCenter }
                Label { height: parent.height; leftPadding: 4; text: "h265er"; font.pixelSize: 19; font.weight: Theme.bold }
            }
            Tabs {
                id: tabs
                anchors.verticalCenter: parent.verticalCenter
                x: Math.round(Math.max(brand.x + brand.width + 16, (parent.width - width) / 2))
                names: ["Convert", "Review", "Check", "Rescue"]
                badges: [0, App.reviewRows.count, 0, 0]
            }
            Label {
                anchors.right: gear.left; anchors.rightMargin: 6
                width: Math.min(implicitWidth, gear.x - tabs.x - tabs.width - 20); height: parent.height
                elide: Text.ElideRight
                text: App.hot ? App.drive + ", too hot. Paused" : App.drive === "No drive temperature" ? "" : App.drive
                color: App.hot || App.drive === "Drive failing" ? Theme.bad : Theme.soft
            }
            Btn {
                id: gear
                anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter
                kind: "icon"; glyph: "settings"; tip: "Settings (Ctrl+,)"; Accessible.name: "Settings"
                onClicked: settings.open()
            }
        }

        // -------------------------------------------------- results and problems
        Item {
            id: note
            readonly property real foot: [convert, review, check, rescue][tabs.current].foot
            readonly property real room: visible ? height + 10 : 0
            visible: App.note
            anchors.horizontalCenter: parent.horizontalCenter
            y: parent.height - height - Math.max(foot, Theme.inset) - (foot ? 10 : 0)
            width: Math.min(parent.width - 2 * 18, Math.max(420, noteText.implicitWidth + noteButtons.width + 48))
            height: Math.max(54, noteText.contentHeight + 28)
            Accessible.role: Accessible.AlertMessage
            Accessible.name: App.note
            MouseArea { anchors.fill: parent; hoverEnabled: true }
            Glass { anchors.fill: parent; behind: scene; radius: 16; follow: [note.x, note.y] }
            Label {
                id: noteText
                x: 20; width: parent.width - noteButtons.width - 40; height: parent.height
                wrapMode: Text.Wrap; maximumLineCount: 4; elide: Text.ElideRight
                text: App.note
                font.weight: App.noteKind ? Theme.bold : 400
                color: App.noteKind === "bad" ? Theme.bad : App.noteKind === "good" ? Theme.good : Theme.text
            }
            Row {
                id: noteButtons
                anchors.right: parent.right; anchors.rightMargin: 8; anchors.verticalCenter: parent.verticalCenter
                spacing: 4
                Btn {
                    visible: App.noteAction && !(App.noteAction === "Review" && tabs.current === 1)
                    text: App.noteAction
                    onClicked: App.noteAction === "Review" ? tabs.current = 1 : App.noteAction === "Open" ? Rescue.openFolder() : App.openIn("old")
                }
                Btn { kind: "icon"; glyph: "close"; tip: "Close"; onClicked: App.dismiss() }
            }
        }
    }

    MouseArea { anchors.fill: parent; acceptedButtons: Qt.BackButton; onClicked: win.back() }

    DropArea {
        anchors.fill: parent
        enabled: !App.job
        onDropped: drop => { if (drop.hasUrls) { tabs.current = 0; App.drop(drop.urls[0]) } }
        Item {
            anchors.fill: parent
            opacity: parent.containsDrag ? 1 : 0
            visible: opacity > 0
            Behavior on opacity { NumberAnimation { duration: Theme.quick } }
            Glass { anchors.fill: parent; behind: stage; flat: true; colour: Theme.page; tint: 0.55 }
            Rectangle { anchors.fill: parent; anchors.margins: Theme.inset; color: "transparent"; radius: Theme.round; border.width: 2; border.color: Theme.action }
            Label { anchors.centerIn: parent; text: "Drop to open"; font.pixelSize: Theme.large; font.weight: Theme.bold }
        }
    }

    // ------------------------------------------------------ dialogs
    SettingsSheet { id: settings; behind: stage }
    Sheet {
        id: peek
        behind: stage
        property string rel
        function show(r, from) {
            rel = r
            transformOriginY = from.mapToItem(null, 0, 0).y
            open()
        }
        property real transformOriginY: 0
        transformOrigin: transformOriginY > win.height * 0.66 ? Popup.Bottom : transformOriginY < win.height * 0.4 ? Popup.Top : Popup.Center
        width: Math.min(win.width - 60, 960); height: Math.min(win.height - 60, 660)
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
        behind: stage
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
