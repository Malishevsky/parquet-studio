pragma Singleton
import QtQuick

QtObject {
    property bool dark: false

    readonly property color canvas: dark ? "#1a2028" : "#e8eef5"
    readonly property color panel: dark ? "#202935" : "#f4f8fc"
    readonly property color paper: dark ? "#25303d" : "#fcfdff"
    readonly property color alternate: dark ? "#222c38" : "#eef3f8"
    readonly property color heading: dark ? "#2b3848" : "#e3ebf3"
    readonly property color tableHeading: dark ? "#2d4056" : "#dbe6f1"
    readonly property color line: dark ? "#364657" : "#cbd8e6"
    readonly property color controlLine: dark ? "#4c6177" : "#a5b8cb"
    readonly property color hoverLine: dark ? "#7a95b2" : "#718fac"
    readonly property color ink: dark ? "#edf2f8" : "#1e2c3b"
    readonly property color muted: dark ? "#acbed1" : "#465d74"
    readonly property color disabledInk: dark ? "#97a9bc" : "#596f84"
    readonly property color hover: dark ? "#34465b" : "#e1ebf5"
    readonly property color pressed: dark ? "#405670" : "#d2e0ee"
    readonly property color selection: dark ? "#3c4a6c" : "#cbdff0"
    readonly property color accent: dark ? "#9eb8d4" : "#416385"
    readonly property color accentHover: dark ? "#b9cde3" : "#355673"
    readonly property color accentPressed: dark ? "#8ca8c5" : "#2b465e"
    readonly property color accentText: dark ? "#172735" : "#ffffff"
    readonly property color sectionTitle: dark ? "#b1bbed" : accent
    readonly property color warning: dark ? "#eda3a7" : "#8f3e43"
}
