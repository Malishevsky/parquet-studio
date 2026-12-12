"""Worker-owned dataset state and local cache lifetime."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
import shutil
import tempfile

from .arrays import format_array
from .audio import AUDIO_PATH_FIELDS, OutsideAudioDirectory, audio_candidate, audio_payload, format_detail, get_value, local_audio
from .dataset import Dataset, has_json_preview, is_array_column, is_audio_column, sample_rate_column
from .row_export import save_record
from .ssh import SSHConnection, download_jsonl, fetch_audio, list_remote, remote_datasets


@dataclass
class RemoteSource:
    connection: SSHConnection
    path: str
    base: str
    origins: dict[str, str]
    cache: tempfile.TemporaryDirectory | None
    filesystem: object | None


class Service:
    def __init__(self, settings):
        self.settings = settings
        self.dataset = None
        self._ssh = None
        self._remote = None
        self.keys = []
        self.current_detail = {}
        self.current_key = None
        self.audio_dir = None
        self.audio_roots = set()

    def _require(self):
        if self.dataset is None:
            raise ValueError("Open a dataset first.")
        return self.dataset

    def _snapshot(self, dataset, result):
        return {**result, "columns": [c.public() for c in dataset.columns], "total": dataset.total,
                "fileCount": len(dataset.files), "fileSize": dataset.size}

    def _dataset_connection(self):
        return self._remote.connection if self._remote else None

    def _close_dataset(self):
        remote, self._remote = self._remote, None
        dataset, self.dataset = self.dataset, None
        try:
            if dataset:
                dataset.close()
        finally:
            if remote:
                try:
                    if remote.cache is not None:
                        remote.cache.cleanup()
                finally:
                    if remote.connection is not self._ssh:
                        remote.connection.close()

    def _replace(self, new, snapshot, remote=None):
        self._close_dataset()
        self.dataset, self._remote = new, remote
        self.audio_roots.clear()
        self.keys, self.current_detail, self.current_key = snapshot["keys"], {}, None
        return snapshot

    def _set_connection(self, connection):
        previous, self._ssh = self._ssh, connection
        if previous is not None and previous is not connection and previous is not self._dataset_connection():
            previous.close()

    def _remote_operation(self, profile, password, approved, cancel, progress, operation, status):
        from paramiko import SSHException

        def run(connection):
            if cancel.is_set():
                raise InterruptedError("Operation cancelled.")
            if not connection.sftp_ready:
                progress("Starting the SFTP subsystem...", -1)
            sftp = connection.open_sftp(cancel)
            progress(status, -1)
            try:
                with connection.cancel_sftp_reads(cancel):
                    return operation(connection, sftp)
            except Exception:
                if cancel.is_set():
                    raise InterruptedError("Operation cancelled.") from None
                raise

        for connection in (self._ssh, self._dataset_connection()):
            if connection is not None and connection.matches(profile, password):
                self._set_connection(connection)
                try:
                    return run(connection)
                except InterruptedError:
                    raise
                except TimeoutError:
                    raise
                except (SSHException, EOFError):
                    break
                except OSError:
                    if connection.active:
                        raise
                    break
        if cancel.is_set():
            raise InterruptedError("Operation cancelled.")
        progress("Connecting and signing in over SSH...", -1)
        connection = SSHConnection(profile, password, self.settings.known_hosts, approved, cancel)
        self._set_connection(connection)
        return run(connection)

    def _open_dataset(self, path, cancel, progress, remote=None, **options):
        fs = options.get("filesystem")
        status = "Reading Parquet metadata over SFTP" if fs is not None else "Reading dataset schema"
        progress(status + "…", -1)
        if fs is not None:
            fs.track_reads(cancel, progress, status)
        dataset = None
        try:
            dataset = Dataset(path, **options)
            progress("Loading the first page...", -1)
            if fs is not None:
                fs.track_reads(cancel, progress, "Loading the first page")
            snapshot = self._snapshot(dataset, dataset.page())
            if cancel.is_set(): raise InterruptedError("Operation cancelled.")
            snapshot["path"] = remote.path if remote else str(dataset.path)
            return self._replace(dataset, snapshot, remote)
        except BaseException:
            if dataset is not None:
                dataset.close()
            if cancel.is_set():
                raise InterruptedError("Operation cancelled.") from None
            raise

    def open_local(self, path, cancel, progress):
        return self._open_dataset(path, cancel, progress)

    def browse(self, profile, password, path, approved, cancel, progress):
        def browse(connection, sftp):
            try:
                result = list_remote(sftp, path)
            except TimeoutError:
                connection.reset_sftp()
                raise TimeoutError("The SFTP server did not respond while listing the directory.") from None
            if cancel.is_set():
                raise InterruptedError("Operation cancelled.")
            return result

        return self._remote_operation(profile, password, approved, cancel, progress,
                                      browse, "Reading remote directory...")

    def open_remote(self, profile, password, path, approved, cancel, progress):
        def open_dataset(connection, sftp):
            cache = None
            try:
                try:
                    remote_path, remote_base, files = remote_datasets(sftp, path, cancel)
                    jsonl = [file for file in files if file.format == "jsonl"]
                    cached_jsonl = []
                    if jsonl:
                        cache = tempfile.TemporaryDirectory(prefix="dataset-", dir=self.settings.cache)
                        cached_jsonl = download_jsonl(sftp, jsonl, remote_base,
                                                     Path(cache.name), cancel, progress)
                except InterruptedError:
                    connection.reset_sftp()
                    raise
                except TimeoutError as exc:
                    connection.reset_sftp()
                    raise TimeoutError("The SFTP server did not respond while reading dataset files.") from exc
                parquet = [file for file in files if file.format == "parquet"]
                filesystem, parquet_paths = None, []
                if parquet:
                    from .sftp_filesystem import SFTPFilesystem

                    filesystem = SFTPFilesystem(connection, parquet, cancel)
                    parquet_paths = filesystem.paths()
                origins = {path: file.path for path, file in zip(parquet_paths, parquet, strict=True)}
                origins.update({path: file.path for path, file in zip(cached_jsonl, jsonl, strict=True)})
                remote = RemoteSource(connection, remote_path, remote_base, origins, cache, filesystem)
                return self._open_dataset(remote_path, cancel, progress, remote,
                                          parquet=parquet_paths, jsonl=cached_jsonl,
                                          file_size=sum(file.size for file in files), filesystem=filesystem)
            except BaseException:
                if cache is not None:
                    cache.cleanup()
                raise

        return self._remote_operation(profile, password, approved, cancel, progress,
                                      open_dataset, "Checking remote dataset files...")

    def _query(self, cancel, method, *args, progress=None, **kwargs):
        try:
            if self._remote and self._remote.filesystem is not None:
                self._remote.filesystem.track_reads(cancel, progress)
                with self._remote.connection.cancel_sftp_reads(cancel):
                    return method(*args, **kwargs)
            return method(*args, **kwargs)
        except Exception:
            if cancel.is_set():
                raise InterruptedError("Operation cancelled.") from None
            raise

    def page(self, options, cancel, progress):
        progress("Running query (metadata only)...", -1)
        result = self._query(cancel, self._require().page, progress=progress, **options)
        if cancel.is_set(): raise InterruptedError("Operation cancelled.")
        self.keys, self.current_detail, self.current_key = result["keys"], {}, None
        return result

    def detail(self, row, cancel, progress):
        progress("Reading row metadata...", -1)
        dataset = self._require()
        key = self._row_key(row)
        result = self._query(cancel, dataset.detail, key)
        if cancel.is_set(): raise InterruptedError("Operation cancelled.")
        self.current_detail, self.current_key = result, key
        fields = []
        for c in dataset.columns:
            value = result[c.name]
            lazy = c.kind in {"array", "struct", "binary", "map"}
            array = is_array_column(c, dataset.by_name)
            show = ("Show array" if array else "Show JSON" if has_json_preview(c) else "") if value != "NULL" else ""
            audio = is_audio_column(c, dataset.by_name) or (c.kind == "binary" and not array) or (not lazy and audio_candidate(c.name, value))
            fields.append({"name": c.name, "type": c.type, "text": format_detail(value),
                           "audio": audio and value != "NULL", "show": show})
        return fields

    def _row_key(self, row):
        if not 0 <= row < len(self.keys):
            raise ValueError("Select a row on the current page.")
        return self.keys[row]

    def export_record(self, row, destination, cancel, progress, approved=""):
        dataset = self._require()
        key = self._row_key(row)
        if approved:
            self.audio_roots.add(approved)
        progress("Reading the selected record…", -1)
        values = self._query(cancel, dataset.record, key, progress=progress)
        audio_fields = {c.name for c in dataset.columns
                        if values[c.name] is not None and not is_array_column(c, dataset.by_name)
                        and (is_audio_column(c, dataset.by_name) or audio_candidate(c.name, values[c.name]))}
        structured_paths = {path for column in audio_fields
                            if isinstance(path := get_value(values[column], *AUDIO_PATH_FIELDS), str)}
        audio_fields = {column for column in audio_fields
                        if not (isinstance(values[column], str) and values[column] in structured_paths)}
        def audio_file(column, value, output):
            if rate := sample_rate_column(dataset.by_name[column], dataset.by_name):
                value = {"samples": value, "sample_rate": values[rate]}
            return self._audio_file(value, key[0], output, cancel, progress)

        return save_record(destination, values, audio_fields, audio_file, cancel, progress)

    def _value(self, column, action, cancel, progress):
        if self.current_key is None or column not in self.current_detail:
            raise ValueError("Select a row first.")
        return self._query(cancel, self._require().value, self.current_key, column, action, progress=progress)

    def show(self, column, cancel, progress):
        progress("Loading selected value...", -1)
        dataset = self._require()
        c = dataset.by_name[column]
        array = is_array_column(c, dataset.by_name)
        value = self._value(column, "show", cancel, progress)
        if cancel.is_set(): raise InterruptedError("Operation cancelled.")
        if array:
            return {"title": f"Array: {column}", "text": format_array(value, c.type)}
        text = value or "null"
        try:
            text = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
        except ValueError:
            pass
        return {"title": f"JSON: {column}", "text": text[:24000]}

    def audio(self, column, approved, cancel, progress, destination=None):
        progress("Loading selected audio only...", -1)
        action = "download" if destination else "play"
        value = self._value(column, action, cancel, progress)
        if approved:
            self.audio_roots.add(approved)
        if self.audio_dir is None:
            self.audio_dir = Path(tempfile.mkdtemp(prefix="audio-", dir=self.settings.cache))
        output = Path(tempfile.mkdtemp(prefix="clip-", dir=self.audio_dir))
        try:
            origin = self.current_key[0]
            try:
                path = self._audio_file(value, origin, output, cancel, progress)
            except (FileNotFoundError, OutsideAudioDirectory):
                fallback = self._query(cancel, self.dataset.matching_audio_column, self.current_key, column, value) if isinstance(value, str) else None
                if fallback is None:
                    raise
                embedded = self._query(cancel, self.dataset.value, self.current_key, fallback, action, progress=progress)
                path = self._audio_file(embedded, origin, output, cancel, progress)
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

    def _audio_file(self, value, origin, output, cancel, progress):
        mode, path = audio_payload(value, output)
        if mode == "file":
            return path
        remote = self._remote
        if remote is None:
            return local_audio(self.dataset.path, path, origin, self.audio_roots)

        destination = output / ("audio" + Path(path).suffix.lower())
        progress("Fetching the referenced audio file over SFTP...", -1)
        try:
            sftp = remote.connection.open_sftp(cancel)
            with remote.connection.cancel_sftp_reads(cancel):
                return fetch_audio(sftp, remote.base, path, destination, cancel,
                                   remote.origins.get(origin, ""), self.audio_roots)
        except (InterruptedError, TimeoutError):
            remote.connection.reset_sftp()
            raise
        except Exception:
            if cancel.is_set():
                raise InterruptedError("Operation cancelled.") from None
            raise

    def close(self):
        try:
            self._close_dataset()
        finally:
            try:
                self._set_connection(None)
            finally:
                if self.audio_dir:
                    shutil.rmtree(self.audio_dir, ignore_errors=True)
