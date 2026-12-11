"""Explicit tensor display; NumPy is imported only after Show is clicked."""
from __future__ import annotations

from io import BytesIO
import math
import re
from .audio import format_detail, get_value


def format_array(value, sql_type=""):
    import numpy as np

    shape = None
    dtype = None
    binary = False
    if isinstance(value, dict):
        shape = get_value(value, "shape", "dimensions")
        dtype = get_value(value, "dtype")
        data = get_value(value, "array", "values", "tensor", "data", "bytes")
        if data is not None:
            value = data
    if isinstance(value, (bytes, bytearray, memoryview)):
        binary = True
        if len(value) > 256 * 1024**2:
            raise ValueError("Selected array exceeds 256 MiB.")
        if bytes(value[:6]) == b"\x93NUMPY":
            # Validate the header and available byte count before NumPy allocates.
            stream = BytesIO(value)
            version = np.lib.format.read_magic(stream)
            if version == (1, 0):
                np_shape, _, np_dtype = np.lib.format.read_array_header_1_0(stream)
            elif version == (2, 0):
                np_shape, _, np_dtype = np.lib.format.read_array_header_2_0(stream)
            else:
                raise ValueError("Only NPY v1/v2 is supported in this viewer.")
            if np_dtype.hasobject or math.prod(np_shape) * np_dtype.itemsize > len(value) - stream.tell():
                raise ValueError("Invalid, truncated, or object NPY payload.")
            stream.seek(0)
            value = np.load(stream, allow_pickle=False)
        elif shape is not None and dtype is not None:
            dt = np.dtype(dtype)
            if dt.hasobject:
                raise ValueError("Object dtype is not allowed.")
            value = np.frombuffer(value, dtype=dt).reshape(tuple(int(n) for n in shape))
        else:
            raise ValueError("Expected an NPY blob or a tensor with dtype and shape metadata.")
    try:
        leaf = re.sub(r"(?:\[\d*\])+$", "", sql_type).upper()
        type_map = {"FLOAT": "float32", "REAL": "float32", "DOUBLE": "float64", "TINYINT": "int8",
                    "SMALLINT": "int16", "INTEGER": "int32", "BIGINT": "int64", "UTINYINT": "uint8",
                    "USMALLINT": "uint16", "UINTEGER": "uint32", "UBIGINT": "uint64", "BOOLEAN": "bool"}
        cast = None if binary else (dtype or type_map.get(leaf))
        a = np.asarray(value, dtype=cast)
        if a.dtype.hasobject:
            return "Ragged / object values (bounded preview)\n" + format_detail(value)
    except (ValueError, TypeError):
        return "Ragged array (bounded preview)\n" + format_detail(value)
    if shape is not None and not isinstance(shape, str):
        # Explicit shape metadata can accompany flattened tensors.
        a = a.reshape(tuple(int(n) for n in shape))
    text = np.array2string(a, threshold=1000, edgeitems=4, max_line_width=100, precision=7)
    return f"shape={a.shape}  ndim={a.ndim}  dtype={a.dtype}  elements={a.size:,}\n\n{text}"[:100000]
