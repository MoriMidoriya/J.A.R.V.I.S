"""`jarvis run`: the HUD window process, which runs the voice backend as its child (D18).

Why two processes? Measured on this machine: with the backend *inside* the Qt process, the model loads take 1.6x
longer (16 s vs 10 s), because a visible Chromium view switches the Windows timer to 1 ms and Qt/Chromium threads
share the process with Python's GIL — the four model-loading threads get thrashed. In a child process the backend is
exactly as fast as `jarvis run --no-ui`, and a Chromium/GPU-driver crash in the window cannot take the voice
assistant down with it (or vice versa).

This module is deliberately light: it must not import the backend (audio, models, tools, FastAPI). The window process
only needs the config, this launcher and Qt — importing the backend's module graph here used to delay the backend's
own start by 0.5 s warm and several seconds on a cold disk.

Lifecycle
  main()    one instance only (a second launch just asks the running one to show its HUD); start the backend, then
            build the window.
  start()   spawn `python -m jarvis run --no-ui [--debug]`, put it in a Windows Job Object with KILL_ON_JOB_CLOSE so
            it can never outlive us (even if we are killed from Task Manager), inherit the console if we have one.
  poll()    called from a Qt timer; restarts the backend (with backoff, max 3 times) if it exited on its own.
  stop()    `POST /shutdown` (graceful: streams closed, tasks cancelled), wait up to 5 s, then terminate.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import Self

import httpx
from loguru import logger

from jarvis import winjob
from jarvis.config import ROOT, Settings, get_settings
from jarvis.logging_setup import setup_logging

MAX_RESTARTS = 3
RESTART_DELAY_S = 3.0
# The backend's exit code for "the HUD server's port is taken — another backend is already running". Restarting it
# would only fail the same way, so the supervisor gives up at once instead of retrying.
EXIT_PORT_BUSY = 97
_ERROR_ALREADY_EXISTS = 183


class SingleInstance:
    """A named Windows mutex: `already_running` is True if another process holds one of the same name."""

    def __init__(self, name: str) -> None:
        self.already_running = False
        self._handle = None
        if sys.platform != "win32":
            return
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = wintypes.HANDLE
        self._handle = k32.CreateMutexW(None, False, name)  # kept open for the life of the process
        self.already_running = ctypes.get_last_error() == _ERROR_ALREADY_EXISTS


class BackendProcess:
    def __init__(self, settings: Settings, debug: bool = False) -> None:
        self.s = settings
        self.debug = debug
        self.proc: subprocess.Popen | None = None
        self.restarts = 0
        self._stopping = False
        self._exited_at: float | None = None
        self._job = winjob.make_kill_on_close_job()

    @property
    def url(self) -> str:
        return f"http://{self.s.ui.host}:{self.s.ui.port}"

    # ---- lifecycle -------------------------------------------------------------------------------
    def start(self) -> None:
        exe = _console_python()
        cmd = [str(exe), "-m", "jarvis", "run", "--no-ui"] + (["--debug"] if self.debug else [])
        has_console = sys.stdout is not None  # False under pythonw.exe (Start Menu / autostart) — then the backend logs to file only
        # No console of ours → give the backend a hidden one (CREATE_NO_WINDOW). Everything it starts in turn (PowerShell
        # for the app index, the Ollama server, nvidia-smi…) inherits that hidden console instead of popping up a window.
        flags = 0 if has_console else subprocess.CREATE_NO_WINDOW
        io = None if has_console else subprocess.DEVNULL
        self.proc = subprocess.Popen(cmd, cwd=ROOT, creationflags=flags, stdin=subprocess.DEVNULL, stdout=io, stderr=io)
        self._exited_at = None
        if not winjob.assign(self._job, self.proc._handle):  # type: ignore[attr-defined]
            logger.debug("backend is not tied to this window; it will not be auto-killed with it")
        logger.info("backend started (pid {})", self.proc.pid)

    def poll(self) -> None:
        """Supervise: restart a backend that died on its own (crash, OOM, driver reset)."""
        if self.proc is None or self._stopping or self.proc.poll() is None:
            return
        if self.proc.returncode == EXIT_PORT_BUSY:
            logger.error("backend could not start: port {} is in use by another program — not retrying (see logs/jarvis.log)", self.s.ui.port)
            self.proc = None
            return
        now = time.monotonic()
        if self._exited_at is None:
            self._exited_at = now
            logger.error(
                "backend exited with code {} — restarting in {:.0f}s",
                self.proc.returncode,
                RESTART_DELAY_S,
            )
            return
        if now - self._exited_at < RESTART_DELAY_S:
            return
        if self.restarts >= MAX_RESTARTS:
            logger.error(
                "backend keeps dying ({} restarts); giving up — check logs/jarvis.log",
                self.restarts,
            )
            self._exited_at = None
            self.proc = None
            return
        self.restarts += 1
        self.start()

    def stop(self) -> None:
        self._stopping = True
        if self.proc is None or self.proc.poll() is not None:
            return
        try:
            httpx.post(f"{self.url}/shutdown", timeout=2.0)
        except Exception as e:  # noqa: BLE001 - server may already be gone
            logger.debug("shutdown request failed ({}); terminating", e)
        try:
            self.proc.wait(timeout=5.0)
            logger.info("backend stopped (code {})", self.proc.returncode)
        except subprocess.TimeoutExpired:
            logger.warning("backend did not stop in 5 s; terminating")
            self.proc.kill()
            self.proc.wait(timeout=3.0)

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()


def main(debug: bool = False) -> None:
    """`jarvis run` (with the HUD): this process is the *window* — Qt must own the main thread, QtWebEngine insists —
    and the backend runs as a child process, talking to the window only through the local WebSocket/HTTP server."""
    s = get_settings()
    setup_logging(s, console_level="DEBUG" if debug else s.logging.level, name="hud")
    instance = SingleInstance(f"Local\\JARVIS-{s.ui.port}")
    if instance.already_running:
        # Started again from the Start Menu (or by Jarvis himself: "open Jarvis"). Two copies would both listen to the
        # microphone, answer twice and fight over the port — bring the running one's HUD forward instead.
        logger.info("J.A.R.V.I.S. is already running — showing its HUD instead of starting a second copy")
        try:
            httpx.post(f"http://{s.ui.host}:{s.ui.port}/show", timeout=2.0)
        except Exception as e:  # noqa: BLE001 - it may still be booting
            logger.debug("could not reach the running instance: {}", e)
        sys.exit(0)

    with BackendProcess(s, debug=debug) as backend:
        from jarvis.ui.window import run_window  # Qt only now: the backend is already on its way up

        code = run_window(s, on_tick=backend.poll)
        logger.info("HUD closed; stopping backend")
    sys.exit(code)


# ---- helpers -------------------------------------------------------------------------------------
def _console_python() -> Path:
    """`python.exe` next to whatever interpreter we are (pythonw.exe when started from a shortcut)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        candidate = exe.with_name("python.exe")
        if candidate.exists():
            return candidate
    return exe
