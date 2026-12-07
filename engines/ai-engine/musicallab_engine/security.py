"""Validation of file paths that come from the UI (Section 12 of the master prompt)."""

from __future__ import annotations

import stat
from pathlib import Path

from musicallab_engine.audio.formats import MAX_IMPORT_BYTES, spec_for


class InvalidSourcePath(ValueError):
    """The path is not an acceptable local audio file. The message is safe to show to the user."""


def validate_source_path(raw: str) -> Path:
    """Returns the resolved path of a regular, local, readable audio file with an allowed extension.

    Rejects: relative paths, NUL bytes, UNC/device paths (\\\\server, \\\\?\\, //), directories,
    special files, unknown extensions, empty files and files above MAX_IMPORT_BYTES. Symlinks are
    resolved first, so the checks apply to the real target.
    """
    if not raw or "\x00" in raw:
        raise InvalidSourcePath("Caminho inválido")
    if raw.startswith(("\\\\", "//")):
        raise InvalidSourcePath("Caminhos de rede ou de dispositivo não são aceitos")
    path = Path(raw)
    if not path.is_absolute():
        raise InvalidSourcePath("O caminho precisa ser absoluto")
    try:
        resolved = path.resolve(strict=True)
        info = resolved.stat()
    except (OSError, RuntimeError):
        raise InvalidSourcePath("Arquivo não encontrado ou sem permissão de leitura") from None
    if str(resolved).startswith(("\\\\", "//")):
        raise InvalidSourcePath("Caminhos de rede ou de dispositivo não são aceitos")
    if not stat.S_ISREG(info.st_mode):
        raise InvalidSourcePath("O caminho não é um arquivo comum")
    if spec_for(resolved.suffix) is None:
        raise InvalidSourcePath(f"Formato não suportado: {resolved.suffix or '(sem extensão)'}")
    if info.st_size == 0:
        raise InvalidSourcePath("Arquivo vazio")
    if info.st_size > MAX_IMPORT_BYTES:
        raise InvalidSourcePath("Arquivo maior que o limite de 2 GiB")
    return resolved
