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
    color: "#151b26"
    palette.window: "#151b26"
    palette.windowText: "#ecf1f8"
    palette.base: "#101621"
    palette.alternateBase: "#1c2532"
    palette.text: "#ecf1f8"
    palette.button: "#253247"
    palette.buttonText: "#ecf1f8"
    palette.highlight: "#3d82db"
    palette.highlightedText: "#ffffff"
    palette.mid: "#344153"
    palette.placeholderText: "#92a2b9"
    property var filters: []
    property var activeQuery: ({search: "", search_column: "", filters: [], sort_column: "", descending: false, sort_metric: "", size: 100})
    property int selectedRow: -1
    property bool hasData: backend.datasetTitle !== ""
    property var sizes: ["25", "50", "100", "250", "500"]
    function humanBytes(n) {
        if (n < 1024) return n + " B"
        let units = ["KiB", "MiB", "GiB", "TiB"]
        let i = -1
        do { n /= 1024; i++ } while (n >= 1024 && i < units.length - 1)
        return n.toFixed(1) + " " + units[i]
    }
    function columnAt(i) { return i >= 0 && i < backend.columns.length ? backend.columns[i] : null }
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
            if (!p.host) p = {id: "", host: entry.host, name: entry.name, port: 22, user: "", key: "", path: entry.path, alias: ""}
            sshDialog.prepare(p, entry.path)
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
        title: "Audio saved"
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
        onAccepted: backend.approveHost(true)
        onRejected: backend.approveHost(false)
        contentItem: Label { id: trustText; wrapMode: Text.WrapAnywhere; textFormat: Text.PlainText; padding: 16 }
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
                Button { text: "Clear history"; enabled: !backend.busy && backend.history.length > 0; onClicked: backend.clearHistory() }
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
                    contentItem: ColumnLayout {
                        Label { Layout.fillWidth: true; elide: Text.ElideMiddle; textFormat: Text.PlainText; text: (modelData.mode === "ssh" ? "SSH  " + modelData.host + ":" : "LOCAL  ") + modelData.path }
                        Label { color: "#92a2b9"; text: modelData.opened; font.pixelSize: 11 }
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
        function setKey(path) { keyField.text = path }
        function profile() { return {id:profileId, alias:profileAlias, name:profileName.text, host:hostField.text, port:portField.text, user:userField.text, key:keyField.text, path:pathField.text} }
        function loadProfile(p, path) {
            profileId = p.id || ""; profileAlias = p.alias || ""
            profileName.text = p.name || ""; hostField.text = p.host || ""
            portField.text = String(p.port || 22); userField.text = p.user || ""
            keyField.text = p.key || ""; passField.text = ""
            backend.resetRemoteBrowser()
            pathField.text = path || p.path || "."; remoteSearch.text = ""
        }
        function prepare(p, path) {
            profileCombo.currentIndex = 0
            loadProfile(p || {}, path || "")
            open()
        }
        function browse(path) {
            backend.browseRemote(JSON.stringify(profile()), passField.text, path)
        }
        function openPath(path) {
            backend.openRemote(JSON.stringify(profile()), passField.text, path)
        }
        onOpened: backend.loadSSHProfiles()
        onClosed: passField.text = ""
        contentItem: ColumnLayout {
            spacing: 10
            RowLayout {
                Layout.fillWidth: true
                Label { text: "Connections" }
                ComboBox {
                    id: profileCombo
                    Layout.fillWidth: true
                    model: ["+ New connection"].concat(Array.from(backend.profiles).map(function(p) { return p.name + "  (" + p.host + ")" }))
                    enabled: !backend.busy
                    onActivated: function(index) { sshDialog.loadProfile(index > 0 ? backend.profiles[index - 1] : {}, "") }
                }
                Button {
                    text: "Save profile"; enabled: !backend.busy && hostField.text.trim().length > 0
                    onClicked: { let p = backend.saveProfile(JSON.stringify(sshDialog.profile())); if (p.id) sshDialog.profileId = p.id }
                }
                Button {
                    text: "Remove"; enabled: !backend.busy && sshDialog.profileId !== ""
                    onClicked: { backend.deleteProfile(sshDialog.profileId); profileCombo.currentIndex = 0; sshDialog.loadProfile({}, "") }
                }
            }
            GridLayout {
                Layout.fillWidth: true; columns: 4; columnSpacing: 10; rowSpacing: 6
                enabled: !backend.busy
                Label { text: "Name" }
                TextField { id: profileName; placeholderText: "Training server"; Layout.fillWidth: true }
                Label { text: "Host" }
                TextField { id: hostField; placeholderText: "gpu.example.org"; Layout.fillWidth: true }
                Label { text: "User" }
                TextField { id: userField; placeholderText: "Default SSH user"; Layout.fillWidth: true }
                Label { text: "Port" }
                TextField { id: portField; text: "22"; validator: IntValidator { bottom: 1; top: 65535 }
                    Layout.fillWidth: true }
                Label { text: "Private key" }
                RowLayout { Layout.fillWidth: true; TextField { id: keyField; placeholderText: "Optional (agent / default keys)"; Layout.fillWidth: true }
                    Button { text: "..."; onClicked: keyDialog.open() } }
                Label { text: "Password / passphrase" }
                TextField { id: passField; echoMode: TextInput.Password; placeholderText: "Session only"; Layout.fillWidth: true }
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: "#344153" }
            RowLayout {
                Layout.fillWidth: true
                Button { text: "Up"; enabled: !backend.busy; onClicked: sshDialog.browse(backend.remoteParent) }
                TextField { id: pathField; Layout.fillWidth: true; placeholderText: "Remote file or directory"; enabled: !backend.busy; onAccepted: sshDialog.browse(text) }
                Button { text: "Browse"; enabled: !backend.busy && hostField.text.trim().length > 0; onClicked: sshDialog.browse(pathField.text) }
            }
            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: "#92a2b9"
                text: "Parquet is read over SFTP as needed. JSONL is downloaded to a temporary local cache."
            }
            RowLayout {
                Layout.fillWidth: true
                TextField { id: remoteSearch; Layout.fillWidth: true; placeholderText: "Filter files and folders by name" }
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
                    highlighted: pathField.text === modelData.path
                    function activate() {
                        if (modelData.directory || (modelData.link && !modelData.format)) sshDialog.browse(modelData.path)
                        else if (modelData.format) sshDialog.openPath(modelData.path)
                    }
                    contentItem: RowLayout {
                        Label {
                            text: modelData.directory ? "DIR" : modelData.link ? "LINK" : modelData.format === "jsonl" ? "JSONL" : modelData.format ? "PQ" : "FILE"
                            font.pixelSize: 11; color: modelData.directory ? "#e4b46c" : "#71b9ff"; Layout.preferredWidth: 40
                        }
                        Label { Layout.fillWidth: true; text: modelData.name; textFormat: Text.PlainText; elide: Text.ElideMiddle }
                        Label { text: modelData.directory ? "" : win.humanBytes(modelData.size); color: "#92a2b9" }
                        ToolButton {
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
                Label { text: backend.status; Layout.fillWidth: true; elide: Text.ElideRight; visible: backend.busy }
                ProgressBar { visible: backend.busy; indeterminate: backend.progress < 0; value: Math.max(0, backend.progress); Layout.preferredWidth: 160 }
                Button { text: backend.busy ? "Cancel transfer" : "Close"; onClicked: { if (backend.busy) backend.cancel(); else sshDialog.close() } }
                Button { text: "Open selected file / directory"; highlighted: true; enabled: !backend.busy && hostField.text.trim().length > 0 && pathField.text.trim().length > 0; onClicked: sshDialog.openPath(pathField.text) }
            }
        }
    }

    Loader {
        id: audioLoader
        onLoaded: {
            item.volume = Qt.binding(function() { return volumeSlider.value })
            item.play()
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
        function onDatasetOpened() { sshDialog.close(); win.resetControls(); table.contentX = 0; table.contentY = 0 }
        function onRemoteChanged() { if (sshDialog.opened && backend.remoteEntries.length >= 0) pathField.text = backend.remotePath }
        function onDetailsChanged() { if (backend.details.length === 0) { win.selectedRow = -1; win.stopAudio() } }
        function onAudioReady(url) {
            if (audioLoader.item) {
                audioLoader.item.source = url
                audioLoader.item.play()
            } else {
                audioLoader.setSource("AudioPlayback.qml", {source: url})
            }
        }
        function onValueReady(title, text) { arrayDialog.title = title; arrayText.text = text; arrayDialog.open() }
        function onDownloadReady(path) { downloadText.text = path; downloadDialog.open() }
    }

    header: ToolBar {
        implicitHeight: 54
        background: Rectangle { color: "#1d2838" }
        RowLayout {
            anchors.fill: parent; anchors.margins: 8; spacing: 12
            Label { text: "PARQUET STUDIO"; font.bold: true; font.pixelSize: 17; color: "#8fc5ff" }
            Button {
                text: "Open ..."; highlighted: true; enabled: !backend.busy
                onClicked: openMenu.open()
                Menu {
                    id: openMenu
                    MenuItem { text: "Local dataset file"; onTriggered: fileDialog.open() }
                    MenuItem { text: "Local dataset directory"; onTriggered: folderDialog.open() }
                    MenuItem { text: "SSH / SFTP"; onTriggered: sshDialog.prepare({}, "") }
                    MenuSeparator {}
                    MenuItem { text: "Recent datasets"; onTriggered: historyDialog.open() }
                }
            }
            Button { text: "Recent"; enabled: !backend.busy; onClicked: historyDialog.open() }
            Label { Layout.fillWidth: true; text: backend.datasetTitle || "No dataset open"; textFormat: Text.PlainText; elide: Text.ElideMiddle; font.bold: true }
            Label { text: hasData ? backend.fileCount + " file(s)  |  " + win.humanBytes(backend.fileSize) : "READ ONLY"; color: "#92a2b9" }
        }
    }
    footer: ToolBar {
        implicitHeight: 46
        background: Rectangle { color: "#1d2838" }
        RowLayout {
            anchors.fill: parent; anchors.margins: 6
            Label { Layout.fillWidth: true; text: backend.status; textFormat: Text.PlainText; elide: Text.ElideRight; color: "#b3c5df" }
            ProgressBar { visible: backend.busy; indeterminate: backend.progress < 0; value: Math.max(0, backend.progress); Layout.preferredWidth: 180 }
            Button { text: "Cancel"; visible: backend.busy; onClicked: backend.cancel() }
            Label { text: hasData ? backend.filteredRows.toLocaleString(Qt.locale(), 'f', 0) + " / " + backend.totalRows.toLocaleString(Qt.locale(), 'f', 0) + " rows" : "v" + appVersion; color: "#92a2b9" }
        }
    }
    ColumnLayout {
        anchors.fill: parent; anchors.margins: 12; spacing: 10
        Rectangle {
            Layout.fillWidth: true; Layout.preferredHeight: 142; radius: 8; color: "#202c3e"; visible: hasData
            ColumnLayout {
                anchors.fill: parent; anchors.margins: 10; spacing: 7
                RowLayout {
                    Layout.fillWidth: true; enabled: !backend.busy
                    Label { text: "Search"; font.bold: true }
                    TextField { id: searchField; Layout.fillWidth: true; placeholderText: "Text, name, ID, path..."; onAccepted: win.runQuery(0, true) }
                    ComboBox { id: searchColumn; model: ["All searchable columns"].concat(Array.from(backend.columnNames)); Layout.preferredWidth: 200 }
                    Label { text: "Sort" }
                    ComboBox { id: sortColumn; model: ["Original order"].concat(Array.from(backend.columnNames)); Layout.preferredWidth: 160; onActivated: sortMetric.currentIndex = 0 }
                    ComboBox { id: sortMetric; model: win.metricOptions(sortColumn.currentIndex); Layout.preferredWidth: 100 }
                    CheckBox { id: descending; text: "DESC" }
                    Button { text: "Apply"; highlighted: true; onClicked: win.runQuery(0, true) }
                }
                RowLayout {
                    Layout.fillWidth: true; enabled: !backend.busy
                    Label { text: "Filter"; font.bold: true }
                    ComboBox { id: filterColumn; model: backend.columnNames; Layout.preferredWidth: 180; onActivated: filterOp.currentIndex = 0 }
                    ComboBox { id: filterOp; model: win.filterOptions(filterColumn.currentIndex); Layout.preferredWidth: 140 }
                    TextField { id: filterValue; Layout.fillWidth: true; placeholderText: "Value (length, bytes, seconds, text...)"; enabled: filterOp.currentText !== "is null" && filterOp.currentText !== "is not null" }
                    Button {
                        text: "+ Add filter"; enabled: filterColumn.currentIndex >= 0 && filterOp.currentIndex >= 0 && (!filterValue.enabled || filterValue.text.trim().length > 0)
                        onClicked: { win.filters = win.filters.concat([{column: filterColumn.currentText, op: filterOp.currentText, value: filterValue.text}]); filterValue.text = ""; win.runQuery(0, true) }
                    }
                    Button { text: "Reset all"; onClicked: { win.resetControls(); win.runQuery(0, true) } }
                }
                ScrollView {
                    Layout.fillWidth: true; Layout.fillHeight: true; clip: true
                    ScrollBar.vertical.policy: ScrollBar.AlwaysOff
                    Row {
                        spacing: 6
                        Label { text: win.filters.length ? "AND:" : "No active filters"; color: "#92a2b9"; anchors.verticalCenter: parent.verticalCenter }
                        Repeater {
                            model: win.filters
                            delegate: Button {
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
            handle: Rectangle { implicitWidth: 6; color: SplitHandle.pressed ? "#3d82db" : "#344153" }
            Rectangle {
                color: "#101621"; radius: 6; clip: true
                SplitView.fillWidth: true; SplitView.minimumWidth: 520
                ColumnLayout {
                    anchors.fill: parent; spacing: 0
                    HorizontalHeaderView {
                        id: headerView
                        Layout.fillWidth: true; Layout.preferredHeight: 38
                        syncView: table; clip: true
                        delegate: Rectangle {
                            required property int column
                            required property string display
                            implicitWidth: 190; implicitHeight: 38; color: "#2c3b52"
                            border.color: "#3b4b64"
                            Label { anchors.fill: parent; anchors.margins: 9; text: display; textFormat: Text.PlainText; elide: Text.ElideRight; font.bold: true; verticalAlignment: Text.AlignVCenter }
                            TapHandler { onTapped: { if (!backend.busy) { if (sortColumn.currentIndex === column + 1) descending.checked = !descending.checked; else {sortColumn.currentIndex = column + 1; sortMetric.currentIndex = 0; descending.checked = false} win.runQuery(0, true) } } }
                        }
                    }
                    TableView {
                        id: table
                        Layout.fillWidth: true; Layout.fillHeight: true; clip: true
                        model: backend.tableModel
                        columnSpacing: 1; rowSpacing: 1
                        columnWidthProvider: function(column) { return 190 }
                        rowHeightProvider: function(row) { return 42 }
                        boundsBehavior: Flickable.StopAtBounds
                        ScrollBar.vertical: ScrollBar {}
                        ScrollBar.horizontal: ScrollBar {}
                        delegate: Rectangle {
                            required property int row
                            required property int column
                            required property string display
                            implicitWidth: 190; implicitHeight: 42
                            color: row === win.selectedRow ? "#315579" : (row % 2 === 0 ? "#182233" : "#202c3e")
                            Label { anchors.fill: parent; anchors.margins: 8; text: display; textFormat: Text.PlainText; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter; color: display === "NULL" ? "#92a2b9" : "#ecf1f8" }
                            TapHandler { onTapped: { if (!backend.busy) { win.stopAudio(); win.selectedRow = row; backend.selectRow(row) } } }
                        }
                        Label { anchors.centerIn: parent; visible: backend.filteredRows === 0 && !backend.busy; text: "No matching rows"; color: "#92a2b9" }
                    }
                    RowLayout {
                        Layout.fillWidth: true; Layout.margins: 8; enabled: !backend.busy
                        Button { text: "First"; enabled: backend.pageIndex > 0; onClicked: win.runQuery(0, false) }
                        Button { text: "Previous"; enabled: backend.pageIndex > 0; onClicked: win.runQuery(backend.pageIndex - 1, false) }
                        Label { text: "Page " + (backend.pageIndex + 1) + " / " + Math.max(1, Math.ceil(backend.filteredRows / backend.pageSize)); Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter }
                        Button { text: "Next"; enabled: (backend.pageIndex + 1) * backend.pageSize < backend.filteredRows; onClicked: win.runQuery(backend.pageIndex + 1, false) }
                        Button { text: "Last"; enabled: (backend.pageIndex + 1) * backend.pageSize < backend.filteredRows; onClicked: win.runQuery(Math.max(0, Math.ceil(backend.filteredRows / backend.pageSize) - 1), false) }
                        ComboBox { id: pageSize; model: win.sizes; currentIndex: 2; Layout.preferredWidth: 85; onActivated: win.runQuery(0, true) }
                    }
                }
            }
            Rectangle {
                color: "#202c3e"; radius: 6; SplitView.preferredWidth: 380; SplitView.minimumWidth: 310
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: 12; spacing: 8
                    Label { text: "ROW INSPECTOR"; font.bold: true; color: "#8fc5ff"; font.pixelSize: 15 }
                    Label { visible: backend.details.length === 0; text: "Click a cell to inspect text and metadata only. Arrays and audio load only on demand."; wrapMode: Text.WordWrap; color: "#92a2b9"; Layout.fillWidth: true }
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
                            Label { text: modelData.type; textFormat: Text.PlainText; font.pixelSize: 11; color: "#92a2b9"; Layout.fillWidth: true; wrapMode: Text.WrapAnywhere }
                            ScrollView {
                                Layout.fillWidth: true; Layout.preferredHeight: Math.min(210, Math.max(42, detailText.contentHeight + 20)); clip: true
                                TextArea { id: detailText; text: modelData.text; textFormat: TextEdit.PlainText; readOnly: true; selectByMouse: true; wrapMode: TextEdit.WrapAnywhere; font.family: "monospace"; font.pixelSize: 12; background: Rectangle { color: "#101621"; radius: 4 } }
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                Button { text: modelData.show; visible: text !== ""; enabled: !backend.busy; onClicked: backend.showValue(modelData.name) }
                                Button { text: "Play audio"; visible: modelData.audio; enabled: !backend.busy; onClicked: { win.stopAudio(); backend.playAudio(modelData.name) } }
                                Button { text: "Download"; visible: modelData.audio; enabled: !backend.busy; onClicked: { audioSaveDialog.columnName = modelData.name; audioSaveDialog.open() } }
                            }
                            Rectangle { Layout.fillWidth: true; height: 1; color: "#344153" }
                        }
                    }
                    Label { text: "AUDIO PLAYER"; color: "#8fc5ff"; font.bold: true }
                    Slider {
                        id: seek; Layout.fillWidth: true; from: 0
                        to: audioLoader.item ? Math.max(1, audioLoader.item.duration) : 1
                        value: audioLoader.item ? audioLoader.item.position : 0
                        enabled: !!audioLoader.item && audioLoader.item.seekable
                        onMoved: audioLoader.item.position = value
                    }
                    Label { text: audioLoader.item ? Math.floor(audioLoader.item.position / 1000) + " s / " + Math.floor(audioLoader.item.duration / 1000) + " s" : "0 s / 0 s"; color: "#92a2b9" }
                    RowLayout {
                        Button {
                            text: audioLoader.item && audioLoader.item.playing ? "Pause" : "Play"
                            enabled: !!audioLoader.item && audioLoader.item.source.toString() !== ""
                            onClicked: { if (audioLoader.item.playing) audioLoader.item.pause(); else audioLoader.item.play() }
                        }
                        Button { text: "Stop"; enabled: !!audioLoader.item && audioLoader.item.source.toString() !== ""; onClicked: audioLoader.item.stop() }
                        Label { text: "Volume"; color: "#92a2b9" }
                        Slider { id: volumeSlider; from: 0; to: 1; value: 0.7; Layout.fillWidth: true }
                    }
                }
            }
        }
        Item {
            Layout.fillWidth: true; Layout.fillHeight: true; visible: !hasData
            ColumnLayout {
                anchors.centerIn: parent; width: Math.min(parent.width - 40, 610); spacing: 16
                Label { text: "Explore your datasets"; font.pixelSize: 34; font.bold: true; color: "#ecf1f8"; Layout.alignment: Qt.AlignHCenter }
                Label { text: "Parquet Studio"; color: "#8fc5ff"; font.pixelSize: 18; Layout.alignment: Qt.AlignHCenter }
                Label { text: "Open local or remote Parquet and JSONL files, search text, inspect arrays and listen to audio."; Layout.fillWidth: true; wrapMode: Text.WordWrap; horizontalAlignment: Text.AlignHCenter; color: "#a9bad0" }
                RowLayout {
                    Layout.alignment: Qt.AlignHCenter; spacing: 12
                    Button { text: "Open local file"; highlighted: true; enabled: !backend.busy; onClicked: fileDialog.open() }
                    Button { text: "Open directory"; enabled: !backend.busy; onClicked: folderDialog.open() }
                    Button { text: "Connect via SSH"; enabled: !backend.busy; onClicked: sshDialog.prepare({}, "") }
                }
                Label { text: "RECENT DATASETS"; font.bold: true; color: "#92a2b9"; visible: backend.history.length > 0 }
                Repeater {
                    model: Array.from(backend.history).slice(0, 5)
                    delegate: ItemDelegate {
                        required property var modelData
                        Layout.fillWidth: true; enabled: !backend.busy
                        text: (modelData.mode === "ssh" ? modelData.host + ":" : "") + modelData.path
                        onClicked: win.reopen(modelData)
                    }
                }
            }
        }
    }
}
