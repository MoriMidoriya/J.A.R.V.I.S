"""System information tools (control tools live in Phase 3 modules)."""

from __future__ import annotations

import contextlib
import shutil
import subprocess
import threading
from datetime import datetime
from typing import Any

import psutil

from jarvis.tools.registry import tool

# The HUD's own sources (jarvis/sysstats.py): the NVIDIA management library and Windows' thermal zones, read in-process
# in a few milliseconds. Opened on first use and kept; either may be missing on a machine (None).
_lock = threading.Lock()
_sources: dict[str, Any] | None = None


def _telemetry() -> dict[str, Any]:
    global _sources
    with _lock:
        if _sources is None:
            from jarvis import sysstats

            _sources = {"gpu": None, "zones": None}
            with contextlib.suppress(Exception):
                _sources["gpu"] = sysstats._Nvml()
            with contextlib.suppress(Exception):
                _sources["zones"] = sysstats._ThermalZones()
        return _sources


def cpu_temperature() -> float | None:
    """Hottest thermal zone in °C (on a laptop: the processor), or None where Windows reports none."""
    zones = _telemetry()["zones"]
    with contextlib.suppress(Exception):
        return zones.read() if zones is not None else None
    return None


def gpu_status() -> dict[str, Any] | None:
    """Load, temperature, power and video memory of the NVIDIA GPU, or None without one."""
    gpu = _telemetry()["gpu"]
    if gpu is not None:
        with contextlib.suppress(Exception):
            r = gpu.read()
            out: dict[str, Any] = {"name": gpu.name}
            if r["pct"] is not None:
                out["load_pct"] = round(r["pct"])
            if r["temp"] is not None:
                out["temperature_c"] = round(r["temp"])
            if r["power"] is not None:
                out["power_w"] = r["power"]
            if r["used"] is not None and r["total"] is not None:
                out["vram"] = f"{r['used']:.1f}/{r['total']:.1f} GB"
            return out
    try:  # the management library would not load: ask nvidia-smi (slower: a process per call)
        line = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
        ).stdout.strip()
        name, util, used, total, temp = [x.strip() for x in line.split(",")]
        # float(): newer drivers print "62.00" — int() on that used to fail, and the whole GPU block silently went missing
        return {"name": name, "load_pct": round(float(util)), "temperature_c": round(float(temp)), "vram": f"{float(used) / 1024:.1f}/{float(total) / 1024:.1f} GB"}
    except Exception:  # noqa: BLE001
        return None


@tool(summary="Check system status")
def system_status() -> dict[str, Any]:
    """Report how this PC is doing: CPU load and temperature, GPU load, temperature and power, RAM, disks, battery.
    Use it for any question about temperatures, load, memory, disk space or battery."""
    vm = psutil.virtual_memory()
    bat = psutil.sensors_battery()
    disks = {}
    for part in psutil.disk_partitions(all=False):
        try:
            u = shutil.disk_usage(part.mountpoint)
            disks[part.device.rstrip("\\")] = f"{u.free / 2**30:.0f} GB free of {u.total / 2**30:.0f} GB"
        except OSError:
            continue
    cpu: dict[str, Any] = {"load_pct": psutil.cpu_percent(interval=0.3)}
    if (t := cpu_temperature()) is not None:
        cpu["temperature_c"] = round(t)
    return {
        "cpu": cpu,
        "gpu": gpu_status() or "no NVIDIA GPU found",
        "ram": f"{vm.used / 2**30:.1f}/{vm.total / 2**30:.0f} GB ({vm.percent}%)",
        "disks": disks,
        "battery": {"percent": bat.percent, "plugged_in": bat.power_plugged} if bat else None,
        "uptime_hours": round((datetime.now().timestamp() - psutil.boot_time()) / 3600, 1),
    }


@tool(summary="Get date & time")
def get_datetime() -> str:
    """Current local date and time (only if the user explicitly asks; it's already in your context)."""
    return datetime.now().strftime("%A, %d %B %Y, %I:%M %p")
