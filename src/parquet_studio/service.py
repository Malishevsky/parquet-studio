"""Worker-owned state. Payloads are retrieved only for explicit user actions."""
from __future__ import annotations

from pathlib import Path
import shutil
import tempfile

from .arrays import format_array
from .audio import audio_candidate, audio_payload, format_detail, local_audio
from .dataset import Dataset, is_array_column, is_audio_column
from .remote import RemoteDataset
from .ssh import connect, fetch_audio, list_remote


class Service:
    def __init__(self, settings):
        self.settings = settings
        self.dataset = None
        self.profile = None
        self.password = ""
        self.remote_path = ""
        self.keys = []
        self.current_detail = {}
        self.current_key = None
        self.audio_dir = None

    def _require(self, cancel=None):
        if self.dataset is None:
            raise ValueError("Open a dataset first.")
        if isinstance(self.dataset, RemoteDataset) and cancel is not None:
            self.dataset.set_cancel(cancel)
        return self.dataset

    def _snapshot(self, dataset):
        result = dataset.page()
        return {**result, "columns": [c.public() for c in dataset.columns], "total": dataset.total,
                "fileCount": len(dataset.files), "fileSize": dataset.size}

    def _replace(self, new, snapshot, profile=None, password="", remote_path=""):
        if self.dataset:
            self.dataset.close()
        self.dataset = new
        self.profile, self.password, self.remote_path = profile, password, remote_path
        self.keys, self.current_detail, self.current_key = snapshot["keys"], {}, None
        return snapshot

    def open_local(self, path, cancel, progress):
        progress("Reading Parquet schema...", -1)
        dataset = Dataset(path)
        try:
            snapshot = self._snapshot(dataset)
            if cancel.is_set(): raise InterruptedError("Operation cancelled.")
            snapshot["path"] = str(dataset.path)
            return self._replace(dataset, snapshot)
        except BaseException:
            dataset.close()
            raise

    def browse(self, profile, password, path, approved, cancel, progress):
        progress("Connecting to SSH server...", -1)
        with connect(profile, password, self.settings.known_hosts, approved) as sftp:
            if cancel.is_set(): raise InterruptedError("Operation cancelled.")
            return list_remote(sftp, path)

    def open_remote(self, profile, password, path, approved, cancel, progress):
        progress("Starting read-only query worker over SSH...", -1)
        dataset = RemoteDataset(profile, password, path, self.settings.known_hosts, approved, cancel)
        try:
            snapshot = self._snapshot(dataset)
            if cancel.is_set(): raise InterruptedError("Operation cancelled.")
            snapshot["path"] = dataset.path
            return self._replace(dataset, snapshot, profile, password, dataset.path)
        except BaseException:
            dataset.close()
            raise

    def page(self, options, cancel, progress):
        progress("Running query (metadata only)...", -1)
        result = self._require(cancel).page(**options)
        if cancel.is_set(): raise InterruptedError("Operation cancelled.")
        self.keys, self.current_detail, self.current_key = result["keys"], {}, None
        return result

    def detail(self, row, cancel, progress):
        progress("Reading row metadata...", -1)
        if not 0 <= row < len(self.keys): raise ValueError("Select a row on the current page.")
        dataset = self._require(cancel)
        key = self.keys[row]
        result = dataset.detail(key)
        if cancel.is_set(): raise InterruptedError("Operation cancelled.")
        self.current_detail, self.current_key = result, key
        fields = []
        for c in dataset.columns:
            value = result[c.name]
            lazy = c.kind in {"array", "struct", "binary", "map"}
            show = is_array_column(c, dataset.by_name)
            audio = is_audio_column(c) or (c.kind == "binary" and not show) or (not lazy and audio_candidate(c.name, value))
            fields.append({"name": c.name, "type": c.type, "text": format_detail(value),
                           "audio": audio and value != "NULL", "show": show and value != "NULL"})
        return fields

    def _value(self, column, action, cancel):
        if self.current_key is None or column not in self.current_detail:
            raise ValueError("Select a row first.")
        return self._require(cancel).value(self.current_key, column, action)

    def show(self, column, cancel, progress):
        progress("Loading selected array only...", -1)
        dataset = self._require(cancel)
        if not is_array_column(dataset.by_name[column], dataset.by_name):
            raise ValueError("Select an array/tensor field.")
        value = self._value(column, "show", cancel)
        if cancel.is_set(): raise InterruptedError("Operation cancelled.")
        return {"name": column, "text": format_array(value, dataset.by_name[column].type)}

    def audio(self, column, approved, cancel, progress, destination=None):
        progress("Loading selected audio only...", -1)
        value = self._value(column, "download" if destination else "play", cancel)
        if self.audio_dir is None:
            self.audio_dir = Path(tempfile.mkdtemp(prefix="audio-", dir=self.settings.cache))
        output = Path(tempfile.mkdtemp(prefix="clip-", dir=self.audio_dir))
        try:
            mode, path = audio_payload(value, output)
            if mode == "reference":
                if self.profile:
                    dest = output / ("audio" + Path(path).suffix.lower())
                    dataset = self._require(cancel)
                    path = fetch_audio(dataset.sftp, self.remote_path, path, dest, cancel)
                else:
                    path = local_audio(self.dataset.path, path)
            if cancel.is_set(): raise InterruptedError("Operation cancelled.")
            if destination:
                target = Path(destination)
                if not target.suffix:
                    target = target.with_suffix(Path(path).suffix)
                # Refuse to overwrite a file silently, including an original dataset/audio file.
                with Path(path).open("rb") as source, target.open("xb") as out:
                    shutil.copyfileobj(source, out)
                shutil.rmtree(output, ignore_errors=True)
                return str(target)
            return str(path)
        except BaseException:
            shutil.rmtree(output, ignore_errors=True)
            raise

    def close(self):
        if self.dataset: self.dataset.close()
        if self.audio_dir: shutil.rmtree(self.audio_dir, ignore_errors=True)
        self.password = ""
