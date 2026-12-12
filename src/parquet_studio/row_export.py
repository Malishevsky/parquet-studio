"""Write a complete dataset record and its media attachments."""
from __future__ import annotations

from itertools import count
import json
import math
import os
from pathlib import Path
import re
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from .audio import get_value


def _check(cancel):
    if cancel.is_set():
        raise InterruptedError("Record download cancelled.")


def _contains_payload(value):
    if isinstance(value, (list, tuple, bytes, bytearray, memoryview)):
        return True
    return isinstance(value, dict) and any(_contains_payload(child) for child in value.values())


def _open_destination(directory, name, suffix):
    for number in count(1):
        extra = "" if number == 1 else f"-{number}"
        path = directory / f"{name}{extra}{suffix}"
        try:
            return path, path.open("xb")
        except FileExistsError:
            continue


def _write_json(output, value, cancel):
    encoder = json.JSONEncoder(ensure_ascii=False, indent=2, allow_nan=False)
    for part in encoder.iterencode(value):
        _check(cancel)
        output.write(part.encode("utf-8"))
    output.write(b"\n")


def _write_attachment(archive, name, source, cancel):
    with source.open("rb") as input_file, archive.open(name, "w", force_zip64=True) as output:
        while chunk := input_file.read(1024 * 1024):
            _check(cancel)
            output.write(chunk)


def _portable(value, write_binary):
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"file": write_binary(value)}
    if isinstance(value, dict):
        return {str(key): _portable(child, write_binary) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_portable(child, write_binary) for child in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def save_record(directory, dataset_name, row_number, values, audio_fields, audio_file, cancel, progress):
    directory = Path(directory)
    stem = re.sub(r"[^\w-]+", "-", dataset_name, flags=re.UNICODE).strip("-_")[:64] or "dataset"
    name = f"{stem}-record-{row_number}"
    archive_needed = bool(audio_fields) or _contains_payload(values)
    _check(cancel)
    temporary = tempfile.NamedTemporaryFile(prefix=".parquet-studio-", suffix=".part", dir=directory, delete=False)
    temporary_path = Path(temporary.name)
    try:
        with temporary as output:
            if archive_needed:
                missing_audio = _write_archive(output, values, audio_fields, audio_file, cancel, progress)
            else:
                _write_json(output, _portable(values, None), cancel)
                missing_audio = 0
        _check(cancel)
        target, reservation = _open_destination(directory, name, ".zip" if archive_needed else ".json")
        try:
            reservation.close()
            os.replace(temporary_path, target)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
    finally:
        temporary_path.unlink(missing_ok=True)
    return {"path": str(target), "missing_audio": missing_audio}


def _write_archive(output, values, audio_fields, audio_file, cancel, progress):
    binary_index = count(1)
    metadata, attachments = {}, {}
    with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=3) as archive:
        def write_binary(value):
            index = next(binary_index)
            suffix = ".npy" if bytes(value[:6]) == b"\x93NUMPY" else ".bin"
            name = f"binary/{index:03d}{suffix}"
            data = memoryview(value)
            with archive.open(name, "w", force_zip64=True) as entry:
                for start in range(0, len(data), 1024 * 1024):
                    _check(cancel)
                    entry.write(data[start:start + 1024 * 1024])
            return name

        for index, (column, value) in enumerate(values.items(), 1):
            _check(cancel)
            audio_name, audio_blob = None, None
            if column in audio_fields:
                progress("Collecting audio for the record…", -1)
                with tempfile.TemporaryDirectory(prefix="record-audio-") as directory:
                    try:
                        source = audio_file(value, Path(directory))
                    except (ValueError, FileNotFoundError, PermissionError) as exc:
                        attachments[column] = {"error": str(exc)}
                    else:
                        audio_name = f"audio/{index:03d}{source.suffix.lower()}"
                        _write_attachment(archive, audio_name, source, cancel)
                        audio_blob = get_value(value, "bytes", "data") if isinstance(value, dict) else value
                        attachments[column] = {"file": audio_name}

            def attachment_for(data):
                return audio_name if audio_name and data and data is audio_blob else write_binary(data)

            metadata[column] = _portable(value, attachment_for)
        progress("Writing the record archive…", -1)
        with archive.open("record.json", "w", force_zip64=True) as entry:
            _write_json(entry, metadata, cancel)
        if attachments:
            with archive.open("audio.json", "w") as entry:
                _write_json(entry, attachments, cancel)
    return sum("error" in attachment for attachment in attachments.values())
