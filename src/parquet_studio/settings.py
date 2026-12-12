"""Per-user preferences, profiles and recent datasets."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
from uuid import uuid4

from platformdirs import user_config_path, user_cache_path


class Settings:
    def __init__(self, directory: Path | None = None):
        self.directory = Path(directory or user_config_path("ParquetStudio", appauthor=False))
        self.directory.mkdir(parents=True, exist_ok=True)
        self.cache = Path(user_cache_path("ParquetStudio", appauthor=False))
        self.cache.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "config.json"
        self.known_hosts = self.directory / "known_hosts"
        self.data = {"profiles": [], "history": []}
        self.warning = ""
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(loaded, dict) or not all(isinstance(loaded.get(k), list) for k in self.data):
                    raise ValueError("Invalid config structure")
                self.data = loaded
            except (OSError, ValueError) as exc:
                # Preserve a damaged file rather than silently overwriting it.
                backup = self.path.with_name(f"config-invalid-{uuid4().hex}.json")
                self.path.replace(backup)
                self.warning = f"Invalid settings backed up to {backup}: {exc}"

    def save(self):
        fd, temp = tempfile.mkstemp(prefix="config-", dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(self.data, file, ensure_ascii=False, indent=2)
            os.replace(temp, self.path)
        finally:
            Path(temp).unlink(missing_ok=True)

    @property
    def theme(self):
        return "dark" if self.data.get("theme") == "dark" else "light"

    def set_theme(self, theme):
        if theme not in ("light", "dark"):
            raise ValueError("Choose the light or dark theme.")
        if theme == self.theme:
            return
        previous = self.data
        self.data = {**previous, "theme": theme}
        try:
            self.save()
        except OSError:
            self.data = previous
            raise

    def save_profile(self, profile: dict) -> dict:
        fields = ("id", "name", "host", "port", "user", "key", "path", "alias")
        clean = {k: profile.get(k, "") for k in fields}
        clean["id"] = clean["id"] or uuid4().hex
        clean["name"] = clean["name"] or clean["host"]
        if not str(clean["host"]).strip():
            raise ValueError("SSH host is required.")
        clean["port"] = int(clean["port"] or 22)
        if not 1 <= clean["port"] <= 65535:
            raise ValueError("SSH port must be between 1 and 65535.")
        self.data["profiles"] = [p for p in self.data["profiles"] if p.get("id") != clean["id"]] + [clean]
        self.save()
        return clean

    def remove_profile(self, profile_id: str):
        self.data["profiles"] = [p for p in self.data["profiles"] if p.get("id") != profile_id]
        self.save()

    def add_history(self, mode: str, path: str, profile: dict | None = None):
        entry = {"mode": mode, "path": path, "profileId": (profile or {}).get("id", ""),
                 "host": (profile or {}).get("host", ""), "name": (profile or {}).get("name", ""),
                 "opened": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        def identity(item):
            return item.get("mode"), item.get("path"), item.get("profileId")
        self.data["history"] = ([entry] + [x for x in self.data["history"] if identity(x) != identity(entry)])[:50]
        self.save()

    def clear_history(self):
        self.data["history"] = []
        self.save()
