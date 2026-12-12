"""Batch SFTP reads without Paramiko's background readv prefetch worker."""
from __future__ import annotations

from paramiko import SFTPClient, SFTPError
from paramiko.sftp import CMD_DATA, CMD_READ, CMD_STATUS, int64


class _Responses:
    def __init__(self):
        self.messages = {}

    def _async_response(self, kind, message, number):
        self.messages[number] = kind, message


class DatasetSFTPClient(SFTPClient):
    packet_size = 32 * 1024
    transfer_size = 32 * packet_size
    in_flight = 8

    def read_ranges(self, handle, ranges):
        parts = [(offset + start, min(self.packet_size, length - start))
                 for offset, length in ranges for start in range(0, length, self.packet_size)]
        data = bytearray()
        for start in range(0, len(parts), self.in_flight):
            batch = parts[start:start + self.in_flight]
            replies = _Responses()
            # Keep replies well below the SSH channel window. Process each
            # burst before sending more reads and assemble by request ID.
            requests = [self._async_request(replies, CMD_READ, handle.handle, int64(offset), length)
                        for offset, length in batch]
            while len(replies.messages) < len(requests):
                self._read_response()
            for request, (offset, length) in zip(requests, batch, strict=True):
                kind, message = replies.messages[request]
                if kind == CMD_STATUS:
                    self._convert_status(message)
                if kind != CMD_DATA:
                    raise SFTPError("Expected data while reading a remote file.")
                block = message.get_string()
                if len(block) < length:
                    handle.seek(offset + len(block))
                    block += handle.read(length - len(block))
                if len(block) != length:
                    raise OSError("Remote file changed during an SFTP read.")
                data.extend(block)
        position = 0
        for _, length in ranges:
            yield bytes(data[position:position + length])
            position += length

    def getfo(self, remotepath, fl, callback=None, prefetch=True, max_concurrent_prefetch_requests=None):
        if not prefetch:
            return super().getfo(remotepath, fl, callback, prefetch, max_concurrent_prefetch_requests)
        size = self.stat(remotepath).st_size
        if size is None or size < 0:
            raise OSError("The SFTP server did not report a valid file size.")
        transferred = 0
        with self.open(remotepath, "rb") as handle:
            while transferred < size:
                length = min(self.transfer_size, size - transferred)
                chunk, = self.read_ranges(handle, [(transferred, length)])
                fl.write(chunk)
                transferred += length
                if callback is not None:
                    callback(transferred, size)
            if self.stat(remotepath).st_size != size:
                raise OSError("Remote file changed during transfer.")
        return transferred
