"""Parent-process watchdogs (ADR-004): the engine must never outlive the desktop app.

1. stdin EOF: Tauri keeps a pipe to our stdin. When the app closes the pipe or dies (even by a
   crash or kill), the OS closes it and we read EOF.
2. Parent PID: redundant poll of MLAB_PARENT_PID, comparing creation time to defeat PID reuse.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections.abc import Callable

import psutil

logger = logging.getLogger(__name__)

HARD_EXIT_GRACE_S = 5.0


class ShutdownCoordinator:
    def __init__(self, request_graceful_exit: Callable[[], None]) -> None:
        self._request = request_graceful_exit
        self._triggered = threading.Event()

    @property
    def triggered(self) -> bool:
        return self._triggered.is_set()

    def trigger(self, reason: str) -> None:
        if self._triggered.is_set():
            return
        self._triggered.set()
        logger.info("Shutdown requested: %s", reason)
        self._request()
        timer = threading.Timer(HARD_EXIT_GRACE_S, self._hard_exit)
        timer.daemon = True
        timer.start()

    @staticmethod
    def _hard_exit() -> None:
        logger.error("Graceful shutdown timed out; forcing exit")
        logging.shutdown()
        os._exit(0)


def _watch_stdin_blocking(coordinator: ShutdownCoordinator) -> None:
    stream = sys.stdin.buffer if sys.stdin is not None else None
    if stream is None:
        coordinator.trigger("stdin unavailable")
        return
    try:
        while stream.read(1024):
            pass
    except (OSError, ValueError):
        pass
    coordinator.trigger("stdin closed by parent")


def _watch_stdin_windows(coordinator: ShutdownCoordinator, interval_s: float) -> None:
    """Polls the pipe with PeekNamedPipe instead of a blocking ReadFile.

    A pending synchronous ReadFile on the stdin pipe blocks every other operation on that handle
    in the process: DLL C-runtime initialisation (e.g. numpy/torch import) and CreateProcess
    handle inheritance then hang forever. PeekNamedPipe never blocks and reports
    ERROR_BROKEN_PIPE once the parent's write end is closed (graceful close, crash or kill).
    """
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetFileType.argtypes = [wintypes.HANDLE]
    kernel32.GetFileType.restype = wintypes.DWORD
    kernel32.PeekNamedPipe.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
        wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD,
    ]
    kernel32.PeekNamedPipe.restype = wintypes.BOOL
    file_type_pipe = 3

    try:
        fd = sys.stdin.fileno()
        handle = msvcrt.get_osfhandle(fd)
    except (AttributeError, OSError, ValueError):
        coordinator.trigger("stdin unavailable")
        return
    if kernel32.GetFileType(handle) != file_type_pipe:
        logger.warning("stdin is not a pipe; stdin watchdog disabled (parent PID watch still active)")
        return

    available = wintypes.DWORD()
    while not coordinator.triggered:
        if not kernel32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(available), None):
            coordinator.trigger("stdin closed by parent")
            return
        if available.value:
            os.read(fd, available.value)  # drain; data is ignored
        time.sleep(interval_s)


def watch_stdin(coordinator: ShutdownCoordinator, interval_s: float = 0.25) -> threading.Thread:
    if sys.platform == "win32":
        target = lambda: _watch_stdin_windows(coordinator, interval_s)  # noqa: E731
    else:
        target = lambda: _watch_stdin_blocking(coordinator)  # noqa: E731
    thread = threading.Thread(target=target, name="mlab-stdin-watch", daemon=True)
    thread.start()
    return thread


def watch_parent(coordinator: ShutdownCoordinator, parent_pid: int, interval_s: float = 1.0) -> threading.Thread:
    try:
        created = psutil.Process(parent_pid).create_time()
    except psutil.Error:
        coordinator.trigger(f"parent {parent_pid} not running at startup")
        created = 0.0

    def _alive() -> bool:
        try:
            return psutil.Process(parent_pid).create_time() == created
        except psutil.Error:
            return False

    def _run() -> None:
        while not coordinator.triggered:
            if not _alive():
                coordinator.trigger(f"parent process {parent_pid} exited")
                return
            time.sleep(interval_s)

    thread = threading.Thread(target=_run, name="mlab-parent-watch", daemon=True)
    thread.start()
    return thread
