"""Builds the native Signalsmith Stretch used by the audio export (ADR-022).

Downloads two MIT sources, each pinned by size and SHA-256, into
engines/ai-engine/vendor/signalsmith/:
  signalsmith-stretch at commit 222093b (the commit of the npm package 1.3.2 that the playback
  worklet runs, so export and playback use the same algorithm version), and
  signalsmith-linear 0.1.2 (the FFT/STFT it includes; the version that commit's CMakeLists pins).
Then compiles engines/ai-engine/native/mlab_stretch.cpp with MSVC (VS 2022 Build Tools, x64,
/O2 /fp:precise, static CRT: the DLL imports nothing beyond kernel32) into
engines/ai-engine/vendor/stretch/mlab_stretch.dll, next to the two licenses and BUILD.json.

Usage (from the repo root, with the dev venv's python):
  engines\\ai-engine\\.venv\\Scripts\\python.exe infrastructure\\scripts\\build_stretch.py
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "engines" / "ai-engine"
SOURCE = ENGINE / "native" / "mlab_stretch.cpp"
VENDOR = ENGINE / "vendor" / "signalsmith"
OUT = ENGINE / "vendor" / "stretch"
DLL = "mlab_stretch.dll"

SOURCES = {
    "signalsmith-stretch": {
        "url": "https://github.com/Signalsmith-Audio/signalsmith-stretch/archive/222093b4cc13ddb4d07c826bc3c1559326091731.tar.gz",
        "size": 527135,
        "sha256": "37a2ba3c9770981557c617b53578cd1988d6baec7f06aaa7840730cfc7ffc2a6",
        "dir": "signalsmith-stretch-222093b4cc13ddb4d07c826bc3c1559326091731",
        "version": "1.3.2 (commit 222093b)",
    },
    "signalsmith-linear": {
        "url": "https://github.com/Signalsmith-Audio/linear/archive/refs/tags/0.1.2.tar.gz",
        "size": 46951,
        "sha256": "9c7293c9a0d53d40b4c7de53da5cc1f847f056443108bf2c999881b9e7934dd1",
        "dir": "linear-0.1.2",
        "version": "0.1.2",
    },
}
VS_ROOTS = [
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft Visual Studio" / "2022",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft Visual Studio" / "2022",
]
CL_FLAGS = ["/nologo", "/LD", "/O2", "/fp:precise", "/EHsc", "/std:c++17", "/MT", "/W3"]


def log(msg: str) -> None:
    print(msg, flush=True)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(name: str, spec: dict) -> Path:
    target = VENDOR / "downloads" / f"{name}.tar.gz"
    if not (target.is_file() and target.stat().st_size == spec["size"] and sha256(target) == spec["sha256"]):
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        log(f"download {spec['url']}")
        with urllib.request.urlopen(spec["url"], timeout=60) as resp, part.open("wb") as f:
            shutil.copyfileobj(resp, f, 1 << 20)
        if part.stat().st_size != spec["size"] or sha256(part) != spec["sha256"]:
            part.unlink()
            raise SystemExit(f"size or SHA-256 mismatch for {name}")
        os.replace(part, target)
    return target


def extract(name: str, spec: dict) -> Path:
    folder = VENDOR / spec["dir"]
    if not folder.is_dir():
        with tarfile.open(fetch(name, spec)) as tar:
            tar.extractall(VENDOR, filter="data")  # refuses absolute paths, links and ".."
    return folder


def vcvars() -> Path:
    for root in VS_ROOTS:
        for found in sorted(root.glob("*/VC/Auxiliary/Build/vcvars64.bat"), reverse=True):
            return found
    raise SystemExit("MSVC not found: install the Visual Studio 2022 Build Tools (C++ workload)")


def main() -> None:
    stretch = extract("signalsmith-stretch", SOURCES["signalsmith-stretch"])
    linear = extract("signalsmith-linear", SOURCES["signalsmith-linear"])
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mlab-stretch-") as tmp:
        work = Path(tmp)
        cl = " ".join(CL_FLAGS + [f'/I "{stretch}"', f'/I "{linear / "include"}"', f'"{SOURCE}"',
                                  f'/Fe:"{work / DLL}"', f'/Fo:"{work}\\\\"', "/link /NOLOGO"])
        script = work / "build.cmd"
        script.write_text(f'@echo off\r\ncall "{vcvars()}" >nul 2>&1 || exit /b 1\r\ncl {cl}\r\n', "ascii")
        log("compile mlab_stretch.cpp (MSVC x64, /fp:precise, static CRT)")
        res = subprocess.run(["cmd", "/d", "/c", str(script)], cwd=work, capture_output=True, text=True,
                             encoding="oem", errors="replace")
        if res.returncode != 0 or not (work / DLL).is_file():
            raise SystemExit(f"cl failed:\n{res.stdout}\n{res.stderr}")
        shutil.copy2(work / DLL, OUT / DLL)
    shutil.copy2(stretch / "LICENSE.txt", OUT / "LICENSE-signalsmith-stretch.txt")
    shutil.copy2(linear / "LICENSE.txt", OUT / "LICENSE-signalsmith-linear.txt")
    build = {
        "dll": DLL, "dll_sha256": sha256(OUT / DLL), "source_sha256": sha256(SOURCE), "flags": CL_FLAGS,
        "sources": {k: {"version": v["version"], "url": v["url"], "sha256": v["sha256"]} for k, v in SOURCES.items()},
    }
    (OUT / "BUILD.json").write_text(json.dumps(build, indent=2), "utf-8")
    log(f"ok: {OUT / DLL} ({(OUT / DLL).stat().st_size} bytes)")


if __name__ == "__main__":
    main()
