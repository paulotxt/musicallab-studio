"""`download_model` job (ADR-013). The only network access of the engine, and it only ever fetches
the weight files pinned in the manifest:

- HTTPS only, and every hop (redirects included) must be on the manifest's allowed hosts;
- no user data is sent: a plain GET with a generic User-Agent;
- free disk space is checked first; data goes to `<file>.part`, the size may not exceed the
  pinned size, the full SHA-256 must match, then an atomic rename;
- cancellable between 1 MiB blocks; a cancelled or failed download leaves no `.part` behind.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from musicallab_engine import runtime_pack
from musicallab_engine.ai_models import catalog
from musicallab_engine.config import Settings
from musicallab_engine.db.models import InstalledModel, utcnow
from musicallab_engine.jobs import JobContext, JobHandler

logger = logging.getLogger(__name__)

JOB_TYPE = "download_model"
_CHUNK = 1024 * 1024
DISK_MARGIN_BYTES = 256 * 1024 * 1024
USER_AGENT = "MusicalLabStudio-ModelDownloader/1"


class ModelDownloadError(RuntimeError):
    pass


class _Response(Protocol):
    headers: Any

    def read(self, n: int) -> bytes: ...
    def geturl(self) -> str: ...
    def close(self) -> None: ...


Fetch = Callable[[str], _Response]


def _check_url(url: str, allowed_hosts: frozenset[str]) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not catalog.host_allowed(parsed.hostname, allowed_hosts):
        raise ModelDownloadError(f"Endereço de download não permitido: {parsed.scheme}://{parsed.hostname}")


class _AllowlistRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts: frozenset[str]) -> None:
        self._allowed = allowed_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        _check_url(newurl, self._allowed)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def tls_context() -> ssl.SSLContext:
    """Certificate verification against the Windows root store plus the Mozilla bundle (certifi).

    A fresh Windows downloads root certificates on demand, when CryptoAPI builds a chain; OpenSSL
    never triggers that, so hosts whose root is not cached yet failed with CERTIFICATE_VERIFY_FAILED
    (found in the Phase 07 test on a clean Windows). Verification stays on; only trust anchors are
    added.
    """
    context = ssl.create_default_context()
    try:
        import certifi

        context.load_verify_locations(certifi.where())
    except (ImportError, OSError, ssl.SSLError):
        logger.warning("certifi bundle unavailable: using the system root store only")
    return context


def default_fetch(allowed_hosts: frozenset[str]) -> Fetch:
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=tls_context()), _AllowlistRedirects(allowed_hosts)
    )

    def fetch(url: str) -> _Response:
        _check_url(url, allowed_hosts)
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            return opener.open(request, timeout=30)  # type: ignore[no-any-return]
        except urllib.error.HTTPError as exc:
            raise ModelDownloadError(f"O servidor respondeu {exc.code} ao baixar o modelo") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise ModelDownloadError(f"Sem conexão para baixar o modelo ({reason})") from None

    return fetch


def is_installed(session: Session, spec: catalog.ModelSpec) -> InstalledModel | None:
    return session.scalar(
        select(InstalledModel).where(
            InstalledModel.name == spec.id, InstalledModel.version == spec.version
        )
    )


def make_download_handler(
    settings: Settings,
    session_factory: sessionmaker[Session],
    fetch_factory: Callable[[frozenset[str]], Fetch] | None = None,
) -> JobHandler:
    def handler(ctx: JobContext) -> str:
        spec = catalog.get_spec(str(ctx.params["model_id"]))
        if spec is None:
            raise ModelDownloadError("Modelo desconhecido")
        allowed = catalog.manifest().allowed_hosts
        fetch = (fetch_factory or default_fetch)(allowed)
        target_dir = settings.models_dir / spec.family
        target_dir.mkdir(parents=True, exist_ok=True)

        todo = [
            f for f in spec.files
            if not (catalog.file_path(settings.models_dir, spec, f).is_file()
                    and catalog.file_path(settings.models_dir, spec, f).stat().st_size == f.size)
        ]
        needed = sum(f.size for f in todo)
        disk_needed = needed
        if spec.pipeline == "torch_cuda":
            disk_needed += int(spec.size_bytes * 1.6)  # the unpacked pack, written before the wheels go
        free = shutil.disk_usage(target_dir).free
        if free < disk_needed + DISK_MARGIN_BYTES:
            raise ModelDownloadError(
                f"Espaço insuficiente: o modelo precisa de {disk_needed / 2**20:.0f} MB livres "
                f"(há {free / 2**20:.0f} MB)"
            )

        total = spec.size_bytes
        done = total - needed
        last = 0.0
        ctx.report(round(done / total * 0.97, 4), "Baixando modelo")

        for f in spec.files:
            final = catalog.file_path(settings.models_dir, spec, f)
            if f not in todo:
                continue
            final.parent.mkdir(parents=True, exist_ok=True)
            part = final.with_name(final.name + ".part")
            digest = hashlib.sha256()
            written = 0
            try:
                response = fetch(f.url)
                try:
                    _check_url(response.geturl(), allowed)
                    length = response.headers.get("Content-Length")
                    if length is not None and int(length) != f.size:
                        raise ModelDownloadError(
                            f"Tamanho inesperado de {f.name}: {length} bytes (esperado {f.size})"
                        )
                    with part.open("wb") as out:
                        while block := response.read(_CHUNK):
                            written += len(block)
                            if written > f.size:
                                raise ModelDownloadError(f"{f.name} é maior que o esperado")
                            digest.update(block)
                            out.write(block)
                            now = time.monotonic()
                            if now - last >= 0.25:
                                last = now
                                ctx.report(
                                    round((done + written) / total * 0.97, 4),
                                    f"Baixando {spec.name} ({(done + written) / 2**20:.0f} de {total / 2**20:.0f} MB)",
                                )
                        out.flush()
                        os.fsync(out.fileno())
                finally:
                    response.close()
                if written != f.size:
                    raise ModelDownloadError(f"Download incompleto de {f.name} ({written} de {f.size} bytes)")
                if digest.hexdigest() != f.sha256:
                    raise ModelDownloadError(f"SHA-256 de {f.name} não confere com o manifesto")
                os.replace(part, final)
            finally:
                part.unlink(missing_ok=True)
            done += f.size

        ctx.report(0.98, "Verificando modelo")
        wheels = catalog.verify_files(settings.models_dir, spec)
        if spec.pipeline == "torch_cuda":
            ctx.report(0.98, "Instalando a aceleração GPU")
            runtime_pack.install(
                settings.data_dir, spec.version, spec.combined_sha256, wheels,
                lambda frac: ctx.report(round(0.98 + 0.019 * frac, 4), "Instalando a aceleração GPU"),
            )
            for wheel in wheels:
                wheel.unlink(missing_ok=True)
        with session_factory.begin() as session:
            row = is_installed(session, spec)
            if row is None:
                session.add(
                    InstalledModel(
                        name=spec.id, version=spec.version, relative_path=spec.relative_dir(),
                        sha256=spec.combined_sha256, size_bytes=spec.size_bytes, license=spec.license,
                        verified_at=utcnow(),
                    )
                )
            else:
                row.verified_at = utcnow()
        logger.info("Model %s installed (%d bytes)", spec.id, spec.size_bytes)
        return spec.relative_dir()

    return handler


def remove_partial_downloads(settings: Settings) -> None:
    """`.part` files left by a crash (their jobs were just marked failed)."""
    for part in settings.models_dir.glob("*/*.part"):
        part.unlink(missing_ok=True)
