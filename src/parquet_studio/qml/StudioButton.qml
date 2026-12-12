import QtQuick
import QtQuick.Controls

Button {
    id: control
    hoverEnabled: true
    leftPadding: 13
    rightPadding: 13
    topPadding: 7
    bottomPadding: 7
    font.weight: Font.DemiBold
    palette.buttonText: !enabled ? StudioPalette.disabledInk
                      : highlighted ? StudioPalette.accentText : StudioPalette.ink
    palette.highlightedText: StudioPalette.accentText

    HoverHandler {
        enabled: control.enabled
        cursorShape: Qt.PointingHandCursor
    }

    background: Rectangle {
        implicitHeight: 34
        radius: 7
        color: {
            if (!control.enabled) return StudioPalette.heading
            if (control.highlighted)
                return control.down ? StudioPalette.accentPressed : control.hovered ? StudioPalette.accentHover : StudioPalette.accent
            return control.down ? StudioPalette.pressed : control.hovered ? StudioPalette.hover : StudioPalette.paper
        }
        border.width: control.visualFocus ? 2 : 1
        border.color: control.visualFocus ? StudioPalette.ink
                     : control.highlighted && control.enabled ? StudioPalette.accent
                     : control.hovered && control.enabled ? StudioPalette.hoverLine : StudioPalette.controlLine
        Behavior on color { ColorAnimation { duration: 120 } }
    }
}
