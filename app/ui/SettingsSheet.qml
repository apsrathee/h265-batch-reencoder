import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

Sheet {
    id: root
    width: Math.min(parent.width - 48, 520)

    component Line: RowLayout {
        property string name
        property string note
        default property alias control: holder.data
        Layout.fillWidth: true
        Layout.minimumHeight: 48
        spacing: 16
        Column {
            Layout.fillWidth: true
            Label { width: parent.width; text: parent.parent.name; font.weight: Theme.bold; elide: Text.ElideRight }
            Label { width: parent.width; visible: text; text: parent.parent.note; color: Theme.soft; font.pixelSize: Theme.small; wrapMode: Text.WordWrap }
        }
        Row { id: holder }
    }
    component Cut: Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line; opacity: 0.6 }
    component Key: Row {
        property string keys
        property string does
        spacing: 10
        Label { width: 72; text: parent.keys; color: Theme.text; font.weight: Theme.bold; font.pixelSize: Theme.small }
        Label { text: parent.does; color: Theme.soft; font.pixelSize: Theme.small }
    }

    contentItem: ColumnLayout {
        spacing: 10
        RowLayout {
            Label { Layout.fillWidth: true; text: "Settings"; font.pixelSize: Theme.large; font.weight: Theme.bold }
            Btn { kind: "icon"; glyph: "close"; tip: "Close"; Accessible.name: "Close settings"; onClicked: root.close() }
        }
        Line {
            name: "Appearance"
            note: App.themeLocked ? "Set by H265ER_THEME" : ""
            Segments {
                name: "Appearance"
                enabled: !App.themeLocked
                options: [["", "System"], ["light", "Light"], ["dark", "Dark"]]
                value: App.themeLocked ? App.theme : App.themeChoice
                onChosen: v => App.themeChoice = v
            }
        }
        Line {
            name: "Frosted glass"
            note: Theme.gpu ? "Turn it off on a slow graphics card." : "Needs a graphics card that Qt can use."
            Toggle { Accessible.name: "Frosted glass"; enabled: Theme.gpu; checked: App.glass; onToggled: App.glass = checked }
        }
        Line {
            name: "Animations"
            note: App.systemStill ? "Turned off in your desktop's settings." : ""
            Toggle { Accessible.name: "Animations"; enabled: !App.systemStill; checked: App.animate; onToggled: App.animate = checked }
        }
        Cut { Layout.topMargin: 6 }
        GridLayout {
            Layout.topMargin: 6; Layout.bottomMargin: 6
            columns: 2; columnSpacing: 40; rowSpacing: 6
            Key { keys: "Ctrl+O"; does: "Choose folder" }
            Key { keys: "Alt+Left"; does: "Back" }
            Key { keys: "Ctrl+F"; does: "Find a file" }
            Key { keys: "F5"; does: "Look again" }
            Key { keys: "Ctrl+1 to 4"; does: "Switch page" }
            Key { keys: "Ctrl+,"; does: "Settings" }
        }
        Cut {}
        RowLayout {
            Layout.topMargin: 8
            Layout.fillWidth: true
            spacing: 12
            Logo { implicitWidth: 46; implicitHeight: 35 }
            Column {
                Layout.fillWidth: true
                Label { text: "h265er " + App.version; font.weight: Theme.bold }
                Label { text: "Free, MIT license"; color: Theme.soft; font.pixelSize: Theme.small }
            }
        }
        Flow {
            Layout.fillWidth: true
            spacing: Theme.gap
            Btn { text: "Open on GitHub"; onClicked: App.openPage("") }
            Btn { text: "What's new"; onClicked: App.openPage("news") }
            Btn { text: "Report a problem"; onClicked: App.openPage("issues") }
        }
    }
}
