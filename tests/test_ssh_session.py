from threading import Event
from types import SimpleNamespace

from paramiko import SSHException
import pytest

from parquet_studio import service


@pytest.fixture
def session(monkeypatch, tmp_path):
    connections = []

    class Connection:
        def __init__(self, profile, password, known_hosts, approved):
            self.sftp = self
            self.active = True
            self.closed = 0
            self.failure = None
            self.credentials = profile["host"], password
            connections.append(self)

        def matches(self, profile, password):
            return self.active and self.credentials == (profile["host"], password)

        def close(self):
            self.active = False
            self.closed += 1

    def list_remote(connection, path):
        if connection.failure:
            raise connection.failure
        return path

    class Dataset:
        def __init__(self, connection, cancel):
            self.connection = connection
            self.closed = False

        def open(self, python, path):
            self.path = path
            self.columns, self.files = [], []
            self.size = self.total = 0
            return {"keys": [], "rows": []}

        def close(self):
            self.closed = True

    monkeypatch.setattr(service, "SSHConnection", Connection)
    monkeypatch.setattr(service, "list_remote", list_remote)
    monkeypatch.setattr(service, "RemoteDataset", Dataset)
    worker = service.Service(SimpleNamespace(known_hosts=tmp_path / "known_hosts"))
    cancel = Event()

    def browse(host="server", password="pass", path="/first"):
        return worker.browse({"host": host}, password, path, "", cancel, lambda *_: None)

    def open_dataset(path="/data.parquet"):
        return worker.open_remote({"host": "server"}, "pass", path, "", cancel, lambda *_: None)

    yield worker, connections, browse, open_dataset
    worker.close()


def test_browse_and_open_reuse_transport(session):
    worker, connections, browse, open_dataset = session
    assert browse() == "/first"
    assert browse(path="/second") == "/second"
    open_dataset()
    first_dataset = worker.dataset
    open_dataset("/second.parquet")
    assert first_dataset.closed
    assert len(connections) == 1
    assert worker.dataset.connection is connections[0]
    assert connections[0].active


def test_browsing_other_credentials_keeps_open_dataset_alive(session):
    worker, connections, browse, open_dataset = session
    open_dataset()
    browse(password="other")
    browse(host="other")
    assert [c.closed for c in connections] == [0, 1, 0]
    assert worker.dataset.connection is connections[0]
    browse()
    assert [c.closed for c in connections] == [0, 1, 1]
    worker.close()
    assert [c.closed for c in connections] == [1, 1, 1]


def test_browse_reconnects_on_cached_channel_failure(session):
    _, connections, browse, _ = session
    browse()
    connections[0].failure = SSHException("Connection dropped")
    assert browse() == "/first"
    assert [c.closed for c in connections] == [1, 0]


def test_path_error_does_not_reconnect(session):
    _, connections, browse, _ = session
    browse()
    connections[0].failure = FileNotFoundError("Missing folder")
    with pytest.raises(FileNotFoundError):
        browse()
    assert len(connections) == 1
