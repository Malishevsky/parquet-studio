"""Worker-owned state. Payloads are retrieved only for explicit user actions."""
from __future__ import annotations

from pathlib import Path
import shutil
import tempfile

from paramiko import SSHException

from .arrays import format_array
from .audio import audio_candidate, audio_payload, format_detail, local_audio
from .dataset import Dataset, is_array_column, is_audio_column
from .remote import RemoteDataset
from .ssh import SSHConnection, fetch_audio, list_remote


class Service:
    def __init__(self, settings):
        self.settings = settings
        self.dataset = None
        self._ssh = None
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

    def _snapshot(self, dataset, result):
        return {**result, "columns": [c.public() for c in dataset.columns], "total": dataset.total,
                "fileCount": len(dataset.files), "fileSize": dataset.size}

    def _dataset_connection(self):
        return self.dataset.connection if isinstance(self.dataset, RemoteDataset) else None

    def _replace(self, new, snapshot):
        old_connection = self._dataset_connection()
        if self.dataset:
            self.dataset.close()
        self.dataset = new
        if old_connection is not None and old_connection is not self._ssh:
            old_connection.close()
        self.keys, self.current_detail, self.current_key = snapshot["keys"], {}, None
        return snapshot

    def _set_connection(self, connection):
        previous, self._ssh = self._ssh, connection
        if previous is not None and previous is not connection and previous is not self._dataset_connection():
            previous.close()

    def _remote_operation(self, profile, password, approved, cancel, progress, operation, status):
        def run(connection):
            if cancel.is_set():
                raise InterruptedError("Operation cancelled.")
            progress(status, -1)
            return operation(connection)

        for connection in (self._ssh, self._dataset_connection()):
            if connection is not None and connection.matches(profile, password):
                self._set_connection(connection)
                try:
                    return run(connection)
                except InterruptedError:
                    raise
                except (SSHException, EOFError):
                    break
                except OSError:
                    if connection.active:
                        raise
                    break
        if cancel.is_set():
            raise InterruptedError("Operation cancelled.")
        progress("Connecting to SSH server...", -1)
        connection = SSHConnection(profile, password, self.settings.known_hosts, approved)
        self._set_connection(connection)
        return run(connection)

    def open_local(self, path, cancel, progress):
        progress("Reading Parquet schema...", -1)
        dataset = Dataset(path)
        try:
            snapshot = self._snapshot(dataset, dataset.page())
            if cancel.is_set(): raise InterruptedError("Operation cancelled.")
            snapshot["path"] = str(dataset.path)
            return self._replace(dataset, snapshot)
        except BaseException:
            dataset.close()
            raise

    def browse(self, profile, password, path, approved, cancel, progress):
        def browse(connection):
            try:
                result = list_remote(connection.sftp, path)
            except TimeoutError:
                connection.reset_sftp()
                raise SSHException("Timed out reading the remote directory.") from None
            if cancel.is_set():
                raise InterruptedError("Operation cancelled.")
            return result

        return self._remote_operation(profile, password, approved, cancel, progress,
                                      browse, "Reading remote directory...")

    def open_remote(self, profile, password, path, approved, cancel, progress):
        def open_dataset(connection):
            dataset = RemoteDataset(connection, cancel)
            try:
                first_page = dataset.open(profile.get("python") or "python3", path)
                snapshot = self._snapshot(dataset, first_page)
                if cancel.is_set():
                    raise InterruptedError("Operation cancelled.")
                snapshot["path"] = dataset.path
                return self._replace(dataset, snapshot)
            except BaseException:
                dataset.close()
                raise

        return self._remote_operation(profile, password, approved, cancel, progress,
                                      open_dataset, "Starting read-only query worker over SSH...")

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
                if isinstance(self.dataset, RemoteDataset):
                    dest = output / ("audio" + Path(path).suffix.lower())
                    dataset = self._require(cancel)
                    try:
                        path = fetch_audio(dataset.connection.sftp, dataset.path, path, dest, cancel)
                    except (InterruptedError, TimeoutError):
                        dataset.connection.reset_sftp()
                        raise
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
        connection = self._dataset_connection()
        cached_connection, self._ssh = self._ssh, None
        try:
            if self.dataset:
                self.dataset.close()
        finally:
            self.dataset = None
            try:
                if cached_connection is not None:
                    cached_connection.close()
            finally:
                if connection is not None and connection is not cached_connection:
                    connection.close()
                if self.audio_dir:
                    shutil.rmtree(self.audio_dir, ignore_errors=True)
