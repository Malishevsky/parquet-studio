from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")
from parquet_studio.dataset import Dataset, ident, metrics


@pytest.fixture
def dataset(tmp_path):
    path = tmp_path / "test.parquet"
    db = duckdb.connect()
    db.execute("""CREATE TABLE sample AS SELECT i AS id,
        CASE WHEN i = 3 THEN NULL ELSE 'Name_' || i::VARCHAR END AS name,
        CASE WHEN i % 2 = 0 THEN 'Hello % world' ELSE 'Привет' END AS text,
        range(i % 5 + 1) AS embedding,
        {'bytes': '\\x52\\x49\\x46\\x46'::BLOB, 'path': 'test.wav'} AS audio,
        {'array': [0.1, 0.2], 'sampling_rate': 1000} AS pcm,
        i * 0.1 AS score FROM range(30) t(i)""")
    db.execute(f"COPY sample TO '{path.as_posix()}' (FORMAT PARQUET)")
    db.close()
    d = Dataset(path)
    yield d
    d.close()


def test_schema_and_paging(dataset):
    assert dataset.total == 30
    assert dataset.by_name["embedding"].kind == "array"
    assert set(metrics(dataset.by_name["audio"])) == {"bytes"}
    assert set(metrics(dataset.by_name["pcm"])) == {"length", "seconds"}
    p = dataset.page(size=10)
    assert p["count"] == 30 and len(p["rows"]) == 10
    p2 = dataset.page(page=1, size=10)
    assert set(p["keys"]).isdisjoint(p2["keys"])
    assert dataset.detail(p["keys"][0])["id"] == 0
    last = dataset.page(page=99, size=10)
    assert last["page"] == 2
    assert [r[0] for r in last["rows"]] == [str(i) for i in range(20, 30)]


def test_literal_case_insensitive_search(dataset):
    assert dataset.page(search="HELLO", search_column="text")["count"] == 15
    assert dataset.page(search="%", search_column="text")["count"] == 15
    assert dataset.page(search="привет")["count"] == 15
    assert dataset.page(search="' OR 1=1 --")["count"] == 0
    assert dataset.page(search="test.wav", search_column="audio")["count"] == 30


def test_size_and_null_filters(dataset):
    opts = [{"column": "embedding", "op": "length >=", "value": "4"},
            {"column": "id", "op": "value <", "value": "10"}]
    result = dataset.page(filters=opts, sort_column="id", descending=True)
    assert result["count"] == 4
    assert [dataset.detail(k)["id"] for k in result["keys"]] == [9, 8, 4, 3]
    assert dataset.page(filters=[{"column": "name", "op": "is null"}])["count"] == 1
    assert dataset.page(filters=[{"column": "audio", "op": "bytes >=", "value": "4"}])["count"] == 30
    assert dataset.page(filters=[{"column": "pcm", "op": "seconds >=", "value": "0.001"}])["count"] == 30
    assert dataset.page(filters=[{"column": "text", "op": "bytes >=", "value": "12"}])["count"] == 30


def test_sort_metric_and_validation(dataset):
    result = dataset.page(sort_column="embedding", sort_metric="length", descending=True)
    lengths = [len(dataset.value(k, "embedding", "show")) for k in result["keys"]]
    assert lengths == sorted(lengths, reverse=True)
    with pytest.raises(ValueError):
        dataset.page(sort_column="id; DROP TABLE sample")
    with pytest.raises(ValueError):
        dataset.page(filters=[{"column": "embedding", "op": "length >=", "value": "-2"}])
    with pytest.raises(ValueError):
        dataset.page(filters=[{"column": "embedding", "op": "length >=", "value": "1 OR 1=1"}])
    assert dataset.total == 30


def test_filename_collision(tmp_path):
    path = tmp_path / "collision.parquet"
    with duckdb.connect() as db:
        db.execute(f"COPY (SELECT i AS id, 'name' AS filename, i+10 AS file_row_number FROM range(12) t(i)) TO '{path.as_posix()}' (FORMAT PARQUET)")
    d = Dataset(path)
    try:
        result = d.page(sort_column="id", descending=True)
        row = d.detail(result["keys"][0])
        assert row == {"id": 11, "filename": "name", "file_row_number": 21}
    finally:
        d.close()


def test_directory_union(tmp_path):
    for part in ("en", "ru"):
        folder = tmp_path / f"lang={part}"
        folder.mkdir()
        path = folder / "data.parquet"
        with duckdb.connect() as db:
            columns = "1 AS id, 'English' AS text" if part == "en" else "2 AS id, 'Russian' AS text, 0.5 AS score"
            db.execute(f"COPY (SELECT {columns}) TO '{path.as_posix()}' (FORMAT PARQUET)")
    d = Dataset(tmp_path)
    try:
        assert len(d.files) == 2 and d.total == 2
        assert {"id", "text", "score", "lang"}.issubset(d.by_name)
        assert len(d.page()["keys"]) == 2
    finally:
        d.close()


def test_empty_and_quoted_names(tmp_path):
    path = tmp_path / "empty.parquet"
    with duckdb.connect() as db:
        column = ident('a"b')
        db.execute(f"COPY (SELECT 1 AS {column} WHERE FALSE) TO '{path.as_posix()}' (FORMAT PARQUET)")
    d = Dataset(path)
    try:
        assert d.total == 0
        assert d.page(sort_column='a"b')["rows"] == []
    finally:
        d.close()


def test_payload_is_lazy(dataset):
    row = dataset.page(size=10)["keys"][0]
    metadata = dataset.detail(row)
    assert metadata["embedding"] == "Array shape=(1,)"
    assert metadata["audio"].startswith("Audio / 4 B")
    assert isinstance(metadata["pcm"], str) and "shape=" in metadata["pcm"]
    assert not any(isinstance(v, (bytes, list, tuple, dict)) for v in metadata.values())
    assert dataset.value(row, "embedding", "show") == [0]
    assert isinstance(dataset.value(row, "audio", "play")["bytes"], bytes)
    with pytest.raises(ValueError):
        dataset.value(row, "audio", "show")
    with pytest.raises(ValueError):
        dataset.value(row, "embedding", "preview")


def test_multidimensional_shapes(tmp_path):
    path = tmp_path / "shape.parquet"
    with duckdb.connect() as db:
        db.execute(f"COPY (SELECT [[1,2,3],[4,5,6]] AS matrix, [[1],[2,3]] AS ragged, "
                   f"[]::INTEGER[][] AS empty_matrix, [[[1,2],[3,4]],[[5,6],[7,8]]] AS cube) TO '{path.as_posix()}' (FORMAT PARQUET)")
    d = Dataset(path)
    try:
        row = d.detail(d.page()["keys"][0])
        assert row["matrix"] == "Array shape=(2, 3)"
        assert row["ragged"] == "Array shape=(2, ragged)"
        assert row["empty_matrix"] == "Array shape=(0, ?)"
        assert row["cube"] == "Array shape=(2, 2, 2)"
        assert d.page(filters=[{"column": "matrix", "op": "elements =", "value": "6"}])["count"] == 1
        assert d.page(filters=[{"column": "cube", "op": "ndim =", "value": "3"}])["count"] == 1
    finally:
        d.close()


def test_binary_shape_metadata(tmp_path):
    path = tmp_path / "tensor.parquet"
    with duckdb.connect() as db:
        db.execute(f"COPY (SELECT '\\x01'::BLOB AS embedding, [1, 2, 3] AS embedding_shape) TO '{path.as_posix()}' (FORMAT PARQUET)")
    d = Dataset(path)
    try:
        p = d.page()
        assert "shape=[1, 2, 3]" in p["rows"][0][0]
        assert isinstance(d.detail(p["keys"][0])["embedding"], str)
        assert d.value(p["keys"][0], "embedding", "show") == b"\x01"
    finally:
        d.close()


def test_real_worker_metadata_and_explicit_value(dataset):
    import json
    import subprocess
    import sys
    from parquet_studio.remote import BOOTSTRAP, sources
    p = subprocess.Popen([sys.executable, "-u", "-c", BOOTSTRAP], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        def exchange(payload):
            p.stdin.write(json.dumps(payload) + "\n")
            p.stdin.flush()
            line = p.stdout.readline()
            assert line, "Worker exited"
            result = json.loads(line)
            assert result["ok"], result
            return result["result"]
        assert exchange(sources()) == "parquet-studio-rpc-v1"
        metadata, first_page = exchange({"op": "open", "path": str(dataset.path), "first_page": True})
        assert metadata["total"] == 30
        assert first_page == exchange({"op": "page", "options": {}})
        page = exchange({"op": "page", "options": {"size": 10}})
        key = page["keys"][0]
        metadata = exchange({"op": "detail", "key": key})
        assert metadata["embedding"] == "Array shape=(1,)"
        assert isinstance(metadata["audio"], str)
        assert exchange({"op": "value", "key": key, "column": "embedding", "action": "show"}) == [0]
        assert exchange({"op": "value", "key": key, "column": "audio", "action": "play"})["bytes"]["__ps_binary_v1__"]
        exchange({"op": "close"})
        p.wait(timeout=10)
        assert p.returncode == 0
    finally:
        if p.poll() is None:
            p.kill()
            p.wait(timeout=10)
