import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

ApplicationWindow {
    id: win
    visible: true
    width: 1440
    height: 900
    minimumWidth: 1050
    minimumHeight: 650
    title: "Parquet Studio " + appVersion
    color: StudioPalette.canvas
    palette.window: StudioPalette.panel
    palette.windowText: StudioPalette.ink
    palette.base: StudioPalette.paper
    palette.alternateBase: StudioPalette.alternate
    palette.text: StudioPalette.ink
    palette.button: StudioPalette.panel
    palette.buttonText: StudioPalette.ink
    palette.highlight: StudioPalette.accent
    palette.highlightedText: StudioPalette.accentText
    palette.mid: StudioPalette.line
    palette.placeholderText: StudioPalette.muted
    palette.toolTipBase: StudioPalette.panel
    palette.toolTipText: StudioPalette.ink
    palette.link: StudioPalette.accent
    palette.disabled.text: StudioPalette.disabledInk
    palette.disabled.windowText: StudioPalette.disabledInk
    palette.disabled.buttonText: StudioPalette.disabledInk
    property var filters: []
    property var activeQuery: ({search: "", search_column: "", filters: [], sort_column: "", descending: false, sort_metric: "", size: 100})
    property int selectedRow: -1
    property bool hasData: backend.datasetTitle !== ""
    property var schema: backend.columns
    property var sizes: ["25", "50", "100", "250", "500"]

    Binding {
        target: StudioPalette
        property: "dark"
        value: backend.theme === "dark"
    }

    function humanBytes(n) {
        if (n < 1024) return n + " B"
        let units = ["KiB", "MiB", "GiB", "TiB"]
        let i = -1
        do { n /= 1024; i++ } while (n >= 1024 && i < units.length - 1)
        return n.toFixed(1) + " " + units[i]
    }
    function columnAt(i) { return i >= 0 && i < schema.length ? schema[i] : null }
    function recordColumnWidth(column) {
        if (column === 0) return 116
        let field = columnAt(column - 1)
        if (!field) return 190
        if (field.kind === "number" || field.kind === "scalar") return 112
        if (field.name === "language" || field.name === "lang") return 120
        if (field.kind === "text") return 216
        return 175
    }
    function metricOptions(i) {
        let c = columnAt(i - 1)
        return c ? ["Auto"].concat(Array.from(c.metrics)) : ["Auto"]
    }
    function filterOptions(i) {
        let c = columnAt(i)
        if (!c) return []
        let choices = ["is null", "is not null"]
        if (c.searchable)
            choices = ["contains", "equals"].concat(choices)
        for (let metric of Array.from(c.metrics)) {
            choices.push(metric + " >=", metric + " <=", metric + " =", metric + " >", metric + " <")
        }
        return choices
    }
    function stopAudio() {
        if (audioLoader.item) {
            audioLoader.item.stop()
            audioLoader.item.source = ""
        }
    }
    function runQuery(page, useCurrentControls) {
        if (!hasData || backend.busy) return
        if (useCurrentControls) {
            activeQuery = {search: searchField.text, search_column: searchColumn.currentIndex > 0 ? searchColumn.currentText : "",
                filters: filters.slice(), sort_column: sortColumn.currentIndex > 0 ? sortColumn.currentText : "",
                descending: descending.checked, sort_metric: sortMetric.currentIndex > 0 ? sortMetric.currentText : "",
                size: Number(pageSize.currentText)}
        }
        let options = Object.assign({}, activeQuery, {page: page})
        backend.query(JSON.stringify(options))
    }
    function resetControls() {
        filters = []; searchField.text = ""; searchColumn.currentIndex = 0
        sortColumn.currentIndex = 0; sortMetric.currentIndex = 0; descending.checked = false
        pageSize.currentIndex = 2; selectedRow = -1
        activeQuery = {search:"", search_column:"", filters:[], sort_column:"", descending:false, sort_metric:"", size:100}
        stopAudio()
    }
    function reopen(entry) {
        historyDialog.close()
        if (entry.mode === "local") backend.openLocalPath(entry.path)
        else {
            let p = backend.profileById(entry.profileId)
            if (p.host) {
                backend.openRecentRemote(JSON.stringify(p), entry.path)
            } else {
                sshDialog.prepare({host: entry.host, name: entry.name}, entry.path)
            }
        }
    }

    FileDialog {
        id: fileDialog
        title: "Open dataset file"
        nameFilters: ["Supported datasets (*.parquet *.pq *.jsonl *.ndjson)", "All files (*)"]
        onAccepted: backend.openLocal(selectedFile)
    }
    FileDialog {
        id: audioSaveDialog
        property string columnName: ""
        title: "Save selected audio (leave extension empty to detect codec)"
        fileMode: FileDialog.SaveFile
        onAccepted: backend.downloadAudio(columnName, selectedFile)
    }
    FileDialog {
        id: recordSaveDialog
        property int rowIndex: -1
        title: "Save record as JSON or ZIP"
        fileMode: FileDialog.SaveFile
        nameFilters: ["Dataset records (*.json *.zip)", "All files (*)"]
        function download(row) {
            rowIndex = row
            selectedFile = backend.recordSaveLocation(row)
            open()
        }
        onAccepted: backend.downloadRecord(rowIndex, selectedFile)
    }
    Dialog {
        id: arrayDialog
        title: "Array viewer"
        anchors.centerIn: parent
        width: Math.min(1000, win.width - 80)
        height: Math.min(740, win.height - 80)
        modal: true
        standardButtons: Dialog.Close
        contentItem: ScrollView {
            clip: true
            TextArea { id: arrayText; readOnly: true; selectByMouse: true; textFormat: TextEdit.PlainText; wrapMode: TextEdit.NoWrap; font.family: "monospace"; font.pixelSize: 13 }
        }
    }
    Dialog {
        id: downloadDialog
        title: "Download saved"
        anchors.centerIn: parent
        width: Math.min(650, win.width - 80)
        modal: true
        standardButtons: Dialog.Ok
        contentItem: Label { id: downloadText; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere; padding: 14 }
    }
    FolderDialog { id: folderDialog; title: "Open dataset directory"; onAccepted: backend.openLocal(selectedFolder) }
    FileDialog {
        id: keyDialog
        title: "Choose SSH private key"
        onAccepted: {
            sshDialog.setKey(backend.localPath(selectedFile))
        }
    }

    Dialog {
        id: errorDialog
        title: "Operation failed"
        anchors.centerIn: parent
        width: Math.min(650, win.width - 80)
        modal: true
        standardButtons: Dialog.Ok
        contentItem: Label { id: errorText; wrapMode: Text.WrapAnywhere; textFormat: Text.PlainText; padding: 14 }
    }
    Dialog {
        id: trustDialog
        title: "Verify SSH host key"
        anchors.centerIn: parent
        width: 600
        modal: true
        closePolicy: Popup.NoAutoClose
        standardButtons: Dialog.Yes | Dialog.No
        onAccepted: backend.approveRequest(true)
        onRejected: backend.approveRequest(false)
        contentItem: Label { id: trustText; wrapMode: Text.WrapAnywhere; textFormat: Text.PlainText; padding: 16 }
    }
    Dialog {
        id: audioFolderDialog
        title: "Allow access to audio folder?"
        anchors.centerIn: parent
        width: Math.min(600, win.width - 80)
        modal: true
        closePolicy: Popup.NoAutoClose
        standardButtons: Dialog.Yes | Dialog.No
        onAccepted: backend.approveRequest(true)
        onRejected: backend.approveRequest(false)
        contentItem: Label { id: audioFolderText; wrapMode: Text.WrapAnywhere; textFormat: Text.PlainText; padding: 16 }
    }
    Dialog {
        id: historyDialog
        title: "Recent datasets"
        anchors.centerIn: parent
        width: Math.min(850, win.width - 80)
        height: 520
        modal: true
        standardButtons: Dialog.Close
        contentItem: ColumnLayout {
            RowLayout {
                Label { text: backend.history.length + " recent datasets"; Layout.fillWidth: true }
                StudioButton { text: "Clear history"; enabled: !backend.busy && backend.history.length > 0; onClicked: backend.clearHistory() }
            }
            ListView {
                Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 4
                model: backend.history
                ScrollBar.vertical: ScrollBar {}
                delegate: ItemDelegate {
                    required property var modelData
                    width: ListView.view.width
                    height: 62
                    enabled: !backend.busy
                    HoverHandler { enabled: parent.enabled; cursorShape: Qt.PointingHandCursor }
                    contentItem: ColumnLayout {
                        Label { Layout.fillWidth: true; elide: Text.ElideMiddle; textFormat: Text.PlainText; text: (modelData.mode === "ssh" ? "SSH  " + modelData.host + ":" : "LOCAL  ") + modelData.path }
                        Label { color: StudioPalette.muted; text: modelData.opened; font.pixelSize: 11 }
                    }
                    onClicked: win.reopen(modelData)
                }
            }
        }
    }

    Dialog {
        id: sshDialog
        title: "Open dataset over SSH / SFTP"
        width: Math.min(940, win.width - 60)
        height: Math.min(760, win.height - 60)
        anchors.centerIn: parent
        modal: true
        closePolicy: backend.busy ? Popup.NoAutoClose : Popup.CloseOnEscape
        property string profileId: ""
        property string profileAlias: ""
        property string credentialsHint: ""
        function setKey(path) { keyField.text = path }
        function profile() { return {id:profileId, alias:profileAlias, name:profileName.text, host:hostField.text, port:portField.text, user:userField.text, key:keyField.text, path:pathField.text} }
        function loadProfile(p, path) {
            profileId = p.id || ""; profileAlias = p.alias || ""
            profileName.text = p.name || ""; hostField.text = p.host || ""
            portField.text = String(p.port || 22); userField.text = p.user || ""
            keyField.text = p.key || ""; passField.text = ""
            credentialsHint = ""
            backend.resetRemoteBrowser()
            pathField.text = path || p.path || "."; remoteSearch.text = ""
        }
        function syncProfile() {
            let index = Array.from(backend.profiles).findIndex(function(p) {
                return profileId ? p.id === profileId : profileAlias !== "" && p.alias === profileAlias
            })
            profileCombo.currentIndex = index + 1
        }
        function prepare(p, path, hint) {
            loadProfile(p || {}, path || "")
            credentialsHint = hint || ""
            syncProfile()
            open()
            if (credentialsHint) passField.forceActiveFocus()
        }
        function browse(path) {
            backend.browseRemote(JSON.stringify(profile()), passField.text, path)
        }
        function openPath(path) {
            backend.openRemote(JSON.stringify(profile()), passField.text, path)
        }
        onClosed: passField.text = ""
        contentItem: ColumnLayout {
            spacing: 10
            RowLayout {
                Layout.fillWidth: true
                Label { text: "Connections" }
                StudioComboBox {
                    id: profileCombo
                    Layout.fillWidth: true
                    model: ["+ New connection"].concat(Array.from(backend.profiles).map(function(p) { return p.name + "  (" + p.host + ")" }))
                    enabled: !backend.busy
                    onModelChanged: sshDialog.syncProfile()
                    onActivated: function(index) { sshDialog.loadProfile(index > 0 ? backend.profiles[index - 1] : {}, "") }
                }
                StudioButton {
                    text: "Save profile"; enabled: !backend.busy && hostField.text.trim().length > 0
                    onClicked: {
                        let p = backend.saveProfile(JSON.stringify(sshDialog.profile()))
                        if (p.id) { sshDialog.profileId = p.id; sshDialog.syncProfile() }
                    }
                }
                StudioButton {
                    text: "Remove"; enabled: !backend.busy && sshDialog.profileId !== ""
                    onClicked: { backend.deleteProfile(sshDialog.profileId); profileCombo.currentIndex = 0; sshDialog.loadProfile({}, "") }
                }
                StudioButton {
                    text: "Import OpenSSH profiles"
                    enabled: !backend.busy
                    onClicked: backend.loadSSHProfiles()
                }
            }
            Label {
                Layout.fillWidth: true
                text: backend.sshProfileStatus
                visible: text !== ""
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: StudioPalette.muted
            }
            Label {
                Layout.fillWidth: true
                text: sshDialog.credentialsHint
                visible: text !== ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: StudioPalette.warning
            }
            GridLayout {
                Layout.fillWidth: true; columns: 4; columnSpacing: 10; rowSpacing: 6
                enabled: !backend.busy
                Label { text: "Name" }
                StudioTextField { id: profileName; placeholderText: "Training server"; Layout.fillWidth: true }
                Label { text: "Host" }
                StudioTextField { id: hostField; placeholderText: "gpu.example.org"; Layout.fillWidth: true }
                Label { text: "User" }
                StudioTextField { id: userField; placeholderText: "Default SSH user"; Layout.fillWidth: true }
                Label { text: "Port" }
                StudioTextField { id: portField; text: "22"; validator: IntValidator { bottom: 1; top: 65535 }
                    Layout.fillWidth: true }
                Label { text: "Private key" }
                RowLayout { Layout.fillWidth: true; StudioTextField { id: keyField; placeholderText: "Optional (agent / default keys)"; Layout.fillWidth: true }
                    StudioButton { text: "..."; onClicked: keyDialog.open() } }
                Label { text: "Password / passphrase" }
                StudioTextField { id: passField; echoMode: TextInput.Password; placeholderText: "Session only"; Layout.fillWidth: true }
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: StudioPalette.line }
            RowLayout {
                Layout.fillWidth: true
                StudioButton { text: "Up"; enabled: !backend.busy; onClicked: sshDialog.browse(backend.remoteParent) }
                StudioTextField { id: pathField; Layout.fillWidth: true; placeholderText: "Remote file or directory"; enabled: !backend.busy; onAccepted: sshDialog.browse(text) }
                StudioButton { text: "Browse"; enabled: !backend.busy && hostField.text.trim().length > 0; onClicked: sshDialog.browse(pathField.text) }
            }
            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: StudioPalette.muted
                text: "Parquet is read over SFTP as needed. JSONL is downloaded to a temporary local cache."
            }
            RowLayout {
                Layout.fillWidth: true
                StudioTextField { id: remoteSearch; Layout.fillWidth: true; placeholderText: "Filter files and folders by name" }
                CheckBox { id: showAllFiles; text: "Show all files" }
            }
            ListView {
                id: remoteList
                Layout.fillWidth: true; Layout.fillHeight: true; clip: true
                model: {
                    let search = remoteSearch.text.toLowerCase()
                    return Array.from(backend.remoteEntries).filter(function(entry) {
                        return (showAllFiles.checked || entry.directory || entry.format)
                            && entry.name.toLowerCase().includes(search)
                    })
                }
                ScrollBar.vertical: ScrollBar {}
                delegate: ItemDelegate {
                    id: remoteEntry
                    required property var modelData
                    width: ListView.view.width; height: 38; enabled: !backend.busy
                    HoverHandler { enabled: remoteEntry.enabled; cursorShape: Qt.PointingHandCursor }
                    highlighted: pathField.text === modelData.path
                    function activate() {
                        if (modelData.directory || (modelData.link && !modelData.format)) sshDialog.browse(modelData.path)
                        else if (modelData.format) sshDialog.openPath(modelData.path)
                    }
                    contentItem: RowLayout {
                        Label {
                            text: modelData.directory ? "DIR" : modelData.link ? "LINK" : modelData.format === "jsonl" ? "JSONL" : modelData.format ? "PQ" : "FILE"
                            font.pixelSize: 11; color: modelData.directory ? StudioPalette.warning : StudioPalette.accent; Layout.preferredWidth: 40
                        }
                        Label { Layout.fillWidth: true; text: modelData.name; textFormat: Text.PlainText; elide: Text.ElideMiddle }
                        Label { text: modelData.directory ? "" : win.humanBytes(modelData.size); color: StudioPalette.muted }
                        StudioButton {
                            visible: modelData.directory || modelData.link || !!modelData.format
                            text: modelData.directory || !modelData.format ? "Browse" : "Open"
                            onClicked: remoteEntry.activate()
                        }
                    }
                    onClicked: pathField.text = modelData.path
                    onDoubleClicked: activate()
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Label {
                    text: backend.status; Layout.fillWidth: true; wrapMode: Text.Wrap
                    textFormat: Text.PlainText; visible: backend.busy
                }
                BusyIndicator { running: backend.busy; visible: running; Layout.preferredWidth: 25; Layout.preferredHeight: 25 }
                ProgressBar { visible: backend.busy && backend.progress >= 0; value: Math.max(0, backend.progress); Layout.preferredWidth: 135 }
                StudioButton { text: backend.busy ? "Cancel" : "Close"; onClicked: { if (backend.busy) backend.cancel(); else sshDialog.close() } }
                StudioButton { text: "Open selected file / directory"; highlighted: true; enabled: !backend.busy && hostField.text.trim().length > 0 && pathField.text.trim().length > 0; onClicked: sshDialog.openPath(pathField.text) }
            }
        }
    }

    Loader {
        id: audioLoader
        property url pendingSource
        onLoaded: {
            item.volume = Qt.binding(function() { return volumeSlider.value })
            item.playFile(pendingSource)
        }
        onStatusChanged: {
            if (status === Loader.Error) {
                errorText.text = "Could not load the audio player."
                errorDialog.open()
            }
        }
    }
    Connections {
        target: audioLoader.item
        function onPlaybackFailed(message) { errorText.text = "Audio playback: " + message; errorDialog.open() }
    }
    Connections {
        target: backend
        function onErrorOccurred(message) { errorText.text = message; errorDialog.open() }
        function onHostApprovalRequested(message) { trustText.text = message; trustDialog.open() }
        function onAudioFolderApprovalRequested(path) {
            audioFolderText.text = "This audio file is outside the dataset folder. Allow reading audio from this folder while the dataset is open?\n\n" + path
            audioFolderDialog.open()
        }
        function onRemoteCredentialsRequired(profile, path, message) {
            sshDialog.prepare(profile, path, "Enter a password or select a key to open this file. " + message)
        }
        function onDatasetOpened() { sshDialog.close(); win.resetControls(); table.contentX = 0; table.contentY = 0 }
        function onRemoteChanged() { if (sshDialog.opened && backend.remoteEntries.length >= 0) pathField.text = backend.remotePath }
        function onDetailsChanged() { if (backend.details.length === 0) { win.selectedRow = -1; win.stopAudio() } }
        function onAudioReady(url) {
            if (audioLoader.item) {
                audioLoader.item.playFile(url)
            } else {
                audioLoader.pendingSource = url
                audioLoader.source = "AudioPlayback.qml"
            }
        }
        function onValueReady(title, text) { arrayDialog.title = title; arrayText.text = text; arrayDialog.open() }
        function onDownloadReady(path, note) {
            downloadText.text = note ? path + "\n\n" + note : path
            downloadDialog.open()
        }
    }

    header: ToolBar {
        implicitHeight: 62
        background: Rectangle { color: StudioPalette.panel; border.color: StudioPalette.line }
        RowLayout {
            anchors.fill: parent; anchors.leftMargin: 15; anchors.rightMargin: 15; spacing: 10
            Image {
                source: "../assets/parquet-studio.png"
                Layout.preferredWidth: 38; Layout.preferredHeight: 38
                fillMode: Image.PreserveAspectFit
            }
            Label { text: "Parquet Studio"; font.weight: Font.DemiBold; font.pixelSize: 19; color: StudioPalette.ink; Layout.rightMargin: 8 }
            StudioButton {
                text: "Open"; highlighted: true; enabled: !backend.busy
                onClicked: openMenu.open()
                Menu {
                    id: openMenu
                    StudioMenuItem { text: "Local dataset file"; onTriggered: fileDialog.open() }
                    StudioMenuItem { text: "Local dataset directory"; onTriggered: folderDialog.open() }
                    StudioMenuItem { text: "SSH / SFTP"; onTriggered: sshDialog.prepare({}, "") }
                    MenuSeparator {}
                    StudioMenuItem { text: "Recent datasets"; onTriggered: historyDialog.open() }
                }
            }
            StudioButton { text: "Recent"; enabled: !backend.busy; onClicked: historyDialog.open() }
            Label {
                Layout.fillWidth: true; Layout.leftMargin: 8
                text: backend.datasetTitle || "No dataset open"
                textFormat: Text.PlainText; elide: Text.ElideMiddle; color: StudioPalette.muted
            }
            Label { text: hasData ? backend.fileCount + " file(s)  |  " + win.humanBytes(backend.fileSize) + " total" : "READ ONLY"; color: StudioPalette.muted }
            StudioButton {
                text: StudioPalette.dark ? "Light theme" : "Dark theme"
                onClicked: backend.setTheme(StudioPalette.dark ? "light" : "dark")
            }
        }
    }
    footer: ToolBar {
        implicitHeight: 46
        background: Rectangle { color: StudioPalette.panel; border.color: StudioPalette.line }
        RowLayout {
            anchors.fill: parent; anchors.leftMargin: 13; anchors.rightMargin: 13; spacing: 10
            BusyIndicator { running: backend.busy; visible: running; Layout.preferredWidth: 24; Layout.preferredHeight: 24 }
            Label { Layout.fillWidth: true; text: backend.status; textFormat: Text.PlainText; elide: Text.ElideRight; color: StudioPalette.ink }
            ProgressBar { visible: backend.busy && backend.progress >= 0; value: Math.max(0, backend.progress); Layout.preferredWidth: 180 }
            StudioButton { text: "Cancel"; visible: backend.busy; onClicked: backend.cancel() }
            Label { text: hasData ? backend.filteredRows.toLocaleString(Qt.locale(), 'f', 0) + " / " + backend.totalRows.toLocaleString(Qt.locale(), 'f', 0) + " rows" : "v" + appVersion; color: StudioPalette.muted }
        }
    }
    ColumnLayout {
        anchors.fill: parent; anchors.margins: 14; spacing: 12
        Rectangle {
            Layout.fillWidth: true; Layout.preferredHeight: win.filters.length ? 148 : 104
            radius: 10; color: StudioPalette.panel; border.color: StudioPalette.line; visible: hasData
            ColumnLayout {
                anchors.fill: parent; anchors.margins: 10; spacing: 7
                RowLayout {
                    Layout.fillWidth: true; enabled: !backend.busy
                    Label { text: "Search"; font.bold: true }
                    StudioTextField { id: searchField; Layout.fillWidth: true; placeholderText: "Text, name, ID, path..."; onAccepted: win.runQuery(0, true) }
                    StudioComboBox { id: searchColumn; model: ["All searchable columns"].concat(Array.from(backend.columnNames)); Layout.preferredWidth: 200 }
                    Label { text: "Sort" }
                    StudioComboBox { id: sortColumn; model: ["Original order"].concat(Array.from(backend.columnNames)); Layout.preferredWidth: 160; onActivated: sortMetric.currentIndex = 0 }
                    StudioComboBox { id: sortMetric; model: win.metricOptions(sortColumn.currentIndex); Layout.preferredWidth: 100 }
                    CheckBox { id: descending; text: "DESC" }
                    StudioButton { text: "Apply"; highlighted: true; onClicked: win.runQuery(0, true) }
                }
                RowLayout {
                    Layout.fillWidth: true; enabled: !backend.busy
                    Label { text: "Filter"; font.bold: true }
                    StudioComboBox { id: filterColumn; model: backend.columnNames; Layout.preferredWidth: 180; onActivated: filterOp.currentIndex = 0 }
                    StudioComboBox { id: filterOp; model: win.filterOptions(filterColumn.currentIndex); Layout.preferredWidth: 140 }
                    StudioTextField { id: filterValue; Layout.fillWidth: true; placeholderText: "Value (length, bytes, seconds, text...)"; enabled: filterOp.currentText !== "is null" && filterOp.currentText !== "is not null" }
                    StudioButton {
                        text: "+ Add filter"; enabled: filterColumn.currentIndex >= 0 && filterOp.currentIndex >= 0 && (!filterValue.enabled || filterValue.text.trim().length > 0)
                        onClicked: { win.filters = win.filters.concat([{column: filterColumn.currentText, op: filterOp.currentText, value: filterValue.text}]); filterValue.text = ""; win.runQuery(0, true) }
                    }
                    StudioButton { text: "Reset all"; onClicked: { win.resetControls(); win.runQuery(0, true) } }
                }
                ScrollView {
                    Layout.fillWidth: true; Layout.fillHeight: true; clip: true; visible: win.filters.length > 0
                    ScrollBar.vertical.policy: ScrollBar.AlwaysOff
                    Row {
                        spacing: 6
                        Repeater {
                            model: win.filters
                            delegate: StudioButton {
                                required property var modelData
                                required property int index
                                text: modelData.column + " " + modelData.op + ((modelData.op === "is null" || modelData.op === "is not null") ? "" : " " + modelData.value) + "  x"
                                enabled: !backend.busy
                                onClicked: { win.filters = win.filters.filter(function(_, i) { return i !== index }); win.runQuery(0, true) }
                            }
                        }
                    }
                }
            }
        }
        SplitView {
            id: split
            Layout.fillWidth: true; Layout.fillHeight: true
            orientation: Qt.Horizontal
            visible: hasData
            handle: Rectangle {
                implicitWidth: 9
                color: SplitHandle.pressed ? StudioPalette.accent : SplitHandle.hovered ? StudioPalette.hoverLine : win.color
            }
            Rectangle {
                color: StudioPalette.line; radius: 10; clip: true
                SplitView.fillWidth: true; SplitView.minimumWidth: 520
                ColumnLayout {
                    anchors.fill: parent; spacing: 0
                    HorizontalHeaderView {
                        id: headerView
                        Layout.fillWidth: true; Layout.preferredHeight: 41
                        syncView: table; clip: true
                        delegate: Rectangle {
                            required property int column
                            required property string display
                            implicitWidth: 190; implicitHeight: 41
                            color: headingHover.hovered ? StudioPalette.selection : StudioPalette.tableHeading
                            HoverHandler { id: headingHover; enabled: column > 0 && !backend.busy; cursorShape: Qt.PointingHandCursor }
                            Label {
                                anchors.fill: parent; anchors.margins: 10
                                text: display + (column > 0 && sortColumn.currentIndex === column ? (descending.checked ? " ↓" : " ↑") : "")
                                textFormat: Text.PlainText; elide: Text.ElideRight; font.weight: Font.DemiBold
                                verticalAlignment: Text.AlignVCenter
                            }
                            TapHandler {
                                enabled: column > 0 && !backend.busy
                                onTapped: {
                                    if (sortColumn.currentIndex === column) descending.checked = !descending.checked
                                    else { sortColumn.currentIndex = column; sortMetric.currentIndex = 0; descending.checked = false }
                                    win.runQuery(0, true)
                                }
                            }
                        }
                    }
                    TableView {
                        id: table
                        Layout.fillWidth: true; Layout.fillHeight: true; clip: true
                        model: backend.tableModel
                        columnSpacing: 1; rowSpacing: 1
                        columnWidthProvider: win.recordColumnWidth
                        rowHeightProvider: function(row) { return 47 }
                        boundsBehavior: Flickable.StopAtBounds
                        ScrollBar.vertical: ScrollBar {}
                        ScrollBar.horizontal: ScrollBar {}
                        delegate: Rectangle {
                            id: cell
                            required property int row
                            required property int column
                            required property string display
                            implicitWidth: 190; implicitHeight: 47
                            color: row === win.selectedRow ? StudioPalette.selection : cellHover.hovered ? StudioPalette.hover
                                   : row % 2 === 0 ? StudioPalette.paper : StudioPalette.alternate
                            HoverHandler { id: cellHover; enabled: cell.column > 0 && !backend.busy; cursorShape: Qt.PointingHandCursor }
                            Label {
                                anchors.fill: parent; anchors.margins: 10; visible: cell.column > 0
                                text: display; textFormat: Text.PlainText; elide: Text.ElideRight
                                verticalAlignment: Text.AlignVCenter; color: display === "NULL" ? StudioPalette.muted : StudioPalette.ink
                            }
                            Loader {
                                anchors.centerIn: parent; active: cell.column === 0
                                sourceComponent: StudioButton {
                                    text: "Download"
                                    enabled: !backend.busy
                                    visible: backend.exportRow !== cell.row
                                    onClicked: recordSaveDialog.download(cell.row)
                                }
                            }
                            BusyIndicator {
                                anchors.centerIn: parent; width: 26; height: 26
                                running: cell.column === 0 && backend.exportRow === cell.row
                                visible: running
                            }
                            TapHandler {
                                enabled: cell.column > 0 && !backend.busy
                                onTapped: { win.stopAudio(); win.selectedRow = row; backend.selectRow(row) }
                            }
                        }
                        Label { anchors.centerIn: parent; visible: backend.filteredRows === 0 && !backend.busy; text: "No matching rows"; color: StudioPalette.muted }
                    }
                    RowLayout {
                        Layout.fillWidth: true; Layout.margins: 8; enabled: !backend.busy
                        StudioButton { text: "First"; enabled: backend.pageIndex > 0; onClicked: win.runQuery(0, false) }
                        StudioButton { text: "Previous"; enabled: backend.pageIndex > 0; onClicked: win.runQuery(backend.pageIndex - 1, false) }
                        Label { text: "Page " + (backend.pageIndex + 1) + " / " + Math.max(1, Math.ceil(backend.filteredRows / backend.pageSize)); Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter }
                        StudioButton { text: "Next"; enabled: (backend.pageIndex + 1) * backend.pageSize < backend.filteredRows; onClicked: win.runQuery(backend.pageIndex + 1, false) }
                        StudioButton { text: "Last"; enabled: (backend.pageIndex + 1) * backend.pageSize < backend.filteredRows; onClicked: win.runQuery(Math.max(0, Math.ceil(backend.filteredRows / backend.pageSize) - 1), false) }
                        StudioComboBox { id: pageSize; model: win.sizes; currentIndex: 2; Layout.preferredWidth: 85; onActivated: win.runQuery(0, true) }
                    }
                }
            }
            Rectangle {
                color: StudioPalette.panel; border.color: StudioPalette.line; radius: 10
                SplitView.preferredWidth: 380; SplitView.minimumWidth: 310
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: 12; spacing: 8
                    RowLayout {
                        Layout.fillWidth: true
                        Label { Layout.fillWidth: true; text: "Row inspector"; font.weight: Font.DemiBold; color: StudioPalette.sectionTitle; font.pixelSize: 16 }
                        StudioButton {
                            text: "Download row"
                            visible: win.selectedRow >= 0
                            enabled: !backend.busy
                            onClicked: recordSaveDialog.download(win.selectedRow)
                        }
                    }
                    Label { visible: backend.details.length === 0; text: "Click a cell to inspect text and metadata only. Arrays and audio load only on demand."; wrapMode: Text.WordWrap; color: StudioPalette.muted; Layout.fillWidth: true }
                    ListView {
                        id: detailList
                        Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 12
                        model: backend.details
                        ScrollBar.vertical: ScrollBar {}
                        delegate: ColumnLayout {
                            required property var modelData
                            width: ListView.view.width - 12
                            spacing: 5
                            Label { text: modelData.name; textFormat: Text.PlainText; font.bold: true; Layout.fillWidth: true; elide: Text.ElideRight }
                            Label { text: modelData.type; textFormat: Text.PlainText; font.pixelSize: 11; color: StudioPalette.muted; Layout.fillWidth: true; wrapMode: Text.WrapAnywhere }
                            ScrollView {
                                Layout.fillWidth: true; Layout.preferredHeight: Math.min(210, Math.max(42, detailText.contentHeight + 20)); clip: true
                                TextArea { id: detailText; text: modelData.text; textFormat: TextEdit.PlainText; readOnly: true; selectByMouse: true; wrapMode: TextEdit.WrapAnywhere; font.family: "monospace"; font.pixelSize: 12; background: Rectangle { color: StudioPalette.paper; radius: 4 } }
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                StudioButton { text: modelData.show; visible: text !== ""; enabled: !backend.busy; onClicked: backend.showValue(modelData.name) }
                                StudioButton { text: "Play audio"; visible: modelData.audio; enabled: !backend.busy; onClicked: { win.stopAudio(); backend.playAudio(modelData.name) } }
                                StudioButton { text: "Download"; visible: modelData.audio; enabled: !backend.busy; onClicked: { audioSaveDialog.columnName = modelData.name; audioSaveDialog.open() } }
                            }
                            Rectangle { Layout.fillWidth: true; height: 1; color: StudioPalette.line }
                        }
                    }
                    Label { text: "Audio player"; color: StudioPalette.sectionTitle; font.weight: Font.DemiBold }
                    Slider {
                        id: seek; Layout.fillWidth: true; from: 0
                        to: audioLoader.item ? Math.max(1, audioLoader.item.duration) : 1
                        value: audioLoader.item ? audioLoader.item.position : 0
                        enabled: !!audioLoader.item && audioLoader.item.seekable
                        onMoved: audioLoader.item.position = value
                    }
                    Label { text: audioLoader.item ? Math.floor(audioLoader.item.position / 1000) + " s / " + Math.floor(audioLoader.item.duration / 1000) + " s" : "0 s / 0 s"; color: StudioPalette.muted }
                    RowLayout {
                        StudioButton {
                            text: audioLoader.item && audioLoader.item.playing ? "Pause" : "Play"
                            enabled: !!audioLoader.item && audioLoader.item.source.toString() !== ""
                            onClicked: { if (audioLoader.item.playing) audioLoader.item.pause(); else audioLoader.item.play() }
                        }
                        StudioButton { text: "Stop"; enabled: !!audioLoader.item && audioLoader.item.source.toString() !== ""; onClicked: audioLoader.item.stop() }
                        Label { text: "Volume"; color: StudioPalette.muted }
                        Slider { id: volumeSlider; from: 0; to: 1; value: 0.7; Layout.fillWidth: true }
                    }
                }
            }
        }
        Item {
            Layout.fillWidth: true; Layout.fillHeight: true; visible: !hasData
            ColumnLayout {
                anchors.centerIn: parent; width: Math.min(parent.width - 40, 610); spacing: 16
                Label { text: "Explore your datasets"; font.pixelSize: 34; font.bold: true; color: StudioPalette.ink; Layout.alignment: Qt.AlignHCenter }
                Label { text: "Parquet Studio"; color: StudioPalette.accent; font.pixelSize: 18; Layout.alignment: Qt.AlignHCenter }
                Label { text: "Open local or remote Parquet and JSONL files, search text, inspect arrays and listen to audio."; Layout.fillWidth: true; wrapMode: Text.WordWrap; horizontalAlignment: Text.AlignHCenter; color: StudioPalette.muted }
                RowLayout {
                    Layout.alignment: Qt.AlignHCenter; spacing: 12
                    StudioButton { text: "Open local file"; highlighted: true; enabled: !backend.busy; onClicked: fileDialog.open() }
                    StudioButton { text: "Open directory"; enabled: !backend.busy; onClicked: folderDialog.open() }
                    StudioButton { text: "Connect via SSH"; enabled: !backend.busy; onClicked: sshDialog.prepare({}, "") }
                }
                Label { text: "RECENT DATASETS"; font.bold: true; color: StudioPalette.muted; visible: backend.history.length > 0 }
                Repeater {
                    model: Array.from(backend.history).slice(0, 5)
                    delegate: ItemDelegate {
                        required property var modelData
                        Layout.fillWidth: true; enabled: !backend.busy
                        HoverHandler { enabled: parent.enabled; cursorShape: Qt.PointingHandCursor }
                        text: (modelData.mode === "ssh" ? modelData.host + ":" : "") + modelData.path
                        onClicked: win.reopen(modelData)
                    }
                }
            }
        }
    }
}
