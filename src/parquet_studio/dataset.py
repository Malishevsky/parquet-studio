"""Read-only Parquet queries. Only validated identifiers and bound values enter SQL."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path, PurePosixPath
import re
from typing import Any

from .audio import AUDIO_PATH_FIELDS

def ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def kind_of(type_name: str) -> str:
    t = type_name.upper()
    if re.search(r"\[\d*\]$", t):
        return "array"
    if t.startswith("STRUCT("):
        return "struct"
    if t.startswith("MAP("):
        return "map"
    if t in {"VARCHAR", "CHAR", "UUID", "JSON"} or t.startswith("ENUM("):
        return "text"
    if t in {"BLOB", "BIT", "VARBINARY"}:
        return "binary"
    if t.startswith(("DECIMAL", "NUMERIC")) or t in {
        "TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT",
        "UINTEGER", "UBIGINT", "UHUGEINT", "FLOAT", "DOUBLE", "REAL", "BIGNUM", "VARINT",
    }:
        return "number"
    return "scalar"


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    kind: str
    fields: tuple[tuple[str, str], ...] = ()

    def field(self, *names: str) -> tuple[str, str] | None:
        return next(((n, t) for n, t in self.fields if n.lower() in names), None)

    def public(self) -> dict:
        return {"name": self.name, "type": self.type, "kind": self.kind,
                "metrics": list(metrics(self)), "searchable": bool(text_exprs(self))}


def field_sql(c: Column, names: tuple[str, ...]) -> tuple[str, str] | None:
    f = c.field(*names)
    if f is None:
        return None
    # Struct names come from DuckDB's schema, but still quote them as SQL strings.
    return f"struct_extract({ident(c.name)}, '{f[0].replace(chr(39), chr(39)*2)}')", f[1]


def array_dimensions(t: str) -> list[str]:
    dims = []
    while kind_of(t) == "array":
        match = re.search(r"\[(\d*)\]$", t)
        dims.append(match.group(1))
        t = t[:match.start()]
    return dims


def elements_sql(q: str, t: str, depth=0) -> str:
    inner = re.sub(r"\[\d*\]$", "", t)
    if kind_of(inner) != "array":
        return f"array_length({q})"
    var = f"ps_element_{depth}"
    return (f"CASE WHEN {q} IS NULL THEN NULL ELSE "
            f"COALESCE(list_sum(list_transform({q}, lambda {var}: {elements_sql(var, inner, depth + 1)})), 0) END")


def metrics(c: Column) -> dict[str, str]:
    q = ident(c.name)
    result = {}
    if c.kind == "number":
        result["value"] = q
    elif c.kind == "text":
        result["length"] = f"length(CAST({q} AS VARCHAR))"
        result["bytes"] = f"octet_length(encode(CAST({q} AS VARCHAR)))"
    elif c.kind == "array":
        result["length"] = f"array_length({q})"
        dims = array_dimensions(c.type)
        if 1 < len(dims) <= 4:
            result["elements"] = elements_sql(q, c.type)
        result["ndim"] = f"CASE WHEN {q} IS NULL THEN NULL ELSE {len(dims)} END"
    elif c.kind == "binary" and c.type.upper() in {"BLOB", "VARBINARY"}:
        result["bytes"] = f"octet_length({q})"
    elif c.kind == "map":
        result["length"] = f"cardinality({q})"
    elif c.kind == "struct":
        b = field_sql(c, ("bytes", "data"))
        a = field_sql(c, ("array", "samples", "waveform"))
        r = field_sql(c, ("sampling_rate", "sample_rate"))
        if b and kind_of(b[1]) == "binary" and b[1].upper() != "BIT":
            result["bytes"] = f"octet_length({b[0]})"
        if a and kind_of(a[1]) == "array":
            # HF Audio stores a mono array or a channels-first matrix.
            samples = (f"array_length({a[0]}[1])" if kind_of(re.sub(r"\[\d*\]$", "", a[1])) == "array"
                       else f"array_length({a[0]})")
            result["length"] = samples
            if r and kind_of(r[1]) == "number":
                result["seconds"] = f"({samples}::DOUBLE / NULLIF({r[0]}, 0))"
    return result


def text_exprs(c: Column) -> list[str]:
    if c.kind in {"text", "number", "scalar"}:
        return [f"CAST({ident(c.name)} AS VARCHAR)"]
    if c.kind == "struct":
        return [f"CAST(struct_extract({ident(c.name)}, '{n.replace(chr(39), chr(39)*2)}') AS VARCHAR)"
                for n, t in c.fields if kind_of(t) == "text"]
    # Text lists are searchable; numeric embeddings and blobs are not converted to text.
    if c.kind == "array" and re.fullmatch(r"VARCHAR(?:\[\d*\])+", c.type.upper()):
        return [f"CAST({ident(c.name)} AS VARCHAR)"]
    return []


def array_shape_sql(q: str, t: str, depth=0) -> str:
    """Return dimensions only; no list elements are projected to the client.

    DuckDB may scan encoded list pages to derive variable dimensions. Empty and
    ragged inner dimensions are explicitly distinguished from rectangular ones.
    """
    inner = re.sub(r"\[\d*\]$", "", t)
    outer = f"array_length({q})::VARCHAR"
    if kind_of(inner) != "array" or depth >= 3:
        return outer + (" || ', ...'" if kind_of(inner) == "array" else "")
    var = f"ps_dim_{depth}"
    dims = array_shape_sql(var, inner, depth + 1)
    first_dims = array_shape_sql(f"({q})[1]", inner, depth + 1)
    all_dims = f"list_transform({q}, lambda {var}: COALESCE({dims}, '?'))"
    fixed = re.findall(r"\[(\d*)\]", inner)
    empty = ", ".join(x or "?" for x in reversed(fixed)) or "?"
    return (f"({outer} || ', ' || CASE WHEN array_length({q}) = 0 THEN '{empty}' "
            f"WHEN list_unique({all_dims}) = 1 THEN COALESCE({first_dims}, '?') "
            "ELSE 'ragged' END)")


def shape_metadata(c: Column, columns: dict[str, Column]) -> str | None:
    # Prefer separately stored shape metadata: this avoids deriving dimensions from list values.
    for suffix in ("_shape", "_dimensions"):
        col = columns.get(c.name + suffix)
        if col and col.kind in {"array", "text"}:
            return f"'shape=' || CAST({ident(col.name)} AS VARCHAR)"
    if c.kind == "array":
        dims = array_dimensions(c.type)
        if dims and all(dims):
            shape = ", ".join(dims) + ("," if len(dims) == 1 else "")
            return f"'shape=({shape})'"
        suffix = ",)" if len(dims) == 1 else ")"
        return "'shape=(' || " + array_shape_sql(ident(c.name), c.type) + f" || '{suffix}'"
    if c.kind == "struct":
        field = field_sql(c, ("shape", "dimensions"))
        if field and kind_of(field[1]) in {"array", "text"}:
            return f"'shape=' || CAST({field[0]} AS VARCHAR)"
        field = field_sql(c, ("array", "values", "tensor", "samples", "waveform", "data"))
        if field and kind_of(field[1]) == "array":
            return f"'shape=(' || {array_shape_sql(field[0], field[1])} || ')'"
    return None


def sample_rate_column(c: Column, columns: dict[str, Column]) -> str | None:
    if c.kind != "array" or c.name.casefold() not in {"audio", "waveform", "samples", "pcm", "audio_samples"}:
        return None
    names = {name.casefold(): name for name, column in columns.items() if column.kind == "number"}
    return next((names[name] for name in ("sampling_rate", "sample_rate", "audio_sample_rate") if name in names), None)


def is_audio_column(c: Column, columns: dict[str, Column] | None = None) -> bool:
    name = c.name.casefold()
    if c.kind == "struct":
        return (c.field("sampling_rate", "sample_rate") is not None and c.field("array", "samples", "waveform") is not None
                or c.field("path") is not None and c.field("bytes", "data") is not None
                or c.field("audio_path", "audio_filepath", "wav_path") is not None
                or any(x in name for x in ("audio", "waveform", "speech", "sound")))
    if c.kind == "binary":
        return any(x in name for x in ("audio", "waveform", "speech", "sound", "wav", "mp3"))
    if c.kind == "array":
        return bool(columns and sample_rate_column(c, columns))
    return c.kind == "text" and name in {
        "audio", "audio_data", "audio_bytes", "audio_base64", "audio_b64", "wav", "mp3", "flac",
    }


def is_array_column(c: Column, columns: dict[str, Column]) -> bool:
    if is_audio_column(c, columns):
        return False
    if c.kind == "array":
        return True
    if c.kind == "binary":
        return shape_metadata(c, columns) is not None or any(x in c.name.casefold() for x in ("numpy", "npy", "embedding", "tensor", "array", "features"))
    if c.kind != "struct":
        return False
    data = c.field("array", "values", "tensor", "data")
    return bool((data and kind_of(data[1]) in {"array", "binary"}) or shape_metadata(c, columns))


def has_json_preview(c: Column) -> bool:
    return c.type == "JSON" or (c.kind in {"struct", "map"} and not is_audio_column(c))


def preview_expr(c: Column, columns: dict[str, Column] | None = None, *, defer_payloads=False) -> str:
    if defer_payloads:
        if is_audio_column(c, columns):
            return "'Audio (on demand)'"
        if c.kind in {"array", "binary", "struct", "map"}:
            return f"'{c.kind.capitalize()} (on demand)'"
    q = ident(c.name)
    shape = shape_metadata(c, columns or {})
    if c.kind == "array":
        body = f"'Array ' || COALESCE(({shape}), 'shape: unknown')"
    elif c.kind == "binary" and "BIT" != c.type.upper():
        body = f"'Binary (' || octet_length({q})::VARCHAR || ' B)'"
    elif c.kind == "struct":
        body = "'Audio'" if is_audio_column(c) else "'Struct'"
        for k, label in (("bytes", " B"), ("length", " samples")):
            if k in metrics(c):
                body += f" || COALESCE(' / ' || ({metrics(c)[k]})::VARCHAR || '{label}', '')"
    elif c.kind == "map":
        body = f"'Map [' || cardinality({q})::VARCHAR || ']'"
    else:
        body = f"left(CAST({q} AS VARCHAR), 240)"
    if c.kind in {"binary", "struct"} and shape:
        body += f" || COALESCE(' / ' || ({shape}), '')"
    elif c.kind == "binary" and is_array_column(c, columns or {}):
        body += " || ' / shape: unavailable until Show'"
    return f"CASE WHEN {q} IS NULL THEN 'NULL' ELSE {body} END"


def dataset_format(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    if suffix in {".parquet", ".pq"}:
        return "parquet"
    if suffix in {".jsonl", ".ndjson"}:
        return "jsonl"
    return ""


def dataset_files(path: Path) -> list[str]:
    path = path.expanduser().resolve(strict=True)
    if path.is_file() and dataset_format(path):
        return [str(path)]
    if path.is_dir():
        files = sorted(str(p) for p in path.rglob("*") if dataset_format(p) and p.is_file())
        if files:
            return files
    raise ValueError("Select a Parquet or JSONL file, or a directory containing supported datasets.")


def hive_partitioning_enabled(files: list[str]) -> bool:
    """Enable Hive columns only for a consistent key=value directory layout.

    DuckDB's Python read_parquet API defaults to False, and forcing True on
    mixed partition layouts raises a Hive partition mismatch error.
    """
    def keys(file: str) -> frozenset[str]:
        return frozenset(key for part in Path(file).parent.parts
                         for key, sep, value in [part.partition("=")]
                         if sep and key and value)

    if not files:
        return False
    first = keys(files[0])
    return bool(first) and all(keys(file) == first for file in files[1:])


class Dataset:
    def __init__(self, path: str | Path, *, parquet=None, jsonl=None, file_size=None, filesystem=None):
        import duckdb

        self.path = Path(path)
        if parquet is None and jsonl is None:
            self.path = self.path.expanduser().resolve()
            self.files = dataset_files(self.path)
            parquet = [file for file in self.files if dataset_format(file) == "parquet"]
            jsonl = [file for file in self.files if dataset_format(file) == "jsonl"]
        else:
            self.files = sorted([*parquet, *jsonl])
        self._has_remote_parquet = filesystem is not None
        self.db = duckdb.connect(":memory:")
        try:
            if filesystem is not None:
                # All reads share the same SFTP channel.
                self.db.execute("SET threads = 1")
                self.db.register_filesystem(filesystem)
            self.db.execute("SET preserve_insertion_order = true")
            self.db.execute("SET autoinstall_known_extensions = false")
            self.db.execute("SET autoload_known_extensions = false")
            scan_options = {"union_by_name": len(parquet) > 1,
                            "hive_partitioning": hive_partitioning_enabled(parquet)}
            if parquet:
                self.db.read_parquet(parquet, **scan_options).create_view("raw_parquet")
            json_options = {"format": "newline_delimited", "union_by_name": True, "sample_size": -1,
                            "convert_strings_to_integers": False}
            if jsonl:
                self.db.read_json(jsonl, **json_options).create_view("raw_jsonl")
            sources = [f"SELECT * FROM {name}" for name, files in
                       (("raw_parquet", parquet), ("raw_jsonl", jsonl)) if files]
            self.db.execute("CREATE VIEW raw_data AS " + " UNION ALL BY NAME ".join(sources))
            raw = self.db.sql("SELECT * FROM raw_data LIMIT 0")
            self.columns = []
            for name, sql_type in zip(raw.columns, raw.types, strict=True):
                type_name = str(sql_type)
                kind = kind_of(type_name)
                fields = tuple((n, str(t)) for n, t in sql_type.children) if kind == "struct" else ()
                self.columns.append(Column(name, type_name, kind, fields))
            self.by_name = {c.name: c for c in self.columns}
            used = {c.name.casefold() for c in self.columns}
            def unused(base):
                while base.casefold() in used:
                    base += "_"
                used.add(base.casefold())
                return base
            self.file_key = unused("__ps_file")
            self.row_key = unused("__ps_row")
            self._physical_keys = not jsonl and not {"filename", "file_row_number"}.intersection(used)
            if self._physical_keys:
                self.db.read_parquet(self.files, **scan_options, filename=True,
                                     file_row_number=True).create_view("keyed_data")
                self.db.execute(f"CREATE VIEW dataset AS SELECT * EXCLUDE(filename, file_row_number), "
                                f"filename AS {ident(self.file_key)}, file_row_number AS {ident(self.row_key)} FROM keyed_data")
            else:
                # Preserve actual user columns named filename/file_row_number. Single-thread scan makes fallback row keys repeatable.
                self.db.execute("SET threads = 1")
                file_key = ident(self.file_key)
                sources = []
                if parquet:
                    if "filename" in used:
                        sources.append(f"SELECT *, '' AS {file_key} FROM raw_parquet")
                    else:
                        self.db.read_parquet(parquet, **scan_options, filename=True).create_view("origin_parquet")
                        sources.append(f"SELECT * EXCLUDE(filename), filename AS {file_key} FROM origin_parquet")
                if jsonl:
                    self.db.read_json(jsonl, **json_options, filename=self.file_key).create_view("origin_jsonl")
                    sources.append("SELECT * FROM origin_jsonl")
                source = " UNION ALL BY NAME ".join(sources)
                self.db.execute(f"CREATE VIEW dataset AS SELECT *, row_number() OVER () AS {ident(self.row_key)} "
                                f"FROM ({source})")
            self._remote_counts = None
            if filesystem is not None and self._physical_keys:
                counts = self.db.execute("SELECT file_name, num_rows FROM parquet_file_metadata(?)", [parquet]).fetchall()
                self._remote_counts = sorted(counts)
                self.total = sum(count for _, count in counts)
            else:
                self.total = self.db.execute("SELECT count(*) FROM raw_data").fetchone()[0]
            self.size = sum(Path(p).stat().st_size for p in self.files) if file_size is None else file_size
            self._count_cache: tuple[Any, int] | None = None
        except BaseException:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    def _column(self, name: str) -> Column:
        if name not in self.by_name:
            raise ValueError(f"Unknown column: {name}")
        return self.by_name[name]

    def _where(self, search: str, search_column: str, filters: list[dict]) -> tuple[str, list]:
        clauses, params = [], []
        if search:
            cols = [self._column(search_column)] if search_column else self.columns
            exprs = [e for c in cols for e in text_exprs(c)]
            if not exprs:
                raise ValueError("No searchable text or scalar columns in this selection.")
            clauses.append("(" + " OR ".join(f"contains(lower({e}), lower(?))" for e in exprs) + ")")
            params.extend([search] * len(exprs))
        for f in filters:
            c = self._column(f["column"])
            q = ident(c.name)
            op, value = f["op"], str(f.get("value", ""))
            if op in {"is null", "is not null"}:
                clauses.append(f"{q} {op.upper()}")
            elif op in {"contains", "equals"}:
                exprs = text_exprs(c)
                if not exprs:
                    raise ValueError(f"{c.name} is not text-searchable.")
                cond = (lambda e: f"contains(lower({e}), lower(?))") if op == "contains" else (lambda e: f"lower({e}) = lower(?)")
                clauses.append("(" + " OR ".join(cond(e) for e in exprs) + ")")
                params.extend([value] * len(exprs))
            else:
                parts = op.split(" ")
                if len(parts) != 2 or parts[1] not in {">=", "<=", "=", ">", "<"} or parts[0] not in metrics(c):
                    raise ValueError(f"Filter {op!r} is not available for {c.name} ({c.type}).")
                try:
                    number = Decimal(value)
                    if not number.is_finite():
                        raise ValueError
                    if parts[0] in {"bytes", "length", "elements", "ndim"} and (number < 0 or number != number.to_integral_value()):
                        raise ValueError
                except (InvalidOperation, ValueError):
                    raise ValueError(f"Invalid numeric filter value: {value}") from None
                clauses.append(f"({metrics(c)[parts[0]]}) {parts[1]} ?")
                params.append(number)
        return (" WHERE " + " AND ".join(clauses) if clauses else ""), params

    def page(self, search="", search_column="", filters=None, sort_column="", descending=False,
             sort_metric="", page=0, size=100) -> dict:
        filters = filters or []
        size = min(500, max(10, int(size)))
        where, params = self._where(search, search_column, filters)
        cache_key = (where, tuple(params))
        if not where:
            count = self.total
        elif self._count_cache and self._count_cache[0] == cache_key:
            count = self._count_cache[1]
        else:
            count = self.db.execute("SELECT count(*) FROM raw_data" + where, params).fetchone()[0]
            self._count_cache = (cache_key, count)
        page = max(0, min(int(page), max(0, (count - 1) // size)))
        offset = page * size
        file_key, row_key = ident(self.file_key), ident(self.row_key)
        previews = [preview_expr(c, self.by_name, defer_payloads=self._has_remote_parquet) for c in self.columns]
        select = "SELECT " + ", ".join([file_key, row_key, *previews]) + " FROM dataset"
        if self._remote_counts is not None and not where and not sort_column:
            rows = self._remote_page(select, file_key, row_key, offset, size)
            return self._page_result(rows, count, page, size)
        if self._has_remote_parquet and not self._physical_keys and not where and not sort_column:
            # The fallback view assigns sequential keys in insertion order on one thread.
            rows = self.db.execute(select + " LIMIT ? OFFSET ?", [size, offset]).fetchall()
            return self._page_result(rows, count, page, size)

        limit = " LIMIT ? OFFSET ?"
        if not where and not sort_column and self._physical_keys and len(self.files) == 1:
            # The physical row numbers already match the original order in one file.
            # A bounded scan avoids sorting and computing previews for skipped rows.
            where = f" WHERE {row_key} >= ? AND {row_key} < ?"
            params = [offset, offset + size]
            limit = ""
        order = []
        if sort_column:
            c = self._column(sort_column)
            opts = metrics(c)
            if sort_metric:
                if sort_metric not in opts:
                    raise ValueError(f"Invalid sort metric: {sort_metric}")
                expr = opts[sort_metric]
            elif c.kind in {"array", "binary", "struct", "map"} and opts:
                expr = next(iter(opts.values()))
            elif c.kind in {"struct", "map", "binary", "array"}:
                raise ValueError("Select a sortable column or a size metric.")
            else:
                expr = ident(c.name)
            order.append(expr + (" DESC" if descending else " ASC") + " NULLS LAST")
        if self._physical_keys:
            order.append(file_key)
        order.append(row_key)
        sql = select + where + " ORDER BY " + ", ".join(order) + limit
        rows = self.db.execute(sql, [*params, size, offset] if limit else params).fetchall()
        return self._page_result(rows, count, page, size)

    def _remote_page(self, select, file_key, row_key, offset, size):
        sql = (f"{select} WHERE {file_key} = ? AND {row_key} >= ? AND {row_key} < ? "
               f"ORDER BY {row_key}")
        rows = []
        for file, count in self._remote_counts:
            if offset >= count:
                offset -= count
                continue
            end = min(count, offset + size - len(rows))
            rows.extend(self.db.execute(sql, [file, offset, end]).fetchall())
            if len(rows) >= size:
                break
            offset = 0
        return rows

    @staticmethod
    def _page_result(rows, count, page, size):
        return {"rows": [list(r[2:]) for r in rows], "keys": [r[:2] for r in rows],
                "count": count, "page": page, "size": size}

    def _row(self, key, expressions):
        row = self.db.execute(
            f"SELECT {', '.join(expressions)} FROM dataset "
            f"WHERE {ident(self.file_key)} = ? AND {ident(self.row_key)} = ? LIMIT 1", list(key)
        ).fetchone()
        if row is None:
            raise ValueError("Row is no longer available. Reload the dataset.")
        return row

    def detail(self, key: tuple) -> dict:
        """Inspect scalar fields and metadata, never materialize complex payloads."""
        expressions = [preview_expr(c, self.by_name, defer_payloads=self._has_remote_parquet)
                       if c.kind in {"array", "struct", "binary", "map"}
                       or (self._has_remote_parquet and is_audio_column(c, self.by_name))
                       else (f"left(CAST({ident(c.name)} AS VARCHAR), 12000)" if c.kind == "text" else ident(c.name))
                       for c in self.columns]
        return dict(zip(self.by_name, self._row(key, expressions)))

    def record(self, key: tuple) -> dict:
        values = self._row(key, [ident(c.name) for c in self.columns])
        return {c.name: json.loads(value) if c.type == "JSON" and value is not None else value
                for c, value in zip(self.columns, values, strict=True)}

    def matching_audio_column(self, key, column, reference):
        candidates = [(c.name, field_sql(c, AUDIO_PATH_FIELDS)) for c in self.columns
                      if c.name != column and c.kind == "struct" and is_audio_column(c, self.by_name)]
        paths = [(name, field[0]) for name, field in candidates if field]
        if not paths:
            return None
        references = self._row(key, [expression for _, expression in paths])
        matches = [name for (name, _), path in zip(paths, references, strict=True) if path == reference]
        if matches:
            return matches[0]
        filename = PurePosixPath(reference.replace("\\", "/")).name
        matches = [name for (name, _), path in zip(paths, references, strict=True)
                   if isinstance(path, str) and PurePosixPath(path.replace("\\", "/")).name == filename]
        return matches[0] if len(matches) == 1 else None

    def value(self, key: tuple, column: str, action: str):
        """Explicit, single-column payload retrieval (Show / Play / Download)."""
        if action not in {"show", "play", "download"}:
            raise ValueError("A payload requires an explicit Show, Play, or Download action.")
        c = self._column(column)
        if action == "show" and not is_array_column(c, self.by_name):
            if has_json_preview(c):
                return self._row(key, [f"left(CAST(to_json({ident(c.name)}) AS VARCHAR), 12000)"])[0]
            raise ValueError("Select an array, tensor, or JSON value.")
        if action != "show" and is_array_column(c, self.by_name):
            raise ValueError("Array/tensor payloads require Show.")
        if action != "show" and (rate := sample_rate_column(c, self.by_name)):
            samples, sample_rate = self._row(key, [ident(c.name), ident(rate)])
            return {"samples": samples, "sample_rate": sample_rate}
        if action == "show" and c.kind == "binary":
            shape = self.by_name.get(c.name + "_shape") or self.by_name.get(c.name + "_dimensions")
            dtype = self.by_name.get(c.name + "_dtype")
            if shape and dtype:
                value, shape_value, dtype_value = self._row(key, [ident(c.name), ident(shape.name), ident(dtype.name)])
                return {"data": value, "shape": shape_value, "dtype": dtype_value}
        return self._row(key, [ident(c.name)])[0]

    def describe(self):
        return {"path": str(self.path), "files": self.files, "total": self.total, "size": self.size,
                "columns": [{"name": c.name, "type": c.type, "kind": c.kind, "fields": c.fields} for c in self.columns]}
