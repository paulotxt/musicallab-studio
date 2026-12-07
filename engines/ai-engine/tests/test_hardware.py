import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from musicallab_engine.hardware.detect import (
    TorchInfo,
    detect_hardware,
    parse_nvidia_smi_csv,
    select_device,
)


def test_parse_nvidia_smi_csv() -> None:
    gpus = parse_nvidia_smi_csv("NVIDIA GeForce RTX 4060, 8188, 6789, 610.88, 8.9\n")
    assert len(gpus) == 1
    assert gpus[0].vram_total_mb == 8188
    assert gpus[0].compute_capability == "8.9"


def test_parse_nvidia_smi_csv_tolerates_na() -> None:
    gpus = parse_nvidia_smi_csv("Some GPU, [N/A], [N/A], 1.0, [N/A]\nbroken line\n")
    assert len(gpus) == 1
    assert gpus[0].vram_total_mb is None


@pytest.mark.parametrize(
    ("info", "expected"),
    [
        (TorchInfo(installed=True, cuda_available=True, cuda_functional=True), "cuda"),
        (TorchInfo(installed=True, cuda_available=True, cuda_functional=False), "cpu"),
        (TorchInfo(installed=True, mps_available=True), "mps"),
        (TorchInfo(installed=False), "cpu"),
    ],
)
def test_select_device_requires_functional_accelerator(info: TorchInfo, expected: str) -> None:
    assert select_device(info) == expected


def test_detect_without_torch(tmp_path: Path) -> None:
    report = detect_hardware(tmp_path, include_torch=False)
    assert report.memory.total_bytes > 0
    assert report.cpu.logical_cores and report.cpu.logical_cores > 0
    assert report.selected_device == "cpu"


@pytest.mark.skipif(shutil.which("nvidia-smi") is None, reason="no NVIDIA driver")
def test_nvidia_vram_not_from_wmi(tmp_path: Path) -> None:
    report = detect_hardware(tmp_path, include_torch=False)
    assert report.gpus, "nvidia-smi present but no GPU parsed"
    # WMI AdapterRAM caps at 4095 MB; nvidia-smi must report the real size.
    assert report.gpus[0].vram_total_mb is not None and report.gpus[0].vram_total_mb > 0


def test_hardware_endpoint(client: TestClient) -> None:
    body = client.get("/api/v1/system/hardware").json()
    assert set(body) == {"os", "cpu", "memory", "gpus", "torch", "selected_device", "disk"}
    assert body["selected_device"] in {"cuda", "mps", "cpu"}
