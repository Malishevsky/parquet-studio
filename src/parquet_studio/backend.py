"""Qt bridge and virtual table model. Worker results are delivered as queued signals."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from threading import Event, Thread

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, Property, QStandardPaths, Qt, QUrl, Signal, Slot

from .audio import OutsideAudioDirectory
from .row_export import record_name
from .service import Service
from .settings import Settings
from .ssh import SSHAuthenticationRequired, UnknownHost, system_profiles


class TableModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.columns = []
        self.rows = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() or not self.columns else len(self.columns) + 1

    def roleNames(self):
        return {int(Qt.ItemDataRole.DisplayRole): b"display"}

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role == Qt.ItemDataRole.DisplayRole:
            column = index.column()
            return self.rows[index.row()][column - 1] if column else ""
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole:
            if orientation == Qt.Orientation.Horizontal:
                if section == 0:
                    return "Record"
                if 0 < section <= len(self.columns):
                    return self.columns[section - 1]
            return str(section + 1)
        return None

    def replace(self, columns, rows):
        self.beginResetModel()
        self.columns, self.rows = columns, rows
        self.endResetModel()


class Backend(QObject):
    changed = Signal()
    schemaChanged = Signal()
    profilesChanged = Signal()
    themeChanged = Signal()
    sshProfileStatusChanged = Signal()
    sshProfilesLoaded = Signal(object)
    historyChanged = Signal()
    remoteChanged = Signal()
    detailsChanged = Signal()
    errorOccurred = Signal(str)
    hostApprovalRequested = Signal(str)
    audioFolderApprovalRequested = Signal(str)
    remoteCredentialsRequired = Signal("QVariantMap", str, str)
    datasetOpened = Signal()
    audioReady = Signal(str)
    valueReady = Signal(str, str)
    downloadReady = Signal(str, str)
    rowLoaded = Signal()
    completed = Signal(object)
    progressReceived = Signal(str, float)

    def __init__(self, settings=None):
        super().__init__()
        self.settings = settings or Settings()
        self.service = Service(self.settings)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dataset-worker")
        self.model = TableModel()
        self._columns, self._details, self._entries = [], [], []
        self._profiles = []
        self._system_profiles = None
        self._ssh_profile_loading = False
        self._ssh_profile_status = ""
        self._title, self._remote_path, self._remote_parent = "", ".", "/"
        self._total, self._count, self._file_count, self._file_size = 0, 0, 0, 0
        self._page, self._size = 0, 100
        self._busy, self._status, self._progress = False, self.settings.warning or "Ready", -1.0
        self._export_row = -1
        self._cancel, self._pending, self._callback, self._operation = None, None, None, None
        self._closing = False
        self.completed.connect(self._finish, Qt.ConnectionType.QueuedConnection)
        self.progressReceived.connect(self._update_progress, Qt.ConnectionType.QueuedConnection)
        self.sshProfilesLoaded.connect(self._finish_ssh_profiles, Qt.ConnectionType.QueuedConnection)
        self._refresh_profiles()

    tableModel = Property(QObject, lambda s: s.model, constant=True)
    columns = Property("QVariantList", lambda s: s._columns, notify=schemaChanged)
    columnNames = Property("QStringList", lambda s: [c["name"] for c in s._columns], notify=schemaChanged)
    details = Property("QVariantList", lambda s: s._details, notify=detailsChanged)
    profiles = Property("QVariantList", lambda s: s._profiles, notify=profilesChanged)
    theme = Property(str, lambda s: s.settings.theme, notify=themeChanged)
    sshProfileStatus = Property(str, lambda s: s._ssh_profile_status, notify=sshProfileStatusChanged)
    history = Property("QVariantList", lambda s: s.settings.data["history"], notify=historyChanged)
    remoteEntries = Property("QVariantList", lambda s: s._entries, notify=remoteChanged)
    remotePath = Property(str, lambda s: s._remote_path, notify=remoteChanged)
    remoteParent = Property(str, lambda s: s._remote_parent, notify=remoteChanged)
    datasetTitle = Property(str, lambda s: s._title, notify=changed)
    totalRows = Property(float, lambda s: float(s._total), notify=changed)
    filteredRows = Property(float, lambda s: float(s._count), notify=changed)
    fileCount = Property(int, lambda s: s._file_count, notify=changed)
    fileSize = Property(float, lambda s: float(s._file_size), notify=changed)
    pageIndex = Property(int, lambda s: s._page, notify=changed)
    pageSize = Property(int, lambda s: s._size, notify=changed)
    busy = Property(bool, lambda s: s._busy, notify=changed)
    status = Property(str, lambda s: s._status, notify=changed)
    progress = Property(float, lambda s: s._progress, notify=changed)
    exportRow = Property(int, lambda s: s._export_row, notify=changed)

    @Slot(str)
    def setTheme(self, theme):
        if theme == self.settings.theme:
            return
        try:
            self.settings.set_theme(theme)
        except (OSError, ValueError) as exc:
            self.errorOccurred.emit(str(exc))
        else:
            self.themeChanged.emit()

    def _refresh_profiles(self):
        saved = self.settings.data["profiles"]
        aliases = {p.get("alias") for p in saved if p.get("alias")}
        imported = self._system_profiles or []
        self._profiles = [*saved, *[p for p in imported if p.get("alias") not in aliases]]
        self.profilesChanged.emit()

    @Slot()
    def loadSSHProfiles(self):
        if self._closing or self._ssh_profile_loading or self._system_profiles is not None:
            return

        self._ssh_profile_loading = True
        self._ssh_profile_status = "Loading OpenSSH profiles..."
        self.sshProfileStatusChanged.emit()

        def load():
            try:
                profiles, error = system_profiles(), ""
            except Exception as exc:
                profiles, error = None, str(exc) or type(exc).__name__
            if not self._closing:
                self.sshProfilesLoaded.emit((profiles, error))

        # OpenSSH matching can wait on DNS or a Match exec command. It must not
        # occupy the dataset worker or hold up application shutdown.
        Thread(target=load, name="ssh-profile-loader", daemon=True).start()

    @Slot(object)
    def _finish_ssh_profiles(self, result):
        if self._closing:
            return
        profiles, error = result
        self._ssh_profile_loading = False
        self._ssh_profile_status = f"Could not load OpenSSH profiles: {error}" if error else ""
        if profiles is not None:
            self._system_profiles = profiles
            self._refresh_profiles()
        self.sshProfileStatusChanged.emit()

    def _start(self, operation, callback, approved=""):
        if self._busy or self._closing:
            return
        self._busy, self._status, self._progress = True, "Working...", -1.0
        self._cancel = Event()
        self._callback, self._operation = callback, operation
        self.changed.emit()
        future = self.executor.submit(operation, approved, self._cancel, self.progressReceived.emit)
        def done(f):
            try:
                result = (True, f.result())
            except BaseException as exc:
                result = (False, exc)
            self.completed.emit(result)
        future.add_done_callback(done)

    @Slot(str, float)
    def _update_progress(self, text, value):
        if self._busy:
            self._status, self._progress = text, max(-1.0, min(1.0, value))
            self.changed.emit()

    @Slot(object)
    def _finish(self, result):
        if self._closing: return
        ok, value = result
        callback, operation = self._callback, self._operation
        self._busy, self._progress = False, -1.0
        self._export_row = -1
        self._callback, self._operation, self._cancel = None, None, None
        self._status = "Ready" if ok else str(value)
        if ok:
            try:
                callback(value)
            except Exception as exc:
                self._status = str(exc)
                self.errorOccurred.emit(str(exc))
        elif isinstance(value, UnknownHost):
            approved = f"{value.host}|{value.algorithm}|{value.fingerprint}"
            self._pending = (operation, callback, approved)
            self.hostApprovalRequested.emit(f"{value.host}\n{value.algorithm}\n{value.fingerprint}\n\nCompare this fingerprint with a trusted source before accepting.")
        elif isinstance(value, OutsideAudioDirectory):
            self._pending = (operation, callback, value.directory)
            self.audioFolderApprovalRequested.emit(value.directory)
        elif not isinstance(value, InterruptedError):
            self.errorOccurred.emit(str(value))
        self.changed.emit()

    @Slot(bool)
    def approveRequest(self, accepted):
        pending, self._pending = self._pending, None
        if accepted and pending:
            self._start(*pending)
        elif pending:
            self._status = "Request declined."
            self.changed.emit()

    @Slot()
    def cancel(self):
        if self._cancel:
            self._cancel.set()
            self._status = "Cancelling..."
            self.changed.emit()

    def _apply_page(self, result):
        self._count, self._page, self._size = result["count"], result["page"], result["size"]
        self._details = []
        self.detailsChanged.emit()
        self.model.replace([c["name"] for c in self._columns], result["rows"])
        self.changed.emit()

    def _opened(self, result, profile=None):
        self._columns, self._total = result["columns"], result["total"]
        self.schemaChanged.emit()
        self._file_count, self._file_size = result["fileCount"], result["fileSize"]
        path = result["path"]
        self._title = f"{profile['host']}:{path}" if profile else path
        self._apply_page(result)
        try:
            if profile:
                profile = self.settings.save_profile({**profile, "path": path})
                self._refresh_profiles()
            self.settings.add_history("ssh" if profile else "local", path, profile)
            self.historyChanged.emit()
        except OSError as exc:
            self.errorOccurred.emit(f"Dataset opened, but history/settings could not be saved: {exc}")
        self.datasetOpened.emit()
        self.changed.emit()

    @Slot(QUrl, result=str)
    def localPath(self, url):
        return url.toLocalFile()

    @Slot(QUrl)
    def openLocal(self, url):
        path = url.toLocalFile()
        if not path:
            self.errorOccurred.emit("Choose a local file or folder.")
            return
        self.openLocalPath(path)

    @Slot(str)
    def openLocalPath(self, path):
        self._start(lambda _, cancel, progress: self.service.open_local(path, cancel, progress), self._opened)

    @Slot(str, result="QVariantMap")
    def saveProfile(self, payload):
        try:
            profile = self.settings.save_profile(json.loads(payload))
            self._refresh_profiles()
            self.changed.emit()
            return profile
        except Exception as exc:
            self.errorOccurred.emit(str(exc))
            return {}

    @Slot(str)
    def deleteProfile(self, profile_id):
        try:
            self.settings.remove_profile(profile_id)
            self._refresh_profiles()
            self.changed.emit()
        except Exception as exc:
            self.errorOccurred.emit(str(exc))

    @Slot(str, result="QVariantMap")
    def profileById(self, profile_id):
        return next((p for p in self._profiles if profile_id and p.get("id") == profile_id), {})

    @Slot()
    def clearHistory(self):
        try:
            self.settings.clear_history()
            self.historyChanged.emit()
            self.changed.emit()
        except Exception as exc:
            self.errorOccurred.emit(str(exc))

    @Slot()
    def resetRemoteBrowser(self):
        self._entries, self._remote_path, self._remote_parent = [], ".", "/"
        self.remoteChanged.emit()
        self.changed.emit()

    def _profile(self, payload):
        try:
            p = json.loads(payload)
            if not str(p.get("host", "")).strip(): raise ValueError("SSH host is required.")
            p["host"] = p["host"].strip()
            p["port"] = int(p.get("port") or 22)
            if not 1 <= p["port"] <= 65535: raise ValueError("Invalid SSH port.")
            return p
        except Exception as exc:
            self.errorOccurred.emit(str(exc))
            return None

    @Slot(str, str, str)
    def browseRemote(self, payload, password, path):
        profile = self._profile(payload)
        if profile is not None:
            self._start(lambda approved, cancel, progress: self.service.browse(profile, password, path, approved, cancel, progress), self._browsed)

    def _browsed(self, result):
        self._entries, self._remote_path, self._remote_parent = result["entries"], result["path"], result["parent"]
        self.remoteChanged.emit()
        self.changed.emit()

    @Slot(str, str, str)
    def openRemote(self, payload, password, path):
        profile = self._profile(payload)
        if profile is not None:
            self._start(lambda approved, cancel, progress:
                        self.service.open_remote(profile, password, path, approved, cancel, progress),
                        lambda r: self._opened(r, profile))

    @Slot(str, str)
    def openRecentRemote(self, payload, path):
        profile = self._profile(payload)
        if profile is None:
            return

        def reopen(approved, cancel, progress):
            try:
                # None permits reuse of a matching authenticated session. Otherwise
                # the SSH client tries the saved key, agent and default identities.
                return self.service.open_remote(profile, None, path, approved, cancel, progress), ""
            except SSHAuthenticationRequired as exc:
                return None, str(exc)

        def opened(result):
            dataset, authentication_error = result
            if dataset is None:
                self.remoteCredentialsRequired.emit(profile, path, authentication_error)
            else:
                self._opened(dataset, profile)

        self._start(reopen, opened)

    @Slot(str)
    def query(self, payload):
        try:
            options = json.loads(payload)
            self._start(lambda _, cancel, progress: self.service.page(options, cancel, progress), self._apply_page)
        except Exception as exc:
            self.errorOccurred.emit(str(exc))

    @Slot(int)
    def selectRow(self, row):
        self._start(lambda _, cancel, progress: self.service.detail(row, cancel, progress), self._detail_loaded)

    def _detail_loaded(self, result):
        self._details = result
        self.detailsChanged.emit()
        self.changed.emit()
        self.rowLoaded.emit()

    @Slot(str)
    def playAudio(self, column):
        self._start(lambda approved, cancel, progress: self.service.audio(column, approved, cancel, progress), lambda p: self.audioReady.emit(QUrl.fromLocalFile(p).toString()))

    @Slot(str)
    def showValue(self, column):
        self._start(lambda _, cancel, progress: self.service.show(column, cancel, progress),
                    lambda result: self.valueReady.emit(result["title"], result["text"]))

    @Slot(str, QUrl)
    def downloadAudio(self, column, url):
        destination = url.toLocalFile()
        if destination:
            self._start(lambda approved, cancel, progress: self.service.audio(column, approved, cancel, progress, destination),
                        lambda p: self.downloadReady.emit(p, ""))

    @Slot(int, result=QUrl)
    def recordSaveLocation(self, row):
        row_number = self._page * self._size + row + 1
        location = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation))
        if not location.is_absolute() or not location.is_dir():
            location = Path.home()
        name = record_name(Path(self._title.rsplit(":", 1)[-1]).stem, row_number)
        return QUrl.fromLocalFile(str(location / name))

    @Slot(int, QUrl)
    def downloadRecord(self, row, url):
        destination = url.toLocalFile()
        if not destination or self._busy or self._closing:
            return
        self._export_row = row
        self._start(lambda approved, cancel, progress:
                    self.service.export_record(row, destination, cancel, progress, approved),
                    lambda result: self.downloadReady.emit(
                        result["path"], "Some audio could not be included. See audio.json in the archive."
                        if result["missing_audio"] else ""))

    def shutdown(self):
        self._closing = True
        if self._cancel: self._cancel.set()
        self.executor.submit(self.service.close)
        self.executor.shutdown(wait=True)
