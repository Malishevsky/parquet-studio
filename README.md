# Parquet Studio

**A desktop explorer for large-scale Apache Parquet datasets, with local and SSH access, advanced filtering, NumPy array inspection, and on-demand audio playback.**

Parquet Studio is a read-only application designed for machine learning engineers, data scientists, and researchers working with text, embeddings, tensors, audio, and multimodal datasets. It is built with Python, PySide6 (Qt Quick/QML), DuckDB, NumPy, and Paramiko.

The application targets Windows, Linux, and macOS. DuckDB runs locally and reads remote Parquet files in byte ranges over SFTP. Remote JSONL files are downloaded to a temporary local cache.

## Features

- **Local and remote datasets:** open Parquet (`.parquet`, `.pq`) and newline-delimited JSON (`.jsonl`, `.ndjson`) files and directories. Use **Show JSON** to inspect nested objects. Parquet supports Hive partitions and schema unions by column name.
- **SSH browser:** navigate remote directories, search filenames, import host aliases from `~/.ssh/config`, save connections, and reopen recently accessed datasets.
- **Interactive data grid:** paginated, virtualized table, configurable page size, column sorting, and matching row counts.
- **Advanced filtering:** combine multiple filters by numeric value, text length, byte size, array dimensions, element count, audio sample count, or supported audio duration metrics.
- **Text search:** case-insensitive search across supported text columns, names, identifiers, paths, and text fields within structures.
- **NumPy array inspector:** preview array shape before loading values; inspect dimensions, data type, element count, and values on demand.
- **Audio player:** play, pause, seek, adjust volume, and download individual recordings on demand.
- **Lazy loading:** audio and array payloads are not transferred during browsing, searching, filtering, sorting, or row selection.
- **Connection history:** save SSH profiles and access the last 50 successfully opened datasets.
- **Responsive interface:** background workers and operation cancellation.
- **Automated distribution:** uv-based dependency management and packaging, PyInstaller executables, Inno Setup installers, and tag-triggered GitHub Actions releases.

## Lazy Loading and Metadata Previews

Large binary objects and arrays are handled separately from ordinary text and scalar values. Browsing a dataset only returns lightweight row previews and available metadata.

| Data type | Displayed immediately | Loaded on demand |
| --- | --- | --- |
| Text and scalar values | Value or preview | — |
| Native Parquet arrays | Local shape and size metadata or an on-demand marker for remote Parquet | **Show array** |
| Serialized NumPy arrays | Shape and dtype, if separately available | **Show array** |
| Embedded audio | Available local size or sample metadata, or an on-demand marker for remote Parquet | **Play audio** or **Download** |
| External audio files | Stored path and available metadata | **Play audio** or **Download** |

### NumPy arrays

Array previews can look like:

```text
embedding        Array shape=(768,)
mel_spectrogram  Array shape=(80, 512)
tensor           Array shape=(2, 3, 4)
```

Supported representations include native Parquet LIST/ARRAY columns, NPY v1/v2 binary payloads, and tensor structures with `data`, `array`, `values`, or `tensor` fields and shape/dtype metadata. Binary tensor columns with companion metadata are also supported.

Selecting a row does not transfer array values. Click **Show array** to retrieve the selected array and inspect its shape, `ndim`, `dtype`, element count, and values. Large arrays use a bounded preview instead of rendering every element. Ragged arrays are identified as such; unknown dimensions are marked with `?`. Native nested shape previews cover up to four axes.

For serialized NumPy arrays, store shape and dtype in separate columns whenever possible:

```text
embedding        BLOB
embedding_shape  BIGINT[]
embedding_dtype  VARCHAR
```

This allows the shape to be displayed without retrieving the binary payload. If a standalone NPY BLOB has no separate shape metadata, its shape remains unavailable until **Show array** is clicked. NPY files are loaded with pickle disabled.

### Audio

Audio is never prefetched into the client. A recording is retrieved only when you explicitly select **Play audio** or **Download**.

Supported representations include:

- Embedded WAV, FLAC, MP3, Ogg, M4A, and other formats supported by Qt Multimedia.
- Hugging Face-style audio structures containing `bytes` and `path` fields.
- PCM arrays with `sampling_rate` metadata (mono or channels-first, up to eight channels).
- Relative paths to external audio files within the dataset directory.

Playback uses Qt Multimedia. PCM arrays are converted to WAV on demand. A selected recording may be cached temporarily for repeated playback, avoiding an additional transfer.

Opening remote Parquet reads file metadata and the ranges needed for scalar previews on the first page. Audio, arrays, blobs, structs, and maps show an on-demand marker. Explicit actions and filters or sorts on these columns can read additional ranges. JSONL audio supports base64 and relative file references. Relative audio references are resolved next to the file containing the row, with the selected dataset folder as a fallback.

## Architecture

```mermaid
flowchart TD
    UI[PySide6 / QML desktop interface] --> C[Dataset controller]
    C --> D[Local DuckDB]
    C --> S[SSH and SFTP]
    S --> F[Remote datasets and referenced audio]
    S --> T[Temporary JSONL cache]
    D --> S
    D --> T
    D --> P[Local datasets]
```

Filtering, sorting, pagination, and metadata calculations run locally. Remote Parquet queries and directory navigation reuse the SSH connection. SFTP directory navigation lists entries without transferring file contents.

## Getting Started

### Requirements

- Python 3.11–3.13 (Python 3.12 is used by the build and CI workflows).
- [uv](https://docs.astral.sh/uv/) for dependency management and packaging.
- Windows, Linux, or macOS with a supported Qt runtime.
- For remote access: an SSH server with SFTP. Remote JSONL also needs local disk space for the selected files.

Install uv on Windows:

```powershell
winget install --id astral-sh.uv -e
```

For Linux and macOS, follow the [official uv installation guide](https://docs.astral.sh/uv/getting-started/installation/).

### Run from source

From the repository root:

```bash
uv sync --all-groups --python 3.12
uv run parquet-studio
```

Open a specific dataset directly:

```bash
uv run parquet-studio /path/to/data.parquet
```

On Ubuntu, Qt may require additional system libraries:

```bash
sudo apt-get update
sudo apt-get install -y libegl1 libgl1 libxkbcommon0 libxkbcommon-x11-0 libxcb-cursor0 libdbus-1-3 libpulse0
```

### Try the demo dataset

Generate a synthetic dataset with 128 rows containing multilingual text, embeddings, matrices, serialized NumPy arrays, WAV audio, PCM audio, and metadata. No external dataset downloads are required.

```bash
uv run python scripts/make_demo.py --output demo.parquet
uv run parquet-studio demo.parquet
```

## Connecting to a Remote Dataset over SSH

In Parquet Studio:

1. Select **Open → SSH / SFTP → New connection**, or choose a saved host. Use **Import OpenSSH profiles** to load aliases from `~/.ssh/config`.
2. Enter the hostname, username, port, and optional private key.
3. Authenticate using your SSH agent, private key, or password. Verify the host key fingerprint on the first connection.
4. Enter a remote path, click **Browse**, select a file or directory, and choose **Open selected file / directory**. Turn on **Show all files** to include the rest of the folder contents in the listing.
5. Opening a folder includes its supported dataset files recursively. Parquet is read in ranges as needed, and JSONL is downloaded before opening. The connection profile is saved after a successful open.

Passwords and private-key passphrases are not stored in the configuration file.

Opening the SSH dialog leaves the connection idle. Selecting a remote file from **Recent** opens that file directly with its saved profile. If authentication needs a password or key, the app opens the SSH form with that file selected.

SFTP-only accounts are supported. ProxyJump, ProxyCommand, and interactive MFA are not directly supported in this version. A trusted, separately configured direct tunnel may be used where appropriate.

## Exploring a Dataset

Open a local file, local directory, remote dataset, or an entry in **Recent**. Use **Search** to find text across supported columns, add one or more **Filter** conditions, and sort using the table headers or the **Sort** menu. Active filters can be removed individually or cleared with **Reset all**.

The table supports page sizes from 25 to 500 rows. Select a row to inspect its lightweight metadata. Use **Show array**, **Play audio**, or **Download** to explicitly request a heavy field.

Use **Download** in the **Record** column and choose a file name in **Save as**. A scalar row is saved as JSON. Rows with audio, arrays, or binary values are saved as ZIP archives. Each archive contains `record.json` with the full row. Audio and binary files are included as separate entries, and `audio.json` lists audio files and any references that could not be resolved. Native arrays remain in `record.json`.

### Available filter metrics

| Column type | Supported metrics |
| --- | --- |
| Numeric | Value |
| Text | Character length, byte size |
| Arrays | First-axis length, dimensions, element count |
| Binary | Byte size |
| Map | Entry count |
| Audio structure | Embedded byte size, PCM sample count, PCM duration when sampling rate is available |

Filters support numeric comparisons (`=`, `>`, `<`, `>=`, `<=`), NULL checks, and supported text `contains` and `equals` operations. Multiple filters are combined with AND. Queries are parameterized and column identifiers are escaped.

Encoded audio is not decoded in bulk to determine duration. Available metrics depend on the dataset schema and representation. Deep OFFSET pagination and global sorting may be expensive on very large datasets.

## Building the Application

### Python wheel

```bash
uv build
```

The application is packaged as a platform-independent `py3-none-any` wheel. Native dependencies such as PySide6, DuckDB, NumPy, and cryptography are installed separately for the target operating system.

Install the built wheel (for version 0.1.0):

```bash
uv tool install --python 3.12 dist/parquet_studio-0.1.0-py3-none-any.whl
parquet-studio
```

A Python wheel is not a standalone executable.

### Windows x64 executable and installer

Run this build on a Windows machine. PyInstaller does not cross-compile Windows executables from Linux or macOS.

Install uv and Inno Setup 6 (version 6.3 or later):

```powershell
winget install --id astral-sh.uv -e
winget install --id JRSoftware.InnoSetup -e
```

Build the application and installer:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\build-windows.ps1
```

The script installs the environment, runs tests, generates the demo dataset, performs a QML smoke test, freezes the application with PyInstaller, smoke-tests the executable, and compiles the Inno Setup installer.

Expected output for version 0.1.0:

```text
dist/ParquetStudio/ParquetStudio.exe
installer/ParquetStudio-0.1.0-windows-x64-setup.exe
```

Use `-SkipInstaller` to build only the executable, `-SkipSync` to reuse an existing environment, or `-SkipTests` to skip source tests. The frozen executable smoke test is retained.

For manual PyInstaller builds:

```powershell
uv run pyinstaller --noconfirm --clean --distpath dist --workpath build packaging/parquet_studio.spec
```

The portable distribution must include the complete `dist/ParquetStudio/` directory, including `_internal`. The Inno Setup installer installs the application under `%LOCALAPPDATA%\Programs\ParquetStudio` without administrator privileges.

Windows builds are unsigned by default, so SmartScreen may display a warning. Configure Authenticode signing before public distribution if required.

## GitHub Actions and Releases

The repository includes two workflows:

- [`ci.yml`](.github/workflows/ci.yml): tests, QML smoke tests, and wheel builds on Linux x64, Windows x64, and macOS ARM64 for pushes, pull requests, and manual runs.
- [`release.yml`](.github/workflows/release.yml): tag-triggered wheel builds and validation on all three platforms, plus Windows executable, portable archive, and installer builds.

To publish a release, update `project.version` in `pyproject.toml`, commit the change, and push a matching version tag:

```bash
git tag v0.1.0
git push origin v0.1.0
```

When every required job succeeds, GitHub Actions creates a GitHub Release containing:

```text
parquet_studio-0.1.0-py3-none-any.whl
parquet_studio-0.1.0.tar.gz
ParquetStudio-0.1.0-windows-x64-setup.exe
ParquetStudio-0.1.0-windows-x64-portable.zip
SHA256SUMS.txt
```

Each platform's wheel build remains available as a CI artifact. The release includes a single universal wheel instead of duplicate platform-independent packages. macOS CI targets ARM64; Intel macOS is not separately validated.

The release workflow uses the GitHub token with `contents: write` permission. No SSH credentials are required for CI.

For reproducible dependency resolution, generate and commit the lockfile when package-index access is available:

```bash
uv lock
uv sync --locked --all-groups
```

## Configuration and Security

Settings are stored in the platform-specific user configuration directory, determined by `platformdirs`:

| Platform | Typical configuration directory |
| --- | --- |
| Windows | `%LOCALAPPDATA%\ParquetStudio` |
| Linux | `~/.config/ParquetStudio` |
| macOS | `~/Library/Application Support/ParquetStudio` |

The directory contains `config.json`, `known_hosts`, and `application.log`. Configuration includes saved SSH profiles, recent datasets, and connection preferences. Example:

```json
{
  "profiles": [
    {
      "id": "gpu-1",
      "name": "Training server",
      "host": "gpu.example.org",
      "port": 22,
      "user": "ml",
      "key": "~/.ssh/id_ed25519",
      "path": "/data/datasets",
      "alias": ""
    }
  ],
  "history": []
}
```

The application opens remote files with read-only SFTP operations. SSH host keys are verified, changed known keys are rejected, and credentials are not persisted or logged. Temporary JSONL copies are removed when another dataset replaces them or when the application closes normally.

Audio references inside the dataset directory are resolved directly. Playing or exporting audio from another directory requires confirmation for that directory, including when a symbolic link points outside the dataset. These permissions last while the dataset is open. Pickled NumPy objects and arbitrary code from datasets are not executed. Temporary audio files are removed during normal shutdown.

## Project Structure

```text
parquet-studio/
├── .github/workflows/
│   ├── ci.yml                 # Cross-platform checks
│   └── release.yml            # Tag-triggered release pipeline
├── packaging/
│   ├── parquet_studio.spec    # PyInstaller configuration
│   └── windows/
│       └── ParquetStudio.iss   # Inno Setup installer
├── scripts/
│   ├── build-windows.ps1      # Windows build pipeline
│   ├── check_tag.py            # Release version validation
│   ├── frozen_entry.py         # Frozen application entry point
│   └── make_demo.py            # Synthetic dataset generator
├── src/parquet_studio/
│   ├── qml/Main.qml            # Qt Quick interface
│   ├── app.py                  # Application and CLI entry point
│   ├── backend.py              # Qt models and background workers
│   ├── dataset.py              # DuckDB queries and metadata
│   ├── service.py              # Dataset and session controller
│   ├── ssh.py                  # SSH authentication and SFTP
│   ├── sftp_filesystem.py      # Ranged Parquet reads and memory cache
│   ├── arrays.py               # Safe NumPy array inspection
│   ├── audio.py                # Audio handling and conversion
│   └── settings.py             # Profiles and history
├── tests/
├── pyproject.toml
├── README.md
├── VERIFICATION.md
└── LICENSE
```

## Development and Testing

```bash
uv sync --all-groups --python 3.12
uv run pytest -q
uv run python scripts/make_demo.py --output demo.parquet
uv run python -m parquet_studio --smoke-test demo.parquet
```

The test suite covers query filtering and pagination, array shape inference, ragged arrays, safe NPY decoding, SFTP session reuse and ranged reads, cache cleanup, audio processing, and persistent settings. The smoke test initializes the QML interface using offscreen software rendering and checks dataset opening and row selection.

## Current Limitations and Build Status

- The initial source archive passed 12 available tests; two dependency-dependent test modules were skipped. A Python wheel and source distribution were built offline.
- Full DuckDB, Paramiko, PySide6/QML, and frozen executable integration tests still need to run with all dependencies available. Windows installers and live SSH integration have not yet been verified in the initial Linux build environment. See [VERIFICATION.md](VERIFICATION.md) for details.
- Remote Parquet needs an active connection for uncached data. Queries that scan most of the dataset can transfer a large share of its contents. Remote JSONL needs disk space for its local copy.
- Binary array shapes are only available before retrieval if separately exposed as metadata. Native array metadata may require reading Parquet pages at the dataset host.
- Individual embedded audio and binary array payloads are limited to 256 MiB. Explicitly loading large arrays may consume substantial memory.
- Audio codec availability depends on the platform's Qt Multimedia backend.
- The initial archive does not contain `uv.lock`; create and commit it before relying on locked dependency builds.
- The application does not edit datasets. Reopen datasets that have been modified externally.

## Contributing

Bug reports, feature requests, and pull requests are welcome. For dataset-specific issues, please provide a small synthetic example or a minimal schema that reproduces the problem without exposing private data.

## License

Parquet Studio's own source code is available under the [MIT License](LICENSE). Third-party dependencies and bundled Qt components remain subject to their respective licenses. Review Qt/LGPL, codec, and dependency redistribution requirements before distributing standalone binaries.
