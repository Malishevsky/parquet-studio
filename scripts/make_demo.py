"""Generate synthetic multilingual text, arrays, audio bytes, and decoded PCM samples."""
import argparse
import io
from pathlib import Path
import math
import struct
import wave

import duckdb
import numpy as np


def audio_bytes(rate=16000, seconds=0.5, frequency=440):
    stream = io.BytesIO()
    count = int(rate * seconds)
    with wave.open(stream, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(4000 * math.sin(2 * math.pi * frequency * i / rate))) for i in range(count)))
    return stream.getvalue()


def generate(path):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = duckdb.connect()
    try:
        db.execute("""CREATE TABLE sample(id BIGINT, name VARCHAR, text VARCHAR, language VARCHAR,
                   score DOUBLE, embedding FLOAT[], tags VARCHAR[], audio STRUCT(bytes BLOB, path VARCHAR),
                   waveform STRUCT("array" FLOAT[], sampling_rate INTEGER), payload BLOB,
                   matrix FLOAT[][], numpy_blob BLOB, numpy_blob_shape INTEGER[], numpy_blob_dtype VARCHAR)""")
        samples = [
            ("sample_en.wav", "Hello! This is an English audio sample.", "en"),
            ("sample_ru.wav", "Привет! Это тестовый аудиофайл.", "ru"),
            ("sample_de.wav", "Guten Tag! Dies ist eine Beispieldatei.", "de"),
            ("sample_ja.wav", "こんにちは。これは音声サンプルです。", "ja"),
        ]
        pcm = [0.12 * math.sin(2 * math.pi * 330 * i / 16000) for i in range(1600)]
        rows = []
        for i in range(128):
            name, text, lang = samples[i % len(samples)]
            tensor = np.arange(24, dtype=np.float32).reshape(2, 3, 4) + i
            blob = io.BytesIO()
            np.save(blob, tensor, allow_pickle=False)
            rows.append((i, f"{i:04d}_{name}", text if i % 13 else None, lang, i / 128,
                         [round(math.sin(i + j), 4) for j in range((i % 8 + 1) * 8)],
                         [lang, "synthetic", "demo"], {"bytes": audio_bytes(frequency=330 + (i % 5) * 55), "path": name},
                         {"array": pcm, "sampling_rate": 16000}, bytes(range(i % 64)),
                         [[float(i), 1.0, 2.0], [3.0, 4.0, 5.0]], blob.getvalue(), list(tensor.shape), str(tensor.dtype)))
        db.executemany("INSERT INTO sample VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        escaped = str(path).replace("'", "''")
        db.execute(f"COPY sample TO '{escaped}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    finally:
        db.close()
    print(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="demo.parquet")
    generate(parser.parse_args().output)
