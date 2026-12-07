"""Hardware detection (ADR-007).

VRAM comes from nvidia-smi or torch, never from WMI (Win32_VideoController.AdapterRAM overflows at 4 GB).
Accelerator availability is decided by a real tensor operation on the device, not by the GPU name.
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Literal

import psutil
from pydantic import BaseModel

logger = logging.getLogger(__name__)

Device = Literal["cuda", "mps", "cpu"]
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Every subprocess MUST use stdin=DEVNULL: the stdin watchdog thread blocks in ReadFile on the
# parent pipe, and on Windows CreateProcess cannot duplicate a synchronous pipe handle with a
# pending read, so inheriting stdin deadlocks the request (found in the Phase 01 smoke test).


class OsInfo(BaseModel):
    system: str
    release: str
    version: str
    machine: str


class CpuInfo(BaseModel):
    model: str
    physical_cores: int | None
    logical_cores: int | None


class MemoryInfo(BaseModel):
    total_bytes: int
    available_bytes: int


class GpuInfo(BaseModel):
    vendor: str
    name: str
    vram_total_mb: int | None
    vram_free_mb: int | None
    driver_version: str | None
    compute_capability: str | None


class TorchInfo(BaseModel):
    installed: bool
    version: str | None = None
    cuda_build: str | None = None
    cuda_available: bool = False
    cuda_functional: bool = False
    mps_available: bool = False
    error: str | None = None


class DiskInfo(BaseModel):
    path: str
    total_bytes: int
    free_bytes: int


class HardwareReport(BaseModel):
    os: OsInfo
    cpu: CpuInfo
    memory: MemoryInfo
    gpus: list[GpuInfo]
    torch: TorchInfo
    selected_device: Device
    disk: DiskInfo


def _os_info() -> OsInfo:
    release = platform.release()
    version = platform.version()
    if sys.platform == "win32":
        # Windows 11 still reports major version 10; build >= 22000 is Windows 11.
        try:
            build = int(version.split(".")[-1])
            if release == "10" and build >= 22000:
                release = "11"
        except ValueError:
            pass
    return OsInfo(system=platform.system(), release=release, version=version, machine=platform.machine())


def _cpu_model() -> str:
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            ) as key:
                return str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
        except OSError:
            pass
    elif sys.platform == "darwin":
        try:
            out = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5, check=True,
            )
            return out.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or "unknown"


def parse_nvidia_smi_csv(output: str) -> list[GpuInfo]:
    """Parses `--query-gpu=name,memory.total,memory.free,driver_version,compute_cap --format=csv,noheader,nounits`."""
    gpus: list[GpuInfo] = []
    for raw in output.strip().splitlines():
        parts = [p.strip() for p in raw.split(",")]
        if len(parts) < 5:
            continue

        def _int(value: str) -> int | None:
            try:
                return int(float(value))
            except ValueError:
                return None

        gpus.append(
            GpuInfo(
                vendor="nvidia",
                name=parts[0],
                vram_total_mb=_int(parts[1]),
                vram_free_mb=_int(parts[2]),
                driver_version=parts[3] or None,
                compute_capability=parts[4] or None,
            )
        )
    return gpus


def _nvidia_gpus() -> list[GpuInfo]:
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return []
    try:
        out = subprocess.run(
            [
                exe,
                "--query-gpu=name,memory.total,memory.free,driver_version,compute_cap",
                "--format=csv,noheader,nounits",
            ],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10, check=True,
            creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("nvidia-smi failed: %s", exc)
        return []
    return parse_nvidia_smi_csv(out.stdout)


_torch_lock = threading.Lock()
_torch_cache: TorchInfo | None = None


def probe_torch(force: bool = False) -> TorchInfo:
    """Imports torch lazily (slow, ~seconds) and runs a real op on each accelerator. Cached."""
    global _torch_cache
    with _torch_lock:
        if _torch_cache is not None and not force:
            return _torch_cache
        info = _probe_torch_uncached()
        _torch_cache = info
        return info


def _probe_torch_uncached() -> TorchInfo:
    try:
        import torch
    except ImportError:
        return TorchInfo(installed=False)
    except Exception as exc:  # noqa: BLE001 — a broken torch install must not crash the engine
        return TorchInfo(installed=False, error=f"{exc.__class__.__name__}: {exc}")

    info = TorchInfo(installed=True, version=torch.__version__, cuda_build=torch.version.cuda)
    try:
        info.cuda_available = bool(torch.cuda.is_available())
        if info.cuda_available:
            a = torch.ones((64, 64), device="cuda")
            info.cuda_functional = bool(float((a @ a).sum().item()) == 64.0 * 64 * 64)
            torch.cuda.synchronize()
    except Exception as exc:  # noqa: BLE001
        info.cuda_functional = False
        info.error = f"cuda: {exc}"
    try:
        mps = getattr(torch.backends, "mps", None)
        if mps is not None and mps.is_available():
            b = torch.ones(4, device="mps")
            info.mps_available = bool(float(b.sum().item()) == 4.0)
    except Exception as exc:  # noqa: BLE001
        info.mps_available = False
        info.error = f"mps: {exc}"
    return info


def select_device(torch_info: TorchInfo) -> Device:
    if torch_info.cuda_functional:
        return "cuda"
    if torch_info.mps_available:
        return "mps"
    return "cpu"


def detect_hardware(disk_path: Path, include_torch: bool = True) -> HardwareReport:
    vm = psutil.virtual_memory()
    usage = shutil.disk_usage(disk_path)
    torch_info = probe_torch() if include_torch else TorchInfo(installed=False, error="not probed")
    return HardwareReport(
        os=_os_info(),
        cpu=CpuInfo(
            model=_cpu_model(),
            physical_cores=psutil.cpu_count(logical=False),
            logical_cores=psutil.cpu_count(logical=True) or os.cpu_count(),
        ),
        memory=MemoryInfo(total_bytes=vm.total, available_bytes=vm.available),
        gpus=_nvidia_gpus(),
        torch=torch_info,
        selected_device=select_device(torch_info),
        disk=DiskInfo(path=str(disk_path), total_bytes=usage.total, free_bytes=usage.free),
    )
