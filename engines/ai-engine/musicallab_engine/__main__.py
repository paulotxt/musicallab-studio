import os
import sys
from pathlib import Path


def _packaged_bootstrap() -> None:
    """Release engine only (MLAB_ENGINE_PACKAGED=1, set by the launcher): runs before any
    third-party import. The install folder may be read-only, so no bytecode is written there and
    numba (librosa) caches its compiled functions in the data folder. Then the GPU pack, if
    installed and usable, goes first on sys.path (runtime_pack, ADR-021)."""
    from musicallab_engine import runtime_pack

    if not runtime_pack.packaged():
        return
    sys.dont_write_bytecode = True
    data_dir = os.environ.get("MLAB_DATA_DIR")
    if not data_dir or not Path(data_dir).is_absolute():
        return  # settings validation reports the error
    os.environ.setdefault("NUMBA_CACHE_DIR", str(Path(data_dir) / "cache" / "numba"))
    from musicallab_engine.ai_models import catalog

    spec = catalog.get_spec(runtime_pack.PIPELINE)
    if spec is not None:
        try:
            runtime_pack.activate(Path(data_dir), spec.version, spec.combined_sha256)
        except OSError as exc:  # a damaged pack must not stop the engine: it falls back to CPU
            print(f"GPU pack not activated: {exc}", file=sys.stderr)


_packaged_bootstrap()

from musicallab_engine.server import main  # noqa: E402

raise SystemExit(main())
