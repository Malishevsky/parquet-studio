import QtQuick
import QtQuick.Controls

MenuItem {
    id: item
    hoverEnabled: true
    HoverHandler {
        enabled: item.enabled
        cursorShape: Qt.PointingHandCursor
    }
}
