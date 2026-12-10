"""Model catalog (ADR-013): the manifest shipped with the engine pins every weight file by URL,
size and full SHA-256. Nothing outside the manifest can be downloaded or loaded.

Installed files live in <data_dir>/models/<family>/<file name>. A model is "installed" when its
row exists in `installed_models` and every file is present with the pinned size; the full hash is
checked after download and again (once per process, cached by size+mtime) before loading.
"""

from __future__ import annotations

import functools
import hashlib
import json
import threading
from dataclasses import dataclass
from pathlib import Path

MANIFEST_PATH = Path(__file__).with_name("manifest.json")
_CHUNK = 1024 * 1024
# "demucs": one Demucs model or bag. "vocals_refined" (ADR-017): files[0] is the Mel-Band RoFormer
# vocal model, files[1] the HT Demucs model applied to the instrumental (mix minus vocals).
# "beat_this" (F05, ADR-018): beat/downbeat tracker; a "beats" model, not a separation model.
# "lv_chordia" (F06, ADR-020): chord recognition, five ensemble members (files[0..4]).
# "torch_cuda" (F07, ADR-021): the GPU pack, CUDA wheels of torch (files[0]) and torchaudio
# (files[1]); installed by unpacking them into <data_dir>/runtime (see runtime_pack).
PIPELINES = ("demucs", "vocals_refined", "beat_this", "lv_chordia", "torch_cuda")
KIND_OF_PIPELINE = {
    "demucs": "separation", "vocals_refined": "separation", "beat_this": "beats", "lv_chordia": "chords",
    "torch_cuda": "runtime",
}
VOCALS_REFINED_SOURCES = ("drums", "bass", "other", "vocals")


@dataclass(frozen=True)
class ModelFile:
    name: str
    url: str
    size: int
    sha256: str
    family: str | None = None  # folder under models/; defaults to the model's family (shared files)


@dataclass(frozen=True)
class ModelSpec:
    id: str
    family: str
    name: str
    description: str
    version: str
    license: str
    recommended: bool
    sources: tuple[str, ...]
    files: tuple[ModelFile, ...]
    weights: tuple[tuple[float, ...], ...] | None
    pipeline: str = "demucs"

    @property
    def kind(self) -> str:
        return KIND_OF_PIPELINE[self.pipeline]

    @property
    def size_bytes(self) -> int:
        return sum(f.size for f in self.files)

    @property
    def combined_sha256(self) -> str:
        """One hash identifying the exact set of weights (used in the separation cache key)."""
        return hashlib.sha256("\n".join(f.sha256 for f in self.files).encode()).hexdigest()

    def relative_dir(self) -> str:
        return f"models/{self.family}"


@dataclass(frozen=True)
class Manifest:
    allowed_hosts: frozenset[str]
    models: dict[str, ModelSpec]


def _parse(data: dict) -> Manifest:  # type: ignore[type-arg]
    if data.get("manifest_version") != 1:
        raise ValueError("unsupported model manifest version")
    hosts = frozenset(data["allowed_hosts"])
    models: dict[str, ModelSpec] = {}
    for raw in data["models"]:
        files = tuple(ModelFile(**f) for f in raw["files"])
        for f in files:
            if not f.url.startswith("https://") or len(f.sha256) != 64 or "/" in f.name or "\\" in f.name:
                raise ValueError(f"invalid manifest entry {f.name}")
        for f in files:
            if f.family is not None and not f.family.isidentifier():
                raise ValueError(f"invalid manifest entry {f.name}")
        weights = tuple(tuple(w) for w in raw["weights"]) if raw.get("weights") else None
        pipeline = raw.get("pipeline", "demucs")
        if pipeline not in PIPELINES:
            raise ValueError(f"unknown pipeline {pipeline}")
        spec = ModelSpec(
            id=raw["id"], family=raw["family"], name=raw["name"], description=raw["description"],
            version=raw["version"], license=raw["license"], recommended=bool(raw["recommended"]),
            sources=tuple(raw["sources"]), files=files, weights=weights, pipeline=pipeline,
        )
        if pipeline == "beat_this" and (len(files) != 1 or spec.sources):
            raise ValueError(f"invalid beat_this model {spec.id}")
        if pipeline == "lv_chordia" and (len(files) != 5 or spec.sources):
            raise ValueError(f"invalid lv_chordia model {spec.id}")
        if pipeline == "torch_cuda" and (
            len(files) != 2 or spec.sources or not all(f.name.endswith(".whl") for f in files)
        ):
            raise ValueError(f"invalid torch_cuda pack {spec.id}")
        if pipeline == "vocals_refined" and (len(files) != 2 or spec.sources != VOCALS_REFINED_SOURCES):
            raise ValueError(f"invalid vocals_refined model {spec.id}")
        if weights is not None and (
            len(weights) != len(files) or any(len(w) != len(spec.sources) for w in weights)
        ):
            raise ValueError(f"invalid weights for {spec.id}")
        models[spec.id] = spec
    return Manifest(allowed_hosts=hosts, models=models)


@functools.lru_cache(maxsize=1)
def manifest() -> Manifest:
    return _parse(json.loads(MANIFEST_PATH.read_text("utf-8")))


def get_spec(model_id: str) -> ModelSpec | None:
    return manifest().models.get(model_id)


def file_path(models_dir: Path, spec: ModelSpec, model_file: ModelFile) -> Path:
    return models_dir / (model_file.family or spec.family) / model_file.name


def host_allowed(host: str | None, allowed_hosts: frozenset[str]) -> bool:
    """Exact host, or an entry starting with "." matching that domain's subdomains (CDNs)."""
    if not host:
        return False
    host = host.lower()
    return host in allowed_hosts or any(
        entry.startswith(".") and host.endswith(entry) for entry in allowed_hosts
    )


def demucs_part(spec: ModelSpec) -> ModelSpec:
    """The HT Demucs model inside a vocals_refined pipeline, as a plain Demucs spec."""
    f = spec.files[1]
    return ModelSpec(
        id=f"{spec.id}:demucs", family=f.family or spec.family, name=spec.name,
        description=spec.description, version=spec.version, license=spec.license,
        recommended=False, sources=VOCALS_REFINED_SOURCES, files=(f,), weights=None,
    )


def sha256_file(path: Path, on_bytes=None) -> str:  # type: ignore[no-untyped-def]
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(_CHUNK):
            digest.update(block)
            if on_bytes is not None:
                on_bytes(len(block))
    return digest.hexdigest()


def files_present(models_dir: Path, spec: ModelSpec) -> bool:
    if spec.pipeline == "torch_cuda":
        # The wheels are deleted once unpacked: the pack folder is what is installed.
        from musicallab_engine import runtime_pack

        return runtime_pack.installed(models_dir.parent, spec.version, spec.combined_sha256)
    for f in spec.files:
        path = file_path(models_dir, spec, f)
        if not path.is_file() or path.stat().st_size != f.size:
            return False
    return True


_verified: dict[tuple[str, int, int], str] = {}
_verified_lock = threading.Lock()


class ModelIntegrityError(RuntimeError):
    pass


def verify_files(models_dir: Path, spec: ModelSpec) -> list[Path]:
    """Full SHA-256 check of every file (memoized per path/size/mtime). Raises on mismatch."""
    return [verify_file(models_dir, spec, f) for f in spec.files]


def verify_file(models_dir: Path, spec: ModelSpec, f: ModelFile) -> Path:
    """Full SHA-256 check of one file (memoized per path/size/mtime). Raises on mismatch."""
    path = file_path(models_dir, spec, f)
    try:
        stat = path.stat()
    except OSError:
        raise ModelIntegrityError(f"Arquivo do modelo ausente: {f.name}") from None
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    with _verified_lock:
        known = _verified.get(key)
    if known is None:
        known = sha256_file(path)
        with _verified_lock:
            _verified[key] = known
    if stat.st_size != f.size or known != f.sha256:
        raise ModelIntegrityError(
            f"Arquivo do modelo corrompido ou alterado: {f.name}. Remova e baixe o modelo de novo."
        )
    return path
