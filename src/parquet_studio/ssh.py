"""SSH authentication, SFTP browser and on-demand audio file transfer."""
from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path, PurePosixPath
import posixpath
import stat
from threading import Event

import paramiko


class UnknownHost(Exception):
    def __init__(self, host, algorithm, fingerprint):
        self.host, self.algorithm, self.fingerprint = host, algorithm, fingerprint
        super().__init__(f"Unknown SSH host {host}\n{algorithm} {fingerprint}")


def fingerprint(key):
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


class HostPolicy(paramiko.MissingHostKeyPolicy):
    def __init__(self, known_hosts: Path, approved: str):
        self.known_hosts, self.approved = known_hosts, approved

    def missing_host_key(self, client, hostname, key):
        fp = fingerprint(key)
        if self.approved != f"{hostname}|{key.get_name()}|{fp}":
            raise UnknownHost(hostname, key.get_name(), fp)
        client.get_host_keys().add(hostname, key.get_name(), key)
        self.known_hosts.parent.mkdir(parents=True, exist_ok=True)
        # Save only application-managed host keys, not the system host key file.
        client.save_host_keys(str(self.known_hosts))


def ssh_config():
    path = Path.home() / ".ssh" / "config"
    return paramiko.SSHConfig.from_path(str(path)) if path.exists() else None


def system_profiles():
    cfg = ssh_config()
    if cfg is None:
        return []
    result = []
    for alias in sorted(cfg.get_hostnames()):
        if any(c in alias for c in "*?!"):
            continue
        d = cfg.lookup(alias)
        keys = d.get("identityfile", [])
        try:
            port = int(d.get("port", 22))
        except ValueError:
            continue
        result.append({"id": "", "name": alias + " (OpenSSH)", "host": d.get("hostname", alias),
                       "port": port, "user": d.get("user", ""), "key": keys[0] if keys else "",
                       "path": ".", "alias": alias, "python": "python3"})
    return result


def connect(profile: dict, password: str, known_hosts: Path, approved=""):
    client = paramiko.SSHClient()
    client.load_system_host_keys()
    user_hosts = Path.home() / ".ssh" / "known_hosts"
    if user_hosts.is_file():
        client.load_system_host_keys(str(user_hosts))
    if known_hosts.exists():
        client.load_host_keys(str(known_hosts))
    client.set_missing_host_key_policy(HostPolicy(known_hosts, approved))
    cfg = ssh_config() if profile.get("alias") else None
    if cfg:
        opts = cfg.lookup(profile["alias"])
        if opts.get("proxyjump") or opts.get("proxycommand") not in (None, "none", "None"):
            raise ValueError("ProxyJump/ProxyCommand is not supported. Use a direct SSH endpoint.")
    keys = None
    if str(profile.get("key", "")).strip():
        keys = os.path.expandvars(os.path.expanduser(profile["key"]))
    try:
        client.connect(hostname=str(profile["host"]).strip(), port=int(profile.get("port") or 22),
                       username=profile.get("user") or None, password=password or None,
                       key_filename=keys, allow_agent=True, look_for_keys=True,
                       timeout=15, banner_timeout=15, auth_timeout=20)
        transport = client.get_transport()
        if transport:
            transport.set_keepalive(20)
        return client
    except BaseException:
        client.close()
        raise


class SSHConnection:
    """Worker-owned transport with one reusable SFTP channel."""

    def __init__(self, profile, password, known_hosts, approved):
        self.credentials = self._credentials(profile, password)
        self.client = connect(profile, password, known_hosts, approved)
        self._sftp = None

    @staticmethod
    def _credentials(profile, password):
        return (profile["host"].strip(), int(profile.get("port") or 22), profile.get("user") or "",
                profile.get("key") or "", profile.get("alias") or "", password)

    def matches(self, profile, password):
        return self.credentials == self._credentials(profile, password) and self.active

    @property
    def active(self):
        transport = self.client.get_transport()
        return transport is not None and transport.is_active() and transport.is_authenticated()

    def open_session(self):
        return self.client.get_transport().open_session(timeout=20)

    @property
    def sftp(self):
        if self._sftp is not None and self._sftp.get_channel().closed:
            self.reset_sftp()
        if self._sftp is None:
            self._sftp = self.client.open_sftp()
            self._sftp.get_channel().settimeout(30)
        return self._sftp

    def reset_sftp(self):
        if self._sftp is not None:
            self._sftp.close()
            self._sftp = None

    def close(self):
        try:
            self.reset_sftp()
        finally:
            self.client.close()


def is_parquet(name):
    return PurePosixPath(name).suffix.lower() in {".parquet", ".pq"}


def list_remote(sftp, path):
    path = sftp.normalize(path or ".")
    entries = []
    for attr in sftp.listdir_attr(path):
        directory = stat.S_ISDIR(attr.st_mode or 0)
        if directory or (stat.S_ISREG(attr.st_mode or 0) and is_parquet(attr.filename)):
            entries.append({"name": attr.filename, "path": posixpath.join(path, attr.filename),
                            "directory": directory, "size": attr.st_size or 0})
    return {"path": path, "parent": posixpath.dirname(path.rstrip("/")) or "/",
            "entries": sorted(entries, key=lambda a: (not a["directory"], a["name"].casefold()))}


def _check(cancel: Event):
    if cancel.is_set():
        raise InterruptedError("Operation cancelled.")


def fetch_audio(sftp, dataset_path: str, relative: str, destination: Path, cancel: Event):
    base = dataset_path if stat.S_ISDIR(sftp.stat(dataset_path).st_mode or 0) else posixpath.dirname(dataset_path)
    base = sftp.normalize(base)
    path = sftp.normalize(posixpath.join(base, relative))
    if posixpath.commonpath([base, path]) != base:
        raise ValueError("Audio path points outside the dataset directory.")
    attr = sftp.stat(path)
    if not stat.S_ISREG(attr.st_mode or 0) or (attr.st_size or 0) > 256 * 1024**2:
        raise ValueError("Audio must be a regular file no larger than 256 MiB.")
    def callback(transferred, _total):
        _check(cancel)
        if transferred > 256 * 1024**2:
            raise ValueError("Remote audio exceeded 256 MiB during transfer.")
    sftp.get(str(path), str(destination), callback=callback, max_concurrent_prefetch_requests=32)
    if destination.stat().st_size != (attr.st_size or 0):
        raise OSError("Remote audio changed during transfer.")
    return destination
