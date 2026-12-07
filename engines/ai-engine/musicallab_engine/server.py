"""Engine entry point: bind 127.0.0.1:0, start uvicorn, print the handshake line on stdout."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import sys
from typing import Any

import uvicorn
from pydantic import ValidationError

from musicallab_engine import API_VERSION, __version__
from musicallab_engine.config import Settings
from musicallab_engine.lifecycle import ShutdownCoordinator, watch_parent, watch_stdin
from musicallab_engine.logging_setup import configure_logging

logger = logging.getLogger(__name__)


def emit(event: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


def bind_loopback_socket() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows: forbid other processes from hijacking the port
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    sock.setblocking(False)
    return sock


async def _serve(server: uvicorn.Server, sock: socket.socket) -> None:
    task = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started:
        if task.done():
            await task
            raise RuntimeError("server stopped before becoming ready")
        await asyncio.sleep(0.02)
    emit(
        {
            "event": "ready",
            "port": sock.getsockname()[1],
            "pid": os.getpid(),
            "version": __version__,
            "api": API_VERSION,
        }
    )
    await task


def disable_telemetry() -> None:
    """Privacy rule: no telemetry. FastAPI ships opt-in OpenTelemetry hooks driven by OTEL_* env
    vars; drop any inherited configuration and disable the SDK explicitly."""
    for key in [k for k in os.environ if k.startswith("OTEL_")]:
        del os.environ[key]
    os.environ["OTEL_SDK_DISABLED"] = "true"


def main() -> int:
    disable_telemetry()
    try:
        settings = Settings()  # type: ignore[call-arg]
    except ValidationError as exc:
        fields = ", ".join(".".join(str(p) for p in err["loc"]) for err in exc.errors())
        emit({"event": "fatal", "message": f"invalid configuration: {fields}"})
        return 2

    configure_logging(settings.logs_dir, settings.log_level)
    try:
        from musicallab_engine.api import create_app

        app = create_app(settings)
        sock = bind_loopback_socket()
        config = uvicorn.Config(app, log_config=None, access_log=False, lifespan="on", ws="none")
        server = uvicorn.Server(config)

        def _graceful() -> None:
            server.should_exit = True

        coordinator = ShutdownCoordinator(_graceful)
        if settings.watch_stdin:
            watch_stdin(coordinator)
        if settings.parent_pid is not None:
            watch_parent(coordinator, settings.parent_pid)

        asyncio.run(_serve(server, sock))
    except Exception as exc:  # noqa: BLE001
        logger.exception("Fatal engine error")
        emit({"event": "fatal", "message": f"{exc.__class__.__name__}: {exc}"})
        return 1
    return 0
