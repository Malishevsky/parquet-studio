"""SSH authentication and read-only SFTP browsing and transfers."""
from __future__ import annotations

import base64
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path, PureWindowsPath
import posixpath
import shutil
import stat
from threading import Event, Thread
import time

from .dataset import dataset_format
from .audio import OutsideAudioDirectory


class UnknownHost(Exception):
    def __init__(self, host, algorithm, fingerprint):
        self.host, self.algorithm, self.fingerprint = host, algorithm, fingerprint
        super().__init__(f"Unknown SSH host {host}\n{algorithm} {fingerprint}")


class SSHAuthenticationRequired(Exception):
    pass


def fingerprint(key):
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


class HostPolicy:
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
    if path.exists():
        from paramiko import SSHConfig

        return SSHConfig.from_path(str(path))
    return None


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
                       "path": ".", "alias": alias})
    return result


def _wait_for_stage(action, cancel, timeout, timeout_message, abort):
    """Bound calls that may ignore Paramiko's socket or channel timeouts."""
    _check(cancel)
    finished, abandoned = Event(), Event()
    result = Future()

    def run():
        try:
            result.set_result(action())
        except BaseException as exc:
            result.set_exception(exc)
        finally:
            finished.set()
            if abandoned.is_set():
                abort()

    deadline = time.monotonic() + timeout
    Thread(target=run, daemon=True).start()
    while True:
        done = finished.wait(0.1)
        if not cancel.is_set() and done:
            return result.result()
        if cancel.is_set() or time.monotonic() >= deadline:
            abandoned.set()
            # Also interrupt the current attempt. The worker cleans up any
            # resource created after this abort, such as a late TCP socket.
            Thread(target=abort, daemon=True).start()
            _check(cancel)
            raise TimeoutError(timeout_message)


def connect(profile: dict, password: str | None, known_hosts: Path, approved, cancel):
    from paramiko import AuthenticationException, SSHClient, SSHException, Transport

    client = SSHClient()
    abandoned = Event()
    host = profile["host"].strip()
    port = int(profile.get("port") or 22)

    def abort():
        abandoned.set()
        client.close()

    def create_transport(sock, **kwargs):
        if cancel.is_set() or abandoned.is_set():
            sock.close()
            raise InterruptedError("Operation cancelled.")
        return Transport(sock, **kwargs)

    def start():
        try:
            client.load_system_host_keys()
            if known_hosts.exists():
                client.load_host_keys(str(known_hosts))
            client.set_missing_host_key_policy(HostPolicy(known_hosts, approved))
            cfg = ssh_config() if profile.get("alias") else None
            if cfg:
                opts = cfg.lookup(profile["alias"])
                if opts.get("proxyjump") or opts.get("proxycommand") not in (None, "none", "None"):
                    raise ValueError("ProxyJump/ProxyCommand is not supported. Use a direct SSH endpoint.")
            key = str(profile.get("key") or "").strip()
            keys = os.path.expandvars(os.path.expanduser(key)) if key else None
            _check(cancel)
            _check(abandoned)
            client.connect(hostname=host, port=port, username=profile.get("user") or None,
                           password=password or None, key_filename=keys, allow_agent=True, look_for_keys=True,
                           timeout=12, banner_timeout=12, auth_timeout=15, transport_factory=create_transport)
            client.get_transport().set_keepalive(20)
            return client
        except SSHException as exc:
            client.close()
            if (isinstance(exc, AuthenticationException)
                    or str(exc) == "No authentication methods available"):
                raise SSHAuthenticationRequired(str(exc) or "SSH authentication failed.") from exc
            raise
        except BaseException:
            client.close()
            raise

    return _wait_for_stage(start, cancel, 35, f"SSH connection or sign-in timed out for {host}:{port}.", abort)


class SSHConnection:
    """Worker-owned transport with one reusable SFTP channel."""

    def __init__(self, profile, password, known_hosts, approved, cancel):
        self.credentials = self._credentials(profile, password or "")
        self.client = connect(profile, password, known_hosts, approved, cancel)
        self._sftp = None

    @staticmethod
    def _credentials(profile, password):
        return (profile["host"].strip(), int(profile.get("port") or 22), profile.get("user") or "",
                profile.get("key") or "", profile.get("alias") or "", password)

    def matches(self, profile, password):
        session_password = self.credentials[-1] if password is None else password
        return self.credentials == self._credentials(profile, session_password) and self.active

    @property
    def active(self):
        transport = self.client.get_transport()
        return transport is not None and transport.is_active() and transport.is_authenticated()

    @property
    def sftp_ready(self):
        return self._sftp is not None and not self._sftp.get_channel().closed

    def open_sftp(self, cancel):
        _check(cancel)
        if self.sftp_ready:
            return self._sftp
        from .sftp_transport import DatasetSFTPClient

        self.reset_sftp()
        channel = None

        def close_channel():
            if channel is not None:
                channel.close()

        def start():
            nonlocal channel
            channel = self.client.get_transport().open_session(timeout=10)
            try:
                channel.settimeout(20)
                channel.invoke_subsystem("sftp")
                return DatasetSFTPClient(channel)
            except BaseException:
                close_channel()
                raise

        self._sftp = _wait_for_stage(start, cancel, 15, "The SSH server did not start SFTP within 15 seconds.",
                                     close_channel)
        return self._sftp

    @contextmanager
    def cancel_sftp_reads(self, cancel):
        sftp = self._sftp
        if sftp is None:
            yield
            return
        finished = Event()

        def interrupt():
            while not finished.wait(0.1):
                if cancel.is_set():
                    sftp.close()
                    break

        Thread(target=interrupt, daemon=True).start()
        try:
            yield
        finally:
            finished.set()

    def reset_sftp(self):
        if self._sftp is not None:
            self._sftp.close()
            self._sftp = None

    def close(self):
        try:
            self.reset_sftp()
        finally:
            self.client.close()


def list_remote(sftp, path):
    path = sftp.normalize(path or ".")
    entries = []
    for attr in sftp.listdir_attr(path):
        mode = attr.st_mode or 0
        directory, link = stat.S_ISDIR(mode), stat.S_ISLNK(mode)
        file_format = dataset_format(attr.filename) if stat.S_ISREG(mode) or link else ""
        entries.append({"name": attr.filename, "path": posixpath.join(path, attr.filename),
                        "directory": directory, "link": link, "format": file_format,
                        "size": attr.st_size or 0})
    return {"path": path, "parent": posixpath.dirname(path.rstrip("/")) or "/",
            "entries": sorted(entries, key=lambda a: (not a["directory"], a["name"].casefold()))}


def _check(cancel: Event):
    if cancel.is_set():
        raise InterruptedError("Operation cancelled.")


def _cache_component(name):
    if not name or name in {".", ".."} or "/" in name or "\x00" in name:
        raise ValueError(f"Invalid remote path component: {name!r}")
    if os.name == "nt" and (PureWindowsPath(name).is_reserved() or name.endswith((".", " "))
                            or any(c in name for c in '\\:*?"<>|') or any(ord(c) < 32 for c in name)):
        raise ValueError(f"Cannot cache this remote name on the local filesystem: {name!r}")
    return name


@dataclass(frozen=True)
class RemoteFile:
    path: str
    parts: tuple[str, ...]
    format: str
    size: int
    mtime: int | None


def _remote_file(path, parts, file_format, attr):
    if attr.st_size is None or attr.st_size < 0:
        raise OSError(f"The SFTP server did not report a valid file size: {path}")
    return RemoteFile(path, parts, file_format, attr.st_size, getattr(attr, "st_mtime", None))


def _listed_datasets(sftp, root, cancel):
    pending = [(root, ())]
    while pending:
        directory, parent = pending.pop()
        _check(cancel)
        for attr in sftp.listdir_attr(directory):
            _check(cancel)
            name, mode = attr.filename, attr.st_mode or 0
            if name in {".", ".."}:
                continue
            file_format = dataset_format(name) if stat.S_ISREG(mode) else ""
            if not (stat.S_ISDIR(mode) or file_format):
                continue
            if not name or "/" in name or "\x00" in name:
                raise ValueError(f"Invalid remote path component: {name!r}")
            remote = posixpath.join(directory, name)
            parts = (*parent, name)
            if stat.S_ISDIR(mode):
                pending.append((remote, parts))
            else:
                yield _remote_file(remote, parts, file_format, attr)


def remote_datasets(sftp, path, cancel):
    path = path or "."
    requested_format = dataset_format(path)
    if path.startswith("~/"):
        path = posixpath.join(sftp.normalize("."), path[2:])
    remote_path = sftp.normalize(path)
    attr = sftp.stat(remote_path)
    directory = stat.S_ISDIR(attr.st_mode or 0)
    if directory:
        files = sorted(_listed_datasets(sftp, remote_path, cancel), key=lambda file: file.path)
    elif stat.S_ISREG(attr.st_mode or 0) and (requested_format or dataset_format(remote_path)):
        file_format = requested_format or dataset_format(remote_path)
        files = [_remote_file(remote_path, ("dataset." + file_format,), file_format, attr)]
    else:
        raise ValueError("Select a Parquet or JSONL file, or a remote directory.")
    if not files:
        raise ValueError("The remote directory contains no Parquet or JSONL files.")
    return remote_path, remote_path if directory else posixpath.dirname(remote_path), files


def download_jsonl(sftp, files, remote_base, destination, cancel, progress):
    """Stage JSONL files in a private local directory, preserving relative paths."""
    total = sum(file.size for file in files)
    if total > shutil.disk_usage(destination).free:
        raise OSError(f"Not enough local disk space to cache the dataset ({total:,} bytes required).")

    partitions = [_cache_component(part) for part in remote_base.split("/")
                  if (separator := part.partition("="))[0] and separator[2]]
    local_base = destination.joinpath(*partitions)
    transferred = 0
    last_percent = 0
    message = f"Downloading {len(files):,} JSONL file(s) over SFTP..."
    progress(message, 0)
    cached = []
    for file in files:
        _check(cancel)
        local = local_base.joinpath(*map(_cache_component, file.parts))
        local.parent.mkdir(parents=True, exist_ok=True)

        def update(received, _total):
            nonlocal last_percent
            _check(cancel)
            if received > file.size:
                raise OSError(f"Remote dataset file grew during transfer: {file.path}")
            percent = (transferred + received) * 100 // total if total else 0
            if percent > last_percent:
                last_percent = percent
                progress(message, percent / 100)

        with local.open("xb") as output:
            received = sftp.getfo(file.path, output, callback=update, max_concurrent_prefetch_requests=32)
        if received != file.size:
            raise OSError(f"Remote dataset file changed during transfer: {file.path}")
        transferred += received
        cached.append(str(local))
    _check(cancel)
    return cached


def fetch_audio(sftp, base: str, reference: str, destination: Path, cancel: Event, origin="", approved=()):
    folders = [posixpath.dirname(origin), base] if origin else [base]
    for folder in dict.fromkeys(folders):
        _check(cancel)
        try:
            path = sftp.normalize(posixpath.join(folder, reference))
            if posixpath.commonpath([base, path]) != base and not any(
                    posixpath.commonpath([folder, path]) == folder for folder in approved):
                raise OutsideAudioDirectory(path, posixpath.dirname(path))
            attr = sftp.stat(path)
        except FileNotFoundError:
            continue
        break
    else:
        raise FileNotFoundError(f"Audio file not found on the SSH server: {reference}")
    if not stat.S_ISREG(attr.st_mode or 0) or attr.st_size is None or attr.st_size > 256 * 1024**2:
        raise ValueError("Audio must be a regular file no larger than 256 MiB.")
    def callback(transferred, _total):
        _check(cancel)
        if transferred > 256 * 1024**2:
            raise ValueError("Remote audio exceeded 256 MiB during transfer.")
    sftp.get(str(path), str(destination), callback=callback, max_concurrent_prefetch_requests=32)
    if destination.stat().st_size != attr.st_size:
        raise OSError("Remote audio changed during transfer.")
    return destination
