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


@dataclass(frozen=True)
class ModelFile:
    name: str
    url: str
    size: int
    sha256: str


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
        weights = tuple(tuple(w) for w in raw["weights"]) if raw.get("weights") else None
        spec = ModelSpec(
            id=raw["id"], family=raw["family"], name=raw["name"], description=raw["description"],
            version=raw["version"], license=raw["license"], recommended=bool(raw["recommended"]),
            sources=tuple(raw["sources"]), files=files, weights=weights,
        )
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
    return models_dir / spec.family / model_file.name


def sha256_file(path: Path, on_bytes=None) -> str:  # type: ignore[no-untyped-def]
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(_CHUNK):
            digest.update(block)
            if on_bytes is not None:
                on_bytes(len(block))
    return digest.hexdigest()


def files_present(models_dir: Path, spec: ModelSpec) -> bool:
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
    paths: list[Path] = []
    for f in spec.files:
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
        paths.append(path)
    return paths
