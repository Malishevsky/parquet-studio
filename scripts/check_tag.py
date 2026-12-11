"""Ensure Git tag, distribution metadata and installer version match."""
import os
from pathlib import Path
import re
import tomllib

version = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text())["project"]["version"]
tag = os.environ.get("GITHUB_REF_NAME", "")
if os.environ.get("GITHUB_REF_TYPE") == "tag":
    if not re.fullmatch(r"\d+\.\d+\.\d+", version) or tag != f"v{version}":
        raise SystemExit(f"Tag {tag!r} must match v{version}; use a numeric X.Y.Z release version.")
print(f"Building Parquet Studio {version}")
