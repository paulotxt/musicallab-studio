"""GPU pack (Phase 07, ADR-021): the CUDA build of torch/torchaudio, downloaded by the user.

The installer ships the CPU wheels. On a machine with an NVIDIA driver new enough for the CUDA
build, the app offers the "torch_cuda" manifest entry: the official cu130 wheels from
download.pytorch.org, pinned by size and SHA-256 like any model. After the download is verified,
the wheels are unpacked into <data_dir>/runtime/torch_cuda-<version>/ and deleted. The next time
the packaged engine starts, `activate()` puts that folder first on sys.path, before torch is ever
imported, so `import torch` loads the CUDA build. Nothing here runs in the dev venv (which already
has the CUDA build): `MLAB_ENGINE_PACKAGED=1` is set only by the release launcher.

Standard library only: this module runs before any third-party import.
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Callable

PIPELINE = "torch_cuda"
# cuDriverGetVersion() of a driver that runs CUDA 13.0 (the cu130 build).
MIN_DRIVER_CUDA = 13000
READY = "READY.json"
REMOVE = "REMOVE"

_active: Path | None = None


def packaged() -> bool:
    return os.environ.get("MLAB_ENGINE_PACKAGED") == "1"


def driver_cuda_version() -> int | None:
    """Highest CUDA version the installed NVIDIA driver supports (e.g. 13000), or None.

    nvcuda.dll is installed by the NVIDIA display driver in System32; it is loaded by absolute
    path (never from the search path) and only cuDriverGetVersion is called.
    """
    if sys.platform != "win32":
        return None
    path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvcuda.dll"
    if not path.is_file():
        return None
    try:
        lib = ctypes.WinDLL(str(path))
        version = ctypes.c_int(0)
        if lib.cuDriverGetVersion(ctypes.byref(version)) != 0:
            return None
        return version.value
    except (OSError, AttributeError):
        return None


def runtime_dir(data_dir: Path) -> Path:
    return data_dir / "runtime"


def pack_dir(data_dir: Path, version: str) -> Path:
    return runtime_dir(data_dir) / f"{PIPELINE}-{version}"


def installed(data_dir: Path, version: str, combined_sha256: str) -> bool:
    marker = pack_dir(data_dir, version) / READY
    if (pack_dir(data_dir, version) / REMOVE).exists():
        return False
    try:
        return json.loads(marker.read_text("utf-8")).get("sha256") == combined_sha256
    except (OSError, ValueError):
        return False


def active() -> Path | None:
    """The pack folder this process imported torch from (resolved), if any."""
    return _active


def is_active(data_dir: Path, version: str) -> bool:
    return _active is not None and _active == pack_dir(data_dir, version).resolve()


# Only for compiling C++ extensions against torch, never done by the engine: not unpacked.
SKIPPED_PREFIXES = ("torch/include/", "torch/share/")


_EXTENDED = "\\\\?\\"  # the four characters \\?\


def _long(path: Path) -> Path:
    """Windows extended-length form of an absolute path. The torch wheel carries license files
    nested deeper than MAX_PATH (260) once under %LOCALAPPDATA%; plain paths fail there with
    WinError 206 (found in the Phase 07 acceptance)."""
    if sys.platform != "win32":
        return path
    text = str(path.resolve())
    if text.startswith(_EXTENDED):
        return path
    if text.startswith("\\\\"):  # UNC share: \\server\share -> \\?\UNC\server\share
        return Path(_EXTENDED + "UNC\\" + text[2:])
    return Path(_EXTENDED + text)


def _rmtree(path: Path) -> None:
    shutil.rmtree(_long(path), ignore_errors=True)


def _safe_extract(archive: zipfile.ZipFile, target: Path, on_bytes: Callable[[int], None]) -> None:
    root = _long(target)
    for info in archive.infolist():
        # Normalized without touching the disk: no "..", no absolute or drive-letter names.
        parts = Path(info.filename.replace("\\", "/")).parts
        if not parts or info.filename.startswith(("/", "\\")) or ":" in info.filename or ".." in parts:
            raise ValueError(f"unsafe path in wheel: {info.filename}")
        dest = root.joinpath(*parts)
        if info.filename.startswith(SKIPPED_PREFIXES) or (
            info.filename.startswith("torch/lib/") and info.filename.endswith(".lib")
        ):
            on_bytes(info.file_size)
            continue
        if info.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(info) as src, dest.open("wb") as out:
            shutil.copyfileobj(src, out, 1 << 20)
        on_bytes(info.file_size)


def install(data_dir: Path, version: str, combined_sha256: str, wheels: list[Path],
            on_progress: Callable[[float], None] = lambda _f: None) -> Path:
    """Unpacks verified wheels into the pack folder (atomically: a temp folder, then a rename)."""
    final = pack_dir(data_dir, version)
    temp = final.with_name(final.name + ".tmp")
    _rmtree(temp)
    temp.mkdir(parents=True)
    try:
        archives = [zipfile.ZipFile(w) for w in wheels]
        try:
            total = sum(i.file_size for a in archives for i in a.infolist()) or 1
            done = 0

            def count(n: int) -> None:
                nonlocal done
                done += n
                on_progress(done / total)

            for archive in archives:
                _safe_extract(archive, temp, count)
        finally:
            for a in archives:
                a.close()
        (temp / READY).write_text(json.dumps({"id": PIPELINE, "version": version, "sha256": combined_sha256}), "utf-8")
        if final.exists():
            _rmtree(final)
        os.replace(temp, final)
    except BaseException:
        _rmtree(temp)  # a failed install leaves nothing behind (the wheels stay for a retry)
        raise
    return final


def remove(data_dir: Path, version: str) -> bool:
    """Deletes the pack now, or marks it for deletion at the next start if torch came from it.

    Returns True when the folder is already gone.
    """
    folder = pack_dir(data_dir, version)
    if not folder.exists():
        return True
    if is_active(data_dir, version):
        (folder / REMOVE).write_text("", "utf-8")
        return False
    _rmtree(folder)
    return not folder.exists()


def activate(data_dir: Path, version: str, combined_sha256: str) -> Path | None:
    """Engine bootstrap, before torch is imported: finish pending removals, then put a ready pack
    first on sys.path when the driver can run it. Returns the folder used, or None (CPU torch)."""
    global _active
    root = runtime_dir(data_dir)
    if root.is_dir():
        for folder in root.iterdir():
            if folder.is_dir() and ((folder / REMOVE).exists() or folder.name.endswith(".tmp")):
                _rmtree(folder)
    if not packaged() or "torch" in sys.modules:
        return None
    if not installed(data_dir, version, combined_sha256):
        return None
    driver = driver_cuda_version()
    if driver is None or driver < MIN_DRIVER_CUDA:
        return None
    folder = pack_dir(data_dir, version)
    sys.path.insert(0, str(folder))
    _active = folder.resolve()  # compared with resolved paths (Settings resolves data_dir)
    return folder
