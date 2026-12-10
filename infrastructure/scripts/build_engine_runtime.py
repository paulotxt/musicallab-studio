"""Builds the engine runtime that ships inside the installer (Phase 07, ADR-021).

Output: build/engine/
  python/          official CPython 3.12 embeddable package (python.org), with a ._pth that limits
                   sys.path to the stdlib zip, ../app and ../site-packages (no site, no PYTHONPATH)
  site-packages/   the packages of the tested dev venv, minus dev tools, with the CUDA torch and
                   torchaudio replaced by the official CPU wheels (the GPU pack is downloaded by
                   the app from download.pytorch.org, see ai_models/manifest.json "torch_cuda")
  app/             the musicallab_engine package
  ffmpeg/          the pinned LGPL FFmpeg (infrastructure/scripts/setup-ffmpeg-lgpl.ps1)
  BUILD.json       versions, hashes and sizes

Downloads (cached in build/_downloads, each pinned by size and SHA-256): the embeddable Python
zip and the two CPU wheels. Everything else is copied from engines/ai-engine/.venv, so the shipped
packages are byte-for-byte the ones the tests ran on.

Usage (from the repo root, with the dev venv's python):
  engines\\ai-engine\\.venv\\Scripts\\python.exe infrastructure\\scripts\\build_engine_runtime.py
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ENGINE = REPO / "engines" / "ai-engine"
VENV_SITE = ENGINE / ".venv" / "Lib" / "site-packages"
FFMPEG_LGPL = ENGINE / "vendor" / "ffmpeg-lgpl"
STRETCH = ENGINE / "vendor" / "stretch"  # mlab_stretch.dll + licenses (build_stretch.py, ADR-022)
OUT = REPO / "build" / "engine"
DOWNLOADS = REPO / "build" / "_downloads"
MARKER = "musicallab-engine-runtime"

PYTHON_EMBED = {
    "url": "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip",
    "size": 11133606,
    # digest from the official .sigstore bundle published next to the zip
    "sha256": "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3",
}
CPU_WHEELS = [
    {
        "url": "https://download.pytorch.org/whl/cpu/torch-2.14.1%2Bcpu-cp312-cp312-win_amd64.whl",
        "size": 123996008,
        "sha256": "c52adc3bd526ff7fc5bdcc58fc4a76e6214d09951b646ffe5256ebd7ba60cef1",
    },
    {
        "url": "https://download.pytorch.org/whl/cpu/torchaudio-2.11.0%2Bcpu-cp312-cp312-win_amd64.whl",
        "size": 326400,
        "sha256": "95d517bd1a0a28dacd1c37550ced95cab64f3a7a4ef9b8219b41049388a71163",
    },
]
# Distributions replaced (CUDA builds) or not shipped (dev tools, the editable install).
REPLACED = ["torch", "torchaudio"]
DEV_ONLY = ["pip", "setuptools", "pytest", "pluggy", "iniconfig", "musicallab_engine"]
DEV_ONLY_FILES = ["distutils-precedence.pth"]
DEV_ONLY_PREFIXES = ["__editable__", "_distutils_hack"]
TORCH_BUILD_ONLY = ["torch/include", "torch/share", "torch/lib/*.lib"]

# Microsoft Visual C++ runtime, deployed app-local next to python.exe (user decision 2026-12-09):
# torch, torchaudio, numba and scikit-learn import msvcp140.dll, vcruntime140_threads.dll,
# msvcp140_atomic_wait.dll and vcomp140.dll, which a clean Windows does not have. Copied from the
# VS 2022 redistributable folder ("Distributable Code" of the Visual Studio license). The
# application directory comes before System32 in the DLL search order, so these are the ones loaded.
VS_ROOTS = [
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft Visual Studio" / "2022",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft Visual Studio" / "2022",
]
CRT_FOLDERS = {"Microsoft.VC143.CRT": ["*.dll"], "Microsoft.VC143.OpenMP": ["vcomp140.dll"]}


def log(msg: str) -> None:
    print(msg, flush=True)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(spec: dict) -> Path:
    name = urllib.request.url2pathname(spec["url"].rsplit("/", 1)[1]).replace("%2B", "+")
    target = DOWNLOADS / name
    if not (target.is_file() and target.stat().st_size == spec["size"] and sha256(target) == spec["sha256"]):
        DOWNLOADS.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        log(f"download {spec['url']}")
        with urllib.request.urlopen(spec["url"], timeout=60) as resp, part.open("wb") as f:
            shutil.copyfileobj(resp, f, 1 << 20)
        if part.stat().st_size != spec["size"]:
            part.unlink()
            raise SystemExit(f"size mismatch for {name}")
        if sha256(part) != spec["sha256"]:
            part.unlink()
            raise SystemExit(f"SHA-256 mismatch for {name}")
        os.replace(part, target)
    return target


def dist_files(dist_info: Path) -> list[Path]:
    """Files of an installed distribution, from its RECORD (paths relative to site-packages)."""
    out = []
    for line in (dist_info / "RECORD").read_text(encoding="utf-8").splitlines():
        rel = line.split(",", 1)[0]
        if rel and not rel.startswith(".."):
            out.append(Path(rel))
    return out


def excluded_paths() -> set[Path]:
    """Top-level entries of site-packages that are not copied."""
    skip: set[Path] = set()
    for info in VENV_SITE.glob("*.dist-info"):
        name = info.name.split("-", 1)[0].lower().replace("-", "_")
        if name in REPLACED or name in DEV_ONLY:
            skip.add(Path(info.name))
            for rel in dist_files(info):
                skip.add(Path(rel.parts[0]))
    for entry in VENV_SITE.iterdir():
        if entry.name in DEV_ONLY_FILES or any(entry.name.startswith(p) for p in DEV_ONLY_PREFIXES):
            skip.add(Path(entry.name))
    return skip


def ignore_caches(_dir: str, names: list[str]) -> set[str]:
    return {n for n in names if n == "__pycache__" or n.endswith(".pyc")}


def tree_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


LICENSE_NAMES = ("licen", "copying", "notice", "authors")


def write_notices(site: Path) -> None:
    """THIRD_PARTY_NOTICES.txt at the runtime root: every bundled component, its license and the
    full license texts the component ships (Python, FFmpeg, each installed distribution)."""
    from importlib.metadata import distributions

    rule = "=" * 78

    def banner(*lines: str) -> str:
        return "\n".join([rule, *lines, rule])

    parts = [
        "MusicalLab Studio - third-party software in the audio engine",
        "",
        "The engine bundles the components below, unmodified. Each keeps its own license; the full",
        "texts follow. LGPL components (FFmpeg, libsoxr/python-soxr, libsndfile) are dynamically",
        "loaded libraries that can be replaced by the user; their sources are linked below.",
        "",
        banner(f"CPython {PYTHON_EMBED['url'].split('/')[-2]} (embeddable package, python.org) - PSF License"),
        (OUT / "python" / "LICENSE.txt").read_text("utf-8", errors="replace"),
        banner("FFmpeg (LGPL build, shared libraries) - GNU LGPL v3 or later"),
        (OUT / "ffmpeg" / "BUILD.txt").read_text("utf-8-sig", errors="replace"),
        (OUT / "ffmpeg" / "LICENSE.txt").read_text("utf-8", errors="replace"),
        banner("Signalsmith Stretch 1.3.2 + signalsmith-linear 0.1.2 (stretch/mlab_stretch.dll) - MIT",
               "Source: https://github.com/Signalsmith-Audio/signalsmith-stretch (built by build_stretch.py)"),
        *(f.read_text("utf-8", errors="replace") for f in sorted((OUT / "stretch").glob("LICENSE*"))),
    ]
    dists = sorted(distributions(path=[str(site)]), key=lambda d: d.metadata["Name"].lower())
    index = []
    for dist in dists:
        meta = dist.metadata
        lic = meta.get("License-Expression") or (meta.get("License") or "").strip().splitlines()[0:1]
        lic = lic if isinstance(lic, str) else (lic[0] if lic else "")
        if not lic or len(lic) > 80:
            lic = "; ".join(c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License"))
        index.append(f"  {meta['Name']} {meta['Version']}: {lic or 'see license text'}")
        texts = [f for f in dist.files or [] if any(k in f.name.lower() for k in LICENSE_NAMES)
                 and not f.name.endswith((".py", ".pyc"))]
        urls = [u.split(",", 1)[1].strip() for u in meta.get_all("Project-URL") or []]
        source = meta.get("Home-page") or (urls[0] if urls else f"https://pypi.org/project/{meta['Name']}")
        parts.append(banner(f"{meta['Name']} {meta['Version']} - {lic}", f"Source: {source}"))
        for f in texts:
            path = Path(dist.locate_file(f))
            if path.is_file() and path.stat().st_size < 2_000_000:
                parts.append(f"--- {f}")
                parts.append(path.read_text("utf-8", errors="replace"))
    native = [
        "  Microsoft Visual C++ runtime (python/msvcp140*.dll, vcruntime140*.dll, concrt140.dll,",
        "    vccorlib140.dll, vcomp140.dll): Microsoft, redistributed app-local as Distributable Code",
        "    of the Visual Studio 2022 license.",
        "  Intel OpenMP runtime (torch/lib/libiomp5md.dll): Intel proprietary license, redistributed",
        "    inside the official PyTorch wheel.",
        "  libsndfile (_soundfile_data/libsndfile_x64.dll): GNU LGPL 2.1, https://github.com/libsndfile/libsndfile",
        "  libsoxr (inside soxr/soxr_ext.pyd): GNU LGPL 2.1, https://github.com/dofuuz/python-soxr",
    ]
    head = parts[:6] + ["Python packages:"] + index + ["", "Native libraries inside those packages:"] + native + [""]
    (OUT / "THIRD_PARTY_NOTICES.txt").write_text("\n".join(head + parts[6:]) + "\n", "utf-8")


def pe_imports(path: Path) -> list[str]:
    """DLL names in a PE32+ file's import table (enough to check the stretch DLL needs no CRT)."""
    import struct

    data = path.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    sections, opt_size = struct.unpack_from("<H", data, pe + 6)[0], struct.unpack_from("<H", data, pe + 20)[0]
    opt = pe + 24
    import_rva = struct.unpack_from("<I", data, opt + 112 + 8)[0]  # data directory 1 (PE32+)
    table = [struct.unpack_from("<IIIII", data, pe + 24 + opt_size + 40 * i + 8) for i in range(sections)]

    def offset(rva: int) -> int:
        for vsize, vaddr, _rsize, raw, _ in table:
            if vaddr <= rva < vaddr + max(vsize, _rsize):
                return rva - vaddr + raw
        raise ValueError(f"RVA {rva:#x} outside the sections of {path}")

    names, at = [], offset(import_rva)
    while True:
        name_rva = struct.unpack_from("<I", data, at + 12)[0]
        if name_rva == 0:
            return names
        start = offset(name_rva)
        names.append(data[start:data.index(b"\0", start)].decode("ascii"))
        at += 20


def vc_redist() -> Path:
    """Newest x64 redistributable folder of an installed Visual Studio 2022 (any edition)."""
    found = [p for root in VS_ROOTS for p in root.glob("*/VC/Redist/MSVC/14.*/x64")
             if (p / "Microsoft.VC143.CRT").is_dir()]
    if not found:
        raise SystemExit("Visual C++ redistributable folder not found (VS 2022 Build Tools)")
    return max(found, key=lambda p: tuple(int(x) for x in p.parent.name.split(".")))


def main() -> None:
    if not (FFMPEG_LGPL / "BUILD.txt").is_file():
        raise SystemExit("LGPL FFmpeg missing: run infrastructure/scripts/setup-ffmpeg-lgpl.ps1 first")
    if not (STRETCH / "mlab_stretch.dll").is_file():
        raise SystemExit("stretch DLL missing: run infrastructure/scripts/build_stretch.py first")
    if OUT.exists():
        if not (OUT / "BUILD.json").is_file() or json.loads((OUT / "BUILD.json").read_text())["marker"] != MARKER:
            raise SystemExit(f"{OUT} exists and is not an engine runtime build: not deleting it")
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)

    log("python: embeddable package")
    with zipfile.ZipFile(fetch(PYTHON_EMBED)) as z:
        z.extractall(OUT / "python")
    pth = next((OUT / "python").glob("python3*._pth"))
    stdlib_zip = next((OUT / "python").glob("python3*.zip")).name
    # No "import site": no .pth processing, no user site-packages. PYTHONPATH/PYTHONHOME are
    # ignored whenever a ._pth file exists.
    pth.write_text(f"{stdlib_zip}\n.\n..\\app\n..\\site-packages\n", encoding="ascii")

    redist = vc_redist()
    log(f"python: Visual C++ runtime {redist.parent.name} (app-local)")
    for folder, patterns in CRT_FOLDERS.items():
        for pattern in patterns:
            for dll in (redist / folder).glob(pattern):
                shutil.copy2(dll, OUT / "python" / dll.name)  # newer vcruntime140*.dll replace the zip's

    log("site-packages: copy from the dev venv")
    skip = excluded_paths()
    site = OUT / "site-packages"
    site.mkdir()
    for entry in sorted(VENV_SITE.iterdir()):
        if Path(entry.name) in skip or entry.name == "__pycache__":
            continue
        if entry.is_dir():
            shutil.copytree(entry, site / entry.name, ignore=ignore_caches)
        else:
            shutil.copy2(entry, site / entry.name)

    log("site-packages: CPU torch and torchaudio wheels")
    wheels = [fetch(w) for w in CPU_WHEELS]
    subprocess.run([sys.executable, "-m", "pip", "install", "--no-deps", "--no-index", "--no-compile",
                    "--disable-pip-version-check", "--target", str(site), *map(str, wheels)], check=True)

    # C++ headers, CMake files and import libraries: only for compiling torch extensions, which
    # the engine never does (9,500 files, ~100 MB).
    for rel in TORCH_BUILD_ONLY:
        for path in site.glob(rel):
            shutil.rmtree(path) if path.is_dir() else path.unlink()

    log("app: musicallab_engine")
    shutil.copytree(ENGINE / "musicallab_engine", OUT / "app" / "musicallab_engine", ignore=ignore_caches)

    log("ffmpeg: LGPL build")
    shutil.copytree(FFMPEG_LGPL, OUT / "ffmpeg")

    log("stretch: mlab_stretch.dll (Signalsmith Stretch, MIT)")
    shutil.copytree(STRETCH, OUT / "stretch")
    # Built with /MT: the DLL must not need any CRT DLL (a clean Windows has none).
    imports = [n.lower() for n in pe_imports(OUT / "stretch" / "mlab_stretch.dll")]
    if any(not (n == "kernel32.dll" or n.startswith("api-ms-win-core")) for n in imports):
        raise SystemExit(f"mlab_stretch.dll imports more than KERNEL32: {imports}")

    log("bytecode: compileall with the embedded interpreter")
    py = OUT / "python" / "python.exe"
    # Some packages carry test files that do not compile on 3.12; those stay as source only.
    subprocess.run([str(py), "-I", "-m", "compileall", "-q", "-j", "0", str(OUT / "app"), str(site)],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    log("smoke test")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "MLAB_", "VIRTUAL_ENV"))}
    env["MLAB_FFMPEG_DIR"] = str(OUT / "ffmpeg")
    probe = (
        "import sys, json, torch, torchaudio, numpy, librosa, demucs.apply, beat_this.model.beat_tracker;"
        "import musicallab_engine.server, musicallab_engine.analysis.chords_backend, sklearn.cluster, psutil;"
        "import numba; numba.njit(lambda x: x + 1)(1);"
        "from musicallab_engine.audio import ffmpeg;"
        "crt = sorted({m.path for m in psutil.Process().memory_maps() if m.path.lower().rsplit(chr(92), 1)[-1]"
        " .startswith(('msvcp140', 'vcruntime140', 'vcomp140', 'concrt140'))});"
        "print(json.dumps({'python': sys.version.split()[0], 'torch': torch.__version__,"
        " 'torchaudio': torchaudio.__version__, 'cuda_build': torch.version.cuda, 'numpy': numpy.__version__,"
        " 'librosa': librosa.__version__, 'ffmpeg': ffmpeg.version(), 'path': sys.path, 'crt': crt}))"
    )
    res = subprocess.run([str(py), "-I", "-c", probe], cwd=OUT / "app", env=env, capture_output=True, text=True)
    if res.returncode != 0:
        raise SystemExit(f"smoke test failed:\n{res.stderr[-3000:]}")
    smoke = json.loads(res.stdout.strip().splitlines()[-1])
    if smoke["cuda_build"] is not None or not smoke["torch"].endswith("+cpu"):
        raise SystemExit(f"expected the CPU torch, got {smoke['torch']}")
    if any("site-packages" in p and not p.startswith(str(OUT)) for p in smoke["path"]):
        raise SystemExit(f"sys.path leaks outside the runtime: {smoke['path']}")
    # The VC++ runtime must come from the runtime itself: a clean Windows has none in System32.
    outside = [p for p in smoke.pop("crt") if not p.lower().startswith(str(OUT).lower())]
    if outside:
        raise SystemExit(f"Visual C++ runtime loaded from outside the runtime: {outside}")

    # The stretch DLL as the launcher finds it (MLAB_ENGINE_PACKAGED=1: <runtime>/stretch).
    stretch_env = {**env, "MLAB_ENGINE_PACKAGED": "1"}
    res = subprocess.run([str(py), "-I", "-c",
                          "from musicallab_engine.audio import stretch as s; import json;"
                          "st = s.Stretch(14, 48000); print(json.dumps({'latency': st.latency_frames,"
                          " 'path': str(s.dll_candidates()[0])})); st.close()"],
                         cwd=OUT / "app", env=stretch_env, capture_output=True, text=True)
    if res.returncode != 0:
        raise SystemExit(f"stretch smoke test failed:\n{res.stderr[-3000:]}")
    smoke["stretch"] = json.loads(res.stdout.strip().splitlines()[-1])

    write_notices(site)
    log("notices: THIRD_PARTY_NOTICES.txt")

    sizes = {d.name: tree_size(d) for d in OUT.iterdir() if d.is_dir()}
    build = {
        "marker": MARKER,
        "python_embed": PYTHON_EMBED,
        "cpu_wheels": CPU_WHEELS,
        "ffmpeg": (FFMPEG_LGPL / "BUILD.txt").read_text(encoding="utf-8-sig").splitlines()[0],
        "versions": {k: v for k, v in smoke.items() if k != "path"},
        "sizes_mb": {k: round(v / 2**20) for k, v in sizes.items()},
        "total_mb": round(sum(sizes.values()) / 2**20),
    }
    (OUT / "BUILD.json").write_text(json.dumps(build, indent=2), encoding="utf-8")
    log(json.dumps(build["versions"]))
    log(f"engine runtime in {OUT}: {build['total_mb']} MB {build['sizes_mb']}")


if __name__ == "__main__":
    main()
