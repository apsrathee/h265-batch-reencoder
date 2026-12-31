import QtQuick
import "."

Text {
    color: Theme.text
    font.family: Theme.font
    font.pixelSize: Theme.body
    font.features: { "tnum": 1 }
    textFormat: Text.PlainText      // file names are never treated as markup
    verticalAlignment: Text.AlignVCenter
}
