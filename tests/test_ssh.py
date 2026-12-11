from pathlib import Path
import stat
from threading import Event
from types import SimpleNamespace

import pytest

paramiko = pytest.importorskip("paramiko")
from parquet_studio.ssh import HostPolicy, UnknownHost, fetch_audio, fingerprint, list_remote


class FakeSFTP:
    data = {"/data/one.parquet": b"one", "/data/shard/two.pq": b"two"}
    dirs = {"/data", "/data/shard"}
    def normalize(self, path): return path
    def stat(self, path):
        if path in self.dirs: return SimpleNamespace(st_mode=stat.S_IFDIR, st_size=0)
        return SimpleNamespace(st_mode=stat.S_IFREG, st_size=len(self.data[path]))
    def listdir_attr(self, path):
        entries = []
        for p in sorted(self.dirs | set(self.data)):
            if str(Path(p).parent).replace("\\", "/") == path:
                entries.append(SimpleNamespace(filename=p.rsplit("/", 1)[-1], **vars(self.stat(p))))
        entries.append(SimpleNamespace(filename="ignored.txt", st_mode=stat.S_IFREG, st_size=10))
        entries.append(SimpleNamespace(filename="symlink", st_mode=stat.S_IFLNK, st_size=0))
        return entries
    def getfo(self, source, out, callback, **kwargs):
        payload = self.data[source]
        out.write(payload)
        callback(len(payload), len(payload))


def test_listing_never_fetches_dataset():
    sftp = FakeSFTP()
    items = list_remote(sftp, "/data")["entries"]
    assert [x["name"] for x in items] == ["shard", "one.parquet"]


def test_audio_download_is_explicit(tmp_path):
    class AudioSFTP(FakeSFTP):
        data = {**FakeSFTP.data, "/data/voice.wav": b"audio"}
        calls = []
        def get(self, source, destination, callback, **kwargs):
            self.calls.append(source)
            payload = self.data[source]
            Path(destination).write_bytes(payload)
            callback(len(payload), len(payload))
    sftp = AudioSFTP()
    assert not sftp.calls
    dest = fetch_audio(sftp, "/data/one.parquet", "voice.wav", tmp_path / "voice.wav", Event())
    assert dest.read_bytes() == b"audio" and sftp.calls == ["/data/voice.wav"]


def test_unknown_host_requires_fingerprint(tmp_path):
    key = paramiko.RSAKey.generate(1024)
    client = paramiko.SSHClient()
    known = tmp_path / "known_hosts"
    with pytest.raises(UnknownHost):
        HostPolicy(known, "").missing_host_key(client, "example.org", key)
    assert not known.exists()
    approved = f"example.org|{key.get_name()}|{fingerprint(key)}"
    HostPolicy(known, approved).missing_host_key(client, "example.org", key)
    assert paramiko.HostKeys(str(known)).check("example.org", key)
