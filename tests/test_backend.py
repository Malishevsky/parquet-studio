import json
from threading import Event

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
import pytest

from parquet_studio import backend as qt_backend
from parquet_studio.settings import Settings
from parquet_studio.ssh import SSHAuthenticationRequired


def test_slow_ssh_profile_import_does_not_block_browsing(tmp_path, monkeypatch):
    app = QCoreApplication.instance() or QCoreApplication([])
    entered, release = Event(), Event()
    profile = {"id": "", "host": "imported.example", "alias": "imported"}

    def slow_profiles():
        entered.set()
        if not release.wait(5):
            raise TimeoutError("Test did not release profile loading.")
        return [profile]

    monkeypatch.setattr(qt_backend, "system_profiles", slow_profiles)
    bridge = qt_backend.Backend(Settings(tmp_path))
    monkeypatch.setattr(bridge.service, "browse",
                        lambda *_: {"entries": [], "path": "/test", "parent": "/"})
    loop = QEventLoop()
    bridge.remoteChanged.connect(loop.quit)
    bridge.profilesChanged.connect(loop.quit)
    timeout = QTimer()
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    try:
        bridge.loadSSHProfiles()
        assert entered.wait(1)
        assert bridge.sshProfileStatus
        assert not bridge.busy

        bridge.browseRemote(json.dumps({"host": "manual.example"}), "", "/test")
        timeout.start(2000)
        loop.exec()
        assert bridge.remotePath == "/test"
        assert not release.is_set()

        release.set()
        timeout.start(2000)
        loop.exec()
        assert bridge.profiles == [profile]
        assert bridge.sshProfileStatus == ""
    finally:
        timeout.stop()
        release.set()
        bridge.shutdown()
        app.processEvents()


@pytest.mark.parametrize("needs_credentials", [False, True])
def test_open_recent_remote_uses_selected_path(tmp_path, monkeypatch, needs_credentials):
    app = QCoreApplication.instance() or QCoreApplication([])
    settings = Settings(tmp_path)
    profile = settings.save_profile({"host": "saved.example", "path": "/different.jsonl"})
    bridge = qt_backend.Backend(settings)
    attempted, prompted, opened = [], [], []

    def open_remote(p, password, path, *_):
        attempted.append((p["id"], password, path))
        if needs_credentials:
            raise SSHAuthenticationRequired("Authentication failed.")
        return {"path": path, "columns": [], "total": 0, "rows": [], "count": 0,
                "page": 0, "size": 100, "fileCount": 1, "fileSize": 10}

    monkeypatch.setattr(bridge.service, "open_remote", open_remote)
    loop = QEventLoop()
    bridge.remoteCredentialsRequired.connect(lambda *args: (prompted.append(args), loop.quit()))
    bridge.datasetOpened.connect(lambda: (opened.append(bridge.datasetTitle), loop.quit()))
    try:
        bridge.openRecentRemote(json.dumps(profile), "/selected.parquet")
        QTimer.singleShot(2000, loop.quit)
        loop.exec()
        assert attempted == [(profile["id"], None, "/selected.parquet")]
        if needs_credentials:
            assert [(p["host"], path) for p, path, _ in prompted] == [("saved.example", "/selected.parquet")]
            assert not opened
        else:
            assert opened == ["saved.example:/selected.parquet"]
            assert not prompted
    finally:
        bridge.shutdown()
        app.processEvents()
