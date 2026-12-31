import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

ColumnLayout {
    id: page
    spacing: 0
    Label { text: "Find damaged videos"; font.pixelSize: Theme.large; font.weight: Theme.bold }
    Label {
        Layout.fillWidth: true; Layout.maximumWidth: 620; Layout.topMargin: 6
        wrapMode: Text.WordWrap
        color: Theme.soft
        text: "Plays every H.265 video in a folder and changes nothing. Without the original to compare, small damage can slip through."
    }
    RowLayout {
        Layout.fillWidth: true
        Layout.topMargin: 20
        spacing: 24
        Run {
            Layout.fillWidth: true
            running: App.job === "check"
            can: !App.job
            text: "Choose folder"
            onGo: App.pickCheck()
        }
        Toggle { visible: App.job !== "check"; text: "All formats"; checked: App.checkAll; enabled: !App.job; onToggled: App.checkAll = checked }
    }
    Label {
        Layout.fillWidth: true; Layout.topMargin: 20
        visible: App.checkFolder
        elide: Text.ElideMiddle
        font.weight: Theme.bold
        text: App.checkSum || App.checkFolder
    }
    ListView {
        id: list
        Layout.fillWidth: true; Layout.fillHeight: true; Layout.topMargin: 8
        clip: true
        model: App.checkRows
        activeFocusOnTab: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: list.contentHeight > list.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff }
        delegate: RowLayout {
            required property string rel
            required property bool bad
            required property string detail
            width: ListView.view.width - 14; height: 40
            spacing: 16
            Label { Layout.preferredWidth: page.width * 0.5; text: rel; elide: Text.ElideMiddle }
            Label { Layout.preferredWidth: 90; text: bad ? "Damaged" : "Fine"; font.weight: Theme.bold; color: bad ? Theme.bad : Theme.good }
            Label { Layout.fillWidth: true; text: detail; color: Theme.soft; elide: Text.ElideRight }
        }
    }
}
