"""Read-only DuckDB filesystem over an existing SFTP connection."""
from __future__ import annotations

from collections import OrderedDict
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from threading import RLock
from time import monotonic
from urllib.parse import quote

from fsspec import AbstractFileSystem
from fsspec.spec import AbstractBufferedFile

from .ssh import _check


class SFTPFilesystem(AbstractFileSystem):
    protocol = "studio-sftp"
    cachable = False
    block_size = 64 * 1024
    cache_blocks = 512
    read_batch = 16

    def __init__(self, connection, files, cancel):
        super().__init__()
        self.connection = connection
        self.cancel = cancel
        self._lock = RLock()
        self._blocks = OrderedDict()
        self._primed = set()
        self._files = {quote(file.path, safe="/="): file for file in files}
        self.track_reads(cancel, None)

    def track_reads(self, cancel, progress, status="Reading Parquet over SFTP"):
        self.cancel = cancel
        self._progress = progress
        self._status = status
        self._transferred = 0
        self._last_update = monotonic()

    def _received(self, amount):
        self._transferred += amount
        now = monotonic()
        if self._progress is not None and now - self._last_update >= 0.25:
            self._last_update = now
            self._progress(f"{self._status} ({self._transferred / 1024**2:.1f} MiB received)…", -1)

    def paths(self):
        return [f"{self.protocol}://{path}" for path in self._files]

    def _entry(self, path):
        key = self._strip_protocol(path)
        try:
            return self._files[key]
        except KeyError:
            raise FileNotFoundError(path) from None

    def info(self, path, **kwargs):
        file = self._entry(path)
        return {"name": self._strip_protocol(path), "size": file.size, "type": "file"}

    def modified(self, path):
        return datetime.fromtimestamp(self._entry(path).mtime or 0, timezone.utc)

    def glob(self, path, **kwargs):
        try:
            entry = self.info(path)
        except FileNotFoundError:
            return {} if kwargs.get("detail") else []
        key = entry["name"]
        return {key: entry} if kwargs.get("detail") else [key]

    def _open(self, path, mode="rb", **kwargs):
        _check(self.cancel)
        if mode != "rb":
            raise PermissionError("The remote dataset filesystem is read-only.")
        return SFTPRangeFile(self, self._entry(path))


class SFTPRangeFile(AbstractBufferedFile):
    def __init__(self, filesystem, file):
        super().__init__(filesystem, file.path, cache_type="none", size=file.size)

    def _fetch_range(self, start, end):
        fs = self.fs
        end = min(end, self.size)
        if end <= start:
            return b""
        block_size = fs.block_size
        offsets = range(start // block_size * block_size, end, block_size)
        result = bytearray()
        # Close the remote handle on the same thread that reads it. Closing it
        # from a file object's destructor can block Paramiko's transport thread.
        with fs._lock, ExitStack() as resources:
            handle = None
            for index in range(0, len(offsets), fs.read_batch):
                _check(fs.cancel)
                batch = offsets[index:index + fs.read_batch]
                chunks = {}
                missing = []
                for offset in batch:
                    key = (self.path, offset)
                    if key in fs._blocks:
                        chunks[offset] = fs._blocks[key]
                        fs._blocks.move_to_end(key)
                    else:
                        missing.append((offset, min(block_size, self.size - offset)))
                if self.path not in fs._primed and len(missing) < fs.read_batch:
                    # DuckDB reads the file magic and footer separately. Fetch
                    # both edges in the same round trip on the first cold read.
                    last = (self.size - 1) // block_size * block_size
                    companion = last if 0 in batch else 0 if last in batch else None
                    if companion is not None and companion not in batch and (self.path, companion) not in fs._blocks:
                        missing.append((companion, min(block_size, self.size - companion)))
                    fs._primed.add(self.path)
                if missing:
                    sftp = fs.connection.open_sftp(fs.cancel)
                    if handle is None:
                        handle = resources.enter_context(closing(sftp.open(self.path, "rb")))
                    try:
                        reads = sftp.read_ranges(handle, missing)
                        for (offset, length), data in zip(missing, reads, strict=True):
                            _check(fs.cancel)
                            if len(data) != length:
                                raise OSError(f"Remote Parquet file changed during reading: {self.path}")
                            fs._received(length)
                            chunks[offset] = data
                            fs._blocks[self.path, offset] = data
                            if len(fs._blocks) > fs.cache_blocks:
                                fs._blocks.popitem(last=False)
                    except TimeoutError as exc:
                        fs.connection.reset_sftp()
                        raise TimeoutError("SFTP stopped responding while reading this Parquet file.") from exc
                for offset in batch:
                    left = max(0, start - offset)
                    right = min(block_size, end - offset)
                    result.extend(chunks[offset][left:right])
        return bytes(result)
