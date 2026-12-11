"""SSH RPC client. Browsing never stages Parquet files or downloads payloads."""
from __future__ import annotations

import base64
import json
from pathlib import Path
import select
import shlex
import posixpath
import time

from .dataset import Column

BOOTSTRAP = '''import json, sys, types, traceback
try:
    sources = json.loads(sys.stdin.readline())
    m = types.ModuleType("dataset")
    sys.modules["dataset"] = m
    exec(compile(sources["dataset"], "dataset.py", "exec"), m.__dict__)
    w = types.ModuleType("remote_worker")
    sys.modules["remote_worker"] = w
    exec(compile(sources["worker"], "remote_worker.py", "exec"), w.__dict__)
except Exception as exc:
    print(json.dumps({"ok": False, "error": "Remote Python requires DuckDB (>=1.3,<2): " + str(exc)}), flush=True)
    sys.exit(1)
w.serve()
'''
MAX_RESPONSE = 384 * 1024**2


def sources():
    directory = Path(__file__).parent
    if (directory / "_remote").is_dir():
        directory = directory / "_remote"
    return {"dataset": (directory / "dataset.py").read_text(encoding="utf-8"),
            "worker": (directory / "remote_worker.py").read_text(encoding="utf-8")}


def decode_value(value):
    if set(value) == {"__ps_binary_v1__"}:
        return base64.b64decode(value["__ps_binary_v1__"], validate=True)
    return value


class RemoteDataset:
    def __init__(self, connection, cancel):
        self.cancel = cancel
        self.channel = None
        self.connection = connection
        self.buffer = bytearray()
        self.errors = bytearray()

    def open(self, python, path):
        normalized = self.connection.sftp.normalize(path or ".")
        if python.startswith("~/"):
            python = posixpath.join(self.connection.sftp.normalize("."), python[2:])
        if self.cancel.is_set():
            raise InterruptedError("Operation cancelled.")
        self.channel = self.connection.open_session()
        self.channel.settimeout(30)
        # Quote the executable as one POSIX path.
        self.channel.exec_command(shlex.quote(python) + " -u -c " + shlex.quote(BOOTSTRAP))
        self._send(sources())
        if self._receive() != "parquet-studio-rpc-v1":
            raise RuntimeError("Invalid remote worker handshake.")
        meta, first_page = self._rpc("open", path=normalized, first_page=True)
        self.path = meta["path"]
        self.files, self.total, self.size = meta["files"], meta["total"], meta["size"]
        self.columns = [Column(c["name"], c["type"], c["kind"], tuple(tuple(f) for f in c["fields"]))
                        for c in meta["columns"]]
        self.by_name = {c.name: c for c in self.columns}
        return first_page

    def set_cancel(self, cancel):
        self.cancel = cancel

    def _send(self, payload):
        if not self.channel or self.channel.closed:
            raise ConnectionError("Remote session closed. Reopen the dataset.")
        self.channel.sendall((json.dumps(payload, ensure_ascii=True) + "\n").encode("utf-8"))

    def _receive(self, payload=False):
        # Wait for data immediately, with a bounded wait to notice cancellation.
        last_data = time.monotonic()
        scan_from = 0
        while True:
            if self.cancel.is_set():
                self.channel.close()
                raise InterruptedError("Remote operation cancelled. Reopen the dataset to reconnect.")
            newline = self.buffer.find(b"\n", scan_from)
            if newline >= 0:
                line = bytes(self.buffer[:newline])
                del self.buffer[:newline + 1]
                try:
                    message = json.loads(line, object_hook=decode_value if payload else None)
                except ValueError as exc:
                    raise RuntimeError("Invalid remote protocol output (check SSH shell startup output).") from exc
                if not message.get("ok"):
                    raise RuntimeError(message.get("error", "Remote query failed."))
                return message["result"]
            scan_from = len(self.buffer)
            if self.channel.recv_stderr_ready():
                self.errors.extend(self.channel.recv_stderr(32768))
                self.errors = self.errors[-8192:]
            if self.channel.recv_ready():
                chunk = self.channel.recv(256 * 1024)
                self.buffer.extend(chunk)
                last_data = time.monotonic()
                if len(self.buffer) > MAX_RESPONSE:
                    self.channel.close()
                    raise ValueError("Selected response exceeds 384 MiB. Reopen the dataset.")
            elif self.channel.closed or self.channel.eof_received or self.channel.exit_status_ready():
                message = self.errors.decode("utf-8", errors="replace").strip()
                raise ConnectionError("Remote worker exited. Check Python/DuckDB and SSH exec permissions. " + message)
            elif time.monotonic() - last_data > 600:
                self.channel.close()
                raise TimeoutError("Remote query timed out. Reopen the dataset.")
            else:
                select.select([self.channel], [], [], 0.1)

    def _rpc(self, op, **kwargs):
        self._send({"op": op, **kwargs})
        return self._receive(payload=op == "value")

    def page(self, **options):
        return self._rpc("page", options=options)

    def detail(self, key):
        return self._rpc("detail", key=key)

    def value(self, key, column, action):
        return self._rpc("value", key=key, column=column, action=action)

    def close(self):
        if self.channel is not None:
            self.channel.close()
            self.channel = None
