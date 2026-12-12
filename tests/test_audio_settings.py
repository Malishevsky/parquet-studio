import base64
import json
from pathlib import Path
import wave

import pytest

from parquet_studio.audio import audio_candidate, audio_payload, format_detail, local_audio, magic_suffix
from parquet_studio.settings import Settings


def test_waveform_pcm(tmp_path):
    value = {"array": [0.0, 0.5, -0.5, 1.0], "sampling_rate": 16000}
    assert audio_candidate("voice", value)
    mode, path = audio_payload(value, tmp_path)
    assert mode == "file"
    with wave.open(str(path), "rb") as reader:
        assert (reader.getframerate(), reader.getnchannels(), reader.getnframes()) == (16000, 1, 4)
    assert magic_suffix(path.read_bytes()) == ".wav"
    assert audio_candidate("audio", path.read_bytes())


def test_base64_wav_and_jsonl_audio_reference(tmp_path):
    _, wav = audio_payload({"samples": [0.0, 0.4], "sample_rate": 8000}, tmp_path)
    original = wav.read_bytes()
    encoded = base64.b64encode(original).decode("ascii")
    assert audio_candidate("voice", encoded)
    assert audio_payload({"bytes": encoded, "path": "clip.wav"}, tmp_path)[1].read_bytes() == original
    assert audio_payload("data:audio/wav;base64," + encoded, tmp_path)[1].read_bytes() == original
    assert audio_payload({"audio_filepath": "clip.wav"}, tmp_path) == ("reference", "clip.wav")


def test_stereo_pcm(tmp_path):
    _, path = audio_payload({"samples": [[0.0, 0.3], [0.2, 0.1]], "sample_rate": 48000}, tmp_path)
    with wave.open(str(path), "rb") as reader:
        assert (reader.getnchannels(), reader.getnframes()) == (2, 2)


def test_bad_audio(tmp_path):
    with pytest.raises(ValueError):
        audio_payload({"array": [1], "sampling_rate": 0}, tmp_path)
    with pytest.raises(ValueError):
        audio_payload({"array": [[1, 2], [1]], "sampling_rate": 16000}, tmp_path)
    with pytest.raises(ValueError):
        audio_payload(b"not an audio stream", tmp_path)


def test_bounded_preview():
    result = format_detail({"payload": b"\x00" * 10000, "array": list(range(1000))})
    assert "binary: 10,000 bytes" in result
    assert "1,000 items total" in result
    assert len(result) < 1000
    assert "characters" in format_detail("a" * 20000)


def test_local_audio_guard(tmp_path):
    root = tmp_path / "dataset"
    root.mkdir()
    parquet = root / "train.parquet"
    parquet.touch()
    sample = root / "voice.wav"
    sample.write_bytes(b"abc")
    other = tmp_path / "outside.wav"
    other.write_bytes(b"outside")
    assert local_audio(parquet, "voice.wav") == sample
    with pytest.raises(ValueError, match="outside"):
        local_audio(parquet, "../outside.wav")
    with pytest.raises(ValueError, match="outside"):
        local_audio(parquet, str(other))


def test_profile_history_no_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    settings = Settings(tmp_path / "config")
    p = settings.save_profile({"name": "Test", "host": "example.org", "port": 22,
                               "user": "alice", "password": "never-save", "passphrase": "never-save"})
    assert p["id"] and "password" not in p
    settings.save_profile({**p, "name": "Renamed"})
    assert len(settings.data["profiles"]) == 1
    settings.add_history("ssh", "/tmp/train.parquet", p)
    settings.add_history("ssh", "/tmp/train.parquet", p)
    settings.add_history("local", "/tmp/train.parquet")
    reloaded = Settings(settings.directory)
    assert len(reloaded.data["history"]) == 2
    assert reloaded.data["profiles"][0]["name"] == "Renamed"
    assert "never-save" not in settings.path.read_text()
    reloaded.remove_profile(p["id"])
    reloaded.clear_history()
    assert Settings(settings.directory).data == {"profiles": [], "history": []}


def test_corrupt_config_preserved(tmp_path):
    settings = Settings(tmp_path)
    settings.path.write_text("{not valid json", encoding="utf-8")
    loaded = Settings(tmp_path)
    assert loaded.warning
    assert list(tmp_path.glob("config-invalid-*.json"))


def test_theme_persists_without_requiring_new_settings(tmp_path):
    settings = Settings(tmp_path)
    settings.save_profile({"host": "example.org"})
    assert "theme" not in settings.data
    assert Settings(tmp_path).theme == "light"

    settings.set_theme("dark")
    reloaded = Settings(tmp_path)
    assert reloaded.theme == "dark"
    assert reloaded.data["profiles"][0]["host"] == "example.org"

    reloaded.set_theme("light")
    assert Settings(tmp_path).theme == "light"


def test_history_limit(tmp_path):
    settings = Settings(tmp_path)
    for i in range(55):
        settings.add_history("local", f"file-{i}.parquet")
    assert len(settings.data["history"]) == 50
    assert settings.data["history"][0]["path"] == "file-54.parquet"
