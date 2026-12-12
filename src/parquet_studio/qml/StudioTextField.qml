import QtQuick
import QtQuick.Controls

TextField {
    id: control
    leftPadding: 10
    rightPadding: 10
    color: control.enabled ? StudioPalette.ink : StudioPalette.disabledInk
    placeholderTextColor: StudioPalette.muted
    background: Rectangle {
        implicitHeight: 34
        radius: 7
        color: control.enabled ? StudioPalette.paper : StudioPalette.heading
        border.color: control.activeFocus ? StudioPalette.accent : StudioPalette.controlLine
    }
}
