from contextlib import nullcontext
import json
from pathlib import Path
import posixpath
import stat
from threading import Event
from types import SimpleNamespace
import wave
from zipfile import ZipFile

from paramiko import Message, SSHException
from paramiko.sftp import CMD_DATA, CMD_READ
import pytest

from parquet_studio import service, ssh
from parquet_studio.sftp_transport import DatasetSFTPClient
from parquet_studio.ssh import list_remote


@pytest.fixture
def session(monkeypatch, tmp_path):
    connections = []
    root = tmp_path / "server"
    root.mkdir()
    (root / "second").mkdir()
    (root / "data.jsonl").write_text('{"id":1,"audio":"clip.wav"}\n', encoding="utf-8")
    (root / "second" / "data.jsonl").write_text('{"id":2}\n', encoding="utf-8")
    (root / "clip.wav").write_bytes(b"test audio data")
    cache = tmp_path / "cache"
    cache.mkdir()

    class Connection:
        def __init__(self, profile, password, known_hosts, approved, cancel):
            self.sftp_ready = True
            self.active = True
            self.closed = 0
            self.failure = None
            self.credentials = profile["host"], password
            self.downloads = []
            self.ranges = []
            self.interrupt = False
            self.resets = 0
            connections.append(self)

        def matches(self, profile, password):
            return self.active and self.credentials == (profile["host"], password)

        def open_sftp(self, cancel):
            return self

        def cancel_sftp_reads(self, cancel):
            return nullcontext()

        def close(self):
            self.active = False
            self.closed += 1

        def reset_sftp(self):
            self.resets += 1

        def normalize(self, path):
            if self.failure:
                raise self.failure
            return posixpath.normpath("/" + path.lstrip("/"))

        def stat(self, path):
            return (root / path.lstrip("/")).stat()

        def listdir_attr(self, path):
            return [SimpleNamespace(filename=file.name, st_mode=file.lstat().st_mode, st_size=file.lstat().st_size)
                    for file in (root / path.lstrip("/")).iterdir()]

        def getfo(self, path, output, callback, **_):
            self.downloads.append(path)
            data = (root / path.lstrip("/")).read_bytes()
            output.write(data)
            if self.interrupt:
                cancel.set()
            callback(len(data), len(data))
            return len(data)

        def get(self, path, destination, **kwargs):
            with open(destination, "wb") as file:
                self.getfo(path, file, **kwargs)

        def open(self, path, mode):
            assert mode == "rb"
            source = (root / path.lstrip("/")).open("rb")
            return SimpleNamespace(path=path, source=source, close=source.close)

        def read_ranges(self, handle, parts):
            for offset, length in parts:
                self.ranges.append((handle.path, offset, length))
                handle.source.seek(offset)
                yield handle.source.read(length)

    monkeypatch.setattr(service, "SSHConnection", Connection)
    worker = service.Service(SimpleNamespace(known_hosts=tmp_path / "known_hosts", cache=cache))
    cancel = Event()

    def browse(host="server", password="pass", path="/"):
        return worker.browse({"host": host}, password, path, "", cancel, lambda *_: None)

    def open_dataset(path="/data.jsonl"):
        return worker.open_remote({"host": "server"}, "pass", path, "", cancel, lambda *_: None)

    yield worker, connections, browse, open_dataset
    worker.close()


def test_browse_and_open_reuse_transport(session):
    worker, connections, browse, open_dataset = session
    assert browse()["path"] == "/"
    assert browse(path="/second")["path"] == "/second"
    assert not connections[0].downloads
    assert open_dataset()["path"] == "/data.jsonl"
    first_path = Path(worker.dataset.files[0])
    assert first_path.is_file()
    open_dataset("/second/data.jsonl")
    assert not first_path.exists()
    assert len(connections) == 1
    assert worker._remote.connection is connections[0]
    assert connections[0].active


def test_browsing_other_credentials_keeps_open_dataset_alive(session):
    worker, connections, browse, open_dataset = session
    open_dataset()
    browse(password="other")
    browse(host="other")
    assert [c.closed for c in connections] == [0, 1, 0]
    assert worker._remote.connection is connections[0]
    browse()
    assert [c.closed for c in connections] == [0, 1, 1]
    worker.close()
    assert [c.closed for c in connections] == [1, 1, 1]


def test_browse_reconnects_on_cached_channel_failure(session):
    _, connections, browse, _ = session
    browse()
    connections[0].failure = SSHException("Connection dropped")
    assert browse()["path"] == "/"
    assert [c.closed for c in connections] == [1, 0]


def test_path_error_does_not_reconnect(session):
    _, connections, browse, _ = session
    browse()
    connections[0].failure = FileNotFoundError("Missing folder")
    with pytest.raises(FileNotFoundError):
        browse()
    assert len(connections) == 1


def test_remote_directory_queries_and_audio(session):
    worker, connections, _, open_dataset = session
    snapshot = open_dataset("/")
    connection = connections[0]
    assert snapshot["fileCount"] == snapshot["total"] == 2
    assert connection.downloads == ["/data.jsonl", "/second/data.jsonl"]
    connection.active = False
    cancel, progress = Event(), lambda *_: None
    assert worker.page({"search": "clip"}, cancel, progress)["count"] == 1
    assert worker.detail(0, cancel, progress)[0]["text"] == "1"
    connection.active = True
    clip = worker.audio("audio", "", cancel, progress)
    assert Path(clip).read_bytes() == b"test audio data"
    assert connection.downloads[-1] == "/clip.wav"
    worker.close()
    assert not list(worker.settings.cache.iterdir())


def test_cancel_removes_partial_cache_and_keeps_current_dataset(session):
    worker, connections, _, open_dataset = session
    open_dataset()
    connections[0].interrupt = True
    old_path = Path(worker.dataset.files[0])
    with pytest.raises(InterruptedError):
        open_dataset("/second")
    assert list(worker.settings.cache.iterdir()) == [old_path.parent]
    assert Path(worker.dataset.files[0]) == old_path
    assert connections[0].resets == 1


def test_remote_parquet_pages_read_ranges_instead_of_downloading(session):
    import duckdb

    worker, connections, _, open_dataset = session
    directory = worker.settings.cache.parent / "server" / "parquet"
    directory.mkdir()
    with duckdb.connect() as db:
        for shard in range(2):
            db.execute(f"""COPY (
                SELECT i + {shard * 16000} AS id, repeat(md5(i::VARCHAR), 10) AS label
                FROM range(16000) t(i)
            ) TO '{(directory / f'{shard}.parquet').as_posix()}' (COMPRESSION uncompressed, ROW_GROUP_SIZE 2048)""")

    snapshot = open_dataset("/parquet")
    connection = connections[0]
    assert snapshot["total"] == 32000
    assert snapshot["rows"][0][0] == "0"
    assert connection.downloads == []
    assert not list(worker.settings.cache.iterdir())
    assert sum(length for _, _, length in connection.ranges) < snapshot["fileSize"] // 3
    cancel, progress = Event(), lambda *_: None
    assert worker.page({"page": 160}, cancel, progress)["rows"][0][0] == "16000"
    assert worker.detail(0, cancel, progress)[0]["text"] == "16000"

    (directory / "records.jsonl").write_text('{"id":32000,"label":"last"}\n', encoding="utf-8")
    mixed = open_dataset("/parquet")
    assert mixed["total"] == 32001
    assert mixed["rows"][0][0] == "0"
    assert connection.downloads == ["/parquet/records.jsonl"]
    assert worker.page({"page": 320}, cancel, progress)["rows"] == [["32000", "last"]]


def test_parquet_audio_column_is_not_read_until_play(session):
    import duckdb

    worker, connections, _, open_dataset = session
    root = worker.settings.cache.parent / "server"
    wav = root / "audio.wav"
    with wave.open(str(wav), "wb") as file:
        file.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        file.writeframes(b"\x00\x00" * 4096)
    with duckdb.connect() as db:
        db.execute(f"""COPY (
            SELECT i AS id, {{'bytes': content || encode(i::VARCHAR), 'path': 'audio.wav'}} AS audio
            FROM range(512) t(i), read_blob('{wav.as_posix()}')
        ) TO '{(root / 'audio.parquet').as_posix()}' (COMPRESSION uncompressed)""")

    snapshot = open_dataset("/audio.parquet")
    connection = connections[0]
    cancel, progress = Event(), lambda *_: None
    snapshot_rows = snapshot["rows"]
    assert snapshot_rows[0] == ["0", "Audio (on demand)"]
    assert worker.detail(0, cancel, progress)[1]["audio"]
    transferred = sum(length for _, _, length in connection.ranges)
    assert transferred < snapshot["fileSize"] // 5
    clip = worker.audio("audio", "", cancel, progress)
    with wave.open(clip, "rb") as file:
        assert file.getnframes() == 4096
    assert sum(length for _, _, length in connection.ranges) > transferred
    assert connection.downloads == []


def test_jsonl_audio_reference_starts_in_the_rows_shard(session):
    worker, connections, _, open_dataset = session
    shard = worker.settings.cache.parent / "server" / "second"
    (shard / "data.jsonl").write_text('{"id":2,"recording":{"audio_filepath":"clip.wav"}}\n', encoding="utf-8")
    (shard / "clip.wav").write_bytes(b"shard audio")
    open_dataset("/")
    cancel, progress = Event(), lambda *_: None
    worker.page({"sort_column": "id", "descending": True}, cancel, progress)
    assert next(field for field in worker.detail(0, cancel, progress) if field["name"] == "recording")["audio"]
    clip = worker.audio("recording", "", cancel, progress)
    assert Path(clip).read_bytes() == b"shard audio"
    assert connections[0].downloads[-1] == "/second/clip.wav"
    result = worker.export_record(0, shard.parent.parent / "record.zip", cancel, progress)
    with ZipFile(result["path"]) as archive:
        audio = json.loads(archive.read("audio.json"))
        assert archive.read(audio["recording"]["file"]) == b"shard audio"


def test_sftp_listing_contains_unsupported_files_and_links():
    class SFTP:
        def normalize(self, path):
            return "/datasets"

        def listdir_attr(self, path):
            return [
                SimpleNamespace(filename=name, st_mode=mode, st_size=0)
                for name, mode in [("README.txt", stat.S_IFREG), ("data.JSONL", stat.S_IFREG),
                                   ("nested", stat.S_IFDIR), ("link", stat.S_IFLNK)]
            ]

    entries = {entry["name"]: entry for entry in list_remote(SFTP(), ".")["entries"]}
    assert entries["README.txt"]["format"] == ""
    assert entries["data.JSONL"]["format"] == "jsonl"
    assert entries["nested"]["directory"]
    assert entries["link"]["link"]


def test_sftp_channel_start_times_out_and_closes_channel(monkeypatch, tmp_path):
    entered, closed = Event(), Event()

    def invoke_subsystem(name):
        assert name == "sftp"
        entered.set()
        assert closed.wait(2)
        raise OSError("Channel closed")

    channel = SimpleNamespace(settimeout=lambda _: None, invoke_subsystem=invoke_subsystem, close=closed.set)
    transport = SimpleNamespace(open_session=lambda timeout: channel)
    client = SimpleNamespace(get_transport=lambda: transport, close=lambda: None)
    monkeypatch.setattr(ssh, "connect", lambda *_: client)
    wait = ssh._wait_for_stage
    monkeypatch.setattr(ssh, "_wait_for_stage",
                        lambda action, cancel, timeout, message, abort: wait(action, cancel, 0.1, message, abort))
    cancel = Event()
    connection = ssh.SSHConnection({"host": "test"}, "", tmp_path / "known_hosts", "", cancel)
    with pytest.raises(TimeoutError, match="did not start SFTP"):
        connection.open_sftp(cancel)
    assert entered.is_set() and closed.wait(1)
    assert not connection.sftp_ready


def test_history_reuses_a_matching_password_authenticated_session(monkeypatch, tmp_path):
    transport = SimpleNamespace(is_active=lambda: True, is_authenticated=lambda: True)
    monkeypatch.setattr(ssh, "connect", lambda *_: SimpleNamespace(get_transport=lambda: transport))
    profile = {"host": "test", "user": "reader"}
    connection = ssh.SSHConnection(profile, "session-password", tmp_path / "known_hosts", "", Event())
    assert connection.matches(profile, None)
    assert not connection.matches(profile, "")
    assert not connection.matches({**profile, "user": "another"}, None)


def test_sftp_batch_handles_out_of_order_replies():
    client = object.__new__(DatasetSFTPClient)
    pending = []

    def request(recipient, kind, handle, offset, length):
        assert kind == CMD_READ and handle == b"handle"
        request_id = len(pending)
        pending.append((recipient, request_id, offset, length))
        return request_id

    def response():
        recipient, request_id, offset, length = pending.pop()
        message = Message()
        message.add_string(bytes([offset // 1024]) * length)
        recipient._async_response(CMD_DATA, Message(message.asbytes()), request_id)

    client._async_request = request
    client._read_response = response
    handle = SimpleNamespace(handle=b"handle")
    assert list(client.read_ranges(handle, [(1024, 12), (2048, 8)])) == [b"\x01" * 12, b"\x02" * 8]
