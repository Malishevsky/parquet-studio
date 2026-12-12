import QtQuick
import QtQuick.Controls

ComboBox {
    id: control
    hoverEnabled: true
    leftPadding: 10
    HoverHandler { enabled: control.enabled; cursorShape: Qt.PointingHandCursor }
    background: Rectangle {
        implicitHeight: 34
        radius: 7
        color: !control.enabled ? StudioPalette.heading : control.hovered ? StudioPalette.hover : StudioPalette.paper
        border.color: control.visualFocus ? StudioPalette.accent
                     : control.hovered && control.enabled ? StudioPalette.hoverLine : StudioPalette.controlLine
        Behavior on color { ColorAnimation { duration: 120 } }
    }
}
