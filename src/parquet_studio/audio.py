"""Bounded previews and audio extraction for common Parquet/Hugging Face audio representations."""
from __future__ import annotations

from array import array
import base64
import binascii
import json
import math
from pathlib import Path
import sys
import wave


AUDIO_SUFFIXES = {".wav", ".flac", ".mp3", ".ogg", ".opus", ".m4a", ".aac", ".aiff", ".wma", ".mp4"}
AUDIO_PATH_FIELDS = ("path", "audio_path", "audio_filepath", "wav_path", "file", "filename", "file_path")
MAX_AUDIO = 256 * 1024**2


class OutsideAudioDirectory(ValueError):
    def __init__(self, path, directory):
        self.directory = str(directory)
        super().__init__(f"Audio file is outside the dataset folder: {path}")


def get_value(value, *names):
    if not isinstance(value, dict):
        return None
    lookup = {str(k).lower(): v for k, v in value.items()}
    return next((lookup[n] for n in names if lookup.get(n) is not None), None)


def audio_candidate(name, value):
    if isinstance(value, dict):
        b = get_value(value, "bytes", "data")
        a = get_value(value, "array", "samples", "waveform")
        r = get_value(value, "sampling_rate", "sample_rate")
        p = get_value(value, *AUDIO_PATH_FIELDS)
        return (isinstance(b, (bytes, bytearray)) or _encoded_audio(b)
                or (isinstance(a, (list, tuple)) and r is not None)
                or _audio_path(p))
    if isinstance(value, (bytes, bytearray)):
        return magic_suffix(value) != ".bin" or "audio" in name.lower()
    return _audio_path(value) or _encoded_audio(value)


def _audio_path(value):
    return isinstance(value, str) and len(value) < 4096 and Path(value).suffix.lower() in AUDIO_SUFFIXES


def _encoded_audio(value):
    if not isinstance(value, str):
        return False
    if value.startswith("data:audio/"):
        return ";base64," in value[:256]
    try:
        return magic_suffix(base64.b64decode(value[:24], validate=True)) != ".bin"
    except (ValueError, binascii.Error):
        return False


def magic_suffix(data):
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE": return ".wav"
    if data[:4] == b"fLaC": return ".flac"
    if data[:4] == b"OggS": return ".ogg"
    if data[:4] == b"FORM" and data[8:12] in {b"AIFF", b"AIFC"}: return ".aiff"
    if data[:3] == b"ID3" or (len(data) > 1 and data[0] == 255 and data[1] & 224 == 224): return ".mp3"
    if data[4:8] == b"ftyp": return ".m4a"
    return ".bin"


def preview(value, depth=0):
    if depth > 4:
        return "..."
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<binary: {len(value):,} bytes>"
    if isinstance(value, str):
        return value[:12000] + (f" ... [{len(value):,} characters]" if len(value) > 12000 else "")
    if isinstance(value, (tuple, list)):
        result = [preview(x, depth + 1) for x in value[:32 if depth == 0 else 8]]
        if len(result) < len(value):
            result.append(f"... ({len(value):,} items total)")
        return result
    if isinstance(value, dict):
        result = {str(k): preview(v, depth + 1) for k, v in list(value.items())[:40]}
        if len(result) < len(value): result["..."] = f"{len(value)} fields total"
        return result
    return value if value is None or isinstance(value, (int, float, bool)) else str(value)


def format_detail(value):
    p = preview(value)
    result = p if isinstance(p, str) else json.dumps(p, ensure_ascii=False, indent=2, default=str)
    return result[:50000] + ("\n... [preview truncated]" if len(result) > 50000 else "")


def audio_payload(value, output_dir: Path):
    """Return ('file', local path) or ('reference', path stored in dataset)."""
    if value is None:
        raise ValueError("This row has no audio in the selected column.")
    if isinstance(value, str) and value.startswith(("{", '"')):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    p = get_value(value, *AUDIO_PATH_FIELDS) if isinstance(value, dict) else value
    b = get_value(value, "bytes", "data", "base64") if isinstance(value, dict) else value
    if isinstance(b, str) and (isinstance(value, dict) or _encoded_audio(b)):
        if b.startswith("data:audio/"):
            b = b.partition(",")[2]
        if len(b) > ((MAX_AUDIO + 2) // 3) * 4:
            raise ValueError("Embedded audio exceeds 256 MiB.")
        try:
            b = base64.b64decode(b, validate=True)
        except (ValueError, binascii.Error):
            if not _audio_path(p):
                raise ValueError("Embedded audio contains invalid base64 data.") from None
            b = None
    if isinstance(b, (bytes, bytearray)) and b:
        if len(b) > MAX_AUDIO: raise ValueError("Embedded audio exceeds 256 MiB.")
        suffix = magic_suffix(b)
        if suffix == ".bin" and _audio_path(p):
            suffix = Path(p).suffix.lower()
        if suffix == ".bin": raise ValueError("Unrecognized audio codec.")
        dest = output_dir / ("audio" + suffix)
        dest.write_bytes(b)
        return "file", dest
    a = get_value(value, "array", "samples", "waveform")
    r = get_value(value, "sampling_rate", "sample_rate")
    if isinstance(a, (list, tuple)) and r is not None:
        rate = int(r)
        if not 1000 <= rate <= 384000 or rate != float(r): raise ValueError("Invalid audio sample rate.")
        channels = list(a) if a and isinstance(a[0], (list, tuple)) else [a]
        if not channels or not channels[0] or len(channels) > 8 or any(len(ch) != len(channels[0]) for ch in channels):
            raise ValueError("Expected mono samples or a rectangular channels-first array (1-8 channels).")
        if len(channels[0]) * len(channels) * 2 > MAX_AUDIO: raise ValueError("Decoded audio exceeds 256 MiB.")
        pcm = array("h")
        for frame in zip(*channels):
            for sample in frame:
                x = float(sample)
                if not math.isfinite(x): x = 0.0
                # Float samples are normalized; integer samples are interpreted as signed PCM16.
                n = round(max(-1.0, min(1.0, x)) * 32767) if isinstance(sample, float) else round(max(-32768, min(32767, x)))
                pcm.append(n)
        if sys.byteorder == "big": pcm.byteswap()
        dest = output_dir / "audio.wav"
        with wave.open(str(dest), "wb") as w:
            w.setnchannels(len(channels)); w.setsampwidth(2); w.setframerate(rate); w.writeframes(pcm.tobytes())
        return "file", dest
    if _audio_path(p):
        return "reference", p
    raise ValueError("Unsupported audio representation.")


def local_audio(dataset: Path, reference: str, origin: str = "", approved=()):
    base = (dataset if dataset.is_dir() else dataset.parent).resolve()
    folders = [Path(origin).parent, base] if origin else [base]
    for folder in dict.fromkeys(folders):
        target = (folder / reference).resolve()
        if target.is_file():
            if not target.is_relative_to(base) and not any(target.is_relative_to(folder) for folder in approved):
                raise OutsideAudioDirectory(target, target.parent)
            if target.stat().st_size > MAX_AUDIO:
                raise ValueError("Invalid or oversized audio file.")
            return target
    raise FileNotFoundError(f"Audio file not found: {reference}")
