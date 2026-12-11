"""Protocol contract tests do not require DuckDB, Qt or a running SSH server."""
from io import BytesIO, StringIO
import json

import pytest
from parquet_studio.remote_worker import serve
from parquet_studio.arrays import format_array


class FakeDataset:
    calls = []
    def __init__(self, path):
        self.calls.append(("open", path))
    def describe(self):
        return {"total": 1}
    def page(self, **options):
        self.calls.append(("page", options))
        return {"rows": [["shape=(3,)", "Audio / 5 B"]], "keys": [["data", 0]]}
    def detail(self, key):
        self.calls.append(("detail", key))
        return {"array": "shape=(3,)", "audio": "Audio / 5 B"}
    def value(self, key, column, action):
        self.calls.append(("value", key, column, action))
        return [123456, 654321, 567890] if column == "array" else b"audio"
    def close(self):
        pass


def test_metadata_protocol_has_no_payload():
    FakeDataset.calls.clear()
    requests = [
        {"op": "open", "path": "/remote/data.parquet"},
        {"op": "page", "options": {}},
        {"op": "detail", "key": ["data", 0]},
        {"op": "value", "key": ["data", 0], "column": "audio", "action": "preview"},
        {"op": "value", "key": ["data", 0], "column": "array", "action": "show"},
        {"op": "value", "key": ["data", 0], "column": "audio", "action": "download"},
        {"op": "close"},
    ]
    source = StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
    out = StringIO()
    serve(source, out, FakeDataset)
    lines = out.getvalue().splitlines()
    responses = [json.loads(line) for line in lines]
    assert len(responses) == len(requests) + 1
    assert not responses[4]["ok"]
    assert all("123456" not in line and "__ps_binary_v1__" not in line for line in lines[:5])
    assert responses[5]["result"] == [123456, 654321, 567890]
    assert responses[6]["result"] == {"__ps_binary_v1__": "YXVkaW8="}
    assert [x for x in FakeDataset.calls if x[0] == "value"] == [
        ("value", ["data", 0], "array", "show"), ("value", ["data", 0], "audio", "download")]


def test_numpy_shape_and_values():
    np = pytest.importorskip("numpy")
    a = np.arange(6, dtype=np.float32).reshape(2, 3)
    output = BytesIO()
    np.save(output, a, allow_pickle=False)
    result = format_array(output.getvalue())
    assert "shape=(2, 3)" in result and "ndim=2" in result and "dtype=float32" in result
    assert "5." in result


def test_numpy_object_pickle_rejected():
    np = pytest.importorskip("numpy")
    output = BytesIO()
    np.save(output, np.array([{"x": 1}], dtype=object), allow_pickle=True)
    with pytest.raises(ValueError):
        format_array(output.getvalue())


def test_numpy_raw_dtype_shape():
    np = pytest.importorskip("numpy")
    a = np.arange(6, dtype="<i2")
    result = format_array({"data": a.tobytes(), "shape": [2, 3], "dtype": "<i2"})
    assert "shape=(2, 3)" in result and "dtype=int16" in result
