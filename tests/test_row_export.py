import io
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import wave
from zipfile import ZipFile

import duckdb
import pytest

from parquet_studio.service import Service
from parquet_studio.row_export import save_record


@pytest.fixture
def worker(tmp_path):
    service = Service(SimpleNamespace(cache=tmp_path))
    yield service
    service.close()


def test_plain_record_download_is_complete_and_does_not_overwrite(worker, tmp_path):
    text = "Длинная запись " * 1200
    dataset = tmp_path / "source.jsonl"
    dataset.write_text(json.dumps({"id": 7, "text": text}), encoding="utf-8")
    cancel, progress = Event(), lambda *_: None
    worker.open_local(dataset, cancel, progress)

    first = worker.export_record(0, 1, tmp_path, cancel, progress)
    second = worker.export_record(0, 1, tmp_path, cancel, progress)
    path = Path(first["path"])
    assert path.suffix == ".json"
    assert json.loads(path.read_text(encoding="utf-8")) == {"id": 7, "text": text}
    assert second["path"] != first["path"]


def test_parquet_record_download_archives_arrays_and_audio(worker, tmp_path):
    wav = tmp_path / "clip.wav"
    with wave.open(str(wav), "wb") as file:
        file.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        file.writeframes(b"\x00\x00" * 100)
    dataset = tmp_path / "source.parquet"
    with duckdb.connect() as db:
        db.execute(f"""COPY (
            SELECT 11 AS id, [1,2,3] AS vector, 'embedded.wav' AS name,
                   {{'bytes': content, 'path': 'embedded.wav'}} AS audio
            FROM read_blob('{wav.as_posix()}')
        ) TO '{dataset.as_posix()}'""")

    cancel, progress = Event(), lambda *_: None
    worker.open_local(dataset, cancel, progress)
    result = worker.export_record(0, 1, tmp_path, cancel, progress)
    assert not result["missing_audio"]
    assert Path(result["path"]).suffix == ".zip"
    with ZipFile(result["path"]) as archive:
        record = json.loads(archive.read("record.json"))
        assert record["id"] == 11 and record["vector"] == [1, 2, 3]
        audio = json.loads(archive.read("audio.json"))
        assert set(audio) == {"audio"}
        assert record["name"] == "embedded.wav"
        assert record["audio"]["bytes"]["file"] == audio["audio"]["file"]
        with wave.open(io.BytesIO(archive.read(audio["audio"]["file"])), "rb") as file:
            assert file.getnframes() == 100


def test_cancelled_archive_leaves_no_partial_file(tmp_path):
    cancel = Event()
    audio = tmp_path / "input.wav"
    audio.write_bytes(b"audio")

    def cancel_during_audio(*_):
        cancel.set()
        return audio

    with pytest.raises(InterruptedError):
        save_record(tmp_path, "sample", 1, {"audio": "input.wav"}, {"audio"},
                    cancel_during_audio, cancel, lambda *_: None)
    assert list(tmp_path.iterdir()) == [audio]
