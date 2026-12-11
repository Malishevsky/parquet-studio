"""Read-only JSON-lines RPC worker; runs in the user's Python over SSH.

Only `value` can return a complex cell. No server installation or temp dataset
is created by the app. The server requires Python and DuckDB.
"""
from __future__ import annotations

import base64
import json
import sys

MAX_BINARY = 256 * 1024**2


def wire_default(value):
    if isinstance(value, (bytes, bytearray, memoryview)):
        if len(value) > MAX_BINARY:
            raise ValueError("Selected binary value exceeds 256 MiB.")
        return {"__ps_binary_v1__": base64.b64encode(value).decode("ascii")}
    return str(value)


def emit(out, payload):
    line = json.dumps(payload, ensure_ascii=True, default=wire_default, separators=(",", ":"))
    out.write(line + "\n")
    out.flush()


def serve(source=sys.stdin, out=sys.stdout, dataset_factory=None):
    if dataset_factory is None:
        if __package__:
            from .dataset import Dataset
        else:
            from dataset import Dataset
        dataset_factory = Dataset
    dataset = None
    try:
        emit(out, {"ok": True, "result": "parquet-studio-rpc-v1"})
        for line in source:
            try:
                request = json.loads(line)
                op = request["op"]
                if op == "open":
                    if dataset is not None:
                        dataset.close()
                    dataset = None
                    dataset = dataset_factory(request["path"])
                    result = dataset.describe()
                    if request.get("first_page"):
                        result = result, dataset.page()
                elif op == "close":
                    emit(out, {"ok": True, "result": None})
                    break
                elif dataset is None:
                    raise ValueError("Open a dataset first.")
                elif op == "page":
                    result = dataset.page(**request["options"])
                elif op == "detail":
                    result = dataset.detail(request["key"])
                elif op == "value":
                    if request.get("action") not in {"show", "play", "download"}:
                        raise ValueError("A payload requires an explicit Show, Play, or Download action.")
                    result = dataset.value(request["key"], request["column"], request["action"])
                else:
                    raise ValueError("Unsupported operation.")
                emit(out, {"ok": True, "result": result})
            except Exception as exc:
                emit(out, {"ok": False, "error": str(exc)})
    finally:
        if dataset is not None:
            dataset.close()
