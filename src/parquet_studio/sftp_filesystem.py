"""Read-only DuckDB filesystem over an existing SFTP connection."""
from __future__ import annotations

from collections import OrderedDict
from contextlib import closing
from datetime import datetime, timezone
from threading import RLock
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
        self._files = {quote(file.path, safe="/="): file for file in files}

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
        with fs._lock:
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
                if missing:
                    sftp = fs.connection.open_sftp(fs.cancel)
                    # A Paramiko readv worker updates prefetch state on the
                    # handle. Keep successive batches on separate handles so
                    # a completed batch cannot interfere with the next one.
                    with closing(sftp.open(self.path, "rb")) as handle:
                        reads = handle.readv(missing, max_concurrent_prefetch_requests=32)
                        for (offset, length), data in zip(missing, reads, strict=True):
                            _check(fs.cancel)
                            if len(data) != length:
                                raise OSError(f"Remote Parquet file changed during reading: {self.path}")
                            chunks[offset] = data
                            fs._blocks[self.path, offset] = data
                            if len(fs._blocks) > fs.cache_blocks:
                                fs._blocks.popitem(last=False)
                for offset in batch:
                    left = max(0, start - offset)
                    right = min(block_size, end - offset)
                    result.extend(chunks[offset][left:right])
        return bytes(result)
